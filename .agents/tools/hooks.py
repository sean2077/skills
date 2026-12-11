#!/usr/bin/env python
"""Unified Claude Code / Codex / Grok hook runner for agent-scaffold.

Modes:
  --guard   PreToolUse guard blocking edits to the primary worktree (exit 2 on block)
  --budget  PostToolUse advisory warning when AGENTS.md exceeds line/char budgets
  --paths   Print resolved edited file paths (one per line) for project format hooks
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Dict, List, Optional, Set, Tuple


MAX_PAYLOAD_BYTES = 16 * 1024 * 1024
HOOK_DIR = os.path.dirname(os.path.abspath(__file__))
GITBASH_DRIVE = re.compile(r"^/([A-Za-z])(?:/(.*))?$")
PATCH_FILE = re.compile(r"^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$")
HEAD_REF = "ref: refs/heads/"
GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")
PROTECTED_OVERRIDE_RELPATHS = frozenset({".agents/allow-trunk-edit", ".claude/allow-trunk-edit"})
CASE_INSENSITIVE_OS = os.name == "nt" or sys.platform == "darwin"
_CYGPATH_AVAILABLE: Optional[bool] = None


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def clean_git_env() -> Dict[str, str]:
    env = os.environ.copy()
    for key in GIT_ENV_STRIP:
        env.pop(key, None)
    return env


class PayloadError(ValueError):
    """Hook stdin payload cannot be parsed safely."""


def subprocess_kwargs() -> Dict[str, object]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def read_payload() -> Dict[object, object]:
    raw = sys.stdin.buffer.read(MAX_PAYLOAD_BYTES + 1)
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise PayloadError(f"payload exceeds {MAX_PAYLOAD_BYTES} bytes")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise PayloadError(f"invalid UTF-8 JSON payload: {exc}") from exc
    if not isinstance(value, dict):
        raise PayloadError("payload top level must be a JSON object")
    return value


def tool_input_map(data: Dict[object, object]) -> Dict[object, object]:
    for key in ("tool_input", "toolInput"):
        value = data.get(key)
        if isinstance(value, dict):
            return value
        if isinstance(value, str) and value:
            return {"input": value}
    return {}


def raw_paths(data: Dict[object, object]) -> List[str]:
    tool_input = tool_input_map(data)
    result: List[str] = []
    for key in ("file_path", "notebook_path", "path"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            result.append(value)

    patch = tool_input.get("patch") or tool_input.get("input") or data.get("input")
    if isinstance(patch, str):
        for line in patch.splitlines():
            match = PATCH_FILE.match(line)
            if match:
                result.append(match.group(1).strip())

    seen: Set[str] = set()
    return [item for item in result if not (item in seen or seen.add(item))]


def validate_field(label: str, value: str) -> str:
    if any(sep in value for sep in ("\0", "\r", "\n", "\t")):
        raise PayloadError(f"{label} contains an unsupported control separator")
    return value


def _cygpath_windows(path: str) -> str:
    global _CYGPATH_AVAILABLE
    if _CYGPATH_AVAILABLE is False:
        return ""
    try:
        completed = subprocess.run(
            ["cygpath", "-w", "--", path],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            **subprocess_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        _CYGPATH_AVAILABLE = False
        return ""
    _CYGPATH_AVAILABLE = True
    return completed.stdout.strip() if completed.returncode == 0 else ""


def filesystem_path(path: str) -> str:
    path = path.replace("\r", "")
    if not path or os.name != "nt":
        return path
    if path.startswith("\\\\?\\UNC\\") or path.startswith("//?/UNC/"):
        return "\\\\" + path[8:].replace("/", "\\")
    if (path.startswith("\\\\?\\") or path.startswith("//?/")) and len(path) >= 6 and path[5] == ":":
        return path[4:].replace("/", "\\")
    if path.startswith("\\\\") or path.startswith("//"):
        return "\\\\" + path.lstrip("\\/").replace("/", "\\")
    unix = path.replace("\\", "/")
    match = GITBASH_DRIVE.match(unix)
    if match:
        rest = (match.group(2) or "").replace("/", "\\")
        return f"{match.group(1).upper()}:\\{rest}"
    if unix.startswith("/"):
        converted = _cygpath_windows(path)
        if converted:
            return converted
    if len(path) >= 2 and path[1] == ":":
        return path.replace("/", "\\")
    return path


def resolve_target(path: str) -> str:
    """Resolve symlinks and junctions along path, including dangling leaves and non-existent tails."""
    current = os.path.abspath(filesystem_path(path))
    seen: Set[str] = set()
    while True:
        key = os.path.normcase(current)
        if key in seen:
            return os.path.realpath(current)
        seen.add(key)
        tail: List[str] = []
        probe = current
        while probe and not os.path.lexists(probe):
            parent, name = os.path.split(probe)
            if parent == probe:
                break
            if name:
                tail.append(name)
            probe = parent
        if probe and os.path.islink(probe):
            try:
                link_target = filesystem_path(os.readlink(probe))
            except OSError:
                return os.path.realpath(current)
            if not os.path.isabs(link_target):
                link_target = os.path.join(os.path.realpath(os.path.dirname(probe)), link_target)
            current = os.path.abspath(os.path.join(link_target, *reversed(tail)))
            continue
        resolved_probe = filesystem_path(os.path.realpath(probe)) if probe else probe
        return os.path.abspath(os.path.join(resolved_probe, *reversed(tail)))


def logical_canonical(path: str) -> str:
    return os.path.normcase(os.path.abspath(filesystem_path(path)))


def canonical(path: str) -> str:
    return os.path.normcase(resolve_target(path))


def join_cwd(cwd: str, path: str) -> str:
    converted = filesystem_path(path)
    if os.path.isabs(converted):
        return os.path.abspath(converted)
    return os.path.abspath(os.path.join(filesystem_path(cwd), converted))


def payload_cwd(data: Dict[object, object]) -> str:
    for key in ("cwd", "workspaceRoot"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return validate_field("cwd", value)
    return validate_field("cwd", os.getcwd())


def edited_paths(data: Dict[object, object]) -> List[str]:
    cwd = payload_cwd(data)
    return [join_cwd(cwd, validate_field("path", item)) for item in raw_paths(data)]


def existing_dir(path: str) -> str:
    directory = path if os.path.isdir(path) else os.path.dirname(path)
    while directory and not os.path.isdir(directory):
        parent = os.path.dirname(directory)
        if parent == directory:
            break
        directory = parent
    return directory


def read_gitdir_pointer(git_file: str) -> Optional[str]:
    try:
        with open(git_file, encoding="utf-8") as handle:
            line = handle.readline().strip()
    except OSError:
        return None
    if not line.lower().startswith("gitdir:"):
        return None
    target = line.split(":", 1)[1].strip()
    if not target:
        return None
    converted = filesystem_path(target)
    if not os.path.isabs(converted):
        converted = os.path.join(os.path.dirname(git_file), converted)
    return os.path.abspath(converted)


def common_dir_from_git_dir(git_dir: str) -> str:
    try:
        with open(os.path.join(git_dir, "commondir"), encoding="utf-8") as handle:
            raw = handle.readline().strip()
    except OSError:
        raw = ""
    if not raw:
        return os.path.abspath(git_dir)
    converted = filesystem_path(raw)
    if not os.path.isabs(converted):
        converted = os.path.join(git_dir, converted)
    return os.path.abspath(converted)


def git_identity(path: str) -> Optional[Tuple[str, str, str]]:
    directory = existing_dir(path)
    while directory:
        meta = os.path.join(directory, ".git")
        if os.path.isdir(meta):
            git_dir = os.path.abspath(meta)
            return directory, git_dir, common_dir_from_git_dir(git_dir)
        if os.path.isfile(meta):
            git_dir = read_gitdir_pointer(meta)
            if git_dir is None:
                return None
            return directory, git_dir, common_dir_from_git_dir(git_dir)
        parent = os.path.dirname(directory)
        if parent == directory:
            break
        directory = parent
    return None


def is_primary(git_dir: str, common_dir: str) -> bool:
    return canonical(git_dir) == canonical(common_dir)


def project_root() -> Optional[str]:
    raw = os.environ.get("CLAUDE_PROJECT_DIR") or ""
    if raw:
        return os.path.abspath(filesystem_path(raw))
    # Installed path: <repo>/.agents/tools/hooks.py (2 levels under repo root).
    fallback = os.path.abspath(os.path.join(HOOK_DIR, "..", ".."))
    if os.path.lexists(os.path.join(fallback, ".git")):
        return fallback
    ident = git_identity(HOOK_DIR)
    return ident[0] if ident is not None else None


def ignored_relpaths(root: str, rel_paths: List[str]) -> Set[str]:
    if not rel_paths:
        return set()
    payload_bytes = ("\0".join(rel_paths) + "\0").encode("utf-8")
    env = clean_git_env()
    git_bin = shutil.which("git", path=env.get("PATH")) or "git"
    try:
        completed = subprocess.run(
            [git_bin, "-C", root, "check-ignore", "--stdin", "-z"],
            input=payload_bytes,
            capture_output=True,
            env=env,
            timeout=5,
            **subprocess_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if completed.returncode not in (0, 1):
        return set()
    return {
        entry.decode("utf-8", "surrogateescape").replace("\\", "/")
        for entry in completed.stdout.split(b"\0")
        if entry
    }


def read_branch(git_dir: str) -> str:
    try:
        with open(os.path.join(git_dir, "HEAD"), encoding="utf-8") as handle:
            text = handle.read().strip()
    except OSError:
        return "<detached>"
    if text.startswith(HEAD_REF):
        return text[len(HEAD_REF) :].strip() or "<detached>"
    return "<detached>"


def allow_trunk_edit(worktree_root: str) -> Tuple[bool, str]:
    candidates = (
        os.path.join(worktree_root, ".agents", "allow-trunk-edit"),
        os.path.join(worktree_root, ".claude", "allow-trunk-edit"),
    )
    stale_flag = ""
    now = time.time()
    for flag in candidates:
        if not os.path.isfile(flag):
            continue
        try:
            mtime = os.path.getmtime(flag)
        except OSError:
            continue
        if now - mtime <= 7200:
            return True, flag
        if not stale_flag:
            stale_flag = flag
    return False, stale_flag


def path_is_under(root: str, path: str) -> bool:
    try:
        rel = os.path.relpath(canonical(path), canonical(root))
    except ValueError:
        return False
    normalized = rel.replace("\\", "/")
    return normalized != ".." and not normalized.startswith("../")


def run_guard(data: Dict[object, object]) -> int:
    if os.environ.get("WORKTREE_ALLOW_TRUNK_EDIT") == "1":
        return 0
    proj = project_root()
    proj_ident = git_identity(proj) if proj is not None else None
    if proj is None or proj_ident is None:
        sys.stderr.write("trunk_edit_guard: cannot resolve project root, allowing\n")
        return 0

    proj_common = canonical(proj_ident[2])
    wt_cmd = os.environ.get("WORKTREE_GUARD_CMD") or "python .agents/tools/worktree.py"

    primary_hits: List[Tuple[str, str, str, str]] = []
    rel_by_root: Dict[str, List[str]] = {}
    seen_hits: Set[Tuple[str, str]] = set()
    for file_path in edited_paths(data):
        candidates = [file_path]
        resolved = resolve_target(file_path)
        if logical_canonical(resolved) != logical_canonical(file_path):
            candidates.append(resolved)
        for candidate in candidates:
            ident = git_identity(candidate)
            if ident is None:
                continue
            worktree_root, git_dir, common_dir = ident
            if canonical(common_dir) != proj_common or not is_primary(git_dir, common_dir):
                continue
            try:
                rel = os.path.relpath(candidate, worktree_root).replace("\\", "/")
            except ValueError:
                rel = ""
            hit_key = (canonical(worktree_root), os.path.normcase(rel))
            if hit_key in seen_hits:
                continue
            seen_hits.add(hit_key)
            label = file_path if candidate == file_path else f"{file_path} -> {candidate}"
            primary_hits.append((label, worktree_root, git_dir, rel))
            if (
                rel
                and rel != "."
                and not rel.startswith("../")
                and rel.lower() not in PROTECTED_OVERRIDE_RELPATHS
            ):
                rel_by_root.setdefault(worktree_root, []).append(rel)

    if not primary_hits:
        return 0

    ignored_by_root = {
        root: ignored_relpaths(root, rels) for root, rels in rel_by_root.items()
    }
    blocked = 0
    for file_path, worktree_root, git_dir, rel in primary_hits:
        if rel.lower() not in PROTECTED_OVERRIDE_RELPATHS and rel in ignored_by_root.get(worktree_root, set()):
            continue
        allowed, flag = allow_trunk_edit(worktree_root)
        if allowed:
            continue
        stale = f" (a STALE {flag} exists -- touch it again to renew)" if flag else ""
        flag_path = os.path.join(worktree_root, ".agents", "allow-trunk-edit")
        sys.stderr.write(
            f"trunk_edit_guard: BLOCKED -- {file_path}\n"
            f"This is the primary worktree on active trunk branch '{read_branch(git_dir)}'.\n"
            "Edit the assigned linked task worktree instead, including for docs.\n"
            "Reuse user/workbench worktrees wherever located; do not create a second one.\n"
            "Only with no assigned worktree and a scaffold-owned lifecycle:\n"
            f"    {wt_cmd} new <name>      # then target the printed worktree path\n"
            "Only if the user explicitly authorized a trunk edit in this conversation:\n"
            f"    touch {flag_path}    # auto-expires in 2 h{stale}\n"
        )
        blocked = 2
    return blocked


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def is_authority_doc(path: str) -> bool:
    name = os.path.basename(path.rstrip("\\/"))
    if CASE_INSENSITIVE_OS:
        return name.casefold() in ("agents.md", "claude.md")
    return name in ("AGENTS.md", "CLAUDE.md")


def resolve_contract(path: str) -> Optional[str]:
    real = resolve_target(path)
    return real if os.path.isfile(real) else None


def run_budget(data: Dict[object, object]) -> int:
    if not any(is_authority_doc(item) for item in raw_paths(data)):
        return 0
    max_root_lines = env_int("AUTHORITY_DOC_MAX_ROOT", 320)
    max_nested_lines = env_int("AUTHORITY_DOC_MAX_NESTED", 120)
    max_root_chars = env_int("AUTHORITY_DOC_MAX_ROOT_CHARS", 25600)
    max_nested_chars = env_int("AUTHORITY_DOC_MAX_NESTED_CHARS", 9600)
    proj = project_root()
    proj_ident = git_identity(proj) if proj is not None else None
    if proj is None or proj_ident is None:
        return 0
    proj_common = canonical(proj_ident[2])

    warnings: List[str] = []
    seen: Set[str] = set()
    for file_path in edited_paths(data):
        if not is_authority_doc(file_path) or not os.path.lexists(file_path):
            continue
        ident = git_identity(file_path)
        if ident is None or canonical(ident[2]) != proj_common:
            continue
        real = resolve_contract(file_path)
        if real is None:
            continue
        root_real = os.path.realpath(ident[0])
        if not path_is_under(root_real, real):
            continue
        real_key = canonical(real)
        if real_key in seen:
            continue
        seen.add(real_key)
        try:
            with open(real, encoding="utf-8") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError):
            continue
        lines = text.count("\n") + (0 if not text or text.endswith("\n") else 1)
        chars = len(text)
        rel = os.path.relpath(real, root_real).replace("\\", "/")
        is_root_doc = (rel.casefold() == "agents.md") if CASE_INSENSITIVE_OS else (rel == "AGENTS.md")
        if is_root_doc:
            line_budget, char_budget = max_root_lines, max_root_chars
        else:
            line_budget, char_budget = max_nested_lines, max_nested_chars
        parts: List[str] = []
        if lines > line_budget:
            parts.append(f"{lines} lines (budget {line_budget}, +{lines - line_budget} over)")
        if chars > char_budget:
            parts.append(f"{chars} characters (budget {char_budget}, +{chars - char_budget} over)")
        if parts:
            warnings.append(f"{rel} -- {'; '.join(parts)}")

    if not warnings:
        return 0
    msg = (
        "Authoritative-doc budget exceeded -- AGENTS.md is an ENTRY POINT, not a detail dump:\n"
        + "".join(f"  - {item}\n" for item in warnings)
        + "Keep the contract lean: move detail into docs/ and link to it; leave inline only "
        "important, frequently-needed points. Trim back under the relevant budget, or raise "
        "the matching AUTHORITY_DOC_MAX_* override if the budget is genuinely too low."
    )
    sys.stdout.write(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": msg,
                }
            },
            separators=(",", ":"),
            ensure_ascii=False,
        )
        + "\n"
    )
    return 0


def main() -> int:
    configure_stdio()
    if sys.version_info < (3, 8):
        if "--guard" in sys.argv[1:]:
            sys.stderr.write("trunk_edit_guard: Python 3.8+ is required; blocking the edit\n")
            return 2
        if "--budget" in sys.argv[1:]:
            return 0
        return 3
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--guard", action="store_true", help="run the primary-worktree PreToolUse guard")
    mode.add_argument("--budget", action="store_true", help="run the AGENTS.md PostToolUse budget advisor")
    mode.add_argument("--paths", action="store_true", help="print resolved edited paths one per line")
    args = parser.parse_args()
    try:
        data = read_payload()
        if args.guard:
            return run_guard(data)
        if args.budget:
            return run_budget(data)
        for path in edited_paths(data):
            print(path)
        return 0
    except PayloadError as exc:
        if args.budget:
            sys.stderr.write("authority_doc_budget: could not parse hook input; advisory skipped\n")
            return 0
        if args.guard:
            sys.stderr.write("trunk_edit_guard: cannot parse hook input safely; blocking the edit\n")
            return 2
        sys.stderr.write(f"hooks: {exc}\n")
        return 2
    except Exception as exc:
        if args.budget:
            sys.stderr.write(f"authority_doc_budget: unexpected error ({exc}); advisory skipped\n")
            return 0
        if args.guard:
            sys.stderr.write(f"trunk_edit_guard: unexpected error ({exc}); blocking the edit\n")
            return 2
        sys.stderr.write(f"hooks: unexpected error: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
