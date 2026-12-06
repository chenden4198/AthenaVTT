from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from backend.engine.models import (
    ActionCost,
    ActionId,
    ActiveEffect,
    CombatState,
    DiceRollRecord,
    EffectId,
    EntityId,
    HookId,
    PendingPrompt,
    PromptId,
    PromptKind,
    ResolutionFrame,
    TeamId,
    TriggerTiming,
    TurnId,
    freeze_map,
)


class EngineError(Exception):
    """Raised when an invalid intent or illegal state transition is dispatched."""


# ---------------------------------------------------------------------------
# Intents
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StartCombatIntent:
    pass


@dataclass(frozen=True, slots=True)
class EndCombatIntent:
    reason: str = ""


@dataclass(frozen=True, slots=True)
class SelectTurnIntent:
    actor_ids: tuple[EntityId, ...]
    consume_activation: bool = True
    bypass_schedule: bool = False


@dataclass(frozen=True, slots=True)
class UseActionIntent:
    actor_id: EntityId
    action_id: ActionId
    target_ids: tuple[EntityId, ...] = ()
    payload: Mapping[str, object] = field(default_factory=freeze_map)
    roll_overrides: Mapping[str, tuple[int, ...]] = field(default_factory=freeze_map)


@dataclass(frozen=True, slots=True)
class MoveIntent:
    actor_id: EntityId
    path: tuple[tuple[int, int], ...]
    involuntary: bool = False


@dataclass(frozen=True, slots=True)
class EndTurnIntent:
    actor_id: EntityId | None = None


@dataclass(frozen=True, slots=True)
class RespondPromptIntent:
    prompt_id: PromptId
    choice_id: str
    actor_id: EntityId | None = None
    payload: Mapping[str, object] = field(default_factory=freeze_map)
    roll_overrides: Mapping[str, tuple[int, ...]] = field(default_factory=freeze_map)


type GMOverrideOp = Literal[
    "set_resource",
    "add_effect",
    "remove_effect",
    "set_activations",
    "set_next_team",
    "force_end_turn",
    "custom_note",
]


@dataclass(frozen=True, slots=True)
class GMOverrideIntent:
    operation: GMOverrideOp
    target_entity_id: EntityId | None = None
    payload: Mapping[str, object] = field(default_factory=freeze_map)
    note: str = ""


@dataclass(frozen=True, slots=True)
class GMRewindIntent:
    target_seq: int
    reason: str = ""


type Intent = (
    StartCombatIntent
    | EndCombatIntent
    | SelectTurnIntent
    | UseActionIntent
    | MoveIntent
    | EndTurnIntent
    | RespondPromptIntent
    | GMOverrideIntent
    | GMRewindIntent
)


# ---------------------------------------------------------------------------
# Game Events
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CombatStartedEvent:
    combat_id: str


@dataclass(frozen=True, slots=True)
class CombatEndedEvent:
    combat_id: str
    reason: str = ""


@dataclass(frozen=True, slots=True)
class RoundStartedEvent:
    round_number: int
    starting_team: TeamId | None


@dataclass(frozen=True, slots=True)
class RoundEndedEvent:
    round_number: int


@dataclass(frozen=True, slots=True)
class TurnStartedEvent:
    turn_id: TurnId
    round_number: int
    actor_ids: tuple[EntityId, ...]


@dataclass(frozen=True, slots=True)
class TurnEndedEvent:
    turn_id: TurnId
    round_number: int
    actor_ids: tuple[EntityId, ...]


@dataclass(frozen=True, slots=True)
class ActionStartedEvent:
    actor_id: EntityId
    action_id: ActionId
    cost: ActionCost
    target_ids: tuple[EntityId, ...] = ()


@dataclass(frozen=True, slots=True)
class ActionCompletedEvent:
    actor_id: EntityId
    action_id: ActionId
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class MoveStepEvent:
    actor_id: EntityId
    from_pos: tuple[int, int] | None
    to_pos: tuple[int, int]
    step_index: int


