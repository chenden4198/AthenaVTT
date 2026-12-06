# Core Backend Engine Spec (`backend/engine/`)

Authoritative, pure-Python Lancer tactical combat engine. Zero item-, frame-, talent-, or DLC-specific code belongs in `backend/engine/`; all content plugs in through data profiles and typed Python hooks.

## 1. Design Principles
- **Pure functional core:** `step(state: CombatState, intent: Intent, ctx: EngineContext) -> StepResult` never mutates input state or performs I/O.
- **Immutable data (stdlib-only core):** `@dataclass(frozen=True, slots=True)` + `tuple`, `frozenset`, and `MappingProxyType` (via `freeze_map`). External Pydantic/JSON boundaries live in `backend/server/` and `backend/content/`.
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
| `scheduler.py` | 1 | Popcorn alternating multi-team turns, multi-activation (Elites/Ultras), `ActiveTurn` start/end, hook seam |
| `ops.py` | 1 | Frame/entity state helpers (`alloc_seq`, `push_frame`, `debit_turn_spent`, `apply_ops`) |
| `stack.py` | 1 | Resolution Stack driver (`drain_stack`, `TriggerQueueFrame`, `ReactionWindowFrame`, `ChoiceFrame`, `ActionFrame`, `MoveFrame`) |
| `gm.py` | 1 | `handle_gm_override` for `GMOverrideIntent` operations |
| `reducer.py` | 1 | `step()` FSM + `_handle_respond_prompt` delegating to `ops`, `stack`, `gm`, `scheduler`, `derive` |
| `timeline.py` | 1 | Append-only `CombatTimeline` log with O(1) `GMRewindIntent` |
| `effects.py` | 2 | Core 15 statuses/conditions hooks + duration ticking rules |
| `harm.py` | 2 | Damage/Burn/Heat pipelines, Overshield, Structure & Overheating checks, Meltdown, NHP Cascade |
| `actions.py` | 3 | Standard Section 3 Mech, Pilot, and NPC actions registered in `ActionRegistry` |

## 3. Core Contracts

### 3.1 `CombatState` & `ActiveTurn` (`[LIVE]`)
- Single source of truth: [`backend/engine/models.py`](../../../backend/engine/models.py) (`CombatState`, `ActiveTurn`, `TurnSpent`, `TurnBudget`, `PendingPrompt`, `ResolutionFrame`) and [`backend/engine/intents.py`](../../../backend/engine/intents.py) (`LogEntry`, `StepResult`).
- `ActiveTurn.actor_ids` supports single-actor turns as well as shared turns (Pilot+AI or Owner+Drone) with independent `spent_by_actor` pools.

