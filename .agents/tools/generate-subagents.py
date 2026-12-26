#!/usr/bin/env python
"""Project `.agents/subagents/<name>/` into Claude Code and Codex agent files.

Usage:
  python .agents/tools/generate-subagents.py          # write projections
  python .agents/tools/generate-subagents.py --check  # exit 1 on drift (CI)

Source per subagent: `.agents/subagents/<name>/{metadata.json, instructions.md}`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set


DO_NOT_EDIT = (
    "Generated from .agents/subagents/{name}; do not edit by hand. "
    "Run: python .agents/tools/generate-subagents.py"
)
DUAL_HOST_NAME = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$")
HOST_FIELD_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{n}" for n in range(1, 10)}
    | {f"lpt{n}" for n in range(1, 10)}
)
YAML_KEYWORD_KEYS = frozenset({"y", "n", "yes", "no", "on", "off", "true", "false", "null"})
NICKNAME_CANDIDATE = re.compile(r"^[A-Za-z0-9 _-]+$")
SOURCE_FIELDS = frozenset({"name", "description", "claude", "codex"})
CLAUDE_RESERVED = frozenset({"name", "description"})
CODEX_RESERVED = frozenset({"name", "description", "developer_instructions"})
CLAUDE_CSV_LIST_FIELDS = frozenset({"tools", "disallowedTools"})
CLAUDE_STRING_FIELDS = frozenset({"model"})
CODEX_STRING_FIELDS = frozenset({"model", "model_reasoning_effort", "sandbox_mode"})
SOURCE_SUPPORT_FILES = frozenset({".gitkeep", "README.md"})
TOML_INT_MIN = -(2**63)
TOML_INT_MAX = 2**63 - 1


def is_reparse_or_symlink(path: Path) -> bool:
    try:
        entry = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(entry.st_mode) or bool(getattr(entry, "st_file_attributes", 0) & 0x400)


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except (OSError, UnicodeError) as exc:
        raise SystemExit(f"{path}: cannot read valid UTF-8 text: {exc}")


def _no_duplicate_keys(pairs: Sequence[tuple]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate JSON key '{key}'")
        out[key] = value
    return out


def write_text(path: Path, content: str) -> None:
    mode = stat.S_IMODE(os.stat(path).st_mode) if path.is_file() else 0o644
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.agent-scaffold-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass


def rel(root: Path, path: Path) -> str:
    return os.path.relpath(str(path), str(root)).replace(os.sep, "/")


def is_generated_projection(path: Path, text: str) -> bool:
    name = path.stem
    marker = DO_NOT_EDIT.format(name=name)
    if path.suffix == ".toml":
        return text.startswith(f"# {marker}\n")
    if path.suffix == ".md":
        return (
            re.match(rf"\A---\n[\s\S]*?\n---\n\n<!-- {re.escape(marker)} -->\n", text)
            is not None
        )
    return False


def has_invalid_unicode(value: str) -> bool:
    try:
        value.encode("utf-8")
        return False
    except UnicodeEncodeError:
        return True


def has_forbidden_toml_raw(value: str, *, multiline: bool = False) -> bool:
    allowed = "\t\n\r" if multiline else "\t"
    return any((ord(ch) < 0x20 and ch not in allowed) or ord(ch) == 0x7F for ch in value)


def jstr(value: str) -> str:
    if not isinstance(value, str) or has_invalid_unicode(value):
        raise SystemExit("cannot render a non-string or invalid Unicode value")
    encoded = json.dumps(value, ensure_ascii=False)
    return "".join(
        f"\\u{ord(ch):04x}" if 0x7F <= ord(ch) <= 0x9F or ord(ch) in (0xFFFE, 0xFFFF) else ch
        for ch in encoded
    )


def validate_agent_name(name: Any, where: str) -> None:
    if not isinstance(name, str) or not DUAL_HOST_NAME.fullmatch(name):
        raise SystemExit(
            f"{where}: agent name '{name}' is not dual-host compatible; "
            "use lowercase letters/digits separated by hyphens"
        )
    if name in WINDOWS_RESERVED:
        raise SystemExit(f"{where}: agent name '{name}' is reserved on Windows")


def validate_nonempty_str(name: str, value: Any, label: str) -> None:
    if not isinstance(value, str) or not value.strip() or has_invalid_unicode(value):
        raise SystemExit(f"subagent '{name}': {label} must be a non-empty valid UTF-8 string")


def validate_str_list(name: str, value: Any, label: str, *, forbid_comma: bool = False) -> None:
    if not isinstance(value, list) or not value:
        raise SystemExit(f"subagent '{name}': {label} must be a non-empty list of strings")
    for item in value:
        validate_nonempty_str(name, item, label)
        if forbid_comma and (item != item.strip() or "," in item):
            raise SystemExit(
                f"subagent '{name}': {label} entries must not contain commas or surrounding whitespace"
            )


def validate_host_value(name: str, host_key: str, key: str, value: Any, label: str) -> None:
    if host_key == "claude" and key in CLAUDE_CSV_LIST_FIELDS:
        validate_str_list(name, value, label, forbid_comma=True)
        return
    if host_key == "claude" and key in CLAUDE_STRING_FIELDS:
        validate_nonempty_str(name, value, label)
        return
    if host_key == "codex" and key in CODEX_STRING_FIELDS:
        validate_nonempty_str(name, value, label)
        return
    if isinstance(value, bool):
        return
    if isinstance(value, int):
        if value < TOML_INT_MIN or value > TOML_INT_MAX:
            raise SystemExit(f"subagent '{name}': {label} must fit in a signed 64-bit integer")
        return
    if isinstance(value, str):
        validate_nonempty_str(name, value, label)
        return
    if isinstance(value, list):
        validate_str_list(name, value, label)
        return
    raise SystemExit(
        f"subagent '{name}': {label} must be a string, bool, int, or list of strings"
    )


def validate_source(name: str, meta: Any, instructions: Any) -> str:
    if not isinstance(meta, dict):
        raise SystemExit(f"subagent '{name}': metadata.json must contain an object")
    extra_top = sorted(set(meta) - SOURCE_FIELDS)
    if extra_top:
        raise SystemExit(f"subagent '{name}': metadata.json has unsupported field '{extra_top[0]}'")
    validate_agent_name(name, f"subagent '{name}'")
    if meta.get("name") != name:
        raise SystemExit(f"subagent '{name}': metadata.name='{meta.get('name')}' must match directory name")
    validate_nonempty_str(name, meta.get("description"), "metadata.description")
    if not isinstance(instructions, str) or has_invalid_unicode(instructions):
        raise SystemExit(f"subagent '{name}': instructions.md must contain valid UTF-8 text")

    for host_key, reserved in (("claude", CLAUDE_RESERVED), ("codex", CODEX_RESERVED)):
        if host_key not in meta:
            continue
        section = meta[host_key]
        if not isinstance(section, dict):
            raise SystemExit(f"subagent '{name}': metadata.{host_key} must be an object")
        for key, value in section.items():
            if not isinstance(key, str) or not HOST_FIELD_KEY.fullmatch(key) or key in reserved:
                raise SystemExit(f"subagent '{name}': metadata.{host_key} has invalid field '{key}'")
            if host_key == "codex" and key == "nickname_candidates":
                validate_str_list(name, value, "metadata.codex.nickname_candidates")
                if len(set(value)) != len(value):
                    raise SystemExit(f"subagent '{name}': nickname_candidates must contain unique names")
                if any(NICKNAME_CANDIDATE.fullmatch(item) is None for item in value):
                    raise SystemExit(
                        f"subagent '{name}': nickname_candidates use only ASCII letters, digits, spaces, hyphens, and underscores"
                    )
            else:
                validate_host_value(name, host_key, key, value, f"metadata.{host_key}.{key}")

    return instructions if instructions.endswith("\n") else instructions + "\n"


def render_scalar(value: Any, *, key: str = "", csv_lists: bool = False) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return jstr(value)
    if isinstance(value, list):
        if csv_lists and key in CLAUDE_CSV_LIST_FIELDS:
            return jstr(", ".join(value))
        return "[" + ", ".join(jstr(item) for item in value) + "]"
    raise SystemExit(f"unsupported value for '{key}'")


def render_claude(sa: Dict[str, Any]) -> str:
    name, meta, instructions = sa["name"], sa["meta"], sa["instructions"]
    claude: Dict[str, Any] = meta.get("claude") or {}
    fm = [f"name: {jstr(name)}", f"description: {jstr(meta['description'])}"]
    ordered_keys = [k for k in ("tools", "model") if k in claude] + sorted(
        k for k in claude if k not in ("tools", "model")
    )
    for key in ordered_keys:
        key_out = jstr(key) if key.lower() in YAML_KEYWORD_KEYS else key
        fm.append(f"{key_out}: {render_scalar(claude[key], key=key, csv_lists=True)}")
    banner = DO_NOT_EDIT.format(name=name)
    return "---\n" + "\n".join(fm) + f"\n---\n\n<!-- {banner} -->\n\n{instructions}"


def toml_multiline(value: str) -> str:
    if "'''" in value:
        raise SystemExit("instructions cannot contain ''' (TOML multiline literal delimiter)")
    if has_forbidden_toml_raw(value, multiline=True):
        raise SystemExit("instructions contain a character forbidden by TOML multiline literal strings")
    return f"'''\n{value}'''"


def render_codex(sa: Dict[str, Any]) -> str:
    name, meta, instructions = sa["name"], sa["meta"], sa["instructions"]
    codex: Dict[str, Any] = meta.get("codex") or {}
    lines = [
        f"# {DO_NOT_EDIT.format(name=name)}",
        f"name = {jstr(name)}",
        f"description = {jstr(meta['description'])}",
    ]
    preferred = ("model", "model_reasoning_effort", "sandbox_mode", "nickname_candidates")
    ordered_keys = [k for k in preferred if k in codex] + sorted(k for k in codex if k not in preferred)
    for key in ordered_keys:
        lines.append(f"{key} = {render_scalar(codex[key], key=key)}")
    lines.append(f"developer_instructions = {toml_multiline(instructions)}")
    return "\n".join(lines) + "\n"


def preflight_directory(root: Path, path: Path) -> None:
    root_abs = Path(os.path.abspath(str(root)))
    current = Path(os.path.abspath(str(path)))
    try:
        current.relative_to(root_abs)
    except ValueError:
        raise SystemExit(f"managed path escapes the repository: {path}")
    while current != root_abs:
        if os.path.lexists(current):
            if is_reparse_or_symlink(current):
                raise SystemExit(f"{rel(root_abs, current)}: managed directory must not be a symlink")
            if not current.is_dir():
                raise SystemExit(f"{rel(root_abs, current)}: expected a directory")
        if current.parent == current:
            break
        current = current.parent


def load_subagents(root: Path) -> List[Dict[str, Any]]:
    source_dir = root / ".agents" / "subagents"
    preflight_directory(root, source_dir)
    if not source_dir.is_dir():
        return []
    items: List[Dict[str, Any]] = []
    seen: Dict[str, str] = {}
    for entry in sorted(source_dir.iterdir(), key=lambda p: p.name):
        name = entry.name
        if name in SOURCE_SUPPORT_FILES:
            if not entry.is_file() or is_reparse_or_symlink(entry):
                raise SystemExit(f"{rel(root, entry)}: expected a regular file")
            continue
        if name.startswith("_"):
            continue
        if is_reparse_or_symlink(entry):
            raise SystemExit(f"{rel(root, entry)}: managed source directory must not be a symlink")
        if not entry.is_dir():
            raise SystemExit(f"{rel(root, entry)}: expected a directory")
        folded = name.casefold()
        if folded in seen:
            raise SystemExit(f"subagent names '{seen[folded]}' and '{name}' collide on case-insensitive filesystems")
        seen[folded] = name
        meta_path, instr_path = entry / "metadata.json", entry / "instructions.md"
        for src in (meta_path, instr_path):
            if not src.exists():
                raise SystemExit(f"subagent '{name}' is missing metadata.json or instructions.md")
            if is_reparse_or_symlink(src) or not src.is_file():
                raise SystemExit(f"{rel(root, src)}: expected a regular non-symlink file")
        try:
            meta = json.loads(read_text(meta_path), object_pairs_hook=_no_duplicate_keys)
        except ValueError as exc:
            raise SystemExit(f"subagent '{name}': metadata.json is not valid JSON: {exc}")
        instructions = validate_source(name, meta, read_text(instr_path))
        items.append({"name": name, "meta": meta, "instructions": instructions})
    return items


def host_agent_paths(root: Path, directory: Path, extension: str) -> List[Path]:
    preflight_directory(root, directory)
    if not directory.is_dir():
        return []
    found: List[Path] = []
    for entry in sorted(directory.iterdir(), key=lambda p: p.name):
        if entry.name.lower().endswith(extension) and not entry.name.endswith(extension):
            raise SystemExit(f"{rel(root, entry)}: host agent extension must be lowercase {extension}")
        if entry.name.endswith(extension):
            validate_agent_name(entry.name[: -len(extension)], f"{rel(root, entry)} filename")
            if is_reparse_or_symlink(entry):
                raise SystemExit(f"{rel(root, entry)}: managed projection must not be a symlink")
            if not entry.is_file():
                raise SystemExit(f"{rel(root, entry)}: expected a regular file")
            found.append(entry)
    return found


def plan_projections(
    root: Path,
    subagents: Sequence[Dict[str, Any]],
    *,
    adopted_paths: Optional[Set[Path]] = None,
    check_conflicts: bool = True,
) -> tuple:
    claude_dir = root / ".claude" / "agents"
    codex_dir = root / ".codex" / "agents"
    wanted: List[Dict[str, Any]] = []
    expected_paths: Set[Path] = set()
    for sa in subagents:
        for path, content in (
            (claude_dir / f"{sa['name']}.md", render_claude(sa)),
            (codex_dir / f"{sa['name']}.toml", render_codex(sa)),
        ):
            wanted.append({"path": path, "content": content})
            expected_paths.add(path)

    stale_text = {}
    for directory, ext in ((claude_dir, ".md"), (codex_dir, ".toml")):
        preflight_directory(root, directory)
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if path in expected_paths or path.suffix != ext or is_reparse_or_symlink(path) or not path.is_file():
                continue
            # Only our own banner makes an unmatched host file eligible for pruning.
            text = path.read_bytes().decode("utf-8", errors="replace")
            if is_generated_projection(path, text):
                stale_text[path] = text
    stale = list(stale_text)

    if check_conflicts:
        adopted_canon = {os.path.normcase(os.path.abspath(str(p))) for p in (adopted_paths or set())}
        for item in wanted:
            path = item["path"]
            preflight_directory(root, path.parent)
            if os.path.lexists(path):
                if is_reparse_or_symlink(path) or not path.is_file():
                    raise SystemExit(f"{rel(root, path)}: expected a regular non-symlink file")
                current = read_text(path)
                if (
                    current != item["content"]
                    and not is_generated_projection(path, current)
                    and os.path.normcase(os.path.abspath(str(path))) not in adopted_canon
                ):
                    raise SystemExit(
                        f"{rel(root, path)}: hand-authored projection conflicts with existing "
                        f".agents/subagents/{path.stem}; resolve or remove it before projection"
                    )
    return wanted, stale, stale_text


def run(
    root: Path,
    *,
    check: bool = False,
    quiet: bool = False,
    report: Optional[dict] = None,
    adopted_paths: Optional[Set[Path]] = None,
) -> int:
    subagents = load_subagents(root)
    claude_dir = root / ".claude" / "agents"
    codex_dir = root / ".codex" / "agents"
    wanted, stale, stale_text = plan_projections(
        root, subagents, adopted_paths=adopted_paths, check_conflicts=(not check)
    )

    if check:
        drift: List[str] = []
        for item in wanted:
            path = item["path"]
            if (
                is_reparse_or_symlink(path)
                or not path.is_file()
                or path.read_bytes() != item["content"].encode("utf-8")
            ):
                drift.append(rel(root, path))
        for path in stale:
            drift.append(f"{rel(root, path)} (generated orphan)")
        if report is not None:
            report.update(agents=len(subagents), drift=drift)
        if drift:
            if not quiet:
                print(f"generate-subagents --check: DRIFT in {len(drift)} file(s):", file=sys.stderr)
                for entry in drift:
                    print(f"  - {entry}", file=sys.stderr)
                print("Run: python .agents/tools/generate-subagents.py", file=sys.stderr)
            return 1
        if not quiet:
            print(f"generate-subagents --check: {len(wanted)} file(s) in sync ({len(subagents)} subagent(s))")
        return 0

    if wanted:
        claude_dir.mkdir(parents=True, exist_ok=True)
        codex_dir.mkdir(parents=True, exist_ok=True)
    wrote = 0
    for item in wanted:
        path = item["path"]
        if not path.is_file() or path.read_bytes() != item["content"].encode("utf-8"):
            write_text(path, item["content"])
            wrote += 1
    pruned = 0
    for path in stale:
        path.unlink()
        pruned += 1
        if not quiet:
            print(f"pruned orphan {rel(root, path)}")
    if report is not None:
        report.update(agents=len(subagents), written=wrote, pruned=pruned)
    if not quiet:
        print(
            f"generate-subagents: {len(subagents)} subagent(s); {wrote} file(s) written; "
            f"{len(wanted) - wrote} unchanged; {pruned} pruned"
        )
    return 0


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--human", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--check", action="store_true", help="exit 1 on projection drift without writing")
    parser.add_argument("--repo", type=Path, default=None, help="repository root (default: auto-detected)")
    if any(arg in ("-h", "--help") for arg in argv) and list(argv) not in (["-h"], ["--help"]):
        parser.error("-h/--help cannot be combined with other arguments")
    args = parser.parse_args(argv)
    root = (args.repo or Path(__file__).resolve().parents[2]).resolve()
    if args.human:
        return run(root, check=args.check)
    report = {}
    try:
        rc = run(root, check=args.check, quiet=True, report=report)
    except (OSError, SystemExit) as exc:
        rc = 2
        report["error"] = str(exc)
    if args.verbose:
        report["root"] = str(root)
    report["ok"] = rc == 0
    print(json.dumps(report, separators=(",", ":")))
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
