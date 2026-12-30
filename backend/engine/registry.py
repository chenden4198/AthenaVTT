from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from backend.engine.dice import DiceRoller
from backend.engine.intents import EngineError, EngineOp
from backend.engine.models import (
    ActionCost,
    ActionGrant,
    ActionId,
    CombatState,
    EntityId,
    HookId,
    PromptOption,
    ReactionGrant,
    StatModifier,
    TriggerEntry,
    TriggerTiming,
    TurnBudget,
    WeaponProfile,
)


class SpatialQuery:
    """Spatial query implementation (permissive stub until hex grid layer is wired)."""

    def distance(self, state: CombatState, a: EntityId, b: EntityId) -> int:
        ea = state.entities.get(a)
        eb = state.entities.get(b)
        if (
            ea is not None
            and eb is not None
            and ea.position is not None
            and eb.position is not None
        ):
            return max(
                abs(ea.position[0] - eb.position[0]),
                abs(ea.position[1] - eb.position[1]),
            )
        return 1

    def is_adjacent(self, state: CombatState, a: EntityId, b: EntityId) -> bool:
        return self.distance(state, a, b) <= 1

    def has_line_of_sight(
        self, state: CombatState, a: EntityId, b: EntityId
    ) -> bool:
        return True

    def cover_level(
        self, state: CombatState, attacker: EntityId, target: EntityId
    ) -> int:
        return 0

    def in_threat(
        self,
        state: CombatState,
        attacker: EntityId,
        target: EntityId,
        weapon_threat: int = 1,
    ) -> bool:
        return self.distance(state, attacker, target) <= weapon_threat

    def can_enter_space(
        self, state: CombatState, entity_id: EntityId, pos: tuple[int, int]
    ) -> bool:
        return True

    def is_dangerous_terrain(
        self, state: CombatState, entity_id: EntityId, pos: tuple[int, int]
    ) -> bool:
        return False


type ActionHandler = Callable[
    [CombatState, EntityId, Mapping[str, object], EngineContext],
    tuple[EngineOp, ...],
]
type ActionLegalityPredicate = Callable[
    [CombatState, EntityId, EngineContext], bool
]
type ReactionPredicate = Callable[
    [CombatState, EntityId, Mapping[str, object], EngineContext], bool
]


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    action_id: ActionId
    cost: ActionCost
    handler: ActionHandler
    legality_predicate: ActionLegalityPredicate | None = None
    reaction_timing: TriggerTiming | None = None
    reaction_predicate: ReactionPredicate | None = None
    allow_duplicate: bool = False
    tags: frozenset[str] = frozenset()


class ActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[ActionId, ActionDefinition] = {}

    def register(
        self, definition: ActionDefinition, *, overwrite: bool = False
    ) -> None:
        if definition.action_id in self._actions and not overwrite:
            raise ValueError(
                f"Action '{definition.action_id}' is already registered"
            )
        self._actions[definition.action_id] = definition

    def get(self, action_id: ActionId) -> ActionDefinition | None:
        return self._actions.get(action_id)

    def require(self, action_id: ActionId) -> ActionDefinition:
        defn = self._actions.get(action_id)
        if defn is None:
            raise EngineError(f"Unknown action '{action_id}'")
        return defn

    def list_all(self) -> tuple[ActionDefinition, ...]:
        return tuple(self._actions.values())


type TriggerPredicate = Callable[
    [CombatState, Mapping[str, object], EngineContext], bool
]
type TriggerHandler = Callable[
    [CombatState, TriggerEntry, Mapping[str, object], EngineContext],
    tuple[EngineOp, ...],
]
type StatModifierHook = Callable[
    [CombatState, EntityId, EngineContext], tuple[StatModifier, ...]
]
type FlagModifierHook = Callable[
    [CombatState, EntityId, frozenset[str], EngineContext], frozenset[str]
]
type BudgetModifierHook = Callable[
    [CombatState, EntityId, TurnBudget, EngineContext], TurnBudget
]
type ActionFilterHook = Callable[
    [CombatState, EntityId, ActionGrant | ReactionGrant, EngineContext], bool
]
type ChoiceCallback = Callable[
    [CombatState, PromptOption, Mapping[str, object], EngineContext],
    tuple[EngineOp, ...],
]
type TurnSelectorHook = Callable[
    [CombatState, EngineContext], tuple[EntityId, ...] | None
]
type TurnCoActorHook = Callable[
    [CombatState, EntityId, EngineContext], tuple[EntityId, ...]
]
type LinkedMoverHook = Callable[
    [CombatState, EntityId, EngineContext], tuple[EntityId, ...]
]
type CombatEndHook = Callable[[CombatState, EngineContext], str | None]