### 3.2 `CombatEntity` (`[LIVE]`)
- Single source of truth: [`backend/engine/models.py`](../../../backend/engine/models.py) (`CombatEntity`, `EntityKind`, `EntitySubtype`, `EntityStats`, `EntityResources`, `MountType`, `MountSlot`, `WeaponProfile`, `SystemProfile`, `ActionGrant`, `ActiveEffect`, `Duration`, `StatModifier`, `Tag`, `DiceTerm`, `DamageSpec`).
- Unified data model for PC Mechs, Pilots, NPCs, Drones, Deployables, Mines, and Wreckage (no PC/NPC subclasses). `EntityKind` (`CHARACTER` / `OBJECT`) matches core rules; `EntitySubtype` (`MECH`, `PILOT`, `DRONE`, `DEPLOYABLE`, `MINE`, `OBJECT`) captures subtype behavior.
- Numeric `team: TeamId | None` (`1`, `2`, `3`, ...; `None` for unaffiliated objects) with `is_allied(a, b)` and `is_hostile(a, b)` helpers.
- Per-turn/round reaction counters: `reactions_used_this_turn` (resets every turn), `reaction_uses_since_last_turn` (resets at start of this entity's next turn).

### 3.3 Turn Lifecycle & Duration Semantics
- **Popcorn Alternating Multi-Team (RAW default):** Round 1 starts with the lowest active team ID (e.g. `1`). Active teams cycle in ascending order (`1 → 2 → ... → 1`), skipping teams with 0 activations left. Next team after `last_turn_team` opens the following round. Non-`CHARACTER` entities (`DEPLOYABLE`, `MINE`, `OBJECT`) cannot take turns, and `DRONE` entities receive no independent activations (they act on their owner's turn).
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
- **Same-Bucket Tie Ordering (`TriggerQueueFrame`):**
  1. Descending `priority: int` (default `0`; non-zero only for explicit rules overrides).
  2. **RAW ownership split during a turn:** effects caused by **other characters** (`source_entity_id not in active_turn.actor_ids`) resolve first, then **active character** effects.
  3. Within a bucket: `1` trigger runs immediately; `2+` triggers push `PendingPrompt(kind="ORDER")` (GM chooses for other-character ties; active player chooses for own ties).
  4. Pops and re-validates one trigger at a time so Effect #1's mutations (e.g., destruction/Stun) affect Effect #2 and parent frames immediately.
- **Smart-Only Reaction Windows (`ReactionWindowFrame`):** Opens only when `>= 1` entity has an eligible reaction (reaction budget available + predicate true). Never pauses when none qualify.

### 3.5 Derivation Pipelines (`derive.py`)
- Pure per-entity functions fold `base → gear/traits → active_effects → registered hooks`:
  - `derive_flags(state, entity_id, ctx) -> frozenset[str]`
  - `derive_stats(state, entity_id, ctx) -> EntityStats` — stage order `ADD → MULTIPLY → CAP → OVERRIDE` (with `priority` tiebreaker on `OVERRIDE`; Armor hard-capped at 4).
  - `derive_turn_budget(state, entity_id, ctx) -> TurnBudget` — derives quick/full/move/overcharge/reaction limits and blocked actions/costs.
  - `derive_legal_actions(state, entity_id, ctx) -> tuple[ActionGrant, ...]` — filters `granted_actions` against `TurnBudget`, `TurnSpent` (duplicate-action guard, `has_acted_or_moved` for Protocols/Ordnance), and action legality predicates.

### 3.6 Dice Roller & Overrides (`dice.py`)
- `DiceRoller` supports arbitrary `NdS` (`roll(count, sides, label)`) and heterogeneous combined rolls (`roll_terms(terms, label, flat=0)` e.g. `1d6 + 1d3 + 2`), seeded for deterministic replay and preserving per-die `DiceTermRoll` results.
- `Intent` / `RespondPromptIntent` may carry `roll_overrides: Mapping[str, tuple[int, ...]]` (keyed by roll label) for GM override or physical dice; overridden rolls set `overridden=True` in `DiceRollRecord`.
- Lancer roll math (Phase 2): Accuracy/Difficulty 1:1 cancellation (`±max(Nd6)`), Crit (roll damage dice twice, keep highest N), Overkill (recursive reroll 1s + 1 Heat self), Reliable X, always round up.

### 3.7 `Intents`, `GameEvents`, `EngineOps` & GM Escape Hatch (`[LIVE]`)
- Single source of truth: [`backend/engine/intents.py`](../../../backend/engine/intents.py) (`Intent`, `GameEvent`, `EngineOp`, `LogEntry`, `StepResult`, `EngineError`).
- Action handlers, weapon handlers, and trigger hooks return typed `EngineOp` instructions applied uniformly by `ops.apply_ops` (called from `stack.py` and `reducer.py`).
- First-class `GMOverrideIntent` (`set_resource`, `add_effect`, `remove_effect`, `set_activations`, `set_next_team`, `force_end_turn`, `custom_note`) and `GMRewindIntent(target_seq)` keep the table unblocked on unscripted edge cases while preserving full timeline integrity.

### 3.8 Boundaries to Other Layers
- **`SpatialQuery` (to `backend/grid/`):** Concrete hex-grid spatial query interface (`distance`, `is_adjacent`, `has_line_of_sight`, `cover_level`, `in_threat`, `can_enter_space`, `is_dangerous_terrain`). Phase 1 uses a permissive stub body so `backend/engine/` is fully testable standalone until `backend/grid/` is wired in.
- **`backend/content/`:** Parses `.lcp` / pilot JSON into `CombatEntity` + `WeaponProfile` + `SystemProfile` and registers pack Python handlers/hooks into `ActionRegistry` / `WeaponRegistry` / `HookRegistry`.
