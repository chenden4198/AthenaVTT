# AthenaVTT — Backend Engine Architecture

This document is a human-readable mental map of the **core combat engine** (`backend/engine/`) as currently implemented (**Phase 1: Core Runtime & Resolution Engine**).

> **One-sentence mental model:**
> The engine is a **pure state machine** with an explicit **resolution stack**: you hand it `(current_state, intent, context)` and it returns a brand-new immutable `CombatState`, a list of `GameEvent`s for the UI/log, and any `DiceRollRecord`s—or pauses mid-resolution with a `PendingPrompt` when a player or GM needs to make a decision.

---

## 1. The Big Picture (Data Flow)

```text
  Player / GM Intent  (e.g. UseActionIntent, MoveIntent, RespondPromptIntent, GMOverrideIntent)
         │
         ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │  CombatTimeline.dispatch()                        (timeline.py)      │
  │  • Handles GMRewindIntent in O(1) by restoring a prior snapshot      │
  │  • Otherwise calls step(current_state, intent, ctx)                  │
  │  • Appends immutable LogEntry(seq, intent, snapshot, events, rolls)  │
  └──────────────────────────────┬───────────────────────────────────────┘
                                 │
                                 ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │  step(state, intent, ctx) -> StepResult           (reducer.py)       │
  │  1. Validates intent against current CombatPhase / ActiveTurn        │
  │  2. Either resolves a PendingPrompt, applies a GM override,          │
  │     starts/ends combat/turns, or pushes a Frame onto the stack       │
  │  3. Calls drain_stack() to run frames until empty or paused          │
  └──────────────────────────────┬───────────────────────────────────────┘
                                 │
                                 ▼
  ┌──────────────────────────────────────────────────────────────────────┐
  │  drain_stack() — The Resolution Stack             (stack.py)         │
  │  • Pops/advances the top frame (Action, Move, TriggerQueue,          │
  │    ReactionWindow, or Choice)                                        │
  │  • Action handlers & hooks do NOT mutate state directly—they return  │
  │    typed EngineOp instructions                                       │
  │  • ops.apply_ops() applies those ops to produce the next state       │
  │  • If player/GM input is needed, sets state.pending_prompt & stops   │
  └──────────────────────────────┬───────────────────────────────────────┘
                                 │
                                 ▼
  StepResult(state=new_CombatState, events=(...), dice_rolls=(...))
```

### Why it's built this way
1. **Zero mutation, zero I/O in the engine.** `CombatState` and everything inside it are frozen dataclasses (`@dataclass(frozen=True, slots=True)`), tuples, frozensets, and read-only `MappingProxyType`s. Because nothing is mutated in place, every log entry safely holds a snapshot, undo/rewind is trivial, and failed intents leave the previous state untouched.
2. **Pausing mid-action is just data.** In Lancer, an action or movement can be interrupted mid-flight by Overwatch, Brace, simultaneous triggers, or player choices. Instead of tangled async callbacks or coroutines that can't be serialized, the in-progress execution lives as a tuple of `ResolutionFrame`s inside `CombatState.resolution_stack`. Pausing simply stops `drain_stack()` with a `PendingPrompt`; resuming happens when a `RespondPromptIntent` arrives.
3. **Zero hardcoded Lancer items/frames/talents.** `backend/engine/` knows the *rules structure* (turns, action economy, timing windows, stat derivation, triggers, reactions), while actual actions, statuses, weapons, and DLC rules plug in via `ActionRegistry` and `HookRegistry`.

---

## 2. Module Map (`backend/engine/`)

Think of the 11 runtime modules in four layers:

