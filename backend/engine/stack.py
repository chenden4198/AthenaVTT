from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import assert_never

from backend.engine.derive import derive_turn_budget
from backend.engine.intents import (
    ActionCompletedEvent,
    ActionStartedEvent,
    GameEvent,
    MoveCompletedEvent,
    MoveStepEvent,
    PromptOpenedEvent,
    TriggerFiredEvent,
)
from backend.engine.models import (
    ActionCost,
    ActionFrame,
    ActionGrant,
    ChoiceFrame,
    CombatPhase,
    CombatState,
    EntityId,
    MoveFrame,
    PendingPrompt,
    PromptKind,
    PromptOption,
    ReactionWindowFrame,
    TriggerEntry,
    TriggerQueueFrame,
    TriggerTiming,
    TurnPhase,
    freeze_map,
)
from backend.engine.ops import (
    alloc_seq,
    apply_ops,
    debit_action_grant_use,
    debit_turn_spent,
    pop_frame,
    push_frame,
    replace_top_frame,
    require_entity,
    update_entity,
)
from backend.engine.registry import EngineContext
from backend.engine.scheduler import advance_to_next_round, finish_turn


def maybe_push_triggers(
    state: CombatState,
    timing: TriggerTiming,
    payload: Mapping[str, object],
    ctx: EngineContext,
) -> CombatState:
    frozen = freeze_map(payload)
    triggers = ctx.hooks.matching_triggers(state, timing, frozen, ctx)
    if not triggers:
        return state
    seq, state = alloc_seq(state)
    frame = TriggerQueueFrame(
        frame_seq=seq,
        timing=timing,
        triggers=triggers,
        payload=frozen,
    )
    return push_frame(state, frame)


def _max_per_round_uses(grant: ActionGrant) -> int:
    for tag in grant.tags:
        if tag.name == "per_round" and isinstance(tag.value, int):
            return tag.value
    return 1


def _find_eligible_reactions(
    state: CombatState,
    timing: TriggerTiming,
    payload: Mapping[str, object],
    ctx: EngineContext,
) -> tuple[PromptOption, ...]:
    options: list[PromptOption] = []
    for entity in state.entities.values():
        if entity.destroyed:
            continue
        budget = derive_turn_budget(state, entity.id, ctx)
        if entity.reactions_used_this_turn >= budget.reactions_per_turn:
            continue
        if ActionCost.REACTION in budget.blocked_costs:
            continue

        for grant in entity.granted_actions:
            if grant.cost != ActionCost.REACTION:
                continue
            if grant.action_id in budget.blocked_actions:
                continue
            if grant.uses_remaining is not None and grant.uses_remaining <= 0:
                continue

            max_per_round = _max_per_round_uses(grant)
            used_since_last = entity.reaction_uses_since_last_turn.get(
                grant.action_id, 0
            )
            if used_since_last >= max_per_round:
                continue

            defn = ctx.actions.get(grant.action_id)
            if defn is None or defn.reaction_timing != timing:
                continue
            if defn.legality_predicate is not None and not defn.legality_predicate(
                state, entity.id, ctx
            ):
                continue
            if defn.reaction_predicate is not None and not defn.reaction_predicate(
                state, entity.id, payload, ctx
            ):
                continue
            if not all(
                hook(state, entity.id, grant, ctx)
                for hook in ctx.hooks.action_filters
            ):
                continue

            options.append(
                PromptOption(
                    choice_id=f"{entity.id}:{grant.action_id}",
                    label=f"{entity.name}: {grant.name}",
                    actor_id=entity.id,
                    action_id=grant.action_id,
                )
            )
    return tuple(options)


def maybe_push_reaction_window(
    state: CombatState,
    timing: TriggerTiming,
    triggering_actor_id: EntityId | None,
    payload: Mapping[str, object],
    ctx: EngineContext,
) -> CombatState:
    options = _find_eligible_reactions(state, timing, payload, ctx)
    if not options:
        return state
    seq, state = alloc_seq(state)
    frame = ReactionWindowFrame(
        frame_seq=seq,
        timing=timing,
        triggering_actor_id=triggering_actor_id,
        eligible_options=options,
        payload=freeze_map(payload),
    )
    return push_frame(state, frame)


