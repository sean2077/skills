import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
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
  realpathSync,
  renameSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const VALID_HARNESSES = new Set(["claude", "agy", "codex"]);
const DEFAULT_MESSAGING_SKILLS_DIR = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
);
const TAIL_CHUNK_SIZES = [64 * 1024, 512 * 1024, 4 * 1024 * 1024];
const SKIP_AGY_TYPES = new Set([
  "GENERIC",
  "USER_INPUT",
  "CHECKPOINT",
  "SYSTEM_MESSAGE",
  "tool_use",
  "tool_result",
  "thinking",
]);

function nonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0 ? value : null;
}

function sameSocketPath(a, b, platform = process.platform) {
  if (!a || !b) return false;
  return platform === "win32" ? a.toLowerCase() === b.toLowerCase() : a === b;
}

export function registryRoot(
  env = process.env,
  platform = process.platform,
  homeDir = os.homedir(),
) {
  const override = nonEmptyString(env?.AGENT_PANES_DIR);
  if (override) return override;

  if (platform === "win32") {
    const localAppData = nonEmptyString(env?.LOCALAPPDATA);
    const base = localAppData || homeDir;
    const usePosix = process.platform !== "win32" && typeof base === "string" && base.startsWith("/");
    const p = usePosix ? path.posix : path.win32;
    const rootBase = localAppData || p.join(homeDir, "AppData", "Local");
    return p.join(rootBase, "agent-panes");
  }

  if (platform === "darwin") {
    return path.posix.join(homeDir, "Library", "Caches", "agent-panes");
  }

  const runtimeDir = nonEmptyString(env?.XDG_RUNTIME_DIR);
  if (runtimeDir) {
    return path.posix.join(runtimeDir, "agent-panes");
  }
  return path.posix.join(homeDir, ".local", "state", "agent-panes");
}

export function instanceKeyFromSocket(sock, platform = process.platform) {
  if (typeof sock !== "string" || sock.length === 0) return "_nosock";
  const segments = sock.split(/[/\\]+/).filter(Boolean);
  if (segments.length === 0) return "_nosock";
  let key = segments[segments.length - 1];
  if (platform === "win32") key = key.toLowerCase();
  key = key.replace(/[^A-Za-z0-9._-]/g, "_");
  if (!key || key === "." || key === "..") return "_nosock";
  return key;
}

export function isPidAlive(pid) {
  const num = typeof pid === "string" && /^\d+$/.test(pid) ? Number(pid) : pid;
  if (!Number.isInteger(num) || num <= 0) return false;
  try {
    process.kill(num, 0);
    return true;
  } catch (error) {
    return error?.code === "EPERM";
  }
}

export function isNativeReady(record, platform = process.platform) {
  if (!record || typeof record !== "object") return false;
  const native = record.native && typeof record.native === "object" ? record.native : {};
  if (record.harness === "claude") {
    const sock = nonEmptyString(native.messaging_socket);
    const token = nonEmptyString(native.messaging_token);
    return Boolean(sock) && (platform !== "win32" || Boolean(token));
  }
  if (record.harness === "agy") {
    const address = nonEmptyString(native.ls_address);
    const csrf = nonEmptyString(native.csrf_token);
    const conv = nonEmptyString(native.conversation_id) || nonEmptyString(record.session_id);
    return Boolean(address && csrf && conv);
  }
  return false;
}

export function sanitizePaneRecord(record, platform = process.platform) {
  return {
    version: record.version,
    harness: record.harness,
    pane_id: record.pane_id ?? null,
    wezterm_socket: record.wezterm_socket ?? null,
    instance_key: record.instance_key ?? null,
    pid: record.pid ?? null,
    cwd: record.cwd ?? null,
    session_id: record.session_id ?? null,
    session_name: record.session_name ?? null,
    updated_at: record.updated_at ?? null,
    alive: Boolean(record.alive),
    native_ready: isNativeReady(record, platform),
  };
}

function normalizeRecord(raw, dirName, filePath, pidChecker) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  if (raw.version !== 1) return null;
  const harness = nonEmptyString(raw.harness);
  if (!harness || !VALID_HARNESSES.has(harness)) return null;

  const pid = typeof raw.pid === "number" && Number.isInteger(raw.pid) && raw.pid > 0
    ? raw.pid
    : null;
  const alive = pid !== null ? Boolean(pidChecker(pid)) : false;
  const rawPane = raw.pane_id;
  const paneId = rawPane !== null && rawPane !== undefined && String(rawPane).trim() !== ""
    ? String(rawPane)
    : null;
  const rawNative = raw.native && typeof raw.native === "object" && !Array.isArray(raw.native)
    ? raw.native
    : {};

  return {
    version: 1,
    harness,
    pane_id: paneId,
    wezterm_socket: nonEmptyString(raw.wezterm_socket),
    instance_key: nonEmptyString(raw.instance_key) || dirName,
    pid,
    cwd: nonEmptyString(raw.cwd),
    session_id: nonEmptyString(raw.session_id),
    session_name: nonEmptyString(raw.session_name),
    transcript_path: nonEmptyString(raw.transcript_path),
    updated_at: raw.updated_at ?? null,
    alive,
    file_path: filePath,
    native: {
      messaging_socket: nonEmptyString(rawNative.messaging_socket),
      messaging_token: nonEmptyString(rawNative.messaging_token),
      ls_address: nonEmptyString(rawNative.ls_address),
      csrf_token: nonEmptyString(rawNative.csrf_token),
      conversation_id: nonEmptyString(rawNative.conversation_id),
    },
  };
}

function timestampValue(updatedAt) {
  if (typeof updatedAt === "number" && Number.isFinite(updatedAt)) return updatedAt;
  if (typeof updatedAt === "string" && updatedAt) {
    const parsed = Date.parse(updatedAt);
    if (!Number.isNaN(parsed)) return parsed;
  }
  return 0;
}

export function listRegisteredPanes(opts = {}) {
  const env = opts.env ?? process.env;
  const platform = opts.platform ?? process.platform;
  const homeDir = opts.homeDir ?? os.homedir();
  const rootDir = opts.rootDir ?? registryRoot(env, platform, homeDir);
  const includeDead = Boolean(opts.includeDead);
  const pidChecker = opts.pidChecker ?? isPidAlive;

  const filterKey = opts.instanceKey
    ? String(opts.instanceKey)
    : opts.socket
      ? instanceKeyFromSocket(opts.socket, platform)
      : null;

  let dirEntries;
  try {
    dirEntries = readdirSync(rootDir, { withFileTypes: true });
  } catch {
    return [];
  }

  const results = [];
  for (const entry of dirEntries) {
    if (!entry.isDirectory()) continue;
    const dirName = entry.name;
    if (dirName === "_callbacks") continue;
    if (filterKey && dirName !== filterKey) continue;

    const dirPath = path.join(rootDir, dirName);
    let files;
    try {
      files = readdirSync(dirPath, { withFileTypes: true });
    } catch {
      continue;
    }

    for (const file of files) {
      if (!file.isFile() || !file.name.endsWith(".json")) continue;
      const filePath = path.join(dirPath, file.name);
      let raw;
      try {
        raw = JSON.parse(readFileSync(filePath, "utf8"));
      } catch {
        continue;
      }
      const record = normalizeRecord(raw, dirName, filePath, pidChecker);
      if (!record) continue;
      if (!includeDead && !record.alive) continue;
      results.push(record);
    }
  }

  results.sort((a, b) => {
    const dt = timestampValue(b.updated_at) - timestampValue(a.updated_at);
    if (dt !== 0) return dt;
    const ik = (a.instance_key || "").localeCompare(b.instance_key || "");
    if (ik !== 0) return ik;
    return (a.pane_id || a.session_id || "").localeCompare(b.pane_id || b.session_id || "");
  });
  return results;
}

