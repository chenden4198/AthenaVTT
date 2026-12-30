# Core Backend Engine Spec (`backend/engine/`)

Authoritative, pure-Python Lancer tactical combat engine. Zero item-, frame-, talent-, or DLC-specific code belongs in `backend/engine/`; all content plugs in through data profiles and typed Python hooks.

## 1. Design Principles
- **Pure functional core:** `step(state: CombatState, intent: Intent, ctx: EngineContext) -> StepResult` never mutates input state or performs I/O.
- **Immutable data (`frozendict`):** `@dataclass(frozen=True, slots=True)` + `tuple`, `frozenset`, and `frozendict` (pinned in [`pyproject.toml`](../../../pyproject.toml)). External Pydantic/JSON boundaries live in `backend/server/` and `backend/lcp_middleware/`.
- **Combat Log is sole source of truth:** `CombatTimeline` is append-only; every `LogEntry` embeds its resulting `CombatState` snapshot. GM rewind appends a new `LogEntry` pointing back to a prior `seq` (true chronological history, O(1) rewind).
- **Explicit DI:** All collaborators (`rng`, `spatial`, `actions`, `hooks`) pass explicitly via `EngineContext`.
- **RAW Standard Lancer first:** Core implements official Section 3 rules; rules-bending DLC/homebrew hooks attach at defined lifecycle and derivation seams without hardcoding special cases.

## 2. Module Map (`backend/engine/`)
| Module | Phase | Responsibility |
| --- | --- | --- |
| `models.py` | 1 | Immutable state, entity, turn, equipment profiles, effects, frames, prompts, roll records |
| `intents.py` | 1 | `Intent` union (player + GM override + GM rewind), `GameEvent` union, `EngineOp` union, `LogEntry`, `StepResult` |
| `dice.py` | 1 | Generic `DiceRoller` (`NdS` + heterogeneous `DiceTerm` rolls, seeded + override-aware); Lancer roll helpers (Phase 2) |
| `registry.py` | 1 | `ActionRegistry`, `WeaponRegistry`, `HookRegistry`, `SpatialQuery`, `EngineContext` |
| `derive.py` | 1 | Pure stat, flag, turn-budget, and legal-action derivation pipelines |
| `scheduler.py` | 1 | Popcorn alternating multi-team turns, multi-activation (Elites/Ultras), co-actor hook, `ActiveTurn` / `PausedTurn` start & end |
| `ops.py` | 1 | Frame/entity state helpers (`alloc_seq`, `push_frame`, `debit_turn_spent`, `debit_action_grant_use`, `apply_ops`) |
| `stack.py` | 1 | Resolution Stack driver (`drain_stack`, `TimingWindowFrame`, `ChoiceFrame`, `ActionFrame`, `MoveFrame`, lockstep linked movement, optional combat-end check) |
| `gm.py` | 1 | `handle_gm_override` for `GMOverrideIntent` operations |
| `reducer.py` | 1 | `step()` FSM + `_handle_respond_prompt` delegating to `ops`, `stack`, `gm`, `scheduler`, `derive` |
| `timeline.py` | 1 | Append-only `CombatTimeline` log with O(1) `GMRewindIntent` |
| `effects.py` | 2 | Core 15 statuses/conditions hooks + duration ticking rules |
| `harm.py` | 2 | Damage/Burn/Heat pipelines, Overshield, Structure & Overheating checks, Meltdown, NHP Cascade |
| `actions.py` | 3 | Standard Section 3 Mech, Pilot, and NPC actions registered in `ActionRegistry` |

## 3. Core Contracts

### 3.1 `CombatState`, `ActiveTurn` & `PausedTurn` (`[LIVE]`)
- Single source of truth: [`backend/engine/models.py`](../../../backend/engine/models.py) (`CombatState`, `ActiveTurn`, `PausedTurn`, `TurnSpent`, `TurnBudget`, `PendingPrompt`, `ResolutionFrame`, `ActionStage`, `MoveStage`) and [`backend/engine/intents.py`](../../../backend/engine/intents.py) (`LogEntry`, `StepResult`).
- `SelectTurnIntent(actor_id)` takes a single independent primary actor; `HookRegistry.resolve_turn_co_actors` derives living non-drone co-actors (e.g. Pilot + AI Mech) into `ActiveTurn.actor_ids` with independent `spent_by_actor` pools while only the primary actor consumes an activation.
- Dynamic interrupting turns (`InterruptTurnOp`) require an active turn, pushing it (including `reactions_used_by_actor`) and its `resolution_stack` onto `CombatState.paused_turns` and resuming them automatically when the interrupting turn ends.

