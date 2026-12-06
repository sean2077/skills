---
name: agent-executors
description: "Use ONLY when explicitly invoked (/agent-executors, $agent-executors) or when the user explicitly asks to open a WezTerm claude-ds/agy executor tab. Do not auto-trigger; default to native subagents. Once explicitly chosen, never substitute subagents, background jobs, or screen/tmux."
---

# Agent executors

Spawn a separate, user-visible WezTerm tab (`claude-ds` default, or optional `agy`) while this session (Claude Code, `agy`, or Codex) plans and reviews.

## When to use

- **Explicit user invocation only:** Activate only when the user explicitly invokes `/agent-executors` / `$agent-executors` or directly asks to open a WezTerm executor tab. Never auto-trigger on ordinary, multi-turn, or cross-harness tasks — default to native subagents unless the user explicitly asks for a visible executor tab.
- **Once explicitly chosen, do not downgrade:** Open a real interactive WezTerm tab — never silently substitute subagents, background jobs, or `screen`/`tmux`.
- **Host-side enforcement:** Codex loads `agents/openai.yaml` (`policy.allow_implicit_invocation: false`) to block implicit matching. In Claude Code, use local `/skills` (`user-only`) or `skillOverrides` (`"user-invocable-only"`) rather than adding non-standard frontmatter.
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