export function resolveSelfPane(env = process.env, opts = {}) {
  const platform = opts.platform ?? process.platform;
  const envPane = nonEmptyString(env?.WEZTERM_PANE);
  const envSocket = nonEmptyString(env?.WEZTERM_UNIX_SOCKET);
  const ccSessionId = nonEmptyString(env?.CLAUDE_CODE_SESSION_ID);
  const ccSocket = nonEmptyString(env?.CLAUDE_CODE_MESSAGING_SOCKET);
  const agyConvId = nonEmptyString(env?.ANTIGRAVITY_CONVERSATION_ID);

  const panes = listRegisteredPanes({
    ...opts,
    env,
    platform,
    includeDead: false,
  });

  if (envPane && envSocket) {
    const instanceKey = instanceKeyFromSocket(envSocket, platform);
    const matching = panes.find(
      rec => rec.pane_id === envPane && rec.instance_key === instanceKey,
    );
    return {
      pane_id: envPane,
      wezterm_socket: envSocket,
      instance_key: instanceKey,
      harness: matching?.harness ?? (ccSessionId ? "claude" : agyConvId ? "agy" : null),
      session_id: matching?.session_id ?? ccSessionId ?? agyConvId ?? null,
      session_name: matching?.session_name ?? null,
      transcript_path: matching?.transcript_path ?? null,
      pid: matching?.pid ?? null,
      source: "env",
    };
  }

  const pickBest = candidates => {
    if (candidates.length === 0) return null;
    const withWezterm = candidates.find(c => c.wezterm_socket && c.pane_id !== null);
    return withWezterm || candidates[0];
  };

  let matched = null;
  if (ccSessionId) {
    matched = pickBest(
      panes.filter(rec => rec.session_id === ccSessionId && rec.harness === "claude"),
    ) || pickBest(panes.filter(rec => rec.session_id === ccSessionId));
  }
  if (!matched && agyConvId) {
    matched = pickBest(
      panes.filter(
        rec =>
          rec.harness === "agy" &&
          (rec.session_id === agyConvId || rec.native?.conversation_id === agyConvId),
      ),
    ) || pickBest(
      panes.filter(
        rec => rec.session_id === agyConvId || rec.native?.conversation_id === agyConvId,
      ),
    );
  }
  if (!matched && ccSocket) {
    matched = pickBest(
      panes.filter(rec => sameSocketPath(rec.native?.messaging_socket, ccSocket, platform)),
    );
  }

  if (!matched) return null;
  return {
    pane_id: matched.pane_id,
    wezterm_socket: matched.wezterm_socket,
    instance_key: matched.instance_key,
    harness: matched.harness,
    session_id: matched.session_id,
    session_name: matched.session_name,
    transcript_path: matched.transcript_path ?? null,
    pid: matched.pid,
    source: "registry",
  };
}

function isSelfRecord(record, env, self, platform) {
  if (record.pid !== null && record.pid === process.pid) return true;
  const ccSessionId = nonEmptyString(env?.CLAUDE_CODE_SESSION_ID);
  if (ccSessionId && record.session_id === ccSessionId) return true;
  const agyConvId = nonEmptyString(env?.ANTIGRAVITY_CONVERSATION_ID);
  if (
    agyConvId &&
    (record.session_id === agyConvId || record.native?.conversation_id === agyConvId)
  ) {
    return true;
  }
  const ccSocket = nonEmptyString(env?.CLAUDE_CODE_MESSAGING_SOCKET);
  if (ccSocket && sameSocketPath(record.native?.messaging_socket, ccSocket, platform)) {
    return true;
  }
  const envPane = nonEmptyString(env?.WEZTERM_PANE);
  const envSocket = nonEmptyString(env?.WEZTERM_UNIX_SOCKET);
  if (
    envPane &&
    envSocket &&
    record.pane_id === envPane &&
    record.instance_key === instanceKeyFromSocket(envSocket, platform)
  ) {
    return true;
  }
  if (
    self &&
    self.pane_id !== null &&
    self.instance_key &&
    self.instance_key !== "_nosock" &&
    record.pane_id === self.pane_id &&
    record.instance_key === self.instance_key
  ) {
    return true;
  }
  return false;
}

export function resolvePaneTarget(query = {}) {
  const env = query.env ?? process.env;
  const platform = query.platform ?? process.platform;
  const homeDir = query.homeDir ?? os.homedir();
  const rootDir = query.rootDir;
  const includeDead = Boolean(query.includeDead);
  const pidChecker = query.pidChecker ?? isPidAlive;
  const allowSelf = Boolean(query.allowSelf);

  const pane = query.pane !== undefined && query.pane !== null && String(query.pane).trim() !== ""
    ? String(query.pane)
    : null;
  const name = nonEmptyString(query.name);
  const sessionId = nonEmptyString(query.sessionId);
  const socket = nonEmptyString(query.socket);

  if (!pane && !name && !sessionId) {
    return {
      ok: false,
      reason: "invalid_target",
      message: "Specify --pane, --name, or --session to select a receiver",
    };
  }

  const self = resolveSelfPane(env, { platform, homeDir, rootDir, pidChecker });
  let instanceKey = socket ? instanceKeyFromSocket(socket, platform) : null;
  if (!instanceKey && pane && !name && !sessionId && self?.instance_key && self.instance_key !== "_nosock") {
    instanceKey = self.instance_key;
  }

  const candidates = listRegisteredPanes({
    env,
    platform,
    homeDir,
    rootDir,
    includeDead,
    pidChecker,
    ...(instanceKey ? { instanceKey } : {}),
  });

  const matches = candidates.filter(rec => {
    if (pane !== null && rec.pane_id !== pane) return false;
    if (name !== null && rec.session_name !== name) return false;
    if (
      sessionId !== null &&
      rec.session_id !== sessionId &&
      rec.native?.conversation_id !== sessionId
    ) {
      return false;
    }
    return true;
  });

  if (matches.length === 0) {
    let staleMatches = [];
    if (!includeDead) {
      const allCandidates = listRegisteredPanes({
        env,
        platform,
        homeDir,
        rootDir,
        includeDead: true,
        pidChecker,
        ...(instanceKey ? { instanceKey } : {}),
      });
      staleMatches = allCandidates.filter(rec => {
        if (rec.alive) return false;
        if (pane !== null && rec.pane_id !== pane) return false;
        if (name !== null && rec.session_name !== name) return false;
        if (
          sessionId !== null &&
          rec.session_id !== sessionId &&
          rec.native?.conversation_id !== sessionId
        ) {
          return false;
        }
        if (!allowSelf && isSelfRecord(rec, env, self, platform)) return false;
        return true;
      });
    }
    return {
      ok: false,
      reason: "not_found",
      message: staleMatches.length > 0
        ? "Matching pane registration exists, but its recorded PID is no longer alive (stale registration)"
        : "No live registered pane matches the target selector",
      ...(staleMatches.length > 0
        ? {
            stale_registration: true,
            stale_matches: staleMatches.map(m => sanitizePaneRecord(m, platform)),
            ...(query.includeStaleRecords ? { stale_records: staleMatches } : {}),
          }
        : {}),
      self,
    };
  }
  if (matches.length > 1) {
    return {
      ok: false,
      reason: "ambiguous",
      message: "Multiple live registered panes match; disambiguate with --socket, --pane, or --session",
      matches: matches.map(m => sanitizePaneRecord(m, platform)),
      self,
    };
  }

  const record = matches[0];
  if (!allowSelf && isSelfRecord(record, env, self, platform)) {
    return {
      ok: false,
      reason: "self_target",
      message: "Target is the sender's own session or pane; choose another receiver",
      self,
    };
  }

  return { ok: true, record, self };
}

