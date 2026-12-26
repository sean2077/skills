#!/usr/bin/env python
"""Project `.agents/skills/*` into `.claude/skills/*` via real relative symlinks.

Usage:
  python .agents/tools/relink-skills.py          # sync .claude/skills/ projections
  python .agents/tools/relink-skills.py --check  # exit 1 on projection drift
  python .agents/tools/relink-skills.py --doctor # verify real-symlink capability
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Tuple


SKILL_DIRECTORIES = (".agents", ".agents/skills", ".claude", ".claude/skills")
GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")


class ContractError(RuntimeError):
    """A host preflight or symlink projection invariant failed."""


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


def native_target(target: str) -> str:
    return target.replace("/", "\\") if os.name == "nt" else target


def read_target(link: Path) -> str:
    target = os.readlink(link)
    return target.replace("\\", "/") if os.name == "nt" else target


def unlink_entry(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        return
    except PermissionError:
        if os.name == "nt" and path.is_symlink():
            try:
                os.rmdir(path)
                return
            except FileNotFoundError:
                return
        raise


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in GIT_ENV_STRIP:
        env.pop(key, None)
    git_bin = shutil.which("git", path=env.get("PATH")) or "git"
    try:
        return subprocess.run(
            [git_bin, "-C", str(repo), *args],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
    except OSError as exc:
        raise ContractError(f"git command failed: {exc}") from exc


def effective_symlink_config(repo: Path) -> Tuple[str, str]:
    value = git(repo, "config", "--bool", "--get", "core.symlinks").stdout.strip().lower()
    origin = git(repo, "config", "--show-origin", "--get", "core.symlinks").stdout.strip()
    return value, origin


def is_reparse_or_symlink(path: Path) -> bool:
    try:
        entry = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(entry.st_mode) or bool(getattr(entry, "st_file_attributes", 0) & 0x400)


def require_real_directory(path: Path) -> None:
    if not os.path.lexists(path):
        return
    if is_reparse_or_symlink(path):
        raise ContractError(f"managed directory must not be a symlink: {path}")
    if not path.is_dir():
        raise ContractError(f"{path} exists but is not a directory")


def within_repo(repo: Path, relative: str) -> Path:
    candidate = repo / relative
    try:
        candidate.absolute().relative_to(repo.absolute())
        candidate.parent.resolve().relative_to(repo.resolve())
    except ValueError as exc:
        raise ContractError(f"projection escapes the repository: {relative}") from exc
    return candidate


def doctor(repo: Path) -> None:
    repo = repo.resolve()
    if os.environ.get("AGENT_SCAFFOLD_TEST_DENY_SYMLINKS") == "1":
        raise ContractError("symlink capability denied by the test fixture")
    if os.name == "nt":
        value, origin = effective_symlink_config(repo)
        if value != "true":
            source = f" ({origin})" if origin else ""
            raise ContractError(
                f"effective git core.symlinks is not true{source}; "
                "remove a local false override and enable it before installing"
            )
    probe_parent = repo / ".agents" if (repo / ".agents").is_dir() and not is_reparse_or_symlink(repo / ".agents") else repo
    try:
        probe_root = Path(tempfile.mkdtemp(prefix=".symlink-probe-", dir=probe_parent))
    except OSError as exc:
        raise ContractError(f"cannot create symlink probe in repository: {exc}") from exc
    file_link = probe_root / "file-link"
    dir_link = probe_root / "dir-link"
    try:
        (probe_root / "target.txt").write_text("ok\n", encoding="utf-8")
        (probe_root / "target-dir").mkdir()
        os.symlink("target.txt", file_link)
        os.symlink("target-dir", dir_link, target_is_directory=True)
        if not file_link.is_symlink() or read_target(file_link) != "target.txt":
            raise ContractError("file symlink probe did not produce a real relative symlink")
        if not dir_link.is_symlink() or read_target(dir_link) != "target-dir":
            raise ContractError("directory symlink probe did not produce a real relative symlink")
    except OSError as exc:
        hint = (
            "; enable Windows Developer Mode (or run with symlink privilege), "
            "ensure effective core.symlinks=true, then restart your shell"
            if os.name == "nt"
            else ""
        )
        raise ContractError(f"cannot create real symlinks: {exc}{hint}") from exc
    finally:
        for link in (file_link, dir_link):
            try:
                unlink_entry(link)
            except OSError:
                pass
        shutil.rmtree(probe_root, ignore_errors=True)


def is_placeholder(link: Path, target: str) -> bool:
    if link.is_file() and not link.is_symlink():
        try:
            return link.read_text(encoding="utf-8").strip() == target
        except (OSError, UnicodeError):
            return False
    return False


def managed_skill_target(value: str) -> bool:
    normalized = value.replace("\\", "/")
    prefix = "../../.agents/skills/"
    if not normalized.startswith(prefix):
        return False
    rest = normalized[len(prefix) :].rstrip("/")
    return bool(rest) and "/" not in rest and rest not in (".", "..")


def skill_sources(repo: Path) -> List[Path]:
    source = within_repo(repo, ".agents/skills")
    require_real_directory(source)
    if not source.is_dir():
        raise ContractError("missing authoritative skill directory: .agents/skills")
    sources: List[Path] = []
    for path in sorted(source.iterdir()):
        if path.name.startswith("_"):
            continue
        if is_reparse_or_symlink(path):
            raise ContractError(f"skill source must not be a symlink: {path}")
        if path.is_dir():
            sources.append(path)
    return sources


def validate_destination(link: Path, target: str) -> str:
    if link.is_symlink():
        current = read_target(link)
        if current == target:
            if not link.exists():
                raise ContractError(f"projection is dangling: {link} -> {current}")
            return "present"
        if managed_skill_target(current):
            return "replace-link"
        raise ContractError(f"projection conflict: {link} is a symlink to {current!r}, expected {target!r}")
    if not os.path.lexists(link):
        return "create"
    if is_placeholder(link, target):
        return "materialize-placeholder"
    raise ContractError(
        f"projection conflict: {link} exists and differs from the authoritative source; "
        "move or merge it manually"
    )


def _replace_symlink(temp_link: Path, link: Path, is_dir_link: bool) -> None:
    try:
        os.replace(temp_link, link)
        return
    except OSError:
        if os.name != "nt" or not os.path.lexists(link):
            raise
    backup: Optional[Path] = None
    for _ in range(32):
        candidate = link.with_name(f".{link.name}.agent-scaffold-old-{secrets.token_hex(8)}")
        if not os.path.lexists(candidate):
            backup = candidate
            break
    if backup is None:
        raise ContractError(f"could not allocate a unique backup path while replacing {link}")
    os.replace(link, backup)
    try:
        os.replace(temp_link, link)
    except OSError:
        try:
            os.replace(backup, link)
        except OSError:
            pass
        raise
    try:
        unlink_entry(backup)
    except OSError:
        pass


def create_relative_link(link: Path, resolved_target: Path, target: str, action: str) -> bool:
    if action == "present":
        return False
    link.parent.mkdir(parents=True, exist_ok=True)
    is_dir_link = resolved_target.is_dir()
    temp_link: Optional[Path] = None
    temp_identity: Optional[Tuple[int, int]] = None
    for _ in range(32):
        candidate = link.with_name(f".{link.name}.agent-scaffold-link-{secrets.token_hex(8)}")
        try:
            os.symlink(native_target(target), candidate, target_is_directory=is_dir_link)
        except FileExistsError:
            continue
        st = os.lstat(candidate)
        temp_link, temp_identity = candidate, (st.st_dev, st.st_ino)
        break
    if temp_link is None or temp_identity is None:
        raise ContractError(f"could not allocate a unique temporary symlink for {link}")
    try:
        if not temp_link.is_symlink() or read_target(temp_link) != target:
            raise ContractError(f"failed to materialize a real symlink for {link}")
        _replace_symlink(temp_link, link, is_dir_link)
    except OSError as exc:
        raise ContractError(f"could not atomically replace projection {link}: {exc}") from exc
    finally:
        try:
            current = os.lstat(temp_link)
            if stat.S_ISLNK(current.st_mode) and (current.st_dev, current.st_ino) == temp_identity:
                unlink_entry(temp_link)
        except OSError:
            pass
    if not link.is_symlink() or read_target(link) != target or not link.exists():
        raise ContractError(f"projection verification failed after creating {link} -> {target}")
    return True


def sync_skills(repo: Path, *, skip_doctor: bool = False, report: Optional[dict] = None) -> int:
    for rel in SKILL_DIRECTORIES:
        require_real_directory(within_repo(repo, rel))
    if not skip_doctor:
        doctor(repo)
    sources = skill_sources(repo)
    vendor = within_repo(repo, ".claude/skills")
    planned = [(vendor / src.name, src, f"../../.agents/skills/{src.name}", validate_destination(vendor / src.name, f"../../.agents/skills/{src.name}")) for src in sources]

    stale: List[Path] = []
    if vendor.is_dir():
        names = {src.name for src in sources}
        for link in vendor.iterdir():
            if link.is_symlink() and managed_skill_target(read_target(link)):
                if link.name.startswith("_") or link.name not in names:
                    stale.append(link)

    for link in stale:
        unlink_entry(link)
    made = 0
    materialized = 0
    for link, src, target, action in planned:
        if create_relative_link(link, src, target, action):
            made += 1
            if action == "materialize-placeholder":
                materialized += 1
    if report is not None:
        report.update(made=made, pruned=len(stale), materialized=materialized, skills=len(sources))
    return 0


def _index_modes(repo: Path, prefix: str) -> dict:
    cp = git(repo, "ls-files", "--stage", "-z", "--", prefix)
    if cp.returncode != 0:
        raise ContractError(f"git ls-files --stage failed: {cp.stderr.strip() or cp.stdout.strip()}")
    modes = {}
    for entry in cp.stdout.split("\0"):
        if not entry or "\t" not in entry:
            continue
        meta, path = entry.split("\t", 1)
        tokens = meta.split()
        if tokens:
            modes[path] = tokens[0]
    return modes


def check_skills(repo: Path, *, report: Optional[dict] = None) -> int:
    for rel in SKILL_DIRECTORIES:
        require_real_directory(within_repo(repo, rel))
    sources = skill_sources(repo)
    vendor = within_repo(repo, ".claude/skills")
    names = {src.name for src in sources}
    index_modes = _index_modes(repo, ".claude/skills")
    failures: List[str] = []
    for src in sources:
        rel = f".claude/skills/{src.name}"
        target = f"../../.agents/skills/{src.name}"
        link = within_repo(repo, rel)
        if not link.is_symlink():
            failures.append(f"{rel} is not a real symlink")
        elif read_target(link) != target:
            failures.append(f"{rel} points to {read_target(link)!r}, expected {target!r}")
        elif not link.exists():
            failures.append(f"{rel} is dangling")
        mode = index_modes.get(rel)
        if mode is not None and mode != "120000":
            failures.append(f"{rel} is tracked with git index mode {mode}, expected 120000 (symlink)")
    if vendor.is_dir():
        for link in vendor.iterdir():
            if link.is_symlink() and managed_skill_target(read_target(link)):
                if link.name.startswith("_") or link.name not in names:
                    failures.append(f"stale managed skill projection: .claude/skills/{link.name}")
    if report is not None:
        report["skills"] = len(sources)
        if failures:
            report["errors"] = failures
    return int(bool(failures))


def default_repo() -> Path:
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / ".git").exists():
        return candidate
    cp = git(Path.cwd(), "rev-parse", "--show-toplevel")
    if cp.returncode == 0 and cp.stdout.strip():
        return Path(cp.stdout.strip()).resolve()
    return candidate


def main(argv: Sequence[str]) -> int:
    configure_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--human", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify skill projections without writing")
    mode.add_argument("--doctor", action="store_true", help="check real-symlink capability")
    parser.add_argument("--repo", type=Path, default=None, help="repository root (default: auto-detected)")
    if any(arg in ("-h", "--help") for arg in argv) and list(argv) not in (["-h"], ["--help"]):
        parser.error("-h/--help cannot be combined with other arguments")
    args = parser.parse_args(argv)
    repo = (args.repo or default_repo()).resolve()
    if not (repo / ".git").exists():
        raise ContractError(f"not a git repository root: {repo}")
    status = {}
    rc = 0
    if args.doctor:
        doctor(repo)
        if args.verbose:
            status["symlinks"], status["origin"] = effective_symlink_config(repo)
    elif args.check:
        rc = check_skills(repo, report=status)
    else:
        rc = sync_skills(repo, report=status)
    if args.verbose:
        status["repo"] = str(repo)
    status["ok"] = rc == 0
    print(" ".join(f"{k}={v}" for k, v in status.items()) if args.human else json.dumps(status, separators=(",", ":")))
    return rc


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except ContractError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        raise SystemExit(2)
