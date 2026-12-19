import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import {
  chmodSync,
  closeSync,
  existsSync,
  fstatSync,
  lstatSync,
  mkdirSync,
  openSync,
  readdirSync,
  readFileSync,
  readSync,
  renameSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import net from "node:net";
import os, { constants as osConstants } from "node:os";
import { delimiter, dirname, isAbsolute, join, resolve } from "node:path";

const DEFAULT_SPILL_BYTES = 2048;
const SUMMARY_MAX_LINES = 5;
const SUMMARY_MAX_CHARS = 400;
const DEFAULT_VERIFY_PICKUP_SECS = 12;

const usage = [
  "Usage: node steer-codex.mjs [OPTIONS] [UTF8_FILE|-]",
  "       node steer-codex.mjs --auto [--no-queue] [--verify-pickup[=SECS]] [OPTIONS] [UTF8_FILE|-]",
  "       node steer-codex.mjs --queue [--verify-pickup[=SECS]] [OPTIONS] [UTF8_FILE|-]",
  "       node steer-codex.mjs --check [--quiet|-q]",
  "No argument: read MESSAGE. --check: query the receiver's live turn without sending.",
  "--auto: send now when possible or queue once if the live route is unavailable.",
  "--queue: skip the live control-socket/WS probe and queue directly (fastest path for private-stdio Desktop).",
  "--no-queue: require live delivery without adding a queued message.",
  "--verify-pickup[=SECS]: after queue delivery, poll local Codex state up to SECS (default 12, max 60) to verify consumption.",
  "--file-pointer <path> [--summary <text>]: send a compact file pointer instead of inlining.",
  "--auto-file-pointer [--spill-bytes <N>] [--spill-dir <dir>]: spill large messages (>2048 B) to a private file and send a pointer.",
  "--arm-reply-self | --arm-reply-to <pane_id> [--reply-socket <sock>] [--result-file <path>]: arm a one-shot Stop-hook callback for TARGET_THREAD_ID.",
  "--keep-callback: do not auto-disarm caller callbacks targeting TARGET_THREAD_ID after delivery.",
  "--unlink-input: unlink the positional regular input file after attempting delivery.",
  "--quiet | -q: emit a compact single-line summary on success to minimize caller context tokens.",
  "Target: TARGET_THREAD_ID and TARGET_CODEX_ENDPOINT or TARGET_CODEX_HOME.",
  "For local queue fallback, set the receiver's absolute TARGET_CODEX_HOME.",
  "Add TARGET_CODEX_SQLITE_HOME when the receiver uses a CODEX_SQLITE_HOME override.",
  "Optional WS auth: TARGET_CODEX_AUTH_TOKEN or TARGET_CODEX_AUTH_TOKEN_FILE (sent as Authorization: Bearer header on ws:// or wss://).",
  "Optional Codex executable: CODEX_BIN (native executable or JS launcher). Requires Node.js 22.4+.",
].join("\n");

function parseArgs(argv) {
  let help = false;
  let checkOnly = false;
  let automatic = false;
  let directQueue = false;
  let liveOnly = false;
  let quiet = false;
  let verifyPickupSecs = null;
  let filePointer = null;
  let summary = null;
  let autoFilePointer = false;
  let spillBytes = DEFAULT_SPILL_BYTES;
  let spillDir = null;
  let armReplySelf = false;
  let armReplyTo = null;
  let replySocket = null;
  let resultFile = null;
  let keepCallback = false;
  let unlinkInput = false;
  const positional = [];

  const readOptValue = (arg, idx, flagName) => {
    if (arg.startsWith(`${flagName}=`)) {
      return { value: arg.slice(flagName.length + 1), nextIdx: idx };
    }
    if (idx + 1 >= argv.length) {
      return { error: `Missing value for ${flagName}` };
    }
    return { value: argv[idx + 1], nextIdx: idx + 1 };
  };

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
    } else if (arg === "--auto") {
      automatic = true;
    } else if (arg === "--queue") {
      directQueue = true;
    } else if (arg === "--no-queue") {
      liveOnly = true;
    } else if (arg === "--quiet" || arg === "-q") {
      quiet = true;
    } else if (arg === "--verify-pickup") {
      const next = argv[i + 1];
      if (next !== undefined && /^\d+(?:\.\d+)?$/.test(next)) {
        const parsed = Number(next);
        if (!Number.isFinite(parsed) || parsed <= 0 || parsed > 60) {
          return { error: "--verify-pickup seconds must be between 1 and 60" };
        }
        verifyPickupSecs = parsed;
        i += 1;
      } else {
        verifyPickupSecs = DEFAULT_VERIFY_PICKUP_SECS;
      }
    } else if (arg.startsWith("--verify-pickup=")) {
      const raw = arg.slice("--verify-pickup=".length);
      const parsed = Number(raw);
      if (!raw || !Number.isFinite(parsed) || parsed <= 0 || parsed > 60) {
        return { error: "--verify-pickup seconds must be between 1 and 60" };
      }
      verifyPickupSecs = parsed;
    } else if (arg === "--auto-file-pointer") {
      autoFilePointer = true;
    } else if (arg === "--arm-reply-self") {
      armReplySelf = true;
    } else if (arg === "--keep-callback") {
      keepCallback = true;
    } else if (arg === "--unlink-input") {
      unlinkInput = true;
    } else if (arg === "--file-pointer" || arg.startsWith("--file-pointer=")) {
      const r = readOptValue(arg, i, "--file-pointer");
      if (r.error) return { error: r.error };
      filePointer = r.value;
      i = r.nextIdx;
    } else if (arg === "--summary" || arg.startsWith("--summary=")) {
      const r = readOptValue(arg, i, "--summary");
      if (r.error) return { error: r.error };
      summary = r.value;
      i = r.nextIdx;
    } else if (arg === "--spill-bytes" || arg.startsWith("--spill-bytes=")) {
      const r = readOptValue(arg, i, "--spill-bytes");
      if (r.error) return { error: r.error };
      const parsed = Number(r.value);
      if (!Number.isInteger(parsed) || parsed <= 0) {
        return { error: "--spill-bytes must be a positive integer" };
      }
      spillBytes = parsed;
      i = r.nextIdx;
    } else if (arg === "--spill-dir" || arg.startsWith("--spill-dir=")) {
      const r = readOptValue(arg, i, "--spill-dir");
      if (r.error) return { error: r.error };
      spillDir = r.value;
      i = r.nextIdx;
    } else if (arg === "--arm-reply-to" || arg.startsWith("--arm-reply-to=")) {
      const r = readOptValue(arg, i, "--arm-reply-to");
      if (r.error) return { error: r.error };
      armReplyTo = r.value;
      i = r.nextIdx;
    } else if (arg === "--reply-socket" || arg.startsWith("--reply-socket=")) {
      const r = readOptValue(arg, i, "--reply-socket");
      if (r.error) return { error: r.error };
      replySocket = r.value;
      i = r.nextIdx;
    } else if (arg === "--result-file" || arg.startsWith("--result-file=")) {
      const r = readOptValue(arg, i, "--result-file");
      if (r.error) return { error: r.error };
      resultFile = r.value;
      i = r.nextIdx;
    } else if (arg.startsWith("-") && arg !== "-") {
      return { error: `Unknown option: ${arg}` };
    } else {
      positional.push(arg);
    }
  }

  return {
    help,
    checkOnly,
    automatic,
    directQueue,
    liveOnly,
    quiet,
    verifyPickupSecs,
    filePointer,
    summary,
    autoFilePointer,
    spillBytes,
    spillDir,
    armReplySelf,
    armReplyTo,
    replySocket,
    resultFile,
    keepCallback,
    unlinkInput,
    positional,
  };
}