| Layer | Module | What it owns |
| --- | --- | --- |
| **Data & Contracts** | `models.py` | Immutable `CombatState`, `CombatEntity`, `EntityKind`/`EntitySubtype`, `ActiveTurn`, `TurnBudget`/`TurnSpent`, `ActiveEffect`, `ResolutionFrame`s, `PendingPrompt`, `DiceRollRecord`. |
| | `intents.py` | Everything crossing the engine boundary: `Intent` union (inputs), `GameEvent` union (outputs), `EngineOp` union (internal state patches), `LogEntry`, `StepResult`, and `EngineError`. |
| **Dependencies & Derivation** | `registry.py` | `EngineContext` (the explicit DI bundle), `ActionRegistry`, `WeaponRegistry`, `HookRegistry`, and `SpatialQuery`. |
| | `dice.py` | Seeded `DiceRoller` (`NdS` + heterogeneous `DiceTerm` rolls) with GM/physical-dice `roll_overrides` and per-step roll recording. |
| | `derive.py` | Pure read-only calculators: `derive_flags`, `derive_stats`, `derive_turn_budget`, `derive_legal_actions`. |
| **Execution Core** | `ops.py` | Low-level state helpers (`alloc_seq`, `push_frame`, `pop_frame`, `debit_turn_spent`, `apply_ops`). |
| | `scheduler.py` | Round/turn orchestration: popcorn alternating multi-team turns, multi-activation (Elites/Ultras), `begin_turn`, `finish_turn_and_advance`. |
| | `stack.py` | The Resolution Stack driver (`drain_stack`, trigger queues, smart-only reaction windows, step-by-step movement, action execution). |
| | `gm.py` | `handle_gm_override` — applies manual GM escape-hatch overrides (`set_resource`, `add_effect`, `remove_effect`, `set_activations`, `set_next_team`, `force_end_turn`, `custom_note`). |
| **Entry Points** | `reducer.py` | `step(state, intent, ctx)` — top-level FSM router + `_handle_respond_prompt`. |
| | `timeline.py` | `CombatTimeline` — append-only combat log wrapping `step()` + O(1) `GMRewindIntent`. |

---

## 3. Core Mental Models

### 3.1 `CombatState` & Unified `CombatEntity`
- **`CombatState`** holds everything needed to resume combat at any instant:
  - `phase`: `INIT` → `AWAITING_TURN` / `IN_TURN` / `ROUND_END` → `ENDED`
  - `round_number`, `next_team`, `last_turn_team`, `activations_remaining` (per entity)
  - `active_turn`: `ActiveTurn | None`
  - `entities`: `Mapping[EntityId, CombatEntity]`
  - `resolution_stack`: `tuple[ResolutionFrame, ...]`
  - `pending_prompt`: `PendingPrompt | None`
  - `turn_counter`, `next_frame_seq`: monotonic ID allocators for deterministic turn/prompt/frame IDs
