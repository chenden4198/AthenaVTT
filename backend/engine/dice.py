from __future__ import annotations

import random
from collections.abc import Mapping

from backend.engine.intents import EngineError
from backend.engine.models import DiceRollRecord, DiceTerm, DiceTermRoll


def ceil_div(numerator: int, denominator: int) -> int:
    """Divide numerator by denominator, always rounding up (Lancer Golden Rule II)."""
    if denominator <= 0:
        raise ValueError(f"denominator must be positive, got {denominator}")
    return -(-numerator // denominator)


class DiceRoller:
    """Seeded, override-aware NdS and heterogeneous dice roller with per-step roll recording."""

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

    def roll(
        self, count: int, sides: int, *, label: str, flat: int = 0
    ) -> DiceRollRecord:
        return self.roll_terms((DiceTerm(count=count, sides=sides),), label=label, flat=flat)

    def roll_terms(
        self,
        terms: tuple[DiceTerm, ...],
        *,
        label: str,
        flat: int = 0,
    ) -> DiceRollRecord:
        for term in terms:
            if term.count < 1:
                raise ValueError(f"dice count must be >= 1, got {term.count}")
            if term.sides < 1:
                raise ValueError(f"dice sides must be >= 1, got {term.sides}")

        expected_dice = sum(term.count for term in terms)
        term_rolls: list[DiceTermRoll] = []

        if label in self._overrides:
            vals = self._overrides.pop(label)
            if len(vals) != expected_dice:
                raise EngineError(
                    f"Roll override '{label}' expected {expected_dice} dice, got {len(vals)}"
                )
            cursor = 0
            for term in terms:
                chunk = tuple(vals[cursor : cursor + term.count])
                cursor += term.count
                for v in chunk:
                    if v < 1 or v > term.sides:
                        raise EngineError(
                            f"Roll override '{label}' value {v} out of range 1..{term.sides}"
                        )
                term_rolls.append(DiceTermRoll(sides=term.sides, rolls=chunk))
            overridden = True
        else:
            for term in terms:
                rolled = tuple(
                    self._rng.randint(1, term.sides) for _ in range(term.count)
                )
                term_rolls.append(DiceTermRoll(sides=term.sides, rolls=rolled))
            overridden = False

        total = sum(sum(tr.rolls) for tr in term_rolls) + flat
        record = DiceRollRecord(
            label=label,
            terms=tuple(term_rolls),
            total=total,
            flat=flat,
            overridden=overridden,
        )
        self._records.append(record)
        return record

    def drain_records(self) -> tuple[DiceRollRecord, ...]:
        records = tuple(self._records)
        self._records.clear()
        self._overrides.clear()
        return records
