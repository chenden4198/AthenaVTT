from __future__ import annotations

from dataclasses import replace
from typing import assert_never

from frozendict import frozendict

from backend.engine.intents import (
    AdjustActivationsOp,
    ApplyEffectOp,
    CancelParentFrameOp,
    EffectAppliedEvent,
    EffectExpiredEvent,
    EmitEventOp,
    EndTurnOp,
    EngineError,
    EngineOp,
    GameEvent,
    InterruptTurnOp,
    PatchEntityFlagsOp,
    PatchResourcesOp,
    PushFrameOp,
    RemoveEffectOp,
    SetActivationsOp,
    SetNextTeamOp,
    TransformStateOp,
)
from backend.engine.models import (
    ActionCost,
    ActionFrame,
    ActionId,
    ActionStage,
    ActiveEffect,
    ChoiceFrame,
    CombatEntity,
    CombatPhase,
    CombatState,
    EntityId,
    MoveFrame,
    MoveStage,
    PausedTurn,
    ResolutionFrame,
    TimingWindowFrame,
    TurnPhase,
    TurnSpent,
)
from backend.engine.registry import EngineContext
from backend.engine.scheduler import begin_turn


def alloc_seq(state: CombatState) -> tuple[int, CombatState]:
    seq = state.next_frame_seq
    return seq, replace(state, next_frame_seq=seq + 1)


def push_frame(state: CombatState, frame: ResolutionFrame) -> CombatState:
    return replace(state, resolution_stack=(*state.resolution_stack, frame))


def pop_frame(state: CombatState) -> tuple[ResolutionFrame, CombatState]:
    if not state.resolution_stack:
        raise IndexError("Cannot pop from empty resolution_stack")
    top = state.resolution_stack[-1]
    return top, replace(state, resolution_stack=state.resolution_stack[:-1])


def replace_top_frame(
    state: CombatState, frame: ResolutionFrame
) -> CombatState:
    if not state.resolution_stack:
        raise IndexError("Cannot replace top of empty resolution_stack")
    return replace(state, resolution_stack=(*state.resolution_stack[:-1], frame))


def require_entity(state: CombatState, entity_id: EntityId) -> CombatEntity:
    entity = state.entities.get(entity_id)
    if entity is None:
        raise EngineError(f"Unknown entity '{entity_id}'")
    return entity


def update_entity(
    state: CombatState, entity_id: EntityId, entity: CombatEntity
) -> CombatState:
    return replace(
        state, entities=frozendict({**state.entities, entity_id: entity})
    )


def debit_turn_spent(
    state: CombatState,
    actor_id: EntityId,
    *,
    cost: ActionCost | None = None,
    action_id: str | None = None,
    spaces_moved: int = 0,
) -> CombatState:
    turn = state.active_turn
    if turn is None or actor_id not in turn.actor_ids:
        return state

    spent = turn.spent_by_actor.get(actor_id, TurnSpent())
    new_spent = spent

    if spaces_moved > 0:
        new_spent = replace(
            new_spent,
            standard_moves=max(new_spent.standard_moves, 1),
            movement_spent=new_spent.movement_spent + spaces_moved,
            has_acted_or_moved=True,
        )

    if cost is not None:
        match cost:
            case ActionCost.QUICK:
                new_spent = replace(
                    new_spent,
                    quick_actions=new_spent.quick_actions + 1,
                    has_acted_or_moved=True,
                )
            case ActionCost.FULL:
                new_spent = replace(
                    new_spent,
                    full_actions=new_spent.full_actions + 1,
                    has_acted_or_moved=True,
                )
            case ActionCost.OVERCHARGE:
                new_spent = replace(
                    new_spent,
                    overcharges_used=new_spent.overcharges_used + 1,
                    has_acted_or_moved=True,
                )
            case ActionCost.PROTOCOL:
                if action_id is not None:
                    new_spent = replace(
                        new_spent,
                        protocols_used=(*new_spent.protocols_used, action_id),
                    )
            case ActionCost.FREE:
                new_spent = replace(new_spent, has_acted_or_moved=True)
            case ActionCost.REACTION:
                pass

    if action_id is not None and cost != ActionCost.PROTOCOL:
        new_spent = replace(
            new_spent,
            actions_used=(*new_spent.actions_used, action_id),
        )

    return replace(
        state,
        active_turn=replace(
            turn,
            spent_by_actor=frozendict({**turn.spent_by_actor, actor_id: new_spent}),
        ),
    )


def debit_action_grant_use(
    state: CombatState,
    actor_id: EntityId,
    action_id: ActionId,
) -> CombatState:
    entity = state.entities.get(actor_id)
    if entity is None:
        return state

    grants = list(entity.granted_actions)
    for idx, grant in enumerate(grants):
        if (
            grant.action_id == action_id
            and grant.uses_remaining is not None
            and grant.uses_remaining > 0
        ):
            grants[idx] = replace(grant, uses_remaining=grant.uses_remaining - 1)
            return update_entity(
                state, actor_id, replace(entity, granted_actions=tuple(grants))
            )
    return state


