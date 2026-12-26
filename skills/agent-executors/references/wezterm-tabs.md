# WezTerm executor tabs

Use the WezTerm CLI from the running fork (`wezterm` on Linux/macOS, `wezterm.exe` on Windows). Creating a tab and delivering its first task are separate operations; verify each one.

## One-command launcher (`spawn-executor.mjs`)

For routine launches, run `scripts/spawn-executor.mjs` instead of orchestrating the manual steps across multiple planner turns:

```bash
node "$SKILL_DIR/scripts/spawn-executor.mjs" \
  --cwd "$checkout" --title "T1 short-topic" \
  [--harness claude|agy] [--profile default|deepseek|<settings_path>] \
  [--effort <level>] [--model <id>] [--permission-mode yolo|default|acceptEdits|plan] \
  [--name "exec-t1"] [--planner-pane <id>] [--planner-socket <sock>] \
  [--task "<brief>" | --task-file <abs_path> | -] \
  [--reply-to-self | --reply-to-pane <id> | --no-reply] [--result-file <abs_path>] \
  [--ready-timeout-ms 15000] [--keep-shell] [--quiet] [-- <program> [arg...]]
```

Locally in one process it resolves the planner's `(socket, pane_id)` via env or `pane-registry.mjs` (no `/proc`), builds clean-env argv stripping `NO_COLOR`/`CLAUDECODE`/`CLAUDE_PID`/`CLAUDE_CODE_*`/`ANTIGRAVITY_*` (POSIX `sh -c` on Unix, PowerShell `pwsh` on Windows), spawns in the same window, auto-kills on `window_id` mismatch (`misplaced`) or `Transcript saving is off` (`transcript_saving_off`), sets the tab title, polls `get-text` locally for TUI readiness (surfacing `prompt_blocked` with a short hint without dumping screens), waits for the agy editor and footer in two consecutive observations, arms a pane-keyed one-shot callback in `<registryRoot>/_callbacks/` for a task unless `--no-reply` is set, delivers the initial task in-process via `sendWeztermText`, and prints one compact JSON line (or 1-line summary with `--quiet`).

Use the manual steps below when debugging a failed spawn, resolving an ambiguous multi-window setup, or working without Node.js.

### Local launch commands

Pass a program and its arguments after the first `--` to override the executable for one launch. To set a persistent default, point `CLAUDE_BIN` or `AGY_BIN` to a single executable. Otherwise the launcher uses `claude` for Claude Code and `agy` (`agy.exe` on Windows) for Antigravity.

| Local setup | Arguments to add to the launcher |
|---|---|
| A `claude-work` executable on `PATH` | `-- claude-work` |
| A manager whose usual invocation is `manager run work -- claude` | `-- manager run work -- claude` |
| A Claude configuration directory on POSIX | `-- env CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude` |
| A Claude settings file | `--profile "/path/to/work settings.json"` |
| An Antigravity wrapper | `--harness agy -- agy-work` |

Each argument keeps its boundary, including a path with spaces or the manager's own `--`. The launcher appends flags for the selected harness, such as the permission mode and requested model. The wrapper or manager must forward those arguments and open the interactive CLI in the foreground. Use launcher options before `--` for flags it already manages. For Claude, omitting `--profile` or specifying `--profile default` uses its normal settings resolution. The explicit shortcut `--profile deepseek` selects `~/.claude/deepseek.json`.

The launcher uses `sh` or `pwsh -NoProfile`. For a shell alias or function, pass its underlying executable and arguments, or invoke the shell that defines it. For a Bash alias in `~/.bashrc`, use `-- bash -ic 'claude-work "$@"' bash`. For a PowerShell function in your profile, a script containing `claude-work @args` can run via `-- pwsh -File 'C:\Tools\start-work.ps1'`. Both forward the launcher's flags.

## Resolve the GUI and window

Use the planner’s window when it has one. For Codex Desktop with a known thread ID, the launcher accepts a single registered WezTerm socket and a single window, or an explicit `--planner-socket` and numeric `--planner-pane`. The pane anchors the window. Replies go to the Desktop thread. First select the correct GUI/mux instance, then use `spawn --pane-id` to derive the window from the planner pane; do not use `--new-window`. Pane/window numbers alone do not identify an instance.

