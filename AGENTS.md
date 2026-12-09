# Skills — Agent Contract

`skills/` is the published catalog. `.agents/skills/` is this repository's private harness; its `skill-eval` route is not a public install target.

## Editing and verification

Edit canonical sources using the [ownership map](docs/architecture.md). Generate the project `skill-eval` runtime from `scripts/p0_runtime/`; update scaffold-owned copies through `agent-scaffold upgrade`.

Run affected checks from [development](docs/development.md); `.github/workflows/validate.yml` defines CI. Add an Unreleased entry for user- or maintainer-visible changes. Use Conventional Commits without `Co-Authored-By`.

Keep frontmatter strict-YAML compatible; quote scalars containing `: `. Published descriptions use one physical line within the 320-character routing budget. Installer examples use quoted globs and `./` for local skill directories. Project-scope `skills remove` from the catalog root can remove catalog files.

Skills target Linux, macOS, and Windows through Git Bash, with LF source and real symlinks where required. Distinguish format, installation, wiring, and behavior evidence in support claims.

## References

| Topic | Source |
|---|---|
| Product surfaces and source/generated ownership | [Architecture](docs/architecture.md) |
| Commands, checks, and releases | [Development](docs/development.md) |
| Dated host and installer verification | [Compatibility](docs/compatibility.md) |
| Documentation ownership and freshness | [Documentation maintenance](docs/documentation-maintenance.md) |
| Skill and control design | [Harness principles](docs/harness-constraint-policy.md) |
| Canonical project terminology | [CONTEXT.md](CONTEXT.md) |
| Pending and historical release changes | [CHANGELOG.md](CHANGELOG.md) |

<!-- agent-scaffold:start (managed; edit outside) profile=default conventions=on release=on -->
## Agent Harness

`.agents/` owns harness sources; `.claude/` and `.codex/` hold generated projections. `CLAUDE.md` symlinks to this contract.

### Session and task context

Honor the user's session entry; prefer task-local implementation and review. Resolve the task checkout and revision; use its `AGENTS.md` chain, glossary, skills, and tool cwd. Pass peers its absolute path and revision. A shell `cd` does not reload host instructions or permissions; surface conflicts explicitly.

### Worktree-per-change (hard rule)

Never edit the primary worktree, including docs. Reuse an assigned linked worktree; otherwise, if the scaffold owns creation, run `python .agents/tools/worktree.py new <name>`.

Keep one lifecycle owner. `done --dir <abs-wt>` merges (`--no-ff`), ff-only pushes, and removes a scaffold-owned worktree only with explicit authorization; use `remove --dir <abs-wt>` for PR/MR-merged or discarded worktrees. Leave externally managed worktrees to their owner. Bypass the trunk guard only with explicit user approval. Release the owning shell's directory handle before removal; if exit `3` reports pending cleanup, release the handle and run `cleanup --dir <abs-wt>`.

### Authority documents (hard rules)

`AGENTS.md` is the canonical repository-level Agent contract; read the applicable nested chain before acting. Keep it lean and route detail to project docs. Repair durable guidance drift in the same change; follow higher-priority instructions and surface material disagreement instead of guessing.

### Project terminology (hard rule)

Use the declared glossary (else root `CONTEXT-MAP.md`, then `CONTEXT.md`); read only relevant contexts before using project terms. A canonical term and its language equivalents name one concept equally; reserve avoided names for history or compatibility and update the glossary in the same change when durable terms evolve.

### Convention guides

Before matching work, read the generic guide; project documentation and nested contracts win where more specific.

- Documentation & restructuring: `.agents/conventions/docs.md`
- Commands, tools & environment: `.agents/conventions/tools-and-env.md`
- Tests: `.agents/conventions/testing.md`
- Specifications & design records: `.agents/conventions/specs.md`
- Glossary changes: `.agents/conventions/terminology.md`
- Commits & delivery: `.agents/conventions/git.md`
- Version bumps, tags & publication: `.agents/tools/release/README.md`

### Sources and projections

- Edit project skills in `.agents/skills/`, then run `python .agents/tools/relink-skills.py`; commit source and symlinks.
- Edit subagents in `.agents/subagents/`, then run `python .agents/tools/generate-subagents.py`; commit source and projections.
- Do not hand-edit projections or scaffold runtime (`.agents/tools/**`, `.agents/conventions/**`); refresh via `agent-scaffold upgrade`, then `verify`.
- Third-party skills follow project-owned placement policy; preserve unrelated entries.

For Codex, confirm project trust, agent discovery, and `/hooks` approval (re-approve after `upgrade`). Restore symlink targets with Git, not Claude checkpoints.
<!-- agent-scaffold:end -->