def apply_ops(
    state: CombatState,
    ops: tuple[EngineOp, ...],
    events: list[GameEvent],
    *,
    executing_frame_seq: int | None = None,
    ctx: EngineContext | None = None,
) -> CombatState:
    for op in ops:
        match op:
            case ApplyEffectOp():
                entity = require_entity(state, op.entity_id)
                effect = op.effect
                if not isinstance(effect.data, frozendict):
                    effect = replace(effect, data=frozendict(effect.data))
                new_effects = (*entity.active_effects, effect)
                state = update_entity(
                    state, op.entity_id, replace(entity, active_effects=new_effects)
                )
                events.append(
                    EffectAppliedEvent(
                        entity_id=op.entity_id,
                        effect_id=effect.effect_id,
                        name=effect.name,
                    )
                )
            case RemoveEffectOp():
                entity = require_entity(state, op.entity_id)
                kept: list[ActiveEffect] = []
                for eff in entity.active_effects:
                    if eff.effect_id == op.effect_id:
                        events.append(
                            EffectExpiredEvent(
                                entity_id=op.entity_id,
                                effect_id=eff.effect_id,
                                name=eff.name,
                                reason=op.reason,
                            )
                        )
                    else:
                        kept.append(eff)
                state = update_entity(
                    state, op.entity_id, replace(entity, active_effects=tuple(kept))
                )
            case PatchResourcesOp():
                entity = require_entity(state, op.entity_id)
                new_res = replace(entity.resources, **op.updates)
                state = update_entity(
                    state, op.entity_id, replace(entity, resources=new_res)
                )
            case PatchEntityFlagsOp():
                entity = require_entity(state, op.entity_id)
                new_flags = (entity.flags | op.add) - op.remove
                state = update_entity(
                    state, op.entity_id, replace(entity, flags=new_flags)
                )
            case PushFrameOp():
                frame = op.frame
                if frame.frame_seq <= 0:
                    seq, state = alloc_seq(state)
                    frame = replace(frame, frame_seq=seq)
                else:
                    state = replace(
                        state,
                        next_frame_seq=max(
                            state.next_frame_seq, frame.frame_seq + 1
                        ),
                    )
                if isinstance(
                    frame, (ActionFrame, TimingWindowFrame, ChoiceFrame)
                ) and not isinstance(frame.payload, frozendict):
                    frame = replace(frame, payload=frozendict(frame.payload))
                state = push_frame(state, frame)
            case CancelParentFrameOp():
                stack = list(state.resolution_stack)
                if executing_frame_seq is not None:
                    exec_idx = next(
                        (
                            i
                            for i, frame in enumerate(stack)
                            if frame.frame_seq == executing_frame_seq
                        ),
                        len(stack) - 1,
                    )
                else:
                    exec_idx = len(stack) - 1
                for idx in range(exec_idx - 1, -1, -1):
                    candidate = stack[idx]
                    if isinstance(candidate, (ActionFrame, MoveFrame)):
                        stack[idx] = replace(candidate, cancelled=True)
                        break
                state = replace(state, resolution_stack=tuple(stack))
            case EmitEventOp():
                events.append(op.event)
            case AdjustActivationsOp():
                require_entity(state, op.entity_id)
                cur = state.activations_remaining.get(op.entity_id, 0)
                new_acts = frozendict(
                    {**state.activations_remaining, op.entity_id: max(0, cur + op.delta)}
                )
                state = replace(state, activations_remaining=new_acts)
            case SetActivationsOp():
                require_entity(state, op.entity_id)
                new_acts = frozendict(
                    {**state.activations_remaining, op.entity_id: max(0, op.count)}
                )
                state = replace(state, activations_remaining=new_acts)
            case SetNextTeamOp():
                state = replace(state, next_team=op.team)
            case InterruptTurnOp():
                if ctx is None:
                    raise RuntimeError("InterruptTurnOp requires EngineContext")
                if state.active_turn is None:
                    raise EngineError(
                        "InterruptTurnOp requires an active turn to pause"
                    )
                paused = PausedTurn(
                    turn=state.active_turn,
                    saved_stack=state.resolution_stack,
                )
                state = replace(
                    state,
                    paused_turns=(*state.paused_turns, paused),
                    resolution_stack=(),
                    pending_prompt=None,
                    active_turn=None,
                    phase=CombatPhase.AWAITING_TURN,
                )
                state, turn_events = begin_turn(
                    state, op.actor_id, op.consume_activation, True, ctx
                )
                events.extend(turn_events)
            case EndTurnOp():
                if state.active_turn is not None:
                    active_actors = frozenset(state.active_turn.actor_ids)
                    new_stack = tuple(
                        replace(frame, cancelled=True)
                        if (
                            (
                                isinstance(frame, ActionFrame)
                                and frame.stage != ActionStage.AFTER
                                and frame.actor_id in active_actors
                            )
                            or (
                                isinstance(frame, MoveFrame)
                                and frame.stage != MoveStage.AFTER
                                and frame.actor_id in active_actors
                            )
                        )
                        else frame
                        for frame in state.resolution_stack
                    )
                    state = replace(
                        state,
                        active_turn=replace(state.active_turn, phase=TurnPhase.END),
                        resolution_stack=new_stack,
                    )
            case TransformStateOp():
                state = op.fn(state)
            case _:
                assert_never(op)
    return state
