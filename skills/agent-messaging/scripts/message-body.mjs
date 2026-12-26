// Shared by local pane delivery, Codex and the standalone executor payload.
import crypto from "node:crypto";
import { chmodSync, mkdirSync, renameSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pruneStaleFiles } from "./pane-registry.mjs";

export const DEFAULT_SPILL_BYTES = 2048;
const SUMMARY_MAX_LINES = 5;
const SUMMARY_MAX_CHARS = 400;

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

export function buildFilePointerMessage(filePath, summary) {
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

export function spillMessage(dir, text) {
  const bytes = Buffer.byteLength(text, "utf8");
  const file = writeSpillFileAtomic(dir, text);
  return {
    file,
    content: `[Full message (${bytes} bytes) saved to: ${file}]\nSummary:\n${buildCompactSummary(text)}`,
  };
}
