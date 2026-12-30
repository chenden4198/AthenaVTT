from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import assert_never

from frozendict import frozendict

from backend.engine.derive import derive_turn_budget
from backend.engine.intents import (
    ActionCompletedEvent,
    ActionStartedEvent,
    CombatEndedEvent,
    GameEvent,
    MoveCompletedEvent,
    MoveStepEvent,
    PromptOpenedEvent,
    TriggerFiredEvent,
)
from backend.engine.models import (
    ActionCost,
    ActionFrame,
    ActionStage,
    ChoiceFrame,
    CombatPhase,
    CombatState,
    EntityId,
    MoveFrame,
    MoveStage,
    PendingPrompt,
    PromptKind,
    PromptOption,
    ReactionGrant,
    TimingWindowFrame,
    TriggerEntry,
    TriggerTiming,
    TurnPhase,
    TurnSpent,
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


@dataclass(frozen=True, slots=True)
class _EligibleReaction:
    reaction_key: str
    entity_id: EntityId
    entity_name: str
    grant: ReactionGrant


def _find_eligible_reactions(
    state: CombatState,
    timing: TriggerTiming,
    payload: Mapping[str, object],
    ctx: EngineContext,
    *,
    handled_keys: frozenset[str] = frozenset(),
) -> tuple[_EligibleReaction, ...]:
    eligible: list[_EligibleReaction] = []
    for entity in state.entities.values():
        if entity.destroyed:
            continue
        budget = derive_turn_budget(state, entity.id, ctx)
        reactions_used = (
            state.active_turn.reactions_used_by_actor.get(entity.id, 0)
            if state.active_turn is not None
            else 0
        )
        if reactions_used >= budget.reactions_per_turn:
            continue
        if ActionCost.REACTION in budget.blocked_costs:
            continue

        for grant in entity.granted_reactions:
            rkey = f"reaction:{entity.id}:{grant.grant_id}"
            if rkey in handled_keys:
                continue
            if grant.action_id in budget.blocked_actions:
                continue
            if grant.uses_remaining is not None and grant.uses_remaining <= 0:
                continue
            if (
                grant.max_uses_per_round is not None
                and grant.uses_since_last_turn >= grant.max_uses_per_round
            ):
                continue

            defn = ctx.actions.get(grant.action_id)
            if defn is None:
                continue
            effective_timing = (
                grant.trigger_timing
                if grant.trigger_timing is not None
                else defn.reaction_timing
            )
            if effective_timing != timing:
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

            eligible.append(
                _EligibleReaction(
                    reaction_key=rkey,
                    entity_id=entity.id,
                    entity_name=entity.name,
                    grant=grant,
                )
            )
    return tuple(eligible)


def maybe_push_timing_window(
    state: CombatState,
    timing: TriggerTiming,
    payload: Mapping[str, object],
    ctx: EngineContext,
    *,
    triggering_actor_id: EntityId | None = None,
) -> CombatState:
    frozen = frozendict(payload)
    triggers = ctx.hooks.matching_triggers(state, timing, frozen, ctx)
    reactions = _find_eligible_reactions(state, timing, frozen, ctx)
    if not triggers and not reactions:
        return state
    seq, state = alloc_seq(state)
    frame = TimingWindowFrame(
        frame_seq=seq,
        timing=timing,
        payload=frozen,
        triggering_actor_id=triggering_actor_id,
    )
    return push_frame(state, frame)


def execute_single_trigger(
    state: CombatState,
    trigger: TriggerEntry,
    payload: Mapping[str, object],
    ctx: EngineContext,
    events: list[GameEvent],
    *,
    executing_frame_seq: int | None = None,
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
    return apply_ops(
        state, ops, events, executing_frame_seq=executing_frame_seq, ctx=ctx
    )


def _select_timing_bucket(
    state: CombatState,
    triggers: tuple[TriggerEntry, ...],
    reactions: tuple[_EligibleReaction, ...],
) -> tuple[tuple[TriggerEntry, ...], tuple[_EligibleReaction, ...], bool]:
    if state.active_turn is not None:
        active_set = frozenset(state.active_turn.actor_ids)
        other_triggers = tuple(
            t for t in triggers if t.source_entity_id not in active_set
        )
        other_reactions = tuple(
            r for r in reactions if r.entity_id not in active_set
        )
        if other_triggers or other_reactions:
            chosen_triggers = other_triggers
            chosen_reactions = other_reactions
            is_other_bucket = True
        else:
            chosen_triggers = triggers
            chosen_reactions = reactions
            is_other_bucket = False
    else:
        chosen_triggers = triggers
        chosen_reactions = reactions
        is_other_bucket = True

    priorities = [t.priority for t in chosen_triggers]
    if chosen_reactions:
        priorities.append(0)
    max_priority = max(priorities)

    bucket_triggers = tuple(
        t for t in chosen_triggers if t.priority == max_priority
    )
    bucket_reactions = chosen_reactions if max_priority == 0 else ()
    return bucket_triggers, bucket_reactions, is_other_bucket


def _open_prompt(
    state: CombatState,
    frame: TimingWindowFrame | ChoiceFrame,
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
        PromptOpenedEvent(prompt_id=prompt_id, kind=kind, title=title)
    )
    return state, True


def _step_timing_window(
    state: CombatState,
    frame: TimingWindowFrame,
    ctx: EngineContext,
    events: list[GameEvent],
) -> tuple[CombatState, bool]:
    resolved_set = frozenset(frame.resolved_trigger_ids)
    triggers = tuple(
        t
        for t in ctx.hooks.matching_triggers(state, frame.timing, frame.payload, ctx)
        if t.hook_id not in resolved_set
    )
    handled_set = frozenset(frame.handled_reaction_keys)
    reactions = _find_eligible_reactions(
        state, frame.timing, frame.payload, ctx, handled_keys=handled_set
    )

    if not triggers and not reactions:
        _, state = pop_frame(state)
        return state, False

    bucket_triggers, bucket_reactions, is_other_bucket = _select_timing_bucket(
        state, triggers, reactions
    )

    if len(bucket_triggers) == 1 and not bucket_reactions:
        chosen = bucket_triggers[0]
        state = replace_top_frame(
            state,
            replace(
                frame,
                resolved_trigger_ids=(*frame.resolved_trigger_ids, chosen.hook_id),
                awaiting_prompt_id=None,
            ),
        )
        state = execute_single_trigger(
            state,
            chosen,
            frame.payload,
            ctx,
            events,
            executing_frame_seq=frame.frame_seq,
        )
        return state, False

    if not bucket_reactions:
        prompt_id = (
            f"order_{frame.frame_seq}_{len(frame.resolved_trigger_ids)}_"
            f"{len(frame.handled_reaction_keys)}"
        )
        options = tuple(
            PromptOption(
                choice_id=t.hook_id,
                label=t.label or t.hook_id,
                actor_id=t.source_entity_id,
                payload=frozendict(
                    {
                        "entry_kind": "trigger",
                        "hook_id": t.hook_id,
                        "is_other_bucket": is_other_bucket,
                    }
                ),
            )
            for t in bucket_triggers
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

    prompt_id = (
        f"reaction_{frame.frame_seq}_{len(frame.resolved_trigger_ids)}_"
        f"{len(frame.handled_reaction_keys)}"
    )
    reaction_options = tuple(
        PromptOption(
            choice_id=r.reaction_key,
            label=f"{r.entity_name}: {r.grant.name}",
            actor_id=r.entity_id,
            action_id=r.grant.action_id,
            payload=frozendict(
                {
                    "entry_kind": "reaction",
                    "grant_id": r.grant.grant_id,
                    "reaction_key": r.reaction_key,
                }
            ),
        )
        for r in bucket_reactions
    )
    trigger_options = tuple(
        PromptOption(
            choice_id=t.hook_id,
            label=t.label or t.hook_id,
            actor_id=t.source_entity_id,
            payload=frozendict(
                {
                    "entry_kind": "trigger",
                    "hook_id": t.hook_id,
                    "is_other_bucket": is_other_bucket,
                }
            ),
        )
        for t in bucket_triggers
    )
    pass_option = PromptOption(choice_id="pass", label="Decline Reaction")
    options = (*reaction_options, *trigger_options, pass_option)

    allowed_list: list[EntityId] = [r.entity_id for r in bucket_reactions]
    if not is_other_bucket and state.active_turn is not None:
        allowed_list.extend(state.active_turn.actor_ids)
    allowed = tuple(dict.fromkeys(allowed_list))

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
        case ActionStage.BEFORE:
            events.append(
                ActionStartedEvent(
                    actor_id=frame.actor_id,
                    action_id=frame.action_id,
                    cost=frame.cost,
                    target_ids=frame.target_ids,
                )
            )
            state = replace_top_frame(
                state, replace(frame, stage=ActionStage.EXECUTE)
            )
            payload = {
                "actor_id": frame.actor_id,
                "action_id": frame.action_id,
                "target_ids": frame.target_ids,
                "cost": frame.cost,
            }
            return maybe_push_timing_window(
                state,
                TriggerTiming.BEFORE_ACTION,
                payload,
                ctx,
                triggering_actor_id=frame.actor_id,
            )

        case ActionStage.EXECUTE:
            state = replace_top_frame(
                state, replace(frame, stage=ActionStage.AFTER)
            )
            actor = require_entity(state, frame.actor_id)
            budget = derive_turn_budget(state, frame.actor_id, ctx)
            if (
                frame.cancelled
                or actor.destroyed
                or frame.cost in budget.blocked_costs
                or frame.action_id in budget.blocked_actions
            ):
                if not frame.cancelled:
                    state = replace_top_frame(
                        state,
                        replace(frame, stage=ActionStage.AFTER, cancelled=True),
                    )
                return state
            defn = ctx.actions.require(frame.action_id)
            exec_payload = frozendict(
                {
                    **frame.payload,
                    "target_ids": frame.target_ids,
                    "cost": frame.cost,
                }
            )
            ops = defn.handler(state, frame.actor_id, exec_payload, ctx)
            return apply_ops(
                state,
                ops,
                events,
                executing_frame_seq=frame.frame_seq,
                ctx=ctx,
            )

        case ActionStage.AFTER:
            _, state = pop_frame(state)
            events.append(
                ActionCompletedEvent(
                    actor_id=frame.actor_id,
                    action_id=frame.action_id,
                    cancelled=frame.cancelled,
                )
            )
            if not frame.cancelled and not frame.is_reaction:
                state = debit_action_grant_use(
                    state,
                    frame.actor_id,
                    frame.action_id,
                )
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
            return maybe_push_timing_window(
                state,
                TriggerTiming.AFTER_ACTION,
                payload,
                ctx,
                triggering_actor_id=frame.actor_id,
            )

        case _:
            assert_never(frame.stage)


def _resolve_linked_movers(
    state: CombatState, frame: MoveFrame, ctx: EngineContext
) -> tuple[EntityId, ...]:
    linked: list[EntityId] = []
    seen: set[EntityId] = {frame.actor_id}
    for existing_id in frame.linked_actor_ids:
        if existing_id in seen:
            continue
        ent = state.entities.get(existing_id)
        if ent is not None and not ent.destroyed:
            seen.add(existing_id)
            linked.append(existing_id)
    for hook in ctx.hooks.linked_mover_hooks:
        for linked_id in hook(state, frame.actor_id, ctx):
            if linked_id in seen:
                continue
            ent = state.entities.get(linked_id)
            if ent is not None and not ent.destroyed:
                seen.add(linked_id)
                linked.append(linked_id)
    return tuple(linked)


def _step_move_frame(
    state: CombatState,
    frame: MoveFrame,
    ctx: EngineContext,
    events: list[GameEvent],
) -> CombatState:
    actor = require_entity(state, frame.actor_id)
    match frame.stage:
        case MoveStage.BEFORE:
            linked_ids = _resolve_linked_movers(state, frame, ctx)
            state = replace_top_frame(
                state,
                replace(frame, stage=MoveStage.STEP),
            )
            payload = {
                "actor_id": frame.actor_id,
                "path": frame.path,
                "involuntary": frame.involuntary,
                "linked_actor_ids": linked_ids,
            }
            return maybe_push_timing_window(
                state,
                TriggerTiming.BEFORE_MOVE_START,
                payload,
                ctx,
                triggering_actor_id=frame.actor_id,
            )

        case MoveStage.STEP:
            if frame.step_index >= len(frame.path):
                return replace_top_frame(
                    state, replace(frame, stage=MoveStage.AFTER)
                )

            budget = derive_turn_budget(state, frame.actor_id, ctx)
            spent = (
                state.active_turn.spent_by_actor.get(frame.actor_id, TurnSpent())
                if state.active_turn is not None
                else TurnSpent()
            )
            voluntary_blocked = not frame.involuntary and (
                not budget.can_move
                or budget.standard_moves <= 0
                or (spent.movement_spent + frame.spaces_moved) >= budget.move_spaces
            )
            if frame.cancelled or actor.destroyed or voluntary_blocked:
                return replace_top_frame(
                    state,
                    replace(frame, cancelled=True, stage=MoveStage.AFTER),
                )

            target_pos = frame.path[frame.step_index]
            if not ctx.spatial.can_enter_space(state, frame.actor_id, target_pos):
                return replace_top_frame(
                    state,
                    replace(frame, cancelled=True, stage=MoveStage.AFTER),
                )

            old_pos = actor.position
            linked_ids = _resolve_linked_movers(state, frame, ctx)
            state = update_entity(
                state, frame.actor_id, replace(actor, position=target_pos)
            )
            for linked_id in linked_ids:
                linked_ent = state.entities[linked_id]
                state = update_entity(
                    state,
                    linked_id,
                    replace(linked_ent, position=target_pos),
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
                "linked_actor_ids": linked_ids,
            }
            return maybe_push_timing_window(
                state,
                TriggerTiming.ON_STEP_ENTER,
                step_payload,
                ctx,
                triggering_actor_id=frame.actor_id,
            )

        case MoveStage.AFTER:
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
            return maybe_push_timing_window(
                state,
                TriggerTiming.AFTER_MOVE,
                after_payload,
                ctx,
                triggering_actor_id=frame.actor_id,
            )

        case _:
            assert_never(frame.stage)


def _maybe_end_combat(
    state: CombatState, ctx: EngineContext, events: list[GameEvent]
) -> tuple[CombatState, bool]:
    if ctx.hooks.should_end_combat is None:
        return state, False
    end_reason = ctx.hooks.should_end_combat(state, ctx)
    if end_reason is None:
        return state, False
    state = replace(
        state,
        phase=CombatPhase.ENDED,
        active_turn=None,
        paused_turns=(),
        resolution_stack=(),
        pending_prompt=None,
    )
    events.append(CombatEndedEvent(combat_id=state.combat_id, reason=end_reason))
    return state, True


def drain_stack(
    state: CombatState, ctx: EngineContext, events: list[GameEvent]
) -> CombatState:
    while True:
        while state.resolution_stack:
            top = state.resolution_stack[-1]
            match top:
                case TimingWindowFrame():
                    state, paused = _step_timing_window(state, top, ctx, events)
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

        active_turn = state.active_turn
        if active_turn is not None:
            if active_turn.phase == TurnPhase.START:
                if not active_turn.turn_start_dispatched:
                    active_turn = replace(
                        active_turn, turn_start_dispatched=True
                    )
                    state = replace(state, active_turn=active_turn)
                    state = maybe_push_timing_window(
                        state,
                        TriggerTiming.ON_TURN_START,
                        {"actor_ids": active_turn.actor_ids},
                        ctx,
                        triggering_actor_id=active_turn.actor_ids[0],
                    )
                    if state.resolution_stack:
                        continue
                state = replace(
                    state,
                    active_turn=replace(active_turn, phase=TurnPhase.ACTIVE),
                )
            elif active_turn.phase == TurnPhase.END:
                if not active_turn.turn_end_dispatched:
                    active_turn = replace(
                        active_turn, turn_end_dispatched=True
                    )
                    state = replace(state, active_turn=active_turn)
                    state = maybe_push_timing_window(
                        state,
                        TriggerTiming.ON_TURN_END,
                        {"actor_ids": active_turn.actor_ids},
                        ctx,
                        triggering_actor_id=active_turn.actor_ids[0],
                    )
                    if state.resolution_stack:
                        continue
                was_paused_restore = bool(state.paused_turns)
                state, end_events = finish_turn(state)
                events.extend(end_events)
                if (
                    not was_paused_restore
                    and not state.paused_turns
                    and state.phase == CombatPhase.AWAITING_TURN
                ):
                    state, ended = _maybe_end_combat(state, ctx, events)
                    if ended:
                        return state
                if state.phase == CombatPhase.ROUND_END:
                    state = maybe_push_timing_window(
                        state,
                        TriggerTiming.ON_ROUND_END,
                        {"round_number": state.round_number},
                        ctx,
                    )
                    continue
                if state.resolution_stack or (
                    state.active_turn is not None
                    and state.active_turn.phase != TurnPhase.ACTIVE
                ):
                    continue

        if state.phase == CombatPhase.ROUND_END:
            state, ended = _maybe_end_combat(state, ctx, events)
            if ended:
                return state
            state, round_events = advance_to_next_round(state)
            events.extend(round_events)
            state = maybe_push_timing_window(
                state,
                TriggerTiming.ON_ROUND_START,
                {"round_number": state.round_number},
                ctx,
            )
            if state.resolution_stack:
                continue

        return state
