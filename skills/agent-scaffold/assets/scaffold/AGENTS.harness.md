<!-- agent-scaffold:start (managed; edit outside) worktree=on conventions=on release=off -->
## Agent Harness

Follow the applicable `AGENTS.md` chain in the task checkout. Preserve unrelated changes, including staged work.

<!-- agent-scaffold:worktree:start -->
Never edit the primary worktree. Reuse an assigned linked worktree or run `python .agents/tools/worktree.py new <name>` (`--sync` to fast-forward first). Leave external cleanup to its owner.

For authorized direct delivery, run `python .agents/tools/worktree.py done --dir <path>` from outside to merge, push and clean up. Respect mandatory reviews. Guard bypass requires explicit authorization.

<!-- agent-scaffold:worktree:end -->
<!-- agent-scaffold:conventions:start -->
Test observable behavior against independent expectations. Regression tests should expose the defect. Never weaken checks to pass. Update directly affected docs.

- CLI design → `.agents/conventions/cli-design.md`
- Specs and docs restructuring → `.agents/conventions/docs.md`
<!-- agent-scaffold:conventions:end -->
<!-- agent-scaffold:release:start -->
- Release → `.agents/tools/release/README.md`
<!-- agent-scaffold:release:end -->
- Harness maintenance → `.agents/README.md`. Edit sources, never projections. Refresh managed files with `agent-scaffold upgrade`.
<!-- agent-scaffold:end -->
