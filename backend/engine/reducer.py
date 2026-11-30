from __future__ import annotations

from dataclasses import replace
from typing import assert_never

from backend.engine.derive import derive_legal_actions, derive_turn_budget
from backend.engine.gm import handle_gm_override
from backend.engine.intents import (
    CombatEndedEvent,
    CombatStartedEvent,
    EndCombatIntent,
    EndTurnIntent,
    EngineError,
    GMOverrideIntent,
    GMRewindIntent,
    GameEvent,
    Intent,
    MoveIntent,
    PromptResolvedEvent,
    ReactionTakenEvent,
    RespondPromptIntent,
    RoundStartedEvent,
    SelectTurnIntent,
    StartCombatIntent,
    UseActionIntent,
)
from backend.engine.models import (
    ActionCost,
    ActionFrame,
    ChoiceFrame,
    CombatPhase,
    CombatState,
    Faction,
    MoveFrame,
    ReactionWindowFrame,
    StepResult,
    TriggerQueueFrame,
    TriggerTiming,
    TurnPhase,
    TurnSpent,
    freeze_map,
)
from backend.engine.ops import (
    alloc_seq,
    apply_ops,
    pop_frame,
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
    maybe_push_triggers,
)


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
        case TriggerQueueFrame():
            idx = next(
                (
                    i
                    for i, t in enumerate(top.triggers)
                    if t.hook_id == intent.choice_id
                ),
                None,
            )
            if idx is None:
                raise RuntimeError(
                    f"Trigger '{intent.choice_id}' not found in TriggerQueueFrame"
                )
            chosen = top.triggers[idx]
            remaining = top.triggers[:idx] + top.triggers[idx + 1 :]
            state = replace_top_frame(
                state, replace(top, triggers=remaining, awaiting_prompt_id=None)
            )
            state = execute_single_trigger(
                state, chosen, top.payload, ctx, events
            )
            return drain_stack(state, ctx, events)

        case ReactionWindowFrame():
            _, state = pop_frame(state)
            if intent.choice_id == "pass":
                return drain_stack(state, ctx, events)

            if matching_opt.actor_id is None or matching_opt.action_id is None:
                raise RuntimeError("Reaction option missing actor_id or action_id")

            reactor = require_entity(state, matching_opt.actor_id)
            uses_map = dict(reactor.reaction_uses_since_last_turn)
            uses_map[matching_opt.action_id] = (
                uses_map.get(matching_opt.action_id, 0) + 1
            )
            reactor = replace(
                reactor,
                reactions_used_this_turn=reactor.reactions_used_this_turn + 1,
                reaction_uses_since_last_turn=freeze_map(uses_map),
            )
            state = update_entity(state, reactor.id, reactor)
            events.append(
                ReactionTakenEvent(
                    actor_id=reactor.id,
                    action_id=matching_opt.action_id,
                    timing=top.timing,
                )
            )
            seq, state = alloc_seq(state)
            merged_payload = {**top.payload, **intent.payload}
            action_frame = ActionFrame(
                frame_seq=seq,
                actor_id=reactor.id,
                action_id=matching_opt.action_id,
                cost=ActionCost.REACTION,
                payload=freeze_map(merged_payload),
                is_reaction=True,
            )
            state = push_frame(state, action_frame)
            return drain_stack(state, ctx, events)

        case ChoiceFrame():
            _, state = pop_frame(state)
            callback = ctx.hooks.choice_callbacks.get(top.callback_hook_id)
            if callback is None:
                raise KeyError(
                    f"Missing choice callback '{top.callback_hook_id}'"
                )
            ops = callback(state, matching_opt, intent.payload, ctx)
            state = apply_ops(state, ops, events)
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
        if isinstance(intent, (UseActionIntent, RespondPromptIntent)):
            if intent.roll_overrides:
                ctx.rng.set_overrides(intent.roll_overrides)

        match intent:
            case StartCombatIntent():
                if state.phase != CombatPhase.INIT:
                    raise EngineError(
                        f"Cannot start combat from phase {state.phase}"
                    )
                next_state = init_round(state, 1, Faction.ALLIED)
                events.append(CombatStartedEvent(combat_id=state.combat_id))
                events.append(
                    RoundStartedEvent(
                        round_number=1, starting_side=Faction.ALLIED
                    )
                )
                next_state = maybe_push_triggers(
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
                    intent.actor_ids,
                    intent.consume_activation,
                    intent.bypass_schedule,
                    ctx,
                )
                events.extend(turn_events)
                next_state = maybe_push_triggers(
                    next_state,
                    TriggerTiming.ON_TURN_START,
                    {"actor_ids": intent.actor_ids},
                    ctx,
                )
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
                    payload=intent.payload,
                )
                next_state = push_frame(next_state, frame)
                next_state = drain_stack(next_state, ctx, events)

            case MoveIntent():
                if (
                    state.phase != CombatPhase.IN_TURN
                    or state.active_turn is None
                ):
                    raise EngineError("Cannot move outside an active turn")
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
                next_state = maybe_push_triggers(
                    next_state,
                    TriggerTiming.ON_TURN_END,
                    {"actor_ids": state.active_turn.actor_ids},
                    ctx,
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
