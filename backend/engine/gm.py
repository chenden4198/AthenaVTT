from __future__ import annotations

from dataclasses import fields, replace
from typing import assert_never

from frozendict import frozendict

from backend.engine.intents import (
    ApplyEffectOp,
    EngineError,
    GameEvent,
    GMOverrideEvent,
    GMOverrideIntent,
    GMOverrideOp,
    PatchResourcesOp,
    RemoveEffectOp,
    SetActivationsOp,
    SetNextTeamOp,
)
from backend.engine.models import (
    ActiveEffect,
    CombatState,
    EntityResources,
    TurnPhase,
)
from backend.engine.ops import apply_ops
from backend.engine.registry import EngineContext
from backend.engine.stack import drain_stack

_RESOURCE_FIELDS: frozenset[str] = frozenset(
    f.name for f in fields(EntityResources)
)


def handle_gm_override(
    state: CombatState,
    intent: GMOverrideIntent,
    ctx: EngineContext,
    events: list[GameEvent],
) -> CombatState:
    op = intent.operation
    match op:
        case GMOverrideOp.SET_RESOURCE:
            if intent.target_entity_id is None:
                raise EngineError("set_resource requires target_entity_id")
            updates: dict[str, int] = {}
            for k, v in intent.payload.items():
                if k not in _RESOURCE_FIELDS:
                    raise EngineError(f"Unknown resource field '{k}'")
                if not isinstance(v, int) or isinstance(v, bool):
                    raise EngineError(
                        f"set_resource field '{k}' requires int value, got {type(v).__name__}"
                    )
                updates[k] = v
            state = apply_ops(
                state,
                (PatchResourcesOp(intent.target_entity_id, frozendict(updates)),),
                events,
                ctx=ctx,
            )
        case GMOverrideOp.ADD_EFFECT:
            if intent.target_entity_id is None:
                raise EngineError("add_effect requires target_entity_id")
            effect = intent.payload.get("effect")
            if not isinstance(effect, ActiveEffect):
                raise EngineError("add_effect requires payload['effect']")
            state = apply_ops(
                state,
                (ApplyEffectOp(intent.target_entity_id, effect),),
                events,
                ctx=ctx,
            )
        case GMOverrideOp.REMOVE_EFFECT:
            if intent.target_entity_id is None:
                raise EngineError("remove_effect requires target_entity_id")
            effect_id = intent.payload.get("effect_id")
            if not isinstance(effect_id, str):
                raise EngineError("remove_effect requires payload['effect_id']")
            state = apply_ops(
                state,
                (
                    RemoveEffectOp(
                        intent.target_entity_id, effect_id, reason="gm_override"
                    ),
                ),
                events,
                ctx=ctx,
            )
        case GMOverrideOp.SET_ACTIVATIONS:
            if intent.target_entity_id is None:
                raise EngineError("set_activations requires target_entity_id")
            count = intent.payload.get("count")
            if not isinstance(count, int) or isinstance(count, bool):
                raise EngineError("set_activations requires int payload['count']")
            state = apply_ops(
                state,
                (SetActivationsOp(intent.target_entity_id, count),),
                events,
                ctx=ctx,
            )
        case GMOverrideOp.SET_NEXT_TEAM:
            team = intent.payload.get("team")
            if team is not None and (not isinstance(team, int) or isinstance(team, bool)):
                raise EngineError("set_next_team requires int or None payload['team']")
            state = apply_ops(state, (SetNextTeamOp(team),), events, ctx=ctx)
        case GMOverrideOp.FORCE_END_TURN:
            state = replace(state, resolution_stack=(), pending_prompt=None)
            if state.active_turn is not None:
                state = replace(
                    state,
                    active_turn=replace(
                        state.active_turn,
                        phase=TurnPhase.END,
                        turn_end_dispatched=True,
                    ),
                )
            state = drain_stack(state, ctx, events)
        case GMOverrideOp.CUSTOM_NOTE:
            pass
        case _:
            assert_never(op)

    events.append(
        GMOverrideEvent(
            operation=op,
            target_entity_id=intent.target_entity_id,
            note=intent.note,
        )
    )
    return state