@dataclass(frozen=True, slots=True)
class MoveCompletedEvent:
    actor_id: EntityId
    spaces_moved: int
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class EffectAppliedEvent:
    entity_id: EntityId
    effect_id: EffectId
    name: str


@dataclass(frozen=True, slots=True)
class EffectExpiredEvent:
    entity_id: EntityId
    effect_id: EffectId
    name: str
    reason: str = ""


@dataclass(frozen=True, slots=True)
class TriggerFiredEvent:
    hook_id: HookId
    timing: TriggerTiming
    source_entity_id: EntityId | None = None


@dataclass(frozen=True, slots=True)
class ReactionTakenEvent:
    actor_id: EntityId
    action_id: ActionId
    timing: TriggerTiming


@dataclass(frozen=True, slots=True)
class PromptOpenedEvent:
    prompt_id: PromptId
    kind: PromptKind
    title: str


@dataclass(frozen=True, slots=True)
class PromptResolvedEvent:
    prompt_id: PromptId
    choice_id: str
    actor_id: EntityId | None = None


@dataclass(frozen=True, slots=True)
class GMOverrideEvent:
    operation: str
    target_entity_id: EntityId | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class CombatRewoundEvent:
    target_seq: int
    reason: str = ""


type GameEvent = (
    CombatStartedEvent
    | CombatEndedEvent
    | RoundStartedEvent
    | RoundEndedEvent
    | TurnStartedEvent
    | TurnEndedEvent
    | ActionStartedEvent
    | ActionCompletedEvent
    | MoveStepEvent
    | MoveCompletedEvent
    | EffectAppliedEvent
    | EffectExpiredEvent
    | TriggerFiredEvent
    | ReactionTakenEvent
    | PromptOpenedEvent
    | PromptResolvedEvent
    | GMOverrideEvent
    | CombatRewoundEvent
)


# ---------------------------------------------------------------------------
# Engine Operations (returned by action handlers and trigger hooks)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ApplyEffectOp:
    entity_id: EntityId
    effect: ActiveEffect


@dataclass(frozen=True, slots=True)
class RemoveEffectOp:
    entity_id: EntityId
    effect_id: EffectId
    reason: str = "removed"


@dataclass(frozen=True, slots=True)
class PatchResourcesOp:
    entity_id: EntityId
    updates: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class PatchEntityFlagsOp:
    entity_id: EntityId
    add: frozenset[str] = frozenset()
    remove: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class PushFrameOp:
    frame: ResolutionFrame


@dataclass(frozen=True, slots=True)
class CancelParentFrameOp:
    reason: str = ""


@dataclass(frozen=True, slots=True)
class EmitEventOp:
    event: GameEvent


@dataclass(frozen=True, slots=True)
class UpdateActivationsOp:
    entity_id: EntityId
    delta: int | None = None
    set_to: int | None = None


@dataclass(frozen=True, slots=True)
class SetNextTeamOp:
    team: TeamId | None


@dataclass(frozen=True, slots=True)
class TransformStateOp:
    fn: Callable[[CombatState], CombatState]


type EngineOp = (
    ApplyEffectOp
    | RemoveEffectOp
    | PatchResourcesOp
    | PatchEntityFlagsOp
    | PushFrameOp
    | CancelParentFrameOp
    | EmitEventOp
    | UpdateActivationsOp
    | SetNextTeamOp
    | TransformStateOp
)


# ---------------------------------------------------------------------------
# Step Results & Timeline Records
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LogEntry:
    seq: int
    timestamp: str
    intent: Intent | None
    snapshot: CombatState
    events: tuple[GameEvent, ...] = ()
    dice_rolls: tuple[DiceRollRecord, ...] = ()
    reverted_to_seq: int | None = None


@dataclass(frozen=True, slots=True)
class StepResult:
    state: CombatState
    events: tuple[GameEvent, ...] = ()
    dice_rolls: tuple[DiceRollRecord, ...] = ()
    pending_prompt: PendingPrompt | None = None
