import { spawn } from "node:child_process";
import { readFileSync, realpathSync, statSync, unlinkSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { armAgentCallback, instanceKeyFromSocket, listRegisteredPanes, resolveSelfPane, resolveWeztermBinary } from "./pane-registry.mjs";
import { classifyScreenTail, sendWeztermText, stripAnsi } from "./send-wezterm.mjs";
import { DEFAULT_SPILL_BYTES, spillMessage } from "./message-body.mjs";

const VALID_HARNESSES = new Set(["claude", "agy"]);
const VALID_PERMISSION_MODES = new Set(["yolo", "default", "acceptEdits", "plan"]);

// The child is a different session. Keep configuration such as CODEX_HOME,
// but do not let the child mistake its planner for itself on the return trip.
const CODEX_SESSION_KEYS = [
  "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_TOOL_CALL_ID", "CODEX_APP_TOOLS_PIPE_PATH",
  "CODEX_MCP_PARENT_PID", "CODEX_MCP_PARENT_BINDING", "CODEX_TASK_WORKSPACE_VERIFYING_IDENTITY",
];

const READY_INDICATOR_PATTERNS = [
  /^\s*[❯›>](?:\s|$)/m,
  /bypass permissions/i,
  /shift\+tab to cycle/i,
  /\?\s+for\s+(?:shortcuts|help)/i,
  /type a message|ask anything|send a message/i,
  /\bclaude code\b/i,
  /\bantigravity\b/i,
];

const LOADING_LINE_PATTERNS = [
  /^\s*(?:loading|starting|initializing|connecting|booting)\b/i,
];

const DIALOG_HINT_PATTERNS = [
  /do you trust the files in this folder/i,
  /trust this (?:folder|workspace|directory)/i,
  /quick safety check/i,
  /do you want to (?:proceed|continue|run|edit|create|write|allow)/i,
  /yes,\s*i accept/i,
  /approve\s+or\s+deny|press\s+enter\s+to\s+confirm|esc\s+to\s+cancel/i,
  /select login method|sign in to|please log in|authentication required/i,
  /choose the text style/i,
  /\[y\/N\]|\[Y\/n\]|\(y\/n\)/,
];

const usage = [
  'Usage: node spawn-executor.mjs --cwd <checkout> --title "<tab title>"',
  "         [--harness claude|agy] [--profile default|deepseek|<settings_path>]",
  "         [--effort <level>] [--model <id>] [--permission-mode yolo|default|acceptEdits|plan]",
  "         [--name <session_name>] [--planner-pane <id>] [--planner-socket <sock>]",
  '         [--task "<brief>" | --task-file <abs_path> | -]',
  "         [--reply-to-self | --reply-to-pane <id> | --no-reply] [--result-file <abs_path>]",
  "         [--ready-timeout-ms <ms, default 15000>] [--keep-shell] [--quiet|-q]",
  "         [-- <program> [arg...]]",
  "The default Claude launch uses local settings. After --, give the executor command and its leading",
  "arguments. It overrides CLAUDE_BIN / AGY_BIN and receives the selected harness flags at the end.",
  "Spawns an interactive executor tab in the planner's WezTerm window, verifies placement & TUI readiness,",
  "optionally arms a one-shot callback and delivers the first task, returning 1 compact status line.",
].join("\n");

function psQuote(value) {
  // PowerShell also accepts typographic single quotes as string delimiters.
  return `'${String(value).replace(/['\u2018-\u201b]/g, "$&$&")}'`;
}

function joinHomePath(homeDir, segments, platform) {
  const useWin =
    platform === "win32" && !(process.platform !== "win32" && typeof homeDir === "string" && homeDir.startsWith("/"));
  return (useWin ? path.win32 : path.posix).join(homeDir, ...segments);
}

function expandProfilePath(profile, homeDir, platform) {
  if (profile === "deepseek") {
    return joinHomePath(homeDir, [".claude", "deepseek.json"], platform);
  }
  if (profile === "default") return null;
  if (profile.startsWith("~/") || profile.startsWith("~\\")) {
    const rest = profile.slice(2).split(/[/\\]+/).filter(Boolean);
    return joinHomePath(homeDir, rest, platform);
  }
  return profile;
}

export function buildCleanLaunchArgv({
  harness = "claude",
  profile = "default",
  commandArgv = null,
  effort = undefined,
  model = null,
  permissionMode = "yolo",
  name = null,
  keepShell = false,
  platform = process.platform,
  homeDir = os.homedir(),
  env = process.env,
  claudeBin = null,
  agyBin = null,
} = {}) {
  if (!VALID_HARNESSES.has(harness)) {
    throw new Error(`Unsupported harness: ${harness}`);
  }
  if (!VALID_PERMISSION_MODES.has(permissionMode)) {
    throw new Error(`Unsupported permission mode: ${permissionMode}`);
  }

  if (commandArgv !== null && (!Array.isArray(commandArgv) || typeof commandArgv[0] !== "string" || !commandArgv[0].trim())) {
    throw new Error("Expected an executor program after --");
  }
  const envBin = harness === "claude" ? env?.CLAUDE_BIN : env?.AGY_BIN;
  const fallbackBin = harness === "claude" ? "claude" : (platform === "win32" ? "agy.exe" : "agy");
  const defaultBin = (harness === "claude" ? claudeBin : agyBin) || (typeof envBin === "string" && envBin.trim() ? envBin : fallbackBin);
  const targetArgv = commandArgv === null ? [defaultBin] : commandArgv.map(String);
  if (harness === "claude") {
    const settingsPath = expandProfilePath(profile ?? "default", homeDir, platform);
    if (settingsPath) {
      targetArgv.push("--settings", settingsPath);
    }
    if (permissionMode === "yolo") {
      targetArgv.push("--dangerously-skip-permissions");
    } else {
      targetArgv.push("--permission-mode", permissionMode);
    }
    const resolvedEffort = effort === undefined ? "max" : effort;
    if (resolvedEffort && resolvedEffort !== "none") {
      targetArgv.push("--effort", String(resolvedEffort));
    }
    if (model) {
      targetArgv.push("--model", String(model));
    }
    if (name) {
      targetArgv.push("-n", String(name));
    }
  } else {
    if (permissionMode === "yolo") {
      targetArgv.push("--dangerously-skip-permissions");
    } else if (permissionMode === "acceptEdits") {
      targetArgv.push("--mode", "accept-edits");
    } else if (permissionMode === "plan") {
      targetArgv.push("--mode", "plan");
    }
    if (model) {
      targetArgv.push("--model", String(model));
    }
  }

  for (const arg of targetArgv) {
    if (String(arg).includes("\0")) {
      throw new Error("Launch arguments cannot contain NUL bytes");
    }
  }

  if (platform === "win32") {
    const shellBin = env?.SPAWN_WINDOWS_SHELL || "pwsh";
    const invocation = `& ${targetArgv.map(psQuote).join(" ")}`;
    const psScript = [
      `Remove-Item Env:NO_COLOR,${CODEX_SESSION_KEYS.map(k => "Env:" + k).join(",")} -ErrorAction SilentlyContinue`,
      "Get-ChildItem Env: | Where-Object { $_.Name -match '^(CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_|ANTIGRAVITY_)' } | Remove-Item",
      invocation,
    ].join("; ");
    const argv = [shellBin, "-NoProfile"];
    if (keepShell) argv.push("-NoExit");
    argv.push("-Command", psScript);
    return argv;
  }

  const unsetLoop =
    `unset ${CODEX_SESSION_KEYS.join(" ")}; ` +
    'for v in $(env | sed -nE \'s/^(NO_COLOR|CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_[A-Za-z0-9_]*|ANTIGRAVITY_[A-Za-z0-9_]*)=.*/\\1/p\'); do unset "$v"; done';
  const shScript = keepShell
    ? `${unsetLoop}; "$@"; exec "\${SHELL:-sh}"`
    : `${unsetLoop}; exec "$@"`;
  return ["sh", "-c", shScript, "spawn-executor", ...targetArgv];
}

export function classifyStartupScreen(screenText, { classifyScreenTail, stripAnsi, harness }) {
  const cleaned = stripAnsi(screenText);
  if (/transcript saving is off/i.test(cleaned)) {
    return { state: "transcript_saving_off", hint: "Transcript saving is off" };
  }

  const nonEmpty = cleaned
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(line => line.length > 0);
  if (nonEmpty.length === 0) {
    return { state: "starting", hint: null };
  }

  const tailState = classifyScreenTail(screenText);
  if (tailState === "prompt_blocked") {
    const tail = nonEmpty.slice(-20);
    const matchLine =
      tail.find(line => DIALOG_HINT_PATTERNS.some(re => re.test(line))) ||
      tail[tail.length - 1] ||
      "Interactive prompt detected";
    return { state: "prompt_blocked", hint: matchLine.slice(0, 120) };
  }

  if (tailState === "refused_shell_active" || tailState === "busy") {
    return { state: "starting", hint: null };
  }

  const lastLine = nonEmpty[nonEmpty.length - 1];
  if (LOADING_LINE_PATTERNS.some(re => re.test(lastLine))) {
    return { state: "starting", hint: null };
  }

  const tailJoined = nonEmpty.slice(-20).join("\n");
  // agy draws its banner before the composer is listening for input.
  if (harness === "agy") {
    const hasEditor = /^(?:[›❯>])(?:\s|$)/m.test(tailJoined);
    const hasFooter = /(?:\bagy v\d|shift\+tab to cycle|ask anything|\? for help)/i.test(tailJoined);
    return { state: hasEditor && hasFooter ? "ready" : "starting", hint: null };
  }
  if (READY_INDICATOR_PATTERNS.some(re => re.test(tailJoined))) {
    return { state: "ready", hint: null };
  }

  return { state: "starting", hint: null };
}

export function parseArgs(argv) {
  let cwd = null;
  let title = null;
  let harness = "claude";
  let profile = "default";
  let commandArgv = null;
  let effort = undefined;
  let model = null;
  let permissionMode = "yolo";
  let name = null;
  let plannerPane = null;
  let plannerSocket = null;
  let task = null;
  let taskFile = null;
  let taskFromStdin = false;
  let replyToSelf = false;
  let noReply = false;
  let replyToPane = null;
  let resultFile = null;
  let readyTimeoutMs = 15000;
  let keepShell = false;
  let quiet = false;
  let help = false;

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
      if (help) break;
      commandArgv = argv.slice(i + 1);
      if (typeof commandArgv[0] !== "string" || !commandArgv[0].trim()) {
        return { error: "Expected an executor program after --" };
      }
      break;
    } else if (arg === "--help" || arg === "-h") {
      help = true;
    } else if (arg === "-") {
      taskFromStdin = true;
    } else if (arg === "--no-reply") {
      noReply = true;
    } else if (arg === "--reply-to-self") {
      replyToSelf = true;
    } else if (arg === "--keep-shell") {
      keepShell = true;
    } else if (arg === "--quiet" || arg === "-q") {
      quiet = true;
    } else if (arg === "--cwd" || arg.startsWith("--cwd=")) {
      const r = readOptValue(arg, i, "--cwd");
      if (r.error) return { error: r.error };
      cwd = r.value;
      i = r.nextIdx;
    } else if (arg === "--title" || arg.startsWith("--title=")) {
      const r = readOptValue(arg, i, "--title");
      if (r.error) return { error: r.error };
      title = r.value;
      i = r.nextIdx;
    } else if (arg === "--harness" || arg.startsWith("--harness=")) {
      const r = readOptValue(arg, i, "--harness");
      if (r.error) return { error: r.error };
      harness = r.value;
      i = r.nextIdx;
    } else if (arg === "--profile" || arg.startsWith("--profile=")) {
      const r = readOptValue(arg, i, "--profile");
      if (r.error) return { error: r.error };
      profile = r.value;
      i = r.nextIdx;
    } else if (arg === "--effort" || arg.startsWith("--effort=")) {
      const r = readOptValue(arg, i, "--effort");
      if (r.error) return { error: r.error };
      effort = r.value;
      i = r.nextIdx;
    } else if (arg === "--model" || arg.startsWith("--model=")) {
      const r = readOptValue(arg, i, "--model");
      if (r.error) return { error: r.error };
      model = r.value;
      i = r.nextIdx;
    } else if (arg === "--permission-mode" || arg.startsWith("--permission-mode=")) {
      const r = readOptValue(arg, i, "--permission-mode");
      if (r.error) return { error: r.error };
      permissionMode = r.value;
      i = r.nextIdx;
    } else if (arg === "--name" || arg.startsWith("--name=")) {
      const r = readOptValue(arg, i, "--name");
      if (r.error) return { error: r.error };
      name = r.value;
      i = r.nextIdx;
    } else if (arg === "--planner-pane" || arg.startsWith("--planner-pane=")) {
      const r = readOptValue(arg, i, "--planner-pane");
      if (r.error) return { error: r.error };
      plannerPane = r.value;
      i = r.nextIdx;
    } else if (arg === "--planner-socket" || arg.startsWith("--planner-socket=")) {
      const r = readOptValue(arg, i, "--planner-socket");
      if (r.error) return { error: r.error };
      plannerSocket = r.value;
      i = r.nextIdx;
    } else if (arg === "--task" || arg.startsWith("--task=")) {
      const r = readOptValue(arg, i, "--task");
      if (r.error) return { error: r.error };
      task = r.value;
      i = r.nextIdx;
    } else if (arg === "--task-file" || arg.startsWith("--task-file=")) {
      const r = readOptValue(arg, i, "--task-file");
      if (r.error) return { error: r.error };
      taskFile = r.value;
      i = r.nextIdx;
    } else if (arg === "--reply-to-pane" || arg.startsWith("--reply-to-pane=")) {
      const r = readOptValue(arg, i, "--reply-to-pane");
      if (r.error) return { error: r.error };
      replyToPane = r.value;
      i = r.nextIdx;
    } else if (arg === "--result-file" || arg.startsWith("--result-file=")) {
      const r = readOptValue(arg, i, "--result-file");
      if (r.error) return { error: r.error };
      resultFile = r.value;
      i = r.nextIdx;
    } else if (arg === "--ready-timeout-ms" || arg.startsWith("--ready-timeout-ms=")) {
      const r = readOptValue(arg, i, "--ready-timeout-ms");
      if (r.error) return { error: r.error };
      const parsed = Number(r.value);
      if (!Number.isFinite(parsed) || parsed < 50) {
        return { error: "--ready-timeout-ms must be a number >= 50" };
      }
      readyTimeoutMs = Math.min(Math.floor(parsed), 120000);
      i = r.nextIdx;
    } else {
      return { error: `Unknown argument: ${arg}` };
    }
  }

  return {
    help,
    cwd,
    title,
    harness,
    profile,
    commandArgv,
    effort,
    model,
    permissionMode,
    name,
    plannerPane,
    plannerSocket,
    task,
    taskFile,
    taskFromStdin,
    replyToSelf,
    noReply,
    replyToPane,
    resultFile,
    readyTimeoutMs,
    keepShell,
    quiet,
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
      if (opts.signalController) opts.signalController.activeChild = null;
      resolvePromise(result);
    };

    const killChild = reason => {
      if (settled) return;
      if (reason === "timeout") timedOut = true;
      else interrupted = true;
      try {
        child.kill("SIGKILL");
      } catch {
        // Ignore already-exited child.
      }
    };

    if (opts.signalController) {
      const stopFn = () => killChild("signal");
      opts.signalController.activeChild = { kill: stopFn, stop: stopFn };
      if (opts.signalController.aborted) killChild("signal");
    }

    const timer = setTimeout(() => killChild("timeout"), timeoutMs);

    child.stdout.setEncoding("utf8");
    child.stdout.on("data", chunk => {
      if (stdout.length < 512 * 1024) stdout += chunk.slice(0, 512 * 1024 - stdout.length);
    });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", chunk => {
      if (stderr.length < 8192) stderr += chunk.slice(0, 8192 - stderr.length);
    });
    child.stdin.on("error", () => {});

    child.once("spawn", () => {
      launched = true;
      child.stdin.end();
    });
    child.once("error", error => {
      finish({ launched, code: null, stdout, stderr, timedOut, interrupted, error });
    });
    child.once("close", code => {
      finish({ launched, code, stdout, stderr, timedOut, interrupted, error: null });
    });
  });
}

