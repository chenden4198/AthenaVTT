from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from backend.engine.intents import GameEvent, Intent


def freeze_map[K, V](data: Mapping[K, V] | None = None) -> Mapping[K, V]:
    """Return an immutable MappingProxyType copy of a mapping."""
    return MappingProxyType(dict(data or {}))


type EntityId = str
type TurnId = str
type ActionId = str
type EffectId = str
type HookId = str
type MountId = str
type WeaponId = str
type SystemId = str
type PromptId = str


class Faction(StrEnum):
    ALLIED = "ALLIED"
    HOSTILE = "HOSTILE"
    NEUTRAL = "NEUTRAL"


class EntityKind(StrEnum):
    CHARACTER = "CHARACTER"
    OBJECT = "OBJECT"


class CombatPhase(StrEnum):
    INIT = "INIT"
    AWAITING_TURN = "AWAITING_TURN"
    IN_TURN = "IN_TURN"
    ROUND_END = "ROUND_END"
    ENDED = "ENDED"


class TurnPhase(StrEnum):
    START = "START"
    ACTIVE = "ACTIVE"
    END = "END"


class ActionCost(StrEnum):
    QUICK = "QUICK"
    FULL = "FULL"
    PROTOCOL = "PROTOCOL"
    FREE = "FREE"
    REACTION = "REACTION"
    OVERCHARGE = "OVERCHARGE"


class DurationKind(StrEnum):
    START_OF_NEXT_TURN = "START_OF_NEXT_TURN"
    END_OF_CURRENT_TURN = "END_OF_CURRENT_TURN"
    END_OF_NEXT_TURN = "END_OF_NEXT_TURN"
    COUNTDOWN = "COUNTDOWN"
    END_OF_SCENE = "END_OF_SCENE"
    UNTIL_CLEARED = "UNTIL_CLEARED"


class DamageType(StrEnum):
    KINETIC = "KINETIC"
    EXPLOSIVE = "EXPLOSIVE"
    ENERGY = "ENERGY"
    BURN = "BURN"
    HEAT = "HEAT"
    VARIABLE = "VARIABLE"


class WeaponSize(StrEnum):
    AUXILIARY = "AUXILIARY"
    MAIN = "MAIN"
    HEAVY = "HEAVY"
    SUPERHEAVY = "SUPERHEAVY"


class WeaponType(StrEnum):
    MELEE = "MELEE"
    RIFLE = "RIFLE"
    CANNON = "CANNON"
    LAUNCHER = "LAUNCHER"
    CQB = "CQB"
    NEXUS = "NEXUS"


class AttackKind(StrEnum):
    MELEE = "MELEE"
    RANGED = "RANGED"
    TECH = "TECH"


class PatternKind(StrEnum):
    LINE = "LINE"
    CONE = "CONE"
    BLAST = "BLAST"
    BURST = "BURST"


class CheckStat(StrEnum):
    HULL = "HULL"
    AGILITY = "AGILITY"
    SYSTEMS = "SYSTEMS"
    ENGINEERING = "ENGINEERING"
    GRIT = "GRIT"


class ModStage(StrEnum):
    ADD = "ADD"
    MULTIPLY = "MULTIPLY"
    CAP = "CAP"
    OVERRIDE = "OVERRIDE"


class TriggerTiming(StrEnum):
    ON_ROUND_START = "ON_ROUND_START"
    ON_ROUND_END = "ON_ROUND_END"
    ON_TURN_START = "ON_TURN_START"
    ON_TURN_END = "ON_TURN_END"
    BEFORE_MOVE_START = "BEFORE_MOVE_START"
    ON_STEP_ENTER = "ON_STEP_ENTER"
    AFTER_MOVE = "AFTER_MOVE"
    ON_ATTACK_DECLARED = "ON_ATTACK_DECLARED"
    BEFORE_ATTACK_ROLL = "BEFORE_ATTACK_ROLL"
    ON_ATTACK_ROLL = "ON_ATTACK_ROLL"
    ON_HIT = "ON_HIT"
    ON_CRIT = "ON_CRIT"
    ON_MISS = "ON_MISS"
    BEFORE_DAMAGE_APPLY = "BEFORE_DAMAGE_APPLY"
    ON_DAMAGE_APPLIED = "ON_DAMAGE_APPLIED"
    AFTER_ATTACK_RESOLVES = "AFTER_ATTACK_RESOLVES"
    ON_HEAT_APPLIED = "ON_HEAT_APPLIED"
    ON_BURN_APPLIED = "ON_BURN_APPLIED"
    ON_STRUCTURE_DAMAGE = "ON_STRUCTURE_DAMAGE"
    ON_OVERHEAT = "ON_OVERHEAT"
    ON_DESTROYED = "ON_DESTROYED"
    BEFORE_ACTION = "BEFORE_ACTION"
    AFTER_ACTION = "AFTER_ACTION"
    ON_EFFECT_APPLIED = "ON_EFFECT_APPLIED"
    ON_EFFECT_REMOVED = "ON_EFFECT_REMOVED"


