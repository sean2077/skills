# Repository architecture

This page maps product surfaces, source/generated ownership, and validation ownership. [Development](development.md) owns contributor procedures; [compatibility](compatibility.md) owns installer and host evidence.

## Product surfaces

| Surface | Source | Boundary |
|---|---|---|
| Published skill catalog | `skills/<name>/` | Independently installable payloads containing regular files and directories only. |
| Catalog metadata | `.claude-plugin/plugin.json` and README catalog rows | Installer grouping and navigation, not universal host certification or a native Codex plugin package. |
| Project Agent harness | `.agents/` | This repository's project skills, subagents, and scaffold runtime; `.claude/` and `.codex/` contain host projections/configuration. |
| Release runtime | `skills/agent-scaffold/assets/runtime/release/` → `.agents/tools/release/` | Task-time release workflow (`README.md`), on-demand reference (`reference.md`), read-only version analyzer, and changelog extractor, installed when `release=on`. Only its one-line managed route is resident. |
| Convention guides | `skills/agent-scaffold/assets/conventions/` → `.agents/conventions/` | Two task-specific guides (`cli-design` and `docs`) installed by default (`conventions=on`), routed from the managed `AGENTS.md` block, and byte-checked by verify; project docs hold project facts. |
| Maintainer tooling | `scripts/`, `evals/`, `.github/workflows/` | Validation, generation, evaluation fixtures, installer tests, and release automation. |

The catalog is consumed directly; it has no generated `.claude/skills` or `.codex/skills` copies. `.agents/skills/` holds project skills, including `skill-eval`; `.claude/skills/` projects only those project skills. Project subagent `skill-verifier` reviews source and captured evidence, with [execution and delivery owned by its parent](development.md#optional-skill-verifier). Neither evaluator is installed for catalog/scaffold consumers.

## Published skill layout

```text
skills/<name>/
├── SKILL.md                 # discovery metadata and on-demand instructions
├── references/<topic>.md    # optional on-demand guidance
├── scripts/                 # optional runtime/helper; may be generated
└── assets/                  # optional installed templates/resources
```

Keep entry points focused and references reachable from `SKILL.md`, directly or through another reference. Attribution notices must remain reachable and intact. Catalog links cannot depend on repository manuals absent from the installed payload.

## Source and generated ownership

| Edit here | Produces or reconciles | Update path |
|---|---|---|
| `skills/<name>/SKILL.md`, references, and non-generated scripts/assets | Catalog payload | Edit directly, except for the generated content below; reconcile affected routes, manifests, tests, and notices. |
| `scripts/p0_runtime/{common,skill_eval}.py` | Project `skill-eval` runtime package | `python scripts/generate_p0_runtimes.py` |
| `.agents/skills/<name>/` | `.claude/skills/<name>` symlinks; Codex uses the project source | `python .agents/tools/relink-skills.py`; preserve unrelated entries and reject ownership conflicts |
| `.agents/subagents/<name>/` | `.claude/agents/*.md` and `.codex/agents/*.toml` | `python .agents/tools/generate-subagents.py` |
| `skills/agent-messaging/scripts/*.mjs` | Standalone executor transport and callback payload under `skills/agent-executors/scripts/` | `python scripts/generate_executor_runtime.py` and `--check`. Edit `spawn-executor.mjs` directly. |
| `agent-scaffold` catalog assets | `.agents/tools/`, `.agents/conventions/`, managed contract, and owned hook entries | Catalog skill `upgrade` with built-in verification; do not patch installed runtime or projections |
| `agent-scaffold` EOL assets | LF for managed paths and project defaults on empty checkouts | Preserve project exceptions/settings; normalization requires separate authorization |

`CLAUDE.md` is a tracked symlink to `AGENTS.md`. Only its marker-bounded scaffold block is managed; surrounding prose is project-owned. This harness requires real symlinks even though catalog payloads cannot contain them. Windows CI enables native symlink checkout and verifies the materialized link.

## Project-convention ownership

The [Agent Scaffold design specification](agent-scaffold-design.md) records the rationale and measurement baseline. The managed `AGENTS.md` header records three independent switches. Read [harness architecture](../skills/agent-scaffold/references/harness-architecture.md) for the installed layout and [project conventions](../skills/agent-scaffold/references/project-conventions.md) for the guidance authored by an Agent.

Frequent commands and project rules belong in the applicable authority documents. Installed routes lead directly to specialized guides. `.agents/README.md` owns harness maintenance. Setup fills real project gaps, while upgrades repair only affected guidance. User-owned files, independent host agents and existing policies remain project-owned. Verification covers installed assets. Check project knowledge and live host behavior separately.

## Runtime boundaries

Project `skill-eval` owns comparable evaluation execution and repository-isolated evidence; it is not an OS sandbox.

Its generated runtime rejects non-standard JSON numbers and attempts best-effort parent-directory sync after atomic state replacement on POSIX. Keep one state owner per mutable surface; combining skills does not require running every controller. See [harness principles](harness-constraint-policy.md).

## Validation ownership

[Validation CI](../.github/workflows/validate.yml) is the executable check inventory. Catalog health/validation own routing, payloads, frontmatter, manifests, and reference reachability; registered `scripts/contracts/` modules own skill-specific interfaces. Generators and targeted tests check runtime/projection parity and behavior. Installer, scaffold, platform, and evaluation checks cover their respective boundaries.

Use [changed-surface checks](development.md#select-checks-by-changed-surface) to select local evidence. Green CI does not establish live-host discovery, model effectiveness, or savings. Catalog reference validation does not cover all repository links or heading fragments; see [documentation verification](documentation-maintenance.md#evidence-and-verification).

## Release boundary

[Release CI](../.github/workflows/release.yml) owns publication after reusable validation, supported-tag checks, main reachability, and exact changelog extraction. The [release flow](development.md#release-flow) defines preparation and completion evidence; a planner result or pushed tag is not a completed release.