def execute_single_trigger(
    state: CombatState,
    trigger: TriggerEntry,
    payload: Mapping[str, object],
    ctx: EngineContext,
    events: list[GameEvent],
) -> CombatState:
    hook = ctx.hooks.get_trigger(trigger.hook_id)
    if hook is None:
        return state
    if not hook.predicate(state, payload, ctx):
        return state
    events.append(
        TriggerFiredEvent(
            hook_id=trigger.hook_id,
            timing=trigger.timing,
            source_entity_id=trigger.source_entity_id,
        )
    )
    ops = hook.handler(state, trigger, payload, ctx)
    return apply_ops(state, ops, events)


def _select_trigger_bucket(
    state: CombatState, triggers: tuple[TriggerEntry, ...]
) -> tuple[tuple[TriggerEntry, ...], bool]:
    max_priority = max(t.priority for t in triggers)
    top_prio = [t for t in triggers if t.priority == max_priority]
    if state.active_turn is not None:
        active_set = set(state.active_turn.actor_ids)
        other = tuple(t for t in top_prio if t.source_entity_id not in active_set)
        if other:
            return other, True
        return tuple(top_prio), False
    return tuple(top_prio), True


def _open_prompt(
    state: CombatState,
    frame: TriggerQueueFrame | ReactionWindowFrame | ChoiceFrame,
    events: list[GameEvent],
    *,
    prompt_id: str,
    kind: PromptKind,
    title: str,
    options: tuple[PromptOption, ...],
    allowed_actor_ids: tuple[EntityId, ...],
    gm_only: bool,
) -> tuple[CombatState, bool]:
    prompt = PendingPrompt(
        prompt_id=prompt_id,
        kind=kind,
        title=title,
        options=options,
        allowed_actor_ids=allowed_actor_ids,
        gm_only=gm_only,
        frame_seq=frame.frame_seq,
    )
    state = replace_top_frame(
        state, replace(frame, awaiting_prompt_id=prompt_id)
    )
    state = replace(state, pending_prompt=prompt)
    events.append(
        PromptOpenedEvent(
            prompt_id=prompt_id, kind=kind, title=title
        )
    )
    return state, True


def _step_trigger_queue(
    state: CombatState,
    frame: TriggerQueueFrame,
    ctx: EngineContext,
    events: list[GameEvent],
) -> tuple[CombatState, bool]:
    if not frame.triggers:
        _, state = pop_frame(state)
        return state, False

    bucket, is_other_bucket = _select_trigger_bucket(state, frame.triggers)
    if len(bucket) == 1:
        chosen = bucket[0]
        idx = next(
            i for i, t in enumerate(frame.triggers) if t.hook_id == chosen.hook_id
        )
        remaining = frame.triggers[:idx] + frame.triggers[idx + 1 :]
        state = replace_top_frame(
            state, replace(frame, triggers=remaining, awaiting_prompt_id=None)
        )
        state = execute_single_trigger(state, chosen, frame.payload, ctx, events)
        return state, False

    prompt_id = f"order_{frame.frame_seq}_{len(frame.triggers)}"
    options = tuple(
        PromptOption(
            choice_id=t.hook_id,
            label=t.label or t.hook_id,
            actor_id=t.source_entity_id,
        )
        for t in bucket
    )
    allowed = (
        ()
        if is_other_bucket or state.active_turn is None
        else state.active_turn.actor_ids
    )
    return _open_prompt(
        state,
        frame,
        events,
        prompt_id=prompt_id,
        kind=PromptKind.ORDER,
        title=f"Choose trigger resolution order ({frame.timing})",
        options=options,
        allowed_actor_ids=allowed,
        gm_only=is_other_bucket,
    )


