import { spawn } from "node:child_process";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  listRegisteredPanes,
  resolvePaneTarget,
  sanitizePaneRecord,
} from "./pane-registry.mjs";

const LARGE_MESSAGE_BYTES = 2048;
const SCRIPT_CLAUDE = fileURLToPath(new URL("./send-claude.mjs", import.meta.url));
const SCRIPT_AGY = fileURLToPath(new URL("./send-agy.mjs", import.meta.url));
const SCRIPT_WEZTERM = fileURLToPath(new URL("./send-wezterm.mjs", import.meta.url));

const usage = [
  "Usage: node send-pane.mjs (--pane <id> | --name <session> | --session <id>) [--socket <sock>] [--check] [--fallback-terminal] [--allow-busy] [--inline-large] [UTF8_FILE|-]",
  "       node send-pane.mjs (--list | --peers) [--socket <sock>]",
  "Routes via native IPC first (Claude Code inbox / Antigravity agentapi).",
  "Falls back to guarded WezTerm terminal input ONLY when --fallback-terminal is set and native delivery failed before submission (never after unconfirmed).",
].join("\n");

function parseArgs(argv) {
  let pane = null;
  let name = null;
  let sessionId = null;
  let socket = null;
  let listMode = false;
  let checkOnly = false;
  let fallbackTerminal = false;
  let allowBusy = false;
  let inlineLarge = false;
  let help = false;
  const positional = [];

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--") {
      positional.push(...argv.slice(i + 1));
      break;
    }
    if (arg === "--help" || arg === "-h") {
      help = true;
    } else if (arg === "--list" || arg === "--peers") {
      listMode = true;
    } else if (arg === "--check") {
      checkOnly = true;
    } else if (arg === "--fallback-terminal") {
      fallbackTerminal = true;
    } else if (arg === "--allow-busy") {
      allowBusy = true;
    } else if (arg === "--inline-large") {
      inlineLarge = true;
    } else if (arg === "--pane") {
      if (i + 1 >= argv.length) return { error: "Missing value for --pane" };
      pane = argv[++i];
    } else if (arg.startsWith("--pane=")) {
      pane = arg.slice("--pane=".length);
    } else if (arg === "--name") {
      if (i + 1 >= argv.length) return { error: "Missing value for --name" };
      name = argv[++i];
    } else if (arg.startsWith("--name=")) {
      name = arg.slice("--name=".length);
    } else if (arg === "--session") {
      if (i + 1 >= argv.length) return { error: "Missing value for --session" };
      sessionId = argv[++i];
    } else if (arg.startsWith("--session=")) {
      sessionId = arg.slice("--session=".length);
    } else if (arg === "--socket") {
      if (i + 1 >= argv.length) return { error: "Missing value for --socket" };
      socket = argv[++i];
    } else if (arg.startsWith("--socket=")) {
      socket = arg.slice("--socket=".length);
    } else if (arg.startsWith("-") && arg !== "-") {
      return { error: `Unknown option: ${arg}` };
    } else {
      positional.push(arg);
    }
  }

  return {
    help,
    listMode,
    pane,
    name,
    sessionId,
    socket,
    checkOnly,
    fallbackTerminal,
    allowBusy,
    inlineLarge,
    positional,
  };
}

