from __future__ import annotations

import unittest

from backend.engine import DiceRoller, EngineError, ceil_div


class TestDiceRoller(unittest.TestCase):
    def test_arbitrary_nds_bounds(self) -> None:
        roller = DiceRoller(seed=42)
        for sides in (2, 3, 6, 20, 100):
            rec = roller.roll(4, sides, label=f"4d{sides}")
            self.assertEqual(rec.count, 4)
            self.assertEqual(rec.sides, sides)
            self.assertEqual(len(rec.rolls), 4)
            self.assertEqual(rec.total, sum(rec.rolls))
            self.assertFalse(rec.overridden)
            for val in rec.rolls:
                self.assertGreaterEqual(val, 1)
                self.assertLessEqual(val, sides)

        drained = roller.drain_records()
        self.assertEqual(len(drained), 5)
        self.assertEqual(roller.drain_records(), ())

    def test_deterministic_seed_replay(self) -> None:
        r1 = DiceRoller(seed="lancer-seed")
        r2 = DiceRoller(seed="lancer-seed")
        rolls1 = [r1.roll(2, 6, label="dmg"), r1.roll(1, 20, label="atk")]
        rolls2 = [r2.roll(2, 6, label="dmg"), r2.roll(1, 20, label="atk")]
        self.assertEqual(rolls1, rolls2)

    def test_roll_override_and_validation(self) -> None:
        roller = DiceRoller(seed=1, overrides={"atk": (19,), "dmg": (6, 5)})
        atk = roller.roll(1, 20, label="atk")
        self.assertTrue(atk.overridden)
        self.assertEqual(atk.rolls, (19,))
        self.assertEqual(atk.total, 19)

        dmg = roller.roll(2, 6, label="dmg")
        self.assertTrue(dmg.overridden)
        self.assertEqual(dmg.total, 11)

        # Wrong count override raises EngineError
        roller.set_overrides({"bad_count": (1, 2)})
        with self.assertRaises(EngineError):
            roller.roll(1, 6, label="bad_count")

        # Out-of-range override raises EngineError
        roller.set_overrides({"bad_range": (7,)})
        with self.assertRaises(EngineError):
            roller.roll(1, 6, label="bad_range")

    def test_ceil_div(self) -> None:
        self.assertEqual(ceil_div(1, 2), 1)
        self.assertEqual(ceil_div(5, 2), 3)
        self.assertEqual(ceil_div(6, 2), 3)
        self.assertEqual(ceil_div(0, 2), 0)
        with self.assertRaises(ValueError):
            ceil_div(4, 0)


if __name__ == "__main__":
    unittest.main()