def _step_reaction_window(
    state: CombatState,
    frame: ReactionWindowFrame,
    events: list[GameEvent],
) -> tuple[CombatState, bool]:
    prompt_id = f"reaction_{frame.frame_seq}"
    pass_option = PromptOption(choice_id="pass", label="Decline Reaction")
    options = (*frame.eligible_options, pass_option)
    allowed = tuple(
        dict.fromkeys(
            opt.actor_id
            for opt in frame.eligible_options
            if opt.actor_id is not None
        )
    )
    return _open_prompt(
        state,
        frame,
        events,
        prompt_id=prompt_id,
        kind=PromptKind.REACTION,
        title=f"Reaction window ({frame.timing})",
        options=options,
        allowed_actor_ids=allowed,
        gm_only=False,
    )


def _step_choice_frame(
    state: CombatState,
    frame: ChoiceFrame,
    events: list[GameEvent],
) -> tuple[CombatState, bool]:
    prompt_id = f"choice_{frame.frame_seq}"
    allowed = (frame.actor_id,) if frame.actor_id is not None else ()
    return _open_prompt(
        state,
        frame,
        events,
        prompt_id=prompt_id,
        kind=PromptKind.CHOICE,
        title=frame.title,
        options=frame.options,
        allowed_actor_ids=allowed,
        gm_only=frame.actor_id is None,
    )


def _step_action_frame(
    state: CombatState,
    frame: ActionFrame,
    ctx: EngineContext,
    events: list[GameEvent],
) -> CombatState:
    match frame.stage:
        case "BEFORE":
            events.append(
                ActionStartedEvent(
                    actor_id=frame.actor_id,
                    action_id=frame.action_id,
                    cost=frame.cost,
                    target_ids=frame.target_ids,
                )
            )
            state = replace_top_frame(state, replace(frame, stage="EXECUTE"))
            payload = {
                "actor_id": frame.actor_id,
                "action_id": frame.action_id,
                "target_ids": frame.target_ids,
                "cost": frame.cost,
            }
            state = maybe_push_reaction_window(
                state, TriggerTiming.BEFORE_ACTION, frame.actor_id, payload, ctx
            )
            return maybe_push_triggers(
                state, TriggerTiming.BEFORE_ACTION, payload, ctx
            )

        case "EXECUTE":
            state = replace_top_frame(state, replace(frame, stage="AFTER"))
            if frame.cancelled:
                return state
            defn = ctx.actions.require(frame.action_id)
            exec_payload = {
                **frame.payload,
                "target_ids": frame.target_ids,
                "cost": frame.cost,
            }
            ops = defn.handler(state, frame.actor_id, exec_payload, ctx)
            return apply_ops(state, ops, events)

        case "AFTER":
            _, state = pop_frame(state)
            events.append(
                ActionCompletedEvent(
                    actor_id=frame.actor_id,
                    action_id=frame.action_id,
                    cancelled=frame.cancelled,
                )
            )
            if not frame.cancelled:
                state = debit_action_grant_use(
                    state, frame.actor_id, frame.action_id
                )
                if not frame.is_reaction:
                    state = debit_turn_spent(
                        state,
                        frame.actor_id,
                        cost=frame.cost,
                        action_id=frame.action_id,
                    )
            payload = {
                "actor_id": frame.actor_id,
                "action_id": frame.action_id,
                "target_ids": frame.target_ids,
                "cancelled": frame.cancelled,
            }
            state = maybe_push_reaction_window(
                state, TriggerTiming.AFTER_ACTION, frame.actor_id, payload, ctx
            )
            return maybe_push_triggers(
                state, TriggerTiming.AFTER_ACTION, payload, ctx
            )

        case _:
            assert_never(frame.stage)