function parsePollMs(raw, fallback = 250) {
  if (raw === undefined || raw === null || raw === "") return fallback;
  const num = Number(raw);
  if (!Number.isFinite(num) || num < 0) return fallback;
  return Math.min(Math.floor(num), 5000);
}

function sleep(ms) {
  if (ms <= 0) return Promise.resolve();
  return new Promise(resolve => setTimeout(resolve, ms));
}

async function listWeztermPanes(binary, wezEnv, signalController) {
  const res = await spawnCommand(binary, ["cli", "--no-auto-start", "list", "--format", "json"], {
    env: wezEnv,
    timeoutMs: 8000,
    signalController,
  });
  if (!res.launched || res.error || res.timedOut || res.interrupted || res.code !== 0) {
    return { ok: false, error: "Cannot query WezTerm instance via wezterm cli list" };
  }
  try {
    const parsed = JSON.parse(res.stdout);
    if (!Array.isArray(parsed)) return { ok: false, error: "Invalid JSON from wezterm cli list" };
    return { ok: true, panes: parsed };
  } catch {
    return { ok: false, error: "Invalid JSON from wezterm cli list" };
  }
}

async function killWeztermPane(binary, wezEnv, paneId) {
  try {
    await spawnCommand(binary, ["cli", "--no-auto-start", "kill-pane", "--pane-id", String(paneId)], {
      env: wezEnv,
      timeoutMs: 5000,
    });
  } catch {
    // Best-effort cleanup.
  }
}

