import { readdirSync, readFileSync, realpathSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const VALID_HARNESSES = new Set(["claude", "agy", "codex"]);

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
