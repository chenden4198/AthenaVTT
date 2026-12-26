from __future__ import annotations

from dataclasses import replace
from typing import assert_never

from frozendict import frozendict

from backend.engine.derive import derive_legal_actions, derive_turn_budget
from backend.engine.gm import handle_gm_override
from backend.engine.intents import (
    CombatEndedEvent,
    CombatStartedEvent,
    EndCombatIntent,
    EndTurnIntent,
    EngineError,
    GameEvent,
    GMOverrideIntent,
    GMRewindIntent,
    Intent,
    MoveIntent,
    PromptResolvedEvent,
    ReactionTakenEvent,
    RespondPromptIntent,
    RoundStartedEvent,
    SelectTurnIntent,
    StartCombatIntent,
    StepResult,
    UseActionIntent,
)
from backend.engine.models import (
    ActionCost,
    ActionFrame,
    ChoiceFrame,
    CombatPhase,
    CombatState,
    MoveFrame,
    PromptKind,
    TimingWindowFrame,
    TriggerEntry,
    TriggerTiming,
    TurnPhase,
    TurnSpent,
)
from backend.engine.ops import (
    alloc_seq,
    apply_ops,
    push_frame,
    replace_top_frame,
    require_entity,
    update_entity,
)
from backend.engine.registry import EngineContext
from backend.engine.scheduler import begin_turn, init_round
from backend.engine.stack import (
    drain_stack,
    execute_single_trigger,
    maybe_push_timing_window,
)


def _remove_frame_seq(state: CombatState, frame_seq: int) -> CombatState:
    new_stack = tuple(
        frame for frame in state.resolution_stack if frame.frame_seq != frame_seq
    )
    new_paused = tuple(
        replace(
            paused,
            saved_stack=tuple(
                frame for frame in paused.saved_stack if frame.frame_seq != frame_seq
            ),
        )
        for paused in state.paused_turns
    )
    return replace(state, resolution_stack=new_stack, paused_turns=new_paused)