function readMessageBytes(source, env) {
  let content = env.MESSAGE;
  if (source !== undefined) {
    let bytes;
    try {
      bytes = readFileSync(source === "-" ? 0 : source);
    } catch {
      return { error: "Cannot read the message input" };
    }
    try {
      content = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch {
      return { error: "Cannot read the message input as UTF-8" };
    }
  }
  if (content === undefined) {
    return { error: "Supply a UTF-8 file, - for stdin, or MESSAGE" };
  }
  return { content, bytes: Buffer.from(content, "utf8") };
}

function scrubSecrets(text, secrets) {
  if (typeof text !== "string") return text;
  let clean = text;
  for (const secret of secrets) {
    if (secret && clean.includes(secret)) {
      clean = clean.split(secret).join("[redacted]");
    }
  }
  return clean;
}

function parseJsonSafe(text) {
  if (typeof text !== "string" || !text.trim()) return null;
  try {
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function advisoryFor(route, byteLength, inlineLarge) {
  if (inlineLarge || byteLength <= LARGE_MESSAGE_BYTES) return null;
  if (route !== "agy" && route !== "wezterm") return null;
  return "Message exceeds 2048 bytes; consider writing a file and sending a short file-pointer message (pass --inline-large to silence)";
}

function runChildScript(scriptPath, args, { env, stdin, timeoutMs = 15000, signalController }) {
  return new Promise(resolve => {
    let child;
    try {
      child = spawn(process.execPath, [scriptPath, ...args], {
        env,
        stdio: ["pipe", "pipe", "pipe"],
        windowsHide: true,
        shell: false,
      });
    } catch (error) {
      resolve({ launched: false, code: null, stdout: "", stderr: "", timedOut: false, interrupted: false, error });
      return;
    }

    let launched = false;
    let settled = false;
    let timedOut = false;
    let interrupted = false;
    let stdout = "";
    let stderr = "";

    const finish = result => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (signalController) signalController.activeChild = null;
      resolve(result);
    };

    const stopChild = reason => {
      if (settled) return;
      if (reason === "timeout") timedOut = true;
      else interrupted = true;
      try {
        child.kill(reason === "timeout" ? "SIGKILL" : "SIGTERM");
      } catch {
        // Ignore already-exited child.
      }
    };

    if (signalController) {
      signalController.activeChild = { stop: () => stopChild("signal") };
      if (signalController.aborted) stopChild("signal");
    }

    const timer = setTimeout(() => stopChild("timeout"), timeoutMs);

    child.stdout.setEncoding("utf8");
    child.stdout.on("data", chunk => {
      if (stdout.length < 65536) stdout += chunk.slice(0, 65536 - stdout.length);
    });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", chunk => {
      if (stderr.length < 65536) stderr += chunk.slice(0, 65536 - stderr.length);
    });
    child.stdin.on("error", () => {});

    child.once("spawn", () => {
      launched = true;
      if (stdin !== undefined) child.stdin.end(stdin);
      else child.stdin.end();
    });
    child.once("error", error => {
      finish({ launched, code: null, stdout, stderr, timedOut, interrupted, error });
    });
    child.once("close", code => {
      finish({ launched, code, stdout, stderr, timedOut, interrupted, error: null });
    });
  });
}

async function delegateWezterm({
  paneId,
  socket,
  expectHarness,
  checkOnly,
  allowBusy,
  messageBytes,
  inlineLarge,
  fallbackFrom,
  record,
  secrets,
  signalController,
}) {
  const args = ["--pane", String(paneId), "--socket", socket];
  if (expectHarness) args.push("--expect", expectHarness);
  if (checkOnly) args.push("--check");
  if (allowBusy) args.push("--allow-busy");
  if (!checkOnly) args.push("-");

  const childEnv = { ...process.env };
  delete childEnv.MESSAGE;

  const res = await runChildScript(SCRIPT_WEZTERM, args, {
    env: childEnv,
    stdin: checkOnly ? undefined : messageBytes,
    timeoutMs: 25000,
    signalController,
  });

  const parsed = parseJsonSafe(res.code === 0 ? res.stdout : res.stderr) ||
    parseJsonSafe(res.stdout) ||
    parseJsonSafe(res.stderr);
  const exitCode = res.code === 0 || res.code === 1 || res.code === 2
    ? res.code
    : res.launched ? 2 : 1;
  const fallbackStatus = exitCode === 0 ? (checkOnly ? "ready" : "submitted")
    : exitCode === 2 ? "unconfirmed" : "not_sent";

  const payload = {
    ...(parsed || { status: fallbackStatus }),
    route: "wezterm",
    ...(fallbackFrom ? { fallback_from: fallbackFrom } : {}),
    ...(record?.session_id ? { session_id: record.session_id } : {}),
    ...(record?.session_name ? { session_name: record.session_name } : {}),
  };
  if (typeof payload.message === "string") {
    payload.message = scrubSecrets(payload.message, secrets);
  }
  const advisory = !checkOnly && exitCode === 0
    ? advisoryFor("wezterm", messageBytes.length, inlineLarge)
    : null;
  if (advisory) payload.advisory = advisory;

  return { exitCode, payload };
}

