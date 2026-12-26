---
name: agent-executors
description: "Launch a visible Claude Code or agy executor in WezTerm on explicit request. Prefer native subagents for ordinary delegation. Use messaging for an existing session."
---

# Visible executors

Keep the requested tab visible. You own scope, decisions and independent review. Give the executor one checkout, revision, goal, write boundary and stopping point. Honor user input in the tab.

For an ordinary launch use this entry alone. From the installed skill directory, one call opens the tab in the planner’s window, verifies readiness, arms a one-shot reply and submits the task.

```bash
node scripts/spawn-executor.mjs --cwd "$checkout" --title "Retry check" --harness agy --task "Check the retry fix at $revision. Run focused tests, leave files unchanged and report the evidence."
```

- Default Claude uses local settings and YOLO within existing authority. Honor narrower modes with `--permission-mode`. Append a requested launch command after `--`, preserving its arguments.
- Use `-` for stdin or `--task-file <path>` for durable instructions. Add `--result-file <path>` for reusable evidence. Omit the task for an empty tab. Use `--no-reply` for one-way work.
- The launcher resolves the current pane and socket. Codex Desktop can anchor to a unique registered instance and window. Resolve ambiguity with `--planner-socket` and `--planner-pane`.
- Report pane and task state. `submitted` means terminal submission. `armed` needs a working receiver Stop hook. Inspect the result before claiming completion. Never retry an uncertain send or silently replace a stalled worker.

Only for custom profiles or launch failures, see [WezTerm recovery](references/wezterm-tabs.md). For multi-step handoffs see [coordination](references/coordination.md).
