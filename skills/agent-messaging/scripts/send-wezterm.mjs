import { spawn } from "node:child_process";
import { readFileSync, realpathSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  instanceKeyFromSocket,
  listRegisteredPanes,
  resolveSelfPane,
  resolveWeztermBinary,
} from "./pane-registry.mjs";

const VALID_HARNESSES = new Set(["claude", "agy", "codex"]);
const SHELL_NAMES = new Set([
  "sh", "bash", "zsh", "fish", "dash", "ash", "ksh", "csh", "tcsh",
  "pwsh", "powershell", "powershell.exe", "cmd", "cmd.exe",
  "nu", "elvish", "xonsh", "login",
]);

const ANSI_RE = /\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])/g;

const SHELL_PROMPT_PATTERNS = [
  /^PS(?:\s+[^>\r\n]*)?>\s*$/,
  /^[A-Za-z]:\\[^>]*>\s*$/,
  /^[A-Za-z0-9._-]+@[A-Za-z0-9._-]+(?:[:\s][^\r\n]*)?[$#%]\s*$/,
  /^\[[A-Za-z0-9._-]+@[^\]]+\]\s*[$#%]\s*$/,
  /^(?:bash|zsh|sh|dash|ksh|ash|fish)(?:-[\d.]+)?\s*[$#%>]\s*$/i,
  /^➜\s+\S/,
  /^(?:~(?:\/[A-Za-z0-9._/-]*)?|\/[A-Za-z0-9._/-]*)(?:\s+\([^)]*\))?\s*[$#%]\s*$/,
  /^[$#%]\s*$/,
];

const BLOCKING_DIALOG_PATTERNS = [
  /do you trust the files in this folder/i,
  /trust this (?:folder|workspace|directory)/i,
  /quick safety check/i,
  /do you want to (?:proceed|continue|run|edit|create|write|allow)/i,
  /yes,\s*i accept/i,
  /approve\s+or\s+deny|press\s+enter\s+to\s+confirm|esc\s+to\s+cancel/i,
  /select login method|sign in to|please log in|authentication required/i,
  /choose the text style/i,
];

const BUSY_PATTERNS = [
  /esc\s+to\s+interrupt/i,
  /ctrl\+c\s+to\s+(?:interrupt|cancel|stop)/i,
  /\b(?:thinking|working|generating|streaming|running\s+tool|executing)\s*(?:\.{3}|…)/i,
  /[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s+\S/,
  /[✶✻✽✢]\s+[A-Z][a-z]+…/,
];

const usage = [
  "Usage: node send-wezterm.mjs --pane <id> [--socket <sock>] [--expect claude|agy|codex] [--check] [--allow-busy] [UTF8_FILE|-]",
  "No file argument: read MESSAGE. --check: verify process & screen without sending.",
  "Requires explicit --socket or WEZTERM_UNIX_SOCKET. Optional WEZTERM_BIN override (no .cmd/.bat wrappers).",
].join("\n");

export function stripAnsi(text) {
  return String(text || "").replace(ANSI_RE, "");
}

export function classifyScreenTail(screenText) {
  const cleaned = stripAnsi(screenText);
  const nonEmpty = cleaned
    .split(/\r?\n/)
    .map(line => line.trimEnd())
    .filter(line => line.trim().length > 0);
  const tail = nonEmpty.slice(-20);
  if (tail.length === 0) return "ready";

  const lastLine = tail[tail.length - 1].trim();
  for (const pattern of SHELL_PROMPT_PATTERNS) {
    if (pattern.test(lastLine)) return "refused_shell_active";
  }

  const tailJoined = tail.join("\n");
  for (const pattern of BLOCKING_DIALOG_PATTERNS) {
    if (pattern.test(tailJoined)) return "prompt_blocked";
  }
  if (/\b1\.\s*Yes\b/i.test(tailJoined) && /\b[23]\.\s*(?:Yes|No)\b/i.test(tailJoined)) {
    return "prompt_blocked";
  }
  const lastThree = tail.slice(-3).join("\n");
  if (/\[y\/N\]|\[Y\/n\]|\(y\/n\)/.test(lastThree)) {
    return "prompt_blocked";
  }

  const recent = tail.slice(-12).join("\n");
  for (const pattern of BUSY_PATTERNS) {
    if (pattern.test(recent)) return "busy";
  }

  return "ready";
}

function classifyComm(rawComm) {
  const base = rawComm.trim().split(/[/\\]/).pop() || "";
  const name = base.replace(/^-+/, "").toLowerCase();
  if (!name) return { kind: "unknown", name: "" };
  if (name === "claude" || name === "claude.exe" || name.startsWith("claude-")) {
    return { kind: "harness", harness: "claude", name };
  }
  if (
    name === "agy" ||
    name === "agy.exe" ||
    name === "agy-cli" ||
    name === "antigravity" ||
    name.startsWith("antigravity-")
  ) {
    return { kind: "harness", harness: "agy", name };
  }
  if (name === "codex" || name === "codex.exe" || name.startsWith("codex-")) {
    return { kind: "harness", harness: "codex", name };
  }
  if (SHELL_NAMES.has(name)) {
    return { kind: "shell", name };
  }
  return { kind: "other", name };
}

export function parsePsForeground(psStdout) {
  const harnesses = new Set();
  const shells = new Set();
  const others = new Set();
  for (const rawLine of String(psStdout || "").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;
    const match = /^(\S+)\s+(.+)$/.exec(line);
    if (!match) continue;
    const [, stat, comm] = match;
    if (!stat.includes("+")) continue;
    const info = classifyComm(comm);
    if (info.kind === "harness") harnesses.add(info.harness);
    else if (info.kind === "shell") shells.add(info.name);
    else if (info.name) others.add(info.name);
  }
  return {
    harnesses: [...harnesses],
    shells: [...shells],
    others: [...others],
  };
}

function spawnCommand(binary, args, opts = {}) {
  if (/\.(cmd|bat)$/i.test(binary)) {
    return Promise.resolve({
      launched: false,
      code: null,
      stdout: "",
      stderr: "",
      error: new Error("Shell wrapper binaries (.cmd/.bat) are rejected"),
    });
  }
  const jsLauncher = /\.[cm]?js$/i.test(binary);
  const execBin = jsLauncher ? process.execPath : binary;
  const execArgs = jsLauncher ? [path.resolve(binary), ...args] : args;
  const timeoutMs = opts.timeoutMs ?? 10000;
  const maxStdout = opts.maxStdout ?? 512 * 1024;
  const maxStderr = opts.maxStderr ?? 8192;

  return new Promise(resolvePromise => {
    let child;
    try {
      child = spawn(execBin, execArgs, {
        env: opts.env ?? process.env,
        stdio: ["pipe", "pipe", "pipe"],
        windowsHide: true,
        shell: false,
      });
    } catch (error) {
      resolvePromise({ launched: false, code: null, stdout: "", stderr: "", error });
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
      if (opts.signalController) {
        opts.signalController.activeChild = null;
      }
      resolvePromise(result);
    };

    const killChild = reason => {
      if (settled) return;
      if (reason === "timeout") timedOut = true;
      else interrupted = true;
      try {
        child.kill("SIGKILL");
      } catch {
        // Ignore already-exited child errors.
      }
    };

    if (opts.signalController) {
      const stopFn = () => killChild("signal");
      opts.signalController.activeChild = { kill: stopFn, stop: stopFn };
      if (opts.signalController.aborted) {
        killChild("signal");
      }
    }

    const timer = setTimeout(() => killChild("timeout"), timeoutMs);

    child.stdout.setEncoding("utf8");
    child.stdout.on("data", chunk => {
      if (stdout.length < maxStdout) {
        stdout += chunk.slice(0, maxStdout - stdout.length);
      }
    });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", chunk => {
      if (stderr.length < maxStderr) {
        stderr += chunk.slice(0, maxStderr - stderr.length);
      }
    });
    child.stdin.on("error", () => {});

    child.once("spawn", () => {
      launched = true;
      if (opts.stdin !== undefined) {
        child.stdin.end(opts.stdin);
      } else {
        child.stdin.end();
      }
    });
    child.once("error", error => {
      finish({ launched, code: null, stdout, stderr, timedOut, interrupted, error });
    });
    child.once("close", code => {
      finish({ launched, code, stdout, stderr, timedOut, interrupted, error: null });
    });
  });
}

export async function verifyForegroundProcess({
  paneId,
  socket,
  ttyName,
  expectHarness,
  env = process.env,
  platform = process.platform,
  registryOpts = {},
  psRunner = null,
  signalController = null,
}) {
  // Tier 1: Live pane registry record matching this socket instance and pane ID.
  const registered = listRegisteredPanes({
    ...registryOpts,
    env,
    platform,
    socket,
    includeDead: false,
  });
  const match = registered.find(rec => rec.pane_id === String(paneId));
  if (match) {
    if (expectHarness && match.harness !== expectHarness) {
      return {
        ok: false,
        status: "refused_unverified_process",
        harness: match.harness,
        message: `Registered pane harness (${match.harness}) does not match --expect ${expectHarness}`,
      };
    }
    return {
      ok: true,
      harness: match.harness,
      verification: "registry",
      record: match,
    };
  }

  // Tier 2: No live registry record. Windows fails closed; Unix inspects foreground TTY via ps.
  if (platform === "win32") {
    return {
      ok: false,
      status: "refused_unverified_process",
      harness: null,
      message: "No live pane registry record on Windows; refusing unverified foreground process",
    };
  }

  if (typeof ttyName !== "string" || !ttyName.trim()) {
    return {
      ok: false,
      status: "refused_unverified_process",
      harness: null,
      message: "No live registry record and target pane reports no TTY; refusing unverified process",
    };
  }

  const ttyArg = ttyName.trim().replace(/^\/dev\//, "");
  if (!ttyArg || ttyArg.startsWith("-") || !/^[A-Za-z0-9/_.-]+$/.test(ttyArg)) {
    return {
      ok: false,
      status: "refused_unverified_process",
      harness: null,
      message: "Target pane TTY name is invalid; refusing unverified process",
    };
  }

  const psBin = env.PS_BIN || "ps";
  const psResult = psRunner
    ? await psRunner(ttyArg)
    : await spawnCommand(psBin, ["-t", ttyArg, "-o", "stat=,comm="], {
        env,
        timeoutMs: 5000,
        signalController,
      });

  if (!psResult || psResult.error || psResult.timedOut || psResult.interrupted || psResult.code !== 0) {
    return {
      ok: false,
      status: "refused_unverified_process",
      harness: null,
      message: "Cannot verify foreground TTY process via ps; refusing terminal input",
    };
  }

  const fg = parsePsForeground(psResult.stdout);
  if (fg.harnesses.length > 0) {
    if (expectHarness) {
      if (!fg.harnesses.includes(expectHarness)) {
        return {
          ok: false,
          status: "refused_unverified_process",
          harness: fg.harnesses[0],
          message: `Foreground process (${fg.harnesses.join(",")}) does not match --expect ${expectHarness}`,
        };
      }
      return { ok: true, harness: expectHarness, verification: "ps" };
    }
    return { ok: true, harness: fg.harnesses[0], verification: "ps" };
  }

  if (fg.shells.length > 0) {
    return {
      ok: false,
      status: "refused_shell_active",
      harness: null,
      message: "An interactive shell is in the foreground of the target pane; refusing terminal input",
    };
  }

  return {
    ok: false,
    status: "refused_unverified_process",
    harness: null,
    message: "No verified agent harness is in the foreground of the target pane",
  };
}

function parseDelayMs(raw, fallback = 150) {
  if (raw === undefined || raw === null || raw === "") return fallback;
  const num = Number(raw);
  if (!Number.isFinite(num) || num < 0) return fallback;
  return Math.min(Math.floor(num), 10000);
}

function sleep(ms) {
  if (ms <= 0) return Promise.resolve();
  return new Promise(resolve => setTimeout(resolve, ms));
}

function parseArgs(argv) {
  let pane = null;
  let socket = null;
  let expectHarness = null;
  let checkOnly = false;
  let allowBusy = false;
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
    } else if (arg === "--check") {
      checkOnly = true;
    } else if (arg === "--allow-busy") {
      allowBusy = true;
    } else if (arg === "--pane") {
      if (i + 1 >= argv.length) return { error: "Missing value for --pane" };
      pane = argv[++i];
    } else if (arg.startsWith("--pane=")) {
      pane = arg.slice("--pane=".length);
    } else if (arg === "--socket") {
      if (i + 1 >= argv.length) return { error: "Missing value for --socket" };
      socket = argv[++i];
    } else if (arg.startsWith("--socket=")) {
      socket = arg.slice("--socket=".length);
    } else if (arg === "--expect") {
      if (i + 1 >= argv.length) return { error: "Missing value for --expect" };
      expectHarness = argv[++i];
    } else if (arg.startsWith("--expect=")) {
      expectHarness = arg.slice("--expect=".length);
    } else if (arg.startsWith("-") && arg !== "-") {
      return { error: `Unknown option: ${arg}` };
    } else {
      positional.push(arg);
    }
  }

  return { help, pane, socket, expectHarness, checkOnly, allowBusy, positional };
}

function readMessageInput(source, env) {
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
  if (content.includes("\0")) {
    return { error: "Terminal message cannot contain NUL bytes" };
  }
  if (content.length === 0) {
    return { error: "Refusing to send an empty message to a terminal pane" };
  }
  return { content };
}

async function executeWeztermOperation({
  paneId,
  socket = null,
  content = null,
  expectHarness = null,
  checkOnly = false,
  allowBusy = false,
  allowSelf = false,
  skipProcessCheck = false,
  env = process.env,
  platform = process.platform,
  binary = null,
  submitDelayMs = undefined,
  signalController = null,
} = {}) {
  const paneStr = paneId !== null && paneId !== undefined ? String(paneId) : null;
  if (paneStr === null || !/^\d+$/.test(paneStr)) {
    return { exitCode: 1, payload: { status: "not_sent", message: "Require numeric --pane <id>" } };
  }
  if (expectHarness !== null && expectHarness !== undefined && !VALID_HARNESSES.has(expectHarness)) {
    return {
      exitCode: 1,
      payload: { status: "not_sent", message: "--expect must be one of claude, agy, or codex" },
    };
  }

  const resolvedSocket = socket || env?.WEZTERM_UNIX_SOCKET;
  if (!resolvedSocket || !resolvedSocket.trim()) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Require explicit --socket or WEZTERM_UNIX_SOCKET; refusing bare default instance",
      },
    };
  }

  const resolvedBin = binary || resolveWeztermBinary(env, platform);
  if (/\.(cmd|bat)$/i.test(resolvedBin)) {
    return {
      exitCode: 1,
      payload: { status: "not_sent", message: "Use a native WEZTERM_BIN executable, not a shell wrapper" },
    };
  }

  if (!allowSelf) {
    const targetInstance = instanceKeyFromSocket(resolvedSocket, platform);
    const envPane = env?.WEZTERM_PANE;
    const envSock = env?.WEZTERM_UNIX_SOCKET;
    if (
      envPane &&
      envSock &&
      String(envPane) === paneStr &&
      instanceKeyFromSocket(envSock, platform) === targetInstance
    ) {
      return {
        exitCode: 1,
        payload: { status: "not_sent", message: "Target is the sender's own WezTerm pane" },
      };
    }
    const self = resolveSelfPane(env, { platform });
    if (
      self &&
      self.pane_id === paneStr &&
      self.instance_key === targetInstance &&
      self.instance_key !== "_nosock"
    ) {
      return {
        exitCode: 1,
        payload: { status: "not_sent", message: "Target is the sender's own WezTerm pane" },
      };
    }
  }

  if (!checkOnly) {
    if (content === undefined || content === null) {
      return {
        exitCode: 1,
        payload: { status: "not_sent", message: "Supply a UTF-8 file, - for stdin, or MESSAGE" },
      };
    }
    const text = String(content);
    if (text.includes("\0")) {
      return {
        exitCode: 1,
        payload: { status: "not_sent", message: "Terminal message cannot contain NUL bytes" },
      };
    }
    if (text.length === 0) {
      return {
        exitCode: 1,
        payload: { status: "not_sent", message: "Refusing to send an empty message to a terminal pane" },
      };
    }
  }

  const wezEnv = { ...env, WEZTERM_UNIX_SOCKET: resolvedSocket };
  delete wezEnv.WEZTERM_PANE;

  // Guardrail (b): confirm target pane exists in this WezTerm instance.
  const listRes = await spawnCommand(resolvedBin, ["cli", "--no-auto-start", "list", "--format", "json"], {
    env: wezEnv,
    timeoutMs: 8000,
    signalController,
  });
  if (!listRes.launched || listRes.error || listRes.timedOut || listRes.interrupted || listRes.code !== 0) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        message: "Cannot query target WezTerm instance via wezterm cli list",
      },
    };
  }

  let panes;
  try {
    panes = JSON.parse(listRes.stdout);
    if (!Array.isArray(panes)) throw new Error("not array");
  } catch {
    return {
      exitCode: 1,
      payload: { status: "not_sent", message: "Invalid JSON from wezterm cli list" },
    };
  }

  const paneInfo = panes.find(item => item && String(item.pane_id) === paneStr);
  if (!paneInfo) {
    return {
      exitCode: 1,
      payload: {
        status: "not_found",
        pane_id: paneStr,
        harness: null,
        title: null,
        message: "Target pane not found in WezTerm instance",
      },
    };
  }

  const title = typeof paneInfo.title === "string"
    ? paneInfo.title.slice(0, 160)
    : typeof paneInfo.tab_title === "string"
      ? paneInfo.tab_title.slice(0, 160)
      : "";
  const ttyName = typeof paneInfo.tty_name === "string" ? paneInfo.tty_name : null;

  // Guardrail (c): foreground process verification (Tier 1 registry -> Tier 2 Unix ps / Win fail-closed).
  // Programmatic callers (e.g. spawn-executor.mjs delivering to a pane it just spawned) may set skipProcessCheck.
  let harness = expectHarness ?? null;
  if (!skipProcessCheck) {
    const procCheck = await verifyForegroundProcess({
      paneId: paneStr,
      socket: resolvedSocket,
      ttyName,
      expectHarness,
      env,
      platform,
      signalController,
    });
    if (!procCheck.ok) {
      return {
        exitCode: 1,
        payload: {
          status: procCheck.status,
          pane_id: paneStr,
          harness: procCheck.harness ?? null,
          title,
          message: procCheck.message,
        },
      };
    }
    harness = procCheck.harness;
  }

  // Guardrail (d): local screen-tail check (never dumps screen text).
  const beforeRes = await spawnCommand(resolvedBin, ["cli", "--no-auto-start", "get-text", "--pane-id", paneStr], {
    env: wezEnv,
    timeoutMs: 8000,
    signalController,
  });
  if (!beforeRes.launched || beforeRes.error || beforeRes.timedOut || beforeRes.interrupted || beforeRes.code !== 0) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        pane_id: paneStr,
        harness,
        title,
        message: "Cannot read target pane screen state before sending",
      },
    };
  }

  const beforeState = classifyScreenTail(beforeRes.stdout);
  if (beforeState === "refused_shell_active") {
    return {
      exitCode: 1,
      payload: {
        status: "refused_shell_active",
        pane_id: paneStr,
        harness,
        title,
        message: "Target pane tail shows an active shell prompt; refusing terminal input",
      },
    };
  }
  if (beforeState === "prompt_blocked") {
    return {
      exitCode: 1,
      payload: {
        status: "prompt_blocked",
        pane_id: paneStr,
        harness,
        title,
        message: "Target pane shows a blocking prompt or dialog; resolve it before sending",
      },
    };
  }

  if (checkOnly) {
    return {
      exitCode: 0,
      payload: {
        status: beforeState,
        pane_id: paneStr,
        harness,
        title,
      },
    };
  }

  if (beforeState === "busy" && !allowBusy) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        reason: "busy",
        pane_id: paneStr,
        harness,
        title,
        message: "Target pane appears busy; pass --allow-busy to submit anyway",
      },
    };
  }

  // Guardrail (e): bracketed paste via stdin -> brief delay -> --no-paste "\r" -> single read-back.
  const pasteRes = await spawnCommand(resolvedBin, ["cli", "--no-auto-start", "send-text", "--pane-id", paneStr], {
    env: wezEnv,
    stdin: Buffer.from(String(content), "utf8"),
    timeoutMs: 10000,
    signalController,
  });
  if (!pasteRes.launched) {
    return {
      exitCode: 1,
      payload: {
        status: "not_sent",
        pane_id: paneStr,
        harness,
        title,
        message: "Cannot launch wezterm cli send-text",
      },
    };
  }
  if (pasteRes.error || pasteRes.timedOut || pasteRes.interrupted || pasteRes.code !== 0) {
    return {
      exitCode: 2,
      payload: {
        status: "unconfirmed",
        pane_id: paneStr,
        harness,
        title,
        message: "Bracketed paste did not complete cleanly; inspect the pane before resending",
      },
    };
  }

  const delayMs =
    submitDelayMs !== undefined
      ? parseDelayMs(submitDelayMs, 150)
      : parseDelayMs(env?.WEZTERM_SUBMIT_DELAY_MS, 150);
  await sleep(delayMs);
  if (signalController?.aborted) {
    return {
      exitCode: 2,
      payload: {
        status: "unconfirmed",
        pane_id: paneStr,
        harness,
        title,
        message: "Interrupted after paste before submitting Enter; inspect the pane before resending",
      },
    };
  }

  const enterRes = await spawnCommand(
    resolvedBin,
    ["cli", "--no-auto-start", "send-text", "--no-paste", "--pane-id", paneStr],
    {
      env: wezEnv,
      stdin: Buffer.from("\r", "utf8"),
      timeoutMs: 10000,
      signalController,
    },
  );
  if (!enterRes.launched || enterRes.error || enterRes.timedOut || enterRes.interrupted || enterRes.code !== 0) {
    return {
      exitCode: 2,
      payload: {
        status: "unconfirmed",
        pane_id: paneStr,
        harness,
        title,
        message: "Enter key submission failed after paste; inspect the pane before resending",
      },
    };
  }

  await sleep(Math.min(delayMs, 100));
  const afterRes = await spawnCommand(resolvedBin, ["cli", "--no-auto-start", "get-text", "--pane-id", paneStr], {
    env: wezEnv,
    timeoutMs: 8000,
    signalController,
  });
  if (!afterRes.launched || afterRes.error || afterRes.timedOut || afterRes.interrupted || afterRes.code !== 0) {
    return {
      exitCode: 2,
      payload: {
        status: "unconfirmed",
        pane_id: paneStr,
        harness,
        title,
        message: "Submitted input but read-back verification failed; inspect the pane before resending",
      },
    };
  }

  const afterState = classifyScreenTail(afterRes.stdout);
  if (afterState === "prompt_blocked") {
    return {
      exitCode: 2,
      payload: {
        status: "unconfirmed",
        reason: "prompt_blocked_after_send",
        pane_id: paneStr,
        harness,
        title,
        message: "A blocking prompt appeared after submission; inspect the pane before resending",
      },
    };
  }
  if (afterState === "refused_shell_active") {
    return {
      exitCode: 2,
      payload: {
        status: "unconfirmed",
        reason: "shell_active_after_send",
        pane_id: paneStr,
        harness,
        title,
        message: "A shell prompt appeared after submission; inspect the pane before resending",
      },
    };
  }
  if (skipProcessCheck && harness === "agy" && afterState === "ready") {
    // A startup redraw can change the status line without accepting a task.
    const prefix = String(content).replace(/\s+/g, "").slice(0, 32);
    const screen = stripAnsi(afterRes.stdout).replace(/\s+/g, "");
    if (!prefix || !screen.includes(prefix)) {
      return {
        exitCode: 2,
        payload: {
          status: "unconfirmed",
          reason: "startup_redraw",
          pane_id: paneStr,
          harness,
          title,
          message: "No task echo or activity after agy startup. Inspect the existing pane before resending.",
        },
      };
    }
  }
  if (afterRes.stdout === beforeRes.stdout) {
    return {
      exitCode: 2,
      payload: {
        status: "unconfirmed",
        reason: "screen_unchanged",
        pane_id: paneStr,
        harness,
        title,
        message: "Pane screen did not change on read-back; inspect the pane before resending",
      },
    };
  }

  return {
    exitCode: 0,
    payload: {
      status: "submitted",
      pane_id: paneStr,
      harness,
      title,
      message: "Submitted via WezTerm terminal fallback; model consumption is not confirmed",
    },
  };
}

export async function checkWeztermPane(opts = {}) {
  return executeWeztermOperation({ ...opts, checkOnly: true });
}

export async function sendWeztermText(opts = {}) {
  return executeWeztermOperation({ ...opts, checkOnly: false });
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
  if (parsed.positional.length > 1 || (parsed.checkOnly && parsed.positional.length > 0)) {
    return { exitCode: 1, payload: { status: "not_sent", message: usage } };
  }

  let content = null;
  if (!parsed.checkOnly) {
    const msg = readMessageInput(parsed.positional[0], process.env);
    if (msg.error) {
      return { exitCode: 1, payload: { status: "not_sent", message: msg.error } };
    }
    content = msg.content;
  }

  const signalController = { aborted: false, activeChild: null };
  const onSignal = () => {
    signalController.aborted = true;
    signalController.activeChild?.kill();
  };
  process.on("SIGINT", onSignal);
  process.on("SIGTERM", onSignal);

  try {
    return await executeWeztermOperation({
      paneId: parsed.pane,
      socket: parsed.socket,
      content,
      expectHarness: parsed.expectHarness,
      checkOnly: parsed.checkOnly,
      allowBusy: parsed.allowBusy,
      env: process.env,
      platform: process.platform,
      signalController,
    });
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