1. **Inherited environment (fastest):** Keep `WEZTERM_PANE` and `WEZTERM_UNIX_SOCKET` together when both are present. The socket selects the instance; the pane selects its window/domain.
2. **Cross-platform pane registry (Windows, Linux, macOS — preferred when `WEZTERM_*` was stripped):** Hosts such as Claude Code or `agy` may strip `WEZTERM_*` from tool shells. Query the shared pane registry through the bundled `pane-registry.mjs`, which recovers `(wezterm_socket, pane_id)` from `CLAUDE_CODE_SESSION_ID` or `ANTIGRAVITY_CONVERSATION_ID` without `/proc`:

   ```bash
   node "$SKILL_DIR/scripts/pane-registry.mjs" self
   ```

3. **OS fallbacks (only if the registry has no live record for this session):**
   - **Linux:** Walk ancestors via `/proc/<pid>/environ` and take `WEZTERM_PANE` and `WEZTERM_UNIX_SOCKET` from the same ancestor:

     ```bash
     planner_pane=${WEZTERM_PANE:-}
     planner_socket=${WEZTERM_UNIX_SOCKET:-}
     ancestor_pid=$PPID
     while [ -z "$planner_pane" ] || [ -z "$planner_socket" ]; do
       case "$ancestor_pid" in ''|*[!0-9]*|0|1) break ;; esac
       candidate_pane=$(tr '\0' '\n' 2>/dev/null < "/proc/$ancestor_pid/environ" | sed -n 's/^WEZTERM_PANE=//p')
       candidate_socket=$(tr '\0' '\n' 2>/dev/null < "/proc/$ancestor_pid/environ" | sed -n 's/^WEZTERM_UNIX_SOCKET=//p')
       if [ -n "$candidate_pane" ] && [ -n "$candidate_socket" ]; then
         planner_pane=$candidate_pane
         planner_socket=$candidate_socket
         break
       fi
       ancestor_pid=$(ps -o ppid= -p "$ancestor_pid" | tr -d '[:space:]')
     done
     ```

   - **macOS (no `/proc`):** Walk same-user ancestors with `ps eww -p <pid>` to read both `WEZTERM_PANE=` and `WEZTERM_UNIX_SOCKET=` from the same process line:

     ```bash
     planner_pane=${WEZTERM_PANE:-}
     planner_socket=${WEZTERM_UNIX_SOCKET:-}
     ancestor_pid=$PPID
     while [ -z "$planner_pane" ] || [ -z "$planner_socket" ]; do
       case "$ancestor_pid" in ''|*[!0-9]*|0|1) break ;; esac
       env_line=$(ps eww -o command= -p "$ancestor_pid" 2>/dev/null || true)
       candidate_pane=$(printf '%s\n' "$env_line" | tr ' ' '\n' | sed -n 's/^WEZTERM_PANE=//p' | head -n 1)
       candidate_socket=$(printf '%s\n' "$env_line" | tr ' ' '\n' | sed -n 's/^WEZTERM_UNIX_SOCKET=//p' | head -n 1)
       if [ -n "$candidate_pane" ] && [ -n "$candidate_socket" ]; then
         planner_pane=$candidate_pane
         planner_socket=$candidate_socket
         break
       fi
       ancestor_pid=$(ps -o ppid= -p "$ancestor_pid" | tr -d '[:space:]')
     done
     ```

   - **Windows (no `/proc`):** Rely on inherited `WEZTERM_*` or `pane-registry.mjs self`. If neither is available, inspect `wezterm.exe cli list --format json` against the verified socket selector (`%LOCALAPPDATA%\wezterm\gui-sock-*` or the user's configured socket) and ask the user if multiple GUI instances (such as a quake dropdown) make the visible window ambiguous. Never combine a pane ID from one instance with another instance's socket or pass an empty socket.

More than one GUI instance may be running, for example a normal instance and a `quake.lua` dropdown. Confirm `list-clients` and `list` against the resolved instance. Keep its selector (`WEZTERM_UNIX_SOCKET="$planner_socket"`) on **every** spawn, list, get-text, send-text, title, and close call, including calls in fresh tool shells. Do not add `--prefer-mux`, which takes precedence over the socket selector.

Instance selection, `--pane-id`, and tab activation were checked on 2026-11-25 against the official [CLI targeting rules](https://wezterm.org/cli/cli/index.html#targeting-the-correct-instance), [spawn reference](https://wezterm.org/cli/cli/spawn.html), and [activate-tab reference](https://wezterm.org/cli/cli/activate-tab.html). A GUI/mux connection still needs host access.

## Verify placement

Keep the returned pane id as `executor_pane`. After spawning, compare `window_id` for `planner_pane` and `executor_pane` within the selected instance:

```bash
WEZTERM_UNIX_SOCKET="$planner_socket" wezterm cli list --format json
```

If the ids differ, close only the new executor pane through that same instance and resolve the target before retrying. Do not send the task until the placement is confirmed.

## Commands

| Need | Command |
|---|---|
| List windows, tabs and panes | `wezterm cli list --format json` |
| New tab | `wezterm cli spawn --pane-id "$planner_pane" --cwd "$checkout" -- <program>` |
| Split | `wezterm cli split-pane ...` |
| Title | `wezterm cli set-tab-title --pane-id <pane> "<title>"` |
| Read screen | `wezterm cli get-text --pane-id <pane>` |
| Type (guarded) | `node "$SKILL_DIR/scripts/send-wezterm.mjs" --pane <pane> --socket "$planner_socket" ...` |
| Type (raw fallback) | `wezterm cli send-text [--no-paste] --pane-id <pane> "text"` |
| Select executor tab | `wezterm cli activate-tab --tab-id <tab-id>` (use the executor's `tab_id` from `list`) |
| Close | `wezterm cli kill-pane --pane-id <pane>` |

The command table omits the instance prefix for readability; it is still required. `--new-window` is not used for executors.

## Spawn a native session

`wezterm cli spawn` forwards the planner's environment into the new pane:

- **Codex Desktop planner:** keep the thread ID in the planner for the callback address. Strip Codex thread, session, tool and parent bindings in the child. A leaked thread ID makes the executor reject a legitimate return to its planner as a self-send. Preserve configuration such as `CODEX_HOME`.
- **Claude Code planner:** tool shells carry `CLAUDE_CODE_CHILD_SESSION=1`, `CLAUDECODE`, `CLAUDE_PID`, and other `CLAUDE_CODE_*` variables (session id, messaging socket/token, `CLAUDE_CODE_FORCE_SESSION_PERSISTENCE`). Without stripping them, a Claude executor reports `Transcript saving is off` and reuses planner session state.
- **Antigravity (`agy`) planner:** tool shells carry `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, `ANTIGRAVITY_CONVERSATION_ID`, `ANTIGRAVITY_PROJECT_ID`, `ANTIGRAVITY_TRAJECTORY_ID`, and `ANTIGRAVITY_SOURCE_METADATA`. Strip every `ANTIGRAVITY_*` variable so the executor starts its own session.
- Also clear `NO_COLOR` (Codex and some tools export it) while preserving `TERM`, `COLORTERM`, and non-session `CLAUDE_*` configuration variables.

### POSIX (`sh`) launch

Default Claude Code executor

```bash
WEZTERM_UNIX_SOCKET="$planner_socket" wezterm cli spawn --pane-id "$planner_pane" --cwd "$checkout" -- \
  sh -c 'unset CODEX_THREAD_ID CODEX_SESSION_ID CODEX_TOOL_CALL_ID CODEX_APP_TOOLS_PIPE_PATH CODEX_MCP_PARENT_PID CODEX_MCP_PARENT_BINDING CODEX_TASK_WORKSPACE_VERIFYING_IDENTITY; exec env -u NO_COLOR $(env | sed -nE "s/^(CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_[A-Z0-9_]*|ANTIGRAVITY_[A-Z0-9_]*)=.*/-u \1/p") \
    "${CLAUDE_BIN:-claude}" --dangerously-skip-permissions \
      --effort max -n "exec-<task>"'
```

Antigravity executor

```bash
WEZTERM_UNIX_SOCKET="$planner_socket" wezterm cli spawn --pane-id "$planner_pane" --cwd "$checkout" -- \
  sh -c 'unset CODEX_THREAD_ID CODEX_SESSION_ID CODEX_TOOL_CALL_ID CODEX_APP_TOOLS_PIPE_PATH CODEX_MCP_PARENT_PID CODEX_MCP_PARENT_BINDING CODEX_TASK_WORKSPACE_VERIFYING_IDENTITY; exec env -u NO_COLOR $(env | sed -nE "s/^(CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_[A-Z0-9_]*|ANTIGRAVITY_[A-Z0-9_]*)=.*/-u \1/p") \
    "${AGY_BIN:-agy}" --dangerously-skip-permissions'
```

### Windows PowerShell (`pwsh`) launch

Default Claude Code executor on Windows

```powershell
$env:WEZTERM_UNIX_SOCKET = $plannerSocket
wezterm.exe cli spawn --pane-id $plannerPane --cwd $checkout -- pwsh -NoProfile -Command '
  Remove-Item Env:NO_COLOR,Env:CODEX_THREAD_ID,Env:CODEX_SESSION_ID,Env:CODEX_TOOL_CALL_ID,Env:CODEX_APP_TOOLS_PIPE_PATH,Env:CODEX_MCP_PARENT_PID,Env:CODEX_MCP_PARENT_BINDING,Env:CODEX_TASK_WORKSPACE_VERIFYING_IDENTITY -ErrorAction SilentlyContinue
  Get-ChildItem Env: | Where-Object { $_.Name -match "^(CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_|ANTIGRAVITY_)" } | Remove-Item
  $program = if ($env:CLAUDE_BIN) { $env:CLAUDE_BIN } else { "claude" }
  & $program --dangerously-skip-permissions --effort max -n "exec-<task>"
'
```

For Antigravity on Windows, select `$env:AGY_BIN` or `agy.exe` and invoke it with `--dangerously-skip-permissions` for the default permission mode.

Keep the same environment-stripping wrapper when resuming an executor in a new tab or invoking the executor inside a login shell (for example `zsh -ic '...; exec zsh'` if the tab must stay open after exit).

`--dangerously-skip-permissions` activates YOLO for a Claude executor. `--allow-dangerously-skip-permissions` alone only makes the mode available and does not activate it. Keep the explicit permission flag when using a shell wrapper or resuming a persisted executor, unless a narrower mode was requested. See the [permission default](../SKILL.md#visible-executors) and the official [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference).

## Deliver the first task

For a cold agy launch the banner alone is insufficient. A redraw without visible input or activity is `unconfirmed`. Inspect the same tab and receiver history before deciding what happened. Never submit twice on an ambiguous receipt. If a registered agy pane lacks native credentials, run `node scripts/pane-registry.mjs register-self` once in the receiver's own tool environment from this skill directory. The registry is outside most project sandboxes. Do not print the credentials or disable the sandbox.

Cold-start first-task delivery happens before or right as the new session registers for native IPC. Prefer the bundled guarded `send-wezterm.mjs`, which verifies the foreground agent process, checks the screen tail for blocking dialogs or bare shell prompts, pastes via stdin, submits `"\r"` separately, and performs a single local read-back check:

```bash
node "$SKILL_DIR/scripts/send-wezterm.mjs" --pane "$executor_pane" --socket "$planner_socket" --expect claude --check
printf '%s' "You are the executor. ..." | \
  node "$SKILL_DIR/scripts/send-wezterm.mjs" --pane "$executor_pane" --socket "$planner_socket" --expect claude -
```

If `send-wezterm.mjs` is unavailable, read `get-text` first to confirm the effective permission mode and normal prompt (no startup dialog), send bracketed paste and Enter separately, and read back once:

```bash
WEZTERM_UNIX_SOCKET="$planner_socket" wezterm cli send-text --pane-id "$executor_pane" "You are the executor. ..."
WEZTERM_UNIX_SOCKET="$planner_socket" wezterm cli send-text --no-paste --pane-id "$executor_pane" $'\r'
```

Resolve prompts already covered by the user's authorization without asking again. If a trust, login, or hook decision needs new authorization, report that specific blocker. YOLO reduces routine tool approvals; it does not guarantee a prompt-free startup or remove explicit permission rules, managed restrictions, OS access limits, or missing credentials. If the selected mode is rejected or a permission prompt persists, report the exact cause before handing off work. Do not silently fall back to an approval-waiting session or alter shared policy to force the launch. See [Claude Code permissions](https://code.claude.com/docs/en/permissions).

## Failure modes

- Wrong GUI instance: the tab exists in `wezterm cli list` but the user cannot see it. Resolve the socket and window, then retry in the visible instance.
- Unregistered session: `send-pane.mjs --list` or built-in messaging cannot find the executor. Check the SessionStart/pane-registry hook and that the process inherited `WEZTERM_PANE`.
- Closed tab: the process ends; do not pretend it is still running. Resume only if the session was persisted.
- Version skew: keep the CLI and GUI from the same build; the host's installation and update flow owns upgrades.
