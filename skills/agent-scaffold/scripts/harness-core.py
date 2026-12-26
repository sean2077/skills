#!/usr/bin/env python
"""Preflight, reconcile and verify a project Agent harness."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

# Never emit __pycache__/*.pyc into the installed skill directory when invoked directly via python.
sys.dont_write_bytecode = True
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple


SCHEMA_VERSION = 3
SKILL_DIR = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = SKILL_DIR / "scripts" / "managed-assets.json"
RELINK_TOOL = SKILL_DIR / "assets" / "runtime" / "relink-skills.py"
SUBAGENT_GENERATOR = SKILL_DIR / "assets" / "runtime" / "generate-subagents.py"

FEATURES = ("worktree", "conventions", "release")
START_PREFIX = "<!-- agent-scaffold:start"
END_MARKER = "<!-- agent-scaffold:end -->"
WORKTREE_START = "<!-- agent-scaffold:worktree:start -->"
WORKTREE_END = "<!-- agent-scaffold:worktree:end -->"
CONVENTIONS_START = "<!-- agent-scaffold:conventions:start -->"
CONVENTIONS_END = "<!-- agent-scaffold:conventions:end -->"
RELEASE_START = "<!-- agent-scaffold:release:start -->"
RELEASE_END = "<!-- agent-scaffold:release:end -->"

EOL_START = "# agent-scaffold:line-endings:start"
EOL_END = "# agent-scaffold:line-endings:end"

GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")
REQUIRED_ASSETS = frozenset(
    {
        "contract.line-endings",
        "seed.editorconfig",
        "contract.agents",
        "host.claude-hooks",
        "host.codex-hooks",
        "runtime.hooks",
        "runtime.relink-skills",
        "runtime.subagent-generator",
        "seed.harness-readme",
    }
)
INSTALL_DIRECTORIES = (
    ".agents",
    ".agents/tools",
    ".agents/tools/hooks",
    ".agents/tools/release",
    ".agents/conventions",
    ".agents/skills",
    ".agents/subagents",
    ".claude",
    ".claude/skills",
    ".claude/agents",
    ".codex",
    ".codex/agents",
)
PRUNABLE_DIRS = (
    ".agents/tools/hooks",
    ".agents/tools/release",
    ".agents/conventions",
)
ALLOWED_STRATEGIES = frozenset({"copy", "seed", "managed-block", "prepend-block", "merge-json"})
CHECK_STATUSES = frozenset({"pass", "fail", "create", "adopt", "refresh", "remove", "present", "attention"})

_MODULE_CACHE: Dict[str, Any] = {}


class CoreError(RuntimeError):
    """Fail-closed contract, manifest, or preflight error."""


@dataclass(frozen=True)
class Settings:
    worktree: bool
    conventions: bool
    release: bool


def _load_module(name: str, path: Path) -> Any:
    cached = _MODULE_CACHE.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise CoreError(f"cannot load internal module: {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _MODULE_CACHE[name] = mod
    return mod


def _relink_mod() -> Any:
    return _load_module("agent_scaffold_relink", RELINK_TOOL)


def _subagent_mod() -> Any:
    return _load_module("agent_scaffold_subagent_gen", SUBAGENT_GENERATOR)


# ---------------------------------------------------------------------------
# Strict JSON & Atomic I/O
# ---------------------------------------------------------------------------


def _reject_constant(value: str) -> None:
    raise CoreError(f"unsupported non-standard JSON constant: {value}")


def _validate_json_value(value: Any, label: str) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise CoreError(f"{label}: non-finite JSON number is unsupported")
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise CoreError(f"{label}: invalid Unicode scalar in JSON string") from exc
    elif isinstance(value, list):
        for item in value:
            _validate_json_value(item, label)
    elif isinstance(value, dict):
        for key, item in value.items():
            _validate_json_value(key, label)
            _validate_json_value(item, label)


def load_json(path: Path, label: Optional[str] = None) -> Any:
    desc = label or str(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CoreError(f"cannot read {desc}: {exc}") from exc

    def unique_pairs(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        obj: Dict[str, Any] = {}
        for key, val in pairs:
            if key in obj:
                raise CoreError(f"{desc}: duplicate JSON key {key!r}")
            obj[key] = val
        return obj

    try:
        value = json.loads(raw, object_pairs_hook=unique_pairs, parse_constant=_reject_constant)
    except CoreError:
        raise
    except ValueError as exc:
        raise CoreError(f"{desc}: invalid JSON ({exc})") from exc
    _validate_json_value(value, desc)
    return value


def json_text(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def _is_symlink_or_reparse(path: Path) -> bool:
    return bool(_relink_mod().is_reparse_or_symlink(path))


def _require_safe_ancestors(root: Path, rel: str) -> Path:
    relink = _relink_mod()
    try:
        dest = relink.within_repo(root, rel)
    except relink.ContractError as exc:
        raise CoreError(str(exc)) from exc
    root_abs = Path(os.path.abspath(str(root)))
    cur = Path(os.path.abspath(str(dest.parent)))
    chain: List[Path] = []
    while cur != root_abs:
        chain.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for directory in reversed(chain):
        try:
            relink.require_real_directory(directory)
        except relink.ContractError as exc:
            raise CoreError(str(exc)) from exc
    return dest


def atomic_write_bytes(target: Path, data: bytes, *, mode: Optional[int] = None) -> None:
    if os.path.lexists(target) and (_is_symlink_or_reparse(target) or target.is_dir()):
        raise CoreError(f"refusing to write through non-regular or symlinked target: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = stat.S_IMODE(target.stat().st_mode) if target.is_file() else 0o644
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.agent-scaffold-", dir=str(target.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
        os.replace(tmp, target)
        _sync_parent_dir(target.parent)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _sync_parent_dir(directory: Path) -> None:
    if os.name == "nt":
        return
    try:
        dir_fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def atomic_replace_file(source: Path, target: Path, *, executable: bool = False) -> bool:
    """Copy source to target atomically if content differs; preserve mtime on no-op."""
    if os.path.lexists(target) and (_is_symlink_or_reparse(target) or not target.is_file()):
        raise CoreError(f"refusing to overwrite symlink or non-regular file: {target}")
    data = source.read_bytes()
    changed = True
    if target.is_file() and target.read_bytes() == data:
        changed = False
    if changed:
        mode = 0o755 if executable else (stat.S_IMODE(target.stat().st_mode) if target.is_file() else 0o644)
        atomic_write_bytes(target, data, mode=mode)
    if executable:
        try:
            current = stat.S_IMODE(target.stat().st_mode)
            if not (current & 0o111):
                os.chmod(target, current | 0o111)
        except OSError:
            pass
    return changed


# ---------------------------------------------------------------------------
# Manifest Loading & Querying
# ---------------------------------------------------------------------------


def _safe_relative(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or value.startswith(("/", "\\")):
        raise CoreError(f"{label}: expected a non-empty relative path, got {value!r}")
    parts = Path(value).parts
    if ".." in parts or ":" in value:
        raise CoreError(f"{label}: unsafe relative path {value!r}")
    return value.replace("\\", "/")


def load_manifest(manifest_path: Path = DEFAULT_MANIFEST) -> Dict[str, Any]:
    data = load_json(manifest_path, f"manifest {manifest_path}")
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        raise CoreError(f"manifest schema_version must be {SCHEMA_VERSION}")
    assets = data.get("assets")
    if not isinstance(assets, list) or not assets:
        raise CoreError("manifest assets must be a non-empty list")

    seen_ids: Set[str] = set()
    seen_targets: Set[str] = set()
    skill_root = manifest_path.resolve().parents[1]
    for item in assets:
        if not isinstance(item, dict):
            raise CoreError("manifest asset entries must be objects")
        asset_id = item.get("id")
        if not isinstance(asset_id, str) or not asset_id or asset_id in seen_ids:
            raise CoreError(f"invalid or duplicate asset id: {asset_id!r}")
        seen_ids.add(asset_id)
        source = _safe_relative(item.get("source"), f"asset {asset_id} source")
        target = _safe_relative(item.get("target"), f"asset {asset_id} target")
        if target in seen_targets:
            raise CoreError(f"duplicate manifest target: {target}")
        seen_targets.add(target)
        strategy = item.get("strategy")
        if strategy not in ALLOWED_STRATEGIES:
            raise CoreError(f"asset {asset_id}: unsupported strategy {strategy!r}")
        feature = item.get("feature")
        if feature is not None and feature not in FEATURES:
            raise CoreError(f"asset {asset_id}: invalid feature {feature!r}")
        if not isinstance(item.get("executable"), bool):
            raise CoreError(f"asset {asset_id}: executable must be boolean")
        if not (skill_root / source).is_file():
            raise CoreError(f"asset {asset_id}: missing source file {source}")

    missing_required = sorted(REQUIRED_ASSETS - seen_ids)
    if missing_required:
        raise CoreError(f"manifest missing required asset IDs: {missing_required}")

    retired = data.get("retired_assets", {})
    if not isinstance(retired, dict):
        raise CoreError("retired assets must declare content digests")
    for rel, digest in retired.items():
        _safe_relative(rel, "retired_assets")
        if rel in seen_targets or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise CoreError(f"invalid retired asset: {rel}")

    invariants = data.get("line_invariants", [])
    if not isinstance(invariants, list):
        raise CoreError("manifest line_invariants must be a list")
    for entry in invariants:
        if not isinstance(entry, dict):
            raise CoreError("manifest line_invariants entries must be objects")
        _safe_relative(entry.get("target"), "line_invariant target")
        feature = entry.get("feature")
        if feature is not None and feature not in FEATURES:
            raise CoreError(f"line_invariant {entry.get('id')}: invalid feature {feature!r}")
        lines = entry.get("lines")
        if not isinstance(lines, list) or not all(isinstance(line, str) and line for line in lines):
            raise CoreError(f"line_invariant {entry.get('id')}: lines must be non-empty strings")

    return data


def asset_by_id(manifest: Dict[str, Any], asset_id: str) -> Dict[str, Any]:
    for item in manifest["assets"]:
        if item["id"] == asset_id:
            return item
    raise CoreError(f"manifest missing asset: {asset_id}")


def _feature_enabled(feature: Optional[str], settings: Settings) -> bool:
    return feature is None or getattr(settings, feature)


def active_assets(
    manifest: Dict[str, Any],
    settings: Settings,
    *,
    strategies: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    allowed = set(strategies) if strategies is not None else None
    return [
        item
        for item in manifest["assets"]
        if _feature_enabled(item.get("feature"), settings)
        and (allowed is None or item["strategy"] in allowed)
    ]


def inactive_copy_targets(manifest: Dict[str, Any], settings: Settings) -> List[str]:
    """Managed copy targets belonging to disabled features (cleaned on upgrade)."""
    active_targets = {item["target"] for item in active_assets(manifest, settings, strategies=("copy",))}
    return [
        item["target"]
        for item in manifest["assets"]
        if item["strategy"] == "copy" and item["target"] not in active_targets
    ]


def active_line_invariants(manifest: Dict[str, Any], settings: Settings) -> List[Dict[str, Any]]:
    return [
        entry
        for entry in manifest.get("line_invariants", [])
        if _feature_enabled(entry.get("feature"), settings)
    ]


# ---------------------------------------------------------------------------
# AGENTS.md Parsing, Settings Resolution
# ---------------------------------------------------------------------------


def _read_text_with_style(path: Path) -> Tuple[str, bool, str]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise CoreError(f"cannot read {path}: {exc}") from exc
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    payload = raw[3:] if has_bom else raw
    try:
        decoded = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CoreError(f"{path}: invalid UTF-8 text ({exc})") from exc
    crlf_count = decoded.count("\r\n")
    lf_count = decoded.count("\n")
    newline = "\r\n" if (crlf_count > 0 and crlf_count == lf_count) else "\n"
    return decoded.replace("\r\n", "\n").replace("\r", "\n"), has_bom, newline


def _encode_with_style(lf_text: str, has_bom: bool, newline: str) -> bytes:
    rendered = lf_text.replace("\n", "\r\n") if newline == "\r\n" else lf_text
    prefix = b"\xef\xbb\xbf" if has_bom else b""
    return prefix + rendered.encode("utf-8")


def _read_lf(path: Path) -> str:
    return _read_text_with_style(path)[0]


def marker_state(text: str) -> Optional[Tuple[int, int]]:
    lines = text.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(START_PREFIX)]
    ends = [i for i, line in enumerate(lines) if line.strip() == END_MARKER]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise CoreError(
            "AGENTS.md has malformed agent-scaffold markers (expected one start before one end)"
        )
    return starts[0], ends[0]


def extract_managed_block(text: str) -> Optional[str]:
    span = marker_state(text)
    if span is None:
        return None
    start, end = span
    lines = text.splitlines()
    return "\n".join(lines[start : end + 1]) + "\n"


def parse_managed_header(block: str) -> Dict[str, str]:
    match = re.fullmatch(
        r"<!-- agent-scaffold:start \(managed; edit outside\) worktree=(on|off) "
        r"conventions=(on|off) release=(on|off) -->", block.splitlines()[0]
    )
    if not match:
        raise CoreError("unsupported or malformed managed header. Inspect ownership before a clean replacement")
    return dict(zip(FEATURES, match.groups()))


def resolve_settings(
    target: Path, *, worktree: Optional[bool] = None, conventions: Optional[bool] = None,
    release: Optional[bool] = None, agents_text: Optional[str] = None,
) -> Settings:
    if os.path.lexists(target / ".agents/scaffold.json"):
        raise CoreError("unsupported .agents/scaffold.json. Inspect it before a clean replacement")
    agents = target / "AGENTS.md"
    if not os.path.lexists(agents):
        agents = target / "CLAUDE.md"
    if agents_text is None and agents.is_file() and not _is_symlink_or_reparse(agents):
        agents_text = _read_lf(agents)
    block = extract_managed_block(agents_text or "")
    header = parse_managed_header(block) if block else {}
    return Settings(
        worktree if worktree is not None else header.get("worktree", "on") == "on",
        conventions if conventions is not None else header.get("conventions", "on") == "on",
        release if release is not None else header.get("release", "off") == "on",
    )


def _toggle_section(text: str, start_marker: str, end_marker: str, keep: bool) -> str:
    pattern = re.compile(
        rf"{re.escape(start_marker)}\n([\s\S]*?){re.escape(end_marker)}\n?"
    )
    if keep:
        return pattern.sub(lambda m: m.group(1), text)
    return pattern.sub("", text)


def render_agents_template(template_path: Path, settings: Settings) -> str:
    text = _read_lf(template_path)
    header_line = (
        f"<!-- agent-scaffold:start (managed; edit outside) "
        f"worktree={'on' if settings.worktree else 'off'} "
        f"conventions={'on' if settings.conventions else 'off'} "
        f"release={'on' if settings.release else 'off'} -->"
    )
    lines = text.splitlines()
    if not lines or not lines[0].startswith(START_PREFIX):
        raise CoreError(f"{template_path}: template must start with {START_PREFIX}")
    lines[0] = header_line
    rendered = "\n".join(lines) + "\n"
    rendered = _toggle_section(rendered, WORKTREE_START, WORKTREE_END, settings.worktree)
    rendered = _toggle_section(rendered, CONVENTIONS_START, CONVENTIONS_END, settings.conventions)
    rendered = _toggle_section(rendered, RELEASE_START, RELEASE_END, settings.release)
    # Collapse accidental triple blank lines from stripped optional blocks.
    rendered = re.sub(r"\n{3,}", "\n\n", rendered)
    return rendered


def splice_agents_block(existing: Optional[str], rendered_block: str) -> str:
    if existing is None or not existing.strip():
        return rendered_block
    span = marker_state(existing)
    if span is None:
        sep = "" if existing.endswith("\n\n") else ("\n" if existing.endswith("\n") else "\n\n")
        return existing + sep + rendered_block
    start, end = span
    lines = existing.splitlines()
    block_lines = rendered_block.rstrip("\n").splitlines()
    updated = lines[:start] + block_lines + lines[end + 1 :]
    return "\n".join(updated) + "\n"


def managed_block_matches(agents_path: Path, template_path: Path, settings: Settings) -> bool:
    if not agents_path.is_file() or _is_symlink_or_reparse(agents_path):
        return False
    current = extract_managed_block(_read_lf(agents_path))
    return current == render_agents_template(template_path, settings)


# ---------------------------------------------------------------------------
# Line Endings & Line Invariants
# ---------------------------------------------------------------------------


def new_project(target: Path) -> bool:
    # Only seed repository-wide policy in an empty checkout.
    if any(p.name not in (".git", ".worktrees") for p in target.iterdir()):
        return False
    # An empty directory layout can also result from a sparse or deleted checkout.
    tracked = _run_git(target, "--no-optional-locks", "ls-files", "-z", "--cached")
    return tracked.returncode == 0 and not tracked.stdout


def line_endings_candidate(target_path: Path, source_path: Path, *, seed: bool = True) -> bytes:
    block = _read_lf(source_path).rstrip("\n")
    if EOL_START not in block or EOL_END not in block:
        raise CoreError(f"{source_path}: missing managed EOL block markers")
    if not os.path.lexists(target_path):
        return (block + "\n").encode("utf-8") if seed else b""
    if _is_symlink_or_reparse(target_path) or not target_path.is_file():
        raise CoreError(f"{target_path}: expected a regular non-symlink file")
    existing, has_bom, newline = _read_text_with_style(target_path)
    lines = existing.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == EOL_START]
    ends = [i for i, line in enumerate(lines) if line.strip() == EOL_END]
    if not starts and not ends:
        if not seed:
            return target_path.read_bytes()
        body = existing.lstrip("\n")
        combined = block + "\n" + body if body else block + "\n"
        return _encode_with_style(combined, has_bom, newline)
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise CoreError(f"{target_path}: malformed agent-scaffold EOL markers")
    # Always hoist the managed EOL block to the top (after BOM) so project rules below take precedence.
    before = lines[: starts[0]]
    after = lines[ends[0] + 1 :]
    tail = before + after
    merged = block.splitlines() + tail
    return _encode_with_style("\n".join(merged) + "\n", has_bom, newline)


def reconcile_lines(
    existing: Optional[str],
    required_lines: Sequence[str],
    *,
    remove_lines: Sequence[str] = (),
) -> str:
    remove_set = set(remove_lines)
    base_lines = existing.splitlines() if existing else []
    filtered = [line for line in base_lines if line not in remove_set]
    present = set(filtered)
    for line in required_lines:
        if line not in present:
            filtered.append(line)
            present.add(line)
    return ("\n".join(filtered) + "\n") if filtered else ""


def missing_required_lines(target: Path, lines: Sequence[str]) -> List[str]:
    if not os.path.lexists(target):
        return list(lines)
    if _is_symlink_or_reparse(target) or not target.is_file():
        raise CoreError(f"{target}: expected a regular non-symlink file")
    existing = set(_read_lf(target).splitlines())
    return [line for line in lines if line not in existing]


def _run_git(
    repo: Path, *args: str, input_text: Optional[str] = None
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in GIT_ENV_STRIP:
        env.pop(key, None)
    git_bin = shutil.which("git", path=env.get("PATH")) or "git"
    try:
        return subprocess.run(
            [git_bin, "-C", str(repo), *args],
            input=input_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )
    except OSError as exc:
        return subprocess.CompletedProcess(
            [git_bin, "-C", str(repo), *args], 127, "", str(exc)
        )


def line_endings_checks(target: Path, managed_targets: Sequence[str]) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    if managed_targets:
        stdin_payload = "\0".join(managed_targets) + "\0"
        attr = _run_git(
            target,
            "--no-optional-locks",
            "check-attr",
            "-z",
            "--stdin",
            "text",
            "eol",
            input_text=stdin_payload,
        )
        if attr.returncode != 0:
            checks.append(
                check_record(
                    "eol.managed-attributes",
                    "fail",
                    ".gitattributes",
                    "ensure git check-attr succeeds in the repository",
                    detail=attr.stderr.strip() or f"git check-attr exited {attr.returncode}",
                )
            )
        else:
            tokens = attr.stdout.split("\0")
            attrs: Dict[str, Dict[str, str]] = {}
            for idx in range(0, len(tokens) - 2, 3):
                rel_key = tokens[idx].replace("\\", "/")
                attrs.setdefault(rel_key, {})[tokens[idx + 1]] = tokens[idx + 2]
            bad = [
                rel
                for rel in managed_targets
                if attrs.get(rel, {}).get("text") != "set" or attrs.get(rel, {}).get("eol") != "lf"
            ]
            if bad:
                checks.append(
                    check_record(
                        "eol.managed-attributes",
                        "fail",
                        ".gitattributes",
                        "ensure managed runtime and convention files resolve to text eol=lf in .gitattributes",
                        detail=f"non-lf effective attribute: {', '.join(bad[:6])}",
                    )
                )
            else:
                checks.append(
                    check_record(
                        "eol.managed-attributes",
                        "pass",
                        ".gitattributes",
                        "",
                        detail=f"{len(managed_targets)} managed file(s) resolve to text eol=lf",
                    )
                )

    eol_ls = _run_git(target, "--no-optional-locks", "ls-files", "--eol", "-z", "--", *managed_targets)
    if eol_ls.returncode != 0:
        checks.append(
            check_record(
                "eol.tracked-crlf",
                "fail",
                ".gitattributes",
                "ensure git ls-files --eol succeeds in the repository",
                detail=eol_ls.stderr.strip() or f"git ls-files --eol exited {eol_ls.returncode}",
            )
        )
    else:
        crlf_files: List[str] = []
        for entry in eol_ls.stdout.split("\0"):
            if not entry or "\t" not in entry:
                continue
            header, path_rel = entry.split("\t", 1)
            parts = header.split(None, 2)
            if len(parts) < 3:
                continue
            idx_eol, wt_eol, attr_col = parts
            attr_tokens = set(attr_col[len("attr/") :].split()) if attr_col.startswith("attr/") else set()
            if "-text" in attr_tokens or "binary" in attr_tokens or "eol=crlf" in attr_tokens:
                continue
            if "eol=lf" not in attr_tokens:
                continue
            if idx_eol in ("i/crlf", "i/mixed") or wt_eol in ("w/crlf", "w/mixed"):
                crlf_files.append(path_rel)
        if crlf_files:
            checks.append(
                check_record(
                    "eol.tracked-crlf",
                    "attention",
                    ".gitattributes",
                    "normalize with `git add --renormalize .` after explicit authorization (or add -text/eol=crlf exceptions)",
                    detail=f"{len(crlf_files)} tracked file(s) have CRLF/mixed EOL under eol=lf (e.g. {', '.join(crlf_files[:3])})",
                )
            )
    return checks


# ---------------------------------------------------------------------------
# Host Hook Validation, Preparation, Merge & Verification
# ---------------------------------------------------------------------------


def is_managed_hook_command(command: str) -> bool:
    if not isinstance(command, str):
        return False
    return command in {
        f"python -X utf8 {script} --{mode}"
        for script in ('.agents/tools/hooks.py', '"${CLAUDE_PROJECT_DIR}/.agents/tools/hooks.py"')
        for mode in ("guard", "budget")
    }


def _is_managed_entry(entry: Dict[str, Any]) -> bool:
    return entry.get("type", "command") == "command" and is_managed_hook_command(entry.get("command", ""))


def validate_hook_config(data: Any, label: str) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise CoreError(f"{label}: top-level JSON must be an object")
    hooks = data.get("hooks")
    if hooks is None:
        return data
    if not isinstance(hooks, dict):
        raise CoreError(f"{label}: 'hooks' must be an object")
    for event, groups in hooks.items():
        if not isinstance(event, str):
            raise CoreError(f"{label}: hook event key must be a string")
        if groups is None:
            continue
        if not isinstance(groups, list):
            raise CoreError(f"{label}: hooks.{event} must be a list")
        for idx, group in enumerate(groups):
            if not isinstance(group, dict):
                raise CoreError(f"{label}: hooks.{event}[{idx}] must be an object")
            if "matcher" in group and group["matcher"] is not None and not isinstance(group["matcher"], str):
                raise CoreError(f"{label}: hooks.{event}[{idx}].matcher must be a string")
            entries = group.get("hooks")
            if entries is None:
                continue
            if not isinstance(entries, list):
                raise CoreError(f"{label}: hooks.{event}[{idx}].hooks must be a list")
            for h_idx, entry in enumerate(entries):
                if not isinstance(entry, dict):
                    raise CoreError(f"{label}: hooks.{event}[{idx}].hooks[{h_idx}] must be an object")
                hook_type = entry.get("type", "command")
                if not isinstance(hook_type, str):
                    raise CoreError(f"{label}: hooks.{event}[{idx}].hooks[{h_idx}].type must be a string")
                if hook_type == "command" and not isinstance(entry.get("command"), str):
                    raise CoreError(f"{label}: hooks.{event}[{idx}].hooks[{h_idx}] must have string command")
    return data


def prepare_hooks(source_data: Dict[str, Any], worktree: bool) -> Dict[str, Any]:
    validate_hook_config(source_data, "hook source")
    return source_data if worktree else {"hooks": {}}


def _canonical_entry(entry: Dict[str, Any]) -> str:
    return json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _group_key(group: Dict[str, Any]) -> str:
    meta = {k: v for k, v in group.items() if k != "hooks"}
    return json.dumps(meta, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def merge_hooks(existing_data: Optional[Dict[str, Any]], addition_data: Dict[str, Any]) -> Dict[str, Any]:
    base = copy.deepcopy(existing_data) if existing_data is not None else {}
    validate_hook_config(base, "existing hook config")
    validate_hook_config(addition_data, "managed hook addition")

    existing_hooks = base.get("hooks") or {}
    merged_hooks: Dict[str, List[Dict[str, Any]]] = {}

    # Strip owned hook commands, preserving every user entry & order.
    for event, groups in existing_hooks.items():
        cleaned_groups: List[Dict[str, Any]] = []
        for group in groups or []:
            user_entries = [e for e in (group.get("hooks") or []) if not _is_managed_entry(e)]
            if user_entries:
                new_group = copy.deepcopy(group)
                new_group["hooks"] = user_entries
                cleaned_groups.append(new_group)
        if cleaned_groups:
            merged_hooks[event] = cleaned_groups

    # Insert current managed hook entries into matching groups (or append new groups).
    for event, add_groups in (addition_data.get("hooks") or {}).items():
        dest_groups = merged_hooks.setdefault(event, [])
        for add_group in add_groups or []:
            key = _group_key(add_group)
            target_group = next((g for g in dest_groups if _group_key(g) == key), None)
            if target_group is None:
                dest_groups.append(copy.deepcopy(add_group))
            else:
                present = {_canonical_entry(e) for e in (target_group.get("hooks") or [])}
                for entry in add_group.get("hooks") or []:
                    if _canonical_entry(entry) not in present:
                        target_group["hooks"].append(copy.deepcopy(entry))
                        present.add(_canonical_entry(entry))

    if merged_hooks:
        base["hooks"] = merged_hooks
    elif "hooks" in base:
        del base["hooks"]
    return base


def verify_hooks(existing_data: Dict[str, Any], expected_data: Dict[str, Any]) -> List[str]:
    validate_hook_config(existing_data, "installed hook config")
    validate_hook_config(expected_data, "expected hook config")
    errors: List[str] = []

    expected_tuples: Set[Tuple[str, str, str]] = set()
    for event, groups in (expected_data.get("hooks") or {}).items():
        for group in groups or []:
            gkey = _group_key(group)
            for entry in group.get("hooks") or []:
                expected_tuples.add((event, gkey, _canonical_entry(entry)))

    actual_managed: Set[Tuple[str, str, str]] = set()
    for event, groups in (existing_data.get("hooks") or {}).items():
        for group in groups or []:
            gkey = _group_key(group)
            for entry in group.get("hooks") or []:
                if _is_managed_entry(entry):
                    actual_managed.add((event, gkey, _canonical_entry(entry)))

    missing = expected_tuples - actual_managed
    unexpected = actual_managed - expected_tuples
    if missing:
        errors.append(f"missing {len(missing)} expected managed hook entry(ies)")
    if unexpected:
        errors.append(f"found {len(unexpected)} stale or unexpected managed hook entry(ies)")
    return errors


# ---------------------------------------------------------------------------
# Symlink Contract Helpers (Installer-Owned, Not Vendored Into Target Repos)
# ---------------------------------------------------------------------------


def preflight_symlinks(target: Path) -> None:
    relink = _relink_mod()
    for rel in INSTALL_DIRECTORIES:
        relink.require_real_directory(relink.within_repo(target, rel))
    agents = relink.within_repo(target, "AGENTS.md")
    link = relink.within_repo(target, "CLAUDE.md")
    if os.path.lexists(agents) and (relink.is_reparse_or_symlink(agents) or not agents.is_file()):
        raise CoreError("AGENTS.md exists but is not a regular non-symlink file")
    if link.is_symlink():
        current = relink.read_target(link)
        if current != "AGENTS.md":
            raise CoreError(f"projection conflict: CLAUDE.md is a symlink to {current!r}, expected 'AGENTS.md'")
    elif os.path.lexists(link):
        if not link.is_file():
            raise CoreError("projection conflict: CLAUDE.md exists but is not a regular file")
        if os.path.lexists(agents) and not relink.is_placeholder(link, "AGENTS.md"):
            raise CoreError(
                "projection conflict: CLAUDE.md exists alongside AGENTS.md; merge it into AGENTS.md first"
            )
    source_root = relink.within_repo(target, ".agents/skills")
    if source_root.is_dir():
        vendor = relink.within_repo(target, ".claude/skills")
        for src in relink.skill_sources(target):
            relink.validate_destination(vendor / src.name, f"../../.agents/skills/{src.name}")


def ensure_claude_md_symlink(
    target: Path, *, skip_doctor: bool = False, replace_existing: bool = False
) -> bool:
    relink = _relink_mod()
    if not skip_doctor:
        relink.doctor(target)
    link = relink.within_repo(target, "CLAUDE.md")
    agents = relink.within_repo(target, "AGENTS.md")
    if _is_symlink_or_reparse(agents) or not agents.is_file():
        raise CoreError("cannot link CLAUDE.md: AGENTS.md does not exist")
    if link.is_symlink():
        current = relink.read_target(link)
        if current == "AGENTS.md" and link.exists():
            return False
        raise CoreError(f"projection conflict: CLAUDE.md points to {current!r}, expected 'AGENTS.md'")
    if os.path.lexists(link):
        if _is_symlink_or_reparse(link) or not link.is_file():
            raise CoreError("projection conflict: CLAUDE.md exists but is not a regular file")
        if not replace_existing and not relink.is_placeholder(link, "AGENTS.md"):
            raise CoreError("projection conflict: CLAUDE.md exists and differs from AGENTS.md")
        action = "replace-link" if replace_existing else "materialize-placeholder"
    else:
        action = "create"
    return relink.create_relative_link(link, agents, "AGENTS.md", action)


def verify_symlinks(target: Path) -> List[str]:
    relink = _relink_mod()
    failures: List[str] = []
    try:
        for rel in INSTALL_DIRECTORIES:
            relink.require_real_directory(relink.within_repo(target, rel))
        relink.doctor(target)
    except relink.ContractError as exc:
        return [str(exc)]

    def check_link(rel_path: str, expected_target: str) -> None:
        link = relink.within_repo(target, rel_path)
        if not link.is_symlink():
            failures.append(f"{rel_path} is not a real symlink")
            return
        actual = relink.read_target(link)
        if actual != expected_target:
            failures.append(f"{rel_path} points to {actual!r}, expected {expected_target!r}")
        if not link.exists():
            failures.append(f"{rel_path} is dangling")
        staged = _run_git(target, "ls-files", "--stage", "--", rel_path)
        if staged.returncode == 0 and staged.stdout.strip():
            mode = staged.stdout.split(None, 1)[0]
            if mode != "120000":
                failures.append(f"tracked {rel_path} has git mode {mode}, expected 120000")

    check_link("CLAUDE.md", "AGENTS.md")
    if (target / ".agents/skills").is_dir():
        try:
            sources = relink.skill_sources(target)
        except relink.ContractError as exc:
            failures.append(str(exc))
            return failures
        names = {src.name for src in sources}
        for src in sources:
            check_link(f".claude/skills/{src.name}", f"../../.agents/skills/{src.name}")
        vendor = target / ".claude/skills"
        if vendor.is_dir():
            for link in vendor.iterdir():
                if link.is_symlink() and relink.managed_skill_target(relink.read_target(link)):
                    if link.name.startswith("_") or link.name not in names:
                        failures.append(f"stale managed skill projection: .claude/skills/{link.name}")
    return failures


# ---------------------------------------------------------------------------
# Hook Python Prerequisite Probe
# ---------------------------------------------------------------------------


def probe_hook_python(executable: str) -> Tuple[bool, str]:
    sentinel = "AGENT_SCAFFOLD_PY_OK"
    try:
        completed = subprocess.run(
            [
                executable,
                "-X",
                "utf8",
                "-c",
                f"import sys; assert sys.version_info >= (3, 8); print('{sentinel}')",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if completed.returncode == 0 and sentinel in completed.stdout:
        return True, executable
    return False, (completed.stderr.strip() or f"exit {completed.returncode}")


def hook_python_check() -> Dict[str, Any]:
    found = shutil.which("python")
    if not found:
        return check_record(
            "prerequisite.hook-python",
            "fail",
            "python",
            "ensure `python` (3.8+) is on PATH for host hooks (e.g. install python-is-python3 on Linux)",
            detail="`python` is not on PATH; Claude Code treats hook exit 127 as non-blocking (fail-open)",
        )
    ok, detail = probe_hook_python(found)
    if not ok:
        return check_record(
            "prerequisite.hook-python",
            "fail",
            found,
            "ensure `python` on PATH resolves to Python 3.8+",
            detail=f"`python` probe failed: {detail}",
        )
    return check_record("prerequisite.hook-python", "pass", found, "", detail="Python 3.8+ available as `python`")


# ---------------------------------------------------------------------------
# Report Builder, Plan, Doctor, Verify
# ---------------------------------------------------------------------------


def check_record(
    check_id: str, status: str, path: str, fix: str, *, detail: Optional[str] = None
) -> Dict[str, Any]:
    if status not in CHECK_STATUSES:
        raise CoreError(f"internal error: invalid check status {status!r}")
    record: Dict[str, Any] = {"id": check_id, "status": status, "path": path, "fix": fix}
    if detail:
        record["detail"] = detail
    return record


def build_report(
    mode: str,
    target: Path,
    settings: Settings,
    checks: List[Dict[str, Any]],
    *,
    apply_mode: Optional[str] = None,
) -> Dict[str, Any]:
    ok = not any(item["status"] in ("fail", "attention") for item in checks)
    return {
        "scope": "harness-assets",
        "project_guidance": "not-assessed",
        "mode": mode,
        "target": str(target),
        "worktree": settings.worktree,
        "conventions": settings.conventions,
        "release": settings.release,
        "apply_mode": apply_mode,
        "ok": ok,
        "checks": checks,
    }


def budget_checks(target: Path) -> List[Dict[str, Any]]:
    paths = _run_git(target, "--no-optional-locks", "ls-files", "-z", "--cached", "--others",
                     "--exclude-standard", "--", "AGENTS.md", ":(glob)**/AGENTS.md")
    if paths.returncode:
        raise CoreError(f"cannot list authority documents: {paths.stderr.strip()}")
    checks = []
    for rel in sorted(set(paths.stdout.split("\0")) - {""}):
        path = _require_safe_ancestors(target, rel)
        if _is_symlink_or_reparse(path) or not path.is_file():
            continue
        text = _read_lf(path)
        limit = 8000 if rel == "AGENTS.md" else 4000
        managed = len(extract_managed_block(text) or "") if rel == "AGENTS.md" else 0
        checks.append(dict(id="authority.characters", path=rel, status="warning" if len(text) > limit else "pass",
                           total=len(text), limit=limit, managed=managed, project=len(text) - managed))
    return checks


def summarize(rep: Dict[str, Any], verbose: bool) -> Dict[str, Any]:
    result = {key: rep[key] for key in ("ok", "mode")}
    issues = [c for c in rep["checks"] if c["status"] in ("attention", "fail")]
    warnings = [c for c in rep["checks"] if c["status"] == "warning"]
    if rep["mode"] == "plan":
        result["action"] = "resolve" if issues else rep["apply_mode"]
    elif rep["mode"] in ("apply", "upgrade"):
        result.update(verified=rep["ok"], scope=rep["scope"], project_guidance=rep["project_guidance"])
    else:
        result["passed"] = sum(c["status"] == "pass" for c in rep["checks"])
    changes = [c for c in rep.get("changes", rep["checks"]) if c["status"] in ("adopt", "create", "refresh", "remove")]
    if changes:
        result["changes"] = {op: sorted({c["path"] for c in changes if c["status"] == op})
                             for op in sorted({c["status"] for c in changes})}
    if issues:
        result["errors"] = issues
    if warnings:
        result["warnings"] = warnings
    if verbose:
        result.update({key: value for key, value in rep.items() if key not in ("changes", "apply_mode")})
    return result


def emit(result: Dict[str, Any], human: bool) -> None:
    if human:
        print("\n".join(f"{k}: {json.dumps(v, ensure_ascii=False, indent=2) if isinstance(v, (dict, list)) else v}"
                        for k, v in result.items()))
    else:
        print(json.dumps(result, separators=(",", ":"), ensure_ascii=False))


def removable_asset(path: Path, rel: str, manifest: Dict[str, Any], skill_root: Path) -> bool:
    digest = manifest["retired_assets"].get(rel)
    if digest:
        return hashlib.sha256(path.read_bytes()).hexdigest() == digest
    entry = next(item for item in manifest["assets"] if item["target"] == rel)
    return path.read_bytes() == (skill_root / entry["source"]).read_bytes()


def _retired_and_deactivated_paths(target: Path, manifest: Dict[str, Any], settings: Settings) -> List[str]:
    candidates = list(manifest.get("retired_assets", [])) + inactive_copy_targets(manifest, settings)
    seen: Set[str] = set()
    existing: List[str] = []
    for rel in candidates:
        if rel in seen:
            continue
        seen.add(rel)
        if os.path.lexists(target / rel):
            existing.append(rel)
    return existing


def _boundary_checks(target: Path) -> List[Dict[str, Any]]:
    relink = _relink_mod()
    checks: List[Dict[str, Any]] = []
    for rel in INSTALL_DIRECTORIES:
        try:
            relink.require_real_directory(relink.within_repo(target, rel))
        except relink.ContractError as exc:
            checks.append(check_record(f"boundary.{rel}", "attention", rel, "replace with a real directory", detail=str(exc)))
    return checks


def _inspect_copy_asset(skill_root: Path, target: Path, item: Dict[str, Any], *, for_verify: bool) -> Dict[str, Any]:
    try:
        dest = _require_safe_ancestors(target, item["target"])
    except CoreError as exc:
        return check_record(item["id"], "fail" if for_verify else "attention", item["target"], "replace symlinked parent directory with a real directory", detail=str(exc))
    src = skill_root / item["source"]
    if os.path.lexists(dest) and (_is_symlink_or_reparse(dest) or not dest.is_file()):
        status = "fail" if for_verify else "attention"
        return check_record(item["id"], status, item["target"], "remove conflicting symlink or directory", detail="target is not a regular file")
    if not dest.exists():
        return check_record(
            item["id"],
            "fail" if for_verify else "create",
            item["target"],
            "run agent-scaffold apply" if for_verify else "",
            detail="missing managed asset" if for_verify else None,
        )
    if dest.read_bytes() != src.read_bytes():
        return check_record(
            item["id"],
            "fail" if for_verify else "refresh",
            item["target"],
            "run agent-scaffold upgrade",
            detail="managed runtime drift requires upgrade",
        )
    if item["executable"] and os.name != "nt" and not os.access(dest, os.X_OK):
        return check_record(item["id"], "fail" if for_verify else "refresh", item["target"], "run agent-scaffold upgrade", detail="missing executable bit")
    return check_record(item["id"], "pass" if for_verify else "present", item["target"], "")


def _inspect_hooks(skill_root: Path, target: Path, settings: Settings, item: Dict[str, Any], *, for_verify: bool) -> Dict[str, Any]:
    try:
        dest = _require_safe_ancestors(target, item["target"])
    except CoreError as exc:
        return check_record(item["id"], "fail" if for_verify else "attention", item["target"], "replace symlinked parent directory with a real directory", detail=str(exc))
    expected = prepare_hooks(load_json(skill_root / item["source"]), settings.worktree)
    if os.path.lexists(dest) and (_is_symlink_or_reparse(dest) or not dest.is_file()):
        return check_record(
            item["id"],
            "fail" if for_verify else "attention",
            item["target"],
            "replace symlinked hook config with a regular JSON file",
            detail=f"{item['target']}: symlinked or non-regular hook configs are unsupported",
        )
    if not dest.exists():
        if not settings.worktree:
            return check_record(item["id"], "pass" if for_verify else "present", item["target"], "")
        return check_record(item["id"], "fail" if for_verify else "create", item["target"], "run agent-scaffold apply")
    try:
        current = load_json(dest, item["target"])
        issues = verify_hooks(current, expected)
    except CoreError as exc:
        return check_record(
            item["id"],
            "fail" if for_verify else "attention",
            item["target"],
            f"repair invalid JSON or hook schema in {item['target']}",
            detail=str(exc),
        )
    if issues:
        return check_record(
            item["id"],
            "fail" if for_verify else "refresh",
            item["target"],
            "run agent-scaffold upgrade",
            detail="; ".join(issues),
        )
    return check_record(item["id"], "pass" if for_verify else "present", item["target"], "")


def build_doctor(target: Path, settings: Settings) -> Dict[str, Any]:
    relink = _relink_mod()
    checks: List[Dict[str, Any]] = []
    try:
        relink.doctor(target)
        val, origin = relink.effective_symlink_config(target)
        detail = f"effective core.symlinks={val or 'unset'}" + (f" ({origin})" if origin else "")
        checks.append(check_record("prerequisite.symlinks", "pass", str(target), "", detail=detail))
    except relink.ContractError as exc:
        checks.append(
            check_record(
                "prerequisite.symlinks",
                "fail",
                str(target),
                "enable real symlinks and core.symlinks=true",
                detail=str(exc),
            )
        )
    if settings.worktree:
        checks.append(hook_python_check())
    return build_report("doctor", target, settings, checks)


def build_plan(
    target: Path,
    settings: Settings,
    manifest: Dict[str, Any],
    *,
    skill_root: Path = SKILL_DIR,
) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = _boundary_checks(target)
    needs_upgrade = False

    # AGENTS.md & CLAUDE.md
    agents = target / "AGENTS.md"
    claude = target / "CLAUDE.md"
    template_path = skill_root / asset_by_id(manifest, "contract.agents")["source"]
    rendered = render_agents_template(template_path, settings)

    if os.path.lexists(agents) and (_is_symlink_or_reparse(agents) or not agents.is_file()):
        checks.append(check_record("contract.agents", "attention", "AGENTS.md", "replace AGENTS.md with a regular file"))
    elif not agents.exists():
        if claude.is_file() and not _is_symlink_or_reparse(claude):
            try:
                extract_managed_block(_read_lf(claude))
            except CoreError as exc:
                checks.append(check_record("contract.agents", "attention", "CLAUDE.md", "repair malformed markers or invalid UTF-8 in CLAUDE.md", detail=str(exc)))
            else:
                checks.append(check_record("contract.agents", "adopt", "AGENTS.md", "", detail="adopt prose from CLAUDE.md into AGENTS.md"))
        else:
            checks.append(check_record("contract.agents", "create", "AGENTS.md", ""))
    else:
        try:
            existing_text = _read_lf(agents)
            current_block = extract_managed_block(existing_text)
        except CoreError as exc:
            checks.append(check_record("contract.agents", "attention", "AGENTS.md", "fix malformed agent-scaffold markers", detail=str(exc)))
        else:
            if current_block == rendered:
                checks.append(check_record("contract.agents", "present", "AGENTS.md", ""))
            else:
                checks.append(check_record("contract.agents", "refresh", "AGENTS.md", "run agent-scaffold upgrade"))
                if current_block is not None:
                    needs_upgrade = True

    if claude.is_symlink():
        relink = _relink_mod()
        cur = relink.read_target(claude)
        if cur == "AGENTS.md":
            checks.append(check_record("projection.claude-md", "present", "CLAUDE.md", ""))
        else:
            checks.append(check_record("projection.claude-md", "attention", "CLAUDE.md", "point CLAUDE.md symlink to AGENTS.md", detail=f"projection conflict: points to {cur!r}"))
    elif os.path.lexists(claude):
        relink = _relink_mod()
        if _is_symlink_or_reparse(claude) or not claude.is_file():
            checks.append(check_record("projection.claude-md", "attention", "CLAUDE.md", "remove non-file CLAUDE.md"))
        elif not os.path.lexists(agents):
            checks.append(check_record("projection.claude-md", "adopt", "CLAUDE.md", "", detail="adopt prose from CLAUDE.md and link CLAUDE.md -> AGENTS.md"))
        elif relink.is_placeholder(claude, "AGENTS.md"):
            checks.append(check_record("projection.claude-md", "refresh", "CLAUDE.md", "", detail="materialize symlink placeholder"))
        else:
            checks.append(check_record("projection.claude-md", "attention", "CLAUDE.md", "merge CLAUDE.md into AGENTS.md first", detail="projection conflict: CLAUDE.md exists alongside AGENTS.md"))
    else:
        checks.append(check_record("projection.claude-md", "create", "CLAUDE.md", ""))

    # EOL block
    eol_asset = asset_by_id(manifest, "contract.line-endings")
    eol_path = target / eol_asset["target"]
    try:
        eol_expected = line_endings_candidate(eol_path, skill_root / eol_asset["source"], seed=new_project(target))
    except CoreError as exc:
        checks.append(check_record(eol_asset["id"], "attention", eol_asset["target"], "repair .gitattributes EOL markers", detail=str(exc)))
    else:
        if not os.path.lexists(eol_path):
            checks.append(check_record(eol_asset["id"], "create", eol_asset["target"], ""))
        elif eol_path.read_bytes() == eol_expected:
            checks.append(check_record(eol_asset["id"], "present", eol_asset["target"], ""))
        else:
            checks.append(check_record(eol_asset["id"], "refresh", eol_asset["target"], ""))

    # Active copy & seed assets
    for item in active_assets(manifest, settings, strategies=("copy", "seed")):
        if item["strategy"] == "copy":
            rec = _inspect_copy_asset(skill_root, target, item, for_verify=False)
            if rec["status"] == "refresh":
                needs_upgrade = True
            checks.append(rec)
        else:
            if item["id"] == "seed.editorconfig" and not new_project(target):
                continue
            dest = target / item["target"]
            if os.path.lexists(dest) and (_is_symlink_or_reparse(dest) or not dest.is_file()):
                checks.append(check_record(item["id"], "attention", item["target"], "resolve a conflicting seed path"))
            else:
                checks.append(check_record(item["id"], "present" if dest.exists() else "create", item["target"], ""))

    # Retired & deactivated assets
    for rel in _retired_and_deactivated_paths(target, manifest, settings):
        try:
            full = _require_safe_ancestors(target, rel)
        except CoreError as exc:
            checks.append(check_record(f"retired.{rel}", "attention", rel, "replace symlinked parent directory manually", detail=str(exc)))
            continue
        if _is_symlink_or_reparse(full) or not full.is_file():
            checks.append(check_record(f"retired.{rel}", "attention", rel, "remove non-regular or symlinked retired path manually", detail="refusing to delete symlink or non-regular path"))
        elif not removable_asset(full, rel, manifest, skill_root):
            checks.append(check_record(f"retired.{rel}", "attention", rel, "preserve custom content and resolve the conflict"))
        else:
            needs_upgrade = True
            checks.append(check_record(f"retired.{rel}", "remove", rel, "run agent-scaffold upgrade", detail="retired or deactivated scaffold asset"))

    # Hooks
    for item in active_assets(manifest, settings, strategies=("merge-json",)):
        rec = _inspect_hooks(skill_root, target, settings, item, for_verify=False)
        if rec["status"] == "refresh" and (target / item["target"]).exists():
            needs_upgrade = True
        checks.append(rec)

    # Line invariants
    for inv in active_line_invariants(manifest, settings):
        try:
            missing = missing_required_lines(target / inv["target"], inv["lines"])
        except CoreError as exc:
            checks.append(check_record(inv["id"], "attention", inv["target"], f"replace non-regular {inv['target']} with a regular file", detail=str(exc)))
        else:
            checks.append(
                check_record(
                    inv["id"],
                    "create" if missing else "present",
                    inv["target"],
                    "",
                    detail=f"missing {len(missing)} line(s)" if missing else None,
                )
            )
    # Symlink & subagent preflight
    try:
        preflight_symlinks(target)
    except (CoreError, _relink_mod().ContractError) as exc:
        checks.append(check_record("preflight.symlinks", "attention", str(target), "resolve projection conflict", detail=str(exc)))
    gen = _subagent_mod()
    try:
        wanted, stale, _ = gen.plan_projections(target, gen.load_subagents(target))
        if stale or any(not x["path"].is_file() or x["path"].read_bytes() != x["content"].encode("utf-8") for x in wanted):
            checks.append(check_record("projection.subagents", "refresh", ".agents/subagents", "regenerate shared agents"))
    except SystemExit as exc:
        checks.append(check_record("preflight.subagents", "attention", ".agents/subagents", "resolve subagent conflict", detail=str(exc)))
    try:
        if (target / ".agents/skills").is_dir() and _relink_mod().check_skills(target):
            checks.append(check_record("projection.skills", "refresh", ".claude/skills", "relink project skills"))
    except _relink_mod().ContractError as exc:
        checks.append(check_record("projection.skills", "attention", ".claude/skills", "resolve skill conflict", detail=str(exc)))
    if settings.worktree:
        checks.append(hook_python_check())
    action = "upgrade" if needs_upgrade else "apply"
    if all(c["status"] in ("pass", "present") for c in checks):
        action = "none"
    return build_report("plan", target, settings, checks, apply_mode=action)


def build_verify(
    target: Path,
    settings: Settings,
    manifest: Dict[str, Any],
    *,
    skill_root: Path = SKILL_DIR,
    pending_links: Sequence[str] = (),
) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []
    for item in _boundary_checks(target):
        item["status"] = "fail"
        checks.append(item)

    if settings.worktree:
        checks.append(hook_python_check())

    # AGENTS.md
    template_path = skill_root / asset_by_id(manifest, "contract.agents")["source"]
    try:
        ok_agents = managed_block_matches(target / "AGENTS.md", template_path, settings)
        checks.append(
            check_record(
                "contract.agents",
                "pass" if ok_agents else "fail",
                "AGENTS.md",
                "" if ok_agents else "run agent-scaffold upgrade",
                detail=None if ok_agents else "managed block missing or drifted",
            )
        )
    except CoreError as exc:
        checks.append(check_record("contract.agents", "fail", "AGENTS.md", "repair malformed markers", detail=str(exc)))

    # A project may customize the maintenance page. Its resident route must still work.
    maintenance = asset_by_id(manifest, "seed.harness-readme")["target"]
    page = target / maintenance
    ready = page.is_file() and not _is_symlink_or_reparse(page)
    checks.append(check_record("seed.harness-readme", "pass" if ready else "fail", maintenance,
                               "" if ready else "restore the project maintenance entry or run upgrade"))

    # Active copy assets
    active_copy = active_assets(manifest, settings, strategies=("copy",))
    for item in active_copy:
        checks.append(_inspect_copy_asset(skill_root, target, item, for_verify=True))

    # No lingering retired / deactivated assets
    for rel in _retired_and_deactivated_paths(target, manifest, settings):
        checks.append(
            check_record(
                f"retired.{rel}",
                "fail",
                rel,
                "run agent-scaffold upgrade",
                detail="retired or deactivated scaffold asset still present",
            )
        )

    # Hooks
    for item in active_assets(manifest, settings, strategies=("merge-json",)):
        checks.append(_inspect_hooks(skill_root, target, settings, item, for_verify=True))

    # EOL block & line invariants
    eol_asset = asset_by_id(manifest, "contract.line-endings")
    eol_path = target / eol_asset["target"]
    try:
        eol_ok = eol_path.is_file() and eol_path.read_bytes() == line_endings_candidate(
            eol_path, skill_root / eol_asset["source"], seed=False
        )
        checks.append(
            check_record(
                eol_asset["id"],
                "pass" if eol_ok else "fail",
                eol_asset["target"],
                "" if eol_ok else "run agent-scaffold upgrade",
            )
        )
    except CoreError as exc:
        checks.append(check_record(eol_asset["id"], "fail", eol_asset["target"], "repair .gitattributes", detail=str(exc)))

    for inv in active_line_invariants(manifest, settings):
        try:
            missing = missing_required_lines(target / inv["target"], inv["lines"])
        except CoreError as exc:
            checks.append(check_record(inv["id"], "fail", inv["target"], f"replace non-regular {inv['target']} with a regular file", detail=str(exc)))
        else:
            checks.append(
                check_record(
                    inv["id"],
                    "fail" if missing else "pass",
                    inv["target"],
                    "run agent-scaffold upgrade" if missing else "",
                    detail=f"missing: {', '.join(missing)}" if missing else None,
                )
            )

    checks.extend(line_endings_checks(target, [item["target"] for item in active_copy]))

    # Real symlinks
    sym_failures = verify_symlinks(target)
    for link in pending_links:
        pending = [f for f in sym_failures if f.startswith(f"tracked {link} has git mode ")]
        if pending:
            checks.append(dict(id="projection.index", status="warning", path=link,
                               detail="Stage the new symlink with the source before independent verification."))
            sym_failures = [f for f in sym_failures if f not in pending]
    if sym_failures:
        checks.append(
            check_record(
                "projection.symlinks",
                "fail",
                "CLAUDE.md",
                "run python .agents/tools/relink-skills.py or agent-scaffold upgrade",
                detail="; ".join(sym_failures),
            )
        )
    else:
        checks.append(check_record("projection.symlinks", "pass", "CLAUDE.md", ""))

    # Subagent projection drift
    try:
        rc = _subagent_mod().run(target, check=True, quiet=True)
        checks.append(
            check_record(
                "projection.subagents",
                "pass" if rc == 0 else "fail",
                ".agents/subagents",
                "" if rc == 0 else "run python .agents/tools/generate-subagents.py",
            )
        )
    except SystemExit as exc:
        checks.append(
            check_record(
                "projection.subagents",
                "fail",
                ".agents/subagents",
                "fix subagent source or projection error",
                detail=str(exc),
            )
        )

    try:
        checks.extend(budget_checks(target))
    except CoreError as exc:
        checks.append(check_record("authority.characters", "fail", "AGENTS.md", "check authority documents", detail=str(exc)))
    return build_report("verify", target, settings, checks)


# ---------------------------------------------------------------------------
# Apply and upgrade
# ---------------------------------------------------------------------------


def apply_harness(
    target: Path,
    settings: Settings,
    manifest: Dict[str, Any],
    mode: str,
    *,
    skill_root: Path = SKILL_DIR,
) -> Dict[str, Any]:
    if mode not in ("apply", "upgrade"):
        raise CoreError(f"unsupported mutating mode: {mode}")

    # Preflight before any write.
    plan = build_plan(target, settings, manifest, skill_root=skill_root)
    attentions = [c for c in plan["checks"] if c["status"] in ("fail", "attention")]
    if attentions:
        summary = "; ".join(f"{c['path']}: {c.get('detail') or c['fix']}" for c in attentions)
        raise CoreError(f"preflight failed — {summary}")

    if mode == "apply" and plan["apply_mode"] == "upgrade":
        first = next(c["path"] for c in plan["checks"] if c["status"] in ("refresh", "remove"))
        raise CoreError(f"{first}: managed harness drift requires upgrade")

    relink = _relink_mod()
    try:
        relink.doctor(target)
    except relink.ContractError as exc:
        raise CoreError(str(exc)) from exc

    seed_project = new_project(target)
    # Compute and write AGENTS.md atomically BEFORE touching CLAUDE.md (non-destructive adoption).
    agents = target / "AGENTS.md"
    claude = target / "CLAUDE.md"
    adopted_from_claude = (
        not os.path.lexists(agents) and claude.is_file() and not _is_symlink_or_reparse(claude)
    )
    template_path = skill_root / asset_by_id(manifest, "contract.agents")["source"]
    rendered_block = render_agents_template(template_path, settings)

    if adopted_from_claude:
        existing_agents, agents_bom, agents_nl = _read_text_with_style(claude)
    elif agents.is_file() and not _is_symlink_or_reparse(agents):
        existing_agents, agents_bom, agents_nl = _read_text_with_style(agents)
    else:
        existing_agents, agents_bom, agents_nl = None, False, "\n"

    current_block = extract_managed_block(existing_agents) if existing_agents is not None else None
    if existing_agents is None or adopted_from_claude or current_block != rendered_block:
        updated_agents = splice_agents_block(existing_agents, rendered_block)
        updated_bytes = _encode_with_style(updated_agents, agents_bom, agents_nl)
        if not agents.is_file() or agents.read_bytes() != updated_bytes:
            atomic_write_bytes(agents, updated_bytes)
    ensure_claude_md_symlink(target, skip_doctor=True, replace_existing=adopted_from_claude)

    # Install / refresh active copy & seed assets (preserving mtime on unchanged files).
    for item in active_assets(manifest, settings, strategies=("copy", "seed")):
        src = skill_root / item["source"]
        dest = _require_safe_ancestors(target, item["target"])
        if item["strategy"] == "seed":
            if item["id"] == "seed.editorconfig" and not seed_project:
                continue
            if not os.path.lexists(dest):
                atomic_replace_file(src, dest, executable=False)
        else:
            atomic_replace_file(src, dest, executable=item["executable"])

    # On upgrade: remove retired and deactivated managed assets + prune empty dirs.
    if mode == "upgrade":
        for rel in _retired_and_deactivated_paths(target, manifest, settings):
            full = _require_safe_ancestors(target, rel)
            if _is_symlink_or_reparse(full) or not full.is_file():
                raise CoreError(f"refusing to delete symlink or non-regular retired path: {rel}")
            if not removable_asset(full, rel, manifest, skill_root):
                raise CoreError(f"retired file modified: {rel}")
            full.unlink()
        for rel_dir in PRUNABLE_DIRS:
            d = target / rel_dir
            if d.is_dir() and not _is_symlink_or_reparse(d):
                try:
                    d.rmdir()
                except OSError:
                    pass

    # Ensure source directories & .gitkeep seeds.
    for keep_rel in (".agents/skills/.gitkeep", ".agents/subagents/.gitkeep"):
        keep = _require_safe_ancestors(target, keep_rel)
        keep.parent.mkdir(parents=True, exist_ok=True)
        if not os.path.lexists(keep):
            atomic_write_bytes(keep, b"")

    # Reconcile .gitattributes (EOL block + line invariants) in ONE atomic write.
    eol_asset = asset_by_id(manifest, "contract.line-endings")
    gitattr_path = target / eol_asset["target"]
    eol_bytes = line_endings_candidate(gitattr_path, skill_root / eol_asset["source"], seed=seed_project)
    ga_bom = eol_bytes.startswith(b"\xef\xbb\xbf")
    ga_decoded = (eol_bytes[3:] if ga_bom else eol_bytes).decode("utf-8")
    ga_nl = "\r\n" if ("\r\n" in ga_decoded and ga_decoded.count("\r\n") == ga_decoded.count("\n")) else "\n"
    ga_lf = ga_decoded.replace("\r\n", "\n").replace("\r", "\n")
    gitattr_req = [
        line
        for inv in active_line_invariants(manifest, settings)
        if inv["target"] == ".gitattributes"
        for line in inv["lines"]
    ]
    gitattr_final = _encode_with_style(
        reconcile_lines(ga_lf, gitattr_req), ga_bom, ga_nl
    )
    if not gitattr_path.is_file() or gitattr_path.read_bytes() != gitattr_final:
        atomic_write_bytes(gitattr_path, gitattr_final)

    # Reconcile .gitignore in ONE atomic write.
    gitignore_path = target / ".gitignore"
    if os.path.lexists(gitignore_path) and (_is_symlink_or_reparse(gitignore_path) or not gitignore_path.is_file()):
        raise CoreError(".gitignore: expected a regular non-symlink file")
    gitignore_req = [
        line
        for inv in active_line_invariants(manifest, settings)
        if inv["target"] == ".gitignore"
        for line in inv["lines"]
    ]
    if gitignore_path.is_file():
        existing_gi, gi_bom, gi_nl = _read_text_with_style(gitignore_path)
    else:
        existing_gi, gi_bom, gi_nl = None, False, "\n"
    gitignore_final = _encode_with_style(
        reconcile_lines(existing_gi, gitignore_req), gi_bom, gi_nl
    )
    if not gitignore_path.is_file() or gitignore_path.read_bytes() != gitignore_final:
        atomic_write_bytes(gitignore_path, gitignore_final)

    # Reconcile host hooks in memory (no-op preserves mtime).
    for item in active_assets(manifest, settings, strategies=("merge-json",)):
        dest = _require_safe_ancestors(target, item["target"])
        addition = prepare_hooks(load_json(skill_root / item["source"]), settings.worktree)
        existing_cfg = load_json(dest, item["target"]) if dest.is_file() else None
        merged = merge_hooks(existing_cfg, addition)
        if merged == (existing_cfg or {}):
            continue
        payload = json_text(merged).encode("utf-8")
        if not dest.is_file() or dest.read_bytes() != payload:
            atomic_write_bytes(dest, payload)

    relink.sync_skills(target, skip_doctor=True)
    _subagent_mod().run(target, quiet=True)
    return plan


USAGE = """Usage: python harness-core.py <mode> [options]

  apply    Install and verify the harness
  upgrade  Refresh managed assets and verify
  plan     Preview pending changes
  verify   Check assets and report authority document size warnings
  doctor   Probe symlinks and hook prerequisites

  --repo PATH                     Target checkout (default: current)
  --worktree / --no-worktree      Worktree tool and guard (default on)
  --conventions / --no-conventions  Guides and quality rules (default on)
  --release / --no-release        Release tools (default off)
  --verbose                       Include individual checks
  --human                         Render for a terminal (default JSON)