function sanitizeCallbackSegment(value) {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  if (!trimmed) return null;
  const safe = trimmed.replace(/[^A-Za-z0-9._-]/g, "_");
  if (!safe || safe === "." || safe === "..") return null;
  return safe;
}

function ensurePrivateDir(dirPath, platform = process.platform) {
  mkdirSync(dirPath, { recursive: true, mode: 0o700 });
  if (platform !== "win32") {
    try {
      chmodSync(dirPath, 0o700);
    } catch {
      // Best-effort mode hardening.
    }
  }
}

function writePrivateFileAtomic(filePath, content, platform = process.platform) {
  const dir = path.dirname(filePath);
  ensurePrivateDir(dir, platform);
  const tmpPath = path.join(dir, `.tmp.${process.pid}.${crypto.randomBytes(6).toString("hex")}`);
  try {
    writeFileSync(tmpPath, content, { encoding: "utf8", mode: 0o600, flag: "wx" });
    if (platform !== "win32") {
      try {
        chmodSync(tmpPath, 0o600);
      } catch {
        // Best-effort mode hardening.
      }
    }
    renameSync(tmpPath, filePath);
  } catch (error) {
    try {
      unlinkSync(tmpPath);
    } catch {
      // Ignore cleanup failure.
    }
    throw error;
  }
}

export function resolveWeztermBinary(
  env = process.env,
  platform = process.platform,
  homeDir = os.homedir(),
) {
  const explicit = nonEmptyString(env?.WEZTERM_BIN);
  if (explicit) return explicit;
  const exeName = platform === "win32" ? "wezterm.exe" : "wezterm";
  const pathApi =
    platform === "win32" && !(process.platform !== "win32" && typeof homeDir === "string" && homeDir.startsWith("/"))
      ? path.win32
      : path.posix;
  const candidates = [];
  const exeDir =
    nonEmptyString(env?.WEZTERM_EXECUTABLE_DIR) ||
    (nonEmptyString(env?.WEZTERM_EXECUTABLE) ? pathApi.dirname(env.WEZTERM_EXECUTABLE.trim()) : null);
  if (exeDir) candidates.push(pathApi.join(exeDir, exeName));
  if (platform === "win32") {
    candidates.push(pathApi.join(homeDir, ".local", "opt", "wezterm", "wezterm.exe"));
    const localAppData = nonEmptyString(env?.LOCALAPPDATA);
    if (localAppData) candidates.push(pathApi.join(localAppData, "Programs", "WezTerm", "wezterm.exe"));
  } else {
    candidates.push(pathApi.join(homeDir, ".local", "opt", "wezterm", "wezterm"));
    candidates.push(pathApi.join(homeDir, ".local", "bin", "wezterm"));
    if (platform === "darwin") {
      candidates.push("/Applications/WezTerm.app/Contents/MacOS/wezterm");
    }
  }
  for (const candidate of candidates) {
    try {
      if (statSync(candidate).isFile()) return candidate;
    } catch {
      // Try next candidate.
    }
  }
  return exeName;
}

export function callbackDir(opts = {}) {
  const env = opts.env ?? process.env;
  const platform = opts.platform ?? process.platform;
  const homeDir = opts.homeDir ?? os.homedir();
  const root = opts.rootDir ?? registryRoot(env, platform, homeDir);
  const useWin =
    platform === "win32" && !(process.platform !== "win32" && typeof root === "string" && root.startsWith("/"));
  return (useWin ? path.win32 : path.posix).join(root, "_callbacks");
}

export function armAgentCallback({
  instanceKey = null,
  socket = null,
  paneId = null,
  sessionId = null,
  target,
  senderLabel = "",
  resultFile = "",
  fallbackTerminal = false,
  queueId = "",
  queueDb = "",
  expectedTurnId = "",
  skillsDir = DEFAULT_MESSAGING_SKILLS_DIR,
  env = process.env,
  platform = process.platform,
  homeDir = os.homedir(),
  rootDir = undefined,
  armedAt = Date.now(),
} = {}) {
  if (!target || typeof target !== "object") {
    throw new Error("Callback target object is required");
  }
  const targetPane = target.pane !== null && target.pane !== undefined ? String(target.pane).trim() : "";
  const targetSocket = nonEmptyString(target.socket) || "";
  const targetSession = nonEmptyString(target.session) || "";
  const targetName = nonEmptyString(target.name) || "";
  const targetCodexThread = nonEmptyString(target.codex_thread) || "";
  const targetCodexHome = nonEmptyString(target.codex_home) || "";
  const targetCodexSqliteHome = nonEmptyString(target.codex_sqlite_home) || "";
  const targetCodexEndpoint = nonEmptyString(target.codex_endpoint) || "";
  if (!targetPane && !targetSession && !targetName && !targetCodexThread) {
    throw new Error("Callback target requires at least one of pane, session, name, or codex_thread");
  }

  let filename = null;
  let keyType = null;
  const cleanSession = nonEmptyString(sessionId);
  if (cleanSession) {
    const safeSession = sanitizeCallbackSegment(cleanSession);
    if (!safeSession) {
      throw new Error("Invalid sessionId for agent callback");
    }
    filename = `session__${safeSession}.json`;
    keyType = "session";
  } else {
    const resolvedKey = nonEmptyString(instanceKey) || (socket ? instanceKeyFromSocket(socket, platform) : null);
    const safeKey = sanitizeCallbackSegment(resolvedKey);
    const paneStr = paneId !== null && paneId !== undefined ? String(paneId).trim() : "";
    if (!safeKey || safeKey === "_nosock" || !/^\d+$/.test(paneStr)) {
      throw new Error("Require either sessionId or valid (instanceKey, numeric paneId) for agent callback");
    }
    filename = `pane__${safeKey}__${paneStr}.json`;
    keyType = "pane";
  }

  const root = rootDir ?? registryRoot(env, platform, homeDir);
  ensurePrivateDir(root, platform);
  const dir = callbackDir({ env, platform, homeDir, rootDir: root });
  const filePath = path.join(dir, filename);

  const cleanQueueId = nonEmptyString(queueId);
  const cleanQueueDb = nonEmptyString(queueDb);
  const cleanExpectedTurnId = nonEmptyString(expectedTurnId);

  const payload = {
    version: 1,
    target: {
      pane: targetPane,
      socket: targetSocket,
      session: targetSession,
      name: targetName,
      ...(targetCodexThread ? { codex_thread: targetCodexThread } : {}),
      ...(targetCodexHome ? { codex_home: targetCodexHome } : {}),
      ...(targetCodexSqliteHome ? { codex_sqlite_home: targetCodexSqliteHome } : {}),
      ...(targetCodexEndpoint ? { codex_endpoint: targetCodexEndpoint } : {}),
    },
    sender_label: nonEmptyString(senderLabel) || "",
    result_file: nonEmptyString(resultFile) || "",
    fallback_terminal: Boolean(fallbackTerminal),
    ...(cleanQueueId ? { queue_id: cleanQueueId } : {}),
    ...(cleanQueueDb ? { queue_db: cleanQueueDb } : {}),
    ...(cleanExpectedTurnId ? { expected_turn_id: cleanExpectedTurnId } : {}),
    skills_dir: nonEmptyString(skillsDir) || DEFAULT_MESSAGING_SKILLS_DIR,
    armed_at: typeof armedAt === "number" && Number.isFinite(armedAt) ? armedAt : Date.now(),
  };

  writePrivateFileAtomic(filePath, JSON.stringify(payload) + "\n", platform);
  return { path: filePath, filename, keyType, payload };
}