### 3.2 `CombatEntity` (`[LIVE]`)
- Single source of truth: [`backend/engine/models.py`](../../../backend/engine/models.py) (`CombatEntity`, `EntityKind`, `EntitySubtype`, `EntityStats`, `EntityResources`, `MountType`, `MountSlot`, `WeaponProfile`, `SystemProfile`, `ActionGrant`, `ReactionGrant`, `ActiveEffect`, `Duration`, `StatModifier`, `Tag`, `DiceTerm`, `DamageSpec`).
- Unified data model for PC Mechs, Pilots, NPCs, Drones, Deployables, Mines, and Wreckage (no PC/NPC subclasses). `EntityKind` (`CHARACTER` / `OBJECT`) matches core rules; `EntitySubtype` (`MECH`, `PILOT`, `DRONE`, `DEPLOYABLE`, `MINE`, `OBJECT`) captures subtype behavior.
- Numeric `team: TeamId | None` (`1`, `2`, `3`, ...; `None` for unaffiliated objects) with `is_allied(a, b)` and `is_hostile(a, b)` helpers.
- Proactive actions (`granted_actions: tuple[ActionGrant, ...]`) and reactions (`granted_reactions: tuple[ReactionGrant, ...]`, keyed by stable `ReactionGrant.grant_id`) are cleanly separated; per-turn reaction counts live on `ActiveTurn.reactions_used_by_actor` while each `ReactionGrant.uses_since_last_turn` resets at the start of that entity's turn.

### 3.3 Turn Lifecycle & Duration Semantics
- **Popcorn Alternating Multi-Team (RAW default):** Round 1 starts with the lowest active team ID (e.g. `1`). Active teams cycle in ascending order (`1 → 2 → ... → 1`), skipping teams with 0 activations left. Next team after `last_turn_team` opens the following round. `has_independent_turn` strictly excludes destroyed entities, `OBJECT`s (`DEPLOYABLE`, `MINE`, `OBJECT`), `DRONE`s, unaffiliated entities (`team is None`), and `activations_per_round <= 0`.
- **Optional Combat End:** `HookRegistry.should_end_combat` runs in `drain_stack` after non-resuming `finish_turn` when entering `AWAITING_TURN` and in `ROUND_END` after `ON_ROUND_END` triggers drain, transitioning cleanly to `CombatPhase.ENDED` when scenario win/loss conditions are met.
- **Protocols & Ordnance:** Gated automatically via `spent.has_acted_or_moved == False` (no extra phase-end click).
- **Duration Ticking (safe with Elites/Ultras/extra turns via `applied_on_turn_id`):**
  - `START_OF_NEXT_TURN`: expires when target starts a turn where `turn_id != applied_on_turn_id`.
  - `END_OF_CURRENT_TURN`: expires when `turn_id == applied_on_turn_id` ends.
  - `END_OF_NEXT_TURN`: expires when target ends a turn where `turn_id != applied_on_turn_id`.
  - `COUNTDOWN`: decrements at start of target's turn; triggers at end of turn on `0`.
  - `END_OF_SCENE` / `UNTIL_CLEARED`: explicit clear or combat end.

### 3.4 Resolution Stack & Event Ordering
- **Timing Buckets:** Actions execute as frames on `resolution_stack` and emit fine-grained `TriggerTiming` points:
  - Turn/Round: `ON_ROUND_START`, `ON_ROUND_END`, `ON_TURN_START`, `ON_TURN_END`
  - Movement: `BEFORE_MOVE_START` *(Overwatch)*, `ON_STEP_ENTER` *(Engagement/Mines/Zones)*, `AFTER_MOVE`
  - Attack: `ON_ATTACK_DECLARED` *(pre-roll triggers e.g. Vlad Shrike Armor)*, `BEFORE_ATTACK_ROLL` *(Invisibility)*, `ON_ATTACK_ROLL`, `ON_HIT`, `ON_CRIT`, `ON_MISS`, `BEFORE_DAMAGE_APPLY` *(Brace)*, `ON_DAMAGE_APPLIED`, `AFTER_ATTACK_RESOLVES`
  - Harm/Wear: `ON_HEAT_APPLIED`, `ON_BURN_APPLIED`, `ON_STRUCTURE_DAMAGE`, `ON_OVERHEAT`, `ON_DESTROYED`
  - Action/Effect: `BEFORE_ACTION`, `AFTER_ACTION`, `ON_EFFECT_APPLIED`, `ON_EFFECT_REMOVED`
- **Unified Timing Window (`TimingWindowFrame`):** Opens via `maybe_push_timing_window` at all timing points (including `AFTER_MOVE`) only when `>= 1` matching trigger or eligible reaction exists, and re-evaluates dynamically against fresh state after every resolution:
  1. **RAW ownership split across triggers AND reactions together:** during an active turn, items owned by **other characters** (`owner_id not in active_turn.actor_ids`) resolve before **active character** items.
  2. Within the selected ownership pool, keep items with `max(priority)` (reactions have priority `0`).
  3. Resolution: `1` trigger + `0` reactions auto-fires; `2+` triggers + `0` reactions opens `PendingPrompt(kind=ORDER)`; `>= 1` reaction (alone or alongside simultaneous triggers in the same bucket) opens `PendingPrompt(kind=REACTION)` with reaction options (keyed per `ReactionGrant.grant_id`), trigger options, and `"pass"`. Taking a reaction re-validates eligibility, debits reaction budgets/uses immediately, and pushes an `ActionFrame` above `TimingWindowFrame` without popping the window early.
  4. `RespondPromptIntent` enforces strict responder authorization (`gm_only` requires `as_gm=True`, `allowed_actor_ids`, per-option reactor ownership, GM-only other-bucket triggers, and non-empty `"pass"` declines).
