---
name: agent-scaffold
description: "Set up, upgrade or verify a project's Claude Code and Codex harness, or audit its Agent guidance. Skip routine development, publishing and third-party skill installs."
---

# Agent Scaffold

Use the authorized checkout and its existing lifecycle owner. Run from the project root with Git, Python 3.8+ and real symlinks.

```bash
python <skill-dir>/scripts/harness-core.py <mode> [options]
```

- `apply` installs and verifies. Worktrees and conventions default on, release off.
- `upgrade` refreshes and verifies managed assets. Omitted switches inherit recorded choices. Use `--worktree`, `--conventions`, `--release` or their `--no-…` forms.
- `plan` previews changes. `verify` checks assets. `doctor` probes prerequisites. These modes leave project state unchanged.

Go straight to the requested mode. Preserve project-owned files and host-only agents. Resolve reported conflicts before retrying. Use `--verbose` for diagnostics or `--human` for display.

On full setup, add missing project facts outside the managed block. Include frequent commands with cwd, delivery boundaries and actual glossary routes. Reuse existing owners. On upgrade, repair only directly affected guidance. Skip prose edits for asset-only requests. Check changed reader paths and repeat `verify` if the contract changed. Distinguish asset verification, guidance coverage and observed host behavior.

## On demand

- [Setup and guidance audits](references/project-conventions.md)
- [Layout and ownership](references/harness-architecture.md)
- [Host hooks and trust](references/host-integration.md)
- [Subagent import](references/subagents.md)
- [Platform and worktree recovery](references/platform-support.md)
- [Line endings](references/line-endings.md)
- [Reports and errors](references/diagnostics.md)
- [Attribution](NOTICE.md)
