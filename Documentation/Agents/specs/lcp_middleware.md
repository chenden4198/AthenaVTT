# LCP Middleware & `.lcp` Importer Spec (`backend/lcp_middleware/`)

Validates untrusted COMP/CON `.lcp` packs (`.zip`/`.lcp` archives or unpacked directories) and COMP/CON Pilot JSON exports at the boundary with Pydantic, then compiles them into immutable [`backend/engine/models.py`](../../../backend/engine/models.py) entity/profile structures ("LCP to ECS").

## 1. Design Principles
- **Strict external boundary, pure internal output:** Pydantic validation lives strictly in [`backend/lcp_middleware/schemas.py`](../../../backend/lcp_middleware/schemas.py) (`extra="ignore"` so presentation-only COMP/CON fields like HTML descriptions/UI coordinates do not block loading). Output objects are pure frozen engine dataclasses (`CombatEntity`, `WeaponProfile`, `SystemProfile`, `ActionGrant`, `ReactionGrant`, `StatModifier`).
- **Dual `.lcp` source support:** Loaders accept both zipped `.lcp`/`.zip` files (`Path` or raw `bytes` via `load_lcp_bytes`) and unpacked pack directories (either root `*.json` or `lib/*.json`).
- **Zero hidden globals:** `ContentCompendium` is an immutable, load-ordered index passed explicitly into mapping functions.

## 2. Module Map (`backend/lcp_middleware/`)
| Module | Responsibility |
| --- | --- |
| `schemas.py` | `[LIVE]` Pydantic boundary models for `.lcp` items (`frames`, `weapons`, `systems`, `mods`, `talents`, `core_bonuses`, `actions`, `pilot_gear`, `statuses`, `tags`, `npc_classes`, `npc_features`, `npc_templates`) and Pilot exports (`Save Pilot` wrapper or unwrapped). |
| `compendium.py` | `load_lcp`, `load_lcp_bytes`, `load_packs`, `load_pilot`, and immutable `ContentCompendium` lookup index. |
| `parse.py` | Shared enum tables, dice/range/bonus/tag parsers, and action/reaction grant collection helpers. |
| `pc.py` | Compiles loaded Pilot/Mech loadouts (`build_mech_entity`, `map_weapon_profile`) into `CombatEntity` with HASE/Grit base stats, mounts, weapons, systems, and grants. |
| `npc.py` | Compiles LCP NPC classes, tiers, templates, and features (`build_npc_entity`) into `CombatEntity`. |
