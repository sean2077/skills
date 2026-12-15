import crypto from "node:crypto";
import {
  chmodSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  renameSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  armAgentCallback,
  disarmSelfCallbacks,
  extractLastAssistantText,
  instanceKeyFromSocket,
  listRegisteredPanes,
  pruneStaleFiles,
  registerSelfPane,
  resolvePaneTarget,
  sanitizePaneRecord,
} from "./pane-registry.mjs";

const LARGE_MESSAGE_BYTES = 2048;
const DEFAULT_SPILL_BYTES = 2048;
const SUMMARY_MAX_LINES = 5;
const SUMMARY_MAX_CHARS = 400;

const usage = [
  "Usage: node send-pane.mjs (--pane <id> | --name <session> | --session <id>) [--socket <sock>]",
  "         [--check] [--fallback-terminal] [--allow-busy] [--require-idle] [--inline-large]",
  "         [--from-transcript [--transcript-path <path>]]",
  "         [--file-pointer <path> [--summary <text>]]",
  "         [--auto-file-pointer [--spill-bytes <N>] [--spill-dir <dir>]]",
  "         [--arm-reply-to <pane_id> | --arm-reply-self [--reply-socket <sock>] [--result-file <path>]]",
  "         [--keep-callback] [--unlink-input] [--quiet|-q] [UTF8_FILE|-]",
  "       node send-pane.mjs (--list | --peers) [--socket <sock>] [--quiet|-q]",
  "Routes in-process via native IPC first (Claude Code inbox / Antigravity agentapi).",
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
  let requireIdle = false;
  let inlineLarge = false;
  let fromTranscript = false;
  let transcriptPath = null;
  let filePointer = null;
  let summary = null;
  let autoFilePointer = false;
  let spillBytes = DEFAULT_SPILL_BYTES;
  let spillDir = null;
  let armReplyTo = null;
  let armReplySelf = false;
  let replySocket = null;
  let resultFile = null;
  let keepCallback = false;
  let unlinkInput = false;
  let quiet = false;
  let help = false;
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
    } else if (arg === "--list" || arg === "--peers") {
      listMode = true;
    } else if (arg === "--check") {
      checkOnly = true;
    } else if (arg === "--fallback-terminal") {
      fallbackTerminal = true;
    } else if (arg === "--allow-busy") {
      allowBusy = true;
    } else if (arg === "--require-idle") {
      requireIdle = true;
    } else if (arg === "--inline-large") {
      inlineLarge = true;
    } else if (arg === "--from-transcript") {
      fromTranscript = true;
    } else if (arg === "--auto-file-pointer") {
      autoFilePointer = true;
    } else if (arg === "--keep-callback") {
      keepCallback = true;
    } else if (arg === "--unlink-input") {
      unlinkInput = true;
    } else if (arg === "--quiet" || arg === "-q") {
      quiet = true;
    } else if (arg === "--pane" || arg.startsWith("--pane=")) {
      const r = readOptValue(arg, i, "--pane");
      if (r.error) return { error: r.error };
      pane = r.value;
      i = r.nextIdx;
    } else if (arg === "--name" || arg.startsWith("--name=")) {
      const r = readOptValue(arg, i, "--name");
      if (r.error) return { error: r.error };
      name = r.value;
      i = r.nextIdx;
    } else if (arg === "--session" || arg.startsWith("--session=")) {
      const r = readOptValue(arg, i, "--session");
      if (r.error) return { error: r.error };
      sessionId = r.value;
      i = r.nextIdx;
    } else if (arg === "--socket" || arg.startsWith("--socket=")) {
      const r = readOptValue(arg, i, "--socket");
      if (r.error) return { error: r.error };
      socket = r.value;
      i = r.nextIdx;
    } else if (arg === "--transcript-path" || arg.startsWith("--transcript-path=")) {
      const r = readOptValue(arg, i, "--transcript-path");
      if (r.error) return { error: r.error };
      transcriptPath = r.value;
      fromTranscript = true;
      i = r.nextIdx;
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
    } else if (arg === "--arm-reply-self") {
      armReplySelf = true;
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
    listMode,
    pane,
    name,
    sessionId,
    socket,
    checkOnly,
    fallbackTerminal,
    allowBusy,
    requireIdle,
    inlineLarge,
    fromTranscript,
    transcriptPath,
    filePointer,
    summary,
    autoFilePointer,
    spillBytes,
    spillDir,
    armReplyTo,
    armReplySelf,
    replySocket,
    resultFile,
    keepCallback,
    unlinkInput,
    quiet,
    positional,
  };
}

