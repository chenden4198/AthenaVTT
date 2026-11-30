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
| Rules Engine | `backend/engine/` | `[PLANNED]` | Immutable `CombatState`, action pipeline, hooks, resolution stack |
| Content / `.lcp` | `backend/content/` | `[PLANNED]` | COMP/CON `.lcp` & pilot JSON loader, effect hook registry |
| Server / Sync | `backend/server/` | `[PLANNED]` | FastAPI, WebSockets, SQLite, auth, GM/player visibility filter |
| Frontend | `frontend/` | `[PLANNED]` | Svelte HUD + 2D tactical canvas + generated TS contracts |

## Contracts & Schemas (`[LIVE]` = Source of Truth)
*(None `[LIVE]` yet — add Pydantic schema files and generated TS type paths here as they go live.)*

## Specs (`Documentation/Agents/specs/`)
*(Add one-line entries as specs are created.)*
