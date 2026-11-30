from __future__ import annotations

from types import MappingProxyType
import unittest

from backend.engine import (
    ActionCost,
    ActionDefinition,
    ActionGrant,
    ActionRegistry,
    CancelParentFrameOp,
    CombatEntity,
    CombatState,
    DiceRoller,
    EndTurnIntent,
    EngineContext,
    EngineError,
    Faction,
    HookRegistry,
    MoveIntent,
    PatchResourcesOp,
    PromptKind,
    RespondPromptIntent,
    SelectTurnIntent,
    StartCombatIntent,
    Tag,
    TriggerEntry,
    TriggerHook,
    TriggerTiming,
    UseActionIntent,
    freeze_map,
    step,
)


class TestResolutionStack(unittest.TestCase):
    def test_smart_reaction_window_and_nested_move_cancel(self) -> None:
        # Hostile has Overwatch (REACTION on BEFORE_MOVE_START) that cancels parent MoveFrame
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="overwatch",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_MOVE_START,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (
                    PatchResourcesOp("a1", {"hp": s.entities["a1"].resources.hp - 3}),
                    CancelParentFrameOp("Overwatch hit"),
                ),
            )
        )
        entities = freeze_map({
            "a1": CombatEntity(id="a1", name="Allied", faction=Faction.ALLIED, position=(0, 0)),
            "h1": CombatEntity(
                id="h1",
                name="Hostile",
                faction=Faction.HOSTILE,
                position=(1, 0),
                granted_actions=(ActionGrant("overwatch", "Overwatch", ActionCost.REACTION),),
            ),
        })
        ctx = EngineContext(actions=actions)
        state = step(CombatState(combat_id="c1", entities=entities), StartCombatIntent(), ctx).state
        state = step(state, SelectTurnIntent(("a1",)), ctx).state

        # Move triggers BEFORE_MOVE_START -> opens ReactionWindowFrame prompt
        res = step(state, MoveIntent("a1", ((0, 1), (0, 2))), ctx)
        self.assertIsNotNone(res.pending_prompt)
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.REACTION)

        # Hostile takes Overwatch -> deals 3 dmg and cancels MoveFrame!
        res2 = step(
            res.state,
            RespondPromptIntent(
                prompt_id=res.pending_prompt.prompt_id,
                choice_id="h1:overwatch",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertIsNone(res2.pending_prompt)
        self.assertEqual(res2.state.entities["a1"].resources.hp, 7)
        self.assertEqual(res2.state.entities["a1"].position, (0, 0))
        self.assertEqual(res2.state.entities["h1"].reactions_used_this_turn, 1)
        self.assertEqual(res2.state.entities["h1"].reaction_uses_since_last_turn["overwatch"], 1)

        # Moving again on the SAME turn: Hostile already spent 1/turn reaction -> smart window skips!
        res3 = step(res2.state, MoveIntent("a1", ((0, 1),)), ctx)
        self.assertIsNone(res3.pending_prompt)
        self.assertEqual(res3.state.entities["a1"].position, (0, 1))

    def test_reaction_economy_turn_vs_round_reset(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="overwatch",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_MOVE_START,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (),
            )
        )
        entities = freeze_map({
            "a1": CombatEntity(id="a1", name="A1", faction=Faction.ALLIED, position=(0, 0)),
            "a2": CombatEntity(id="a2", name="A2", faction=Faction.ALLIED, position=(0, 5)),
            "h1": CombatEntity(
                id="h1",
                name="H1",
                faction=Faction.HOSTILE,
                position=(1, 0),
                granted_actions=(
                    ActionGrant(
                        "overwatch",
                        "Overwatch",
                        ActionCost.REACTION,
                        tags=(Tag("per_round", 1),),
                    ),
                ),
            ),
        })
        ctx = EngineContext(actions=actions)
        state = step(CombatState(combat_id="c1", entities=entities), StartCombatIntent(), ctx).state
        state = step(state, SelectTurnIntent(("a1",)), ctx).state

        # h1 uses overwatch on a1's turn
        res = step(state, MoveIntent("a1", ((0, 1),)), ctx)
        assert res.pending_prompt is not None
        state = step(
            res.state,
            RespondPromptIntent(res.pending_prompt.prompt_id, "h1:overwatch", actor_id="h1"),
            ctx,
        ).state
        state = step(state, EndTurnIntent(), ctx).state

        # h1 takes turn -> reaction_uses_since_last_turn resets!
        state = step(state, SelectTurnIntent(("h1",)), ctx).state
        self.assertEqual(dict(state.entities["h1"].reaction_uses_since_last_turn), {})
        state = step(state, EndTurnIntent(), ctx).state

        # a2 moves -> h1 can react again!
        state = step(state, SelectTurnIntent(("a2",)), ctx).state
        res2 = step(state, MoveIntent("a2", ((0, 6),)), ctx)
        self.assertIsNotNone(res2.pending_prompt)

    def test_trigger_queue_raw_ordering_and_ties(self) -> None:
        log: list[str] = []
        hooks = HookRegistry()

        # Priority 10 (runs first without prompt)
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_high_prio",
                timing=TriggerTiming.ON_TURN_START,
                priority=10,
                source_entity_id="a1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("high") or (),
            )
        )
        # Priority 0, other-character (2 triggers -> ORDER prompt gm_only=True)
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_other_1",
                timing=TriggerTiming.ON_TURN_START,
                priority=0,
                source_entity_id="h1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("other1") or (),
            )
        )
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_other_2",
                timing=TriggerTiming.ON_TURN_START,
                priority=0,
                source_entity_id="h1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("other2") or (),
            )
        )
        # Priority 0, active-character (1 trigger -> runs automatically AFTER other-character bucket!)
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_active_1",
                timing=TriggerTiming.ON_TURN_START,
                priority=0,
                source_entity_id="a1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("active1") or (),
            )
        )

        entities = freeze_map({
            "a1": CombatEntity(id="a1", name="A1", faction=Faction.ALLIED),
            "h1": CombatEntity(id="h1", name="H1", faction=Faction.HOSTILE),
        })
        ctx = EngineContext(hooks=hooks)
        state = step(CombatState(combat_id="c1", entities=entities), StartCombatIntent(), ctx).state

        # Select a1 -> t_high_prio runs immediately, then pauses on 2 other-character triggers
        res = step(state, SelectTurnIntent(("a1",)), ctx)
        self.assertEqual(log, ["high"])
        self.assertIsNotNone(res.pending_prompt)
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.ORDER)
        self.assertTrue(res.pending_prompt.gm_only)
        self.assertEqual(
            {o.choice_id for o in res.pending_prompt.options},
            {"t_other_1", "t_other_2"},
        )

        # Pick t_other_2 -> then t_other_1 (1 left) and t_active_1 (1 left) run automatically!
        res2 = step(
            res.state,
            RespondPromptIntent(res.pending_prompt.prompt_id, "t_other_2"),
            ctx,
        )
        self.assertIsNone(res2.pending_prompt)
        self.assertEqual(log, ["high", "other2", "other1", "active1"])

    def test_trigger_entry_payload_is_immutable(self) -> None:
        seen_entries: list[TriggerEntry] = []
        hooks = HookRegistry()
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_immut",
                timing=TriggerTiming.ON_TURN_START,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: seen_entries.append(t) or (),
            )
        )
        entities = freeze_map({
            "a1": CombatEntity(id="a1", name="A1", faction=Faction.ALLIED),
        })
        ctx = EngineContext(hooks=hooks)
        state = step(CombatState(combat_id="c1", entities=entities), StartCombatIntent(), ctx).state
        step(state, SelectTurnIntent(("a1",)), ctx)
        self.assertEqual(len(seen_entries), 1)
        self.assertIsInstance(seen_entries[0].payload, MappingProxyType)

    def test_failed_step_does_not_leak_roll_overrides_or_records(self) -> None:
        def _roll_then_fail(state, actor_id, payload, ctx):
            ctx.rng.roll(1, 20, label="attack")
            if payload.get("fail"):
                raise EngineError("boom")
            return ()

        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="strike",
                cost=ActionCost.QUICK,
                handler=_roll_then_fail,
                allow_duplicate=True,
            )
        )
        entities = freeze_map({
            "a1": CombatEntity(
                id="a1",
                name="A1",
                faction=Faction.ALLIED,
                granted_actions=(ActionGrant("strike", "Strike", ActionCost.QUICK),),
            ),
        })
        ctx = EngineContext(rng=DiceRoller(seed=123), actions=actions)
        state = step(CombatState(combat_id="c1", entities=entities), StartCombatIntent(), ctx).state
        state = step(state, SelectTurnIntent(("a1",)), ctx).state

        # Failed step with roll_overrides and a partial roll before raising EngineError
        with self.assertRaises(EngineError):
            step(
                state,
                UseActionIntent(
                    actor_id="a1",
                    action_id="strike",
                    payload=freeze_map({"fail": True}),
                    roll_overrides=freeze_map({"attack": (20,)}),
                ),
                ctx,
            )

        # Next step must not see leaked override or leaked partial roll record
        res = step(state, UseActionIntent(actor_id="a1", action_id="strike"), ctx)
        self.assertEqual(len(res.dice_rolls), 1)
        self.assertFalse(res.dice_rolls[0].overridden)

    def test_action_uses_remaining_decrement_and_before_action_reaction(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="limited_shot",
                cost=ActionCost.QUICK,
                handler=lambda s, a, p, c: (),
                allow_duplicate=True,
            )
        )
        actions.register(
            ActionDefinition(
                action_id="counter",
                cost=ActionCost.REACTION,
                handler=lambda s, a, p, c: (),
                reaction_timing=TriggerTiming.BEFORE_ACTION,
            )
        )
        entities = freeze_map({
            "a1": CombatEntity(
                id="a1",
                name="A1",
                faction=Faction.ALLIED,
                granted_actions=(
                    ActionGrant(
                        "limited_shot", "Limited Shot", ActionCost.QUICK, uses_remaining=1
                    ),
                ),
            ),
            "h1": CombatEntity(
                id="h1",
                name="H1",
                faction=Faction.HOSTILE,
                granted_actions=(
                    ActionGrant("counter", "Counter", ActionCost.REACTION, uses_remaining=1),
                ),
            ),
        })
        ctx = EngineContext(actions=actions)
        state = step(CombatState(combat_id="c1", entities=entities), StartCombatIntent(), ctx).state
        state = step(state, SelectTurnIntent(("a1",)), ctx).state

        # BEFORE_ACTION opens reaction window for h1's counter
        res = step(state, UseActionIntent("a1", "limited_shot"), ctx)
        self.assertIsNotNone(res.pending_prompt)
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.REACTION)

        res = step(
            res.state,
            RespondPromptIntent(res.pending_prompt.prompt_id, "h1:counter"),
            ctx,
        )
        # Both h1's reaction and a1's limited_shot decremented uses_remaining to 0
        self.assertEqual(res.state.entities["h1"].granted_actions[0].uses_remaining, 0)
        self.assertEqual(res.state.entities["a1"].granted_actions[0].uses_remaining, 0)
        with self.assertRaises(EngineError):
            step(res.state, UseActionIntent("a1", "limited_shot"), ctx)

    def test_standard_moves_zero_blocks_movement(self) -> None:
        from dataclasses import replace

        hooks = HookRegistry()
        hooks.register_budget_modifier(
            lambda s, eid, b, c: replace(b, standard_moves=0)
        )
        entities = freeze_map({
            "a1": CombatEntity(id="a1", name="A1", faction=Faction.ALLIED, position=(0, 0)),
        })
        ctx = EngineContext(hooks=hooks)
        state = step(CombatState(combat_id="c1", entities=entities), StartCombatIntent(), ctx).state
        state = step(state, SelectTurnIntent(("a1",)), ctx).state
        with self.assertRaises(EngineError):
            step(state, MoveIntent("a1", path=((1, 0),)), ctx)


if __name__ == "__main__":
    unittest.main()
