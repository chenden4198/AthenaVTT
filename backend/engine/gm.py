from __future__ import annotations

from dataclasses import fields, replace
from typing import assert_never

from backend.engine.intents import (
    ApplyEffectOp,
    EngineError,
    GMOverrideEvent,
    GMOverrideIntent,
    GameEvent,
    PatchResourcesOp,
    RemoveEffectOp,
    SetNextSideOp,
    UpdateActivationsOp,
)
from backend.engine.models import (
    ActiveEffect,
    CombatState,
    EntityResources,
    Faction,
    TurnPhase,
    freeze_map,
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
        case "set_resource":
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
                (PatchResourcesOp(intent.target_entity_id, freeze_map(updates)),),
                events,
            )
        case "add_effect":
            if intent.target_entity_id is None:
                raise EngineError("add_effect requires target_entity_id")
            effect = intent.payload.get("effect")
            if not isinstance(effect, ActiveEffect):
                raise EngineError("add_effect requires payload['effect']")
            state = apply_ops(
                state,
                (ApplyEffectOp(intent.target_entity_id, effect),),
                events,
            )
        case "remove_effect":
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
            )
        case "set_activations":
            if intent.target_entity_id is None:
                raise EngineError("set_activations requires target_entity_id")
            count = intent.payload.get("count")
            if not isinstance(count, int) or isinstance(count, bool):
                raise EngineError("set_activations requires int payload['count']")
            state = apply_ops(
                state,
                (UpdateActivationsOp(intent.target_entity_id, set_to=count),),
                events,
            )
        case "set_next_side":
            side = intent.payload.get("side")
            if not isinstance(side, (Faction, str)):
                raise EngineError("set_next_side requires payload['side']")
            try:
                faction = Faction(side)
            except ValueError as exc:
                raise EngineError(f"Invalid faction '{side}'") from exc
            state = apply_ops(state, (SetNextSideOp(faction),), events)
        case "force_end_turn":
            state = replace(state, resolution_stack=(), pending_prompt=None)
            if state.active_turn is not None:
                state = replace(
                    state,
                    active_turn=replace(state.active_turn, phase=TurnPhase.END),
                )
                state = drain_stack(state, ctx, events)
        case "custom_note":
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
