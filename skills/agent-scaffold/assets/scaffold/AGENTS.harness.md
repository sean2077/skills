<!-- agent-scaffold:start (managed; edit outside) profile=default conventions=on release=off -->
## Agent Harness

`.agents/` owns harness sources; `.claude/` and `.codex/` hold generated projections. `CLAUDE.md` symlinks to this contract.

### Session and task context

Honor the user's session entry; prefer task-local implementation and review. Resolve the task checkout and revision; use its `AGENTS.md` chain, glossary, skills, and tool cwd. Pass peers its absolute path and revision. A shell `cd` does not reload host instructions or permissions; surface conflicts explicitly.

<!-- agent-scaffold:worktree:start -->
### Worktree-per-change (hard rule)

Never edit the primary worktree, including docs. Reuse an assigned linked worktree; otherwise, if the scaffold owns creation, run `python .agents/tools/worktree.py new <name>`.

Keep one lifecycle owner. `done --dir <abs-wt>` merges (`--no-ff`), ff-only pushes, and removes a scaffold-owned worktree only with explicit authorization; use `remove --dir <abs-wt>` for PR/MR-merged or discarded worktrees. Leave externally managed worktrees to their owner. Bypass the trunk guard only with explicit user approval. Release the owning shell's directory handle before removal; if exit `3` reports pending cleanup, release the handle and run `cleanup --dir <abs-wt>`.

<!-- agent-scaffold:worktree:end -->
### Authority documents (hard rules)

`AGENTS.md` is the canonical repository-level Agent contract; read the applicable nested chain before acting. Keep it lean and route detail to project docs. Repair durable guidance drift in the same change; follow higher-priority instructions and surface material disagreement instead of guessing.

<!-- agent-scaffold:conventions:start -->
### Project terminology (hard rule)

Use the declared glossary (else root `CONTEXT-MAP.md`, then `CONTEXT.md`); read only relevant contexts before using project terms. A canonical term and its language equivalents name one concept equally; reserve avoided names for history or compatibility and update the glossary in the same change when durable terms evolve.

<!-- agent-scaffold:conventions:end -->
<!-- agent-scaffold:guides:start -->
### Convention guides

Before matching work, read the generic guide; project documentation and nested contracts win where more specific.

<!-- agent-scaffold:conventions:start -->
- Documentation & restructuring: `.agents/conventions/docs.md`
- Commands, tools & environment: `.agents/conventions/tools-and-env.md`
- Tests: `.agents/conventions/testing.md`
- Specifications & design records: `.agents/conventions/specs.md`
- Glossary changes: `.agents/conventions/terminology.md`
- Commits & delivery: `.agents/conventions/git.md`
<!-- agent-scaffold:conventions:end -->
<!-- agent-scaffold:release:start -->
- Version bumps, tags & publication: `.agents/tools/release/README.md`
<!-- agent-scaffold:release:end -->

<!-- agent-scaffold:guides:end -->
### Sources and projections

- Edit project skills in `.agents/skills/`, then run `python .agents/tools/relink-skills.py`; commit source and symlinks.
- Edit subagents in `.agents/subagents/`, then run `python .agents/tools/generate-subagents.py`; commit source and projections.
- Do not hand-edit projections or scaffold runtime (`.agents/tools/**`, `.agents/conventions/**`); refresh via `agent-scaffold upgrade`, then `verify`.
- Third-party skills follow project-owned placement policy; preserve unrelated entries.

For Codex, confirm project trust, agent discovery, and `/hooks` approval (re-approve after `upgrade`). Restore symlink targets with Git, not Claude checkpoints.
<!-- agent-scaffold:end -->
