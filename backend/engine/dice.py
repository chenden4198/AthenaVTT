from __future__ import annotations

import random
from collections.abc import Mapping

from backend.engine.intents import EngineError
from backend.engine.models import DiceRollRecord


def ceil_div(numerator: int, denominator: int) -> int:
    """Divide numerator by denominator, always rounding up (Lancer Golden Rule II)."""
    if denominator <= 0:
        raise ValueError(f"denominator must be positive, got {denominator}")
    return -(-numerator // denominator)


class DiceRoller:
    """Seeded, override-aware NdS dice roller with per-step roll recording."""

    def __init__(
        self,
        seed: int | str | None = None,
        overrides: Mapping[str, tuple[int, ...]] | None = None,
    ) -> None:
        self._rng = random.Random(seed)
        self._overrides: dict[str, tuple[int, ...]] = dict(overrides or {})
        self._records: list[DiceRollRecord] = []

    def set_overrides(
        self, overrides: Mapping[str, tuple[int, ...]] | None
    ) -> None:
        self._overrides = dict(overrides or {})

    def roll(self, count: int, sides: int, *, label: str) -> DiceRollRecord:
        if count < 1:
            raise ValueError(f"dice count must be >= 1, got {count}")
        if sides < 1:
            raise ValueError(f"dice sides must be >= 1, got {sides}")

        if label in self._overrides:
            vals = self._overrides.pop(label)
            if len(vals) != count:
                raise EngineError(
                    f"Roll override '{label}' expected {count} dice, got {len(vals)}"
                )
            for v in vals:
                if v < 1 or v > sides:
                    raise EngineError(
                        f"Roll override '{label}' value {v} out of range 1..{sides}"
                    )
            rolls = tuple(vals)
            overridden = True
        else:
            rolls = tuple(self._rng.randint(1, sides) for _ in range(count))
            overridden = False

        record = DiceRollRecord(
            label=label,
            count=count,
            sides=sides,
            rolls=rolls,
            total=sum(rolls),
            overridden=overridden,
        )
        self._records.append(record)
        return record

    def drain_records(self) -> tuple[DiceRollRecord, ...]:
        records = tuple(self._records)
        self._records.clear()
        self._overrides.clear()
        return records