export function pruneStaleFiles(
  dirPath,
  { prefix = "", suffix = "", maxAgeMs = 24 * 60 * 60 * 1000, now = Date.now(), maxScan = 64 } = {},
) {
  let removed = 0;
  let names;
  try {
    names = readdirSync(dirPath);
  } catch {
    return 0;
  }
  const cutoff = now - maxAgeMs;
  const limit = Math.min(names.length, maxScan);
  for (let i = 0; i < limit; i += 1) {
    const name = names[i];
    if (prefix && !name.startsWith(prefix)) continue;
    if (suffix && !name.endsWith(suffix)) continue;
    const full = path.join(dirPath, name);
    try {
      const st = lstatSync(full);
      if (!st.isFile() || st.mtimeMs >= cutoff) continue;
      unlinkSync(full);
      removed += 1;
    } catch {
      // Best-effort lazy cleanup; ignore races or permission errors.
    }
  }
  return removed;
}

function callbackTargetMatches(cbTarget, { targetRecord, targetPane, targetSession, targetName, targetSocket, targetCodexThread, platform }) {
  if (!cbTarget || typeof cbTarget !== "object") return false;
  const cbCodexThread = nonEmptyString(cbTarget.codex_thread);
  const cbSession = nonEmptyString(cbTarget.session);
  const cbPane = cbTarget.pane !== null && cbTarget.pane !== undefined ? nonEmptyString(String(cbTarget.pane)) : null;
  const cbName = nonEmptyString(cbTarget.name);
  const cbSocket = nonEmptyString(cbTarget.socket);

  if (cbCodexThread) {
    const deliveredThread = nonEmptyString(targetCodexThread);
    if (deliveredThread && deliveredThread.toLowerCase() === cbCodexThread.toLowerCase()) {
      return true;
    }
  }

  if (cbSession) {
    const deliveredSessions = [
      nonEmptyString(targetRecord?.session_id),
      nonEmptyString(targetRecord?.native?.conversation_id),
      nonEmptyString(targetSession),
    ].filter(Boolean);
    if (deliveredSessions.some(s => s === cbSession || s.toLowerCase() === cbSession.toLowerCase())) {
      return true;
    }
  }

  if (cbPane) {
    const deliveredPane = nonEmptyString(targetRecord?.pane_id) || nonEmptyString(targetPane);
    if (deliveredPane && deliveredPane === cbPane) {
      const deliveredSocket = nonEmptyString(targetRecord?.wezterm_socket) || nonEmptyString(targetSocket);
      if (
        !cbSocket ||
        !deliveredSocket ||
        instanceKeyFromSocket(cbSocket, platform) === instanceKeyFromSocket(deliveredSocket, platform)
      ) {
        return true;
      }
    }
  }

  if (cbName) {
    const deliveredName = nonEmptyString(targetRecord?.session_name) || nonEmptyString(targetName);
    if (deliveredName && deliveredName === cbName) {
      return true;
    }
  }

  return false;
}

// Disarm caller-owned one-shot callbacks pointing to the same target after an explicit
// reply succeeds, preventing a subsequent Stop hook from sending a duplicate reply.
export function disarmSelfCallbacks({
  targetRecord = null,
  targetPane = null,
  targetSession = null,
  targetName = null,
  targetSocket = null,
  targetCodexThread = null,
  self = null,
  env = process.env,
  platform = process.platform,
  homeDir = os.homedir(),
  rootDir = undefined,
} = {}) {
  const dir = callbackDir({ env, platform, homeDir, rootDir });
  if (!existsSync(dir)) return { disarmed: 0, paths: [] };

  const filenames = new Set();
  const selfSessions = [
    nonEmptyString(env?.CODEX_THREAD_ID),
    nonEmptyString(env?.CLAUDE_CODE_SESSION_ID),
    nonEmptyString(env?.ANTIGRAVITY_CONVERSATION_ID),
    nonEmptyString(self?.session_id),
  ].filter(Boolean);
  for (const sid of selfSessions) {
    const safe = sanitizeCallbackSegment(sid);
    if (safe) filenames.add(`session__${safe}.json`);
  }

  const selfPane = nonEmptyString(env?.WEZTERM_PANE) || nonEmptyString(self?.pane_id);
  const selfSocket = nonEmptyString(env?.WEZTERM_UNIX_SOCKET) || nonEmptyString(self?.wezterm_socket);
  if (selfPane && /^\d+$/.test(selfPane) && selfSocket) {
    const safeKey = sanitizeCallbackSegment(instanceKeyFromSocket(selfSocket, platform));
    if (safeKey && safeKey !== "_nosock") {
      filenames.add(`pane__${safeKey}__${selfPane}.json`);
    }
  }

  const paths = [];
  for (const filename of filenames) {
    const filePath = path.join(dir, filename);
    if (!existsSync(filePath)) continue;
    let parsed;
    try {
      parsed = JSON.parse(readFileSync(filePath, "utf8"));
    } catch {
      continue;
    }
    if (
      callbackTargetMatches(parsed?.target, {
        targetRecord,
        targetPane,
        targetSession,
        targetName,
        targetSocket,
        targetCodexThread,
        platform,
      })
    ) {
      try {
        unlinkSync(filePath);
        paths.push(filePath);
      } catch {
        // Ignore concurrent claim race.
      }
    }
  }
  return { disarmed: paths.length, paths };
}

function extractTextFromContent(content) {
  if (typeof content === "string") {
    const trimmed = content.trim();
    return trimmed.length > 0 ? trimmed : null;
  }
  if (Array.isArray(content)) {
    const parts = [];
    for (const block of content) {
      if (block && typeof block === "object" && block.type === "text" && typeof block.text === "string") {
        const trimmed = block.text.trim();
        if (trimmed.length > 0) parts.push(trimmed);
      }
    }
    if (parts.length > 0) return parts.join("\n");
  }
  return null;
}

