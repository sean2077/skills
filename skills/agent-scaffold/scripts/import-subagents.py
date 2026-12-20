#!/usr/bin/env python
"""Skill-internal one-time importer adopting hand-authored Claude/Codex agents into `.agents/subagents/`.

Not vendored into target repositories: invoked by `harness-core.py` during plan/apply/upgrade
(or directly when onboarding new hand-authored host agents).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Never emit __pycache__/*.pyc into the installed skill directory when invoked directly via python.
sys.dont_write_bytecode = True


SKILL_DIR = Path(__file__).resolve().parents[1]
GENERATOR_PATH = SKILL_DIR / "assets" / "runtime" / "generate-subagents.py"

_YAML_IMPLICIT_NUMBER = re.compile(
    r"""^[-+]?(?:
        0o[0-7_]+ | 0x[0-9a-f_]+ | [0-9][0-9_]* |
        (?:[0-9][0-9_]*\.[0-9_]*|\.[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)? |
        [0-9][0-9_]*[eE][-+]?[0-9]+ | \.(?:inf|nan)
    )$""",
    re.IGNORECASE | re.VERBOSE,
)
_YAML_IMPLICIT_DATE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[-+]\d{2}(?::?\d{2})?)?)?$"
)


def _load_generator():
    spec = importlib.util.spec_from_file_location("agent_scaffold_subagents", GENERATOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load generator module: {GENERATOR_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _has_forbidden_yaml_raw(value: str) -> bool:
    for ch in value:
        cp = ord(ch)
        if (cp < 0x20 and ch not in "\t\n\r") or (0x7F <= cp <= 0x84 or 0x86 <= cp <= 0x9F) or cp in (0xFFFE, 0xFFFF):
            return True
    return False


def _is_unsupported_yaml_plain(raw: str) -> bool:
    return (
        raw.startswith(("[", "]", "{", "}", ",", "#", "&", "*", "!", "|", ">", "%", "@", "`"))
        or re.match(r"^[-?:](?:\s|$)", raw) is not None
        or re.search(r":(?:\s|$)", raw) is not None
        or re.search(r"\s#", raw) is not None
    )


def _decode_yaml_scalar(gen, key: str, raw: str) -> Any:
    if _has_forbidden_yaml_raw(raw):
        raise ValueError(f"unsupported Claude value for field '{key}'")
    if raw.startswith('"'):
        if not raw.endswith('"'):
            raise ValueError(f"unsupported Claude value for field '{key}'")
        try:
            value = json.loads(raw)
        except ValueError:
            raise ValueError(f"unsupported Claude value for field '{key}'")
        if not isinstance(value, str) or gen.has_invalid_unicode(value):
            raise ValueError(f"unsupported Claude value for field '{key}'")
        return value
    if raw.startswith("'"):
        if not raw.endswith("'"):
            raise ValueError(f"unsupported Claude value for field '{key}'")
        inner = raw[1:-1]
        if "'" in inner.replace("''", ""):
            raise ValueError(f"unsupported Claude value for field '{key}'")
        value = inner.replace("''", "'")
        if gen.has_invalid_unicode(value):
            raise ValueError(f"unsupported Claude value for field '{key}'")
        return value
    if key not in ("name", "description"):
        if raw.lower() in ("true", "false"):
            return raw.lower() == "true"
        if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", raw):
            return int(raw)
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parsed = json.loads(raw)
            except ValueError:
                raise ValueError(f"unsupported Claude value for field '{key}'")
            if (
                not isinstance(parsed, list)
                or not parsed
                or any(not isinstance(x, str) or not x.strip() or gen.has_invalid_unicode(x) for x in parsed)
            ):
                raise ValueError(f"unsupported Claude value for field '{key}'")
            return parsed
    if _is_unsupported_yaml_plain(raw):
        raise ValueError(f"unsupported Claude value for field '{key}'")
    if (raw == "" and key not in ("name", "description")) or raw.lower() in ("~", "null", "true", "false") or _YAML_IMPLICIT_NUMBER.fullmatch(raw) or _YAML_IMPLICIT_DATE.fullmatch(raw):
        raise ValueError(f"implicit non-string YAML value for field '{key}'")
    if gen.has_invalid_unicode(raw):
        raise ValueError(f"unsupported Claude value for field '{key}'")
    return raw


def parse_claude_agent(gen, text: str) -> Optional[Dict[str, Any]]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    match = re.match(r"^---\n([\s\S]*?)\n---\n?([\s\S]*)$", text)
    if not match:
        return None
    fm, raw_body = match.group(1), match.group(2)
    meta: Dict[str, Any] = {}
    for line in fm.split("\n"):
        if not line.strip():
            continue
        if line.lstrip().startswith("#"):
            raise ValueError("unsupported Claude frontmatter comment")
        kv = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if not kv:
            raise ValueError("unsupported Claude YAML structure")
        key, raw = kv.group(1), kv.group(2).strip()
        if key in meta:
            raise ValueError(f"duplicate Claude field '{key}'")
        meta[key] = _decode_yaml_scalar(gen, key, raw)

    extras: Dict[str, Any] = {}
    for key, value in meta.items():
        if key in ("name", "description"):
            continue
        if key in gen.CLAUDE_CSV_LIST_FIELDS and isinstance(value, str):
            items = [part.strip() for part in value.split(",")]
            if not items or any(not part for part in items):
                raise ValueError(f"Claude field '{key}' must not be empty")
            extras[key] = items
        else:
            if isinstance(value, str) and not value.strip():
                raise ValueError(f"Claude field '{key}' must not be empty")
            extras[key] = value
    return {
        "name": meta.get("name"),
        "description": meta.get("description") or "",
        "extras": extras,
        "body": raw_body[1:] if raw_body.startswith("\n") else raw_body,
    }


def _decode_toml_basic_string(gen, raw: str, key: str) -> str:
    if len(raw) < 2 or not raw.startswith('"') or not raw.endswith('"'):
        raise ValueError(f"unsupported Codex value for field '{key}'")
    inner = raw[1:-1]
    if gen.has_forbidden_toml_raw(inner):
        raise ValueError(f"unsupported Codex value for field '{key}'")
    i = 0
    while i < len(inner):
        if inner[i] != "\\":
            i += 1
            continue
        if i + 1 >= len(inner):
            raise ValueError(f"unsupported Codex value for field '{key}'")
        esc = inner[i + 1]
        if esc in {'"', "\\", "b", "t", "n", "f", "r"}:
            i += 2
            continue
        if esc == "u":
            digits = inner[i + 2 : i + 6]
            if len(digits) != 4 or re.fullmatch(r"[0-9A-Fa-f]{4}", digits) is None:
                raise ValueError(f"unsupported Codex value for field '{key}'")
            cp = int(digits, 16)
            if 0xD800 <= cp <= 0xDFFF:
                raise ValueError(f"unsupported Codex value for field '{key}'")
            i += 6
            continue
        raise ValueError(f"unsupported Codex value for field '{key}'")
    try:
        value = json.loads(raw.replace("\t", "\\t"))
    except ValueError:
        raise ValueError(f"unsupported Codex value for field '{key}'")
    if not isinstance(value, str) or gen.has_invalid_unicode(value):
        raise ValueError(f"unsupported Codex value for field '{key}'")
    return value


def _parse_toml_string_array(gen, raw: str, key: str) -> List[str]:
    inner = raw[1:-1].strip()
    if not inner:
        raise ValueError(f"unsupported Codex value for field '{key}'")
    items: List[str] = []
    i = 0
    n = len(inner)
    while i < n:
        while i < n and inner[i] in " \t":
            i += 1
        if i >= n:
            break
        quote = inner[i]
        if quote not in ('"', "'"):
            raise ValueError(f"unsupported Codex value for field '{key}'")
        j = i + 1
        while j < n:
            ch = inner[j]
            if quote == '"' and ch == "\\":
                j += 2
                continue
            if ch == quote:
                break
            j += 1
        if j >= n or inner[j] != quote:
            raise ValueError(f"unsupported Codex value for field '{key}'")
        token = inner[i : j + 1]
        if quote == '"':
            val = _decode_toml_basic_string(gen, token, key)
        else:
            lit = token[1:-1]
            if "'" in lit or gen.has_invalid_unicode(lit) or gen.has_forbidden_toml_raw(lit):
                raise ValueError(f"unsupported Codex value for field '{key}'")
            val = lit
        if not val.strip():
            raise ValueError(f"unsupported Codex value for field '{key}'")
        items.append(val)
        i = j + 1
        while i < n and inner[i] in " \t":
            i += 1
        if i < n:
            if inner[i] != ",":
                raise ValueError(f"unsupported Codex value for field '{key}'")
            i += 1
            while i < n and inner[i] in " \t":
                i += 1
            if i >= n:
                break
    if not items:
        raise ValueError(f"unsupported Codex value for field '{key}'")
    return items


def parse_codex_agent(gen, text: str) -> Dict[str, Any]:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    multiline = re.search(
        r"(?m)^developer_instructions\s*=\s*(?P<quote>'''|\"\"\")(?P<body>[\s\S]*?)(?P=quote)[ \t]*$",
        text,
    )
    instructions: Optional[str] = None
    scanned = text
    if multiline:
        instructions = multiline.group("body")
        if multiline.group("quote") in instructions:
            raise ValueError("unsupported Codex value for field 'developer_instructions'")
        if instructions.startswith("\n"):
            instructions = instructions[1:]
        if multiline.group("quote") == '"""' and "\\" in instructions:
            raise ValueError("unsupported Codex escape in basic multiline developer_instructions")
        if gen.has_forbidden_toml_raw(instructions, multiline=True):
            raise ValueError("unsupported Codex value for field 'developer_instructions'")
        scanned = text[: multiline.start()] + 'developer_instructions = ""' + text[multiline.end() :]

    values: Dict[str, str] = {}
    for line in scanned.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            raise ValueError("unsupported Codex comment outside developer_instructions")
        table = re.match(r"^\[\[?\s*([^\]]+?)\s*\]\]?\s*(?:#.*)?$", stripped)
        if table:
            raise ValueError(f"unsupported Codex field '{table.group(1)}'")
        kv = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*(.*?)\s*$", stripped)
        if not kv:
            raise ValueError("unsupported Codex TOML structure")
        key, raw = kv.group(1), kv.group(2)
        if key in values:
            raise ValueError(f"duplicate Codex field '{key}'")
        values[key] = raw

    def decode_value(key: str, raw: str) -> Any:
        if raw.startswith('"'):
            return _decode_toml_basic_string(gen, raw, key)
        if len(raw) >= 2 and raw.startswith("'") and raw.endswith("'"):
            inner = raw[1:-1]
            if "'" in inner or gen.has_invalid_unicode(inner) or gen.has_forbidden_toml_raw(inner):
                raise ValueError(f"unsupported Codex value for field '{key}'")
            return inner
        if raw in ("true", "false"):
            return raw == "true"
        if re.fullmatch(r"-?(?:0|[1-9][0-9]*)", raw):
            return int(raw)
        if raw.startswith("[") and raw.endswith("]"):
            return _parse_toml_string_array(gen, raw, key)
        raise ValueError(f"unsupported Codex value for field '{key}'")

    if "developer_instructions" not in values:
        raise ValueError("missing required Codex field 'developer_instructions'")
    if instructions is None:
        raw_instr = decode_value("developer_instructions", values["developer_instructions"])
        if not isinstance(raw_instr, str):
            raise ValueError("unsupported Codex value for field 'developer_instructions'")
        instructions = raw_instr

    decoded = {k: decode_value(k, v) for k, v in values.items() if k != "developer_instructions"}
    extras = {k: v for k, v in decoded.items() if k not in ("name", "description")}
    return {
        "name": decoded.get("name"),
        "description": decoded.get("description") or "",
        "extras": extras,
        "instructions": instructions,
    }


def prepare_imports(root: Path, gen=None) -> List[Tuple[Dict[str, Any], str, List[Path]]]:
    gen = gen or _load_generator()
    source_dir = root / ".agents" / "subagents"
    claude_dir = root / ".claude" / "agents"
    codex_dir = root / ".codex" / "agents"
    gen.preflight_directory(root, source_dir)

    by_name: Dict[str, Dict[str, Any]] = {}
    for directory, ext, kind in ((claude_dir, ".md", "claude"), (codex_dir, ".toml", "codex")):
        for path in gen.host_agent_paths(root, directory, ext):
            name = path.stem
            text = gen.read_text(path)
            if gen.is_generated_projection(path, text):
                continue
            if (source_dir / name).exists() or gen.is_reparse_or_symlink(source_dir / name):
                raise SystemExit(
                    f"{gen.rel(root, path)}: hand-authored projection conflicts with existing "
                    f".agents/subagents/{name}; resolve or remove it before projection"
                )
            try:
                parsed = parse_claude_agent(gen, text) if kind == "claude" else parse_codex_agent(gen, text)
            except ValueError as exc:
                raise SystemExit(f"{gen.rel(root, path)}: {exc}")
            if parsed is None:
                label = "Claude" if kind == "claude" else "Codex"
                raise SystemExit(f"cannot parse {gen.rel(root, path)} as a {label} agent")
            entry = by_name.setdefault(name, {"name": name})
            entry[kind] = parsed
            entry[f"{kind}_path"] = path

    prepared: List[Tuple[Dict[str, Any], str, List[Path]]] = []
    for name, entry in sorted(by_name.items()):
        cc, cx = entry.get("claude"), entry.get("codex")
        for label, parsed, ext in (("Claude", cc, ".md"), ("Codex", cx, ".toml")):
            if not parsed:
                continue
            path = entry[f"{label.lower()}_path"]
            declared = parsed.get("name")
            if not declared:
                raise SystemExit(f"{gen.rel(root, path)} is missing required {label} field 'name'")
            gen.validate_agent_name(name, f"{gen.rel(root, path)} filename")
            gen.validate_agent_name(declared, gen.rel(root, path))
            if declared != name:
                raise SystemExit(
                    f"{gen.rel(root, path)} declares name '{declared}'; rename it to {declared}{ext} before import"
                )
            if not str(parsed.get("description") or "").strip():
                raise SystemExit(f"subagent '{name}': metadata.json needs a non-empty description")
        if cc and cx:
            if cc["description"] != cx["description"]:
                raise SystemExit(
                    f"subagent '{name}': .claude/agents/{name}.md and .codex/agents/{name}.toml "
                    "have different descriptions; resolve the conflict before import"
                )
            cc_body = cc["body"] if cc["body"].endswith("\n") else cc["body"] + "\n"
            cx_body = cx["instructions"] if cx["instructions"].endswith("\n") else cx["instructions"] + "\n"
            if cc_body != cx_body:
                raise SystemExit(
                    f"subagent '{name}': .claude/agents/{name}.md and .codex/agents/{name}.toml "
                    "have different instructions; resolve the conflict before import"
                )

        meta: Dict[str, Any] = {
            "name": name,
            "description": (cc["description"] if cc else cx["description"]),
        }
        if cc and cc["extras"]:
            meta["claude"] = cc["extras"]
        if cx and cx["extras"]:
            meta["codex"] = cx["extras"]
        raw_instr = cc["body"] if cc else cx["instructions"]
        instructions = gen.validate_source(name, meta, raw_instr)
        candidate = {"name": name, "meta": meta, "instructions": instructions}
        gen.render_claude(candidate)
        gen.render_codex(candidate)
        origin = " + ".join(x for x in (cc and ".claude/agents", cx and ".codex/agents") if x)
        host_paths = [entry[k] for k in ("claude_path", "codex_path") if k in entry]
        prepared.append((candidate, origin, host_paths))
    return prepared


def import_subagents(root: Path, *, preflight_only: bool = False, quiet: bool = False) -> int:
    gen = _load_generator()
    existing = gen.load_subagents(root)
    prepared = prepare_imports(root, gen)
    all_names = [sa["name"] for sa in existing] + [c["name"] for c, _, _ in prepared]
    seen: Dict[str, str] = {}
    for name in all_names:
        folded = name.casefold()
        if folded in seen:
            raise SystemExit(f"subagent names '{seen[folded]}' and '{name}' collide on case-insensitive filesystems")
        seen[folded] = name

    adopted_paths = {path for _c, _o, paths in prepared for path in paths}
    combined = list(existing) + [c for c, _, _ in prepared]
    # Full render + projection target + stale conflict preflight BEFORE any write.
    gen.plan_projections(root, combined, adopted_paths=adopted_paths, check_conflicts=True)

    if preflight_only:
        if not quiet:
            print("import-subagents --preflight: deterministic subagent conflicts checked; no files written")
        return 0

    source_dir = root / ".agents" / "subagents"
    for candidate, origin, _paths in prepared:
        dest = source_dir / candidate["name"]
        dest.mkdir(parents=True, exist_ok=True)
        gen.write_text(dest / "metadata.json", json.dumps(candidate["meta"], indent=2, ensure_ascii=False) + "\n")
        gen.write_text(dest / "instructions.md", candidate["instructions"])
        if not quiet:
            print(f"adopted {candidate['name']} -> {gen.rel(root, dest)} (from {origin})")

    if prepared and not quiet:
        print(f"import-subagents: adopted {len(prepared)} hand-authored subagent(s)")
    return gen.run(root, check=False, quiet=quiet, adopted_paths=adopted_paths)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path, help="target repository root")
    parser.add_argument("--preflight", action="store_true", help="validate adoptable agents without writing")
    args = parser.parse_args(argv)
    return import_subagents(args.repo.resolve(), preflight_only=args.preflight)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
