from __future__ import annotations

import unittest

from backend.engine import (
    ActiveEffect,
    CombatEntity,
    CombatState,
    CombatTimeline,
    EndTurnIntent,
    EngineContext,
    EngineError,
    Faction,
    GMOverrideIntent,
    GMRewindIntent,
    PatchResourcesOp,
    SelectTurnIntent,
    StartCombatIntent,
    freeze_map,
)
from backend.engine.ops import apply_ops


class TestTimeline(unittest.TestCase):
    def test_append_only_rewind_and_gm_override(self) -> None:
        entities = freeze_map({
            "a1": CombatEntity(id="a1", name="A1", faction=Faction.ALLIED),
            "h1": CombatEntity(id="h1", name="H1", faction=Faction.HOSTILE),
        })
        ctx = EngineContext()
        timeline = CombatTimeline.create(
            CombatState(combat_id="c1", entities=entities),
            timestamp="2026-11-29T00:00:00Z",
        )
        self.assertIsNone(timeline.entries[0].intent)

        e1 = timeline.dispatch(StartCombatIntent(), ctx, timestamp="t1")
        self.assertEqual(e1.seq, 1)
        e2 = timeline.dispatch(SelectTurnIntent(("a1",)), ctx, timestamp="t2")
        self.assertEqual(e2.seq, 2)

        # GM override: set_resource + add_effect + remove_effect
        eff = ActiveEffect(effect_id="gm_buff", name="GM Buff")
        timeline.dispatch(
            GMOverrideIntent("set_resource", target_entity_id="a1", payload={"hp": 3}),
            ctx,
            timestamp="t3",
        )
        self.assertEqual(timeline.current_state.entities["a1"].resources.hp, 3)

        timeline.dispatch(
            GMOverrideIntent("add_effect", target_entity_id="a1", payload={"effect": eff}),
            ctx,
            timestamp="t4",
        )
        self.assertEqual(len(timeline.current_state.entities["a1"].active_effects), 1)

        # Rewind to seq=2 (before GM overrides): appends seq=5, never truncates!
        rew = timeline.dispatch(GMRewindIntent(target_seq=2, reason="undo"), ctx, timestamp="t5")
        self.assertEqual(rew.seq, 5)
        self.assertEqual(rew.reverted_to_seq, 2)
        self.assertEqual(len(timeline.entries), 6)
        self.assertEqual(timeline.current_state.entities["a1"].resources.hp, 10)
        self.assertEqual(timeline.current_state.entities["a1"].active_effects, ())

        # Rewinding a rewind (back to seq=4 where buff was present)
        rew2 = timeline.dispatch(GMRewindIntent(target_seq=4, reason="redo"), ctx, timestamp="t6")
        self.assertEqual(rew2.seq, 6)
        self.assertEqual(timeline.current_state.entities["a1"].resources.hp, 3)
        self.assertEqual(len(timeline.current_state.entities["a1"].active_effects), 1)

        # force_end_turn GM override
        timeline.dispatch(GMOverrideIntent("force_end_turn", note="skip"), ctx, timestamp="t7")
        self.assertIsNone(timeline.current_state.active_turn)
        self.assertEqual(timeline.current_state.next_side, Faction.HOSTILE)

        # Out of bounds rewind raises EngineError
        with self.assertRaises(EngineError):
            timeline.dispatch(GMRewindIntent(target_seq=999), ctx)

        # End turn on no active turn raises EngineError
        with self.assertRaises(EngineError):
            timeline.dispatch(EndTurnIntent(), ctx)

    def test_patch_resources_and_gm_set_resource_validation(self) -> None:
        entities = freeze_map({
            "a1": CombatEntity(id="a1", name="A1", faction=Faction.ALLIED),
        })
        state = CombatState(combat_id="c1", entities=entities)
        ctx = EngineContext()

        with self.assertRaises(TypeError):
            apply_ops(state, (PatchResourcesOp("a1", {"bogus": 1}),), [])

        timeline = CombatTimeline.create(state, timestamp="t0")
        with self.assertRaises(EngineError):
            timeline.dispatch(
                GMOverrideIntent("set_resource", target_entity_id="a1", payload={"bogus": 1}),
                ctx,
            )
        with self.assertRaises(EngineError):
            timeline.dispatch(
                GMOverrideIntent("set_resource", target_entity_id="a1", payload={"hp": False}),
                ctx,
            )
        with self.assertRaises(EngineError):
            timeline.dispatch(
                GMOverrideIntent("set_activations", target_entity_id="ghost", payload={"count": 1}),
                ctx,
            )


if __name__ == "__main__":
    unittest.main()
