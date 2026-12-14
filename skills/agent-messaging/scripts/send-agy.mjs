import { spawn } from "node:child_process";
import { existsSync, readFileSync, realpathSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const usage = [
  "Usage: node send-agy.mjs [--require-idle | --probe] [UTF8_FILE|-]",
  "       node send-agy.mjs --check",
  "No argument: read MESSAGE. --check: query ConversationService/GetConversation without sending.",
  "--require-idle: probe first and refuse running/cancelling targets with exit 1 (status: busy).",
  "--probe: optional pre-send GetConversation probe (enriches runState, fails open).",
  "Target: TARGET_AGY_LS_ADDRESS, TARGET_AGY_CSRF_TOKEN and TARGET_AGY_CONVERSATION_ID. Optional AGY_BIN: native agy executable.",
].join("\n");

export function parseAgyProbeTimeout(fallback, env = process.env) {
  const raw = env?.AGY_PROBE_TIMEOUT_MS;
  if (!raw) return fallback;
  const num = Number(raw);
  if (!Number.isFinite(num) || num < 50) return fallback;
  return Math.min(Math.floor(num), 10000);
}

function mapRunState(runState) {
  if (runState === "RUN_STATE_IDLE") return "idle";
  if (runState === "RUN_STATE_RUNNING") return "running";
  if (runState === "RUN_STATE_CANCELLING") return "cancelling";
  return "unknown";
}

function sanitizeDisplay(value, secrets) {
  if (typeof value !== "string") return null;
  let text = value.slice(0, 200);
  for (const secret of secrets) {
    if (secret && text.includes(secret)) {
      text = text.split(secret).join("[redacted]");
    }
  }
  return text;
}

export function probeAgyConversation({
  lsAddress,
  csrfToken,
  conversationId,
  timeoutMs = 3000,
  abortSignal = null,
  extraSecrets = [],
  env = process.env,
} = {}) {
  if (!lsAddress || !csrfToken || !conversationId) {
    return Promise.resolve({ ok: false });
  }
  let url;
  try {
    const raw = /^https?:\/\//i.test(lsAddress) ? lsAddress : `http://${lsAddress}`;
    const base = new URL(raw);
    if (!["http:", "https:"].includes(base.protocol) || base.username || base.password || !base.hostname) {
      return Promise.resolve({ ok: false });
    }
    url = new URL("/product.v1.ConversationService/GetConversation", base);
  } catch {
    return Promise.resolve({ ok: false });
  }

  const body = Buffer.from(JSON.stringify({ conversationId }), "utf8");
  const client = url.protocol === "https:" ? https : http;
  const secrets = [csrfToken, env?.ANTIGRAVITY_CSRF_TOKEN, ...extraSecrets].filter(Boolean);

  return new Promise(resolve => {
    let settled = false;
    const done = result => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (abortSignal) abortSignal.removeEventListener("abort", onAbort);
      resolve(result);
    };

    const req = client.request(
      {
        protocol: url.protocol,
        hostname: url.hostname,
        port: url.port || undefined,
        path: url.pathname,
        method: "POST",
        agent: false,
        headers: {
          "Content-Type": "application/json",
          "Connect-Protocol-Version": "1",
          "x-antigravity-csrf-token": csrfToken,
          "Content-Length": body.length,
          Connection: "close",
        },
      },
      res => {
        const chunks = [];
        let total = 0;
        let overflow = false;
        res.on("data", chunk => {
          total += chunk.length;
          if (total <= 262144) chunks.push(chunk);
          else overflow = true;
        });
        res.on("end", () => {
          if (overflow || !res.statusCode || res.statusCode < 200 || res.statusCode >= 300) {
            return done({ ok: false });
          }
          let data;
          try {
            data = JSON.parse(Buffer.concat(chunks).toString("utf8"));
          } catch {
            return done({ ok: false });
          }
          if (!data || typeof data !== "object" || Array.isArray(data)) {
            return done({ ok: false });
          }
          const conv =
            data.conversation && typeof data.conversation === "object" && !Array.isArray(data.conversation)
              ? data.conversation
              : data;
          const runState =
            typeof conv.state?.runState === "string"
              ? conv.state.runState
              : typeof conv.runState === "string"
                ? conv.runState
                : null;
          const title = sanitizeDisplay(
            typeof conv.annotations?.title === "string" ? conv.annotations.title : conv.title,
            secrets,
          );
          const summary = sanitizeDisplay(
            typeof conv.state?.summary === "string" ? conv.state.summary : conv.summary,
            secrets,
          );
          const resolvedId =
            typeof conv.id === "string" && conv.id ? conv.id : conversationId;
          done({
            ok: true,
            status: mapRunState(runState),
            runState,
            conversationId: resolvedId,
            title,
            summary,
          });
        });
        res.on("error", () => done({ ok: false }));
      },
    );

    const onAbort = () => {
      req.destroy();
      done({ ok: false, aborted: true });
    };
    if (abortSignal) {
      if (abortSignal.aborted) return onAbort();
      abortSignal.addEventListener("abort", onAbort, { once: true });
    }

    const timer = setTimeout(() => {
      req.destroy();
      done({ ok: false });
    }, timeoutMs);

    req.on("error", () => done({ ok: false }));
    req.end(body);
  });
}