- **Unified `CombatEntity`**: PC Mechs, Pilots, NPCs, Drones, Deployables, Mines, and Wreckage all share the **same** `CombatEntity` dataclass (no class hierarchy). Differences are expressed through `EntityKind` (`CHARACTER`/`OBJECT`), `EntitySubtype` (`MECH`/`PILOT`/`DRONE`/`DEPLOYABLE`/`MINE`/`OBJECT`), numeric `team: TeamId | None`, explicit `base_stats` & `resources`, `mounts`/`weapons`/`systems`, `granted_actions`, `flags`, and `active_effects`.
- **Two reaction counters per entity**:
  - `reactions_used_this_turn`: resets every time *any* turn starts (enforces Lancer's 1 reaction per turn default).
  - `reaction_uses_since_last_turn`: resets only when *this entity's* next turn starts (enforces 1/round per specific reaction like Overwatch/Brace).

### 3.2 Turn & Round Lifecycle (`scheduler.py`)
1. **Popcorn Alternating Multi-Team Turns**:
   - Round 1 starts with the lowest active team ID (e.g., Team `1`).
   - When a team finishes a turn, `next_team` advances cyclically through active teams with remaining activations (`1 → 2 → ... → 1`), skipping teams with 0 activations left.
   - When all teams hit 0 activations, `ON_ROUND_END` triggers, the round increments, activations reset (`activations_per_round`, supporting Elites/Ultras with 2+), and the next team after `last_turn_team` opens the next round.
   - Non-`CHARACTER` entities (`DEPLOYABLE`, `MINE`, `OBJECT`) cannot take turns, and `DRONE` entities do not receive standalone activations (they act on their owner's turn).
2. **Shared Turns**:
   - `ActiveTurn.actor_ids` is a `tuple[EntityId, ...]` (usually length 1, or multiple for Pilot+AI / Owner+Drone), with independent `spent_by_actor` tracking for each actor.
3. **Protocols & Ordnance**:
   - No clunky "End Protocol Phase" button. `TurnSpent.has_acted_or_moved` starts `False`; once an actor moves or takes a non-Protocol action, it flips to `True`, automatically locking out Protocols and Ordnance for the rest of the turn.
4. **ActiveTurn Phases**:
   - `TURN_START` → `ACTIVE` → `TURN_END`. Pushing `ON_TURN_START` / `ON_TURN_END` triggers onto the stack lets start-of-turn and end-of-turn effects resolve (and even prompt players) before the turn advances.

### 3.3 The Resolution Stack (`stack.py`) — How Interrupts Work
The stack is LIFO (last-in, first-out). `drain_stack()` loops on `state.resolution_stack[-1]` until either the stack is empty or a frame opens a `PendingPrompt`:

| Frame Type | Role on the Stack |
| --- | --- |
| `ActionFrame` | Runs a single action in 3 phases: `BEFORE` (`BEFORE_ACTION` triggers + reactions) → `EXECUTE` (calls registered `ActionHandler`, debits action economy, applies returned `EngineOp`s) → `AFTER` (`AFTER_ACTION` triggers + reactions). |
| `MoveFrame` | Steps along `path` one tile at a time: `BEFORE_START` (`BEFORE_MOVE_START` triggers + Overwatch reaction window) → `STEP` (updates position, debits move spaces, fires `ON_STEP_ENTER` triggers + reactions per tile) → `AFTER` (`AFTER_MOVE` triggers + reactions). |
| `TriggerQueueFrame` | Holds all hooks that matched a `TriggerTiming` bucket. Resolves them one at a time in deterministic order (see below). |
| `ReactionWindowFrame` | Only pushed if **at least 1 entity** has an eligible reaction ("smart-only" windows—combat never pauses when nobody can react). Prompts the GM/players to take a reaction or `"pass"`. Taking a reaction pushes a new `ActionFrame(cost=REACTION)` on top of the stack, so the reaction resolves *completely* before the interrupted move/action continues. |
| `ChoiceFrame` | Generic mid-action prompt (e.g., choosing a target, mode, or secondary option). Its `callback_id` invokes a registered choice callback with the chosen option, returning `EngineOp`s. |

**How `TriggerQueueFrame` orders simultaneous triggers:**
1. Higher `priority: int` goes first (default `0`).
2. Within the same priority during an active turn, **other characters' triggers** (`source_entity_id not in active_turn.actor_ids`) resolve before the **active character's triggers** (RAW Lancer rule).
3. If a bucket has **1** trigger, it fires immediately. If **2+** tie, it pauses with `PendingPrompt(kind=ORDER)` so the GM (for other-character ties) or active player (for their own ties) picks which fires next.
4. Triggers are popped and executed **one by one**, so if Trigger #1 destroys or stuns a unit, Trigger #2 sees the updated state immediately.

#### Example Walkthrough: Moving Past an Enemy With Overwatch
1. Player sends `MoveIntent(actor_id="pc1", path=((1,0), (2,0)))`.
2. `reducer.step()` validates it's `pc1`'s turn and pushes `MoveFrame(phase=BEFORE_START)`.
3. `drain_stack()` sees `MoveFrame(BEFORE_START)` → advances it to `STEP`, pushes `ReactionWindowFrame(timing=BEFORE_MOVE_START)` (because `npc1` is eligible for Overwatch).
4. `drain_stack()` sees `ReactionWindowFrame` → sets `state.pending_prompt` (`REACTION`) and returns `StepResult` to the server.
5. GM/player sends `RespondPromptIntent(choice_id="npc1:overwatch")`.
6. `reducer._handle_respond_prompt()` pops `ReactionWindowFrame`, spends `npc1`'s reaction budget, and pushes `ActionFrame(actor_id="npc1", action_id="overwatch")` **on top of** `MoveFrame`.
7. `drain_stack()` resolves `npc1`'s Overwatch `ActionFrame` completely, pops it, and then resumes `MoveFrame(phase=STEP)` for `pc1` (which now sees any damage/effects Overwatch just inflicted!).

### 3.4 Derivation Pipelines (`derive.py`)
Stats, flags, turn budgets, and legal actions are **never cached** as mutable fields—they are computed on demand from `CombatState` + `HookRegistry`:
- **`derive_flags`**: starts from `entity.flags` → applies `active_effects` (`add_flags` / `remove_flags`) → runs `flag_modifiers` hooks.
- **`derive_stats`**: starts from `entity.base_stats` → folds non-destroyed `systems.stat_modifiers` + `active_effects.stat_modifiers` + `stat_modifiers` hooks in strict stage order:
  `ADD` → `MULTIPLY` (rounding up, except `size`) → `CAP` → `OVERRIDE` (highest `priority` wins) → Armor hard-capped to `0..4`.
- **`derive_turn_budget`**: starts from RAW defaults (`2 quick / 1 full / 1 move of speed spaces / 1 overcharge / 1 reaction`) → runs `budget_modifiers` hooks (e.g., Stunned, Slowed, Jammed).
- **`derive_legal_actions`**: filters `entity.granted_actions` against `TurnBudget`, `TurnSpent` (including duplicate-action guard and `has_acted_or_moved` for Protocols/Ordnance), `ActionDefinition.legality_predicate`, and `action_filters` hooks.

### 3.5 Pluggability: `EngineContext` & `EngineOp`
`step()` takes an `EngineContext`:
- `actions: ActionRegistry` — maps `action_id` → `ActionDefinition` (handler, cost, legality predicate, reaction timing/predicate).
- `weapons: WeaponRegistry` — maps `WeaponProfile.handler_id` → weapon simulation `WeaponHandler` (with fallback to `default_handler`).
- `hooks: HookRegistry` — stores registered `flag_modifiers`, `stat_modifiers`, `budget_modifiers`, `action_filters`, `choice_callbacks`, `select_next_turn`, and `TriggerHook`s indexed by `TriggerTiming`.
- `spatial: SpatialQuery` — concrete hex-grid query class (`distance`, `is_adjacent`, `has_line_of_sight`, `cover_level`, `in_threat`, `can_enter_space`, `is_dangerous_terrain`), permissive stub in Phase 1 until the hex grid layer is wired.
- `rng: DiceRoller` — seeded RNG that records every roll (including heterogeneous `DiceTerm` rolls) and applies optional `roll_overrides` from intents.

Action handlers and trigger hooks never touch `CombatState` directly; they return a tuple of **`EngineOp`** instructions (e.g., `AddEffectOp`, `RemoveEffectOp`, `PatchResourcesOp`, `PatchEntityFlagsOp`, `SetEntityPositionOp`, `PushTriggerOp`, `PushChoiceOp`, `EmitEventOp`), which `ops.apply_ops()` applies uniformly.

### 3.6 Timeline & GM Escape Hatches (`timeline.py`, `gm.py`)
- **`CombatTimeline`** is an append-only list of `LogEntry` records. Every entry stores the `intent`, the resulting `CombatState` snapshot, emitted `events`, and `dice_rolls`.
- **`GMRewindIntent(target_seq)`** does **not** delete history—it appends a *new* `LogEntry` whose `snapshot` is copied from `entries[target_seq]` and sets `reverted_to_seq = target_seq`. That gives O(1) rewind while preserving a complete chronological audit trail.
- **`GMOverrideIntent`** lets the GM directly patch resources, add/remove effects, tweak activations, set `next_team`, force-end a turn, or log a custom note—all flowing through the same immutable timeline.

---

## 4. What Exists Today vs. What's Next

| Status | Layer / Module | Summary |
| --- | --- | --- |
| **LIVE (Phase 1)** | `backend/engine/` core (11 modules) | Immutable state, turn/round scheduler, resolution stack, triggers & reaction windows, derivation pipelines, dice roller + overrides, GM overrides, append-only timeline with rewind. |
| **PLANNED (Phase 2)** | `backend/engine/effects.py`, `harm.py`, `dice.py` Lancer math | Core 15 statuses/conditions + duration ticking, damage/burn/heat/overshield/structure/overheat/meltdown pipelines, Accuracy/Difficulty, Crit, Overkill, Reliable. |
| **PLANNED (Phase 3)** | `backend/engine/actions.py` | Standard Section 3 Mech, Pilot, and NPC actions registered in `ActionRegistry`. |