class PromptKind(StrEnum):
    REACTION = "REACTION"
    ORDER = "ORDER"
    CHOICE = "CHOICE"
    TURN_SELECTION = "TURN_SELECTION"


@dataclass(frozen=True, slots=True)
class Tag:
    name: str
    value: int | str | None = None


@dataclass(frozen=True, slots=True)
class DamageSpec:
    damage_type: DamageType
    dice_count: int = 0
    dice_sides: int = 6
    flat: int = 0


@dataclass(frozen=True, slots=True)
class PatternSpec:
    kind: PatternKind
    size: int


@dataclass(frozen=True, slots=True)
class MountSlot:
    mount_id: MountId
    slot_type: str
    weapon_ids: tuple[WeaponId, ...] = ()
    destroyed: bool = False


@dataclass(frozen=True, slots=True)
class WeaponProfile:
    weapon_id: WeaponId
    name: str
    size: WeaponSize
    weapon_type: WeaponType
    attack_kind: AttackKind
    damage: tuple[DamageSpec, ...] = ()
    range_val: int = 1
    threat: int = 1
    pattern: PatternSpec | None = None
    tags: tuple[Tag, ...] = ()
    sp_cost: int = 0
    destroyed: bool = False
    loaded: bool = True
    uses_remaining: int | None = None


@dataclass(frozen=True, slots=True)
class SystemProfile:
    system_id: SystemId
    name: str
    sp_cost: int = 0
    tags: tuple[Tag, ...] = ()
    destroyed: bool = False
    uses_remaining: int | None = None
    granted_actions: tuple[ActionId, ...] = ()


@dataclass(frozen=True, slots=True)
class ActionGrant:
    action_id: ActionId
    name: str
    cost: ActionCost
    source_id: str | None = None
    tags: tuple[Tag, ...] = ()
    uses_remaining: int | None = None


@dataclass(frozen=True, slots=True)
class Duration:
    kind: DurationKind
    applied_on_turn_id: TurnId | None = None
    remaining: int | None = None


@dataclass(frozen=True, slots=True)
class StatModifier:
    stat: str
    stage: ModStage
    value: int | float
    priority: int = 0
    source_id: str | None = None


@dataclass(frozen=True, slots=True)
class ActiveEffect:
    effect_id: EffectId
    name: str
    source_entity_id: EntityId | None = None
    duration: Duration = field(
        default_factory=lambda: Duration(DurationKind.UNTIL_CLEARED)
    )
    stat_modifiers: tuple[StatModifier, ...] = ()
    add_flags: frozenset[str] = frozenset()
    remove_flags: frozenset[str] = frozenset()
    tags: tuple[Tag, ...] = ()
    data: Mapping[str, object] = field(default_factory=freeze_map)


@dataclass(frozen=True, slots=True)
class EntityStats:
    size: int | float = 1
    hp_max: int = 10
    armor: int = 0
    evasion: int = 8
    edef: int = 8
    speed: int = 4
    sensor_range: int = 10
    tech_attack: int = 0
    save_target: int = 10
    heat_cap: int = 6
    structure_max: int = 4
    stress_max: int = 4
    repairs_max: int = 4
    hull: int = 0
    agility: int = 0
    systems: int = 0
    engineering: int = 0
    grit: int = 0


@dataclass(frozen=True, slots=True)
class EntityResources:
    hp: int = 10
    overshield: int = 0
    heat: int = 0
    burn: int = 0
    structure: int = 4
    stress: int = 4
    repairs: int = 4
    overcharge_count: int = 0
    core_power: int = 1


@dataclass(frozen=True, slots=True)
class CombatEntity:
    id: EntityId
    name: str
    faction: Faction
    kind: EntityKind = EntityKind.CHARACTER
    base_stats: EntityStats = field(default_factory=EntityStats)
    resources: EntityResources = field(default_factory=EntityResources)
    activations_per_round: int = 1
    position: tuple[int, int] | None = None
    destroyed: bool = False
    flags: frozenset[str] = frozenset()
    tags: tuple[Tag, ...] = ()
    mounts: tuple[MountSlot, ...] = ()
    weapons: tuple[WeaponProfile, ...] = ()
    systems: tuple[SystemProfile, ...] = ()
    granted_actions: tuple[ActionGrant, ...] = ()
    active_effects: tuple[ActiveEffect, ...] = ()
    reactions_used_this_turn: int = 0
    reaction_uses_since_last_turn: Mapping[ActionId, int] = field(
        default_factory=freeze_map
    )
    owner_id: EntityId | None = None