function parseAssistantEntry(obj, harnessHint) {
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null;
  if (obj.isSidechain === true || obj.isApiErrorMessage === true) return null;

  if (typeof obj.type === "string" && SKIP_AGY_TYPES.has(obj.type)) {
    return null;
  }

  // Antigravity (agy) transcript_full.jsonl / transcript.jsonl entry.
  if (typeof obj.type === "string" && obj.type.endsWith("_RESPONSE")) {
    if (obj.source && obj.source !== "MODEL") return null;
    const text = extractTextFromContent(obj.content);
    return text ? { text, groupId: null } : null;
  }

  // Claude Code JSONL entry (or generic { role: "assistant", content } entry).
  if (
    obj.type === "assistant" ||
    obj.message?.role === "assistant" ||
    (!obj.type && obj.role === "assistant")
  ) {
    if (harnessHint === "agy" && obj.source && obj.source !== "MODEL") return null;
    const text = extractTextFromContent(obj.message?.content ?? obj.content);
    const groupId = nonEmptyString(obj.message?.id);
    return text ? { text, groupId } : null;
  }

  // Codex rollout JSONL entry (response_item/message or event_msg/task_complete).
  if (obj.type === "response_item" && obj.payload?.type === "message" && obj.payload?.role === "assistant") {
    const content = obj.payload.content;
    if (Array.isArray(content)) {
      const parts = [];
      for (const block of content) {
        if (block && typeof block === "object" && (block.type === "output_text" || block.type === "text") && typeof block.text === "string") {
          const trimmed = block.text.trim();
          if (trimmed.length > 0) parts.push(trimmed);
        }
      }
      if (parts.length > 0) return { text: parts.join("\n"), groupId: null };
    }
  }
  if (obj.type === "event_msg" && obj.payload?.type === "task_complete" && typeof obj.payload?.last_agent_message === "string") {
    const trimmed = obj.payload.last_agent_message.trim();
    if (trimmed.length > 0) return { text: trimmed, groupId: null };
  }

  return null;
}

function readTailChunk(fd, fileSize, chunkSize) {
  const readLen = Math.min(fileSize, chunkSize);
  const offset = fileSize - readLen;
  const buf = Buffer.allocUnsafe(readLen);
  let bytesRead = 0;
  while (bytesRead < readLen) {
    const n = readSync(fd, buf, bytesRead, readLen - bytesRead, offset + bytesRead);
    if (n <= 0) break;
    bytesRead += n;
  }
  const text = buf.subarray(0, bytesRead).toString("utf8");
  return { text, offset, truncatedHead: offset > 0 };
}

function extractAssistantFromJsonlFile(filePath, harnessHint, maxBytes = 4 * 1024 * 1024) {
  let fd;
  try {
    fd = openSync(filePath, "r");
  } catch {
    return null;
  }
  try {
    const stat = fstatSync(fd);
    if (!stat.isFile() || stat.size <= 0) return null;
    const fileSize = stat.size;
    const cap = Math.max(64 * 1024, Math.min(Number(maxBytes) || 4 * 1024 * 1024, 16 * 1024 * 1024));
    const sizes = TAIL_CHUNK_SIZES.filter(s => s < cap);
    sizes.push(cap);

    for (const chunkSize of sizes) {
      const { text, truncatedHead } = readTailChunk(fd, fileSize, chunkSize);
      const lines = text.split(/\r?\n/);
      if (truncatedHead && lines.length > 0) {
        // First slice may start mid-line or mid-UTF-8 codepoint.
        lines.shift();
      }

      for (let i = lines.length - 1; i >= 0; i -= 1) {
        const line = lines[i].trim();
        if (!line) continue;
        let obj;
        try {
          obj = JSON.parse(line);
        } catch {
          continue;
        }
        const parsed = parseAssistantEntry(obj, harnessHint);
        if (!parsed) continue;

        if (parsed.groupId) {
          const grouped = [parsed.text];
          for (let j = i - 1; j >= 0; j -= 1) {
            const prevLine = lines[j].trim();
            if (!prevLine) continue;
            let prevObj;
            try {
              prevObj = JSON.parse(prevLine);
            } catch {
              break;
            }
            if (!prevObj || typeof prevObj !== "object") break;
            if (nonEmptyString(prevObj.message?.id) !== parsed.groupId) break;
            const prevParsed = parseAssistantEntry(prevObj, harnessHint);
            if (prevParsed) grouped.unshift(prevParsed.text);
          }
          return grouped.join("\n");
        }
        return parsed.text;
      }

      if (chunkSize >= fileSize) break;
    }
    return null;
  } finally {
    try {
      closeSync(fd);
    } catch {
      // Ignore close error.
    }
  }
}

function findClaudeTranscriptFiles(sessionId, env, homeDir) {
  const safeId = sanitizeCallbackSegment(sessionId);
  if (!safeId) return [];
  const configDir = nonEmptyString(env?.CLAUDE_CONFIG_DIR) || path.join(homeDir, ".claude");
  const projectsDir = path.join(configDir, "projects");
  let entries;
  try {
    entries = readdirSync(projectsDir, { withFileTypes: true });
  } catch {
    return [];
  }
  const found = [];
  const targetName = `${safeId}.jsonl`;
  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    const candidate = path.join(projectsDir, entry.name, targetName);
    try {
      const st = statSync(candidate);
      if (st.isFile()) found.push({ path: candidate, mtimeMs: st.mtimeMs });
    } catch {
      // Not in this project dir.
    }
  }
  found.sort((a, b) => b.mtimeMs - a.mtimeMs);
  return found.map(item => item.path);
}

export function extractLastAssistantText({
  harness = null,
  transcriptPath = null,
  sessionId = null,
  env = process.env,
  platform = process.platform,
  homeDir = os.homedir(),
  rootDir = undefined,
  maxBytes = 4 * 1024 * 1024,
} = {}) {
  const explicitPath = nonEmptyString(transcriptPath);
  const ccEnvId = nonEmptyString(env?.CLAUDE_CODE_SESSION_ID);
  const agyEnvId = nonEmptyString(env?.ANTIGRAVITY_CONVERSATION_ID);

  let resolvedHarness = nonEmptyString(harness);
  if (!resolvedHarness) {
    if (ccEnvId) resolvedHarness = "claude";
    else if (agyEnvId) resolvedHarness = "agy";
  }

  let resolvedSessionId = nonEmptyString(sessionId);
  if (!resolvedSessionId) {
    if (resolvedHarness === "claude") resolvedSessionId = ccEnvId;
    else if (resolvedHarness === "agy") resolvedSessionId = agyEnvId;
    else resolvedSessionId = ccEnvId || agyEnvId;
  }

  const candidates = [];
  const addCandidate = filePath => {
    const clean = nonEmptyString(filePath);
    if (clean && !candidates.includes(clean)) candidates.push(clean);
  };

  if (explicitPath) {
    if (path.basename(explicitPath) === "transcript.jsonl") {
      addCandidate(path.join(path.dirname(explicitPath), "transcript_full.jsonl"));
    }
    addCandidate(explicitPath);
  } else {
    const self = resolveSelfPane(env, { platform, homeDir, rootDir });
    if (!resolvedHarness && self?.harness) resolvedHarness = self.harness;
    if (!resolvedSessionId && self?.session_id) resolvedSessionId = self.session_id;

    if (self?.transcript_path) {
      if (
        (resolvedHarness === "agy" || self.harness === "agy") &&
        path.basename(self.transcript_path) === "transcript.jsonl"
      ) {
        addCandidate(path.join(path.dirname(self.transcript_path), "transcript_full.jsonl"));
      }
      addCandidate(self.transcript_path);
    }

    if ((resolvedHarness === "agy" || !resolvedHarness) && resolvedSessionId) {
      const safeId = sanitizeCallbackSegment(resolvedSessionId);
      if (safeId) {
        const agyBase =
          nonEmptyString(env?.ANTIGRAVITY_CLI_DATA_DIR) ||
          nonEmptyString(env?.ANTIGRAVITY_APP_DATA_DIR) ||
          path.join(homeDir, ".gemini", "antigravity-cli");
        const logsDir = path.join(agyBase, "brain", safeId, ".system_generated", "logs");
        addCandidate(path.join(logsDir, "transcript_full.jsonl"));
        addCandidate(path.join(logsDir, "transcript.jsonl"));
      }
    }

    if ((resolvedHarness === "claude" || !resolvedHarness) && resolvedSessionId) {
      for (const filePath of findClaudeTranscriptFiles(resolvedSessionId, env, homeDir)) {
        addCandidate(filePath);
      }
    }
  }

  for (const filePath of candidates) {
    const text = extractAssistantFromJsonlFile(filePath, resolvedHarness, maxBytes);
    if (text) return text;
  }
  return null;
}

