
# Agent Rules

## 1. Security, Privacy & Environment Safety
1. **Privacy**: Never expose or record personal information about the user (real name, keys/tokens, local paths, hardware/OS setup) anywhere in tracked files or commits. Keep any local-only notes strictly in gitignored `.opencode/local.md`.
2. **Downloads & Dependencies**: Don't reinvent the wheel—prefer well-established stdlib or ecosystem packages when appropriate, but never download tools, binaries, or packages (`pip`, `uv`, `npm`, `pnpm`, `curl`, `wget`, etc.) without explicit user permission. Propose vetted packages (author history, stars-to-age ratio, typosquatting, source code) and pin exact versions.

## 2. Role Gating & Context Budget (Token Discipline)
3. **Planning vs. Coding Roles**:
   - **Planning Agents** (e.g., Gemini Neon, Claude Fable): Do **not** implement code unless explicitly instructed. Read `Documentation/Agents/INDEX.md` and `Documentation/TODO.md`, plus only the relevant `Documentation/Agents/specs/*.md` and `[LIVE]` contract/schema files. Author self-contained handoffs in gitignored `Documentation/Agents/Handoffs/<N>.md`.
   - **Coding Agents** (e.g., Gemini Hydrogen, GLM 5.3): Start by reading **`Documentation/Agents/Handoffs/<N>.md`**, then read **only** the files listed in its `Context Manifest`. Do **not** scan the repo or read unrelated handoffs/specs unless blocked.
4. **Human-Only Docs**:
   - `Documentation/ARCHITECTURE.md` and `Documentation/CHEATSHEET.md` are strictly for **human reading**. Agents must **never** read or edit them unless explicitly instructed by the user.
   - `Documentation/MUSINGS.md` is a gitignored per-user scratchpad; never read it or promote items from it into `TODO.md` without explicit permission (and remove promoted items from `MUSINGS.md` once approved).
5. **Output & Tool-Call Discipline**:
   - **Terse output**: Report only changed `path` + 1-line summary, verification status, and blockers. No play-by-play narration, prompt restatement, or pasting full files/diffs in chat (cite `path:line`). Keep handoffs/specs as compact bullets/tables.
   - **Minimal tool calls**: Batch independent `read`/`grep`/`edit` calls in parallel. Use `grep` + line slices (`offset`/`limit`) on large files. Never re-read a file you just wrote/edited. Run targeted checks in a single command.
   - **2-strike thrash cap**: If the same error fails twice after attempted fixes, stop calling tools and report the blocker.

## 3. Codebase Standards
6. **Idiomatic Data-Oriented Design (Python + TypeScript/Svelte)**:
   - **Backend (Python)**: Use strict type annotations everywhere (`ty`/`ruff` via `uv`). Prefer pure functions operating on plain/immutable data (`@dataclass(frozen=True)`, Pydantic models, typed dicts). Use lightweight DI via explicit function parameters (e.g., `rng`, `registry`) and FastAPI `Depends` at server boundaries; avoid heavyweight DI containers, wrapper service classes, or single-use `IFoo`/ABC interfaces (`Protocol` only when 2+ real implementations exist).
   - **Frontend (TypeScript + Svelte)**: Use strict TypeScript (`strict: true`), functional modules, and thin Svelte components. Keep all Lancer rules and authoritative combat state on the Python backend—the frontend renders state and sends player/GM intents.
   - **Single Source of Truth**: Define Pydantic schemas **only** for genuine data and cross-system boundaries (WebSocket messages, REST payloads, persistence, `.lcp`/COMP/CON data). Once a contract/schema file is `[LIVE]`, it (and its generated TypeScript types) is the single source of truth—never duplicate its fields in Markdown docs.
7. **Zero AI Bloat, Modularity & Clean Source Tree**:
   - **Avoid god files**: Keep runtime modules focused on a single cohesive responsibility (target ~150–500 lines). Split large orchestrators by domain/responsibility instead of appending unrelated subsystems into one file, but do **not** over-split already cohesive contract/schema files (~200–500 lines) into fragmented micro-files.
   - Do **not** add redundant runtime `assert`, `isinstance`, or `hasattr` checks across internal strictly-typed module boundaries; rely on static types and natural runtime errors. Reserve runtime validation strictly for untrusted external boundaries (client WebSocket/HTTP payloads, `.lcp`/pilot JSON imports, persisted DB loads).
   - Keep all tests, fixtures, benchmarks, and offline scripts (`tests/`, `tools/`) strictly outside runtime backend/frontend source directories.

## 4. Scope, Sync & Pipeline Discipline
8. **Strict Execution & Doc Sync**:
   - Coding agents follow `Documentation/Agents/Handoffs/<N>.md` with zero unprompted freelancing. Stop and report contradictions or blockers rather than inventing files, types, or wire fields.
   - Local internal tweaks require no doc edits. Any change to file paths, `[LIVE]` module status, contract/schema boundaries, WebSocket/REST wire formats, or engine event/hook pipelines must update `Documentation/Agents/INDEX.md` (and any affected `Documentation/Agents/specs/*.md`) in the **same turn**.
9. **Tracking Pipeline (`Documentation/TODO.md`)**:
   - Flow: `BUGS / TODO -> TESTING -> COMPLETE -> REPO` (clear `COMPLETE` when pushing).
   - Item tag format: `"N [TYPE]: Title"` (`CORE`, `FEATURE`, `INFRA`, `TOOLING`, `UI`, `BUG`).
   - Only the user approves moving items to `COMPLETE` or pushing to Git (`https://github.com/chenden4198/AthenaVTT.git`). On approved push, increment version; never reach `1.0.0` without explicit permission.
   - When approved to move `N` from `TESTING -> COMPLETE`: verify `Documentation/Agents/INDEX.md` and affected `Documentation/Agents/specs/*.md` reflect any testing-phase tweaks, delete `Documentation/Agents/Handoffs/<N>.md`, then move item `N` to `COMPLETE` in `Documentation/TODO.md`.
