---
name: agent-messaging
description: "Message existing Claude Code, Codex CLI/Desktop or Google Antigravity (agy) sessions locally or over SSH when built-in messaging cannot reach the target. Covers CC inbox, Codex steer/queue/start/interrupt, agy native submission, pane routing and guarded WezTerm fallback; no SDK/cloud API."
---

# Agent messaging

Prefer your host's built-in messaging when verified for that target. Otherwise pick the narrowest route below; message text, replies, and workflow stay caller-owned.

For local WezTerm panes, start with [`send-pane.mjs`](references/wezterm.md#unified-pane-router) (`--list`, `--check`, `--pane`/`--name`/`--session`; opt-in `--fallback-terminal` only after a pre-submission failure). Token savers and callbacks: `--from-transcript`, `--auto-file-pointer` / `--file-pointer <path>`, `--arm-reply-self` / `--arm-reply-to <pane>`, and `--quiet`. When `agy` messages Codex Desktop, prefer `steer-codex.mjs --auto` (or `--queue` on Windows private-stdio Desktop) with `--arm-reply-self --auto-file-pointer --verify-pickup -q` — do not ask Codex to also run `send-pane.mjs` at turn end (`Stop` hook delivers automatically, and explicit replies auto-disarm matching callbacks).

| Receiver | Route | Effect | Reference |
|---|---|---|---|
| Local pane / WezTerm | `send-pane.mjs` / `send-wezterm.mjs` | In-process native routing via registry; guarded terminal fallback. | [WezTerm & routing](references/wezterm.md) |
| Claude Code | Native inbox socket / pipe | Submit to running CC process. | [Claude Code](references/claude-code.md) |
| Antigravity (`agy`) | `agentapi send-message` / `GetConversation` | 1-hop send; `--check` or `--require-idle` probes state. | [Antigravity](references/antigravity.md) |
| Codex (live / auto) | `steer-codex.mjs --auto` | Start idle or steer busy turn; queue fallback when live fails. | [Codex steer/auto](references/codex-steer.md) |
| Codex (defer / stop) | `codex queue` / `turn/interrupt` | Explicit queue or cancel active turn. | [Queue](references/codex-queue.md) · [App Server](references/codex.md) |
| Remote host (SSH) | Native route over `ssh -T` | Run chosen route on receiver's host. | [SSH](references/ssh.md) |

- Target a distinct live session/pane/thread, never your own or inherited parent identity; no SDK, Channel, cloud API, or Pairroom.
- Verify `unconfirmed` in the target before resending; never auto-retry, fall back after `unconfirmed`, or auto-resume unloaded sessions.
- Read only the chosen route (plus [SSH](references/ssh.md) cross-device). Run scripts without reading code unless editing; see [sources](references/sources.md) for protocol verification.
