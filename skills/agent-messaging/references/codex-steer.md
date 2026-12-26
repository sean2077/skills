# Send to a Codex chat

**Send to Codex now when possible; fall back to queue only when the live route is unavailable and no message was submitted.** Use [`steer-codex.mjs --auto`](#send) for ordinary CLI and Desktop delivery: it steers the active turn or starts one when idle, and falls back to [queue once](#queue-fallback) if the live route is unavailable. Set the receiver's explicit `TARGET_CODEX_HOME` for local fallback even when using a custom live endpoint.

Use `--delegate` with `--auto` or `--queue` for a task. It requests one reply and enables automatic file pointers for a local receiver with no custom endpoint. Use explicit `--auto-file-pointer` only if the receiver can read the same paths. Check `callback_armed` separately. A failed callback setup after submission does not justify sending again. For notifications, skip callbacks and pickup checks.

Mode selection:
- `--auto`: default send-now with pre-submission queue fallback.
- `--queue`: skip the live socket/WebSocket probe and queue directly (avoids a wasted `codex app-server proxy` launch when targeting a Windows private-stdio Desktop with `TARGET_CODEX_HOME`, while keeping `--arm-reply-self`, `--auto-file-pointer`, `--verify-pickup`, and `-q`).
- `--auto --no-queue`: immediate live delivery only (fail instead of queueing).
- Omit `--auto`: guarded steer-only against the active turn.
- Explicit request to defer: use [native queue](codex-queue.md). Report `queued` as queued; a loaded idle CLI or Desktop chat may start it promptly, while a busy chat normally waits for the next turn. Point to [manual Desktop Steer](#desktop-message-stays-queued) if the item is visible there.
- Direct Codex CLI commands in Bash/Zsh: run `command codex` to bypass shell aliases injecting unsupported flags (the bundled script spawns its proxy executable directly).
- Same-machine Linux Desktop sends: prefer its configured [private Unix socket](#connect-desktop-and-the-sender-to-one-server) as `TARGET_CODEX_ENDPOINT`.
- Fresh task `send_message_to_thread` failure (`thread/resume` → `no rollout found`): if the receiver is already loaded on its daemon, `steer-codex.mjs --auto` can deliver the first message directly (see also [fresh Codex task queue](codex-queue.md#first-message-to-a-fresh-codex-task)).
- If the skill changes during a long-lived session, reread `SKILL.md` and this reference before sending again.

## Target

Require Node.js 22.4+ and export the intended receiver's exact `TARGET_THREAD_ID` UUID. Set the receiver's home for local delivery and add its endpoint if it uses a custom socket:

- `TARGET_CODEX_HOME`: the receiver's existing, absolute Codex home. Supplies the default `app-server-control/app-server-control.sock` and the local queue fallback destination.
- `TARGET_CODEX_ENDPOINT`: the receiver's existing `ws://`, `wss://` or `unix://ABSOLUTE_PATH` endpoint. Takes precedence for the live connection. A reachable endpoint can also accept a queue fallback for an unloaded chat.
- `TARGET_CODEX_SQLITE_HOME`: the receiver's existing, absolute SQLite home, when its process uses a separate `CODEX_SQLITE_HOME` environment override. If the receiver uses its config or the default store, omit this.

Use the server that owns the live turn. The sender refuses its own `CODEX_THREAD_ID`. Container, host, WSL and native Windows each have their own paths and sockets. For a receiver on another machine with no reachable endpoint, [run the sender on that machine over SSH](ssh.md) with the receiver's home.

The local socket route requires `codex app-server proxy --sock PATH`, verified in Codex 0.163.0. The sender starts the native proxy or queue command without a shell, bypassing aliases. On Windows it resolves `codex.exe`, the npm JS launcher, or the Desktop-bundled WindowsApps `codex.exe`. Set `CODEX_BIN` to a native executable or `.js`/`.mjs`/`.cjs` launcher when required. The proxy relays WebSocket bytes through a local bridge.

For authenticated direct `ws://` or `wss://` endpoints (such as `codex app-server --ws-auth capability-token`), supply `TARGET_CODEX_AUTH_TOKEN` or `TARGET_CODEX_AUTH_TOKEN_FILE` (read as UTF-8, trimmed). The sender transmits `Authorization: Bearer <token>` on the WebSocket upgrade (and forwards it via `--remote-auth-token-env` on `--remote` queue fallback) without echoing tokens or placing them in URLs or command arguments. See [raw App Server requests](codex.md) when needed.

## Desktop message stays queued

1. **Handle the existing message.** In the receiving Desktop chat, find it in the queue above the composer and use **Steer** if offered. This can apply the existing item to the current turn. During compaction, Desktop may have to wait. [Desktop queue controls](https://learn.chatgpt.com/docs/prompting#steering-and-queuing) · [Compaction behavior](https://learn.chatgpt.com/docs/changelog?date=2026-10-15)
2. **Check the route for the next message.** Desktop's **Settings → General → Follow-up behavior** controls its composer. The external `codex queue` command always adds a queued item. Use [the read-only check](#check-the-live-route) to diagnose whether the sender can reach the live chat. Check the existing queue or turn before resending the same text. [CLI queue command](https://learn.chatgpt.com/docs/developer-commands#codex-queue)
3. **For recurring sends.** A private stdio Desktop (always used by default on Windows Desktop, where `CODEX_APP_SERVER_USE_LOCAL_DAEMON` is ignored) falls back to [local queue](#queue-fallback) with the receiver's home; when confirmation matters, pass `--verify-pickup` to distinguish prompt consumption from busy, interrupted, or unloaded threads. For automatic live delivery into a busy turn, connect Desktop and the sender to the same reachable App Server via `CODEX_APP_SERVER_WS_URL`.

### Connect Desktop and the sender to one server

Linux Desktop 26.1120.50957 and an independent Claude Code session were tested over the same private Unix socket. If Desktop is already connected to that server, get the socket path from the receiver and go directly to the check. To change the Desktop transport, let active work finish and fully quit Desktop. Stop any old App Server serving the chat before starting its replacement with the receiver's normal Codex home. [Build evidence](sources.md#desktop)

~~~bash
# First terminal on the Desktop host. Leave the App Server running.
socket_dir="${XDG_RUNTIME_DIR:?Set the receiver runtime directory}/codex-desktop-steer"
mkdir -m 0700 -p -- "$socket_dir"
socket_path="$socket_dir/app.sock"
command codex app-server --listen "unix://$socket_path"

# Second terminal on the Desktop host
socket_path="${XDG_RUNTIME_DIR:?Set the receiver runtime directory}/codex-desktop-steer/app.sock"
CODEX_APP_SERVER_WS_URL="ws+unix://localhost${socket_path}:/rpc" chatgpt
~~~

Open the intended chat in that Desktop instance. Give the sender `TARGET_CODEX_ENDPOINT="unix://$socket_path"`, its exact `TARGET_THREAD_ID`, and the receiver's `TARGET_CODEX_HOME` for fallback. The Desktop URL includes `localhost` and `:/rpc` in the tested build. The sender uses the plain `unix://` path. Confirm that the socket is owned by the receiving user with mode `0600` and that its parent directory has mode `0700`. If the socket path is a symlink, verify the permissions on the resolved socket and its actual parent too. Processes running as the receiving user can still connect. [Read-only check](#check-the-live-route) · [App Server transport](https://learn.chatgpt.com/docs/app-server#protocol)

For repeated use, save the Desktop launch command and receiver endpoint. Start the App Server before Desktop and check the reopened chat. For cross-machine sends to this Unix socket, use SSH to run the sender on the Desktop host. An existing loopback TCP setup can use its verified `ws://127.0.0.1:PORT` endpoint with both clients; when the server enforces `--ws-auth capability-token`, pass `TARGET_CODEX_AUTH_TOKEN_FILE` to `steer-codex.mjs`. Direct TCP without WebSocket authentication makes the endpoint accessible to local processes that can reach the port. [SSH delivery](ssh.md) · [WebSocket authentication](https://learn.chatgpt.com/docs/app-server#protocol)

### Two-way `agy` ↔ Codex Desktop replies

When `agy` sends to Codex Desktop on the same machine, run:

```bash
# Shared App Server (or unknown transport): try live first, fall back to queue
node "$SKILL_DIR/scripts/steer-codex.mjs" --auto --arm-reply-self --auto-file-pointer --verify-pickup -q /path/to/message.txt
# Windows private-stdio Desktop (no TARGET_CODEX_ENDPOINT): skip live proxy launch
node "$SKILL_DIR/scripts/steer-codex.mjs" --queue --arm-reply-self --auto-file-pointer --verify-pickup -q /path/to/message.txt
```

- **Sender self-registration:** Whenever `steer-codex.mjs` runs inside an `agy` tool shell (`ANTIGRAVITY_CONVERSATION_ID`, `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`), it automatically refreshes the caller's live host PID and LS credentials in the private pane registry (`pane-registry.mjs register-self`) without leaking tokens into chat or command arguments.
- **Automatic reply callback (`--arm-reply-self`):** Arms `<registryRoot>/_callbacks/session__<TARGET_THREAD_ID>.json` right after delivery acknowledgement, binding `queue_id` + `queue_db` for local queued deliveries or `expected_turn_id` for live turns so Codex's `Stop` hook waits until the queued item is actually consumed instead of firing prematurely when an earlier in-progress turn finishes. When the Codex `Stop` hook actually dispatches a callback, it delivers synchronously within its hook timeout, appends a sanitized receipt to `_callbacks/dispatch-history.log` (and errors to `_callbacks/dispatch-errors.log`), and prints a strict `{"systemMessage":"..."}` notice in Codex; ordinary turns with no armed callback exit silently with zero side effects. **When `--arm-reply-self` is set, do NOT ask Codex in the message body to manually invoke `send-pane.mjs` at turn end**—letting Codex finish normally saves a full tool-call turn and prevents double replies. Optionally pass `--result-file <path>` for structured handoffs.
- **Explicit mid-turn reply & auto-disarm:** If Codex explicitly calls `send-pane.mjs --session <AGY_ID>` during its turn (or `agy` explicitly replies to Codex with `steer-codex.mjs`), the sender automatically disarms any matching caller callback under `_callbacks/` so the subsequent `Stop` hook will not send a duplicate reply (pass `--keep-callback` only for intermediate progress updates where you still want the final `Stop` summary). Note that a Codex thread running under a `read-only` or restricted sandbox may be blocked from reading the pane registry or connecting to loopback `ANTIGRAVITY_LS_ADDRESS`.

## Check the live route

With the receiver's target variables set, use the skill's installed directory as `SKILL_DIR`:

```bash
node "$SKILL_DIR/scripts/steer-codex.mjs" --check
```

`--check` ignores message input and reads the loaded thread's live state without sending. For an active thread it checks the newest turn ID. An idle thread can report idle before it has saved a first turn. Both results exit 0. `not_sent` reports a failed check. Use this check to diagnose the route. The server uses its live state when handling an automatic send.

When a failed check includes `reason`, use it to choose the next check.

| JSON `reason` | What to check |
|---|---|
| `control_socket_refused` | The selected local socket refused the connection. Even an existing socket file can lack a listening App Server. Verify the endpoint for the receiver's live launch. |
| `control_socket_missing` | The selected local socket path could not be resolved. Verify the receiver's native Codex home and socket path. |
| `control_proxy_failed` | The proxy exited before the handshake. Check the Codex launcher and intended endpoint. Socket availability remains unknown. |
| `websocket_unavailable` | The direct WebSocket could not be used. Verify the endpoint and its authentication requirements. |
| `thread_not_loaded` | This App Server is reachable and does not have the target thread loaded. Verify the exact thread ID and the server that holds it. |

Use the Desktop launch or its server logs to establish whether Desktop owns a private stdio server. Both a missing or refused endpoint and a thread missing from a reachable server leave that ownership open.

## Send

Pass an existing UTF-8 file directly:

```bash
node "$SKILL_DIR/scripts/steer-codex.mjs" --auto /path/to/message.txt
```

For stdin, use `-`:

```bash
printf '%s' 'Message text' | node "$SKILL_DIR/scripts/steer-codex.mjs" --auto -
```

Omit the file or `-` to read exported `MESSAGE`. A file or stdin takes precedence; text, including BOM and trailing newlines, is preserved and never echoed. Empty text is sent as given. Invalid UTF-8 in a file or stdin fails before connecting; use one of those when exact bytes matter, because the environment may already have replaced invalid bytes.

Optional delivery and coordination flags:

- `--file-pointer <path> [--summary "<1-line>"]`: send a compact pointer to an existing file instead of inlining its text.
- `--auto-file-pointer [--spill-bytes <N>] [--spill-dir <dir>]`: spill payloads larger than `--spill-bytes` (default `2048`) atomically (`0600`) to disk and deliver a compact pointer + summary, keeping large briefs out of `codex queue --message=` arguments and Windows' 32,767-char command-line cap.
- `--arm-reply-self` / `--arm-reply-to <pane_id> [--reply-socket <sock>] [--result-file <path>]`: arm a one-shot callback under `<registryRoot>/_callbacks/session__<TARGET_THREAD_ID>.json` for Codex's `Stop` hook after delivery acknowledgement (if writing the callback fails, delivery still exits 0 and reports `callback_armed: false` / `cb=failed`).
- `--keep-callback`: preserve caller-owned `_callbacks/` entries targeting `TARGET_THREAD_ID` instead of auto-disarming them after successful delivery.
- `--unlink-input`: after reading/delivering a positional regular input file, unlink that temporary file in `finally` (enables direct single-hop Stop-hook dispatch to Codex).
- `--verify-pickup[=SECS]`: after `--auto` queue fallback or `--queue`, poll local `queue_1.sqlite` (read-only, reusing one prepared statement) for up to `SECS` (default `12`, max `60`) to report whether Desktop consumed the item (`pickup: "consumed"`) or left it queued (`still_queued_busy`, `still_queued_interrupted`, `still_queued_unloaded_or_idle`, or `unverified`).
- `--quiet` / `-q`: emit one compact status line on success (e.g. `ok status=queued thread=... queue=... pickup=consumed cb=armed`, or `cb=failed cb_error="..."` if callback registration fails after delivery) instead of JSON to save caller context tokens.

When the thread is loaded, the sender makes one [`turn/start`](codex.md#start) request. The App Server chooses whether to start or steer when handling the request. Its acknowledgement identifies the receiving turn. Use `--auto --no-queue` when the caller requires live delivery.

To require an existing active turn, omit `--auto`. The sender checks the live thread status and newest turn without loading item bodies. Only that turn is eligible, even if older history is still marked in progress after a restart. The server rejects a stale or changed `expectedTurnId`. Each request waits at most 5 seconds within a 15-second total budget.

## Queue fallback

If a reachable App Server has not loaded the target, automatic mode calls `codex queue --remote` on that same endpoint. If the live endpoint is unavailable, it uses native `codex queue` from the confirmed receiver's `TARGET_CODEX_HOME` on that host. A private stdio session or an existing saved chat can receive queued input without a persistent daemon. The sender uses the exact UUID, omits `--resume`, and ignores the sender's storage environment override for the local fallback. It waits up to 10 seconds for the native queue acknowledgement. [Queue behavior](codex-queue.md)

Fallback is attempted only before a live message request is sent. An explicit RPC rejection or an uncertain acknowledgement ends the send. The queue command takes text as one argument, so native argument size limits apply and process inspection can expose the message while it runs. Use live-only mode for text that must stay out of process arguments.

## Result

| JSON `status` | Exit | Meaning |
|---|---|---|
| `accepted` | 0 | The App Server acknowledged live delivery into the returned turn. |
| `queued` | 0 | Native Codex acknowledged a queue item for the exact thread. `queueId` identifies the item and `reason` identifies the live-route failure. With `--verify-pickup`, `pickup` reports `consumed`, `still_queued_busy`, `still_queued_interrupted`, `still_queued_unloaded_or_idle`, or `unverified` (plus `pickup_hint` when still queued). |
| `not_sent` | 1 | Failed before attempting message submission. |
| `rejected` | 1 | The server explicitly rejected the input request. |
| `unconfirmed` | 2 | The sender attempted delivery or launched the queue command and could not confirm the outcome. |

Success goes to stdout and failures go to stderr. An acknowledgement confirms submission. For `unconfirmed`, inspect the target queue and history before deciding whether to resend.
