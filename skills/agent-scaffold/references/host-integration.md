# Host Integration & Format Hooks

## Dual-host hook wiring

Both hosts invoke `.agents/tools/hooks.py` directly via `python -X utf8` (zero Bash/WSL startup overhead, <100 ms on Windows):

| Host | Config file | Command shape | Why |
|---|---|---|---|
| **Claude Code / Grok** | `.claude/settings.json` | `python -X utf8 "${CLAUDE_PROJECT_DIR}/.agents/tools/hooks.py" --guard\|--budget` | Both hosts expand `${CLAUDE_PROJECT_DIR}` before invoking the shell. Never use bash `${VAR:-default}`: Windows PowerShell empties it to `/.agents/...`, causing Python to open `C:\.agents\...`. Quote the full script path so spaces do not split argv. |
| **Codex** | `.codex/hooks.json` | `python -X utf8 .agents/tools/hooks.py --guard\|--budget` | Codex injects no project-root variable and expands nothing; it runs hooks from the project root. Never put `$` in Codex hook commands (PowerShell expands `$VAR` to empty). |

## Hook semantics & escape hatches

- **PreToolUse `--guard`** (`default` profile only): inspects edited paths (including `apply_patch` renames — both source and destination) against each target's Git worktree identity. Blocks edits to non-ignored files in the primary worktree with exit `2`; allows linked worktrees, ignored paths, and other repos.
  - **Escape hatch** (only with explicit user authorization): `WORKTREE_ALLOW_TRUNK_EDIT=1` for one invocation, or `touch <repo>/.agents/allow-trunk-edit` (auto-expires after 2 hours; legacy `.claude/allow-trunk-edit` is also read).
  - **Limitation**: PreToolUse edit hooks inspect file-edit tools (`Edit`, `Write`, `MultiEdit`, `NotebookEdit`, `apply_patch`), not arbitrary shell redirections inside `Bash`.
- **PostToolUse `--budget`** (`default` & `light`): advisory-only (always exits `0`); returns `additionalContext` JSON when `AGENTS.md`/`CLAUDE.md` exceeds configured line/char budgets.
- **Reconciliation**: `apply`/`upgrade` merges only exact scaffold-owned hook commands and preserves all user-owned hooks and event groups. Symlinked hook config files are rejected fail-closed.

## Host trust & critical traps

1. **Literal `python` on `PATH` (`prerequisite.hook-python`)**: host hook commands call literal `python`, whereas `agent-scaffold.sh` falls back to `python3`/`py -3`. On Linux/macOS without `python` on `PATH` (e.g., missing `python-is-python3`), hooks exit `127`; on Windows, the Microsoft Store `WindowsApps\python.exe` stub can shadow a real Python install and exit `9009`. **Claude Code treats non-`2` hook failures (including `127`/`9009`) as non-blocking (fail-open)**, silently disabling the primary-worktree guard. Always verify `prerequisite.hook-python` passes in `doctor`/`verify` (on Windows, disable the App Execution Alias or place real Python earlier on `PATH`).
2. **Codex two-gate trust**: project `.codex/` config loads only when the project is trusted in `~/.codex/config.toml`, and project hooks require `/hooks` approval per command hash. Re-approve `/hooks` after `agent-scaffold upgrade` changes a hook command.
3. **Unsupported payload / oversized input**: `hooks.py` caps stdin at 16 MiB and fails closed (exit `2`) on malformed `--guard` payloads while skipping `--budget` advisories cleanly.

## Optional project-owned format-on-edit hook

`agent-scaffold` does not install a formatter. To add one without hand-editing managed runtime, create a project-owned script (e.g. `.agents/hooks/format-on-edit.py` or `.sh`) that reads edited paths via `python -X utf8 .agents/tools/hooks.py --paths`, then wire it as a separate `PostToolUse` hook in `.claude/settings.json` and `.codex/hooks.json`:

```json
{
  "matcher": "Edit|MultiEdit|Write",
  "hooks": [
    {
      "type": "command",
      "command": "python -X utf8 \"${CLAUDE_PROJECT_DIR}/.agents/hooks/format-on-edit.py\"",
      "timeout": 30
    }
  ]
}
```

For Codex, use the cwd-relative form (`python -X utf8 .agents/hooks/format-on-edit.py`) with matcher `"Edit|Write|apply_patch"`. `agent-scaffold upgrade` preserves all non-scaffold hooks.
