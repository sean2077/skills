<!-- agent-scaffold:start (managed; edit outside) profile=default conventions=on release=off -->
## Agent Harness

`.agents/` owns harness sources; `.claude/` and `.codex/` hold projections; `CLAUDE.md` symlinks here.

### Session and task context

Honor session entry; prefer task-local edits/review. Resolve the task checkout and revision; use its `AGENTS.md` chain, glossary, skills, and cwd, and pass peers its absolute path and revision. `cd` does not reload host instructions/permissions; surface conflicts explicitly.

<!-- agent-scaffold:worktree:start -->
### Worktree-per-change (hard rule)

Never edit the primary worktree (including docs). Reuse an assigned linked worktree, or run `python .agents/tools/worktree.py new <name>` if scaffold-owned. Keep one lifecycle owner (leave external worktrees to their owner); `done` and trunk-guard bypass require explicit authorization; use `remove` for merged/discarded worktrees.

<!-- agent-scaffold:worktree:end -->
### Authority documents (hard rules)

`AGENTS.md` is canonical; read the applicable nested chain before acting. Keep it lean and link detail to docs; repair durable drift in the same change, follow higher-priority instructions, and surface conflicts instead of guessing.

<!-- agent-scaffold:conventions:start -->
### Project terminology (hard rule)

Use the declared glossary (else root `CONTEXT-MAP.md`, then `CONTEXT.md`); read only relevant contexts. Canonical terms and language equivalents name one concept equally; avoided names stay historical/compatibility-only; update when durable terms evolve.

<!-- agent-scaffold:conventions:end -->
<!-- agent-scaffold:guides:start -->
### Convention guides

Read before matching work (project docs and nested contracts win):
<!-- agent-scaffold:conventions:start -->
- `.agents/conventions/docs.md`, `.agents/conventions/tools-and-env.md`, `.agents/conventions/testing.md`, `.agents/conventions/specs.md`, `.agents/conventions/terminology.md`, `.agents/conventions/git.md`
<!-- agent-scaffold:conventions:end -->
<!-- agent-scaffold:release:start -->
- Release: `.agents/tools/release/README.md`
<!-- agent-scaffold:release:end -->

<!-- agent-scaffold:guides:end -->
### Sources and projections

Edit `.agents/skills/` then run `python .agents/tools/relink-skills.py`; edit `.agents/subagents/` then run `python .agents/tools/generate-subagents.py`; commit sources and projections. Do not hand-edit projections or `.agents/{tools,conventions}/` (refresh via `agent-scaffold upgrade`, then `verify`; restore symlinks with Git, not Claude checkpoints).
<!-- agent-scaffold:end -->
