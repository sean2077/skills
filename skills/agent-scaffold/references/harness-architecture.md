# Layout and ownership

`AGENTS.md` is the authority. The installer owns only its marked block. `CLAUDE.md` is a tracked relative symlink to it. A standalone regular Claude file can be adopted. Resolve competing sources first. Keep nested authority documents for real local differences.

```text
<!-- agent-scaffold:start (managed; edit outside) worktree=on conventions=on release=off -->
```

Explicit choices override the three stored switches. Each supports a positive and negative form. Omitted values inherit current choices. The header above gives fresh defaults.

- `--worktree` installs `worktree.py` and the primary edit guard. Without a guard, Python remains necessary for tools but the host need not resolve a literal `python` hook command.
- `--conventions` installs `cli-design.md` and `docs.md` with their routes and the testing and documentation sentences. `--no-conventions` omits all three elements. Keep project rules.
- `--release` installs a short workflow, reference, planner and exact changelog extractor under `.agents/tools/release/`. Only its entry route is resident.

Use the target checkout's authority chain and revision. Do not share a mutable `.agents/` between worktrees. A directory change leaves host instructions and permissions unchanged. Leave externally assigned worktrees to their lifecycle owner.

## Worktree operations

Use `python .agents/tools/worktree.py new <name> [--type fix] [--trunk main]` for a local checkout. Add `--sync` to fetch its upstream and fast-forward a clean lagging trunk. Equal or ahead branches stay intact. Missing upstream, failed fetch, unsafe updates and divergence stop the operation. Review local-only commits before delivery.

Run `done --dir <path>` from outside only with direct integration and push authority. Use `--no-push` for authorized local integration only. Use `remove --dir <path>` after a PR merge or approved discard. `release <ref>` creates a detached packaging checkout. See [lock recovery](platform-support.md) for `cleanup`. Optional `WORKTREE_SHARE` can hardlink untracked dependencies. In-place writes may affect both trees.

## Maintenance

The installed `.agents/README.md` lists maintenance commands. Edit shared project skills under `.agents/skills/`. Relink add, rename and removal changes only. Keep unrelated third-party entries. [Shared subagents](subagents.md) generate Claude and Codex projections. The installer leaves independent host files alone. Upgrade only the installer-owned assets. `verify` warns above 8,000 characters for the root authority and 4,000 for nested authorities.
