#!/usr/bin/env python
"""Cross-platform worktree-per-change lifecycle manager for agent-scaffold.

Subcommands:
  new <name> [--type <type>] [--trunk <branch>] [--sync]
      Create branch <type>/<name> and linked worktree .worktrees/<name> from local trunk. --sync fetches and fast-forwards first.
  done --dir <wt> [--trunk <branch>] [--message <msg>] [--no-push] [--keep-branch]
      From outside the target, merge into trunk (--no-ff), ff-only push, and remove the
      worktree + branch. Clean detached release worktrees are removed via the same guard.
  remove --dir <wt> [--delete-branch] [--force]
      Remove a linked worktree without merging or pushing (for PR/MR or discarded work).
  cleanup --dir <absolute-wt>
      Idempotently remove an empty, unregistered direct child of .worktrees.
  release <ref>
      Create a detached ref/tag-pinned worktree with a portable ref + commit basename.
  list
      Show `git worktree list` for this repository.

Output: compact JSON by default, --verbose for detail or --human for text.
Exit codes: 0 = ok, 2 = refused/failed, 3 = unregistered cleanup pending.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


BRANCH_TYPES = frozenset(
    {"feat", "fix", "docs", "chore", "refactor", "perf", "test", "build", "ci", "style"}
)
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,46}[a-z0-9]$")
GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")


class WorktreeError(RuntimeError):
    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


# One operation per process. Preserve the last completed step on failure.
result: Dict[str, Any] = {}
messages: List[str] = []


def log(message: str) -> None:
    messages.append(message)
    if message.startswith("WARN:"):
        result.setdefault("warnings", []).append(message[5:].strip())


def identity(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def is_reparse_or_symlink(entry: os.stat_result) -> bool:
    return stat.S_ISLNK(entry.st_mode) or bool(getattr(entry, "st_file_attributes", 0) & 0x400)


def plain_directory(path: str, *, missing_ok: bool = False) -> bool:
    try:
        entry = os.lstat(path)
    except FileNotFoundError:
        if missing_ok:
            return False
        raise WorktreeError(f"target does not exist: {path}")
    if is_reparse_or_symlink(entry):
        raise WorktreeError(f"refusing a symlink, junction, or reparse point: {path}")
    if not stat.S_ISDIR(entry.st_mode):
        raise WorktreeError(f"target is not a plain directory: {path}")
    return True


def run_git(
    cwd: Path,
    *args: str,
    check: bool = True,
    capture_bytes: bool = False,
    extra_env: Optional[Dict[str, str]] = None,
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    for key in GIT_ENV_STRIP:
        env.pop(key, None)
    if extra_env:
        env.update(extra_env)
    kwargs: Dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": env,
        "check": False,
    }
    if not capture_bytes:
        kwargs.update(text=True, encoding="utf-8", errors="replace")
    git_bin = shutil.which("git", path=env.get("PATH")) or "git"
    try:
        completed = subprocess.run([git_bin, "-C", str(cwd), *args], timeout=120, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise WorktreeError(f"git {args[0]} timed out. Check repository state before retrying.") from exc
    if check and completed.returncode != 0:
        err = completed.stderr if not capture_bytes else completed.stderr.decode("utf-8", "replace")
        out = completed.stdout if not capture_bytes else completed.stdout.decode("utf-8", "replace")
        raise WorktreeError(err.strip() or out.strip() or f"git {' '.join(args)} failed")
    return completed


def resolve_repo_anchors() -> Tuple[Path, Path, str]:
    script_dir = Path(__file__).resolve().parent
    helper_repo = Path(
        run_git(script_dir, "rev-parse", "--show-toplevel").stdout.strip()
    )
    common_git = Path(
        run_git(helper_repo, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    )
    common_canon = identity(str(common_git))
    primary_root = common_git.parent
    for wt_path, _branch, is_bare in registered_worktrees(helper_repo):
        if not is_bare:
            primary_root = Path(wt_path)
            break
    return primary_root, common_git, common_canon


def retry_config() -> Tuple[int, int]:
    retries_raw = os.environ.get("WORKTREE_REMOVE_RETRIES", "8")
    delay_raw = os.environ.get("WORKTREE_REMOVE_RETRY_DELAY_SECONDS", "1")
    if not re.fullmatch(r"[0-9]{1,2}", retries_raw) or int(retries_raw) > 60:
        raise WorktreeError(
            f"WORKTREE_REMOVE_RETRIES must be an integer from 0 to 60 (got: {retries_raw})"
        )
    if not re.fullmatch(r"[0-9]{1,2}", delay_raw) or int(delay_raw) > 30:
        raise WorktreeError(
            f"WORKTREE_REMOVE_RETRY_DELAY_SECONDS must be an integer from 0 to 30 (got: {delay_raw})"
        )
    return int(retries_raw), int(delay_raw)


def windows_delete_preflight(target: str) -> None:
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    handle = create(target, 0x10000, 7, None, 3, 0x02200000, None)
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        reason = "a process still holds the directory" if error == 32 else "delete access is unavailable"
        raise WorktreeError(
            f"Windows removal preflight failed (winerror {error}: {reason}): {target}. "
            "Release the owning shell/Agent or resolve access, then retry from outside; "
            "no merge, push, or removal was started."
        )
    if not close(handle):
        raise WorktreeError(f"cannot close preflight handle: {ctypes.WinError(ctypes.get_last_error())}")


def inspect_removal_path(mode: str, raw_target: str, root: Path, caller: str) -> str:
    if mode == "cleanup":
        if "\n" in raw_target or "\r" in raw_target:
            raise WorktreeError("cleanup --dir does not accept newline characters")
        if not os.path.isabs(raw_target):
            raise WorktreeError("cleanup --dir requires an absolute path")
        parts = raw_target.replace("\\", "/").split("/") if os.name == "nt" else raw_target.split("/")
        if any(part in (".", "..") for part in parts):
            raise WorktreeError("cleanup --dir must name an exact directory without . or .. components")
        parent = os.path.dirname(os.path.normpath(raw_target))
        base = os.path.join(os.path.realpath(str(root)), ".worktrees")
        if identity(parent) != os.path.normcase(base):
            raise WorktreeError(f"cleanup only accepts a direct child of {base}")
        plain_directory(parent, missing_ok=True)

    normalized = os.path.normpath(raw_target)
    exists = plain_directory(normalized, missing_ok=(mode != "done"))
    target = os.path.realpath(normalized)
    try:
        inside = os.path.commonpath((identity(caller), identity(target))) == identity(target)
    except ValueError:
        inside = False
    if inside:
        raise WorktreeError(
            "caller is inside the target worktree. Change the owning shell/session to a stable "
            f"directory before cleanup; a child cd or git -C cannot release its parent: {target}"
        )
    if mode == "residue" and exists:
        with os.scandir(normalized) as entries:
            if next(entries, None) is not None:
                raise WorktreeError(
                    f"unregistered residual directory is non-empty; left untouched: {target}"
                )
    if mode == "done":
        windows_delete_preflight(target)
    return target.replace("\\", "/") if os.name == "nt" else target


def registered_worktrees(root: Path) -> List[Tuple[str, Optional[str], bool]]:
    completed = run_git(root, "worktree", "list", "--porcelain", "-z", capture_bytes=True)
    entries: List[Tuple[str, Optional[str], bool]] = []
    current_path: Optional[str] = None
    current_branch: Optional[str] = None
    current_bare = False
    for field in completed.stdout.split(b"\0"):
        if not field:
            if current_path is not None:
                entries.append((current_path, current_branch, current_bare))
                current_path = None
                current_branch = None
                current_bare = False
        elif field.startswith(b"worktree "):
            current_path = os.fsdecode(field[len(b"worktree ") :])
        elif field.startswith(b"branch "):
            current_branch = os.fsdecode(field[len(b"branch ") :])
        elif field == b"bare":
            current_bare = True
    if current_path is not None:
        entries.append((current_path, current_branch, current_bare))
    return entries


def worktree_is_registered(root: Path, target: str) -> bool:
    want = identity(target)
    return any(identity(path) == want for path, _branch, _bare in registered_worktrees(root))


def worktree_dir_for_branch(root: Path, branch: str) -> Optional[Path]:
    want = f"refs/heads/{branch}"
    for path, ref, _bare in registered_worktrees(root):
        if ref == want:
            return Path(path)
    return None


def default_trunk(root: Path) -> str:
    configured = os.environ.get("WORKTREE_TRUNK", "").strip()
    if configured:
        return configured
    completed = run_git(root, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    branch = completed.stdout.strip()
    if completed.returncode != 0 or not branch:
        raise WorktreeError(
            "primary worktree is detached; check out the intended trunk or pass --trunk <branch>"
        )
    return branch


def ensure_worktrees_ignored(root: Path, common_git: Path) -> None:
    if run_git(root, "check-ignore", "-q", ".worktrees", check=False).returncode == 0:
        return
    exclude = common_git / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    if any(re.fullmatch(r"/?\.worktrees/?", line.strip()) for line in existing.splitlines()):
        return
    prefix = "" if (not existing or existing.endswith("\n")) else "\n"
    with exclude.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(f"{prefix}.worktrees/\n")
    log("excluded '.worktrees/' via .git/info/exclude (add it to tracked .gitignore for a shared rule)")


def repoint_submodules(root: Path, common_git: Path, wt: Path) -> None:
    gitmodules = root / ".gitmodules"
    if not gitmodules.is_file():
        return
    completed = run_git(
        root, "config", "-f", str(gitmodules), "--get-regexp", r"\.path$", check=False
    )
    for line in completed.stdout.splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        sub = parts[1].strip()
        sub_git = wt / sub / ".git"
        mod_dir = common_git / "modules" / sub
        if sub_git.is_file() and not sub_git.is_symlink() and mod_dir.is_dir():
            with sub_git.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(f"gitdir: {mod_dir.as_posix()}\n")


def _hardlink_tree(src: Path, dst: Path) -> bool:
    used_copy = False
    for current, dirs, files in os.walk(src):
        cur_path = Path(current)
        rel = cur_path.relative_to(src)
        target_dir = dst / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        kept_dirs: List[str] = []
        for name in dirs:
            src_dir = cur_path / name
            dst_dir = target_dir / name
            try:
                st = os.lstat(src_dir)
            except OSError:
                continue
            if is_reparse_or_symlink(st):
                if stat.S_ISLNK(st.st_mode):
                    try:
                        os.symlink(os.readlink(src_dir), dst_dir, target_is_directory=True)
                    except OSError:
                        used_copy = True
                else:
                    used_copy = True
                continue
            dst_dir.mkdir(exist_ok=True)
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in files:
            src_file = cur_path / name
            dst_file = target_dir / name
            try:
                st = os.lstat(src_file)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                try:
                    os.symlink(os.readlink(src_file), dst_file)
                except OSError:
                    used_copy = True
                continue
            try:
                os.link(src_file, dst_file)
            except OSError:
                shutil.copy2(src_file, dst_file, follow_symlinks=False)
                used_copy = True
    return not used_copy


def share_dirs(root: Path, common_git: Path, wt: Path) -> None:
    raw = os.environ.get("WORKTREE_SHARE", "").strip()
    if raw:
        root_real = root.resolve()
        try:
            tokens = shlex.split(raw, posix=(os.name != "nt"))
        except ValueError as exc:
            log(f"WARN: could not parse WORKTREE_SHARE ({exc}), skipping")
            tokens = []
        for token in tokens:
            entry = (
                token[1:-1]
                if os.name == "nt" and len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"')
                else token
            )
            rel = Path(entry)
            if rel.is_absolute() or ".." in rel.parts:
                log(f"WARN: skipping unsafe share dir '{entry}'")
                continue
            src = root / rel
            dst = wt / rel
            try:
                src_stat = os.lstat(src)
            except OSError:
                log(f"WARN: share dir '{entry}' not found, skipping")
                continue
            if is_reparse_or_symlink(src_stat) or not stat.S_ISDIR(src_stat.st_mode):
                log(f"WARN: share dir '{entry}' not found or not a plain directory, skipping")
                continue
            try:
                src.resolve().relative_to(root_real)
            except ValueError:
                log(f"WARN: share dir '{entry}' escapes repository, skipping")
                continue
            if run_git(root, "ls-files", "--error-unmatch", "--", entry, check=False).returncode == 0:
                log(f"WARN: share dir '{entry}' is tracked by git, skipping")
                continue
            if os.path.lexists(dst):
                log(f"WARN: '{entry}' already present in worktree, skipping share")
                continue
            if _hardlink_tree(src, dst):
                log(f"shared {entry} <- primary worktree (hardlinked, zero new disk)")
            else:
                log(f"WARN: hardlink partially unsupported - copied {entry}")
    repoint_submodules(root, common_git, wt)


def remove_unregistered_directory(root: Path, target: str, caller: str) -> int:
    retries, delay = retry_config()
    for attempt in range(retries + 1):
        if worktree_is_registered(root, target):
            log(f"refusing residual cleanup: target is a registered worktree: {target}")
            return 2
        try:
            inspect_removal_path("residue", target, root, caller)
        except WorktreeError as exc:
            print(f"[worktree] ABORT: {exc}", file=sys.stderr)
            return 2
        if not os.path.lexists(target):
            return 0
        try:
            os.rmdir(target)
            suffix = "" if attempt == 0 else f" after {attempt} retries"
            log(f"removed empty residual worktree directory{suffix}: {target}")
            return 0
        except OSError:
            if not os.path.lexists(target):
                return 0
        if attempt >= retries:
            log(
                f"CLEANUP PENDING: empty unregistered residual directory could not be removed "
                f"after {attempt + 1} attempts: {target}"
            )
            log("release the owning shell/Agent or resolve directory access, then rerun cleanup from outside it")
            return 3
        log(f"empty residual directory is still in use; retrying rmdir {attempt + 1}/{retries} in {delay}s: {target}")
        if delay > 0:
            time.sleep(delay)
    return 3


def remove_registered_worktree(root: Path, wt: str, caller: str, *, force: bool = False) -> int:
    retries, delay = retry_config()
    cmd = ["worktree", "remove"]
    if force:
        cmd.append("--force")
    cmd.append(wt)
    for attempt in range(retries + 1):
        run_git(root, *cmd, check=False, extra_env={"GIT_ASK_YESNO": "false"})
        if not worktree_is_registered(root, wt):
            if attempt > 0:
                log(f"unregistered worktree after {attempt} cleanup retries: {wt}")
            break
        if not force:
            status = run_git(Path(wt), "status", "--porcelain", check=False)
            if status.returncode != 0:
                raise WorktreeError(
                    f"worktree removal failed and '{wt}' remains registered but its status "
                    "cannot be inspected; refusing force removal. Worktree and branch kept"
                )
            if status.stdout.strip():
                raise WorktreeError(
                    f"worktree removal failed and '{wt}' is no longer clean after the removal "
                    "attempt; refusing force removal. Worktree and branch kept"
                )
        if attempt >= retries:
            suffix = "" if force else "; refusing force removal"
            raise WorktreeError(
                f"worktree removal failed after {attempt + 1} attempts and '{wt}' remains registered{suffix}.\n"
                "Close processes whose current directory or open files "
                "are under it, then retry from a stable worktree. Worktree and branch kept"
            )
        log(f"worktree removal is blocked; retrying {attempt + 1}/{retries} in {delay}s: {wt}")
        if delay > 0:
            time.sleep(delay)

    if os.path.lexists(wt):
        log(f"worktree is already unregistered; checking residual directory: {wt}")
    rc = remove_unregistered_directory(root, wt, caller)
    if rc == 0:
        return 0
    log(
        "CLEANUP PENDING: worktree is unregistered but its directory remains; "
        "any local branch is kept. Any completed merge/push is unchanged."
    )
    if rc == 2:
        log("inspect or remove remaining files in the residual directory, then retry from a stable checkout:")
    else:
        log("release the owning shell/Agent, then retry from a stable checkout:")
    try:
        inspect_removal_path("cleanup", wt, root, caller)
        log(f'  python "{root.as_posix()}/.agents/tools/worktree.py" cleanup --dir "{wt}"')
    except WorktreeError:
        log(f"residue is outside cleanup's plain .worktrees child scope: {wt}")
    return 3


def validate_linked_worktree(root: Path, common_canon: str, raw_dir: str, caller: str, verb: str) -> str:
    normalized = os.path.normpath(raw_dir)
    plain_directory(normalized)
    wt = run_git(Path(normalized), "rev-parse", "--show-toplevel").stdout.strip()
    if identity(normalized) != identity(wt):
        raise WorktreeError(f"--dir must be an exact worktree root, not a subdirectory: {raw_dir}")
    wt_common = identity(
        run_git(Path(wt), "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    )
    if wt_common != common_canon:
        raise WorktreeError(f"--dir belongs to a different repository than this worktree helper: {wt}")
    if not worktree_is_registered(root, wt):
        raise WorktreeError(f"--dir is not an exact registered worktree of this repository: {wt}")
    wt_git_dir = identity(
        run_git(Path(wt), "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip()
    )
    if wt_git_dir == common_canon:
        raise WorktreeError(f"--dir is the primary worktree; {verb} only handles linked worktrees")
    inspect_removal_path("done", wt, root, caller)
    return wt


class _WorktreeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise WorktreeError(message)


class _SingleOption(argparse.Action):
    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: Optional[str] = None,
    ) -> None:
        if getattr(namespace, self.dest, None) is not None:
            raise WorktreeError(f"duplicate option {option_string}")
        setattr(namespace, self.dest, values)


def tracked_remote(root: Path, trunk: str) -> Tuple[str, str, str]:
    upstream = run_git(root, "for-each-ref", "--format=%(upstream:remotename)%09%(upstream:remoteref)%09%(upstream)",
                       f"refs/heads/{trunk}").stdout.strip().split("\t")
    if len(upstream) != 3 or not all(upstream) or upstream[0] == "." or not upstream[1].startswith("refs/heads/"):
        raise WorktreeError(f"configure a remote upstream for {trunk} before syncing or publishing")
    remote, destination, tracking = upstream
    run_git(root, "fetch", "--no-tags", "--no-recurse-submodules", "--", remote, destination)
    tip = run_git(root, "rev-parse", "--verify", tracking).stdout.strip()
    if tip != run_git(root, "rev-parse", "--verify", "FETCH_HEAD").stdout.strip():
        raise WorktreeError(f"upstream changed while fetching {trunk}")
    return remote, destination, tip


def sync_branch(root: Path, trunk: str) -> None:
    _, _, remote_tip = tracked_remote(root, trunk)
    ahead, behind = map(int, run_git(root, "rev-list", "--left-right", "--count",
                                     f"refs/heads/{trunk}...{remote_tip}").stdout.split())
    if ahead and behind:
        raise WorktreeError(f"{trunk} diverged ({ahead} ahead, {behind} behind). Resolve it before creating a task.")
    result.update(sync="ahead" if ahead else "equal", ahead=ahead)
    if behind:
        tree = worktree_dir_for_branch(root, trunk)
        if not tree or run_git(tree, "status", "--porcelain").stdout:
            raise WorktreeError(f"fast-forward requires a clean checkout of {trunk}")
        run_git(tree, "merge", "--ff-only", remote_tip)
        result.update(sync="fast_forward", trunk_revision=remote_tip)


def cmd_new(root: Path, common_git: Path, args: Sequence[str]) -> int:
    parser = _WorktreeParser(prog="worktree new", add_help=False)
    parser.add_argument("name", help="lowercase kebab-case worktree name")
    parser.add_argument("--type", dest="branch_type", action=_SingleOption, default=None)
    parser.add_argument("--trunk", action=_SingleOption, default=None)
    parser.add_argument("--sync", action="store_true")
    ns = parser.parse_args(list(args))
    name = ns.name
    branch_type = ns.branch_type or "feat"
    trunk = ns.trunk or ""
    if not NAME_RE.fullmatch(name):
        raise WorktreeError(f"name must be lowercase kebab-case, 3-48 chars (got: {name or '<empty>'})")
    if branch_type not in BRANCH_TYPES:
        raise WorktreeError(f"--type must be one of: {'|'.join(sorted(BRANCH_TYPES))}")
    trunk = trunk or default_trunk(root)
    if run_git(root, "show-ref", "--verify", "-q", f"refs/heads/{trunk}", check=False).returncode != 0:
        raise WorktreeError(f"no local trunk branch '{trunk}'")
    branch = f"{branch_type}/{name}"
    wt_dir = root / ".worktrees" / name
    if os.path.lexists(wt_dir):
        raise WorktreeError(f"already exists: {wt_dir}")
    if run_git(root, "show-ref", "--verify", "-q", f"refs/heads/{branch}", check=False).returncode == 0:
        raise WorktreeError(f"branch already exists: {branch}")
    result.update(trunk=trunk, sync="local")
    if ns.sync:
        sync_branch(root, trunk)
    ensure_worktrees_ignored(root, common_git)
    base = run_git(root, "rev-parse", "--verify", f"refs/heads/{trunk}").stdout.strip()
    run_git(root, "worktree", "add", str(wt_dir), "-b", branch, base)
    result.update(path=wt_dir.as_posix(), branch=branch, base=base)
    run_git(root, "config", f"branch.{branch}.agentScaffoldBase", base)
    run_git(root, "config", f"branch.{branch}.agentScaffoldTrunk", trunk)
    share_dirs(root, common_git, wt_dir)
    return 0


def cmd_release(root: Path, common_git: Path, args: Sequence[str]) -> int:
    parser = _WorktreeParser(prog="worktree release", add_help=False)
    parser.add_argument("ref")
    ns = parser.parse_args(list(args))
    ref = ns.ref
    resolved = run_git(root, "rev-parse", "-q", "--verify", ref).stdout.strip()
    commit = run_git(root, "rev-parse", "-q", "--verify", f"{resolved}^{{commit}}").stdout.strip()
    short = run_git(root, "rev-parse", "--short=12", commit).stdout.strip()
    safe = re.sub(r"-+", "-", re.sub(r"[^A-Za-z0-9._-]", "-", ref)).strip("-")[:40] or "ref"
    wt_dir = root / ".worktrees" / f"release-{safe}-{short}"
    if os.path.lexists(wt_dir):
        raise WorktreeError(f"already exists: {wt_dir}")
    ensure_worktrees_ignored(root, common_git)
    run_git(root, "worktree", "add", "--detach", str(wt_dir), commit)
    share_dirs(root, common_git, wt_dir)
    result.update(path=wt_dir.as_posix(), detached=commit)
    return 0


def cmd_cleanup(root: Path, args: Sequence[str], caller: str) -> int:
    parser = _WorktreeParser(prog="worktree cleanup", add_help=False)
    parser.add_argument("--dir", dest="wt", action=_SingleOption, required=True)
    ns = parser.parse_args(list(args))
    retry_config()
    resolved = inspect_removal_path("cleanup", ns.wt, root, caller)
    os.chdir(str(root))
    rc = remove_unregistered_directory(root, resolved, caller)
    if rc != 0:
        return rc
    log(f"cleanup complete: unregistered directory is absent: {resolved} (branches unchanged)")
    return 0


def cmd_remove(root: Path, common_canon: str, args: Sequence[str], caller: str) -> int:
    parser = _WorktreeParser(prog="worktree remove", add_help=False)
    parser.add_argument("--dir", dest="wt", action=_SingleOption, required=True)
    parser.add_argument("--delete-branch", action="store_true")
    parser.add_argument("--force", action="store_true")
    ns = parser.parse_args(list(args))
    retry_config()
    wt = validate_linked_worktree(root, common_canon, ns.wt, caller, "remove")
    if not ns.force:
        dirty = run_git(Path(wt), "status", "--porcelain").stdout.strip()
        if dirty:
            preview = "\n".join(run_git(Path(wt), "status", "--short").stdout.splitlines()[:10])
            raise WorktreeError(f"worktree is dirty, commit/stash first or pass --force:\n{preview}")
    branch_cp = run_git(Path(wt), "symbolic-ref", "--short", "-q", "HEAD", check=False)
    branch = branch_cp.stdout.strip() if branch_cp.returncode == 0 else ""
    os.chdir(str(root))
    rc = remove_registered_worktree(root, wt, caller, force=ns.force)
    if rc != 0:
        return rc
    if ns.delete_branch and branch:
        flag = "-D" if ns.force else "-d"
        res = run_git(root, "branch", flag, branch, check=False)
        if res.returncode != 0:
            log(f"WARN: branch {branch} kept ({res.stderr.strip() or 'not merged'})")
    run_git(root, "worktree", "prune")
    log(f"removed linked worktree: {wt}")
    return 0


def cmd_done(root: Path, common_canon: str, args: Sequence[str], caller: str) -> int:
    parser = _WorktreeParser(prog="worktree done", add_help=False)
    parser.add_argument("--dir", dest="wt", action=_SingleOption, required=True)
    parser.add_argument("--trunk", action=_SingleOption, default=None)
    parser.add_argument("--message", action=_SingleOption, default=None)
    parser.add_argument("--no-push", action="store_true")
    parser.add_argument("--keep-branch", action="store_true")
    ns = parser.parse_args(list(args))
    trunk = ns.trunk or ""
    message = ns.message or ""
    push = not ns.no_push
    keep_branch = ns.keep_branch
    retry_config()
    result.update(merged=False, pushed=False, cleaned=False)
    wt = validate_linked_worktree(root, common_canon, ns.wt, caller, "done")
    result["path"] = wt
    dirty = run_git(Path(wt), "status", "--porcelain").stdout.strip()
    if dirty:
        preview = "\n".join(run_git(Path(wt), "status", "--short").stdout.splitlines()[:10])
        raise WorktreeError(f"worktree is dirty, commit/stash first:\n{preview}")

    branch_cp = run_git(Path(wt), "symbolic-ref", "--short", "-q", "HEAD", check=False)
    if branch_cp.returncode == 1:
        os.chdir(str(root))
        rc = remove_registered_worktree(root, wt, caller)
        if rc != 0:
            return rc
        run_git(root, "worktree", "prune")
        log(f"done. removed clean detached release worktree: {wt}")
        return 0
    if branch_cp.returncode != 0:
        raise WorktreeError("could not resolve the worktree branch")
    branch = branch_cp.stdout.strip()

    recorded = run_git(root, "config", "--get", f"branch.{branch}.agentScaffoldTrunk", check=False).stdout.strip()
    trunk = trunk or recorded or default_trunk(root)
    if branch == trunk:
        raise WorktreeError(f"target worktree checks out trunk '{trunk}' — done only finishes change worktrees")
    if run_git(root, "show-ref", "--verify", "-q", f"refs/heads/{trunk}", check=False).returncode != 0:
        raise WorktreeError(f"trunk '{trunk}' does not exist, pass --trunk")
    trunk_dir = worktree_dir_for_branch(root, trunk)
    if trunk_dir is None:
        raise WorktreeError(
            f"no worktree has '{trunk}' checked out (git worktree list); check it out somewhere first"
        )
    if run_git(trunk_dir, "status", "--porcelain").stdout.strip():
        raise WorktreeError(f"trunk worktree {trunk_dir} is dirty, tidy it first")

    result.update(branch=branch, trunk=trunk)
    start = run_git(trunk_dir, "rev-parse", "HEAD").stdout.strip()
    task = run_git(Path(wt), "rev-parse", "HEAD").stdout.strip()
    merge_key = f"branch.{branch}.agentScaffoldMerge"
    if push:
        remote, destination, upstream = tracked_remote(root, trunk)
        base = run_git(root, "config", "--get", f"branch.{branch}.agentScaffoldBase", check=False).stdout.strip()
        previous = run_git(root, "config", "--get", merge_key, check=False).stdout.strip()
        if start != upstream and (start != previous or run_git(root, "merge-base", "--is-ancestor", upstream, start, check=False).returncode):
            raise WorktreeError(f"{trunk} has unpublished changes or moved upstream. Review and reconcile separately.")
        if base and run_git(root, "merge-base", "--is-ancestor", base, upstream, check=False).returncode:
            raise WorktreeError("task base includes unpublished commits. Review their delivery separately.")
    if run_git(trunk_dir, "rev-parse", "HEAD").stdout.strip() != start:
        raise WorktreeError("trunk moved during preflight")
    os.chdir(str(trunk_dir))
    if run_git(trunk_dir, "merge-base", "--is-ancestor", task, start, check=False).returncode == 0:
        log(f"{branch} has zero new commits over {trunk} — skipping merge, just cleaning up")
    else:
        merge_msg = message or f"Merge branch '{branch}'"
        run_git(trunk_dir, "merge", "--no-ff", task, "-m", merge_msg)
        head_short = run_git(trunk_dir, "rev-parse", "--short", "HEAD").stdout.strip()
        log(f"merged -> {trunk} @ {head_short}")

    merged = run_git(trunk_dir, "rev-parse", "HEAD").stdout.strip()
    result.update(merged=True, revision=merged)
    if merged != start:
        parents = run_git(trunk_dir, "show", "-s", "--format=%P", merged).stdout.split()
        if parents != [start, task]:
            raise WorktreeError("unexpected merge parents. Inspect trunk before pushing")
        run_git(root, "config", merge_key, merged)
    if push:
        if run_git(Path(wt), "rev-parse", "HEAD").stdout.strip() != task:
            raise WorktreeError("task moved after merge. Review the new commits before pushing")
        if upstream != merged:
            res = run_git(trunk_dir, "push", "--", remote, f"{merged}:{destination}", check=False)
            if res.returncode:
                raise WorktreeError(f"push failed. Worktree and branch retained. Check {remote}/{destination} before retrying.")
        result.update(pushed=True, remote=remote)
    if run_git(Path(wt), "rev-parse", "HEAD").stdout.strip() != task:
        raise WorktreeError("task moved during delivery. Inspect new commits before cleanup")

    rc = remove_registered_worktree(root, wt, caller)
    if rc != 0:
        return rc
    if not keep_branch:
        del_res = run_git(trunk_dir, "branch", "-d", branch, check=False)
        if del_res.returncode != 0:
            log(f"WARN: branch {branch} retained. Inspect its merge state before deletion.")
    run_git(root, "worktree", "prune")
    log(f"done. worktree registration and directory removed: {wt}")
    return 0


def dispatch(argv: Sequence[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    if argv[0] in ("-h", "--help"):
        if len(argv) != 1:
            print("[worktree] ABORT: -h/--help cannot be combined with other arguments", file=sys.stderr)
            return 2
        print(__doc__.strip())
        return 0
    cmd, rest = argv[0], list(argv[1:])
    if cmd not in ("new", "done", "remove", "cleanup", "release", "list"):
        raise WorktreeError(f"unknown subcommand: {cmd} (new|done|remove|cleanup|release|list)")
    if rest in (["-h"], ["--help"]):
        print(__doc__.strip())
        return 0
    if any(arg in ("-h", "--help") for arg in rest):
        raise WorktreeError("-h/--help cannot be combined with other arguments")

    caller = os.path.realpath(os.getcwd())
    root, common_git, common_canon = resolve_repo_anchors()
    if cmd == "new":
        return cmd_new(root, common_git, rest)
    if cmd == "release":
        return cmd_release(root, common_git, rest)
    if cmd == "done":
        return cmd_done(root, common_canon, rest, caller)
    if cmd == "remove":
        return cmd_remove(root, common_canon, rest, caller)
    if cmd == "cleanup":
        return cmd_cleanup(root, rest, caller)
    if rest:
        raise WorktreeError("list accepts no arguments")
    result["worktrees"] = [{"path": path, "branch": branch, "bare": bare} for path, branch, bare in registered_worktrees(root)]
    return 0


def main(argv: Sequence[str]) -> int:
    human, verbose = "--human" in argv, "--verbose" in argv
    args = [x for x in argv if x not in ("--human", "--verbose")]
    if not args or args[0] in ("--help", "-h") or args[1:] in (["--help"], ["-h"]):
        return dispatch(args)
    result.clear()
    messages.clear()
    result["mode"] = args[0]
    try:
        rc = dispatch(args)
    except (WorktreeError, OSError) as exc:
        result["error"] = str(exc)
        rc = getattr(exc, "code", 2)
    result["ok"] = rc == 0
    if rc == 3:
        result.update(reason="cleanup_pending", next="Inspect residual files and release locks before cleanup.")
    if rc == 0 and args[0] in ("remove", "done", "cleanup"):
        result["cleaned"] = True
    if messages and (verbose or rc):
        result["details"] = messages
    if human:
        for key, value in result.items():
            print(f"{key}: {value}")
    else:
        print(json.dumps(result, separators=(",", ":"), ensure_ascii=False))
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
