from __future__ import annotations

import unittest

from backend.engine import (
    ActionCost,
    ActionDefinition,
    ActionGrant,
    ActionRegistry,
    ActiveEffect,
    ActiveTurn,
    CombatEntity,
    CombatPhase,
    CombatState,
    EngineContext,
    EntityStats,
    Faction,
    HookRegistry,
    ModStage,
    StatModifier,
    TurnBudget,
    TurnSpent,
    derive_flags,
    derive_legal_actions,
    derive_stats,
    derive_turn_budget,
    freeze_map,
)


def _noop_handler(state, actor_id, payload, ctx):
    return ()


class TestDerive(unittest.TestCase):
    def _make_state(self, entity: CombatEntity, spent: TurnSpent | None = None) -> CombatState:
        active_turn = None
        if spent is not None:
            active_turn = ActiveTurn(
                turn_id="r1_t1",
                round_number=1,
                actor_ids=(entity.id,),
                spent_by_actor=freeze_map({entity.id: spent}),
            )
        return CombatState(
            combat_id="c1",
            round_number=1,
            phase=CombatPhase.IN_TURN if active_turn else CombatPhase.AWAITING_TURN,
            active_turn=active_turn,
            entities=freeze_map({entity.id: entity}),
        )

    def test_stat_modifier_stages_and_armor_cap(self) -> None:
        eff1 = ActiveEffect(
            effect_id="e1",
            name="Buffs",
            stat_modifiers=(
                StatModifier("hp_max", ModStage.ADD, 4),
                StatModifier("hp_max", ModStage.MULTIPLY, 1.5),  # (10+4)*1.5 = 21
                StatModifier("speed", ModStage.MULTIPLY, 0.5),   # 5 * 0.5 = 2.5 -> ceil 3
                StatModifier("speed", ModStage.ADD, 1),          # (5 + 1) * 0.5 = 3
                StatModifier("evasion", ModStage.CAP, 10),
                StatModifier("armor", ModStage.ADD, 10),         # capped at 4
                StatModifier("edef", ModStage.OVERRIDE, 5, priority=1),
                StatModifier("edef", ModStage.OVERRIDE, 14, priority=2),
            ),
        )
        entity = CombatEntity(
            id="m1",
            name="Mech",
            faction=Faction.ALLIED,
            base_stats=EntityStats(hp_max=10, speed=5, evasion=14, armor=1, edef=8),
            active_effects=(eff1,),
        )
        ctx = EngineContext()
        stats = derive_stats(self._make_state(entity), "m1", ctx)
        self.assertEqual(stats.hp_max, 21)
        self.assertEqual(stats.speed, 3)
        self.assertEqual(stats.evasion, 10)
        self.assertEqual(stats.armor, 4)
        self.assertEqual(stats.edef, 14)

    def test_flag_derivation(self) -> None:
        eff = ActiveEffect(
            effect_id="f1",
            name="Impaired",
            add_flags=frozenset({"impaired", "exposed"}),
            remove_flags=frozenset({"can_crit"}),
        )
        hooks = HookRegistry()
        hooks.register_flag_modifier(
            lambda s, eid, flags, c: flags | frozenset({"hook_flag"})
        )
        entity = CombatEntity(
            id="m1",
            name="Mech",
            faction=Faction.ALLIED,
            flags=frozenset({"mech", "can_crit"}),
            active_effects=(eff,),
        )
        ctx = EngineContext(hooks=hooks)
        flags = derive_flags(self._make_state(entity), "m1", ctx)
        self.assertEqual(flags, frozenset({"mech", "impaired", "exposed", "hook_flag"}))

    def test_budget_and_legal_actions(self) -> None:
        actions = ActionRegistry()
        for aid, cost, dup in (
            ("skirmish", ActionCost.QUICK, False),
            ("boost", ActionCost.QUICK, False),
            ("barrage", ActionCost.FULL, False),
            ("protocol_x", ActionCost.PROTOCOL, False),
            ("overcharge", ActionCost.OVERCHARGE, False),
            ("free_ping", ActionCost.FREE, False),
            ("dup_quick", ActionCost.QUICK, True),
        ):
            actions.register(
                ActionDefinition(action_id=aid, cost=cost, handler=_noop_handler, allow_duplicate=dup)
            )

        grants = (
            ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),
            ActionGrant("boost", "Boost", ActionCost.QUICK),
            ActionGrant("barrage", "Barrage", ActionCost.FULL),
            ActionGrant("protocol_x", "Protocol X", ActionCost.PROTOCOL),
            ActionGrant("overcharge", "Overcharge", ActionCost.OVERCHARGE),
            ActionGrant("free_ping", "Free Ping", ActionCost.FREE),
            ActionGrant("dup_quick", "Dup Quick", ActionCost.QUICK),
        )
        entity = CombatEntity(
            id="m1",
            name="Mech",
            faction=Faction.ALLIED,
            base_stats=EntityStats(speed=6),
            granted_actions=grants,
        )
        ctx = EngineContext(actions=actions)

        # Fresh turn: everything legal
        state0 = self._make_state(entity, TurnSpent())
        budget0 = derive_turn_budget(state0, "m1", ctx)
        self.assertEqual(budget0.move_spaces, 6)
        legal0 = {g.action_id for g in derive_legal_actions(state0, "m1", ctx)}
        self.assertEqual(
            legal0,
            {"skirmish", "boost", "barrage", "protocol_x", "overcharge", "free_ping", "dup_quick"},
        )

        # After 1 quick (skirmish): full blocked, protocol blocked, duplicate skirmish blocked, boost & dup_quick allowed
        state1 = self._make_state(
            entity,
            TurnSpent(quick_actions=1, actions_used=("skirmish",), has_acted_or_moved=True),
        )
        legal1 = {g.action_id for g in derive_legal_actions(state1, "m1", ctx)}
        self.assertNotIn("barrage", legal1)
        self.assertNotIn("protocol_x", legal1)
        self.assertNotIn("skirmish", legal1)
        self.assertIn("boost", legal1)
        self.assertIn("dup_quick", legal1)
        self.assertIn("overcharge", legal1)

        # After 1 full action: quick and full blocked, overcharge/free still allowed
        state2 = self._make_state(
            entity,
            TurnSpent(full_actions=1, actions_used=("barrage",), has_acted_or_moved=True),
        )
        legal2 = {g.action_id for g in derive_legal_actions(state2, "m1", ctx)}
        self.assertEqual(legal2, {"overcharge", "free_ping"})

        # Budget hook can block specific action
        hooks = HookRegistry()
        hooks.register_budget_modifier(
            lambda s, eid, b, c: TurnBudget(
                quick_actions=b.quick_actions,
                full_actions=b.full_actions,
                standard_moves=b.standard_moves,
                move_spaces=b.move_spaces,
                overcharges_per_turn=b.overcharges_per_turn,
                reactions_per_turn=b.reactions_per_turn,
                blocked_actions=frozenset({"overcharge"}),
            )
        )
        legal_blocked = {
            g.action_id
            for g in derive_legal_actions(state2, "m1", EngineContext(actions=actions, hooks=hooks))
        }
        self.assertEqual(legal_blocked, {"free_ping"})

        # quick_actions=0, full_actions=1 must block QUICK actions while allowing FULL
        hooks_no_quick = HookRegistry()
        hooks_no_quick.register_budget_modifier(
            lambda s, eid, b, c: TurnBudget(
                quick_actions=0,
                full_actions=1,
                standard_moves=b.standard_moves,
                move_spaces=b.move_spaces,
                overcharges_per_turn=b.overcharges_per_turn,
                reactions_per_turn=b.reactions_per_turn,
            )
        )
        legal_no_quick = {
            g.action_id
            for g in derive_legal_actions(state0, "m1", EngineContext(actions=actions, hooks=hooks_no_quick))
        }
        self.assertNotIn("skirmish", legal_no_quick)
        self.assertNotIn("boost", legal_no_quick)
        self.assertNotIn("dup_quick", legal_no_quick)
        self.assertIn("barrage", legal_no_quick)


if __name__ == "__main__":
    unittest.main()
