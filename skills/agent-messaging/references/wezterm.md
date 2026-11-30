# WezTerm and pane routing

Read when discovering peers via the shared pane registry, routing by WezTerm pane / session name / session ID (`send-pane.mjs`), or using the guarded WezTerm terminal fallback (`send-wezterm.mjs`). Prefer native IPC (`send-claude.mjs`, `send-agy.mjs`, `steer-codex.mjs`) whenever available; terminal input is a last-resort fallback or cold-start handoff tool.

## Shared pane registry (v1)

Live agent sessions publish sanitized metadata plus private native endpoint fields under the cross-platform registry root:

1. `AGENT_PANES_DIR` if non-empty.
2. Windows (`win32`): `%LOCALAPPDATA%\agent-panes` (fallback `%USERPROFILE%\AppData\Local\agent-panes`).
3. macOS (`darwin`): `~/Library/Caches/agent-panes`.
4. Linux / other Unix: `$XDG_RUNTIME_DIR/agent-panes`, or `~/.local/state/agent-panes` when `XDG_RUNTIME_DIR` is unset.

Records live at `<root>/<instance_key>/<pane_id>.json`, or `<root>/_nosock/<safe_session_id>.json` for non-WezTerm sessions. `instance_key` takes the last non-empty path segment of `WEZTERM_UNIX_SOCKET` (splitting on `/` or `\`), lowercases on Windows, replaces characters outside `[A-Za-z0-9._-]` with `_`, and maps `.`, `..`, or empty values to `_nosock`. Dead PIDs are filtered automatically via `process.kill(pid, 0)` without `/proc`.

**Security:** `native.messaging_token` and `native.csrf_token` are read internally to populate child environments only. Never print, log, or echo them to stdout, stderr, or chat.

### Recover own WezTerm identity

When a host strips `WEZTERM_PANE` or `WEZTERM_UNIX_SOCKET` from tool shells, recover `(wezterm_socket, pane_id)` across Windows, Linux, and macOS via `CLAUDE_CODE_SESSION_ID` or `ANTIGRAVITY_CONVERSATION_ID`:

```bash
node "$SKILL_DIR/scripts/pane-registry.mjs" self
```

## Unified pane router

`SKILL_DIR` is this skill's installed directory. List live registered peers (sanitized JSON with `native_ready: true|false`, never tokens):

```bash
node "$SKILL_DIR/scripts/send-pane.mjs" --list
node "$SKILL_DIR/scripts/send-pane.mjs" --peers --socket "$WEZTERM_UNIX_SOCKET"
```

Check a target or send by `--pane <id>`, `--name <session>`, or `--session <id>` (add `--socket <sock>` to disambiguate across WezTerm instances):

```bash
node "$SKILL_DIR/scripts/send-pane.mjs" --name exec-task --check
node "$SKILL_DIR/scripts/send-pane.mjs" --name exec-task /path/to/message.txt
printf '%s' 'Short update' | node "$SKILL_DIR/scripts/send-pane.mjs" --pane 12 -
```

Routing rules:

- Always refuses self-targeting (by pane+socket, session ID, conversation ID, or messaging socket).
- Routes natively first: `claude` invokes `send-claude.mjs` with `TARGET_CC_SOCKET`/`TARGET_CC_TOKEN` in child env; `agy` invokes `send-agy.mjs` with `TARGET_AGY_*` in child env.
- Terminal fallback is opt-in via `--fallback-terminal` and runs **only** when native credentials are missing or native delivery failed before submission (`status: "not_sent"`, exit 1). It **never** falls back after `status: "unconfirmed"` (exit 2).
- When the message exceeds 2048 bytes and the route is `agy` or `wezterm`, the success JSON includes an `advisory` recommending a file-pointer message (write the brief to a file and send its path). Pass `--inline-large` to silence the advisory; OS command-line limits for `agy` (32,767 chars on Windows) still apply.

## Guarded WezTerm terminal fallback

Use `send-wezterm.mjs` directly for cold-start first-task delivery (before native IPC registers) or explicit terminal fallback:

```bash
node "$SKILL_DIR/scripts/send-wezterm.mjs" --pane 12 --socket "$planner_socket" --expect claude --check
printf '%s' 'Read /abs/path/task.md and begin.' | \
  node "$SKILL_DIR/scripts/send-wezterm.mjs" --pane 12 --socket "$planner_socket" --expect claude -
```

No file argument reads `MESSAGE`. Pass `--allow-busy` to submit while the target screen looks busy. Set `WEZTERM_BIN` for a non-default native `wezterm` / `wezterm.exe` path (`.cmd`/`.bat` wrappers are rejected).

### Guardrails

1. **Explicit instance & self-pane guard:** Requires `--socket` or `WEZTERM_UNIX_SOCKET` (never falls back to a bare default WezTerm instance). Refuses sending to the sender's own pane on the same instance.
2. **Pane existence:** Confirms `--pane` exists in `wezterm cli list --format json` for that socket.
3. **Anti-shell-RCE foreground verification:**
   - **Tier 1 (live registry record):** Matches a live PID in the pane registry for that socket+pane (and `--expect` if supplied), then verifies the screen tail does not look like a bare shell prompt (`bash`, `zsh`, `PS C:\>`, `cmd>`).
   - **Tier 2 (no live registry record):** On Linux/macOS with `tty_name`, runs `ps -t <tty> -o stat=,comm=` (`shell: false`, no `/proc`) and requires a foreground (`+`) agent harness (`claude`/`agy`/`codex`), rejecting shells (`zsh`/`bash`/`sh`/`fish`/`pwsh`) with `refused_shell_active`. On Windows without a live registry record, fails closed with `refused_unverified_process`.
4. **Local tail screen inspection:** Runs `wezterm cli get-text --pane-id <id>` and inspects only the last ~20 non-empty lines locally (never dumps screen text to stdout/stderr). Detects `prompt_blocked` (trust/permission/login dialogs), `refused_shell_active`, `busy`, or `ready`.
5. **Delivery and single read-back:** Sends bracketed paste via stdin to `wezterm cli send-text --pane-id <id>`, waits briefly (`150` ms, overridable with `WEZTERM_SUBMIT_DELAY_MS`), sends `"\r"` via stdin to `wezterm cli send-text --no-paste --pane-id <id>`, then runs one local `get-text` read-back check. Never auto-retries.

### Result and exit codes

| JSON `status` | Exit | Meaning |
|---|---|---|
| `submitted` / `ready` / `busy` (`--check`) | 0 | Terminal input submitted (model handling not confirmed), or `--check` observed a live verified agent pane. |
| `not_sent` / `not_found` | 1 | Invalid arguments/input, missing pane/socket, busy without `--allow-busy`, or launch failed before typing. |
| `refused_shell_active` | 1 | Active shell detected in foreground TTY or screen tail; nothing was sent. |
| `refused_unverified_process` | 1 | Foreground process could not be verified as the expected agent harness (including Windows without a live registry record); nothing was sent. |
| `prompt_blocked` | 1 | Target pane displays a blocking trust, permission, or login dialog; resolve it first. |
| `unconfirmed` | 2 | Paste/Enter/read-back failed, was interrupted, screen did not change, or a prompt appeared after typing. Inspect the pane before resending. |