def _step_move_frame(
    state: CombatState,
    frame: MoveFrame,
    ctx: EngineContext,
    events: list[GameEvent],
) -> CombatState:
    actor = require_entity(state, frame.actor_id)
    match frame.stage:
        case "BEFORE":
            state = replace_top_frame(state, replace(frame, stage="STEP"))
            payload = {
                "actor_id": frame.actor_id,
                "path": frame.path,
                "involuntary": frame.involuntary,
            }
            state = maybe_push_reaction_window(
                state,
                TriggerTiming.BEFORE_MOVE_START,
                frame.actor_id,
                payload,
                ctx,
            )
            return maybe_push_triggers(
                state, TriggerTiming.BEFORE_MOVE_START, payload, ctx
            )

        case "STEP":
            if (
                frame.cancelled
                or actor.destroyed
                or frame.step_index >= len(frame.path)
            ):
                return replace_top_frame(state, replace(frame, stage="AFTER"))

            target_pos = frame.path[frame.step_index]
            if not ctx.spatial.can_enter_space(state, frame.actor_id, target_pos):
                return replace_top_frame(
                    state, replace(frame, cancelled=True, stage="AFTER")
                )

            old_pos = actor.position
            state = update_entity(
                state, frame.actor_id, replace(actor, position=target_pos)
            )
            events.append(
                MoveStepEvent(
                    actor_id=frame.actor_id,
                    from_pos=old_pos,
                    to_pos=target_pos,
                    step_index=frame.step_index,
                )
            )
            state = replace_top_frame(
                state,
                replace(
                    frame,
                    step_index=frame.step_index + 1,
                    spaces_moved=frame.spaces_moved + 1,
                ),
            )
            step_payload = {
                "actor_id": frame.actor_id,
                "from_pos": old_pos,
                "to_pos": target_pos,
                "step_index": frame.step_index,
                "involuntary": frame.involuntary,
            }
            state = maybe_push_reaction_window(
                state,
                TriggerTiming.ON_STEP_ENTER,
                frame.actor_id,
                step_payload,
                ctx,
            )
            return maybe_push_triggers(
                state, TriggerTiming.ON_STEP_ENTER, step_payload, ctx
            )

        case "AFTER":
            _, state = pop_frame(state)
            events.append(
                MoveCompletedEvent(
                    actor_id=frame.actor_id,
                    spaces_moved=frame.spaces_moved,
                    cancelled=frame.cancelled,
                )
            )
            if frame.spaces_moved > 0 and not frame.involuntary:
                state = debit_turn_spent(
                    state, frame.actor_id, spaces_moved=frame.spaces_moved
                )
            after_payload = {
                "actor_id": frame.actor_id,
                "spaces_moved": frame.spaces_moved,
                "cancelled": frame.cancelled,
                "involuntary": frame.involuntary,
            }
            return maybe_push_triggers(
                state, TriggerTiming.AFTER_MOVE, after_payload, ctx
            )

        case _:
            assert_never(frame.stage)


def drain_stack(
    state: CombatState, ctx: EngineContext, events: list[GameEvent]
) -> CombatState:
    while True:
        while state.resolution_stack:
            top = state.resolution_stack[-1]
            match top:
                case TriggerQueueFrame():
                    state, paused = _step_trigger_queue(state, top, ctx, events)
                    if paused:
                        return state
                case ReactionWindowFrame():
                    state, paused = _step_reaction_window(state, top, events)
                    if paused:
                        return state
                case ChoiceFrame():
                    state, paused = _step_choice_frame(state, top, events)
                    if paused:
                        return state
                case ActionFrame():
                    state = _step_action_frame(state, top, ctx, events)
                case MoveFrame():
                    state = _step_move_frame(state, top, ctx, events)
                case _:
                    assert_never(top)

        if state.active_turn is not None:
            if state.active_turn.phase == TurnPhase.START:
                state = replace(
                    state,
                    active_turn=replace(
                        state.active_turn, phase=TurnPhase.ACTIVE
                    ),
                )
            elif state.active_turn.phase == TurnPhase.END:
                state, end_events = finish_turn(state)
                events.extend(end_events)
                if state.phase == CombatPhase.ROUND_END:
                    state = maybe_push_triggers(
                        state,
                        TriggerTiming.ON_ROUND_END,
                        {"round_number": state.round_number},
                        ctx,
                    )
                    continue

        if state.phase == CombatPhase.ROUND_END:
            state, round_events = advance_to_next_round(state)
            events.extend(round_events)
            state = maybe_push_triggers(
                state,
                TriggerTiming.ON_ROUND_START,
                {"round_number": state.round_number},
                ctx,
            )
            if state.resolution_stack:
                continue

        return state
