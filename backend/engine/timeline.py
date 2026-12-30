from __future__ import annotations

from datetime import UTC, datetime

from backend.engine.intents import (
    CombatRewoundEvent,
    EngineError,
    GMRewindIntent,
    Intent,
    LogEntry,
)
from backend.engine.models import CombatState
from backend.engine.reducer import step
from backend.engine.registry import EngineContext


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class CombatTimeline:
    """Append-only chronological combat log with O(1) GM rewind."""

    def __init__(self, entries: list[LogEntry]) -> None:
        self._entries = entries

    @classmethod
    def create(
        cls, initial_state: CombatState, timestamp: str | None = None
    ) -> CombatTimeline:
        ts = timestamp if timestamp is not None else _utc_now_iso()
        root = LogEntry(
            seq=0,
            timestamp=ts,
            intent=None,
            snapshot=initial_state,
        )
        return cls([root])

    @property
    def entries(self) -> tuple[LogEntry, ...]:
        return tuple(self._entries)

    @property
    def current_state(self) -> CombatState:
        return self._entries[-1].snapshot

    def dispatch(
        self,
        intent: Intent,
        ctx: EngineContext,
        *,
        timestamp: str | None = None,
    ) -> LogEntry:
        ts = timestamp if timestamp is not None else _utc_now_iso()
        seq = len(self._entries)

        if isinstance(intent, GMRewindIntent):
            if intent.target_seq < 0 or intent.target_seq >= len(self._entries):
                raise EngineError(
                    f"Rewind target_seq {intent.target_seq} out of bounds 0..{len(self._entries) - 1}"
                )
            restored = self._entries[intent.target_seq].snapshot
            entry = LogEntry(
                seq=seq,
                timestamp=ts,
                intent=intent,
                snapshot=restored,
                events=(
                    CombatRewoundEvent(
                        target_seq=intent.target_seq, reason=intent.reason
                    ),
                ),
                dice_rolls=(),
                reverted_to_seq=intent.target_seq,
            )
            self._entries.append(entry)
            return entry

        result = step(self.current_state, intent, ctx)
        entry = LogEntry(
            seq=seq,
            timestamp=ts,
            intent=intent,
            snapshot=result.state,
            events=result.events,
            dice_rolls=result.dice_rolls,
        )
        self._entries.append(entry)
        return entry
