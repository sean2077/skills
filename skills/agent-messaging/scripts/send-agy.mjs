import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import http from "node:http";
import https from "node:https";

const usage = [
  "Usage: node send-agy.mjs [UTF8_FILE|-]",
  "       node send-agy.mjs --check",
  "No argument: read MESSAGE. --check: query ConversationService/GetConversation without sending.",
  "Target: TARGET_AGY_LS_ADDRESS, TARGET_AGY_CSRF_TOKEN and TARGET_AGY_CONVERSATION_ID. Optional AGY_BIN: native agy executable.",
].join("\n");

const args = process.argv.slice(2);
if (args.length === 1 && args[0] === "--help") {
  console.log(usage);
  process.exit(0);
}

function fail(message) {
  console.error(JSON.stringify({ status: "not_sent", message }));
  process.exit(1);
}

const checkOnly = args[0] === "--check";
const [source, ...extra] = checkOnly ? args.slice(1) : args;
if (extra.length || (checkOnly && source !== undefined)) fail(usage);

const address = process.env.TARGET_AGY_LS_ADDRESS;
const token = process.env.TARGET_AGY_CSRF_TOKEN;
const conversation = process.env.TARGET_AGY_CONVERSATION_ID;
// Keep every field mandatory: native agy 1.5.14 exits 0 silently without
// sending when its address or token variable is absent.
if (!address || !token || !conversation) {
  fail("Require TARGET_AGY_LS_ADDRESS, TARGET_AGY_CSRF_TOKEN and TARGET_AGY_CONVERSATION_ID from the intended receiver");
}
if (conversation === process.env.ANTIGRAVITY_CONVERSATION_ID) {
  fail("Target is the sender's own conversation; use the receiver's identity");
}

function parseProbeTimeout(fallback) {
  const raw = process.env.AGY_PROBE_TIMEOUT_MS;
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

function probeConversation(lsAddress, csrfToken, conversationId, timeoutMs, abortSignal) {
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
  const secrets = [csrfToken, process.env.ANTIGRAVITY_CSRF_TOKEN].filter(Boolean);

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

if (checkOnly) {
  const probeController = new AbortController();
  const abortProbe = () => probeController.abort();
  process.once("SIGINT", abortProbe);
  process.once("SIGTERM", abortProbe);

  const probe = await probeConversation(
    address,
    token,
    conversation,
    parseProbeTimeout(3000),
    probeController.signal,
  );
  process.off("SIGINT", abortProbe);
  process.off("SIGTERM", abortProbe);

  if (!probe.ok) {
    console.error(JSON.stringify({
      status: "unreachable",
      runState: null,
      conversationId: conversation,
      title: null,
      summary: null,
      message: "Cannot reach Antigravity ConversationService/GetConversation",
    }));
    process.exit(1);
  }
  console.log(JSON.stringify({
    status: probe.status,
    runState: probe.runState,
    conversationId: probe.conversationId,
    title: probe.title,
    summary: probe.summary,
  }));
  process.exit(0);
}

const binary = process.env.AGY_BIN || (process.platform === "win32" ? "agy.exe" : "agy");
if (/\.(cmd|bat)$/i.test(binary)) {
  fail("Use a native AGY_BIN executable, not a shell wrapper");
}

let content = process.env.MESSAGE;
if (source !== undefined) {
  let bytes;
  try {
    bytes = readFileSync(source === "-" ? 0 : source);
  } catch {
    fail("Cannot read the message input");
  }
  try {
    content = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    fail("Cannot read the message input as UTF-8");
  }
}
if (content === undefined) fail("Supply a UTF-8 file, - for stdin, or MESSAGE");
if (content.includes("\0")) fail("Native agy message arguments cannot contain NUL");

// Optional pre-send state probe: enriches success output with runState when
// supported, and fails open to normal send if unavailable or unsupported.
const probeController = new AbortController();
let interruptedBeforeLaunch = false;
const onPreLaunchSignal = () => {
  interruptedBeforeLaunch = true;
  probeController.abort();
};
process.once("SIGINT", onPreLaunchSignal);
process.once("SIGTERM", onPreLaunchSignal);

const preProbe = await probeConversation(
  address,
  token,
  conversation,
  parseProbeTimeout(1000),
  probeController.signal,
);
process.off("SIGINT", onPreLaunchSignal);
process.off("SIGTERM", onPreLaunchSignal);
if (interruptedBeforeLaunch) {
  fail("Interrupted before launching native agy");
}
const probedRunState = preProbe.ok && typeof preProbe.runState === "string" ? preProbe.runState : null;

// Use the receiver's live server, not an inherited sender endpoint. A source
// step from another language server is not valid receiver-side attribution.
const env = {
  ...process.env,
  ANTIGRAVITY_LS_ADDRESS: address,
  ANTIGRAVITY_CSRF_TOKEN: token,
};
for (const name of ["ANTIGRAVITY_SOURCE_METADATA", "ANTIGRAVITY_CONVERSATION_ID",
  "ANTIGRAVITY_PROJECT_ID", "ANTIGRAVITY_TRAJECTORY_ID"]) delete env[name];
let child;
try {
  child = spawn(binary, ["agentapi", "send-message", "--", conversation, content], {
    env, stdio: "ignore", windowsHide: true, shell: false,
  });
} catch {
  fail("Cannot launch native agy; check AGY_BIN and message argument size");
}

let launched = false, finished = false, stopReason;
function stop(message) {
  if (finished || stopReason) return;
  stopReason = message;
  clearTimeout(timer);
  child.kill("SIGKILL");
}
const timer = setTimeout(() => stop("Native agy timed out; inspect the receiver before resending"), 10000);
process.on("SIGINT", () => stop("Native agy interrupted; inspect the receiver before resending"));
process.on("SIGTERM", () => stop("Native agy terminated; inspect the receiver before resending"));

function finish(status, message) {
  if (finished) return;
  finished = true;
  clearTimeout(timer);
  const payload = status === "submitted" && probedRunState
    ? { status, runState: probedRunState, message }
    : { status, message };
  const output = JSON.stringify(payload);
  if (status === "submitted") console.log(output);
  else console.error(output);
  process.exitCode = status === "submitted" ? 0 : status === "not_sent" ? 1 : 2;
}

child.once("spawn", () => { launched = true; });
child.once("error", () => finish(launched ? "unconfirmed" : "not_sent", launched
  ? "Native agy failed after launch; inspect the receiver before resending"
  : "Cannot launch native agy; check AGY_BIN and message argument size"));
child.once("exit", (code) => {
  if (stopReason) {
    finish("unconfirmed", stopReason);
  } else if (code === 0) {
    finish("submitted", "Native agy reported success; model consumption is not confirmed");
  } else {
    finish("unconfirmed", "Native agy did not report success; inspect the receiver before resending");
  }
});
