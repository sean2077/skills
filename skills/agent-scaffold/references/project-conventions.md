# Project Conventions (Phase 2 Agent Guidance)

Keep stable frequent commands, their working directory and delivery boundaries at the project entry point. Link exceptions and changing details to their actual owners. Preserve local language, layout, policies and tools. Add only applicable project facts. Do not require an empty glossary, checklist or extra directory structure.

## Scope & authorization

- **Previews, `plan`, `doctor`, `verify`**: assess gaps read-only; never write files or run setup/build commands.
- **Runtime-only requests**: run `apply` or `upgrade` with its built-in verification; report `project_guidance: not-assessed` separately.
- **Upgrade**: fix only directly affected guidance.
- **Full initialization / explicit audit**: inspect existing entry points (`AGENTS.md`, `README.md`, `CONTRIBUTING.md`, `docs/`, `Makefile`, `package.json`, `pyproject.toml`, CI workflows) before expanding the scan. Reuse existing answers; repair confirmed drift in its current home without restoring deliberately renamed, merged, or deleted guides.

## Project facts to capture (only what is missing and applicable)

| Area | Record in project-owned docs (outside managed `AGENTS.md` block) | Preserve existing boundary |
|---|---|---|
| **Docs & layout** | Where hand-written docs live vs generated outputs; owning doc per durable topic; how to regenerate generated docs. | Keep existing folder names (`doc/`, `handbook/`, `website/content/`), language, and doc toolchain. |
| **Commands & env** | Real build/lint/check commands, required cwd, side effects, offline vs live/sandbox scope, and authorized package manager. | Never run unfamiliar or mutating setup commands just to probe them. |
| **Testing** | Actual test runner/discovery command, test locations, coverage gates, real vs mocked dependency boundaries, and whether TDD is optional or scoped-mandatory. | Do not impose TDD, change coverage floors, or add test frameworks without authorization. |
| **Specifications** | Where design docs/ADRs/specs live and how draft vs accepted status is marked. | Never promote a draft or settle open decisions while documenting them. |
| **Terminology** | For domain changes, link and maintain the actual glossary. Use a declared owner, then `CONTEXT-MAP.md` or `CONTEXT.md`. Skip maps when the domain is known. Record equivalent names in each language and old terms reserved for history or compatibility. | Do not invent a glossary if no project-specific terms need disambiguation yet. |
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
