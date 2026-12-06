# Planner–executor coordination

## Choose the lightest medium

Default to a direct cross-session message. Write a file only when the content must survive a context loss, be re-read later, or be shared by more than two sessions.

- **Message directly:** one-line progress, a clarification, an approval or rejection, a parameter change, a short result such as "done, SMR 1643", or a question.
- **Write a file:** the task brief and boundaries, a decision that changes acceptance or scope, evidence that needs re-reading, a handoff, or content several executors share.

A useful check: if the other session lost its context or restarted, would this sentence still be needed? If not, say it in the message.

## Task brief

Write the task brief before spawning when the work is more than a one-shot exchange. It states the goal, confirmed facts, acceptance, boundaries, and where the executor should stop and report. Use an absolute path.

If a handoff directory helps, keep one per campaign and add files only as needed. `T<N>-TASK.md`, `T<N>-RESULT.md`, and `T<N>-DECISION-*.md` are a familiar layout, not a required one.

## Token-efficient coordination rules

Keep planner and executor context lean to avoid redundant token generation and polling turns:

- **Single-generation rule:** Never write a full final summary in your terminal output AND then regenerate/paste the same text into a peer message. Either relay your already-written response directly with `send-pane.mjs --from-transcript` or write the full report to a file (`RESULT.md`) and send a short `--file-pointer` / `--auto-file-pointer` message.
- **Inline message budget (<= 15 lines):** Keep direct inline peer messages to at most 15 lines (~2 KiB). Anything longer (detailed logs, diffs, multi-section reports) belongs in a file sent via `--file-pointer <path>` or `--auto-file-pointer`.
- **Zero-polling callbacks:** Arm a one-shot callback with `spawn-executor.mjs --reply-to-self` (or `send-pane.mjs --arm-reply-to <planner_pane>`) instead of spending planner turns polling `get-text` or `--check` while waiting for an executor to finish.
- **Compact tool output:** Pass `--quiet` / `-q` to `spawn-executor.mjs` and `send-pane.mjs` during routine orchestration so tool results add only one line to model context.

## Messaging

Keep tab lifecycle in `agent-executors` and delegate ongoing cross-session messaging to the host's built-in sender or `agent-messaging`:

- Prefer the host's built-in cross-session messaging (`SendMessage` in Claude Code, `send_message` in Antigravity) when it reaches the intended peer. Messages arrive between tool calls; they do not interrupt a running tool.
- Across harnesses (for example an `agy` planner messaging a Claude Code executor, or when built-in messaging cannot reach a session), use the `agent-messaging` skill's `send-pane.mjs`: it discovers live peers from the shared pane registry (`--list`), probes readiness (`--check`), routes via native IPC first (Claude Code inbox / Antigravity `agentapi`), and falls back to guarded WezTerm terminal input only when `--fallback-terminal` is passed after a pre-submission failure (never after `unconfirmed`).
- Cold-start first-task delivery before the executor registers in the pane registry can use `agent-messaging`'s `send-wezterm.mjs` (see [WezTerm tabs](wezterm-tabs.md#deliver-the-first-task)).
- Confirm receipt of the first message to a YOLO Claude executor. Claude Code can hold a non-YOLO planner's message for approval when no `crossSessionInbound` rule applies; resolve that specific prompt within existing authorization instead of treating send success as delivery. See [cross-session permission behavior](https://code.claude.com/docs/en/permission-modes#skip-all-checks-with-bypasspermissions-mode).
- Send one line per stage only when there is something to report; do not turn every action into a status message.
- Give the executor the planner's session name, pane ID, or conversation identity so it knows where to report back (or have it run `send-pane.mjs --list` / report through the user).

## Review

Read the actual diff, CI status, uploaded revision, and evidence; do not rely on the summary. Send a short approval or a precise correction directly. Write a decision file only when the correction changes acceptance, scope, or needs to be referenced later.

## Boundaries

- One planner per executor; one executor per branch or uploaded revision. Two writers on the same artifact produce duplicated or conflicting work.
- Do not let the executor merge, publish, or mutate devices beyond its brief; those are separate authorizations.
- If the executor stalls or the tab is closed, report the state to the user. Do not silently spawn a replacement over the same work.
- Keep the user's tab input authoritative. If the user changes direction in the tab, tell the executor and, only if the change is durable, update the brief.