async function runCli() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    console.log(usage);
    return { exitCode: 0, payload: null };
  }
  if (opts.error) {
    return { exitCode: 1, payload: { status: "not_sent", message: opts.error } };
  }

  if (opts.listMode) {
    if (
      opts.pane !== null ||
      opts.name !== null ||
      opts.sessionId !== null ||
      opts.checkOnly ||
      opts.fallbackTerminal ||
      opts.allowBusy ||
      opts.inlineLarge ||
      opts.positional.length > 0
    ) {
      return { exitCode: 1, payload: { status: "not_sent", message: usage } };
    }
    const panes = listRegisteredPanes({
      ...(opts.socket ? { socket: opts.socket } : {}),
      includeDead: false,
    }).map(rec => sanitizePaneRecord(rec));
    return { exitCode: 0, payload: panes };
  }

  const selectorCount = [opts.pane, opts.name, opts.sessionId].filter(v => v !== null).length;
  if (selectorCount !== 1) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Specify exactly one of --pane, --name, or --session (or use --list)",
      },
    };
  }
  if (opts.pane !== null && !/^\d+$/.test(opts.pane)) {
    return { exitCode: 1, payload: { status: "not_sent", message: "Require numeric --pane <id>" } };
  }
  if (opts.positional.length > 1 || (opts.checkOnly && opts.positional.length > 0)) {
    return { exitCode: 1, payload: { status: "not_sent", message: usage } };
  }

  let messageBytes = null;
  if (!opts.checkOnly) {
    const msg = readMessageBytes(opts.positional[0], process.env);
    if (msg.error) {
      return { exitCode: 1, payload: { status: "not_sent", message: msg.error } };
    }
    messageBytes = msg.bytes;
  }

  const signalController = { aborted: false, activeChild: null };
  const onSignal = () => {
    signalController.aborted = true;
    signalController.activeChild?.stop();
  };
  process.on("SIGINT", onSignal);
  process.on("SIGTERM", onSignal);

  const secrets = [
    process.env.CLAUDE_CODE_MESSAGING_TOKEN,
    process.env.ANTIGRAVITY_CSRF_TOKEN,
    process.env.TARGET_CC_TOKEN,
    process.env.TARGET_AGY_CSRF_TOKEN,
  ].filter(Boolean);

  try {
    const resolved = resolvePaneTarget({
      pane: opts.pane,
      name: opts.name,
      sessionId: opts.sessionId,
      socket: opts.socket,
    });

    if (!resolved.ok) {
      if (resolved.reason === "not_found" && opts.pane !== null && opts.fallbackTerminal) {
        const fallbackSocket =
          opts.socket || process.env.WEZTERM_UNIX_SOCKET || resolved.self?.wezterm_socket;
        if (!fallbackSocket) {
          return {
            exitCode: 1,
            payload: {
              status: "not_sent",
              reason: "not_found",
              message: "Pane not found in registry and no explicit WezTerm socket available for fallback",
            },
          };
        }
        return await delegateWezterm({
          paneId: opts.pane,
          socket: fallbackSocket,
          expectHarness: null,
          checkOnly: opts.checkOnly,
          allowBusy: opts.allowBusy,
          messageBytes,
          inlineLarge: opts.inlineLarge,
          fallbackFrom: null,
          record: null,
          secrets,
          signalController,
        });
      }

      return {
        exitCode: 1,
        payload: {
          status: "not_sent",
          reason: resolved.reason,
          ...(resolved.matches ? { matches: resolved.matches } : {}),
          message: resolved.message,
        },
      };
    }

    const { record } = resolved;
    const targetSocket = opts.socket || record.wezterm_socket;
    const canTerminalFallback = Boolean(opts.fallbackTerminal && targetSocket && record.pane_id !== null);
    if (record.native?.messaging_token) secrets.push(record.native.messaging_token);
    if (record.native?.csrf_token) secrets.push(record.native.csrf_token);

    // Route 1: Claude Code native inbox
    if (record.harness === "claude") {
      const ccSocket = record.native?.messaging_socket;
      const ccToken = record.native?.messaging_token;
      const hasCreds = Boolean(ccSocket) && (process.platform !== "win32" || Boolean(ccToken));

      if (opts.checkOnly) {
        const socketReady =
          hasCreds &&
          (process.platform === "win32" || ccSocket.startsWith("\0") || existsSync(ccSocket));
        if (socketReady) {
          return {
            exitCode: 0,
            payload: {
              status: "ready",
              route: "claude",
              harness: "claude",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              native_ready: true,
            },
          };
        }
        if (canTerminalFallback) {
          return await delegateWezterm({
            paneId: record.pane_id,
            socket: targetSocket,
            expectHarness: "claude",
            checkOnly: true,
            allowBusy: opts.allowBusy,
            messageBytes: null,
            inlineLarge: opts.inlineLarge,
            fallbackFrom: "claude",
            record,
            secrets,
            signalController,
          });
        }
        return {
          exitCode: 1,
          payload: {
            status: "not_sent",
            reason: "native_unavailable",
            route: "claude",
            harness: "claude",
            pane_id: record.pane_id,
            session_id: record.session_id,
            session_name: record.session_name,
            native_ready: false,
            message: "Target Claude Code native inbox is unavailable",
          },
        };
      }

      if (hasCreds) {
        const childEnv = { ...process.env, TARGET_CC_SOCKET: ccSocket };
        if (ccToken) childEnv.TARGET_CC_TOKEN = ccToken;
        else delete childEnv.TARGET_CC_TOKEN;
        delete childEnv.MESSAGE;

        const res = await runChildScript(SCRIPT_CLAUDE, ["-"], {
          env: childEnv,
          stdin: messageBytes,
          timeoutMs: 12000,
          signalController,
        });

        if (res.code === 0 && !res.timedOut && !res.interrupted) {
          return {
            exitCode: 0,
            payload: {
              status: "submitted",
              route: "claude",
              harness: "claude",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              message: "Submitted via native Claude Code inbox; receiver acceptance is not acknowledged",
            },
          };
        }

        if (res.timedOut || res.interrupted || res.code === 2) {
          return {
            exitCode: 2,
            payload: {
              status: "unconfirmed",
              route: "claude",
              harness: "claude",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              message: "Native Claude Code inbox submission was interrupted or timed out; inspect the receiver before resending",
            },
          };
        }

        if (canTerminalFallback) {
          return await delegateWezterm({
            paneId: record.pane_id,
            socket: targetSocket,
            expectHarness: "claude",
            checkOnly: false,
            allowBusy: opts.allowBusy,
            messageBytes,
            inlineLarge: opts.inlineLarge,
            fallbackFrom: "claude",
            record,
            secrets,
            signalController,
          });
        }

        return {
          exitCode: 1,
          payload: {
            status: "not_sent",
            route: "claude",
            harness: "claude",
            pane_id: record.pane_id,
            session_id: record.session_id,
            session_name: record.session_name,
            message: "Native Claude Code inbox submission failed; check the live receiver or pass --fallback-terminal",
          },
        };
      }

      if (canTerminalFallback) {
        return await delegateWezterm({
          paneId: record.pane_id,
          socket: targetSocket,
          expectHarness: "claude",
          checkOnly: false,
          allowBusy: opts.allowBusy,
          messageBytes,
          inlineLarge: opts.inlineLarge,
          fallbackFrom: "claude",
          record,
          secrets,
          signalController,
        });
      }

      return {
        exitCode: 1,
        payload: {
          status: "not_sent",
          reason: "native_unavailable",
          route: "claude",
          harness: "claude",
          pane_id: record.pane_id,
          session_id: record.session_id,
          session_name: record.session_name,
          message: "Target Claude Code pane lacks native inbox credentials; pass --fallback-terminal to use WezTerm fallback",
        },
      };
    }

    // Route 2: Antigravity (agy) native agentapi / GetConversation
    if (record.harness === "agy") {
      const lsAddress = record.native?.ls_address;
      const csrfToken = record.native?.csrf_token;
      const conversationId = record.native?.conversation_id || record.session_id;
      const hasCreds = Boolean(lsAddress && csrfToken && conversationId);

      if (hasCreds) {
        const childEnv = {
          ...process.env,
          TARGET_AGY_LS_ADDRESS: lsAddress,
          TARGET_AGY_CSRF_TOKEN: csrfToken,
          TARGET_AGY_CONVERSATION_ID: conversationId,
        };
        delete childEnv.MESSAGE;

        if (opts.checkOnly) {
          const res = await runChildScript(SCRIPT_AGY, ["--check"], {
            env: childEnv,
            timeoutMs: 10000,
            signalController,
          });
          const parsed = parseJsonSafe(res.code === 0 ? res.stdout : res.stderr);
          if (res.code === 0 && parsed) {
            return {
              exitCode: 0,
              payload: {
                ...parsed,
                route: "agy",
                harness: "agy",
                pane_id: record.pane_id,
                session_id: record.session_id,
                session_name: record.session_name,
                native_ready: true,
              },
            };
          }
          if (canTerminalFallback) {
            return await delegateWezterm({
              paneId: record.pane_id,
              socket: targetSocket,
              expectHarness: "agy",
              checkOnly: true,
              allowBusy: opts.allowBusy,
              messageBytes: null,
              inlineLarge: opts.inlineLarge,
              fallbackFrom: "agy",
              record,
              secrets,
              signalController,
            });
          }
          return {
            exitCode: 1,
            payload: {
              ...(parsed || {
                status: "unreachable",
                message: "Cannot reach target Antigravity language server",
              }),
              route: "agy",
              harness: "agy",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              native_ready: false,
            },
          };
        }

        const res = await runChildScript(SCRIPT_AGY, ["-"], {
          env: childEnv,
          stdin: messageBytes,
          timeoutMs: 15000,
          signalController,
        });
        const parsed = parseJsonSafe(res.code === 0 ? res.stdout : res.stderr);

        if (res.code === 0 && !res.timedOut && !res.interrupted) {
          const advisory = advisoryFor("agy", messageBytes.length, opts.inlineLarge);
          return {
            exitCode: 0,
            payload: {
              ...(parsed || { status: "submitted" }),
              route: "agy",
              harness: "agy",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              ...(advisory ? { advisory } : {}),
            },
          };
        }

        // CRITICAL: Never fall back after unconfirmed delivery!
        if (
          res.code === 2 ||
          parsed?.status === "unconfirmed" ||
          res.timedOut ||
          res.interrupted
        ) {
          return {
            exitCode: 2,
            payload: {
              status: "unconfirmed",
              route: "agy",
              harness: "agy",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              message: scrubSecrets(
                parsed?.message || "Native agy delivery is unconfirmed; inspect the receiver before resending",
                secrets,
              ),
            },
          };
        }

        if (res.code === 1 && parsed?.status === "not_sent" && canTerminalFallback) {
          return await delegateWezterm({
            paneId: record.pane_id,
            socket: targetSocket,
            expectHarness: "agy",
            checkOnly: false,
            allowBusy: opts.allowBusy,
            messageBytes,
            inlineLarge: opts.inlineLarge,
            fallbackFrom: "agy",
            record,
            secrets,
            signalController,
          });
        }

        return {
          exitCode: 1,
          payload: {
            status: "not_sent",
            route: "agy",
            harness: "agy",
            pane_id: record.pane_id,
            session_id: record.session_id,
            session_name: record.session_name,
            message: scrubSecrets(
              parsed?.message || "Native agy submission failed before launch",
              secrets,
            ),
          },
        };
      }

      if (canTerminalFallback) {
        return await delegateWezterm({
          paneId: record.pane_id,
          socket: targetSocket,
          expectHarness: "agy",
          checkOnly: opts.checkOnly,
          allowBusy: opts.allowBusy,
          messageBytes,
          inlineLarge: opts.inlineLarge,
          fallbackFrom: "agy",
          record,
          secrets,
          signalController,
        });
      }

      return {
        exitCode: 1,
        payload: {
          status: "not_sent",
          reason: "native_unavailable",
          route: "agy",
          harness: "agy",
          pane_id: record.pane_id,
          session_id: record.session_id,
          session_name: record.session_name,
          message: "Target agy pane lacks native credentials; pass --fallback-terminal to use WezTerm fallback",
        },
      };
    }

    // Route 3: Codex or other harness without native credentials in pane registry
    if (canTerminalFallback) {
      return await delegateWezterm({
        paneId: record.pane_id,
        socket: targetSocket,
        expectHarness: record.harness,
        checkOnly: opts.checkOnly,
        allowBusy: opts.allowBusy,
        messageBytes,
        inlineLarge: opts.inlineLarge,
        fallbackFrom: record.harness,
        record,
        secrets,
        signalController,
      });
    }

    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        reason: "native_unavailable",
        route: record.harness,
        harness: record.harness,
        pane_id: record.pane_id,
        session_id: record.session_id,
        session_name: record.session_name,
        message: "Use steer-codex.mjs for native Codex routing, or pass --fallback-terminal for WezTerm fallback",
      },
    };
  } finally {
    process.off("SIGINT", onSignal);
    process.off("SIGTERM", onSignal);
  }
}

function isMainModule() {
  if (!process.argv[1]) return false;
  try {
    return realpathSync(fileURLToPath(import.meta.url)) === realpathSync(process.argv[1]);
  } catch {
    return false;
  }
}

if (isMainModule()) {
  const { exitCode, payload } = await runCli();
  if (payload !== null) {
    const serialized = JSON.stringify(payload);
    if (exitCode === 0) console.log(serialized);
    else console.error(serialized);
  }
  process.exit(exitCode);
}