async function runCli() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    console.log(usage);
    return { exitCode: 0, payload: null, opts };
  }
  if (opts.error) {
    return { exitCode: 1, payload: { status: "error", message: opts.error }, opts };
  }
  if (!opts.cwd || !opts.cwd.trim()) {
    return { exitCode: 1, payload: { status: "error", message: "Require --cwd <checkout>" }, opts };
  }
  if (!opts.title || !opts.title.trim()) {
    return { exitCode: 1, payload: { status: "error", message: 'Require --title "<tab title>"' }, opts };
  }
  if (!VALID_HARNESSES.has(opts.harness)) {
    return { exitCode: 1, payload: { status: "error", message: "--harness must be claude or agy" }, opts };
  }
  if (!VALID_PERMISSION_MODES.has(opts.permissionMode)) {
    return {
      exitCode: 1,
      payload: { status: "error", message: "--permission-mode must be yolo, default, acceptEdits, or plan" },
      opts,
    };
  }
  if ([opts.replyToSelf, opts.noReply, opts.replyToPane !== null].filter(Boolean).length > 1) {
    return {
      exitCode: 1,
      payload: { status: "error", message: "Choose one reply mode" },
      opts,
    };
  }
  if (opts.replyToPane !== null && !/^\d+$/.test(opts.replyToPane)) {
    return { exitCode: 1, payload: { status: "error", message: "Require numeric --reply-to-pane <id>" }, opts };
  }
  if (opts.plannerPane !== null && !/^\d+$/.test(opts.plannerPane)) {
    return { exitCode: 1, payload: { status: "error", message: "Require numeric --planner-pane <id>" }, opts };
  }

  const taskModes = [opts.task !== null, opts.taskFile !== null, opts.taskFromStdin].filter(Boolean).length;
  if (taskModes > 1) {
    return {
      exitCode: 1,
      payload: { status: "error", message: "Specify at most one of --task, --task-file, or -" },
      opts,
    };
  }

  const resolvedCwd = path.resolve(opts.cwd);
  let cwdStat;
  try {
    cwdStat = statSync(resolvedCwd);
  } catch {
    return { exitCode: 1, payload: { status: "error", message: `Checkout directory does not exist: ${resolvedCwd}` }, opts };
  }
  if (!cwdStat.isDirectory()) {
    return { exitCode: 1, payload: { status: "error", message: `Checkout path is not a directory: ${resolvedCwd}` }, opts };
  }

  const resolvedResultFile = opts.resultFile ? path.resolve(opts.resultFile) : "";

  let resolvedTaskFile = null;
  let initialTaskText = null;
  if (opts.taskFile !== null) {
    resolvedTaskFile = path.resolve(opts.taskFile);
    let st;
    try {
      st = statSync(resolvedTaskFile);
    } catch {
      return { exitCode: 1, payload: { status: "error", message: `Task file does not exist: ${resolvedTaskFile}` }, opts };
    }
    if (!st.isFile()) {
      return { exitCode: 1, payload: { status: "error", message: `Task file is not a regular file: ${resolvedTaskFile}` }, opts };
    }
  } else if (opts.taskFromStdin) {
    let bytes;
    try {
      bytes = readFileSync(0);
    } catch {
      return { exitCode: 1, payload: { status: "error", message: "Cannot read task text from stdin" }, opts };
    }
    try {
      initialTaskText = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch {
      return { exitCode: 1, payload: { status: "error", message: "Task stdin input is not valid UTF-8" }, opts };
    }
    if (!initialTaskText || initialTaskText.includes("\0")) {
      return { exitCode: 1, payload: { status: "error", message: "Task stdin input must be non-empty and contain no NUL bytes" }, opts };
    }
  } else if (opts.task !== null) {
    if (!opts.task || opts.task.includes("\0")) {
      return { exitCode: 1, payload: { status: "error", message: "--task must be non-empty and contain no NUL bytes" }, opts };
    }
    initialTaskText = opts.task;
  }

  const binary = resolveWeztermBinary(process.env, process.platform, os.homedir());
  if (/\.(cmd|bat)$/i.test(binary)) {
    return {
      exitCode: 1,
      payload: { status: "error", message: "Use a native WEZTERM_BIN executable, not a shell wrapper" },
      opts,
    };
  }

  // Step 1: Resolve planner (socket, pane_id) without /proc.
  const self = resolveSelfPane(process.env, { platform: process.platform });
  const desktopThread = !process.env.CLAUDE_CODE_SESSION_ID && !process.env.ANTIGRAVITY_CONVERSATION_ID
    ? process.env.CODEX_THREAD_ID?.trim() : null;
  const plannerPane = opts.plannerPane || process.env.WEZTERM_PANE || self?.pane_id || null;
  let plannerSocket = opts.plannerSocket || process.env.WEZTERM_UNIX_SOCKET || self?.wezterm_socket || null;
  if (!plannerSocket && desktopThread) {
    const sockets = new Set(listRegisteredPanes().map(r => r.wezterm_socket).filter(Boolean));
    if (sockets.size === 1) plannerSocket = [...sockets][0];
  }
  if (!plannerSocket || (!plannerPane && !desktopThread) || (plannerPane && !/^\d+$/.test(String(plannerPane)))) {
    return { exitCode: 1, payload: { status: "planner_not_found", message: "Specify the WezTerm instance and anchor with --planner-socket and --planner-pane" }, opts };
  }
  let plannerPaneStr = plannerPane ? String(plannerPane) : null;
  // A Desktop anchor selects the window only. Never address a reply to a guessed pane.
  const replySelf = opts.replyToSelf || (taskModes === 1 && !opts.noReply && opts.replyToPane === null);
  const desktopReply = replySelf && desktopThread && !process.env.WEZTERM_PANE && !self?.pane_id;
  const replyPane = replySelf && !desktopReply ? plannerPaneStr : opts.replyToPane;

  if (resolvedTaskFile !== null) {
    const parts = [
      `You are the executor. Read ${resolvedTaskFile} fully before acting and stay within its boundaries.`,
    ];
    if (resolvedResultFile) {
      parts.push(`Write final evidence to ${resolvedResultFile}.`);
    }
    if (replyPane) {
      parts.push(`A Stop hook routes the final result to pane ${replyPane}. Avoid a duplicate reply.`);
    }
    initialTaskText = parts.join(" ");
  }

  const signalController = { aborted: false, activeChild: null };
  const onSignal = () => {
    signalController.aborted = true;
    signalController.activeChild?.stop?.();
  };
  process.on("SIGINT", onSignal);
  process.on("SIGTERM", onSignal);

  const wezEnv = { ...process.env, WEZTERM_UNIX_SOCKET: plannerSocket };
  delete wezEnv.WEZTERM_PANE;

  try {
    // Confirm planner pane and obtain its window_id.
    const beforeList = await listWeztermPanes(binary, wezEnv, signalController);
    if (!beforeList.ok) {
      return { exitCode: 1, payload: { status: "error", message: beforeList.error }, opts };
    }
    if (plannerPaneStr === null) {
      const windows = new Set(beforeList.panes.map(p => p?.window_id));
      const anchor = beforeList.panes[0];
      if (windows.size !== 1 || anchor?.window_id == null || !/^\d+$/.test(String(anchor?.pane_id))) {
        return { exitCode: 1, payload: { status: "ambiguous_window", message: "Choose a WezTerm window with --planner-pane" }, opts };
      }
      plannerPaneStr = String(anchor.pane_id);
    }
    const plannerInfo = beforeList.panes.find(p => p && String(p.pane_id) === plannerPaneStr);
    if (!plannerInfo || plannerInfo.window_id === undefined || plannerInfo.window_id === null) {
      return {
        exitCode: 1,
        payload: {
          status: "planner_not_found",
          planner_pane: plannerPaneStr,
          message: "Planner pane not found in target WezTerm instance",
        },
        opts,
      };
    }
    const plannerWindowId = String(plannerInfo.window_id);

    // Step 2: Build clean-environment launch argv.
    let launchArgv;
    try {
      launchArgv = buildCleanLaunchArgv({
        harness: opts.harness,
        profile: opts.profile,
        commandArgv: opts.commandArgv,
        effort: opts.effort,
        model: opts.model,
        permissionMode: opts.permissionMode,
        name: opts.name,
        keepShell: opts.keepShell,
        platform: process.platform,
        homeDir: os.homedir(),
        env: process.env,
      });
    } catch (err) {
      return {
        exitCode: 1,
        payload: { status: "error", message: err?.message || "Invalid launch arguments" },
        opts,
      };
    }

    if (initialTaskText !== null && !resolvedTaskFile && Buffer.byteLength(initialTaskText, "utf8") > DEFAULT_SPILL_BYTES) {
      try {
        initialTaskText = spillMessage(path.join(os.homedir(), "tmp", "handoff", "auto"), initialTaskText).content;
      } catch {
        return { exitCode: 1, payload: { status: "not_sent", message: "Cannot store the task locally. Supply --task-file." }, opts };
      }
    }

    // Step 3: Spawn executor tab in the same window.
    const startedAt = Date.now();
    const spawnRes = await spawnCommand(
      binary,
      ["cli", "--no-auto-start", "spawn", "--pane-id", plannerPaneStr, "--cwd", resolvedCwd, "--", ...launchArgv],
      { env: wezEnv, timeoutMs: 10000, signalController },
    );
    if (!spawnRes.launched || spawnRes.error || spawnRes.timedOut || spawnRes.interrupted || spawnRes.code !== 0) {
      return {
        exitCode: 1,
        payload: { status: "spawn_failed", message: "wezterm cli spawn failed" },
        opts,
      };
    }
    const executorPane = spawnRes.stdout.trim();
    if (!/^\d+$/.test(executorPane)) {
      return {
        exitCode: 1,
        payload: { status: "spawn_failed", message: "wezterm cli spawn did not return a numeric pane ID" },
        opts,
      };
    }

    // Step 4: Verify window_id placement; auto-kill if misplaced.
    const afterList = await listWeztermPanes(binary, wezEnv, signalController);
    if (!afterList.ok) {
      await killWeztermPane(binary, wezEnv, executorPane);
      return {
        exitCode: 1,
        payload: { status: "error", pane_id: executorPane, message: afterList.error },
        opts,
      };
    }
    const execInfo = afterList.panes.find(p => p && String(p.pane_id) === executorPane);
    const actualWindowId =
      execInfo && execInfo.window_id !== undefined && execInfo.window_id !== null
        ? String(execInfo.window_id)
        : null;
    if (!execInfo || actualWindowId !== plannerWindowId) {
      await killWeztermPane(binary, wezEnv, executorPane);
      return {
        exitCode: 1,
        payload: {
          status: "misplaced",
          pane_id: executorPane,
          expected_window_id: plannerWindowId,
          actual_window_id: actualWindowId,
          message: "Executor pane spawned in a different window and was killed",
        },
        opts,
      };
    }
    const execTabId =
      execInfo.tab_id !== undefined && execInfo.tab_id !== null ? String(execInfo.tab_id) : null;

    // Step 5: Set tab title.
    const titleArgs = opts.title.startsWith("-")
      ? ["cli", "--no-auto-start", "set-tab-title", "--pane-id", executorPane, "--", opts.title]
      : ["cli", "--no-auto-start", "set-tab-title", "--pane-id", executorPane, opts.title];
    await spawnCommand(binary, titleArgs, { env: wezEnv, timeoutMs: 5000, signalController });

    // Step 6: Poll get-text locally until ready, prompt_blocked, transcript_saving_off, or timeout.
    const hasCustomPoll =
      process.env.SPAWN_POLL_MS !== undefined && process.env.SPAWN_POLL_MS !== "";
    const customPollMs = hasCustomPoll ? parsePollMs(process.env.SPAWN_POLL_MS, 250) : null;
    const deadline = startedAt + opts.readyTimeoutMs;
    let ready = false;
    let editorSeen = false;
    while (true) {
      if (signalController.aborted) {
        return {
          exitCode: 1,
          payload: {
            status: "interrupted",
            pane_id: executorPane,
            tab_id: execTabId,
            window_id: plannerWindowId,
            harness: opts.harness,
            title: opts.title,
            startup_ms: Date.now() - startedAt,
            message: "Interrupted while waiting for executor TUI readiness",
          },
          opts,
        };
      }

      const textRes = await spawnCommand(binary, ["cli", "--no-auto-start", "get-text", "--pane-id", executorPane], {
        env: wezEnv,
        timeoutMs: 5000,
        signalController,
      });
      if (textRes.launched && !textRes.error && !textRes.timedOut && textRes.code === 0) {
        const screen = classifyStartupScreen(textRes.stdout, {
          classifyScreenTail,
          stripAnsi,
          harness: opts.harness,
        });
        if (screen.state === "transcript_saving_off") {
          await killWeztermPane(binary, wezEnv, executorPane);
          return {
            exitCode: 1,
            payload: {
              status: "transcript_saving_off",
              pane_id: executorPane,
              window_id: plannerWindowId,
              harness: opts.harness,
              title: opts.title,
              startup_ms: Date.now() - startedAt,
              message: "Executor reported 'Transcript saving is off' (inherited session state); pane killed",
            },
            opts,
          };
        }
        if (screen.state === "prompt_blocked") {
          return {
            exitCode: 1,
            payload: {
              status: "prompt_blocked",
              pane_id: executorPane,
              tab_id: execTabId,
              window_id: plannerWindowId,
              harness: opts.harness,
              title: opts.title,
              hint: screen.hint,
              startup_ms: Date.now() - startedAt,
              message: "Executor startup blocked by interactive dialog; resolve in pane before sending task",
            },
            opts,
          };
        }
        if (screen.state === "ready" && (opts.harness !== "agy" || editorSeen)) {
          ready = true;
          break;
        }
        editorSeen = screen.state === "ready";
      } else {
        editorSeen = false;
      }

      const remaining = deadline - Date.now();
      if (remaining <= 0) break;
      const currentPoll = customPollMs !== null ? customPollMs : (Date.now() - startedAt < 2000 ? 150 : 250);
      await sleep(Math.min(currentPoll, remaining));
    }

    const startupMs = Date.now() - startedAt;
    if (!ready) {
      return {
        exitCode: 1,
        payload: {
          status: "startup_timeout",
          pane_id: executorPane,
          tab_id: execTabId,
          window_id: plannerWindowId,
          harness: opts.harness,
          title: opts.title,
          startup_ms: startupMs,
          message: `Executor TUI did not become ready within ${opts.readyTimeoutMs}ms`,
        },
        opts,
      };
    }

    // Step 7: Arm pane-keyed one-shot callback if requested.
    let callback = null;
    if (replyPane || desktopReply) {
      const instanceKey = instanceKeyFromSocket(plannerSocket, process.platform);
      const senderLabel = opts.name
        ? `${opts.name} (pane ${executorPane})`
        : `${opts.title} (pane ${executorPane})`;
      try {
        callback = armAgentCallback({
          instanceKey,
          paneId: executorPane,
          target: desktopReply ? {
            codex_thread: desktopThread,
            codex_home: process.env.CODEX_HOME || path.join(os.homedir(), ".codex"),
            codex_sqlite_home: process.env.CODEX_SQLITE_HOME || "",
          } : {
            pane: String(replyPane),
            socket: plannerSocket,
            session: "",
            name: "",
          },
          senderLabel,
          resultFile: resolvedResultFile,
          fallbackTerminal: false,
          env: process.env,
          platform: process.platform,
          homeDir: os.homedir(),
        });
      } catch (err) {
        return {
          exitCode: 1,
          payload: {
            status: "callback_failed",
            pane_id: executorPane,
            tab_id: execTabId,
            window_id: plannerWindowId,
            harness: opts.harness,
            title: opts.title,
            delivery: "not_sent",
            callback: "failed",
            startup_ms: startupMs,
            message: `Executor started but callback arming failed: ${err?.message || "unknown error"}`,
          },
          opts,
        };
      }
    }

    // Step 8: Deliver first task in-process via sendWeztermText (skipProcessCheck ONLY for this freshly spawned pane).
    if (initialTaskText !== null) {
      const sendRes = await sendWeztermText({
        paneId: executorPane,
        socket: plannerSocket,
        content: initialTaskText,
        expectHarness: opts.harness,
        allowBusy: false,
        skipProcessCheck: true,
        env: process.env,
        platform: process.platform,
        signalController,
      });
      if (sendRes.exitCode !== 0) {
        const uncertain = sendRes.exitCode === 2 || sendRes.payload?.status === "unconfirmed";
        if (!uncertain && callback) {
          try {
            if (readFileSync(callback.path, "utf8").trim() === JSON.stringify(callback.payload)) {
              unlinkSync(callback.path);
            }
            callback = null;
          } catch {
            // Surface a possible pending registration in the result.
          }
        }
        return {
          exitCode: sendRes.exitCode,
          payload: {
            status: "delivery_failed",
            delivery: uncertain ? "unconfirmed" : "not_sent",
            pane_id: executorPane,
            tab_id: execTabId,
            window_id: plannerWindowId,
            harness: opts.harness,
            title: opts.title,
            callback: callback ? "armed" : "none",
            startup_ms: startupMs,
            message: sendRes.payload?.message || "Initial task delivery failed",
          },
          opts,
        };
      }
    }

    // Step 9: Compact single-line result.
    return {
      exitCode: 0,
      payload: {
        status: "started",
        pane_id: executorPane,
        tab_id: execTabId,
        window_id: plannerWindowId,
        harness: opts.harness,
        title: opts.title,
        delivery: initialTaskText === null ? "none" : "submitted",
        callback: callback ? "armed" : "none",
        startup_ms: startupMs,
      },
      opts,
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
  const { exitCode, payload, opts } = await runCli();
  if (payload !== null) {
    if (exitCode === 0 && opts?.quiet) {
      console.log(
        `ok pane=${payload.pane_id} tab=${payload.tab_id ?? "-"} window=${payload.window_id} harness=${payload.harness} delivery=${payload.delivery} callback=${payload.callback} startup_ms=${payload.startup_ms}`,
      );
    } else if (exitCode === 0) {
      console.log(JSON.stringify(payload));
    } else {
      console.error(JSON.stringify(payload));
    }
  }
  process.exit(exitCode);
}