const rawArgs = process.argv.slice(2);
if ((rawArgs[0] === "--help" || rawArgs[0] === "-h") && rawArgs.length === 1) {
  console.log(usage);
  process.exit(0);
}

let ws, bridge, proxy, pending, rejectOpen, fatal;
let closing = false, attemptedMethod, nextId = 0, cancelQueue, cancelPickup, unlinkInputPath = null;
const connections = new Set();
let deadline;
const threadUuid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

function abort(error) {
  if (closing || fatal) return;
  fatal = typeof error === "string" ? new Error(error) : error;
  rejectOpen?.(fatal);
  if (pending) {
    clearTimeout(pending.timer);
    pending.reject(fatal);
    pending = undefined;
  }
}

function timeout() {
  if (fatal) throw fatal;
  const remaining = deadline - Date.now();
  if (remaining <= 0) throw new Error("Operation timed out");
  return Math.min(5000, remaining);
}

function discoverWindowsBundledCodex() {
  const localAppData = process.env.LOCALAPPDATA;
  if (localAppData) {
    const userBin = join(localAppData, "Programs", "OpenAI", "Codex", "bin", "codex.exe");
    if (existsSync(userBin)) return userBin;
  }
  const programFiles = process.env.ProgramFiles || "C:\\Program Files";
  const winApps = join(programFiles, "WindowsApps");
  try {
    const entries = readdirSync(winApps)
      .filter(name => /^OpenAI\.Codex_/i.test(name))
      .sort()
      .reverse();
    for (const entry of entries) {
      const candidate = join(winApps, entry, "app", "resources", "codex.exe");
      if (existsSync(candidate)) return candidate;
    }
  } catch {
    // WindowsApps may not be listable in restricted environments.
  }
  return null;
}

// Windows npm installs expose only a .cmd shim; run its JS launcher without a shell.
function codexBinary() {
  if (process.env.CODEX_BIN) return process.env.CODEX_BIN;
  if (process.platform !== "win32") return "codex";
  for (const dir of (process.env.PATH || "").split(delimiter).filter(Boolean)) {
    if (existsSync(join(dir, "codex.exe"))) return join(dir, "codex.exe");
    const launcher = join(dir, "node_modules", "@openai", "codex", "bin", "codex.js");
    if (existsSync(join(dir, "codex.cmd")) && existsSync(launcher)) return launcher;
  }
  return discoverWindowsBundledCodex() || "codex";
}

function spawnCodex(args, options) {
  const binary = codexBinary();
  if (/\.(cmd|bat)$/i.test(binary)) throw new Error("Use a native CODEX_BIN executable or JS launcher, not a shell wrapper");
  const jsLauncher = /\.[cm]?js$/i.test(binary);
  const executable = jsLauncher || /[/\\]/.test(binary) ? resolve(binary) : binary;
  return jsLauncher
    ? spawn(process.execPath, [executable, ...args], options)
    : spawn(executable, args, options);
}

class RouteError extends Error {
  constructor(reason, message) {
    super(message);
    this.reason = reason;
  }
}

function proxyConnectError(stderr) {
  const detail = /^Error: failed to connect to socket at [^\r\n]+\r?\n\s*Caused by:\r?\n[^\r\n]*\(os error (\d+)\)\s*$/.exec(stderr);
  const code = Number(detail?.[1]);
  if (code === osConstants.errno.ENOENT) {
    return new RouteError("control_socket_missing", "Codex control socket path is missing; verify the receiver's endpoint or Codex home");
  }
  if (code === osConstants.errno.ECONNREFUSED || (process.platform === "win32" && code === 10061)) {
    return new RouteError("control_socket_refused", "Codex control socket refused the connection; check the receiver's live App Server endpoint");
  }
  return new RouteError("control_proxy_failed", "Codex proxy closed before connecting; check the intended live endpoint and CODEX_BIN");
}

// Classify known queue failures without ever echoing raw stderr or message text.
function classifyQueueFailure(stderr) {
  const low = String(stderr || "").toLowerCase();
  if (/\barchived\b/.test(low)) return "target thread is archived";
  if (/\bephemeral\b/.test(low)) return "target thread is ephemeral";
  if (/\bnot found\b|no rollout found|unknown thread/.test(low)) return "target thread was not found in receiver store";
  if (/\blocked\b|\bbusy\b|database is locked/.test(low)) return "receiver SQLite queue database was locked";
  if (/\bunauthorized\b|\bforbidden\b|\b401\b|\b403\b/.test(low)) return "remote endpoint rejected authentication";
  return "";
}

