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

`.agents/` owns harness sources; `.claude/` and `.codex/` hold projections; `CLAUDE.md` symlinks here.

### Session and task context

Honor session entry; prefer task-local edits/review. Resolve the task checkout and revision; use its `AGENTS.md` chain, glossary, skills, and cwd, and pass peers its absolute path and revision. `cd` does not reload host instructions/permissions; surface conflicts explicitly.

### Worktree-per-change (hard rule)

Never edit the primary worktree (including docs). Reuse an assigned linked worktree, or run `python .agents/tools/worktree.py new <name>` if scaffold-owned. Keep one lifecycle owner (leave external worktrees to their owner); `done` and trunk-guard bypass require explicit authorization; use `remove` for merged/discarded worktrees.

### Authority documents (hard rules)

`AGENTS.md` is canonical; read the applicable nested chain before acting. Keep it lean and link detail to docs; repair durable drift in the same change, follow higher-priority instructions, and surface conflicts instead of guessing.

### Project terminology (hard rule)

Use the declared glossary (else root `CONTEXT-MAP.md`, then `CONTEXT.md`); read only relevant contexts. Canonical terms and language equivalents name one concept equally; avoided names stay historical/compatibility-only; update when durable terms evolve.

### Convention guides

Read before matching work (project docs and nested contracts win):
- `.agents/conventions/docs.md`, `.agents/conventions/tools-and-env.md`, `.agents/conventions/testing.md`, `.agents/conventions/specs.md`, `.agents/conventions/terminology.md`, `.agents/conventions/git.md`
- Release: `.agents/tools/release/README.md`

### Sources and projections

Edit `.agents/skills/` then run `python .agents/tools/relink-skills.py`; edit `.agents/subagents/` then run `python .agents/tools/generate-subagents.py`; commit sources and projections. Do not hand-edit projections or `.agents/{tools,conventions}/` (refresh via `agent-scaffold upgrade`, then `verify`; restore symlinks with Git, not Claude checkpoints).
<!-- agent-scaffold:end -->
