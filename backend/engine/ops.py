from __future__ import annotations

from dataclasses import replace
from typing import assert_never

from backend.engine.intents import (
    ApplyEffectOp,
    CancelParentFrameOp,
    EffectAppliedEvent,
    EffectExpiredEvent,
    EmitEventOp,
    EngineError,
    EngineOp,
    GameEvent,
    PatchEntityFlagsOp,
    PatchResourcesOp,
    PushFrameOp,
    RemoveEffectOp,
    SetNextSideOp,
    TransformStateOp,
    UpdateActivationsOp,
)
from backend.engine.models import (
    ActionCost,
    ActionFrame,
    ActionId,
    ActiveEffect,
    CombatEntity,
    CombatState,
    EntityId,
    MoveFrame,
    ResolutionFrame,
    TurnSpent,
    freeze_map,
)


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
    entities = dict(state.entities)
    entities[entity_id] = entity
    return replace(state, entities=freeze_map(entities))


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

    spent_map = dict(turn.spent_by_actor)
    spent_map[actor_id] = new_spent
    return replace(
        state,
        active_turn=replace(turn, spent_by_actor=freeze_map(spent_map)),
    )


def debit_action_grant_use(
    state: CombatState, actor_id: EntityId, action_id: ActionId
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
) -> CombatState:
    for op in ops:
        match op:
            case ApplyEffectOp():
                entity = require_entity(state, op.entity_id)
                new_effects = (*entity.active_effects, op.effect)
                state = update_entity(
                    state, op.entity_id, replace(entity, active_effects=new_effects)
                )
                events.append(
                    EffectAppliedEvent(
                        entity_id=op.entity_id,
                        effect_id=op.effect.effect_id,
                        name=op.effect.name,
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
                state = push_frame(state, op.frame)
            case CancelParentFrameOp():
                stack = list(state.resolution_stack)
                # Cancel nearest ActionFrame or MoveFrame below the top frame
                for idx in range(len(stack) - 2, -1, -1):
                    candidate = stack[idx]
                    if isinstance(candidate, (ActionFrame, MoveFrame)):
                        stack[idx] = replace(candidate, cancelled=True)
                        break
                state = replace(state, resolution_stack=tuple(stack))
            case EmitEventOp():
                events.append(op.event)
            case UpdateActivationsOp():
                require_entity(state, op.entity_id)
                acts = dict(state.activations_remaining)
                cur = acts.get(op.entity_id, 0)
                if op.set_to is not None:
                    acts[op.entity_id] = max(0, op.set_to)
                elif op.delta is not None:
                    acts[op.entity_id] = max(0, cur + op.delta)
                state = replace(state, activations_remaining=freeze_map(acts))
            case SetNextSideOp():
                state = replace(state, next_side=op.side)
            case TransformStateOp():
                state = op.fn(state)
            case _:
                assert_never(op)
    return state