- **Mid-Turn Cancellation & Linked Movement:** `EndTurnOp` cancels only unexecuted in-flight active-actor frames (`stage != AFTER`) and ends the turn; `ActionFrame.EXECUTE` and `MoveFrame.STEP` re-check destruction/budget/speed blocks before executing; `HookRegistry.linked_mover_hooks` is re-evaluated on each `MoveFrame.STEP` (unioned with explicit `MoveFrame.linked_actor_ids`) to move linked entities atomically before `ON_STEP_ENTER`.

### 3.5 Derivation Pipelines (`derive.py`)
- Pure per-entity functions fold `base → gear/traits → active_effects → registered hooks`:
  - `derive_flags(state, entity_id, ctx) -> frozenset[str]`
  - `derive_stats(state, entity_id, ctx) -> EntityStats` — stage order `ADD → MULTIPLY → CAP → OVERRIDE` (with `priority` tiebreaker on `OVERRIDE`; Armor hard-capped at 4).
  - `derive_turn_budget(state, entity_id, ctx) -> TurnBudget` — derives quick/full/move/overcharge/reaction limits and blocked actions/costs.
  - `derive_legal_actions(state, entity_id, ctx) -> tuple[ActionGrant, ...]` — filters `granted_actions` (strictly excluding `ActionCost.REACTION`) against `TurnBudget`, `TurnSpent` (duplicate-action guard, `has_acted_or_moved` for Protocols/Ordnance), legality predicates, and `action_filters`.

### 3.6 Dice Roller & Overrides (`dice.py`)
- `DiceRoller` supports arbitrary `NdS` (`roll(count, sides, label)`) and heterogeneous combined rolls (`roll_terms(terms, label, flat=0)` e.g. `1d6 + 1d3 + 2`), seeded for deterministic replay and preserving per-die `DiceTermRoll` results.
- `Intent` / `RespondPromptIntent` may carry `roll_overrides: Mapping[str, tuple[int, ...]]` (keyed by roll label) for GM override or physical dice; overridden rolls set `overridden=True` in `DiceRollRecord`.
- Lancer roll math (Phase 2): Accuracy/Difficulty 1:1 cancellation (`±max(Nd6)`), Crit (roll damage dice twice, keep highest N), Overkill (recursive reroll 1s + 1 Heat self), Reliable X, always round up.

### 3.7 `Intents`, `GameEvents`, `EngineOps` & GM Escape Hatch (`[LIVE]`)
- Single source of truth: [`backend/engine/intents.py`](../../../backend/engine/intents.py) (`Intent`, `GameEvent`, `EngineOp`, `GMOverrideOp`, `LogEntry`, `StepResult`, `EngineError`).
- Action handlers, weapon handlers, and trigger hooks return typed `EngineOp` instructions (`ApplyEffectOp`, `RemoveEffectOp`, `PatchResourcesOp`, `PatchEntityFlagsOp`, `PushFrameOp`, `CancelParentFrameOp`, `EmitEventOp`, `AdjustActivationsOp`, `SetActivationsOp`, `SetNextTeamOp`, `InterruptTurnOp`, `EndTurnOp`, `TransformStateOp`) applied uniformly by `ops.apply_ops`.
- First-class `GMOverrideIntent` (`GMOverrideOp` `StrEnum`: `SET_RESOURCE`, `ADD_EFFECT`, `REMOVE_EFFECT`, `SET_ACTIVATIONS`, `SET_NEXT_TEAM`, `FORCE_END_TURN`, `CUSTOM_NOTE`) and `GMRewindIntent(target_seq)` keep the table unblocked on unscripted edge cases while preserving full timeline integrity.

### 3.8 Boundaries to Other Layers
- **`SpatialQuery` (to `backend/grid/`):** Concrete hex-grid spatial query interface (`distance`, `is_adjacent`, `has_line_of_sight`, `cover_level`, `in_threat`, `can_enter_space`, `is_dangerous_terrain`). Phase 1 uses a permissive stub body so `backend/engine/` is fully testable standalone until `backend/grid/` is wired in.
- **`backend/lcp_middleware/`:** Parses `.lcp` / pilot JSON into `CombatEntity` + `WeaponProfile` + `SystemProfile` and registers pack Python handlers/hooks into `ActionRegistry` / `WeaponRegistry` / `HookRegistry`.