function resolveWsAuthToken() {
  const direct = process.env.TARGET_CODEX_AUTH_TOKEN;
  const tokenFile = process.env.TARGET_CODEX_AUTH_TOKEN_FILE;
  if (direct && tokenFile) {
    throw new Error("Supply at most one of TARGET_CODEX_AUTH_TOKEN or TARGET_CODEX_AUTH_TOKEN_FILE");
  }
  let token = null;
  if (direct) {
    token = direct.trim();
  } else if (tokenFile) {
    let raw;
    try {
      raw = readFileSync(tokenFile, "utf8");
    } catch {
      throw new Error("Cannot read TARGET_CODEX_AUTH_TOKEN_FILE");
    }
    token = raw.trim();
  }
  if (token === null) return null;
  if (!token || /[\r\n\0]/.test(token)) {
    throw new Error("Invalid TARGET_CODEX_AUTH_TOKEN value");
  }
  return token;
}

// The native proxy forwards WebSocket bytes, not JSON lines. Keep its temporary
// loopback bridge private to one connection carrying this unguessable path.
async function proxyEndpoint(path) {
  const secretPath = "/" + randomBytes(24).toString("hex");
  bridge = net.createServer(connection => {
    connections.add(connection);
    connection.once("close", () => connections.delete(connection));
    connection.on("error", () => connection.destroy());
    connection.setTimeout(5000, () => connection.destroy());
    let header = Buffer.alloc(0);
    function handshake(chunk) {
      header = Buffer.concat([header, chunk]);
      if (header.length > 16384) return connection.destroy();
      if (!header.includes("\r\n\r\n")) return;
      if (!header.toString("latin1").startsWith(`GET ${secretPath} HTTP/1.1\r\n`) || proxy) {
        return connection.destroy();
      }
      connection.off("data", handshake);
      connection.setTimeout(0);
      bridge.close();
      for (const other of connections) if (other !== connection) other.destroy();
      try {
        proxy = spawnCodex(["app-server", "proxy", "--sock", path], { stdio: "pipe" });
      } catch {
        // Windows can reject some launchers synchronously (EINVAL/EFTYPE).
        abort("Cannot launch Codex proxy; check CODEX_BIN");
        return connection.destroy();
      }
      proxy.on("error", () => abort("Cannot launch Codex proxy; check CODEX_BIN"));
      let stderr = "", forwardedOutput = false;
      proxy.stderr.on("data", chunk => {
        if (stderr.length < 4096) stderr += chunk.subarray(0, 4096 - stderr.length).toString();
      });
      proxy.stdout.once("data", () => { forwardedOutput = true; });
      // Wait for stderr before closing the bridge, so the WebSocket error
      // cannot hide a known socket failure during the handshake.
      proxy.on("close", () => {
        if (!forwardedOutput) abort(proxyConnectError(stderr));
        connection.end();
      });
      proxy.stdin.on("error", error => {
        if (error.code !== "EPIPE" && error.code !== "ERR_STREAM_DESTROYED") abort("Codex proxy write failed");
      });
      proxy.stdout.on("error", () => abort("Codex proxy read failed"));
      proxy.stdin.write(header);
      connection.pipe(proxy.stdin);
      proxy.stdout.pipe(connection, { end: false });
    }
    connection.on("data", handshake);
  });
  await new Promise((resolve, reject) => {
    bridge.on("error", () => {
      reject(new Error("Cannot open the local Codex proxy bridge"));
      abort("Local Codex proxy bridge failed");
    });
    bridge.listen(0, "127.0.0.1", resolve);
  });
  return `ws://127.0.0.1:${bridge.address().port}${secretPath}`;
}

class RpcError extends Error {
  constructor(method, code) {
    super(`${method} rejected (RPC ${code})`);
    this.method = method;
  }
}

async function connect(endpoint, viaProxy, authToken) {
  try {
    ws = !viaProxy && authToken
      ? new WebSocket(endpoint, { headers: { Authorization: `Bearer ${authToken}` } })
      : new WebSocket(endpoint);
  } catch {
    throw new Error("Cannot open the supplied WebSocket endpoint");
  }
  const reason = viaProxy ? "control_proxy_failed" : "websocket_unavailable";
  ws.addEventListener("error", () => abort(new RouteError(reason, viaProxy
    ? "Codex proxy connection failed; check the intended live endpoint and CODEX_BIN"
    : "WebSocket connection failed")));
  ws.addEventListener("close", () => abort(new RouteError(reason, "WebSocket connection closed")));
  ws.addEventListener("message", event => {
    try {
      const reply = JSON.parse(event.data);
      if (!reply || typeof reply !== "object" || Array.isArray(reply)) throw new Error();
      // Notifications and server requests are not acknowledgements or approvals.
      if ("method" in reply || !pending || reply.id !== pending.id) return;
      const hasError = Object.hasOwn(reply, "error");
      if (hasError === Object.hasOwn(reply, "result")) throw new Error();
      if (hasError && (!reply.error || !Number.isInteger(reply.error.code) || typeof reply.error.message !== "string")) throw new Error();
      const call = pending;
      pending = undefined;
      clearTimeout(call.timer);
      if (hasError) call.reject(new RpcError(call.method, reply.error.code));
      else call.resolve(reply.result);
    } catch { abort("Invalid JSON-RPC response"); }
  });
  let timer;
  try {
    await new Promise((resolve, reject) => {
      rejectOpen = reject;
      timer = setTimeout(() => abort(new RouteError(reason, "WebSocket connection timed out")), timeout());
      ws.addEventListener("open", resolve, { once: true });
    });
  } finally {
    clearTimeout(timer);
    rejectOpen = undefined;
  }
}

function request(method, params) {
  const wait = timeout();
  return new Promise((resolve, reject) => {
    const id = ++nextId;
    pending = { id, method, resolve, reject, timer: setTimeout(() => abort(`${method} timed out`), wait) };
    // A closing socket silently drops frames. This request never left the client.
    if (ws.readyState !== WebSocket.OPEN) {
      abort(new RouteError("websocket_unavailable", "WebSocket connection closed"));
      return;
    }
    try {
      if (method === "turn/steer" || method === "turn/start") attemptedMethod = method;
      ws.send(JSON.stringify({ id, method, params }));
    } catch { abort("WebSocket send failed"); }
  });
}

