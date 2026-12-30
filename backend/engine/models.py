from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from frozendict import frozendict

type EntityId = str
type TeamId = int
type TurnId = str
type ActionId = str
type EffectId = str
type HookId = str
type MountId = str
type WeaponId = str
type SystemId = str
type PromptId = str


class EntityKind(StrEnum):
    CHARACTER = "CHARACTER"
    OBJECT = "OBJECT"


class EntitySubtype(StrEnum):
    MECH = "MECH"
    PILOT = "PILOT"
    DRONE = "DRONE"
    DEPLOYABLE = "DEPLOYABLE"
    MINE = "MINE"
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


class MountType(StrEnum):
    AUXILIARY = "AUXILIARY"
    MAIN = "MAIN"
    HEAVY = "HEAVY"
    AUX_AUX = "AUX_AUX"
    MAIN_AUX = "MAIN_AUX"
    FLEXIBLE = "FLEXIBLE"
    INTEGRATED = "INTEGRATED"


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


class ActionStage(StrEnum):
    BEFORE = "BEFORE"
    EXECUTE = "EXECUTE"
    AFTER = "AFTER"


class MoveStage(StrEnum):
    BEFORE = "BEFORE"
    STEP = "STEP"
    AFTER = "AFTER"


@dataclass(frozen=True, slots=True)
class Tag:
    name: str
    value: int | str | None = None


@dataclass(frozen=True, slots=True)
class DiceTerm:
    count: int
    sides: int


@dataclass(frozen=True, slots=True)
class DamageSpec:
    damage_type: DamageType
    dice: tuple[DiceTerm, ...] = ()
    flat: int = 0


@dataclass(frozen=True, slots=True)
class PatternSpec:
    kind: PatternKind
    size: int


@dataclass(frozen=True, slots=True)
class MountSlot:
    mount_id: MountId
    slot_type: MountType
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
    handler_id: str | None = None


@dataclass(frozen=True, slots=True)
class SystemProfile:
    system_id: SystemId
    name: str
    sp_cost: int = 0
    tags: tuple[Tag, ...] = ()
    destroyed: bool = False
    uses_remaining: int | None = None
    granted_actions: tuple[ActionId, ...] = ()
    stat_modifiers: tuple[StatModifier, ...] = ()


@dataclass(frozen=True, slots=True)
class ActionGrant:
    action_id: ActionId
    name: str
    cost: ActionCost
    source_id: str | None = None
    tags: tuple[Tag, ...] = ()
    uses_remaining: int | None = None


@dataclass(frozen=True, slots=True)
class ReactionGrant:
    action_id: ActionId
    name: str
    source_id: str | None = None
    tags: tuple[Tag, ...] = ()
    uses_remaining: int | None = None
    max_uses_per_round: int | None = 1
    uses_since_last_turn: int = 0
    trigger_timing: TriggerTiming | None = None
    grant_id: str = ""

    def __post_init__(self) -> None:
        if not self.grant_id:
            default_id = (
                f"{self.action_id}:{self.source_id}"
                if self.source_id
                else self.action_id
            )
            object.__setattr__(self, "grant_id", default_id)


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
    duration: Duration = Duration(DurationKind.UNTIL_CLEARED)
    stat_modifiers: tuple[StatModifier, ...] = ()
    add_flags: frozenset[str] = frozenset()
    remove_flags: frozenset[str] = frozenset()
    tags: tuple[Tag, ...] = ()
    data: Mapping[str, object] = field(default_factory=frozendict)


@dataclass(frozen=True, slots=True)
class EntityStats:
    size: int | float
    hp_max: int
    armor: int
    evasion: int
    edef: int
    speed: int
    sensor_range: int
    tech_attack: int
    save_target: int
    heat_cap: int
    structure_max: int
    stress_max: int
    repairs_max: int
    hull: int
    agility: int
    systems: int
    engineering: int
    grit: int


@dataclass(frozen=True, slots=True)
class EntityResources:
    hp: int
    overshield: int = 0
    heat: int = 0
    burn: int = 0
    structure: int = 0
    stress: int = 0
    repairs: int = 0
    overcharge_count: int = 0
    core_power: int = 0

    @classmethod
    def from_stats(
        cls, stats: EntityStats, *, core_power: int = 0
    ) -> EntityResources:
        return cls(
            hp=stats.hp_max,
            structure=stats.structure_max,
            stress=stats.stress_max,
            repairs=stats.repairs_max,
            core_power=core_power,
        )


