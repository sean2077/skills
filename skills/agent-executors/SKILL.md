---
name: agent-executors
description: "Use when this session plans and reviews while execution belongs in a separate, user-visible claude-ds (or optional agy) session; spawn and coordinate interactive WezTerm executor tabs, hand off task files, and delegate ongoing messaging. Not for invisible subagents, background jobs, or screen/tmux sessions."
---

# Agent executors

Use when this session (Claude Code, `agy`, or Codex) plans/reviews while execution runs in a user-visible WezTerm tab (`claude-ds` default, or optional `agy`). Never substitute subagents, background jobs, or `screen`/`tmux`.

- **Planner/reviewer** (this session): scope, write briefs, decide, verify independently. Do not implement or mutate devices.
- **Executor**: interactive WezTerm tab that reads the brief, implements, tests, and reports.

## Permission default

Default new Claude executors to **YOLO** (`--permission-mode yolo` → `--dangerously-skip-permissions`) without per-launch confirmation. Honor explicit narrower modes (`default`, `acceptEdits`, `plan`) per process without editing shared settings; YOLO never expands authorization or overrides host policies.

## Start an executor

Run `scripts/spawn-executor.mjs` (`SKILL_DIR` = this skill's directory). In one turn it resolves the planner window (no `/proc`), strips `NO_COLOR`/`CLAUDE*`/`ANTIGRAVITY_*`, spawns in the **same window** (auto-killing on mismatch or `Transcript saving is off`), titles the tab, waits locally for TUI readiness, arms a one-shot callback, and delivers the first task:

```bash
node "$SKILL_DIR/scripts/spawn-executor.mjs" \
  --cwd "$checkout" --title "T1 short-topic" --name "exec-t1" \
  --task-file "/abs/path/to/T1-TASK.md" --reply-to-self --result-file "/abs/path/to/T1-RESULT.md"
```

- Options: `--harness agy`, `--profile default|<path>`, `--effort <level>`, `--model <id>`, `--permission-mode <mode>`, `--task "<brief>"` or `-`, `--keep-shell`, `--quiet`.
- Report `pane_id`, `tab_id`, harness, and brief to the user. Manual steps, OS fallbacks, and startup-dialog recovery live in [WezTerm tabs](references/wezterm-tabs.md).

## Coordinate & boundaries

- Follow [Coordination](references/coordination.md) (single-generation, <=15-line inline messages, `--reply-to-self`, independent review from real diffs/CI).
- Use built-in peer messaging when it reaches the target; otherwise `agent-messaging`'s `send-pane.mjs` (`--from-transcript`, `--auto-file-pointer`, `--quiet`).
- Keep one planner per executor and one executor per branch/revision. Never silently respawn on stall, close tabs unexpectedly, or press `Ctrl-C` unintentionally; user tab input is authoritative.
