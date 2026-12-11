# Project Conventions (Phase 2 Agent Guidance)

The installer ships deterministic generic rules under `.agents/conventions/` (and `.agents/tools/release/` when `--release` is active). The Agent's Phase 2 job is to adopt the project's existing documentation homes and record only **project-specific facts** that a new Agent needs on day one — never copying the generic rules or imposing new directory trees, templates, or policies.

## Scope & authorization

- **Previews, `plan`, `doctor`, `verify`**: assess gaps read-only; never write files or run setup/build commands.
- **Runtime-only requests**: run installer `apply`/`upgrade` and `verify` only; report `project_guidance: not-assessed` separately.
- **Full initialization / upgrade**: inspect existing entry points (`AGENTS.md`, `README.md`, `CONTRIBUTING.md`, `docs/`, `Makefile`, `package.json`, `pyproject.toml`, CI workflows) before expanding the scan. Reuse existing answers; repair confirmed drift in its current home without restoring deliberately renamed, merged, or deleted guides.

## Project facts to capture (only what is missing and applicable)

| Area | Record in project-owned docs (outside managed `AGENTS.md` block) | Preserve existing boundary |
|---|---|---|
| **Docs & layout** | Where hand-written docs live vs generated outputs; owning doc per durable topic; how to regenerate generated docs. | Keep existing folder names (`doc/`, `handbook/`, `website/content/`), language, and doc toolchain. |
| **Commands & env** | Real build/lint/check commands, required cwd, side effects, offline vs live/sandbox scope, and authorized package manager. | Never run unfamiliar or mutating setup commands just to probe them. |
| **Testing** | Actual test runner/discovery command, test locations, coverage gates, real vs mocked dependency boundaries, and whether TDD is optional or scoped-mandatory. | Do not impose TDD, change coverage floors, or add test frameworks without authorization. |
| **Specifications** | Where design docs/ADRs/specs live and how draft vs accepted status is marked. | Never promote a draft or settle open decisions while documenting them. |
| **Terminology** | Link to the project's existing glossary (or root `CONTEXT.md` / `CONTEXT-MAP.md`) and canonical language(s). | Do not invent a glossary if no project-specific terms need disambiguation yet. |
| **Git & delivery** | Commit message/trailer style, branch/PR workflow, merge ownership, and release/tag policy (version files, changelog owner, publisher, completion boundary — only if the project ships releases). | Selecting conventions or `--release` never authorizes pushing, tagging, or publishing. |

## Incremental maintenance & verification

1. **Minimize churn**: equivalent existing coverage requires no edits; link existing owners from `AGENTS.md` instead of duplicating prose.
2. **Keep `AGENTS.md` lean**: keep resident prose concise and route detailed procedures to project docs.
3. **Reader-route walk**: after edits, start from `AGENTS.md` alone and confirm a new Agent can find:
   - owning documentation and current status boundaries;
   - exact verification commands, cwd, and verification limits (offline vs live);
   - generated-source owners and regeneration commands;
   - delivery and release completion boundaries.
4. **Honest evidence**: verify changed local links/anchors and safe read-only commands; report unavailable checks as gaps rather than assuming them.