@dataclass(frozen=True, slots=True)
class TurnSpent:
    quick_actions: int = 0
    full_actions: int = 0
    standard_moves: int = 0
    movement_spent: int = 0
    overcharges_used: int = 0
    protocols_used: tuple[ActionId, ...] = ()
    actions_used: tuple[ActionId, ...] = ()
    has_acted_or_moved: bool = False


@dataclass(frozen=True, slots=True)
class ActiveTurn:
    turn_id: TurnId
    round_number: int
    actor_ids: tuple[EntityId, ...]
    phase: TurnPhase = TurnPhase.START
    spent_by_actor: Mapping[EntityId, TurnSpent] = field(default_factory=freeze_map)


@dataclass(frozen=True, slots=True)
class TurnBudget:
    quick_actions: int = 2
    full_actions: int = 1
    standard_moves: int = 1
    move_spaces: int = 4
    overcharges_per_turn: int = 1
    reactions_per_turn: int = 1
    blocked_actions: frozenset[ActionId] = frozenset()
    blocked_costs: frozenset[ActionCost] = frozenset()
    can_move: bool = True


@dataclass(frozen=True, slots=True)
class TriggerEntry:
    hook_id: HookId
    timing: TriggerTiming
    priority: int = 0
    source_entity_id: EntityId | None = None
    label: str = ""
    payload: Mapping[str, object] = field(default_factory=freeze_map)


@dataclass(frozen=True, slots=True)
class PromptOption:
    choice_id: str
    label: str
    actor_id: EntityId | None = None
    action_id: ActionId | None = None
    payload: Mapping[str, object] = field(default_factory=freeze_map)


@dataclass(frozen=True, slots=True)
class PendingPrompt:
    prompt_id: PromptId
    kind: PromptKind
    title: str
    options: tuple[PromptOption, ...] = ()
    allowed_actor_ids: tuple[EntityId, ...] = ()
    gm_only: bool = False
    frame_seq: int | None = None
    metadata: Mapping[str, object] = field(default_factory=freeze_map)


@dataclass(frozen=True, slots=True)
class DiceRollRecord:
    label: str
    count: int
    sides: int
    rolls: tuple[int, ...]
    total: int
    overridden: bool = False


@dataclass(frozen=True, slots=True)
class ActionFrame:
    frame_seq: int
    actor_id: EntityId
    action_id: ActionId
    cost: ActionCost
    target_ids: tuple[EntityId, ...] = ()
    payload: Mapping[str, object] = field(default_factory=freeze_map)
    is_reaction: bool = False
    stage: Literal["BEFORE", "EXECUTE", "AFTER"] = "BEFORE"
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class MoveFrame:
    frame_seq: int
    actor_id: EntityId
    path: tuple[tuple[int, int], ...]
    involuntary: bool = False
    step_index: int = 0
    spaces_moved: int = 0
    stage: Literal["BEFORE", "STEP", "AFTER"] = "BEFORE"
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class TriggerQueueFrame:
    frame_seq: int
    timing: TriggerTiming
    triggers: tuple[TriggerEntry, ...]
    payload: Mapping[str, object] = field(default_factory=freeze_map)
    awaiting_prompt_id: PromptId | None = None


@dataclass(frozen=True, slots=True)
class ReactionWindowFrame:
    frame_seq: int
    timing: TriggerTiming
    triggering_actor_id: EntityId | None
    eligible_options: tuple[PromptOption, ...]
    payload: Mapping[str, object] = field(default_factory=freeze_map)
    awaiting_prompt_id: PromptId | None = None


@dataclass(frozen=True, slots=True)
class ChoiceFrame:
    frame_seq: int
    actor_id: EntityId | None
    title: str
    options: tuple[PromptOption, ...]
    callback_hook_id: HookId
    payload: Mapping[str, object] = field(default_factory=freeze_map)
    awaiting_prompt_id: PromptId | None = None


type ResolutionFrame = (
    ActionFrame
    | MoveFrame
    | TriggerQueueFrame
    | ReactionWindowFrame
    | ChoiceFrame
)


@dataclass(frozen=True, slots=True)
class CombatState:
    combat_id: str
    round_number: int = 0
    phase: CombatPhase = CombatPhase.INIT
    next_side: Faction = Faction.ALLIED
    last_turn_side: Faction | None = None
    activations_remaining: Mapping[EntityId, int] = field(default_factory=freeze_map)
    active_turn: ActiveTurn | None = None
    entities: Mapping[EntityId, CombatEntity] = field(default_factory=freeze_map)
    resolution_stack: tuple[ResolutionFrame, ...] = ()
    pending_prompt: PendingPrompt | None = None
    turn_counter: int = 0
    next_frame_seq: int = 1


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
