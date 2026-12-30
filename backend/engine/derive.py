from __future__ import annotations

import math
from dataclasses import fields, replace

from backend.engine.intents import EngineError
from backend.engine.models import (
    ActionCost,
    ActionGrant,
    CombatEntity,
    CombatState,
    EntityId,
    EntityStats,
    ModStage,
    StatModifier,
    TurnBudget,
    TurnSpent,
)
from backend.engine.registry import EngineContext

_STAT_FIELDS: frozenset[str] = frozenset(f.name for f in fields(EntityStats))


def _require_entity(state: CombatState, entity_id: EntityId) -> CombatEntity:
    entity = state.entities.get(entity_id)
    if entity is None:
        raise EngineError(f"Unknown entity '{entity_id}'")
    return entity


def derive_flags(
    state: CombatState, entity_id: EntityId, ctx: EngineContext
) -> frozenset[str]:
    entity = _require_entity(state, entity_id)
    flags = set(entity.flags)
    for effect in entity.active_effects:
        flags |= effect.add_flags
        flags -= effect.remove_flags
    result = frozenset(flags)
    for hook in ctx.hooks.flag_modifiers:
        result = hook(state, entity_id, result, ctx)
    return result


def derive_stats(
    state: CombatState, entity_id: EntityId, ctx: EngineContext
) -> EntityStats:
    entity = _require_entity(state, entity_id)

    mods_by_stat: dict[str, list[StatModifier]] = {}
    for system in entity.systems:
        if system.destroyed:
            continue
        for mod in system.stat_modifiers:
            if mod.stat in _STAT_FIELDS:
                mods_by_stat.setdefault(mod.stat, []).append(mod)

    for effect in entity.active_effects:
        for mod in effect.stat_modifiers:
            if mod.stat in _STAT_FIELDS:
                mods_by_stat.setdefault(mod.stat, []).append(mod)

    for hook in ctx.hooks.stat_modifiers:
        for mod in hook(state, entity_id, ctx):
            if mod.stat in _STAT_FIELDS:
                mods_by_stat.setdefault(mod.stat, []).append(mod)

    resolved: dict[str, int | float] = {}
    for stat_name in _STAT_FIELDS:
        base_val: int | float = getattr(entity.base_stats, stat_name)
        mods = mods_by_stat.get(stat_name)
        if not mods:
            continue

        val: int | float = base_val
        for mod in mods:
            if mod.stage == ModStage.ADD:
                val = val + mod.value

        for mod in mods:
            if mod.stage == ModStage.MULTIPLY:
                raw = val * mod.value
                val = raw if stat_name == "size" else math.ceil(raw)

        for mod in mods:
            if mod.stage == ModStage.CAP:
                val = min(val, mod.value)

        overrides = [m for m in mods if m.stage == ModStage.OVERRIDE]
        if overrides:
            best = max(overrides, key=lambda m: m.priority)
            val = best.value

        resolved[stat_name] = val if stat_name == "size" else int(val)

    armor_val = int(resolved.get("armor", entity.base_stats.armor))
    resolved["armor"] = max(0, min(4, armor_val))

    return replace(entity.base_stats, **resolved)


def derive_turn_budget(
    state: CombatState, entity_id: EntityId, ctx: EngineContext
) -> TurnBudget:
    stats = derive_stats(state, entity_id, ctx)
    budget = TurnBudget(
        quick_actions=2,
        full_actions=1,
        standard_moves=1,
        move_spaces=max(0, stats.speed),
        overcharges_per_turn=1,
        reactions_per_turn=1,
    )
    for hook in ctx.hooks.budget_modifiers:
        budget = hook(state, entity_id, budget, ctx)
    return budget


def _has_action_budget(
    grant: ActionGrant,
    budget: TurnBudget,
    spent: TurnSpent,
) -> bool:
    if grant.action_id in budget.blocked_actions:
        return False
    if grant.cost in budget.blocked_costs:
        return False

    total_slots = max(budget.quick_actions, budget.full_actions * 2)
    used_slots = spent.full_actions * 2 + spent.quick_actions

    match grant.cost:
        case ActionCost.QUICK:
            return (
                spent.quick_actions < budget.quick_actions
                and (used_slots + 1) <= total_slots
            )
        case ActionCost.FULL:
            return (
                spent.full_actions < budget.full_actions
                and (used_slots + 2) <= total_slots
            )
        case ActionCost.PROTOCOL:
            return (
                not spent.has_acted_or_moved
                and grant.action_id not in spent.protocols_used
            )
        case ActionCost.OVERCHARGE:
            return spent.overcharges_used < budget.overcharges_per_turn
        case ActionCost.REACTION:
            return False
        case ActionCost.FREE:
            return True


def derive_legal_actions(
    state: CombatState, entity_id: EntityId, ctx: EngineContext
) -> tuple[ActionGrant, ...]:
    entity = _require_entity(state, entity_id)
    if entity.destroyed:
        return ()

    budget = derive_turn_budget(state, entity_id, ctx)
    spent = (
        state.active_turn.spent_by_actor.get(entity_id, TurnSpent())
        if state.active_turn is not None
        else TurnSpent()
    )

    legal: list[ActionGrant] = []
    for grant in entity.granted_actions:
        if grant.uses_remaining is not None and grant.uses_remaining <= 0:
            continue

        if not _has_action_budget(grant, budget, spent):
            continue

        defn = ctx.actions.get(grant.action_id)
        allow_dup = (defn is not None and defn.allow_duplicate) or grant.cost in (
            ActionCost.FREE,
            ActionCost.OVERCHARGE,
        )
        if not allow_dup and grant.action_id in spent.actions_used:
            continue

        if (
            defn is not None
            and defn.legality_predicate is not None
            and not defn.legality_predicate(state, entity_id, ctx)
        ):
            continue

        if not all(
            hook(state, entity_id, grant, ctx) for hook in ctx.hooks.action_filters
        ):
            continue

        legal.append(grant)

    return tuple(legal)