function resolveAgyBinary(binary, env, platform) {
  if (binary) return binary;
  if (env?.AGY_BIN) return env.AGY_BIN;
  if (platform === "win32") {
    for (const dir of String(env?.PATH || "").split(path.delimiter).filter(Boolean)) {
      const cand = path.join(dir, "agy.exe");
      if (existsSync(cand)) return cand;
    }
    const localAppData = env?.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local");
    const defaultWin = path.join(localAppData, "agy", "bin", "agy.exe");
    if (existsSync(defaultWin)) return defaultWin;
    return "agy.exe";
  }
  return "agy";
}

export async function sendAgyMessage({
  lsAddress,
  csrfToken,
  conversationId,
  content,
  ownConversationId = undefined,
  binary = undefined,
  env = process.env,
  platform = process.platform,
  requireIdle = false,
  probe = false,
  probeTimeoutMs = undefined,
  timeoutMs = 10000,
  signalController = null,
  extraSecrets = [],
} = {}) {
  // Keep every field mandatory: native agy 1.5.14 exits 0 silently without
  // sending when its address or token variable is absent.
  if (!lsAddress || !csrfToken || !conversationId) {
    return {
      ok: false,
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Require TARGET_AGY_LS_ADDRESS, TARGET_AGY_CSRF_TOKEN and TARGET_AGY_CONVERSATION_ID from the intended receiver",
      },
    };
  }
  const ownId = ownConversationId !== undefined ? ownConversationId : env?.ANTIGRAVITY_CONVERSATION_ID;
  if (ownId && conversationId === ownId) {
    return {
      ok: false,
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Target is the sender's own conversation; use the receiver's identity",
      },
    };
  }

  const agyBin = resolveAgyBinary(binary, env, platform);
  if (/\.(cmd|bat)$/i.test(agyBin)) {
    return {
      ok: false,
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Use a native AGY_BIN executable, not a shell wrapper",
      },
    };
  }

  if (content === undefined || content === null) {
    return {
      ok: false,
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Supply a UTF-8 file, - for stdin, or MESSAGE",
      },
    };
  }
  const text = String(content);
  if (text.includes("\0")) {
    return {
      ok: false,
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Native agy message arguments cannot contain NUL",
      },
    };
  }

  // Skip GetConversation HTTP RTT on ordinary sends unless --require-idle or --probe is requested.
  let probedRunState = null;
  if (requireIdle || probe) {
    const probeController = new AbortController();
    const abortProbe = () => probeController.abort();
    if (signalController) {
      signalController.activeChild = {
        handle: probeController,
        kill: abortProbe,
        stop: abortProbe,
      };
      if (signalController.aborted) {
        return {
          ok: false,
          exitCode: 1,
          payload: {
            status: "not_sent",
            message: "Interrupted before launching native agy",
          },
        };
      }
    }

    const preProbe = await probeAgyConversation({
      lsAddress,
      csrfToken,
      conversationId,
      timeoutMs: probeTimeoutMs ?? parseAgyProbeTimeout(1000, env),
      abortSignal: probeController.signal,
      extraSecrets,
      env,
    });
    if (signalController && signalController.activeChild?.handle === probeController) {
      signalController.activeChild = null;
    }
    if (preProbe.aborted || signalController?.aborted) {
      return {
        ok: false,
        exitCode: 1,
        payload: {
          status: "not_sent",
          message: "Interrupted before launching native agy",
        },
      };
    }

    if (requireIdle) {
      if (!preProbe.ok) {
        return {
          ok: false,
          exitCode: 1,
          payload: {
            status: "unreachable",
            message: "Cannot verify idle state via Antigravity ConversationService/GetConversation",
          },
        };
      }
      if (preProbe.status === "running" || preProbe.status === "cancelling") {
        return {
          ok: false,
          exitCode: 1,
          payload: {
            status: "busy",
            reason: "busy",
            runState: preProbe.runState,
            message: "Target Antigravity conversation is busy; retry later or omit --require-idle",
          },
        };
      }
    }

    probedRunState = preProbe.ok && typeof preProbe.runState === "string" ? preProbe.runState : null;
  }

  if (signalController?.aborted) {
    return {
      ok: false,
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Interrupted before launching native agy",
      },
    };
  }

  // Use the receiver's live server, not an inherited sender endpoint. A source
  // step from another language server is not valid receiver-side attribution.
  const childEnv = {
    ...env,
    ANTIGRAVITY_LS_ADDRESS: lsAddress,
    ANTIGRAVITY_CSRF_TOKEN: csrfToken,
  };
  for (const name of [
    "ANTIGRAVITY_SOURCE_METADATA",
    "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_PROJECT_ID",
    "ANTIGRAVITY_TRAJECTORY_ID",
  ]) {
    delete childEnv[name];
  }

  return new Promise(resolve => {
    let child;
    try {
      child = spawn(agyBin, ["agentapi", "send-message", "--", conversationId, text], {
        env: childEnv,
        stdio: "ignore",
        windowsHide: true,
        shell: false,
      });
    } catch {
      resolve({
        ok: false,
        exitCode: 1,
        payload: {
          status: "not_sent",
          message: "Cannot launch native agy; check AGY_BIN and message argument size",
        },
      });
      return;
    }

    let launched = false;
    let finished = false;
    let stopReason = null;

    const finish = (status, message) => {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      if (signalController && signalController.activeChild?.handle === child) {
        signalController.activeChild = null;
      }
      const payload =
        status === "submitted" && probedRunState
          ? { status, runState: probedRunState, message }
          : { status, message };
      const exitCode = status === "submitted" ? 0 : status === "not_sent" ? 1 : 2;
      resolve({ ok: status === "submitted", exitCode, payload });
    };

    const stop = message => {
      if (finished || stopReason) return;
      stopReason = message;
      clearTimeout(timer);
      try {
        child.kill("SIGKILL");
      } catch {
        // Ignore already-exited child.
      }
    };

    if (signalController) {
      signalController.activeChild = {
        handle: child,
        kill: reason => stop(reason || "Native agy interrupted; inspect the receiver before resending"),
        stop: reason => stop(reason || "Native agy interrupted; inspect the receiver before resending"),
      };
      if (signalController.aborted) {
        stop("Native agy interrupted; inspect the receiver before resending");
      }
    }

    const boundedTimeout =
      typeof timeoutMs === "number" && Number.isFinite(timeoutMs) && timeoutMs > 0
        ? Math.floor(timeoutMs)
        : 10000;
    const timer = setTimeout(
      () => stop("Native agy timed out; inspect the receiver before resending"),
      boundedTimeout,
    );

    child.once("spawn", () => {
      launched = true;
    });
    child.once("error", () => {
      finish(
        launched ? "unconfirmed" : "not_sent",
        launched
          ? "Native agy failed after launch; inspect the receiver before resending"
          : "Cannot launch native agy; check AGY_BIN and message argument size",
      );
    });
    child.once("exit", code => {
      if (stopReason) {
        finish("unconfirmed", stopReason);
      } else if (code === 0) {
        finish("submitted", "Native agy reported success; model consumption is not confirmed");
      } else {
        finish("unconfirmed", "Native agy did not report success; inspect the receiver before resending");
      }
    });
  });
}

