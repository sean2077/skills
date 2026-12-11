---
name: agent-scaffold
description: "Use to initialize, inspect, upgrade, or migrate a Claude Code + Codex harness with .agents/ SSOT, real-symlink projections, pure-Python runtime tools, hooks, subagents, authority docs, EOL policy, and project conventions. Not for ordinary commits, testing, docs, releases, or third-party skill installs."
---

# Agent Scaffold

Establish, upgrade, or migrate a project's Agent harness **and usable project guidance**. The installer reconciles deterministic harness assets in one Python pass; the Agent adopts and fills project-specific guidance in existing project locations.

```bash
bash <skill-dir>/agent-scaffold.sh <mode> [--profile default|light] [--conventions|--no-conventions] [--release|--no-release] [--json]
# Or directly on any OS with Python 3.8+:
python <skill-dir>/scripts/harness-core.py <mode> [flags]
```

Run inside the authorized target checkout. Requires Git, Python 3.8+, and real symlinks. Consumer runtime tools are 100% stdlib Python under `.agents/tools/` (no Bash runtime required in target repos).

## Modes & switches

| Mode | Responsibility |
|---|---|
| `plan` | Read-only preview of actions (`create`/`adopt`/`refresh`/`remove`/`present`/`attention`) and recommended mode |
| `apply` | Install or reconcile harness assets; refuses managed runtime drift or unmigrated v1 layouts |
| `upgrade` | Refresh managed runtime, migrate v1 scaffolds to v2 in one shot (removing retired v1 files), and reconcile contract |
| `verify` | Read-only check of prerequisites, active runtime, retired v1 remnants, hooks, EOL attributes, and projections |
| `doctor` | Read-only check of real-symlink capability and host `python` availability on `PATH` |

- `--profile default|light`: `default` (fresh default) includes `worktree.py` and the primary-worktree edit guard; `light` omits both.
- `--conventions` / `--no-conventions`: toggles `.agents/conventions/` generic guides (fresh default: **on**; no blocking questionnaire).
- `--release` / `--no-release`: toggles `.agents/tools/release/` release planner & extractor (fresh default: **off**; pass `--release` for versioned/published repos, or inherited automatically during v1→v2 migration).
- Omitted flags inherit existing `AGENTS.md` settings (including automatic inference from v1 `domains=` / `.agents/scaffold.json` during `upgrade`).

## Boundaries

- Discussion, preview, `plan`, `doctor`, and `verify` are strictly read-only.
- Preserve existing project layout, language, build/test tools, CI, permissions, external-worktree ownership, and third-party entries. Never impose unsolicited templates, registries, or TDD/release policies.
- Never hand-edit generated projections or scaffold runtime (`.agents/tools/**`, `.agents/conventions/**`). Reconcile only exact scaffold-owned hook identities.
- Author project-specific guidance outside the `AGENTS.md` managed block; add only project facts the installed generic guides defer to, never copies of them.
- Installation reconciles `.gitattributes` defaults without renormalizing, staging, or rewriting unrelated user files.

## Workflow

1. **Resolve context**: identify the authorized task checkout, revision, applicable `AGENTS.md` chain, and existing worktree lifecycle owner.
2. **Plan**: run `plan` to inspect asset state and v1→v2 migration actions. If full project guidance is in scope (not a preview or runtime-only request), read [Project conventions](references/project-conventions.md) and inspect existing entry points, configs, and scripts to identify real guidance gaps.
3. **Mutate (when authorized)**: run `apply` (fresh) or `upgrade` (refresh / one-shot v1→v2 migration). Then write or repair only missing project-specific facts in their existing homes and link them from `AGENTS.md` (skip on explicitly runtime-only requests).
4. **Verify**: run `verify` with the same flags. Separately walk a new-Agent reader check from `AGENTS.md` to confirm actual docs, commands/cwd, test/delivery boundaries, and generated-source owners are reachable without dead links.
5. **Report**: summarize adopted/retired assets, project-guidance updates, observed checks, and unresolved gaps — distinguishing asset verification from project-guidance coverage and host trust/discovery.

## On-demand references

| Need | Reference |
|---|---|
| Phase 2 project guidance adoption, per-area fact table, and maintenance | [Project conventions](references/project-conventions.md) |
| Harness layout, profiles, authority docs, workspace context, `CLAUDE.md` adoption, v1→v2 migration | [Harness architecture](references/harness-architecture.md) |
| Claude/Codex/Grok hooks, Codex trust, troubleshooting, and project format hooks | [Host integration](references/host-integration.md) |
| Subagent authoring, extensible schema, CI `--check`, and host-agent import | [Subagents](references/subagents.md) |
| Windows symlinks, locked-directory worktree recovery, and Claude `/rewind` | [Platform support](references/platform-support.md) |
| `.gitattributes` precedence, `-text` fixtures, and safe `--renormalize` | [Line endings](references/line-endings.md) |
| JSON report schema v2, exit codes, check IDs, and troubleshooting | [Diagnostics](references/diagnostics.md) |

See [NOTICE.md](NOTICE.md) for MIT attribution of adapted testing and terminology guidance.
