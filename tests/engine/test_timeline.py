from __future__ import annotations

import unittest

from frozendict import frozendict

from backend.engine import (
    ActiveEffect,
    AdjustActivationsOp,
    CombatPhase,
    CombatState,
    CombatTimeline,
    EndTurnIntent,
    EngineContext,
    EngineError,
    GMOverrideEvent,
    GMOverrideIntent,
    GMOverrideOp,
    GMRewindIntent,
    HookRegistry,
    PatchResourcesOp,
    SelectTurnIntent,
    SetActivationsOp,
    StartCombatIntent,
    TriggerHook,
    TriggerTiming,
)
from backend.engine.ops import apply_ops
from tests.engine.helpers import make_entity


class TestTimeline(unittest.TestCase):
    def test_append_only_rewind_and_gm_override(self) -> None:
        entities = frozendict(
            {
                "a1": make_entity("a1", name="A1", team=1),
                "h1": make_entity("h1", name="H1", team=2),
            }
        )
        ctx = EngineContext()
        timeline = CombatTimeline.create(
            CombatState(combat_id="c1", entities=entities),
            timestamp="2026-11-29T00:00:00Z",
        )
        self.assertIsNone(timeline.entries[0].intent)

        e1 = timeline.dispatch(StartCombatIntent(), ctx, timestamp="t1")
        self.assertEqual(e1.seq, 1)
        e2 = timeline.dispatch(SelectTurnIntent("a1"), ctx, timestamp="t2")
        self.assertEqual(e2.seq, 2)

        # GM override: set_resource + add_effect
        eff = ActiveEffect(effect_id="gm_buff", name="GM Buff")
        e3 = timeline.dispatch(
            GMOverrideIntent(
                GMOverrideOp.SET_RESOURCE,
                target_entity_id="a1",
                payload={"hp": 3},
            ),
            ctx,
            timestamp="t3",
        )
        self.assertEqual(timeline.current_state.entities["a1"].resources.hp, 3)
        self.assertIsInstance(e3.events[-1], GMOverrideEvent)
        assert isinstance(e3.events[-1], GMOverrideEvent)
        self.assertIs(e3.events[-1].operation, GMOverrideOp.SET_RESOURCE)

        timeline.dispatch(
            GMOverrideIntent(
                GMOverrideOp.ADD_EFFECT,
                target_entity_id="a1",
                payload={"effect": eff},
            ),
            ctx,
            timestamp="t4",
        )
        self.assertEqual(len(timeline.current_state.entities["a1"].active_effects), 1)

        # Rewind to seq=2 (before GM overrides): appends seq=5, never truncates!
        rew = timeline.dispatch(
            GMRewindIntent(target_seq=2, reason="undo"), ctx, timestamp="t5"
        )
        self.assertEqual(rew.seq, 5)
        self.assertEqual(rew.reverted_to_seq, 2)
        self.assertEqual(len(timeline.entries), 6)
        self.assertEqual(timeline.current_state.entities["a1"].resources.hp, 10)
        self.assertEqual(timeline.current_state.entities["a1"].active_effects, ())

        # Rewinding a rewind (back to seq=4 where buff was present)
        rew2 = timeline.dispatch(
            GMRewindIntent(target_seq=4, reason="redo"), ctx, timestamp="t6"
        )
        self.assertEqual(rew2.seq, 6)
        self.assertEqual(timeline.current_state.entities["a1"].resources.hp, 3)
        self.assertEqual(len(timeline.current_state.entities["a1"].active_effects), 1)

        # force_end_turn GM override
        timeline.dispatch(
            GMOverrideIntent(GMOverrideOp.FORCE_END_TURN, note="skip"),
            ctx,
            timestamp="t7",
        )
        self.assertIsNone(timeline.current_state.active_turn)
        self.assertEqual(timeline.current_state.next_team, 2)

        # set_next_team GM override
        timeline.dispatch(
            GMOverrideIntent(GMOverrideOp.SET_NEXT_TEAM, payload={"team": 1}),
            ctx,
            timestamp="t8",
        )
        self.assertEqual(timeline.current_state.next_team, 1)

        # Out of bounds rewind raises EngineError
        with self.assertRaises(EngineError):
            timeline.dispatch(GMRewindIntent(target_seq=999), ctx)

        # End turn on no active turn raises EngineError
        with self.assertRaises(EngineError):
            timeline.dispatch(EndTurnIntent(), ctx)

    def test_force_end_turn_advances_from_round_end_prompt(self) -> None:
        hooks = HookRegistry()
        for hid in ("re_1", "re_2"):
            hooks.register_trigger(
                TriggerHook(
                    hook_id=hid,
                    timing=TriggerTiming.ON_ROUND_END,
                    predicate=lambda s, p, c: True,
                    handler=lambda s, t, p, c: (),
                )
            )
        entities = frozendict({"a1": make_entity("a1", team=1)})
        ctx = EngineContext(hooks=hooks)
        timeline = CombatTimeline.create(
            CombatState(combat_id="c_re", entities=entities), timestamp="t0"
        )
        timeline.dispatch(StartCombatIntent(), ctx, timestamp="t1")
        timeline.dispatch(SelectTurnIntent("a1"), ctx, timestamp="t2")
        timeline.dispatch(EndTurnIntent(), ctx, timestamp="t3")

        # Combat paused on ON_ROUND_END prompt with active_turn=None and phase=ROUND_END
        self.assertEqual(timeline.current_state.phase, CombatPhase.ROUND_END)
        self.assertIsNone(timeline.current_state.active_turn)
        self.assertIsNotNone(timeline.current_state.pending_prompt)

        # GM force_end_turn clears prompt and drains cleanly into Round 2!
        timeline.dispatch(
            GMOverrideIntent(GMOverrideOp.FORCE_END_TURN, note="unstuck"),
            ctx,
            timestamp="t4",
        )
        self.assertIsNone(timeline.current_state.pending_prompt)
        self.assertEqual(timeline.current_state.round_number, 2)
        self.assertEqual(timeline.current_state.phase, CombatPhase.AWAITING_TURN)

    def test_patch_resources_activation_ops_and_gm_validation(self) -> None:
        entities = frozendict({"a1": make_entity("a1", name="A1", team=1)})
        state = CombatState(
            combat_id="c1",
            entities=entities,
            activations_remaining=frozendict({"a1": 1}),
        )
        ctx = EngineContext()

        state2 = apply_ops(state, (AdjustActivationsOp("a1", 2),), [])
        self.assertEqual(state2.activations_remaining["a1"], 3)
        state3 = apply_ops(state2, (SetActivationsOp("a1", 0),), [])
        self.assertEqual(state3.activations_remaining["a1"], 0)

        with self.assertRaises(TypeError):
            apply_ops(state, (PatchResourcesOp("a1", {"bogus": 1}),), [])

        timeline = CombatTimeline.create(state, timestamp="t0")
        with self.assertRaises(EngineError):
            timeline.dispatch(
                GMOverrideIntent(
                    GMOverrideOp.SET_RESOURCE,
                    target_entity_id="a1",
                    payload={"bogus": 1},
                ),
                ctx,
            )
        with self.assertRaises(EngineError):
            timeline.dispatch(
                GMOverrideIntent(
                    GMOverrideOp.SET_RESOURCE,
                    target_entity_id="a1",
                    payload={"hp": False},
                ),
                ctx,
            )
        with self.assertRaises(EngineError):
            timeline.dispatch(
                GMOverrideIntent(
                    GMOverrideOp.SET_ACTIVATIONS,
                    target_entity_id="ghost",
                    payload={"count": 1},
                ),
                ctx,
            )


if __name__ == "__main__":
    unittest.main()