@dataclass(frozen=True, slots=True)
class TriggerHook:
    hook_id: HookId
    timing: TriggerTiming
    predicate: TriggerPredicate
    handler: TriggerHandler
    priority: int = 0
    source_entity_id: EntityId | None = None
    label: str = ""


class HookRegistry:
    def __init__(self) -> None:
        self._triggers: dict[HookId, TriggerHook] = {}
        self.stat_modifiers: list[StatModifierHook] = []
        self.flag_modifiers: list[FlagModifierHook] = []
        self.budget_modifiers: list[BudgetModifierHook] = []
        self.action_filters: list[ActionFilterHook] = []
        self.choice_callbacks: dict[HookId, ChoiceCallback] = {}
        self.select_next_turn: TurnSelectorHook | None = None
        self.resolve_turn_co_actors: list[TurnCoActorHook] = []
        self.linked_mover_hooks: list[LinkedMoverHook] = []
        self.should_end_combat: CombatEndHook | None = None

    def register_trigger(self, hook: TriggerHook) -> None:
        self._triggers[hook.hook_id] = hook

    def get_trigger(self, hook_id: HookId) -> TriggerHook | None:
        return self._triggers.get(hook_id)

    def matching_triggers(
        self,
        state: CombatState,
        timing: TriggerTiming,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[TriggerEntry, ...]:
        entries: list[TriggerEntry] = []
        for hook in self._triggers.values():
            if hook.timing != timing:
                continue
            if hook.predicate(state, payload, ctx):
                entries.append(
                    TriggerEntry(
                        hook_id=hook.hook_id,
                        timing=timing,
                        priority=hook.priority,
                        source_entity_id=hook.source_entity_id,
                        label=hook.label or hook.hook_id,
                        payload=payload,
                    )
                )
        return tuple(entries)

    def register_stat_modifier(self, hook: StatModifierHook) -> None:
        self.stat_modifiers.append(hook)

    def register_flag_modifier(self, hook: FlagModifierHook) -> None:
        self.flag_modifiers.append(hook)

    def register_budget_modifier(self, hook: BudgetModifierHook) -> None:
        self.budget_modifiers.append(hook)

    def register_action_filter(self, hook: ActionFilterHook) -> None:
        self.action_filters.append(hook)

    def register_choice_callback(
        self, hook_id: HookId, callback: ChoiceCallback
    ) -> None:
        self.choice_callbacks[hook_id] = callback

    def register_turn_co_actor_hook(self, hook: TurnCoActorHook) -> None:
        self.resolve_turn_co_actors.append(hook)

    def register_linked_mover_hook(self, hook: LinkedMoverHook) -> None:
        self.linked_mover_hooks.append(hook)


type WeaponHandler = Callable[
    [
        CombatState,
        EntityId,
        WeaponProfile,
        tuple[EntityId, ...],
        Mapping[str, object],
        EngineContext,
    ],
    tuple[EngineOp, ...],
]


class WeaponRegistry:
    """Maps weapon handler_ids to specific weapon simulation functions."""

    def __init__(self, default_handler: WeaponHandler | None = None) -> None:
        self._handlers: dict[str, WeaponHandler] = {}
        self.default_handler: WeaponHandler | None = default_handler

    def register(
        self, handler_id: str, handler: WeaponHandler, *, overwrite: bool = False
    ) -> None:
        if handler_id in self._handlers and not overwrite:
            raise ValueError(
                f"Weapon handler '{handler_id}' is already registered"
            )
        self._handlers[handler_id] = handler

    def get(self, handler_id: str) -> WeaponHandler | None:
        return self._handlers.get(handler_id)

    def resolve(self, weapon: WeaponProfile) -> WeaponHandler | None:
        if weapon.handler_id is not None:
            handler = self._handlers.get(weapon.handler_id)
            if handler is not None:
                return handler
        return self.default_handler


@dataclass(frozen=True, slots=True)
class EngineContext:
    rng: DiceRoller = field(default_factory=DiceRoller)
    spatial: SpatialQuery = field(default_factory=SpatialQuery)
    actions: ActionRegistry = field(default_factory=ActionRegistry)
    weapons: WeaponRegistry = field(default_factory=WeaponRegistry)
    hooks: HookRegistry = field(default_factory=HookRegistry)