function readMessageText(source, env) {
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
    return { error: "Supply a UTF-8 file, - for stdin, --from-transcript, --file-pointer, or MESSAGE" };
  }
  return { content };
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

function writeSpillFileAtomic(dir, content, platform = process.platform) {
  // Only set permissions on newly created directories; --spill-dir may be shared.
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  const filename = `msg-${Date.now()}-${crypto.randomBytes(4).toString("hex")}.md`;
  const targetPath = path.resolve(dir, filename);
  const tmpPath = path.resolve(dir, `.tmp.${process.pid}.${crypto.randomBytes(6).toString("hex")}`);
  try {
    writeFileSync(tmpPath, content, { encoding: "utf8", mode: 0o600, flag: "wx" });
    if (platform !== "win32") {
      try {
        chmodSync(tmpPath, 0o600);
      } catch {
        // Best-effort mode hardening.
      }
    }
    renameSync(tmpPath, targetPath);
    pruneStaleFiles(dir, { prefix: "msg-", suffix: ".md" });
    return targetPath;
  } catch (error) {
    try {
      unlinkSync(tmpPath);
    } catch {
      // Ignore cleanup failure.
    }
    throw error;
  }
}

function buildFilePointerMessage(filePath, summary) {
  const absPath = path.resolve(filePath);
  let st;
  try {
    st = statSync(absPath);
  } catch {
    return { error: `File pointer target does not exist: ${absPath}` };
  }
  if (!st.isFile()) {
    return { error: `File pointer target is not a regular file: ${absPath}` };
  }
  const cleanSummary = typeof summary === "string" && summary.trim() ? summary.trim() : null;
  const content = cleanSummary
    ? `[File pointer (${st.size} bytes): ${absPath}]\nSummary: ${cleanSummary}`
    : `[File pointer (${st.size} bytes): ${absPath}]\nRead this file directly.`;
  return { content, absPath, size: st.size };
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

function advisoryFor(route, byteLength, inlineLarge) {
  if (inlineLarge || byteLength <= LARGE_MESSAGE_BYTES) return null;
  if (route !== "agy" && route !== "wezterm") return null;
  return "Message exceeds 2048 bytes; consider writing a file and sending a short file-pointer message (or pass --auto-file-pointer / --inline-large)";
}

function formatQuietOutput(opts, payload) {
  if (opts.listMode && Array.isArray(payload)) {
    if (payload.length === 0) return "none";
    return payload
      .map(
        p =>
          `pane=${p.pane_id ?? "-"} harness=${p.harness} name=${p.session_name ?? "-"} native=${p.native_ready ? "yes" : "no"}`,
      )
      .join("\n");
  }
  if (opts.checkOnly) {
    return `ok route=${payload.route ?? "-"} status=${payload.status ?? "-"} pane=${payload.pane_id ?? "-"}`;
  }
  const parts = [`ok route=${payload.route ?? "-"} pane=${payload.pane_id ?? "-"}`];
  if (payload.spilled_to) parts.push(`spilled=${payload.spilled_to}`);
  if (payload.callback_armed) parts.push("callback=armed");
  if (payload.callbacks_disarmed) parts.push(`disarmed=${payload.callbacks_disarmed}`);
  return parts.join(" ");
}

async function delegateWezterm({
  paneId,
  socket,
  expectHarness,
  checkOnly,
  allowBusy,
  messageText,
  messageByteLength,
  inlineLarge,
  fallbackFrom,
  record,
  secrets,
  signalController,
}) {
  const { checkWeztermPane, sendWeztermText } = await import("./send-wezterm.mjs");
  const res = checkOnly
    ? await checkWeztermPane({
        paneId,
        socket,
        expectHarness,
        env: process.env,
        platform: process.platform,
        signalController,
      })
    : await sendWeztermText({
        paneId,
        socket,
        content: messageText,
        expectHarness,
        allowBusy,
        env: process.env,
        platform: process.platform,
        signalController,
      });

  const payload = {
    ...(res.payload || { status: res.exitCode === 0 ? (checkOnly ? "ready" : "submitted") : res.exitCode === 2 ? "unconfirmed" : "not_sent" }),
    route: "wezterm",
    ...(fallbackFrom ? { fallback_from: fallbackFrom } : {}),
    ...(record?.session_id ? { session_id: record.session_id } : {}),
    ...(record?.session_name ? { session_name: record.session_name } : {}),
  };
  if (typeof payload.message === "string") {
    payload.message = scrubSecrets(payload.message, secrets);
  }
  const advisory =
    !checkOnly && res.exitCode === 0 ? advisoryFor("wezterm", messageByteLength, inlineLarge) : null;
  if (advisory) payload.advisory = advisory;

  return { exitCode: res.exitCode, payload };
}

async function runCli() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    console.log(usage);
    return { exitCode: 0, payload: null, opts };
  }
  if (opts.error) {
    return { exitCode: 1, payload: { status: "not_sent", message: opts.error }, opts };
  }

  if (opts.listMode) {
    if (
      opts.pane !== null ||
      opts.name !== null ||
      opts.sessionId !== null ||
      opts.checkOnly ||
      opts.fallbackTerminal ||
      opts.allowBusy ||
      opts.requireIdle ||
      opts.inlineLarge ||
      opts.fromTranscript ||
      opts.filePointer !== null ||
      opts.autoFilePointer ||
      opts.armReplyTo !== null ||
      opts.armReplySelf ||
      opts.keepCallback ||
      opts.unlinkInput ||
      opts.positional.length > 0
    ) {
      return { exitCode: 1, payload: { status: "not_sent", message: usage }, opts };
    }
    const panes = listRegisteredPanes({
      ...(opts.socket ? { socket: opts.socket } : {}),
      includeDead: false,
    }).map(rec => sanitizePaneRecord(rec));
    return { exitCode: 0, payload: panes, opts };
  }

  const selectorCount = [opts.pane, opts.name, opts.sessionId].filter(v => v !== null).length;
  if (selectorCount !== 1) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Specify exactly one of --pane, --name, or --session (or use --list)",
      },
      opts,
    };
  }
  if (opts.pane !== null && !/^\d+$/.test(opts.pane)) {
    return { exitCode: 1, payload: { status: "not_sent", message: "Require numeric --pane <id>" }, opts };
  }
  if (opts.armReplyTo !== null && opts.armReplySelf) {
    return {
      exitCode: 1,
      payload: { status: "not_sent", message: "Specify at most one of --arm-reply-to or --arm-reply-self" },
      opts,
    };
  }
  if (opts.armReplyTo !== null && !/^\d+$/.test(opts.armReplyTo)) {
    return {
      exitCode: 1,
      payload: { status: "not_sent", message: "Require numeric --arm-reply-to <pane_id>" },
      opts,
    };
  }
  if (opts.checkOnly && (opts.positional.length > 0 || opts.fromTranscript || opts.filePointer !== null || opts.armReplyTo !== null || opts.armReplySelf)) {
    return { exitCode: 1, payload: { status: "not_sent", message: usage }, opts };
  }
  if (opts.positional.length > 1) {
    return { exitCode: 1, payload: { status: "not_sent", message: usage }, opts };
  }
  if (
    opts.unlinkInput &&
    (opts.checkOnly || opts.fromTranscript || opts.filePointer !== null || opts.positional.length !== 1 || opts.positional[0] === "-")
  ) {
    return {
      exitCode: 1,
      payload: { status: "not_sent", message: "--unlink-input requires a positional regular file path" },
      opts,
    };
  }
  const sourceModes = [
    opts.positional.length > 0,
    opts.fromTranscript,
    opts.filePointer !== null,
  ].filter(Boolean).length;
  if (sourceModes > 1) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Specify at most one message source: positional file/-, --from-transcript, or --file-pointer",
      },
      opts,
    };
  }

  let messageText = null;
  if (!opts.checkOnly) {
    if (opts.fromTranscript) {
      const extracted = extractLastAssistantText({
        transcriptPath: opts.transcriptPath,
        env: process.env,
        platform: process.platform,
        homeDir: os.homedir(),
      });
      if (!extracted) {
        return {
          exitCode: 1,
          payload: {
            status: "not_sent",
            message: "Cannot extract latest assistant text from transcript",
          },
          opts,
        };
      }
      messageText = extracted;
    } else if (opts.filePointer !== null) {
      const ptr = buildFilePointerMessage(opts.filePointer, opts.summary);
      if (ptr.error) {
        return { exitCode: 1, payload: { status: "not_sent", message: ptr.error }, opts };
      }
      messageText = ptr.content;
    } else {
      const msg = readMessageText(opts.positional[0], process.env);
      if (msg.error) {
        return { exitCode: 1, payload: { status: "not_sent", message: msg.error }, opts };
      }
      messageText = msg.content;
    }
  }

  const signalController = { aborted: false, activeChild: null };
  const onSignal = () => {
    signalController.aborted = true;
    signalController.activeChild?.stop?.();
  };
  process.on("SIGINT", onSignal);
  process.on("SIGTERM", onSignal);

  const secrets = [
    process.env.CLAUDE_CODE_MESSAGING_TOKEN,
    process.env.ANTIGRAVITY_CSRF_TOKEN,
    process.env.TARGET_CC_TOKEN,
    process.env.TARGET_AGY_CSRF_TOKEN,
  ].filter(Boolean);

  let armedCallbackPath = null;
  let spilledTo = null;
  let originalBytes = null;
  let deliveredRecord = null;

  const prepareDelivery = ({ record, targetSocket }) => {
    if (opts.checkOnly) return { ok: true };

    const rawBytes = Buffer.byteLength(messageText, "utf8");
    if (opts.autoFilePointer && rawBytes > opts.spillBytes) {
      const dir = opts.spillDir
        ? path.resolve(opts.spillDir)
        : path.join(os.homedir(), "tmp", "handoff", "auto");
      try {
        spilledTo = writeSpillFileAtomic(dir, messageText, process.platform);
      } catch {
        return {
          ok: false,
          result: {
            exitCode: 1,
            payload: {
              status: "not_sent",
              message: `Failed to write auto-file-pointer spill file in ${dir}`,
            },
            opts,
          },
        };
      }
      originalBytes = rawBytes;
      const summaryText = buildCompactSummary(messageText);
      messageText = `[Full message (${rawBytes} bytes) saved to: ${spilledTo}]\nSummary:\n${summaryText}`;
    }

    if (opts.armReplyTo !== null || opts.armReplySelf) {
      const replySock =
        opts.replySocket ||
        process.env.WEZTERM_UNIX_SOCKET ||
        resolvedSelfSocket ||
        targetSocket ||
        "";
      const label = record?.session_name
        ? `${record.session_name}${record.pane_id ? ` (pane ${record.pane_id})` : ""}`
        : record?.pane_id
          ? `pane ${record.pane_id}`
          : opts.pane
            ? `pane ${opts.pane}`
            : "peer";
      let cbTarget;
      if (opts.armReplySelf) {
        const directSession =
          process.env.ANTIGRAVITY_CONVERSATION_ID ||
          process.env.CLAUDE_CODE_SESSION_ID ||
          "";
        const codexThread = !directSession ? String(process.env.CODEX_THREAD_ID || "").trim() : "";
        const selfSession = directSession || (!codexThread ? resolvedSelf?.session_id || "" : "");
        const selfPane =
          process.env.WEZTERM_PANE ||
          (resolvedSelf?.pane_id !== null && resolvedSelf?.pane_id !== undefined ? String(resolvedSelf.pane_id) : "");
        if (!selfSession && !codexThread && !selfPane) {
          return {
            ok: false,
            result: {
              exitCode: 1,
              payload: {
                status: "not_sent",
                message: "Cannot arm --arm-reply-self without a detectable sender session ID, Codex thread ID, or WezTerm pane",
              },
              opts,
            },
          };
        }
        if (codexThread) {
          const codexHome = String(process.env.CODEX_HOME || "").trim() || path.join(os.homedir(), ".codex");
          const codexSqliteHome = String(process.env.CODEX_SQLITE_HOME || "").trim();
          cbTarget = {
            pane: "",
            socket: "",
            session: "",
            name: "",
            codex_thread: codexThread,
            codex_home: codexHome,
            ...(codexSqliteHome ? { codex_sqlite_home: codexSqliteHome } : {}),
          };
        } else {
          // Prefer session targeting when available so non-WezTerm receivers (e.g. Codex Desktop) route back natively.
          cbTarget = {
            pane: selfSession ? "" : selfPane,
            socket: selfSession ? "" : replySock,
            session: selfSession,
            name: "",
          };
        }
      } else {
        cbTarget = {
          pane: String(opts.armReplyTo),
          socket: replySock,
          session: "",
          name: "",
        };
      }
      try {
        const armed = armAgentCallback({
          ...(record?.session_id
            ? { sessionId: record.session_id }
            : {
                instanceKey: targetSocket ? instanceKeyFromSocket(targetSocket, process.platform) : null,
                paneId: opts.pane,
              }),
          target: cbTarget,
          senderLabel: label,
          resultFile: opts.resultFile ? path.resolve(opts.resultFile) : "",
          fallbackTerminal: opts.fallbackTerminal,
          env: process.env,
          platform: process.platform,
          homeDir: os.homedir(),
        });
        armedCallbackPath = armed.path;
      } catch (err) {
        return {
          ok: false,
          result: {
            exitCode: 1,
            payload: {
              status: "not_sent",
              message: `Failed to arm one-shot callback: ${err?.message || "unknown error"}`,
            },
            opts,
          },
        };
      }
    }
    return { ok: true };
  };

  const finalizeResult = res => {
    if (armedCallbackPath && res.exitCode === 1) {
      try {
        unlinkSync(armedCallbackPath);
      } catch {
        // Best-effort cleanup of unused callback on pre-send failure.
      }
      armedCallbackPath = null;
    }
    if (res.payload && res.exitCode === 0) {
      if (spilledTo) {
        res.payload.spilled_to = spilledTo;
        res.payload.original_bytes = originalBytes;
      }
      if (armedCallbackPath) {
        res.payload.callback_armed = true;
      }
      if (!opts.checkOnly && !opts.keepCallback) {
        try {
          const dis = disarmSelfCallbacks({
            targetRecord: deliveredRecord,
            targetPane: opts.pane,
            targetSession: opts.sessionId,
            targetName: opts.name,
            targetSocket: opts.socket,
            self: resolvedSelf,
            env: process.env,
            platform: process.platform,
            homeDir: os.homedir(),
          });
          if (dis.disarmed > 0) {
            res.payload.callbacks_disarmed = dis.disarmed;
          }
        } catch {
          // Best-effort callback disarm must never fail a delivered send.
        }
      }
    }
    return { ...res, opts };
  };

  let resolvedSelf = null;
  let resolvedSelfSocket = null;

  // Fail-open self-registration when invoked from a live agy/claude tool shell
  // that carries native credentials (e.g. agy run_command has ANTIGRAVITY_LS_ADDRESS/CSRF_TOKEN
  // whereas lifecycle hooks may not). Skipped on read-only --check.
  if (!opts.checkOnly && !process.env.AGENT_PANES_DISABLE_SELF_REGISTER) {
    try {
      registerSelfPane({ requireNativeCreds: true });
    } catch {
      // Never block message delivery on best-effort self-registration.
    }
  }

  try {
    let resolved = resolvePaneTarget({
      pane: opts.pane,
      name: opts.name,
      sessionId: opts.sessionId,
      socket: opts.socket,
      includeStaleRecords: true,
    });
    resolvedSelf = resolved.self || null;
    resolvedSelfSocket = resolved.self?.wezterm_socket || null;

    // Live-server rescue for stale-PID agy records (e.g. Windows hook recorded wrapper shell PID
    // or agy self-updated): if exactly one stale agy record has native LS credentials, probe
    // GetConversation with a short bounded timeout before declaring not_found.
    if (!resolved.ok && resolved.reason === "not_found" && resolved.stale_records?.length === 1) {
      const stale = resolved.stale_records[0];
      const staleLs = stale.native?.ls_address;
      const staleCsrf = stale.native?.csrf_token;
      const staleConv = stale.native?.conversation_id || stale.session_id;
      if (stale.harness === "agy" && staleLs && staleCsrf && staleConv) {
        secrets.push(staleCsrf);
        const { parseAgyProbeTimeout, probeAgyConversation } = await import("./send-agy.mjs");
        const probeController = new AbortController();
        const abortProbe = () => probeController.abort();
        signalController.activeChild = { kill: abortProbe, stop: abortProbe };
        const probe = await probeAgyConversation({
          lsAddress: staleLs,
          csrfToken: staleCsrf,
          conversationId: staleConv,
          timeoutMs: parseAgyProbeTimeout(800, process.env),
          abortSignal: probeController.signal,
          extraSecrets: secrets,
          env: process.env,
        });
        signalController.activeChild = null;
        if (probe.ok && (!stale.session_id || probe.conversationId === stale.session_id)) {
          resolved = { ok: true, record: stale, self: resolved.self };
        }
      }
    }

    if (!resolved.ok) {
      if (resolved.reason === "not_found" && opts.pane !== null && opts.fallbackTerminal) {
        const fallbackSocket =
          opts.socket || process.env.WEZTERM_UNIX_SOCKET || resolved.self?.wezterm_socket;
        if (!fallbackSocket) {
          return finalizeResult({
            exitCode: 1,
            payload: {
              status: "not_sent",
              reason: "not_found",
              message: "Pane not found in registry and no explicit WezTerm socket available for fallback",
            },
          });
        }
        const prep = prepareDelivery({ record: null, targetSocket: fallbackSocket });
        if (!prep.ok) return prep.result;
        return finalizeResult(
          await delegateWezterm({
            paneId: opts.pane,
            socket: fallbackSocket,
            expectHarness: null,
            checkOnly: opts.checkOnly,
            allowBusy: opts.allowBusy,
            messageText,
            messageByteLength: opts.checkOnly ? 0 : Buffer.byteLength(messageText, "utf8"),
            inlineLarge: opts.inlineLarge,
            fallbackFrom: null,
            record: null,
            secrets,
            signalController,
          }),
        );
      }

      return finalizeResult({
        exitCode: 1,
        payload: {
          status: "not_sent",
          reason: resolved.reason,
          ...(resolved.matches ? { matches: resolved.matches } : {}),
          ...(resolved.stale_registration ? { stale_registration: true, stale_matches: resolved.stale_matches } : {}),
          message: resolved.message,
        },
      });
    }

    const { record } = resolved;
    deliveredRecord = record;
    const targetSocket = opts.socket || record.wezterm_socket;
    const canTerminalFallback = Boolean(opts.fallbackTerminal && targetSocket && record.pane_id !== null);
    if (record.native?.messaging_token) secrets.push(record.native.messaging_token);
    if (record.native?.csrf_token) secrets.push(record.native.csrf_token);

    const prep = prepareDelivery({ record, targetSocket });
    if (!prep.ok) return prep.result;
    const deliveryByteLength = opts.checkOnly ? 0 : Buffer.byteLength(messageText, "utf8");

    // Route 1: Claude Code native inbox (in-process)
    if (record.harness === "claude") {
      const ccSocket = record.native?.messaging_socket;
      const ccToken = record.native?.messaging_token;
      const hasCreds = Boolean(ccSocket) && (process.platform !== "win32" || Boolean(ccToken));

      if (opts.checkOnly) {
        const socketReady =
          hasCreds &&
          (process.platform === "win32" || ccSocket.startsWith("\0") || existsSync(ccSocket));
        if (socketReady) {
          return finalizeResult({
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
          });
        }
        if (canTerminalFallback) {
          return finalizeResult(
            await delegateWezterm({
              paneId: record.pane_id,
              socket: targetSocket,
              expectHarness: "claude",
              checkOnly: true,
              allowBusy: opts.allowBusy,
              messageText: null,
              messageByteLength: 0,
              inlineLarge: opts.inlineLarge,
              fallbackFrom: "claude",
              record,
              secrets,
              signalController,
            }),
          );
        }
        return finalizeResult({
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
        });
      }

      if (hasCreds) {
        const { sendClaudeInbox } = await import("./send-claude.mjs");
        const res = await sendClaudeInbox({
          socket: ccSocket,
          token: ccToken || null,
          content: messageText,
          ownSocket: process.env.CLAUDE_CODE_MESSAGING_SOCKET || null,
          platform: process.platform,
          timeoutMs: 5000,
          signalController,
        });

        if (res.ok) {
          return finalizeResult({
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
          });
        }

        if (res.status === "unconfirmed" || res.timedOut || res.interrupted) {
          return finalizeResult({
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
          });
        }

        if (canTerminalFallback) {
          return finalizeResult(
            await delegateWezterm({
              paneId: record.pane_id,
              socket: targetSocket,
              expectHarness: "claude",
              checkOnly: false,
              allowBusy: opts.allowBusy,
              messageText,
              messageByteLength: deliveryByteLength,
              inlineLarge: opts.inlineLarge,
              fallbackFrom: "claude",
              record,
              secrets,
              signalController,
            }),
          );
        }

        return finalizeResult({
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
        });
      }

      if (canTerminalFallback) {
        return finalizeResult(
          await delegateWezterm({
            paneId: record.pane_id,
            socket: targetSocket,
            expectHarness: "claude",
            checkOnly: false,
            allowBusy: opts.allowBusy,
            messageText,
            messageByteLength: deliveryByteLength,
            inlineLarge: opts.inlineLarge,
            fallbackFrom: "claude",
            record,
            secrets,
            signalController,
          }),
        );
      }

      return finalizeResult({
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
      });
    }

    // Route 2: Antigravity (agy) native agentapi / GetConversation (in-process)
    if (record.harness === "agy") {
      const lsAddress = record.native?.ls_address;
      const csrfToken = record.native?.csrf_token;
      const conversationId = record.native?.conversation_id || record.session_id;
      const hasCreds = Boolean(lsAddress && csrfToken && conversationId);

      if (hasCreds) {
        const { parseAgyProbeTimeout, probeAgyConversation, sendAgyMessage } = await import("./send-agy.mjs");
        if (opts.checkOnly) {
          const probeController = new AbortController();
          const abortProbe = () => probeController.abort();
          signalController.activeChild = { kill: abortProbe, stop: abortProbe };
          const probe = await probeAgyConversation({
            lsAddress,
            csrfToken,
            conversationId,
            timeoutMs: parseAgyProbeTimeout(3000, process.env),
            abortSignal: probeController.signal,
            extraSecrets: secrets,
            env: process.env,
          });
          signalController.activeChild = null;

          if (probe.ok) {
            return finalizeResult({
              exitCode: 0,
              payload: {
                status: probe.status,
                runState: probe.runState,
                conversationId: probe.conversationId,
                title: probe.title,
                summary: probe.summary,
                route: "agy",
                harness: "agy",
                pane_id: record.pane_id,
                session_id: record.session_id,
                session_name: record.session_name,
                native_ready: true,
              },
            });
          }
          if (canTerminalFallback) {
            return finalizeResult(
              await delegateWezterm({
                paneId: record.pane_id,
                socket: targetSocket,
                expectHarness: "agy",
                checkOnly: true,
                allowBusy: opts.allowBusy,
                messageText: null,
                messageByteLength: 0,
                inlineLarge: opts.inlineLarge,
                fallbackFrom: "agy",
                record,
                secrets,
                signalController,
              }),
            );
          }
          return finalizeResult({
            exitCode: 1,
            payload: {
              status: "unreachable",
              runState: null,
              conversationId,
              title: null,
              summary: null,
              message: "Cannot reach target Antigravity language server",
              route: "agy",
              harness: "agy",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              native_ready: false,
            },
          });
        }

        const res = await sendAgyMessage({
          lsAddress,
          csrfToken,
          conversationId,
          content: messageText,
          ownConversationId: process.env.ANTIGRAVITY_CONVERSATION_ID,
          env: process.env,
          platform: process.platform,
          requireIdle: opts.requireIdle,
          signalController,
          extraSecrets: secrets,
        });

        if (res.ok && res.exitCode === 0) {
          const advisory = advisoryFor("agy", deliveryByteLength, opts.inlineLarge);
          return finalizeResult({
            exitCode: 0,
            payload: {
              ...res.payload,
              route: "agy",
              harness: "agy",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              ...(advisory ? { advisory } : {}),
            },
          });
        }

        // CRITICAL: Never fall back after unconfirmed delivery!
        if (res.exitCode === 2 || res.payload?.status === "unconfirmed") {
          return finalizeResult({
            exitCode: 2,
            payload: {
              status: "unconfirmed",
              route: "agy",
              harness: "agy",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
              message: scrubSecrets(
                res.payload?.message || "Native agy delivery is unconfirmed; inspect the receiver before resending",
                secrets,
              ),
            },
          });
        }

        if (res.payload?.status === "busy") {
          return finalizeResult({
            exitCode: 1,
            payload: {
              ...res.payload,
              route: "agy",
              harness: "agy",
              pane_id: record.pane_id,
              session_id: record.session_id,
              session_name: record.session_name,
            },
          });
        }

        if (res.exitCode === 1 && res.payload?.status === "not_sent" && canTerminalFallback) {
          return finalizeResult(
            await delegateWezterm({
              paneId: record.pane_id,
              socket: targetSocket,
              expectHarness: "agy",
              checkOnly: false,
              allowBusy: opts.allowBusy,
              messageText,
              messageByteLength: deliveryByteLength,
              inlineLarge: opts.inlineLarge,
              fallbackFrom: "agy",
              record,
              secrets,
              signalController,
            }),
          );
        }

        return finalizeResult({
          exitCode: 1,
          payload: {
            ...(res.payload || { status: "not_sent" }),
            route: "agy",
            harness: "agy",
            pane_id: record.pane_id,
            session_id: record.session_id,
            session_name: record.session_name,
            message: scrubSecrets(
              res.payload?.message || "Native agy submission failed before launch",
              secrets,
            ),
          },
        });
      }

      if (canTerminalFallback) {
        return finalizeResult(
          await delegateWezterm({
            paneId: record.pane_id,
            socket: targetSocket,
            expectHarness: "agy",
            checkOnly: opts.checkOnly,
            allowBusy: opts.allowBusy,
            messageText,
            messageByteLength: deliveryByteLength,
            inlineLarge: opts.inlineLarge,
            fallbackFrom: "agy",
            record,
            secrets,
            signalController,
          }),
        );
      }

      return finalizeResult({
        exitCode: 1,
        payload: {
          status: "not_sent",
          reason: "native_unavailable",
          detail: "missing_agy_ls_credentials",
          route: "agy",
          harness: "agy",
          pane_id: record.pane_id,
          session_id: record.session_id,
          session_name: record.session_name,
          message: "Target agy pane lacks native LS credentials (run `node pane-registry.mjs register-self` in the target agy session, or pass --fallback-terminal)",
        },
      });
    }

    // Route 3: Codex or other harness without native credentials in pane registry
    if (canTerminalFallback) {
      return finalizeResult(
        await delegateWezterm({
          paneId: record.pane_id,
          socket: targetSocket,
          expectHarness: record.harness,
          checkOnly: opts.checkOnly,
          allowBusy: opts.allowBusy,
          messageText,
          messageByteLength: deliveryByteLength,
          inlineLarge: opts.inlineLarge,
          fallbackFrom: record.harness,
          record,
          secrets,
          signalController,
        }),
      );
    }

    return finalizeResult({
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
    });
  } finally {
    process.off("SIGINT", onSignal);
    process.off("SIGTERM", onSignal);
    if (opts.unlinkInput && opts.positional.length === 1 && opts.positional[0] !== "-") {
      try {
        if (lstatSync(opts.positional[0]).isFile()) {
          unlinkSync(opts.positional[0]);
        }
      } catch {
        // Best-effort cleanup of caller-owned temporary input file.
      }
    }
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
  const { exitCode, payload, opts } = await runCli();
  if (payload !== null) {
    if (exitCode === 0) {
      if (opts?.quiet) console.log(formatQuietOutput(opts, payload));
      else console.log(JSON.stringify(payload));
    } else {
      console.error(JSON.stringify(payload));
    }
  }
  process.exit(exitCode);
}