@dataclass(frozen=True, slots=True)
class CombatEntity:
    id: EntityId
    name: str
    team: TeamId | None
    base_stats: EntityStats
    resources: EntityResources
    kind: EntityKind = EntityKind.CHARACTER
    subtype: EntitySubtype = EntitySubtype.MECH
    activations_per_round: int = 1
    position: tuple[int, int] | None = None
    destroyed: bool = False
    flags: frozenset[str] = frozenset()
    tags: tuple[Tag, ...] = ()
    mounts: tuple[MountSlot, ...] = ()
    weapons: tuple[WeaponProfile, ...] = ()
    systems: tuple[SystemProfile, ...] = ()
    granted_actions: tuple[ActionGrant, ...] = ()
    granted_reactions: tuple[ReactionGrant, ...] = ()
    active_effects: tuple[ActiveEffect, ...] = ()
    owner_id: EntityId | None = None


def is_allied(a: CombatEntity, b: CombatEntity) -> bool:
    """Return True if b is allied to a (characters never count as allied to themselves)."""
    return a.id != b.id and a.team is not None and a.team == b.team


def is_hostile(a: CombatEntity, b: CombatEntity) -> bool:
    """Return True if a and b belong to different teams."""
    return a.team is not None and b.team is not None and a.team != b.team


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
    spent_by_actor: Mapping[EntityId, TurnSpent] = field(default_factory=frozendict)
    reactions_used_by_actor: Mapping[EntityId, int] = field(default_factory=frozendict)
    turn_start_dispatched: bool = False
    turn_end_dispatched: bool = False


@dataclass(frozen=True, slots=True)
class TurnBudget:
    move_spaces: int
    quick_actions: int = 2
    full_actions: int = 1
    standard_moves: int = 1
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
    payload: Mapping[str, object] = field(default_factory=frozendict)


@dataclass(frozen=True, slots=True)
class PromptOption:
    choice_id: str
    label: str
    actor_id: EntityId | None = None
    action_id: ActionId | None = None
    payload: Mapping[str, object] = field(default_factory=frozendict)


@dataclass(frozen=True, slots=True)
class PendingPrompt:
    prompt_id: PromptId
    kind: PromptKind
    title: str
    options: tuple[PromptOption, ...] = ()
    allowed_actor_ids: tuple[EntityId, ...] = ()
    gm_only: bool = False
    frame_seq: int | None = None
    metadata: Mapping[str, object] = field(default_factory=frozendict)


@dataclass(frozen=True, slots=True)
class DiceTermRoll:
    sides: int
    rolls: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class DiceRollRecord:
    label: str
    terms: tuple[DiceTermRoll, ...]
    total: int
    flat: int = 0
    overridden: bool = False


@dataclass(frozen=True, slots=True)
class ActionFrame:
    frame_seq: int
    actor_id: EntityId
    action_id: ActionId
    cost: ActionCost
    target_ids: tuple[EntityId, ...] = ()
    payload: Mapping[str, object] = field(default_factory=frozendict)
    is_reaction: bool = False
    reaction_grant_id: str | None = None
    stage: ActionStage = ActionStage.BEFORE
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class MoveFrame:
    frame_seq: int
    actor_id: EntityId
    path: tuple[tuple[int, int], ...]
    involuntary: bool = False
    linked_actor_ids: tuple[EntityId, ...] = ()
    step_index: int = 0
    spaces_moved: int = 0
    stage: MoveStage = MoveStage.BEFORE
    cancelled: bool = False


@dataclass(frozen=True, slots=True)
class TimingWindowFrame:
    frame_seq: int
    timing: TriggerTiming
    payload: Mapping[str, object] = field(default_factory=frozendict)
    triggering_actor_id: EntityId | None = None
    resolved_trigger_ids: tuple[HookId, ...] = ()
    handled_reaction_keys: tuple[str, ...] = ()
    awaiting_prompt_id: PromptId | None = None


@dataclass(frozen=True, slots=True)
class ChoiceFrame:
    frame_seq: int
    actor_id: EntityId | None
    title: str
    options: tuple[PromptOption, ...]
    callback_hook_id: HookId
    payload: Mapping[str, object] = field(default_factory=frozendict)
    awaiting_prompt_id: PromptId | None = None


type ResolutionFrame = (
    ActionFrame
    | MoveFrame
    | TimingWindowFrame
    | ChoiceFrame
)


@dataclass(frozen=True, slots=True)
class PausedTurn:
    turn: ActiveTurn
    saved_stack: tuple[ResolutionFrame, ...] = ()


@dataclass(frozen=True, slots=True)
class CombatState:
    combat_id: str
    round_number: int = 0
    phase: CombatPhase = CombatPhase.INIT
    next_team: TeamId | None = None
    last_turn_team: TeamId | None = None
    activations_remaining: Mapping[EntityId, int] = field(default_factory=frozendict)
    active_turn: ActiveTurn | None = None
    paused_turns: tuple[PausedTurn, ...] = ()
    entities: Mapping[EntityId, CombatEntity] = field(default_factory=frozendict)
    resolution_stack: tuple[ResolutionFrame, ...] = ()
    pending_prompt: PendingPrompt | None = None
    turn_counter: int = 0
    next_frame_seq: int = 1
