#!/usr/bin/env python
"""Cross-platform worktree-per-change lifecycle manager for agent-scaffold.

Subcommands:
  new <name> [--type <type>] [--trunk <branch>]
      Create branch <type>/<name> and linked worktree .worktrees/<name> from trunk tip.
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

Exit codes: 0 = ok, 2 = refused/failed, 3 = unregistered cleanup pending.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


BRANCH_TYPES = frozenset(
    {"feat", "fix", "docs", "chore", "refactor", "perf", "test", "build", "ci", "style"}
)
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,46}[a-z0-9]$")


class WorktreeError(RuntimeError):
    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def log(message: str) -> None:
    print(f"[worktree] {message}")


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
    completed = subprocess.run([git_bin, "-C", str(cwd), *args], **kwargs)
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
    return common_git.parent, common_git, common_canon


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


def registered_worktrees(root: Path) -> List[Tuple[str, Optional[str]]]:
    completed = run_git(root, "worktree", "list", "--porcelain", "-z", capture_bytes=True)
    entries: List[Tuple[str, Optional[str]]] = []
    current_path: Optional[str] = None
    current_branch: Optional[str] = None
    for field in completed.stdout.split(b"\0"):
        if not field:
            if current_path is not None:
                entries.append((current_path, current_branch))
                current_path = None
                current_branch = None
        elif field.startswith(b"worktree "):
            current_path = os.fsdecode(field[len(b"worktree ") :])
        elif field.startswith(b"branch "):
            current_branch = os.fsdecode(field[len(b"branch ") :])
    if current_path is not None:
        entries.append((current_path, current_branch))
    return entries


def worktree_is_registered(root: Path, target: str) -> bool:
    want = identity(target)
    return any(identity(path) == want for path, _branch in registered_worktrees(root))


def worktree_dir_for_branch(root: Path, branch: str) -> Optional[Path]:
    want = f"refs/heads/{branch}"
    for path, ref in registered_worktrees(root):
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
        if sub_git.exists() and mod_dir.is_dir():
            sub_git.write_text(f"gitdir: {mod_dir.as_posix()}\n", encoding="utf-8")


def _hardlink_tree(src: Path, dst: Path) -> bool:
    used_copy = False
    for current, dirs, files in os.walk(src):
        rel = Path(current).relative_to(src)
        target_dir = dst / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in dirs:
            (target_dir / name).mkdir(exist_ok=True)
        for name in files:
            src_file = Path(current) / name
            dst_file = target_dir / name
            try:
                os.link(src_file, dst_file)
            except OSError:
                shutil.copy2(src_file, dst_file)
                used_copy = True
    return not used_copy


def share_dirs(root: Path, common_git: Path, wt: Path) -> None:
    raw = os.environ.get("WORKTREE_SHARE", "").strip()
    if raw:
        root_real = root.resolve()
        for entry in shlex.split(raw):
            rel = Path(entry)
            if rel.is_absolute() or ".." in rel.parts:
                log(f"WARN: skipping unsafe share dir '{entry}'")
                continue
            src = root / rel
            dst = wt / rel
            if not src.is_dir() or src.is_symlink():
                log(f"WARN: share dir '{entry}' not found, skipping")
                continue
            try:
                src.resolve().relative_to(root_real)
            except ValueError:
                log(f"WARN: share dir '{entry}' escapes repository, skipping")
                continue
            if run_git(root, "ls-files", "--error-unmatch", "--", entry, check=False).returncode == 0:
                log(f"WARN: share dir '{entry}' is tracked by git, skipping")
                continue
            if dst.exists() or dst.is_symlink():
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
            raise WorktreeError(
                f"worktree removal failed after {attempt + 1} attempts and '{wt}' remains registered; "
                "refusing force removal.\nClose processes whose current directory or open files "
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
    log("release the owning shell/Agent, then retry from a stable checkout:")
    try:
        inspect_removal_path("cleanup", wt, root, caller)
        log(f'  python "{root.as_posix()}/.agents/tools/worktree.py" cleanup --dir "{wt}"')
    except WorktreeError:
        log(f"residue is outside cleanup's plain .worktrees child scope: {wt}")
    return 3


def validate_linked_worktree(root: Path, common_canon: str, raw_dir: str, caller: str, verb: str) -> str:
    wt = run_git(Path(raw_dir), "rev-parse", "--show-toplevel").stdout.strip()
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


def cmd_new(root: Path, common_git: Path, args: Sequence[str]) -> int:
    name = ""
    branch_type = "feat"
    trunk = ""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--type":
            if i + 1 >= len(args):
                raise WorktreeError(f"--type requires one of: {'|'.join(sorted(BRANCH_TYPES))}")
            branch_type = args[i + 1]
            i += 2
        elif arg == "--trunk":
            if i + 1 >= len(args):
                raise WorktreeError("--trunk requires a branch")
            trunk = args[i + 1]
            i += 2
        elif arg.startswith("-"):
            raise WorktreeError(f"unknown flag: {arg}")
        else:
            if name:
                raise WorktreeError("only one <name> accepted")
            name = arg
            i += 1
    if not NAME_RE.fullmatch(name):
        raise WorktreeError(f"name must be lowercase kebab-case, 3-48 chars (got: {name or '<empty>'})")
    if branch_type not in BRANCH_TYPES:
        raise WorktreeError(f"--type must be one of: {'|'.join(sorted(BRANCH_TYPES))}")
    trunk = trunk or default_trunk(root)
    if run_git(root, "show-ref", "--verify", "-q", f"refs/heads/{trunk}", check=False).returncode != 0:
        raise WorktreeError(f"no local trunk branch '{trunk}'")
    branch = f"{branch_type}/{name}"
    wt_dir = root / ".worktrees" / name
    if wt_dir.exists() or wt_dir.is_symlink():
        raise WorktreeError(f"already exists: {wt_dir}")
    ensure_worktrees_ignored(root, common_git)
    run_git(root, "worktree", "add", str(wt_dir), "-b", branch, trunk)
    run_git(root, "config", f"branch.{branch}.agentScaffoldTrunk", trunk)
    share_dirs(root, common_git, wt_dir)
    wt_posix = wt_dir.as_posix()
    root_posix = root.as_posix()
    log(f"ready: {wt_posix}  (branch {branch} <- {trunk} tip)")
    log("when done, leave it before cleanup:")
    log(f'  cd "{root_posix}" && python "{root_posix}/.agents/tools/worktree.py" done --dir "{wt_posix}" --trunk "{trunk}"')
    return 0


def cmd_release(root: Path, common_git: Path, args: Sequence[str]) -> int:
    if len(args) != 1 or args[0].startswith("-"):
        raise WorktreeError("usage: release <ref>")
    ref = args[0]
    resolved = run_git(root, "rev-parse", "-q", "--verify", ref).stdout.strip()
    commit = run_git(root, "rev-parse", "-q", "--verify", f"{resolved}^{{commit}}").stdout.strip()
    short = run_git(root, "rev-parse", "--short=12", commit).stdout.strip()
    safe = re.sub(r"-+", "-", re.sub(r"[^A-Za-z0-9._-]", "-", ref)).strip("-")[:40] or "ref"
    wt_dir = root / ".worktrees" / f"release-{safe}-{short}"
    if wt_dir.exists() or wt_dir.is_symlink():
        raise WorktreeError(f"already exists: {wt_dir}")
    ensure_worktrees_ignored(root, common_git)
    run_git(root, "worktree", "add", "--detach", str(wt_dir), commit)
    share_dirs(root, common_git, wt_dir)
    wt_posix = wt_dir.as_posix()
    root_posix = root.as_posix()
    log(
        f'ready: {wt_posix}  (detached @ {ref}) — when packaging is done: '
        f'cd "{root_posix}" && python "{root_posix}/.agents/tools/worktree.py" done --dir "{wt_posix}"'
    )
    return 0


def cmd_cleanup(root: Path, args: Sequence[str], caller: str) -> int:
    wt = ""
    i = 0
    while i < len(args):
        if args[i] == "--dir":
            if i + 1 >= len(args) or wt:
                raise WorktreeError("cleanup requires one --dir <absolute-wt>")
            wt = args[i + 1]
            i += 2
        else:
            raise WorktreeError(f"unknown cleanup argument: {args[i]}")
    if not wt:
        raise WorktreeError("cleanup requires --dir <absolute-wt>")
    retry_config()
    resolved = inspect_removal_path("cleanup", wt, root, caller)
    os.chdir(str(root))
    rc = remove_unregistered_directory(root, resolved, caller)
    if rc != 0:
        return rc
    log(f"cleanup complete: unregistered directory is absent: {resolved} (branches unchanged)")
    return 0


def cmd_remove(root: Path, common_canon: str, args: Sequence[str], caller: str) -> int:
    wt_arg = ""
    delete_branch = False
    force = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--dir":
            if i + 1 >= len(args) or wt_arg:
                raise WorktreeError("remove requires one --dir <worktree-path>")
            wt_arg = args[i + 1]
            i += 2
        elif arg == "--delete-branch":
            delete_branch = True
            i += 1
        elif arg == "--force":
            force = True
            i += 1
        else:
            raise WorktreeError(f"unknown flag: {arg}")
    if not wt_arg:
        raise WorktreeError("remove requires --dir <worktree-path>")
    retry_config()
    wt = validate_linked_worktree(root, common_canon, wt_arg, caller, "remove")
    if not force:
        dirty = run_git(Path(wt), "status", "--porcelain").stdout.strip()
        if dirty:
            preview = "\n".join(run_git(Path(wt), "status", "--short").stdout.splitlines()[:10])
            raise WorktreeError(f"worktree is dirty, commit/stash first or pass --force:\n{preview}")
    branch_cp = run_git(Path(wt), "symbolic-ref", "--short", "-q", "HEAD", check=False)
    branch = branch_cp.stdout.strip() if branch_cp.returncode == 0 else ""
    os.chdir(str(root))
    rc = remove_registered_worktree(root, wt, caller, force=force)
    if rc != 0:
        return rc
    if delete_branch and branch:
        flag = "-D" if force else "-d"
        res = run_git(root, "branch", flag, branch, check=False)
        if res.returncode != 0:
            log(f"WARN: branch {branch} kept ({res.stderr.strip() or 'not merged'})")
    run_git(root, "worktree", "prune")
    log(f"removed linked worktree: {wt}")
    return 0


def cmd_done(root: Path, common_canon: str, args: Sequence[str], caller: str) -> int:
    wt_arg = ""
    trunk = ""
    message = ""
    push = True
    keep_branch = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--dir":
            if i + 1 >= len(args):
                raise WorktreeError("--dir requires a worktree path")
            wt_arg = args[i + 1]
            i += 2
        elif arg == "--trunk":
            if i + 1 >= len(args):
                raise WorktreeError("--trunk requires a branch")
            trunk = args[i + 1]
            i += 2
        elif arg == "--message":
            if i + 1 >= len(args):
                raise WorktreeError("--message requires text")
            message = args[i + 1]
            i += 2
        elif arg == "--no-push":
            push = False
            i += 1
        elif arg == "--keep-branch":
            keep_branch = True
            i += 1
        else:
            raise WorktreeError(f"unknown flag: {arg}")
    if not wt_arg:
        raise WorktreeError(
            "done requires --dir <worktree-path> run from outside the target worktree"
        )
    retry_config()
    wt = validate_linked_worktree(root, common_canon, wt_arg, caller, "done")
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

    os.chdir(str(trunk_dir))
    if run_git(trunk_dir, "merge-base", "--is-ancestor", branch, trunk, check=False).returncode == 0:
        log(f"{branch} has zero new commits over {trunk} — skipping merge, just cleaning up")
    else:
        merge_msg = message or f"Merge branch '{branch}'"
        run_git(trunk_dir, "merge", "--no-ff", branch, "-m", merge_msg)
        head_short = run_git(trunk_dir, "rev-parse", "--short", "HEAD").stdout.strip()
        log(f"merged -> {trunk} @ {head_short}")

    if push:
        remote = (
            run_git(trunk_dir, "config", "--get", f"branch.{trunk}.remote", check=False).stdout.strip()
            or "origin"
        )
        res = run_git(trunk_dir, "push", remote, trunk, check=False)
        if res.returncode != 0:
            keep_flag = " --keep-branch" if keep_branch else ""
            pd_posix = trunk_dir.as_posix()
            raise WorktreeError(
                f"push rejected (remote moved?); worktree and branch kept.\n"
                f"Resolve {remote}/{trunk} in the trunk worktree, then retry:\n"
                f'  git -C "{pd_posix}" fetch {remote}\n'
                f'  git -C "{pd_posix}" merge {remote}/{trunk}\n'
                f'  python "{pd_posix}/.agents/tools/worktree.py" done --dir "{wt}" --trunk "{trunk}"{keep_flag}\n'
                "Never force-push from here — that is the user's call."
            )
        log(f"pushed {trunk} -> {remote}")
    else:
        log(f"not pushed (--no-push); remember to push {trunk} later")

    rc = remove_registered_worktree(root, wt, caller)
    if rc != 0:
        return rc
    if not keep_branch:
        del_res = run_git(trunk_dir, "branch", "-d", branch, check=False)
        if del_res.returncode != 0:
            log(f"WARN: branch {branch} not fully merged into {trunk} - kept; delete: git branch -D {branch}")
    run_git(root, "worktree", "prune")
    log(f"done. worktree registration and directory removed: {wt}")
    return 0


def main(argv: Sequence[str]) -> int:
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
    print(run_git(root, "worktree", "list").stdout, end="")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except WorktreeError as exc:
        print(f"[worktree] ABORT: {exc}", file=sys.stderr)
        raise SystemExit(exc.code)