def _handle_respond_prompt(
    state: CombatState,
    intent: RespondPromptIntent,
    ctx: EngineContext,
    events: list[GameEvent],
) -> CombatState:
    prompt = state.pending_prompt
    if prompt is None or prompt.prompt_id != intent.prompt_id:
        raise EngineError(f"No matching pending prompt '{intent.prompt_id}'")

    matching_opt = next(
        (opt for opt in prompt.options if opt.choice_id == intent.choice_id),
        None,
    )
    if matching_opt is None:
        raise EngineError(
            f"Invalid choice_id '{intent.choice_id}' for prompt '{prompt.prompt_id}'"
        )

    if prompt.gm_only:
        if not intent.as_gm:
            raise EngineError(
                f"Prompt '{prompt.prompt_id}' is GM-only; requires as_gm=True"
            )
    elif (
        prompt.allowed_actor_ids
        and not intent.as_gm
        and intent.actor_id not in prompt.allowed_actor_ids
    ):
        raise EngineError(
            f"Actor '{intent.actor_id}' is not allowed to respond to prompt '{prompt.prompt_id}'"
        )

    if (
        prompt.kind == PromptKind.REACTION
        and matching_opt.payload.get("entry_kind") == "reaction"
        and matching_opt.actor_id is not None
        and not intent.as_gm
        and intent.actor_id != matching_opt.actor_id
    ):
        raise EngineError(
            f"Actor '{intent.actor_id}' cannot choose reaction option belonging to '{matching_opt.actor_id}'"
        )

    if (
        matching_opt.payload.get("entry_kind") == "trigger"
        and matching_opt.payload.get("is_other_bucket") is True
        and not intent.as_gm
    ):
        raise EngineError(
            f"Trigger option '{intent.choice_id}' in other-character bucket requires as_gm=True"
        )

    state = replace(state, pending_prompt=None)
    events.append(
        PromptResolvedEvent(
            prompt_id=prompt.prompt_id,
            choice_id=intent.choice_id,
            actor_id=intent.actor_id,
        )
    )

    if not state.resolution_stack:
        return state

    top = state.resolution_stack[-1]
    match top:
        case TimingWindowFrame():
            if intent.choice_id == "pass":
                declined_keys: list[str] = []
                for opt in prompt.options:
                    if opt.payload.get("entry_kind") != "reaction":
                        continue
                    rkey = opt.payload.get("reaction_key")
                    if not isinstance(rkey, str):
                        continue
                    if intent.actor_id is not None and not intent.as_gm:
                        if opt.actor_id == intent.actor_id:
                            declined_keys.append(rkey)
                    else:
                        declined_keys.append(rkey)
                if not declined_keys:
                    raise EngineError(
                        f"Actor '{intent.actor_id}' has no reactions to decline in prompt '{prompt.prompt_id}'"
                    )
                handled = tuple(
                    dict.fromkeys((*top.handled_reaction_keys, *declined_keys))
                )
                state = replace_top_frame(
                    state,
                    replace(
                        top,
                        handled_reaction_keys=handled,
                        awaiting_prompt_id=None,
                    ),
                )
                return drain_stack(state, ctx, events)

            entry_kind = matching_opt.payload.get("entry_kind")
            if entry_kind == "trigger":
                hook_id = matching_opt.payload.get("hook_id")
                if not isinstance(hook_id, str):
                    raise RuntimeError("Trigger option missing hook_id")
                hook = ctx.hooks.get_trigger(hook_id)
                if hook is None:
                    raise RuntimeError(
                        f"Trigger '{hook_id}' not found in HookRegistry"
                    )
                trigger_entry = TriggerEntry(
                    hook_id=hook.hook_id,
                    timing=top.timing,
                    priority=hook.priority,
                    source_entity_id=hook.source_entity_id,
                    label=hook.label or hook.hook_id,
                    payload=top.payload,
                )
                state = replace_top_frame(
                    state,
                    replace(
                        top,
                        resolved_trigger_ids=(*top.resolved_trigger_ids, hook_id),
                        awaiting_prompt_id=None,
                    ),
                )
                state = execute_single_trigger(
                    state,
                    trigger_entry,
                    top.payload,
                    ctx,
                    events,
                    executing_frame_seq=top.frame_seq,
                )
                return drain_stack(state, ctx, events)

            if entry_kind == "reaction":
                if (
                    matching_opt.actor_id is None
                    or matching_opt.action_id is None
                ):
                    raise RuntimeError(
                        "Reaction option missing actor_id or action_id"
                    )
                grant_id = matching_opt.payload.get("grant_id")
                reaction_key = matching_opt.payload.get("reaction_key")
                if not isinstance(grant_id, str) or not isinstance(
                    reaction_key, str
                ):
                    raise RuntimeError(
                        "Reaction option missing grant_id or reaction_key"
                    )

                reactor = require_entity(state, matching_opt.actor_id)
                if reactor.destroyed:
                    raise EngineError(
                        f"Destroyed entity '{reactor.id}' cannot take reaction '{matching_opt.action_id}'"
                    )
                budget = derive_turn_budget(state, reactor.id, ctx)
                reactions_used = (
                    state.active_turn.reactions_used_by_actor.get(reactor.id, 0)
                    if state.active_turn is not None
                    else 0
                )
                if (
                    reactions_used >= budget.reactions_per_turn
                    or ActionCost.REACTION in budget.blocked_costs
                ):
                    raise EngineError(
                        f"Entity '{reactor.id}' has no reaction budget available"
                    )

                grants = list(reactor.granted_reactions)
                grant_idx = next(
                    (
                        idx
                        for idx, g in enumerate(grants)
                        if g.grant_id == grant_id
                    ),
                    None,
                )
                if grant_idx is None:
                    raise EngineError(
                        f"Reaction grant '{grant_id}' no longer exists on '{reactor.id}'"
                    )
                chosen_grant = grants[grant_idx]
                if (
                    chosen_grant.action_id != matching_opt.action_id
                    or chosen_grant.action_id in budget.blocked_actions
                    or (
                        chosen_grant.uses_remaining is not None
                        and chosen_grant.uses_remaining <= 0
                    )
                    or (
                        chosen_grant.max_uses_per_round is not None
                        and chosen_grant.uses_since_last_turn
                        >= chosen_grant.max_uses_per_round
                    )
                ):
                    raise EngineError(
                        f"Reaction '{chosen_grant.action_id}' is no longer eligible for '{reactor.id}'"
                    )
                defn = ctx.actions.get(chosen_grant.action_id)
                if (
                    defn is None
                    or (
                        defn.legality_predicate is not None
                        and not defn.legality_predicate(state, reactor.id, ctx)
                    )
                    or (
                        defn.reaction_predicate is not None
                        and not defn.reaction_predicate(
                            state, reactor.id, top.payload, ctx
                        )
                    )
                    or not all(
                        hook(state, reactor.id, chosen_grant, ctx)
                        for hook in ctx.hooks.action_filters
                    )
                ):
                    raise EngineError(
                        f"Reaction '{chosen_grant.action_id}' failed eligibility validation for '{reactor.id}'"
                    )

                new_uses_remaining = (
                    chosen_grant.uses_remaining - 1
                    if chosen_grant.uses_remaining is not None
                    else None
                )
                grants[grant_idx] = replace(
                    chosen_grant,
                    uses_since_last_turn=chosen_grant.uses_since_last_turn + 1,
                    uses_remaining=new_uses_remaining,
                )
                reactor = replace(reactor, granted_reactions=tuple(grants))
                state = update_entity(state, reactor.id, reactor)

                if state.active_turn is not None:
                    new_reactions_used = frozendict(
                        {
                            **state.active_turn.reactions_used_by_actor,
                            reactor.id: reactions_used + 1,
                        }
                    )
                    state = replace(
                        state,
                        active_turn=replace(
                            state.active_turn,
                            reactions_used_by_actor=new_reactions_used,
                        ),
                    )

                handled = tuple(
                    dict.fromkeys((*top.handled_reaction_keys, reaction_key))
                )
                state = replace_top_frame(
                    state,
                    replace(
                        top,
                        handled_reaction_keys=handled,
                        awaiting_prompt_id=None,
                    ),
                )
                events.append(
                    ReactionTakenEvent(
                        actor_id=reactor.id,
                        action_id=matching_opt.action_id,
                        timing=top.timing,
                    )
                )
                seq, state = alloc_seq(state)
                merged_payload = frozendict({**top.payload, **intent.payload})
                action_frame = ActionFrame(
                    frame_seq=seq,
                    actor_id=reactor.id,
                    action_id=matching_opt.action_id,
                    cost=ActionCost.REACTION,
                    payload=merged_payload,
                    is_reaction=True,
                    reaction_grant_id=grant_id,
                )
                state = push_frame(state, action_frame)
                return drain_stack(state, ctx, events)

            raise RuntimeError(
                f"Unknown TimingWindowFrame option entry_kind '{entry_kind}'"
            )

        case ChoiceFrame():
            callback = ctx.hooks.choice_callbacks.get(top.callback_hook_id)
            if callback is None:
                raise KeyError(
                    f"Missing choice callback '{top.callback_hook_id}'"
                )
            ops = callback(state, matching_opt, intent.payload, ctx)
            state = apply_ops(
                state, ops, events, executing_frame_seq=top.frame_seq, ctx=ctx
            )
            state = _remove_frame_seq(state, top.frame_seq)
            return drain_stack(state, ctx, events)

        case ActionFrame() | MoveFrame():
            return drain_stack(state, ctx, events)

        case _:
            assert_never(top)