async function connectToLoadedThread(threadId, endpoint, localPath, authToken) {
  deadline = Date.now() + 15000;
  await connect(
    localPath === undefined ? endpoint : await proxyEndpoint(localPath),
    localPath !== undefined,
    authToken,
  );
  await request("initialize", { clientInfo: { name: "agent-messaging", version: "0.1.0" } });
  ws.send(JSON.stringify({ method: "initialized", params: {} }));
  const cursors = new Set();
  let cursor;
  for (;;) {
    const page = await request("thread/loaded/list", { limit: 50, ...(cursor ? { cursor } : {}) });
    if (!Array.isArray(page?.data) || !page.data.every(id => typeof id === "string")) throw new Error("Invalid loaded-thread list");
    if (page.data.includes(threadId)) break;
    if (page.nextCursor === null || page.nextCursor === undefined) {
      throw new RouteError("thread_not_loaded", "Target thread is not loaded on this server; verify the thread ID and the server that owns it");
    }
    cursor = page.nextCursor;
    if (typeof cursor !== "string" || !cursor || cursors.has(cursor)) throw new Error("Invalid or repeated loaded-thread cursor");
    cursors.add(cursor);
  }
}

function closeLiveConnection() {
  if (closing) return;
  closing = true;
  bridge?.close();
  for (const connection of connections) connection.destroy();
  proxy?.stdin.destroy();
  proxy?.stdout.destroy();
  proxy?.stderr.destroy();
  proxy?.kill();
  ws?.close();
}

function isLocalDirectory(path) {
  return path && isAbsolute(path) && !/[\r\n\0]/.test(path) &&
    statSync(path, { throwIfNoEntry: false })?.isDirectory();
}

function buildCompactSummary(text) {
  const lines = String(text || "")
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(line => line.length > 0)
    .slice(0, SUMMARY_MAX_LINES);
  let joined = lines.join("\n");
  if (joined.length > SUMMARY_MAX_CHARS) {
    joined = joined.slice(0, SUMMARY_MAX_CHARS - 3).trimEnd() + "...";
  }
  return joined;
}

function pruneSpillDir(dir, maxAgeMs = 24 * 60 * 60 * 1000, maxScan = 64) {
  let names;
  try { names = readdirSync(dir); } catch { return; }
  const cutoff = Date.now() - maxAgeMs;
  const limit = Math.min(names.length, maxScan);
  for (let i = 0; i < limit; i += 1) {
    const name = names[i];
    if (!name.startsWith("msg-") || !name.endsWith(".md")) continue;
    const full = join(dir, name);
    try {
      const st = lstatSync(full);
      if (st.isFile() && st.mtimeMs < cutoff) unlinkSync(full);
    } catch {}
  }
}

function writeSpillFileAtomic(dir, content) {
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const filename = `msg-${Date.now()}-${randomBytes(4).toString("hex")}.md`;
  const targetPath = resolve(dir, filename);
  const tmpPath = resolve(dir, `.tmp.${process.pid}.${randomBytes(6).toString("hex")}`);
  try {
    writeFileSync(tmpPath, content, { encoding: "utf8", mode: 0o600, flag: "wx" });
    if (process.platform !== "win32") {
      try { chmodSync(tmpPath, 0o600); } catch {}
    }
    renameSync(tmpPath, targetPath);
    pruneSpillDir(dir);
    return targetPath;
  } catch (error) {
    try { unlinkSync(tmpPath); } catch {}
    throw error;
  }
}

function buildFilePointerMessage(filePath, summary) {
  const absPath = resolve(filePath);
  const st = statSync(absPath, { throwIfNoEntry: false });
  if (!st) throw new Error(`File pointer target does not exist: ${absPath}`);
  if (!st.isFile()) throw new Error(`File pointer target is not a regular file: ${absPath}`);
  const cleanSummary = typeof summary === "string" && summary.trim() ? summary.trim() : null;
  return cleanSummary
    ? `[File pointer (${st.size} bytes): ${absPath}]\nSummary: ${cleanSummary}`
    : `[File pointer (${st.size} bytes): ${absPath}]\nRead this file directly.`;
}

function queueFallback(reason, threadId, text, endpoint, home, authToken) {
  if (!threadUuid.test(threadId)) {
    throw new RouteError(reason, "Queue fallback requires the receiver's exact thread UUID");
  }
  if (text.includes("\0")) {
    throw new RouteError(reason, "Native Codex queue cannot take NUL bytes in its message argument");
  }

  // Queue through the reachable receiver even if it has not loaded the chat.
  // If the connection failed or --queue targets a local home, queue locally.
  const remote =
    reason === "thread_not_loaded" ||
    (reason === "direct_queue" && !home && Boolean(endpoint) && !endpoint.startsWith("unix://"));
  const args = ["queue", "--thread", threadId, `--message=${text}`];
  const env = { ...process.env };
  if (remote) {
    args.push("--remote", endpoint);
    if (authToken) {
      env.AGENT_MESSAGING_REMOTE_AUTH_TOKEN = authToken;
      args.push("--remote-auth-token-env", "AGENT_MESSAGING_REMOTE_AUTH_TOKEN");
    }
  } else {
    if (!isLocalDirectory(home)) {
      throw new RouteError(reason, "Live endpoint unavailable. Supply the receiver's existing absolute TARGET_CODEX_HOME to queue locally");
    }
    for (const key of Object.keys(env)) {
      const name = process.platform === "win32" ? key.toUpperCase() : key;
      if (name === "CODEX_HOME" || name === "CODEX_SQLITE_HOME") delete env[key];
    }
    env.CODEX_HOME = home;
    const sqliteHome = process.env.TARGET_CODEX_SQLITE_HOME;
    if (sqliteHome) {
      if (!isLocalDirectory(sqliteHome)) throw new RouteError(reason, "Set TARGET_CODEX_SQLITE_HOME to the receiver's existing absolute SQLite home");
      env.CODEX_SQLITE_HOME = sqliteHome;
    }
  }
  closeLiveConnection();

  return new Promise((resolvePromise, reject) => {
    let child;
    const launchError = error => error.code === "E2BIG"
      ? "Message exceeded the native queue argument limit"
      : "Cannot launch native Codex queue. Check CODEX_BIN";
    try {
      // A trusted sender project could otherwise override the receiver's SQLite home.
      child = spawnCodex(args, { env, cwd: remote ? undefined : home, stdio: ["ignore", "pipe", "pipe"] });
    } catch (error) {
      reject(new RouteError(reason, launchError(error)));
      return;
    }
    if (child.pid !== undefined) attemptedMethod = "codex queue";

    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => cancelQueue("Native Codex queue timed out"), 10000);
    function finish(error, queueId) {
      if (!cancelQueue) return;
      clearTimeout(timer);
      cancelQueue = undefined;
      if (error) reject(new RouteError(reason, error));
      else resolvePromise({ status: "queued", threadId, queueId, reason });
    }
    cancelQueue = message => {
      child.kill();
      child.stdout.destroy();
      child.stderr.destroy();
      finish(message);
    };
    child.once("error", error => finish(launchError(error)));
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", chunk => { stdout = (stdout + chunk).slice(-4096); });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", chunk => {
      if (stderr.length < 4096) stderr += chunk.slice(0, 4096 - stderr.length);
    });
    child.once("close", code => {
      const match = /^Queued message ([0-9a-f-]+) for thread ([0-9a-f-]+)\.$/im.exec(stdout);
      if (code === 0 && match && threadUuid.test(match[1]) &&
          match[2].toLowerCase() === threadId.toLowerCase()) {
        finish(undefined, match[1]);
      } else {
        const detail = Number.isInteger(code) && code !== 0 ? ` (exit ${code})` : "";
        const classified = classifyQueueFailure(stderr);
        const suffix = classified ? `: ${classified}` : "";
        finish(`Native Codex queue did not confirm the message${detail}${suffix}`);
      }
    });
  });
}