"""


def _resolve_repo_root(explicit_repo: Optional[str]) -> Path:
    cwd = Path(explicit_repo).resolve() if explicit_repo else Path.cwd()
    cp = _run_git(cwd, "rev-parse", "--show-toplevel")
    if cp.returncode != 0 or not cp.stdout.strip():
        raise CoreError("not inside a git repository — run from within the target project")
    return Path(cp.stdout.strip()).resolve()


def _parse_public_cli(argv: Sequence[str]) -> Dict[str, Any]:
    if not argv:
        raise CoreError("missing mode (apply|upgrade|plan|verify|doctor)")
    if argv[0] in ("-h", "--help"):
        if len(argv) != 1:
            raise CoreError("-h/--help cannot be combined with other arguments")
        return {"help": True}
    mode = argv[0]
    if mode not in ("apply", "upgrade", "plan", "verify", "doctor"):
        raise CoreError(f"unknown mode: {mode} (apply|upgrade|plan|verify|doctor)")
    rest = list(argv[1:])
    if rest in (["-h"], ["--help"]):
        return {"help": True}

    parsed: Dict[str, Any] = {"mode": mode, "help": False, "repo": None, "human": False, "verbose": False}
    flags = {prefix + feature: (feature, prefix == "--") for prefix in ("--", "--no-") for feature in FEATURES}
    args = iter(rest)
    for arg in args:
        if arg in flags:
            key, value = flags[arg]
            if key in parsed:
                raise CoreError(f"choose one setting for {key}")
            parsed[key] = value
        elif arg == "--repo" or arg.startswith("--repo="):
            value = next(args, "") if arg == "--repo" else arg.split("=", 1)[1]
            if not value or value.startswith("--") or parsed["repo"] is not None:
                raise CoreError("--repo requires one path")
            parsed["repo"] = value
        elif arg in ("--human", "--verbose"):
            parsed[arg[2:]] = True
        else:
            raise CoreError(f"unknown flag: {arg}")
    return parsed


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass
    raw = list(sys.argv[1:] if argv is None else argv)
    try:
        # Minimal internal manifest query for repo static gates.
        if raw[:2] == ["assets", "validate"]:
            load_manifest(DEFAULT_MANIFEST)
            print("OK: manifest valid")
            return 0
        if raw[:2] == ["assets", "list"]:
            manifest = load_manifest(DEFAULT_MANIFEST)
            if "--target" in raw:
                t_path = Path(raw[raw.index("--target") + 1]).resolve()
                s = resolve_settings(t_path)
            else:
                s = Settings(True, True, True)
            for item in active_assets(manifest, s, strategies=("copy",)):
                print(
                    f"{item['id']}\t{item['source']}\t{item['target']}\t"
                    f"{item['strategy']}\t{1 if item['executable'] else 0}"
                )
            return 0

        parsed = _parse_public_cli(raw)
        if parsed["help"]:
            print(USAGE.strip())
            return 0
        manifest = load_manifest(DEFAULT_MANIFEST)
        target = _resolve_repo_root(parsed["repo"])
        mode = parsed["mode"]

        settings = resolve_settings(target, **{key: parsed[key] for key in FEATURES if key in parsed})
        if mode == "doctor":
            rep = build_doctor(target, settings)
        elif mode == "plan":
            rep = build_plan(target, settings, manifest)
        elif mode == "verify":
            rep = build_verify(target, settings, manifest)
        else:
            plan = apply_harness(target, settings, manifest, mode)
            converted = [c["path"] for c in plan["checks"]
                         if c["id"] == "projection.claude-md" and c["status"] in ("adopt", "refresh")]
            rep = build_verify(target, settings, manifest, pending_links=converted)
            rep.update(mode=mode, changes=plan["checks"])
        emit(summarize(rep, parsed["verbose"]), parsed["human"])
        return 0 if rep["ok"] else 1
    except (CoreError, OSError, UnicodeError, _relink_mod().ContractError) as exc:
        emit({"ok": False, "mode": raw[0] if raw else "usage", "error": str(exc)}, "--human" in raw)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