const SELF_REGISTER_FRESH_MS = 5 * 60 * 1000;
const WIN_ANCESTOR_PY = [
  "import ctypes, sys",
  "from ctypes import wintypes",
  "class PE32(ctypes.Structure):",
  "    _fields_ = [('dwSize',wintypes.DWORD),('cntUsage',wintypes.DWORD),('th32ProcessID',wintypes.DWORD),('th32DefaultHeapID',ctypes.c_size_t),('th32ModuleID',wintypes.DWORD),('cntThreads',wintypes.DWORD),('th32ParentProcessID',wintypes.DWORD),('pcPriClassBase',wintypes.LONG),('dwFlags',wintypes.DWORD),('szExeFile',wintypes.WCHAR*260)]",
  "k32 = ctypes.windll.kernel32",
  "snap = k32.CreateToolhelp32Snapshot(2, 0)",
  "pe = PE32(); pe.dwSize = ctypes.sizeof(PE32)",
  "m = {}",
  "if snap and snap != -1 and k32.Process32FirstW(snap, ctypes.byref(pe)):",
  "    while True:",
  "        m[int(pe.th32ProcessID)] = (int(pe.th32ParentProcessID), str(pe.szExeFile))",
  "        if not k32.Process32NextW(snap, ctypes.byref(pe)): break",
  "    k32.CloseHandle(snap)",
  "p = int(sys.argv[1]); seen = set()",
  "for _ in range(8):",
  "    if p <= 0 or p in seen or p not in m: break",
  "    seen.add(p); pp, name = m[p]",
  "    print(f'{p}\\t{pp}\\t{name}')",
  "    p = pp",
].join("\n");

function parsePositivePid(value) {
  const n = typeof value === "number" ? value : Number.parseInt(String(value ?? "").trim(), 10);
  return Number.isInteger(n) && n > 0 ? n : null;
}

export function matchesHarnessProcessName(harness, rawName) {
  const base = String(rawName || "").trim().split(/[/\\]/).pop()?.toLowerCase() || "";
  if (!base) return false;
  if (harness === "claude") {
    return base === "claude" || base === "claude.exe" || /^claude(?:\.exe)?\.\d+\.old$/.test(base);
  }
  if (harness === "agy") {
    return (
      base === "agy" ||
      base === "agy.exe" ||
      base === "agy-cli" ||
      base === "antigravity" ||
      /^agy(?:\.exe)?\.\d+\.old$/.test(base)
    );
  }
  if (harness === "codex") {
    return base === "codex" || base === "codex.exe";
  }
  return false;
}

function walkAncestorsLinux(startPid) {
  const chain = [];
  let pid = parsePositivePid(startPid);
  const seen = new Set();
  for (let depth = 0; depth < 8 && pid && pid > 1 && !seen.has(pid); depth += 1) {
    seen.add(pid);
    try {
      const cmdline = readFileSync(`/proc/${pid}/cmdline`, "utf8").split("\0")[0] || "";
      const stat = readFileSync(`/proc/${pid}/stat`, "utf8");
      const end = stat.lastIndexOf(")");
      if (end < 0) break;
      const comm = stat.slice(stat.indexOf("(") + 1, end);
      const fields = stat.slice(end + 1).trim().split(/\s+/);
      const ppid = parsePositivePid(fields[1]);
      chain.push({ pid, ppid, name: cmdline || comm });
      pid = ppid;
    } catch {
      break;
    }
  }
  return chain;
}

function walkAncestorsDarwin(startPid) {
  const chain = [];
  let pid = parsePositivePid(startPid);
  const seen = new Set();
  for (let depth = 0; depth < 8 && pid && pid > 1 && !seen.has(pid); depth += 1) {
    seen.add(pid);
    try {
      const res = spawnSync("ps", ["-o", "ppid=,comm=", "-p", String(pid)], {
        encoding: "utf8",
        timeout: 1500,
        stdio: ["ignore", "pipe", "ignore"],
        shell: false,
      });
      if (res.status !== 0) break;
      const line = String(res.stdout || "").trim();
      const match = /^(\d+)\s+(.+)$/.exec(line);
      if (!match) break;
      const ppid = parsePositivePid(match[1]);
      chain.push({ pid, ppid, name: match[2].trim() });
      pid = ppid;
    } catch {
      break;
    }
  }
  return chain;
}

function parseWinAncestorLines(stdout) {
  const chain = [];
  for (const raw of String(stdout || "").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const parts = line.split("\t");
    if (parts.length < 3) continue;
    const pid = parsePositivePid(parts[0]);
    const ppid = parsePositivePid(parts[1]);
    const name = parts.slice(2).join("\t").trim();
    if (pid && name) chain.push({ pid, ppid, name });
  }
  return chain;
}

function walkAncestorsWin32(startPid) {
  const start = parsePositivePid(startPid);
  if (!start) return [];
  try {
    const pyRes = spawnSync("python", ["-c", WIN_ANCESTOR_PY, String(start)], {
      encoding: "utf8",
      timeout: 2500,
      stdio: ["ignore", "pipe", "ignore"],
      windowsHide: true,
      shell: false,
    });
    if (pyRes.status === 0 && pyRes.stdout) {
      const chain = parseWinAncestorLines(pyRes.stdout);
      if (chain.length > 0) return chain;
    }
  } catch {
    // Fall back to PowerShell CIM query.
  }
  try {
    const psScript = [
      "$m=@{}",
      "Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,Name 2>$null|ForEach-Object{$m[[int]$_.ProcessId]=@([int]$_.ParentProcessId,$_.Name)}",
      `$p=${start};$seen=@{}`,
      'for($i=0;$i-lt8-and$p-gt0-and-not$seen.ContainsKey($p);$i++){$seen[$p]=$true;$x=$m[$p];if(!$x){break};"$p`t$($x[0])`t$($x[1])";$p=$x[0]}',
    ].join(";");
    const psRes = spawnSync(
      "powershell.exe",
      ["-NoProfile", "-NonInteractive", "-Command", psScript],
      {
        encoding: "utf8",
        timeout: 4000,
        stdio: ["ignore", "pipe", "ignore"],
        windowsHide: true,
        shell: false,
      },
    );
    if (psRes.status === 0 && psRes.stdout) {
      return parseWinAncestorLines(psRes.stdout);
    }
  } catch {
    // Best-effort ancestor walk failed.
  }
  return [];
}

