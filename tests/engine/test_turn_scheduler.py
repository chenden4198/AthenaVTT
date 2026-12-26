from __future__ import annotations

import unittest

from frozendict import frozendict

from backend.engine import (
    ActionCost,
    ActionDefinition,
    ActionGrant,
    ActionRegistry,
    ActiveEffect,
    ApplyEffectOp,
    CombatEndedEvent,
    CombatEntity,
    CombatPhase,
    CombatState,
    Duration,
    DurationKind,
    EndTurnIntent,
    EngineContext,
    EngineError,
    EntityKind,
    EntitySubtype,
    HookRegistry,
    SelectTurnIntent,
    StartCombatIntent,
    TeamId,
    TriggerHook,
    TriggerTiming,
    UseActionIntent,
    eligible_next_actors,
    is_allied,
    is_hostile,
    step,
)
from tests.engine.helpers import make_entity


def _entity(entity_id: str, team: TeamId | None, acts: int = 1) -> CombatEntity:
    return make_entity(
        entity_id,
        team=team,
        activations_per_round=acts,
        granted_actions=(ActionGrant("ping", "Ping", ActionCost.QUICK),),
    )


class TestTurnScheduler(unittest.TestCase):
    def test_popcorn_alternating_and_round_rollover_opener(self) -> None:
        entities = frozendict(
            {
                "a1": _entity("a1", 1),
                "a2": _entity("a2", 1),
                "h1": _entity("h1", 2),
            }
        )
        ctx = EngineContext()
        state = CombatState(combat_id="c1", entities=entities)

        state = step(state, StartCombatIntent(), ctx).state
        self.assertEqual(state.round_number, 1)
        self.assertEqual(state.next_team, 1)
        self.assertEqual(eligible_next_actors(state, ctx), ("a1", "a2"))

        # Team 2 cannot go first
        with self.assertRaises(EngineError):
            step(state, SelectTurnIntent("h1"), ctx)

        state = step(state, SelectTurnIntent("a1"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.next_team, 2)
        self.assertEqual(eligible_next_actors(state, ctx), ("h1",))

        state = step(state, SelectTurnIntent("h1"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.next_team, 1)
        self.assertEqual(eligible_next_actors(state, ctx), ("a2",))

        # a2 finishes Round 1 -> Round 2 opens with Team 2 (next after last_turn_team=1)
        state = step(state, SelectTurnIntent("a2"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.round_number, 2)
        self.assertEqual(state.phase, CombatPhase.AWAITING_TURN)
        self.assertEqual(state.next_team, 2)
        self.assertEqual(eligible_next_actors(state, ctx), ("h1",))

    def test_three_team_cycling_and_team_relationships(self) -> None:
        t1a = _entity("t1a", 1)
        t1b = _entity("t1b", 1)
        t2 = _entity("t2", 2)
        t3 = _entity("t3", 3)
        self.assertFalse(is_allied(t1a, t1a))
        self.assertTrue(is_allied(t1a, t1b))
        self.assertTrue(is_hostile(t1a, t2))
        self.assertTrue(is_hostile(t2, t3))

        entities = frozendict({"t1a": t1a, "t2": t2, "t3": t3})
        ctx = EngineContext()
        state = step(
            CombatState(combat_id="c3", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        self.assertEqual(state.next_team, 1)

        state = step(state, SelectTurnIntent("t1a"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.next_team, 2)

        state = step(state, SelectTurnIntent("t2"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.next_team, 3)

        state = step(state, SelectTurnIntent("t3"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.round_number, 2)
        self.assertEqual(state.next_team, 1)

    def test_strict_independent_turn_and_co_actor_hook(self) -> None:
        mech = _entity("mech", 1)
        pilot = make_entity(
            "pilot",
            team=1,
            kind=EntityKind.CHARACTER,
            subtype=EntitySubtype.PILOT,
            activations_per_round=0,
            granted_actions=(ActionGrant("ping", "Ping", ActionCost.QUICK),),
        )
        drone = make_entity(
            "drone1",
            team=1,
            kind=EntityKind.CHARACTER,
            subtype=EntitySubtype.DRONE,
            owner_id="mech",
            granted_actions=(ActionGrant("ping", "Ping", ActionCost.QUICK),),
        )
        deployable = make_entity(
            "turret_obj",
            team=1,
            kind=EntityKind.OBJECT,
            subtype=EntitySubtype.DEPLOYABLE,
            owner_id="mech",
        )
        mine = make_entity(
            "mine1",
            team=1,
            kind=EntityKind.OBJECT,
            subtype=EntitySubtype.MINE,
            owner_id="mech",
        )
        hostile = _entity("h1", 2)

        actions = ActionRegistry()
        actions.register(
            ActionDefinition("ping", ActionCost.QUICK, lambda s, aid, p, c: ())
        )
        hooks = HookRegistry()
        # Co-actor hook returns pilot (valid), drone1 (filtered out), deployable (filtered out), mech (dup filtered)
        hooks.register_turn_co_actor_hook(
            lambda s, primary_id, c: ("pilot", "drone1", "turret_obj", "mech")
            if primary_id == "mech"
            else ()
        )
        ctx = EngineContext(actions=actions, hooks=hooks)
        entities = frozendict(
            {
                "mech": mech,
                "pilot": pilot,
                "drone1": drone,
                "turret_obj": deployable,
                "mine1": mine,
                "h1": hostile,
            }
        )
        state = step(
            CombatState(combat_id="c_sub", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state

        # Only mech and h1 receive independent activations
        self.assertEqual(dict(state.activations_remaining), {"mech": 1, "h1": 1})

        # Drones, deployables, mines, and 0-activation pilots cannot take independent turns even with bypass_schedule=True
        for forbidden in ("drone1", "turret_obj", "mine1", "pilot"):
            with self.assertRaises(EngineError):
                step(
                    state, SelectTurnIntent(forbidden, bypass_schedule=True), ctx
                )

        # Selecting mech brings in pilot via co-actor hook, excluding drone/object
        state = step(state, SelectTurnIntent("mech"), ctx).state
        assert state.active_turn is not None
        self.assertEqual(state.active_turn.actor_ids, ("mech", "pilot"))
        state = step(state, UseActionIntent("mech", "ping"), ctx).state
        state = step(state, UseActionIntent("pilot", "ping"), ctx).state
        assert state.active_turn is not None
        self.assertEqual(state.active_turn.spent_by_actor["mech"].quick_actions, 1)
        self.assertEqual(state.active_turn.spent_by_actor["pilot"].quick_actions, 1)
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.next_team, 2)

    def test_multi_activation_elite_ultra(self) -> None:
        entities = frozendict(
            {
                "mech": _entity("mech", 1, acts=1),
                "ultra": _entity("ultra", 2, acts=3),
            }
        )
        ctx = EngineContext()
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state

        state = step(state, SelectTurnIntent("mech"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state

        for _ in range(3):
            self.assertEqual(state.round_number, 1)
            self.assertEqual(eligible_next_actors(state, ctx), ("ultra",))
            state = step(state, SelectTurnIntent("ultra"), ctx).state
            state = step(state, EndTurnIntent(), ctx).state

        self.assertEqual(state.round_number, 2)
        self.assertEqual(state.next_team, 1)

    def test_custom_turn_selector_hook(self) -> None:
        entities = frozendict(
            {
                "a1": _entity("a1", 1),
                "h1": _entity("h1", 2),
            }
        )
        hooks = HookRegistry()
        hooks.select_next_turn = lambda s, c: ("h1",)
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        self.assertEqual(eligible_next_actors(state, ctx), ("h1",))
        state = step(state, SelectTurnIntent("h1"), ctx).state
        assert state.active_turn is not None
        self.assertEqual(state.active_turn.actor_ids, ("h1",))

    def test_should_end_combat_hook(self) -> None:
        fired: list[str] = []
        entities = frozendict({"a1": _entity("a1", 1)})
        hooks = HookRegistry()
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_final_round_end",
                timing=TriggerTiming.ON_ROUND_END,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: (fired.append("round_end"), ())[1],
            )
        )
        hooks.should_end_combat = lambda s, c: "all hostiles defeated"
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c_end", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state
        res = step(state, EndTurnIntent(), ctx)

        self.assertEqual(fired, ["round_end"])
        self.assertEqual(res.state.phase, CombatPhase.ENDED)
        self.assertIsNone(res.state.active_turn)
        self.assertEqual(res.state.round_number, 1)
        self.assertTrue(
            any(
                isinstance(e, CombatEndedEvent)
                and e.reason == "all hostiles defeated"
                for e in res.events
            )
        )

    def test_duration_expiry_semantics(self) -> None:
        entities = frozendict(
            {
                "a1": _entity("a1", 1),
                "h1": _entity("h1", 2),
            }
        )
        actions = ActionRegistry()

        def apply_all(state, actor_id, payload, ctx):
            assert state.active_turn is not None
            tid = state.active_turn.turn_id
            return (
                ApplyEffectOp(
                    "a1",
                    ActiveEffect(
                        "e_sont",
                        "SONT",
                        duration=Duration(DurationKind.START_OF_NEXT_TURN, tid),
                    ),
                ),
                ApplyEffectOp(
                    "a1",
                    ActiveEffect(
                        "e_eoct",
                        "EOCT",
                        duration=Duration(DurationKind.END_OF_CURRENT_TURN, tid),
                    ),
                ),
                ApplyEffectOp(
                    "a1",
                    ActiveEffect(
                        "e_eont",
                        "EONT",
                        duration=Duration(DurationKind.END_OF_NEXT_TURN, tid),
                    ),
                ),
                ApplyEffectOp(
                    "a1",
                    ActiveEffect(
                        "e_cd",
                        "CD",
                        duration=Duration(
                            DurationKind.COUNTDOWN, tid, remaining=2
                        ),
                    ),
                ),
            )

        actions.register(ActionDefinition("ping", ActionCost.QUICK, apply_all))
        ctx = EngineContext(actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state

        # Turn 1: a1 applies all 4 effects on itself
        state = step(state, SelectTurnIntent("a1"), ctx).state
        state = step(state, UseActionIntent("a1", "ping"), ctx).state
        self.assertEqual(len(state.entities["a1"].active_effects), 4)

        # End a1's turn -> e_eoct expires; e_sont, e_eont, e_cd(2) remain
        state = step(state, EndTurnIntent(), ctx).state
        ids_after_t1 = {e.effect_id for e in state.entities["a1"].active_effects}
        self.assertEqual(ids_after_t1, {"e_sont", "e_eont", "e_cd"})

        # h1 takes turn -> a1's effects untouched
        state = step(state, SelectTurnIntent("h1"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(
            {e.effect_id for e in state.entities["a1"].active_effects},
            {"e_sont", "e_eont", "e_cd"},
        )

        # Round 2: a1 starts next turn -> e_sont expires, e_cd decrements 2 -> 1
        state = step(state, SelectTurnIntent("a1"), ctx).state
        effs = {e.effect_id: e for e in state.entities["a1"].active_effects}
        self.assertEqual(set(effs.keys()), {"e_eont", "e_cd"})
        self.assertEqual(effs["e_cd"].duration.remaining, 1)

        # End a1's R2 turn -> e_eont expires, e_cd(1) remains
        state = step(state, EndTurnIntent(), ctx).state
        effs = {e.effect_id: e for e in state.entities["a1"].active_effects}
        self.assertEqual(set(effs.keys()), {"e_cd"})

        # h1 R2 turn
        state = step(state, SelectTurnIntent("h1"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state

        # Round 3: a1 starts turn -> e_cd decrements 1 -> 0, expires at end of this turn
        state = step(state, SelectTurnIntent("a1"), ctx).state
        self.assertEqual(state.entities["a1"].active_effects[0].duration.remaining, 0)
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.entities["a1"].active_effects, ())

    def test_on_round_end_trigger(self) -> None:
        order: list[str] = []
        hooks = HookRegistry()
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_round_end",
                timing=TriggerTiming.ON_ROUND_END,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: (
                    order.append(f"end:{p['round_number']}"),
                    (),
                )[1],
            )
        )
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_round_start",
                timing=TriggerTiming.ON_ROUND_START,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: (
                    order.append(f"start:{p['round_number']}"),
                    (),
                )[1],
            )
        )
        entities = frozendict({"a1": _entity("a1", 1)})
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state
        self.assertEqual(state.round_number, 2)
        self.assertEqual(order, ["start:1", "end:1", "start:2"])


if __name__ == "__main__":
    unittest.main()
