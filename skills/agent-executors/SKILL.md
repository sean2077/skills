---
name: agent-executors
description: "Use ONLY when explicitly invoked (/agent-executors, $agent-executors) or when the user explicitly asks to open a WezTerm executor tab for Claude Code or agy, including via a local profile command. Default to native subagents otherwise. Once chosen, open a visible interactive tab."
---

# Agent executors

Spawn Claude Code (default) or `agy` in a separate, user-visible WezTerm tab while this session plans and reviews.

## When to use

- **Explicit user invocation only:** Activate only when the user explicitly invokes `/agent-executors` / `$agent-executors` or directly asks to open a WezTerm executor tab. Never auto-trigger on ordinary, multi-turn, or cross-harness tasks — default to native subagents unless the user explicitly asks for a visible executor tab.
- **Once explicitly chosen, do not downgrade:** Open a real interactive WezTerm tab — never silently substitute subagents, background jobs, or `screen`/`tmux`.
- **Host-side enforcement:** Codex blocks implicit matching via `agents/openai.yaml` (`policy.allow_implicit_invocation: false`); use `$agent-executors` to load it explicitly. For a directly installed Claude Code skill, use `/skills` (`user-only`) or `skillOverrides` (`"user-invocable-only"`). Claude Code plugin skills ignore `skillOverrides`; manage plugin availability via `/plugin`. Use a direct installation when per-skill host enforcement is required. Do not rely on the instruction-only boundary as a host gate.
- **Planner/reviewer** (this session): scope, write briefs, decide, verify independently. Do not implement or mutate devices.
- **Executor**: interactive WezTerm tab that reads the brief, implements, tests, and reports.

## Permission default

Default new Claude executors to **YOLO** (`--permission-mode yolo` → `--dangerously-skip-permissions`) without per-launch confirmation. Honor explicit narrower modes (`default`, `acceptEdits`, `plan`) per process without editing shared settings; YOLO never expands authorization or overrides host policies.

## Start an executor

Run `scripts/spawn-executor.mjs` (`SKILL_DIR` = this skill's directory). Always supply `--cwd` and `--title`. Derive a short tab title from the task when the user omits one. The launcher clears inherited session state, verifies the executor is in the planner's **same window**, waits for the TUI, and can arm a callback and deliver the first task.

```bash
node "$SKILL_DIR/scripts/spawn-executor.mjs" \
  --cwd "$checkout" --title "T1 short-topic" --name "exec-t1" \
  --task-file "/abs/path/to/T1-TASK.md" --reply-to-self --result-file "/abs/path/to/T1-RESULT.md"
```

- With no launch preference, use the command above. Claude uses its local configuration. For "open an executor with my `claude-work` command," append `-- claude-work` if it is an executable. For a profile name alone, resolve it from the user's local instructions or known manager. Ask for the launch command only if the mapping is still unclear. Keep the task text in `--task` or `--task-file`.
- When the user supplies a launch command directly, preserve its argument order and boundaries. Put launcher options before `--` (`--harness agy`, `--profile default|deepseek|<path>`, `--effort <level>`, `--model <id>`, `--permission-mode <mode>`, `--task "<brief>"` or `-`, `--keep-shell`, `--quiet`) so trailing launcher defaults do not override them. See [local launch commands](references/wezterm-tabs.md#local-launch-commands) for profile managers, aliases, and persistent defaults.
- Report `pane_id`, `tab_id`, harness, and brief to the user. Manual steps, OS fallbacks, and startup-dialog recovery live in [WezTerm tabs](references/wezterm-tabs.md).

## Coordinate & boundaries

- Follow [Coordination](references/coordination.md) (single-generation, <=15-line inline messages, `--reply-to-self`, independent review from real diffs/CI).
- Use built-in peer messaging when it reaches the target; otherwise `agent-messaging`'s `send-pane.mjs` (`--from-transcript`, `--auto-file-pointer`, `--quiet`).
- Keep one planner per executor and one executor per branch/revision. Never silently respawn on stall, close tabs unexpectedly, or press `Ctrl-C` unintentionally; user tab input is authoritative.
