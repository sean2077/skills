---
name: agent-messaging
description: "Send to an existing Claude Code, Codex CLI/Desktop or agy session locally or over SSH when native peer messaging cannot reach it. Use agent-executors to open a visible worker."
---

# Agent messaging

Prefer built-in messaging when it reaches the intended peer with the requested effect. Target a distinct session. Never send back to an inherited parent identity by mistake.

For a known local Claude or agy pane, use this entry alone. Run one call from the skill directory. The router resolves the target and checks identity. Use `--name` or `--session` instead of `--pane` as needed. Reserve `--list` and `--check` for discovery and diagnosis.

```bash
printf '%s' 'Tests passed.' | node scripts/send-pane.mjs --pane 12 -
node scripts/send-pane.mjs --pane 12 --delegate brief.md
```

For Codex set the receiver's `TARGET_THREAD_ID` and absolute `TARGET_CODEX_HOME`. Use `--auto` for live delivery with pre-submission queue fallback, or `--queue` for deferred delivery and Windows private-stdio Desktop.

```bash
node scripts/steer-codex.mjs --auto --delegate brief.md
```

- Omit `--delegate` for a notification. Delegation requests one Stop-hook reply and spills long local messages to a file. Share pointers only across a shared filesystem. Use `--keep-callback` for progress.
- Inspect the returned evidence before reporting completion. A submission, queue receipt or armed callback alone is insufficient. Add `--verify-pickup` only for required queue confirmation. Never retry or fall back after `unconfirmed`. Inspect the receiver first.

Use references only for advanced routes or problems. Terminal fallback needs an explicit choice and a confirmed pre-submission failure.

[Pane routing and terminal recovery](references/wezterm.md) · [Claude inbox](references/claude-code.md) · [agy](references/antigravity.md) · [Codex delivery](references/codex-steer.md) · [Queue](references/codex-queue.md) · [Interrupt](references/codex.md) · [SSH](references/ssh.md) · [Protocol evidence](references/sources.md)
