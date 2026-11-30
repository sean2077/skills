import crypto from "node:crypto";
import {
  chmodSync,
  closeSync,
  fstatSync,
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
    return {
      ok: false,
      reason: "not_found",
      message: "No live registered pane matches the target selector",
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
  if (!targetPane && !targetSession && !targetName) {
    throw new Error("Callback target requires at least one of pane, session, or name");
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

  const payload = {
    version: 1,
    target: {
      pane: targetPane,
      socket: targetSocket,
      session: targetSession,
      name: targetName,
    },
    sender_label: nonEmptyString(senderLabel) || "",
    result_file: nonEmptyString(resultFile) || "",
    fallback_terminal: Boolean(fallbackTerminal),
    skills_dir: nonEmptyString(skillsDir) || DEFAULT_MESSAGING_SKILLS_DIR,
    armed_at: typeof armedAt === "number" && Number.isFinite(armedAt) ? armedAt : Date.now(),
  };

  writePrivateFileAtomic(filePath, JSON.stringify(payload) + "\n", platform);
  return { path: filePath, filename, keyType, payload };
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
    "Read-only pane registry inspector. Never outputs native messaging tokens or CSRF secrets.",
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
