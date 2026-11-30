---
name: agent-executors
description: "Use when this session plans and reviews while execution belongs in a separate, user-visible claude-ds (or optional agy) session; spawn and coordinate interactive WezTerm executor tabs, hand off task files, and delegate ongoing messaging. Not for invisible subagents, background jobs, or screen/tmux sessions."
---

# Agent executors

Use when this session (Claude Code, Antigravity `agy`, or Codex) owns planning and review, and implementation should run in a separate interactive session on the cheaper executor profile (`claude-ds` by default, or `agy` when requested). The executor must run in a normal WezTerm tab so the user can watch and type into it. Do not substitute a subagent, a hidden background process, or a `screen`/`tmux` session.

This skill owns executor tab creation, placement, clean-environment launch, cold-start handoff, and planner–executor workflow. Subsequent cross-session messaging belongs to built-in peer messaging when it reaches the target, and otherwise to the `agent-messaging` skill (`send-pane.mjs`).

## Roles

- **Planner/reviewer** (this session): clarify scope, prepare task briefs, make decisions, verify independently. Do not implement, upload, or mutate devices.
- **Executor**: a normal interactive Claude Code (`claude-ds`) or optional `agy` session. It reads the task brief, implements, tests, uploads, and reports.

## Permission default

Default new Claude executors to **YOLO** (`--dangerously-skip-permissions`, Claude Code's `bypassPermissions` mode) so routine tool approvals do not interrupt this efficiency-first workflow. Do not ask for a separate YOLO confirmation on every launch.

Honor an explicit user or environment requirement for a narrower mode: omit the bypass flag and pass the required `--permission-mode` explicitly (for example, `default`). Apply the choice to the executor process, without editing shared profile settings. YOLO does not expand the task's authorization or override enforced host policies.

## Start an executor

1. Confirm the checkout and task identifier. Prepare the goal, confirmed facts, acceptance criteria, boundaries, and planner identity/session name. Use an absolute task-file path for work that needs durable context; a complete short brief can be sent directly for a one-shot exchange.
2. Resolve **this session's WezTerm instance and pane**; the executor tab must live in the same window as the planner. Never use `--new-window`. [WezTerm tabs](references/wezterm-tabs.md) covers cross-platform recovery (shared pane registry via `pane-registry.mjs` first, then Linux/macOS/Windows fallbacks), preserving the instance selector on every command, and placement verification.
3. Spawn a tab with a clean environment. `wezterm cli spawn` forwards the planner's environment, which can carry `CLAUDECODE`, `CLAUDE_PID`, `CLAUDE_CODE_*` (such as `CLAUDE_CODE_CHILD_SESSION=1` and the planner's messaging socket) or `ANTIGRAVITY_*` (such as `ANTIGRAVITY_CONVERSATION_ID`, `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, and `ANTIGRAVITY_SOURCE_METADATA`). Strip both groups and `NO_COLOR` so the executor starts as a fresh root session (POSIX `sh` below; see [WezTerm tabs](references/wezterm-tabs.md#spawn-a-native-session) for Windows `pwsh` and optional `agy` executor launches):

   ```bash
   WEZTERM_UNIX_SOCKET="$planner_socket" wezterm cli spawn --pane-id "$planner_pane" --cwd "$checkout" -- \
     sh -c 'exec env -u NO_COLOR $(env | sed -nE "s/^(CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_[A-Z0-9_]*|ANTIGRAVITY_[A-Z0-9_]*)=.*/-u \1/p") \
       claude --settings "$HOME/.claude/deepseek.json" --dangerously-skip-permissions \
         --effort max -n "exec-<task>"'
   ```

   `--pane-id` derives the window within that instance. Keep the returned pane id as `executor_pane`.
4. Verify placement: compare both panes' `window_id` in `wezterm cli list --format json`, targeting the same instance. If it differs, close the new executor pane and resolve the target before retrying; do not hand a task to a misplaced executor. Read `get-text`: for Claude executors, the status line must not report `Transcript saving is off`; if it does, inherited state was not stripped — close the tab and retry.
5. Set a readable tab title and keep the mapping (instance selector, pane id, harness, session name, task brief, permission mode):

   ```bash
   WEZTERM_UNIX_SOCKET="$planner_socket" wezterm cli set-tab-title --pane-id "$executor_pane" "T<N> <short topic>"
   ```

6. Confirm the TUI is ready and the intended permission mode is active before delivering the first task, resolving [startup dialogs](references/wezterm-tabs.md#deliver-the-first-task) first. For cold-start delivery (before native IPC registers), use `agent-messaging`'s guarded `send-wezterm.mjs` (or explicit `send-text` paste + separate `\r` + read-back):

   ```bash
   printf '%s' "You are the executor. Task: <complete brief or absolute task-file path>. Read any referenced task file fully before acting. Report material progress and final evidence to <planner identity>. Stay within the task boundaries." | \
     node "$MESSAGING_SKILL_DIR/scripts/send-wezterm.mjs" --pane "$executor_pane" --socket "$planner_socket" --expect claude -
   ```

7. Report the tab mapping to the user. [Coordination](references/coordination.md) covers task/decision/result files, messaging, and review.

## Coordinate

- Prefer built-in cross-session messaging (`SendMessage` / `send_message`) when it reaches the target. Otherwise delegate subsequent messages to the `agent-messaging` skill (`send-pane.mjs`, which routes natively first and only falls back to terminal input with explicit `--fallback-terminal`).
- Send ordinary decisions directly. Write a file when a decision changes acceptance/scope or must survive context loss, then send a short pointer instead of pasting the whole document.
- Review independently: read the diff, CI, upload read-back, and the executor's evidence. A result summary is not evidence.
- Keep one planner per executor and one executor per branch or uploaded revision. Do not silently respawn after a stall; report it and decide with the user.

## Boundaries

- Closing the tab ends that executor process. Do not press `Ctrl-C` in an executor tab unless you intend to interrupt its current action.
- The user may type in the tab. Treat their input as authoritative, reconcile it with the task file, and keep the planner as the coordinator.
- Do not use `screen` or `tmux` for executors: they hide the tab from the user and do not register for native peer routing.
- Executor profile selection (`claude-ds`, `agy`, model, effort) belongs to the host; this skill establishes visibility, coordination, and the per-executor permission default.