function findSqliteFile(baseDir, filename) {
  if (!isLocalDirectory(baseDir)) return null;
  for (const candidate of [join(baseDir, filename), join(baseDir, "sqlite", filename)]) {
    if (statSync(candidate, { throwIfNoEntry: false })?.isFile()) return candidate;
  }
  return null;
}

function stripWinExtendedPrefix(filePath) {
  if (typeof filePath !== "string") return "";
  return filePath.startsWith("\\\\?\\") ? filePath.slice(4) : filePath;
}

const ROLLOUT_TAIL_WINDOWS = [128 * 1024, 1024 * 1024];
const ACTIVE_ROLLOUT_EVENT_TYPES = new Set([
  "item_started",
  "item_completed",
  "agent_reasoning",
  "agent_message",
  "exec_command_begin",
  "exec_command_end",
  "token_count",
  "user_message",
]);

function inspectRolloutState(rolloutPath) {
  const clean = stripWinExtendedPrefix(rolloutPath);
  if (!clean) return null;
  let fd;
  try {
    fd = openSync(clean, "r");
  } catch {
    return null;
  }
  try {
    const st = fstatSync(fd);
    if (!st.isFile() || st.size <= 0) return null;
    let sawActiveTurnActivity = false;
    let lastTruncatedHead = false;
    for (const windowBytes of ROLLOUT_TAIL_WINDOWS) {
      const win = Math.min(st.size, windowBytes);
      const offset = st.size - win;
      lastTruncatedHead = offset > 0;
      const buf = Buffer.allocUnsafe(win);
      let bytesRead = 0;
      while (bytesRead < win) {
        const n = readSync(fd, buf, bytesRead, win - bytesRead, offset + bytesRead);
        if (n <= 0) break;
        bytesRead += n;
      }
      const lines = buf.subarray(0, bytesRead).toString("utf8").split(/\r?\n/);
      if (lastTruncatedHead && lines.length > 0) lines.shift();
      for (let i = lines.length - 1; i >= 0; i -= 1) {
        const line = lines[i].trim();
        if (!line) continue;
        let obj;
        try { obj = JSON.parse(line); } catch { continue; }
        if (obj?.type === "event_msg" && typeof obj.payload?.type === "string") {
          const pt = obj.payload.type;
          if (pt === "task_started") return "busy";
          if (pt === "turn_aborted") return "interrupted";
          if (pt === "task_complete") return "idle";
          if (ACTIVE_ROLLOUT_EVENT_TYPES.has(pt)) sawActiveTurnActivity = true;
        } else if (
          obj?.type === "response_item" ||
          obj?.type === "turn_context" ||
          obj?.type === "token_usage_record" ||
          obj?.type === "world_state"
        ) {
          sawActiveTurnActivity = true;
        }
      }
      if (!lastTruncatedHead) break;
    }
    // A multi-megabyte active turn can push task_started past the 1 MiB tail window,
    // while completed or aborted turns terminate with task_complete / turn_aborted at the tail.
    if (lastTruncatedHead && sawActiveTurnActivity) return "busy";
    return "unknown";
  } finally {
    try { closeSync(fd); } catch {}
  }
}

function resolveLocalQueueDb(reason, endpoint, home) {
  const isRemote =
    reason === "thread_not_loaded" ||
    (reason === "direct_queue" && !home && Boolean(endpoint) && !endpoint.startsWith("unix://"));
  if (isRemote) return "";
  const sqliteBase = process.env.TARGET_CODEX_SQLITE_HOME || home;
  return findSqliteFile(sqliteBase, "queue_1.sqlite") || (home && findSqliteFile(home, "queue_1.sqlite")) || "";
}

function resolveRolloutPath(DatabaseSync, sqliteBase, home, threadId) {
  const statePath = findSqliteFile(sqliteBase, "state_5.sqlite") || (home && findSqliteFile(home, "state_5.sqlite"));
  if (statePath && DatabaseSync) {
    let db;
    try {
      db = new DatabaseSync(statePath, { readOnly: true });
      const row = db.prepare("SELECT rollout_path FROM threads WHERE id = ?").get(threadId);
      if (typeof row?.rollout_path === "string" && row.rollout_path) {
        return stripWinExtendedPrefix(row.rollout_path);
      }
    } catch {
      // Fall through to filesystem scan.
    } finally {
      try { db?.close(); } catch {}
    }
  }
  if (!isLocalDirectory(home)) return null;
  const sessionsDir = join(home, "sessions");
  if (!isLocalDirectory(sessionsDir)) return null;
  const suffix = `-${threadId.toLowerCase()}.jsonl`;
  const stack = [sessionsDir];
  while (stack.length > 0) {
    const dir = stack.pop();
    let entries;
    try { entries = readdirSync(dir, { withFileTypes: true }); } catch { continue; }
    for (const entry of entries) {
      const full = join(dir, entry.name);
      if (entry.isDirectory()) stack.push(full);
      else if (entry.isFile() && entry.name.toLowerCase().endsWith(suffix)) return full;
    }
  }
  return null;
}