function parseArgs(argv) {
  let help = false;
  let checkOnly = false;
  let requireIdle = false;
  let probe = false;
  const positional = [];

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--") {
      positional.push(...argv.slice(i + 1));
      break;
    }
    if (arg === "--help" || arg === "-h") {
      help = true;
    } else if (arg === "--check") {
      checkOnly = true;
    } else if (arg === "--require-idle") {
      requireIdle = true;
    } else if (arg === "--probe") {
      probe = true;
    } else if (arg.startsWith("-") && arg !== "-") {
      return { error: `Unknown option: ${arg}` };
    } else {
      positional.push(arg);
    }
  }
  return { help, checkOnly, requireIdle, probe, positional };
}

function isMainModule() {
  if (!process.argv[1]) return false;
  try {
    return realpathSync(fileURLToPath(import.meta.url)) === realpathSync(process.argv[1]);
  } catch {
    return false;
  }
}

async function runCli() {
  const parsed = parseArgs(process.argv.slice(2));
  if (parsed.help) {
    console.log(usage);
    return { exitCode: 0, payload: null };
  }
  if (parsed.error) {
    return { exitCode: 1, payload: { status: "not_sent", message: parsed.error } };
  }
  if (
    parsed.positional.length > 1 ||
    (parsed.checkOnly && (parsed.positional.length > 0 || parsed.requireIdle || parsed.probe))
  ) {
    return { exitCode: 1, payload: { status: "not_sent", message: usage } };
  }

  const address = process.env.TARGET_AGY_LS_ADDRESS;
  const token = process.env.TARGET_AGY_CSRF_TOKEN;
  const conversation = process.env.TARGET_AGY_CONVERSATION_ID;
  if (!address || !token || !conversation) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Require TARGET_AGY_LS_ADDRESS, TARGET_AGY_CSRF_TOKEN and TARGET_AGY_CONVERSATION_ID from the intended receiver",
      },
    };
  }
  if (conversation === process.env.ANTIGRAVITY_CONVERSATION_ID) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Target is the sender's own conversation; use the receiver's identity",
      },
    };
  }

  if (parsed.checkOnly) {
    const probeController = new AbortController();
    const abortProbe = () => probeController.abort();
    process.once("SIGINT", abortProbe);
    process.once("SIGTERM", abortProbe);

    const probe = await probeAgyConversation({
      lsAddress: address,
      csrfToken: token,
      conversationId: conversation,
      timeoutMs: parseAgyProbeTimeout(3000, process.env),
      abortSignal: probeController.signal,
      env: process.env,
    });
    process.off("SIGINT", abortProbe);
    process.off("SIGTERM", abortProbe);

    if (!probe.ok) {
      return {
        exitCode: 1,
        payload: {
          status: "unreachable",
          runState: null,
          conversationId: conversation,
          title: null,
          summary: null,
          message: "Cannot reach Antigravity ConversationService/GetConversation",
        },
      };
    }
    return {
      exitCode: 0,
      payload: {
        status: probe.status,
        runState: probe.runState,
        conversationId: probe.conversationId,
        title: probe.title,
        summary: probe.summary,
      },
    };
  }

  let content = process.env.MESSAGE;
  const source = parsed.positional[0];
  if (source !== undefined) {
    let bytes;
    try {
      bytes = readFileSync(source === "-" ? 0 : source);
    } catch {
      return { exitCode: 1, payload: { status: "not_sent", message: "Cannot read the message input" } };
    }
    try {
      content = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch {
      return { exitCode: 1, payload: { status: "not_sent", message: "Cannot read the message input as UTF-8" } };
    }
  }
  if (content === undefined) {
    return {
      exitCode: 1,
      payload: { status: "not_sent", message: "Supply a UTF-8 file, - for stdin, or MESSAGE" },
    };
  }

  const signalController = { aborted: false, activeChild: null };
  const onSigint = () => {
    signalController.aborted = true;
    signalController.activeChild?.stop("Native agy interrupted; inspect the receiver before resending");
  };
  const onSigterm = () => {
    signalController.aborted = true;
    signalController.activeChild?.stop("Native agy terminated; inspect the receiver before resending");
  };
  process.on("SIGINT", onSigint);
  process.on("SIGTERM", onSigterm);

  try {
    const res = await sendAgyMessage({
      lsAddress: address,
      csrfToken: token,
      conversationId: conversation,
      content,
      ownConversationId: process.env.ANTIGRAVITY_CONVERSATION_ID,
      env: process.env,
      platform: process.platform,
      requireIdle: parsed.requireIdle,
      probe: parsed.probe,
      signalController,
    });
    return { exitCode: res.exitCode, payload: res.payload };
  } finally {
    process.off("SIGINT", onSigint);
    process.off("SIGTERM", onSigterm);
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
