# AthenaVTT — Agent Index

Single entry point for agents. Keep entries concise; link to `[LIVE]` schema/contract files instead of duplicating struct fields.

## Stack & Layers
- **Backend (`backend/`)**: Python (FastAPI + WebSockets + SQLite + Pydantic) — authoritative Lancer rules engine, spatial math, `.lcp` content loader, persistence.
- **Frontend (`frontend/`)**: TypeScript + Svelte + 2D Canvas (PixiJS/Konva) — thin HUD & tactical map renderer; sends intents, renders server state.
- **Tests & Tools (`tests/`, `tools/`)**: Strictly outside runtime source trees.

## Module Status
| Layer | Path | Status | Notes |
| --- | --- | --- | --- |
| Spatial / Grid | `backend/grid/` | `[PLANNED]` | Hex/square math, LoS, cover, AoE templates, pathfinding |
| Rules Engine | `backend/engine/` | `[LIVE]` (Phase 1) | Immutable `CombatState` (`frozendict`), action pipeline, hooks, unified timing window, dynamic turns, timeline |
| LCP Middleware | `backend/lcp_middleware/` | `[LIVE]` | COMP/CON `.lcp` (zip/dir) & pilot JSON loader, ECS mapper |
| Server / Sync | `backend/server/` | `[PLANNED]` | FastAPI, WebSockets, SQLite, auth, GM/player visibility filter |
| Frontend | `frontend/` | `[PLANNED]` | Svelte HUD + 2D tactical canvas + generated TS contracts |

## Contracts & Schemas (`[LIVE]` = Source of Truth)
- `pyproject.toml` — `[LIVE]` Project packaging (`athenavtt`, Python >=3.12, pinned `frozendict` & dev tools).
- `backend/engine/models.py` — `[LIVE]` Immutable core engine state, entity, turn, paused turns, equipment profiles, action/reaction grants, effects, frames (`ActionFrame`, `MoveFrame`, `TimingWindowFrame`, `ChoiceFrame`), prompts, roll records.
- `backend/engine/intents.py` — `[LIVE]` Typed `Intent`, `GameEvent`, `EngineOp`, `GMOverrideOp` (`StrEnum`), `LogEntry`, `StepResult`, and `EngineError`.
- `backend/lcp_middleware/schemas.py` — `[LIVE]` Pydantic boundary schemas for COMP/CON `.lcp` manifests/items/NPCs and wrapped or raw Pilot JSON exports.

## Specs (`Documentation/Agents/specs/`)
- `Documentation/Agents/specs/engine.md` — Core backend engine contracts, turn FSM, resolution stack, event ordering, and timeline spec.
- `Documentation/Agents/specs/lcp_middleware.md` — `.lcp` archive/directory compendium loader and Pilot/NPC -> `CombatEntity` ECS mapper.