async function verifyQueuePickup({ queueId, threadId, home, waitSecs }) {
  const sqliteBase = process.env.TARGET_CODEX_SQLITE_HOME || home;
  const queueDbPath = findSqliteFile(sqliteBase, "queue_1.sqlite") || (home && findSqliteFile(home, "queue_1.sqlite"));
  if (!queueDbPath) {
    return {
      pickup: "unverified",
      pickup_hint: "Local queue_1.sqlite not found under receiver home; inspect the target thread directly",
    };
  }

  let DatabaseSync;
  const origEmitWarning = process.emitWarning;
  process.emitWarning = (warning, ...args) => {
    const msg = typeof warning === "string" ? warning : warning?.message || "";
    if (/SQLite is an experimental feature/i.test(msg)) return;
    return origEmitWarning.call(process, warning, ...args);
  };
  try {
    ({ DatabaseSync } = await import("node:sqlite"));
  } catch {
    return {
      pickup: "unverified",
      pickup_hint: "Built-in node:sqlite unavailable in this Node build; inspect the target thread directly",
    };
  } finally {
    process.emitWarning = origEmitWarning;
  }

  let db = null;
  let stmt = null;
  const closeQueueDb = () => {
    stmt = null;
    try { db?.close(); } catch {}
    db = null;
  };
  const isQueued = () => {
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        if (!db) {
          db = new DatabaseSync(queueDbPath, { readOnly: true });
          stmt = db.prepare("SELECT 1 AS present FROM queued_items WHERE id = ?");
        }
        const row = stmt.get(queueId);
        return Boolean(row?.present);
      } catch {
        closeQueueDb();
      }
    }
    return null;
  };

  const startedAt = Date.now();
  const endAt = startedAt + Math.round(waitSecs * 1000);
  let aborted = false;
  let wakeup;
  let pollStep = 0;
  cancelPickup = () => {
    aborted = true;
    wakeup?.();
  };

  try {
    for (;;) {
      const present = isQueued();
      if (present === false) {
        return {
          pickup: "consumed",
          pickup_ms: Date.now() - startedAt,
        };
      }
      if (present === null) {
        return {
          pickup: "unverified",
          pickup_hint: "Could not read queued_items from queue_1.sqlite; inspect the target thread directly",
        };
      }
      if (aborted) {
        return {
          pickup: "unverified",
          pickup_hint: "Pickup verification interrupted; item was queued",
        };
      }
      const remaining = endAt - Date.now();
      if (remaining <= 0) break;
      const delay = pollStep === 0 ? 500 : 1000;
      pollStep += 1;
      await new Promise(resolveWait => {
        const t = setTimeout(resolveWait, Math.min(delay, remaining));
        wakeup = () => {
          clearTimeout(t);
          resolveWait();
        };
      });
      wakeup = undefined;
    }
  } finally {
    cancelPickup = undefined;
    closeQueueDb();
  }

  const rolloutPath = resolveRolloutPath(DatabaseSync, sqliteBase, home, threadId);
  const state = inspectRolloutState(rolloutPath);
  if (state === "busy") {
    return {
      pickup: "still_queued_busy",
      pickup_ms: Date.now() - startedAt,
      pickup_hint: "Target thread is currently busy; message is queued in Codex Desktop (click Steer in Desktop or wait for the current turn to end)",
    };
  }
  if (state === "interrupted") {
    return {
      pickup: "still_queued_interrupted",
      pickup_ms: Date.now() - startedAt,
      pickup_hint: "Target thread's last turn was interrupted; queued items do not auto-restart interrupted threads (resume/steer in Desktop)",
    };
  }
  return {
    pickup: "still_queued_unloaded_or_idle",
    pickup_ms: Date.now() - startedAt,
    pickup_hint: "Target thread did not consume the queued item within the verification window (open the thread in Codex Desktop, click Steer, or connect Desktop to a shared App Server)",
  };
}

async function loadPaneRegistryModule() {
  try {
    return await import("./pane-registry.mjs");
  } catch {
    return null;
  }
}