export function detectHostPid(harness, opts = {}) {
  const env = opts.env ?? process.env;
  const platform = opts.platform ?? process.platform;
  const pidChecker = opts.pidChecker ?? isPidAlive;
  const startPid = parsePositivePid(opts.ppid ?? process.ppid);

  if (harness === "claude") {
    const fromEnv = parsePositivePid(env?.CLAUDE_PID);
    if (fromEnv) return fromEnv;
  }

  const existingPid = parsePositivePid(opts.existingPid);
  if (existingPid && pidChecker(existingPid)) {
    return existingPid;
  }

  const chain = typeof opts.ancestorWalker === "function"
    ? opts.ancestorWalker(startPid, platform)
    : platform === "linux"
      ? walkAncestorsLinux(startPid)
      : platform === "darwin"
        ? walkAncestorsDarwin(startPid)
        : platform === "win32"
          ? walkAncestorsWin32(startPid)
          : [];

  if (Array.isArray(chain)) {
    for (const entry of chain) {
      const candidatePid = parsePositivePid(entry?.pid);
      if (candidatePid && matchesHarnessProcessName(harness, entry?.name)) {
        return candidatePid;
      }
    }
  }

  return startPid;
}

function readRawRecordFile(filePath) {
  try {
    const parsed = JSON.parse(readFileSync(filePath, "utf8"));
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

export function registerSelfPane(opts = {}) {
  const env = opts.env ?? process.env;
  const platform = opts.platform ?? process.platform;
  const homeDir = opts.homeDir ?? os.homedir();
  const rootDir = opts.rootDir ?? registryRoot(env, platform, homeDir);
  const cwdFallback = opts.cwdFallback ?? process.cwd();
  const now = typeof opts.now === "number" && Number.isFinite(opts.now) ? opts.now : Date.now();
  const pidChecker = opts.pidChecker ?? isPidAlive;

  const agyConvId = nonEmptyString(env?.ANTIGRAVITY_CONVERSATION_ID);
  const agyRootConvId = nonEmptyString(env?.ANTIGRAVITY_ROOT_CONVERSATION_ID);
  const ccSessionId = nonEmptyString(env?.CLAUDE_CODE_SESSION_ID);

  let harness = null;
  let sessionId = null;
  if (agyConvId) {
    harness = "agy";
    sessionId = agyConvId;
  } else if (ccSessionId) {
    harness = "claude";
    sessionId = ccSessionId;
  } else {
    return { ok: false, reason: "no_self_harness", message: "No active Antigravity or Claude Code session identity in environment" };
  }

  // Child / swarm-worker agy conversations share the host WezTerm pane and PID
  // with their root conversation and must never overwrite the root pane record.
  const isAgyChild = harness === "agy" && Boolean(agyRootConvId && agyRootConvId !== sessionId);

  const agyLs = nonEmptyString(env?.ANTIGRAVITY_LS_ADDRESS);
  const agyCsrf = typeof env?.ANTIGRAVITY_CSRF_TOKEN === "string" && env.ANTIGRAVITY_CSRF_TOKEN.length > 0
    ? env.ANTIGRAVITY_CSRF_TOKEN
    : null;
  const ccSock = nonEmptyString(env?.CLAUDE_CODE_MESSAGING_SOCKET);
  const ccTok = typeof env?.CLAUDE_CODE_MESSAGING_TOKEN === "string" && env.CLAUDE_CODE_MESSAGING_TOKEN.length > 0
    ? env.CLAUDE_CODE_MESSAGING_TOKEN
    : null;

  if (opts.requireNativeCreds) {
    if (harness === "agy" && (!agyLs || !agyCsrf)) {
      return { ok: false, reason: "missing_native_creds", message: "Missing ANTIGRAVITY_LS_ADDRESS or ANTIGRAVITY_CSRF_TOKEN" };
    }
    if (harness === "claude" && (!ccSock || (platform === "win32" && !ccTok))) {
      return { ok: false, reason: "missing_native_creds", message: "Missing Claude Code native messaging credentials" };
    }
  }

  let envPaneId = nonEmptyString(env?.WEZTERM_PANE);
  let envSocket = nonEmptyString(env?.WEZTERM_UNIX_SOCKET);
  if (envPaneId && !/^\d+$/.test(envPaneId)) envPaneId = null;

  let paneId = isAgyChild ? null : envPaneId;
  let socket = isAgyChild ? null : envSocket;

  // Recover existing WezTerm pane location (even if its previous PID went stale)
  // so tool shells that strip WEZTERM_* update the pane record in place instead of creating a _nosock duplicate.
  if (!isAgyChild && (!paneId || !socket)) {
    const existingAll = listRegisteredPanes({
      env,
      platform,
      homeDir,
      rootDir,
      includeDead: true,
      pidChecker,
    });
    const prev = existingAll.find(
      rec =>
        rec.harness === harness &&
        (rec.session_id === sessionId || rec.native?.conversation_id === sessionId) &&
        rec.wezterm_socket &&
        rec.pane_id !== null &&
        /^\d+$/.test(rec.pane_id),
    );
    if (prev) {
      paneId = prev.pane_id;
      socket = prev.wezterm_socket;
    }
  }

  const useWin =
    (platform === "win32" && !(process.platform !== "win32" && typeof rootDir === "string" && rootDir.startsWith("/"))) ||
    (process.platform === "win32" && typeof rootDir === "string" && /^[A-Za-z]:[\\/]/.test(rootDir));
  const pApi = useWin ? path.win32 : path.posix;

  let instanceKey;
  let filePath;
  if (paneId && socket) {
    instanceKey = instanceKeyFromSocket(socket, platform);
    filePath = pApi.join(rootDir, instanceKey, `${paneId}.json`);
  } else {
    const safeSession = sanitizeCallbackSegment(sessionId);
    if (!safeSession) {
      return { ok: false, reason: "invalid_session_id", message: "Cannot derive safe registry filename from session ID" };
    }
    instanceKey = "_nosock";
    filePath = pApi.join(rootDir, "_nosock", `${safeSession}.json`);
  }

  const existing = readRawRecordFile(filePath);
  const sameSession = Boolean(existing && existing.harness === harness && existing.session_id === sessionId);
  const existingRecordPid = existing && existing.harness === harness ? parsePositivePid(existing.pid) : null;
  const existingPid = sameSession ? existingRecordPid : null;
  const resolvedPid = parsePositivePid(opts.pid) ?? detectHostPid(harness, {
    env,
    platform,
    existingPid,
    pidChecker,
    ppid: opts.ppid,
    ancestorWalker: opts.ancestorWalker,
  });
  const sameAgyProcess = Boolean(
    harness === "agy" &&
    existing &&
    existing.harness === "agy" &&
    existingRecordPid !== null &&
    resolvedPid !== null &&
    existingRecordPid === resolvedPid &&
    pidChecker(existingRecordPid),
  );
  const prevNative = (sameSession || sameAgyProcess) && existing.native && typeof existing.native === "object"
    ? existing.native
    : {};

  // When a child agy conversation shares the host process with its root pane,
  // backfill missing LS credentials onto the root pane record without altering its session_id.
  if (isAgyChild && envPaneId && envSocket && agyLs && agyCsrf) {
    try {
      const rootKey = instanceKeyFromSocket(envSocket, platform);
      const rootPath = pApi.join(rootDir, rootKey, `${envPaneId}.json`);
      const rootExisting = readRawRecordFile(rootPath);
      const rootPid = rootExisting ? parsePositivePid(rootExisting.pid) : null;
      const rootNative = rootExisting?.native && typeof rootExisting.native === "object" ? rootExisting.native : {};
      if (
        rootExisting &&
        rootExisting.harness === "agy" &&
        rootExisting.session_id === agyRootConvId &&
        rootPid !== null &&
        resolvedPid !== null &&
        rootPid === resolvedPid &&
        pidChecker(rootPid) &&
        (nonEmptyString(rootNative.ls_address) !== agyLs || rootNative.csrf_token !== agyCsrf)
      ) {
        const updatedRoot = {
          ...rootExisting,
          updated_at: now,
          native: {
            ...rootNative,
            ls_address: agyLs,
            csrf_token: agyCsrf,
            conversation_id: nonEmptyString(rootNative.conversation_id) || agyRootConvId,
          },
        };
        writePrivateFileAtomic(rootPath, JSON.stringify(updatedRoot) + "\n", platform);
      }
    } catch {
      // Best-effort root credential backfill.
    }
  }

  const native = {};
  if (harness === "agy") {
    const finalLs = agyLs || nonEmptyString(prevNative.ls_address);
    const finalCsrf = agyCsrf || (typeof prevNative.csrf_token === "string" && prevNative.csrf_token.length > 0 ? prevNative.csrf_token : null);
    if (finalLs) native.ls_address = finalLs;
    if (finalCsrf) native.csrf_token = finalCsrf;
    native.conversation_id = sessionId;
  } else {
    const finalSock = ccSock || nonEmptyString(prevNative.messaging_socket);
    const finalTok = ccTok || (typeof prevNative.messaging_token === "string" && prevNative.messaging_token.length > 0 ? prevNative.messaging_token : null);
    if (finalSock) native.messaging_socket = finalSock;
    if (finalTok) native.messaging_token = finalTok;
  }

  // Fast-path skip when record is fresh, PID is alive, and native credentials already match.
  if (
    !opts.force &&
    sameSession &&
    existingPid !== null &&
    existingPid === resolvedPid &&
    pidChecker(existingPid) &&
    (now - timestampValue(existing.updated_at)) < SELF_REGISTER_FRESH_MS &&
    (harness === "agy"
      ? nonEmptyString(prevNative.ls_address) === (native.ls_address ?? null) &&
        (prevNative.csrf_token ?? null) === (native.csrf_token ?? null)
      : nonEmptyString(prevNative.messaging_socket) === (native.messaging_socket ?? null) &&
        (prevNative.messaging_token ?? null) === (native.messaging_token ?? null))
  ) {
    return {
      ok: true,
      skipped: true,
      path: filePath,
      record: sanitizePaneRecord(
        { ...existing, pane_id: paneId ?? null, wezterm_socket: socket ?? null, instance_key: instanceKey, alive: true },
        platform,
      ),
    };
  }

  const cwd = (sameSession ? nonEmptyString(existing.cwd) : null) || nonEmptyString(cwdFallback) || "";
  const sessionName = sameSession ? nonEmptyString(existing.session_name) || "" : "";
  let transcriptPath = sameSession ? nonEmptyString(existing.transcript_path) || "" : "";
  if (!transcriptPath && harness === "agy") {
    const safeId = sanitizeCallbackSegment(sessionId);
    if (safeId) {
      const agyBase =
        nonEmptyString(env?.ANTIGRAVITY_CLI_DATA_DIR) ||
        nonEmptyString(env?.ANTIGRAVITY_APP_DATA_DIR) ||
        pApi.join(homeDir, ".gemini", "antigravity-cli");
      transcriptPath = pApi.join(agyBase, "brain", safeId, ".system_generated", "logs", "transcript_full.jsonl");
    }
  }

  const record = {
    version: 1,
    harness,
    pane_id: paneId || "",
    wezterm_socket: socket || "",
    instance_key: instanceKey,
    pid: resolvedPid,
    cwd,
    session_id: sessionId,
    session_name: sessionName,
    transcript_path: transcriptPath,
    updated_at: now,
    native,
    ...(sameSession && existing.workspace_vars === true ? { workspace_vars: true } : {}),
  };

  try {
    ensurePrivateDir(rootDir, platform);
    writePrivateFileAtomic(filePath, JSON.stringify(record) + "\n", platform);
  } catch (error) {
    return { ok: false, reason: "write_failed", message: error?.message || "Failed to write pane registry record" };
  }

  return {
    ok: true,
    skipped: false,
    path: filePath,
    record: sanitizePaneRecord(
      { ...record, pane_id: paneId ?? null, wezterm_socket: socket ?? null, alive: Boolean(resolvedPid && pidChecker(resolvedPid)) },
      platform,
    ),
  };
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
  const usage = [
    "Usage: node pane-registry.mjs self",
    "       node pane-registry.mjs list [--socket <sock>]",
    "       node pane-registry.mjs root",
    "       node pane-registry.mjs register-self",
    "Pane registry inspector and self-registration helper. Never outputs native messaging tokens or CSRF secrets.",
  ].join("\n");

  const [cmd, ...rest] = process.argv.slice(2);
  if (!cmd || cmd === "--help" || cmd === "-h") {
    console.log(usage);
    process.exit(0);
  }
  if (cmd === "root" && rest.length === 0) {
    console.log(registryRoot());
    process.exit(0);
  }
  if (cmd === "register-self" && rest.length === 0) {
    const res = registerSelfPane({ force: true });
    if (!res.ok) {
      console.error(JSON.stringify({ status: "not_registered", reason: res.reason, message: res.message }));
      process.exit(1);
    }
    console.log(JSON.stringify({ status: "registered", path: res.path, record: res.record }));
    process.exit(0);
  }
  if (cmd === "self" && rest.length === 0) {
    const self = resolveSelfPane();
    if (!self || !self.wezterm_socket || self.pane_id === null) {
      console.error(JSON.stringify({
        status: "not_found",
        message: "Cannot resolve current WezTerm socket and pane ID from env or pane registry",
      }));
      process.exit(1);
    }
    console.log(JSON.stringify(self));
    process.exit(0);
  }
  if (cmd === "list") {
    let socket;
    for (let i = 0; i < rest.length; i += 1) {
      if (rest[i] === "--socket" && i + 1 < rest.length) {
        socket = rest[++i];
      } else if (rest[i].startsWith("--socket=")) {
        socket = rest[i].slice("--socket=".length);
      } else {
        console.error(JSON.stringify({ status: "error", message: usage }));
        process.exit(1);
      }
    }
    const panes = listRegisteredPanes({ ...(socket ? { socket } : {}), includeDead: false })
      .map(rec => sanitizePaneRecord(rec));
    console.log(JSON.stringify(panes));
    process.exit(0);
  }
  console.error(JSON.stringify({ status: "error", message: usage }));
  process.exit(1);
}