def step(
    state: CombatState, intent: Intent, ctx: EngineContext
) -> StepResult:
    if isinstance(intent, GMRewindIntent):
        raise EngineError(
            "GMRewindIntent must be dispatched through CombatTimeline.dispatch"
        )

    if state.pending_prompt is not None and not isinstance(
        intent, (RespondPromptIntent, GMOverrideIntent, EndCombatIntent)
    ):
        raise EngineError(
            f"Cannot dispatch {type(intent).__name__} while prompt '{state.pending_prompt.prompt_id}' is pending"
        )

    events: list[GameEvent] = []
    next_state = state

    try:
        if (
            isinstance(intent, (UseActionIntent, RespondPromptIntent))
            and intent.roll_overrides
        ):
            ctx.rng.set_overrides(intent.roll_overrides)

        match intent:
            case StartCombatIntent():
                if state.phase != CombatPhase.INIT:
                    raise EngineError(
                        f"Cannot start combat from phase {state.phase}"
                    )
                next_state = init_round(state, 1)
                events.append(CombatStartedEvent(combat_id=state.combat_id))
                events.append(
                    RoundStartedEvent(
                        round_number=1, starting_team=next_state.next_team
                    )
                )
                next_state = maybe_push_timing_window(
                    next_state,
                    TriggerTiming.ON_ROUND_START,
                    {"round_number": 1},
                    ctx,
                )
                next_state = drain_stack(next_state, ctx, events)

            case EndCombatIntent():
                next_state = replace(
                    state,
                    phase=CombatPhase.ENDED,
                    active_turn=None,
                    paused_turns=(),
                    resolution_stack=(),
                    pending_prompt=None,
                )
                events.append(
                    CombatEndedEvent(
                        combat_id=state.combat_id, reason=intent.reason
                    )
                )

            case SelectTurnIntent():
                next_state, turn_events = begin_turn(
                    state,
                    intent.actor_id,
                    intent.consume_activation,
                    intent.bypass_schedule,
                    ctx,
                )
                events.extend(turn_events)
                next_state = drain_stack(next_state, ctx, events)

            case UseActionIntent():
                if (
                    state.phase != CombatPhase.IN_TURN
                    or state.active_turn is None
                ):
                    raise EngineError(
                        "Cannot use action outside an active turn"
                    )
                if intent.actor_id not in state.active_turn.actor_ids:
                    raise EngineError(
                        f"Entity '{intent.actor_id}' is not active in current turn"
                    )
                legal = derive_legal_actions(state, intent.actor_id, ctx)
                grant = next(
                    (g for g in legal if g.action_id == intent.action_id), None
                )
                if grant is None:
                    raise EngineError(
                        f"Action '{intent.action_id}' is not legal for '{intent.actor_id}'"
                    )
                ctx.actions.require(intent.action_id)
                seq, next_state = alloc_seq(state)
                frame = ActionFrame(
                    frame_seq=seq,
                    actor_id=intent.actor_id,
                    action_id=intent.action_id,
                    cost=grant.cost,
                    target_ids=intent.target_ids,
                    payload=frozendict(intent.payload),
                )
                next_state = push_frame(next_state, frame)
                next_state = drain_stack(next_state, ctx, events)

            case MoveIntent():
                if (
                    state.phase != CombatPhase.IN_TURN
                    or state.active_turn is None
                ):
                    raise EngineError("Cannot move outside an active turn")
                if not intent.path:
                    raise EngineError("MoveIntent path must not be empty")
                if not intent.involuntary:
                    if intent.actor_id not in state.active_turn.actor_ids:
                        raise EngineError(
                            f"Entity '{intent.actor_id}' is not active in current turn"
                        )
                    budget = derive_turn_budget(state, intent.actor_id, ctx)
                    if not budget.can_move or budget.standard_moves <= 0:
                        raise EngineError(
                            f"Entity '{intent.actor_id}' cannot move this turn"
                        )
                    spent = state.active_turn.spent_by_actor.get(
                        intent.actor_id, TurnSpent()
                    )
                    remaining_spaces = budget.move_spaces - spent.movement_spent
                    if len(intent.path) > remaining_spaces:
                        raise EngineError(
                            f"Move path length {len(intent.path)} exceeds remaining speed {remaining_spaces}"
                        )

                seq, next_state = alloc_seq(state)
                frame = MoveFrame(
                    frame_seq=seq,
                    actor_id=intent.actor_id,
                    path=intent.path,
                    involuntary=intent.involuntary,
                )
                next_state = push_frame(next_state, frame)
                next_state = drain_stack(next_state, ctx, events)

            case EndTurnIntent():
                if (
                    state.phase != CombatPhase.IN_TURN
                    or state.active_turn is None
                ):
                    raise EngineError("No active turn to end")
                if (
                    intent.actor_id is not None
                    and intent.actor_id not in state.active_turn.actor_ids
                ):
                    raise EngineError(
                        f"Entity '{intent.actor_id}' is not active in current turn"
                    )
                next_state = replace(
                    state,
                    active_turn=replace(state.active_turn, phase=TurnPhase.END),
                )
                next_state = drain_stack(next_state, ctx, events)

            case RespondPromptIntent():
                next_state = _handle_respond_prompt(
                    state, intent, ctx, events
                )

            case GMOverrideIntent():
                next_state = handle_gm_override(state, intent, ctx, events)

            case _:
                assert_never(intent)
    except Exception:
        ctx.rng.drain_records()
        raise

    dice_rolls = ctx.rng.drain_records()
    return StepResult(
        state=next_state,
        events=tuple(events),
        dice_rolls=dice_rolls,
        pending_prompt=next_state.pending_prompt,
    )