async function run() {
  const opts = parseArgs(rawArgs);
  if (opts.help) {
    console.log(usage);
    return null;
  }
  if (opts.error) {
    throw new Error(opts.error);
  }
  if (opts.checkOnly && (
    opts.automatic ||
    opts.directQueue ||
    opts.liveOnly ||
    opts.verifyPickupSecs !== null ||
    opts.positional.length > 0 ||
    opts.filePointer !== null ||
    opts.autoFilePointer ||
    opts.armReplySelf ||
    opts.armReplyTo !== null ||
    opts.keepCallback ||
    opts.unlinkInput
  )) {
    throw new Error("Invalid arguments. Run with --help for usage.");
  }
  if (opts.directQueue && (opts.automatic || opts.liveOnly)) {
    throw new Error("--queue cannot be combined with --auto or --no-queue");
  }
  if (opts.liveOnly && !opts.automatic) {
    throw new Error("--no-queue requires --auto");
  }
  if (opts.verifyPickupSecs !== null && ((!opts.automatic && !opts.directQueue) || opts.liveOnly)) {
    throw new Error("--verify-pickup requires --auto or --queue without --no-queue");
  }
  if (opts.armReplySelf && opts.armReplyTo !== null) {
    throw new Error("Specify at most one of --arm-reply-self or --arm-reply-to");
  }
  if (opts.armReplyTo !== null && !/^\d+$/.test(opts.armReplyTo)) {
    throw new Error("Require numeric --arm-reply-to <pane_id>");
  }
  if (opts.positional.length > 1) {
    throw new Error("Invalid arguments. Run with --help for usage.");
  }
  if (opts.positional.length > 0 && opts.filePointer !== null) {
    throw new Error("Specify at most one of positional file/- or --file-pointer");
  }
  if (
    opts.unlinkInput &&
    (opts.checkOnly || opts.filePointer !== null || opts.positional.length !== 1 || opts.positional[0] === "-")
  ) {
    throw new Error("--unlink-input requires a positional regular file path");
  }
  if (opts.unlinkInput) {
    unlinkInputPath = opts.positional[0];
  }

  const [major, minor] = process.versions.node.split(".").map(Number);
  if (major < 22 || (major === 22 && minor < 4) || typeof WebSocket === "undefined") {
    throw new Error("Node.js 22.4+ with built-in WebSocket is required");
  }
  const threadId = process.env.TARGET_THREAD_ID;
  if (!threadId) throw new Error("Missing TARGET_THREAD_ID from the intended receiver");
  if (process.env.CODEX_THREAD_ID?.toLowerCase() === threadId.toLowerCase()) {
    throw new Error("Target is the sender's own thread; use the receiver's thread ID");
  }
  const home = process.env.TARGET_CODEX_HOME;
  const endpoint = process.env.TARGET_CODEX_ENDPOINT ||
    (home && "unix://" + join(home, "app-server-control", "app-server-control.sock"));
  if (!endpoint) throw new Error("Supply TARGET_CODEX_ENDPOINT or the intended TARGET_CODEX_HOME");
  const localPath = endpoint.startsWith("unix://") ? endpoint.slice(7) : undefined;
  let authToken = null;
  if (localPath !== undefined) {
    if (!isAbsolute(localPath) || /[\r\n\0]/.test(localPath)) throw new Error("The native control socket needs an absolute path");
  } else {
    let url;
    try { url = new URL(endpoint); } catch { throw new Error("Invalid TARGET_CODEX_ENDPOINT"); }
    if (!["ws:", "wss:"].includes(url.protocol) || url.username || url.password || url.hash) {
      throw new Error("Use ws://, wss://, or unix://PATH without URL credentials or fragments");
    }
    authToken = resolveWsAuthToken();
  }

  let text;
  let spilledTo = null;
  let originalBytes = null;
  const source = opts.positional[0];
  if (!opts.checkOnly) {
    if (opts.filePointer !== null) {
      text = buildFilePointerMessage(opts.filePointer, opts.summary);
    } else {
      try {
        text = source === undefined ? process.env.MESSAGE
          : new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(readFileSync(source === "-" ? 0 : source));
      } catch { throw new Error("Cannot read the message input as UTF-8"); }
      if (text === undefined) throw new Error("Supply a UTF-8 file, - for stdin, --file-pointer, or MESSAGE");
    }
    if (opts.autoFilePointer) {
      const rawBytes = Buffer.byteLength(text, "utf8");
      if (rawBytes > opts.spillBytes) {
        const dir = opts.spillDir ? resolve(opts.spillDir) : join(os.homedir(), "tmp", "handoff", "auto");
        spilledTo = writeSpillFileAtomic(dir, text);
        originalBytes = rawBytes;
        const summaryText = buildCompactSummary(text);
        text = `[Full message (${rawBytes} bytes) saved to: ${spilledTo}]\nSummary:\n${summaryText}`;
      }
    }
  }

  // Fail-open self-registration when invoked from a live agy/claude tool shell
  // so Codex Desktop can always resolve our live native endpoint when replying.
  let armedCallbackPath = null;
  let callbackArmError = null;
  let cbSpec = null;
  const regMod = !opts.checkOnly ? await loadPaneRegistryModule() : null;
  if (regMod && !process.env.AGENT_PANES_DISABLE_SELF_REGISTER) {
    try {
      regMod.registerSelfPane({ requireNativeCreds: true });
    } catch {
      // Never block Codex delivery on best-effort self-registration.
    }
  }

  let selfInfo = null;
  if (regMod) {
    try {
      selfInfo = regMod.resolveSelfPane(process.env);
    } catch {}
  }

  if (!opts.checkOnly && (opts.armReplySelf || opts.armReplyTo !== null)) {
    if (!regMod) {
      throw new Error("Cannot arm callback: sibling pane-registry.mjs is not available");
    }
    let cbTarget;
    if (opts.armReplySelf) {
      const selfSession =
        process.env.ANTIGRAVITY_CONVERSATION_ID ||
        process.env.CLAUDE_CODE_SESSION_ID ||
        selfInfo?.session_id ||
        "";
      const selfPane =
        process.env.WEZTERM_PANE ||
        (selfInfo?.pane_id !== null && selfInfo?.pane_id !== undefined ? String(selfInfo.pane_id) : "");
      const replySock = opts.replySocket || process.env.WEZTERM_UNIX_SOCKET || selfInfo?.wezterm_socket || "";
      if (!selfSession && !selfPane) {
        throw new Error("Cannot arm --arm-reply-self without a detectable sender session ID or WezTerm pane");
      }
      cbTarget = {
        pane: selfSession ? "" : selfPane,
        socket: selfSession ? "" : replySock,
        session: selfSession,
        name: "",
      };
    } else {
      const replySock = opts.replySocket || process.env.WEZTERM_UNIX_SOCKET || selfInfo?.wezterm_socket || "";
      cbTarget = {
        pane: String(opts.armReplyTo),
        socket: replySock,
        session: "",
        name: "",
      };
    }
    // Defer writing the callback file until delivery succeeds so it binds to the
    // exact queue_id (or turn_id) and cannot be prematurely consumed by an earlier turn.
    cbSpec = {
      sessionId: threadId,
      target: cbTarget,
      senderLabel: `codex (${threadId.slice(0, 8)})`,
      resultFile: opts.resultFile ? resolve(opts.resultFile) : "",
      fallbackTerminal: false,
      env: process.env,
      platform: process.platform,
      homeDir: os.homedir(),
    };
  }

  const armCallbackAfterAck = ({ queueId = "", queueDb = "", expectedTurnId = "" } = {}) => {
    if (!cbSpec) return;
    try {
      const armed = regMod.armAgentCallback({
        ...cbSpec,
        queueId,
        queueDb,
        expectedTurnId,
      });
      armedCallbackPath = armed.path;
    } catch (error) {
      callbackArmError = error?.message || "Failed to write one-shot callback";
    }
  };

  const attachMetadata = result => {
    if (spilledTo) {
      result.spilled_to = spilledTo;
      result.original_bytes = originalBytes;
    }
    if (armedCallbackPath) {
      result.callback_armed = true;
    } else if (callbackArmError) {
      result.callback_armed = false;
      result.callback_error = callbackArmError;
    }
    if (regMod && !opts.checkOnly && !opts.keepCallback && typeof regMod.disarmSelfCallbacks === "function") {
      try {
        const dis = regMod.disarmSelfCallbacks({
          targetCodexThread: threadId,
          self: selfInfo,
          env: process.env,
          platform: process.platform,
          homeDir: os.homedir(),
        });
        if (dis.disarmed > 0) {
          result.callbacks_disarmed = dis.disarmed;
        }
      } catch {
        // Best-effort callback disarm must never fail a delivered send.
      }
    }
    return result;
  };

  if (opts.directQueue) {
    const queued = await queueFallback("direct_queue", threadId, text, endpoint, home, authToken);
    armCallbackAfterAck({
      queueId: queued.queueId,
      queueDb: resolveLocalQueueDb(queued.reason, endpoint, home),
    });
    if (opts.verifyPickupSecs !== null) {
      const pickupInfo = await verifyQueuePickup({
        queueId: queued.queueId,
        threadId,
        home,
        waitSecs: opts.verifyPickupSecs,
      });
      Object.assign(queued, pickupInfo);
    }
    return attachMetadata(queued);
  }

  try {
    await connectToLoadedThread(threadId, endpoint, localPath, authToken);
    if (opts.automatic) {
      // The server chooses start or steer atomically against its live turn.
      const result = await request("turn/start", { threadId, input: [{ type: "text", text }] });
      const turnId = result?.turn?.id;
      if (typeof turnId !== "string" || !turnId) throw new Error("Missing turn input acknowledgement");
      armCallbackAfterAck({ expectedTurnId: turnId });
      return attachMetadata({ status: "accepted", threadId, turnId });
    }
  } catch (error) {
    if (!opts.automatic || opts.liveOnly || attemptedMethod || !(error instanceof RouteError)) throw error;
    const queued = await queueFallback(error.reason, threadId, text, endpoint, home, authToken);
    armCallbackAfterAck({
      queueId: queued.queueId,
      queueDb: resolveLocalQueueDb(queued.reason, endpoint, home),
    });
    if (opts.verifyPickupSecs !== null) {
      const pickupInfo = await verifyQueuePickup({
        queueId: queued.queueId,
        threadId,
        home,
        waitSecs: opts.verifyPickupSecs,
      });
      Object.assign(queued, pickupInfo);
    }
    return attachMetadata(queued);
  }

  const summary = await request("thread/read", { threadId, includeTurns: false });
  if (summary?.thread?.id !== threadId) throw new Error("Invalid target thread metadata");
  const runtimeStatus = summary.thread.status?.type;
  if (opts.checkOnly && runtimeStatus === "idle") return { status: "idle", threadId };
  if (runtimeStatus !== "active") throw new Error("Target thread has no active turn; nothing was sent");
  // A restart can leave older history marked inProgress. Only the newest turn
  // is a candidate, and expectedTurnId guards against a stale or changed turn.
  const turns = await request("thread/turns/list", { threadId, limit: 1, sortDirection: "desc", itemsView: "notLoaded" });
  if (!Array.isArray(turns?.data)) throw new Error("Invalid active-turn list");
  const [active] = turns.data;
  if (turns.data.length !== 1 || active?.status !== "inProgress" || typeof active.id !== "string" || !active.id) {
    throw new Error("No unique active turn; nothing was sent");
  }
  const turnId = active.id;
  if (opts.checkOnly) return { status: "active", threadId, turnId };
  const result = await request("turn/steer", { threadId, expectedTurnId: turnId, input: [{ type: "text", text }] });
  if (result?.turnId !== turnId) throw new Error("Missing or mismatched steer acknowledgement");
  armCallbackAfterAck({ expectedTurnId: turnId });
  return attachMetadata({ status: "accepted", threadId, turnId });
}

function formatQuietLine(result) {
  const parts = [`ok status=${result.status}`];
  if (result.threadId) parts.push(`thread=${result.threadId}`);
  if (result.turnId) parts.push(`turn=${result.turnId}`);
  if (result.queueId) parts.push(`queue=${result.queueId}`);
  if (result.pickup) parts.push(`pickup=${result.pickup}`);
  if (result.callback_armed === true) {
    parts.push("cb=armed");
  } else if (result.callback_armed === false) {
    parts.push("cb=failed");
  }
  if (result.callbacks_disarmed) parts.push(`disarmed=${result.callbacks_disarmed}`);
  if (result.spilled_to) parts.push(`spill=${result.spilled_to}`);
  if (result.callback_armed === false && result.callback_error) {
    parts.push(`cb_error=${JSON.stringify(result.callback_error)}`);
  }
  if (result.pickup && result.pickup !== "consumed" && result.pickup_hint) {
    parts.push(`hint=${JSON.stringify(result.pickup_hint)}`);
  }
  return parts.join(" ");
}

process.on("SIGINT", () => (cancelPickup || cancelQueue || abort)("Interrupted"));
process.on("SIGTERM", () => (cancelPickup || cancelQueue || abort)("Terminated"));
const parsedCliFlags = parseArgs(rawArgs);
let exitCode = 0, output, stream = process.stdout;
try { output = await run(); }
catch (error) {
  const rejected = error instanceof RpcError && error.method === attemptedMethod;
  const status = !attemptedMethod ? "not_sent" : rejected ? "rejected" : "unconfirmed";
  exitCode = status === "unconfirmed" ? 2 : 1;
  output = {
    status,
    ...(error instanceof RouteError ? { reason: error.reason } : {}),
    error: error.message + (status === "unconfirmed" ? "; check target state before retrying" : ""),
  };
  stream = process.stderr;
} finally {
  closeLiveConnection();
  if (unlinkInputPath) {
    try {
      if (lstatSync(unlinkInputPath).isFile()) {
        unlinkSync(unlinkInputPath);
      }
    } catch {
      // Best-effort cleanup of caller-owned temporary input file.
    }
  }
}
if (output !== null) {
  const rendered = exitCode === 0 && parsedCliFlags.quiet
    ? formatQuietLine(output) + "\n"
    : JSON.stringify(output) + "\n";
  await new Promise(resolve => stream.write(rendered, resolve));
}
// A peer need not acknowledge the WebSocket close; do not leave a CLI waiting.
process.exit(exitCode);
