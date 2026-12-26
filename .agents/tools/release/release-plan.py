#!/usr/bin/env python
"""Build a read-only semantic-release plan from local Git state.

Never fetches, edits, commits, tags, or pushes. Fetch tags before invoking it.
Exit 0 = local analysis completed, 1 = attention required, 2 = analysis error.
Analysis does not verify repository release policy or authorize publication.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


SEMVER_RE = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
SEMVER_SHAPED_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+].*)?$")
CREATED_PRERELEASE_RE = re.compile(r"^[a-z][a-z0-9-]*\.[1-9][0-9]*$")
CONVENTIONAL_RE = re.compile(r"^([A-Za-z]+)(?:\([^)]+\))?(!)?:\s+\S")
BREAKING_FOOTER_RE = re.compile(r"(?m)^BREAKING(?: CHANGE|-CHANGE):")
PATCH_TYPES = frozenset(
    {"fix", "perf", "refactor", "docs", "chore", "test", "build", "style", "ci"}
)
GIT_ENV_STRIP = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_PREFIX")
GIT_OPERATION_MARKERS = {
    "merge": ("MERGE_HEAD",),
    "rebase/am": ("rebase-merge", "rebase-apply"),
    "cherry-pick": ("CHERRY_PICK_HEAD",),
    "revert": ("REVERT_HEAD",),
    "bisect": ("BISECT_HEAD", "BISECT_LOG", "BISECT_START"),
    "sequencer": ("sequencer",),
}


class GitError(RuntimeError):
    """A Git command failed unexpectedly."""


@dataclass(frozen=True)
class SemVer:
    major: int
    minor: int
    patch: int
    prerelease: Tuple[str, ...]
    build: Tuple[str, ...]

    @property
    def core(self) -> Tuple[int, int, int]:
        return (self.major, self.minor, self.patch)

    def sort_key(self) -> Tuple[Any, ...]:
        # SemVer 2.0.0: stable (1) > prerelease (0); numeric id (0, int) < alpha id (1, str).
        if not self.prerelease:
            return (self.core, 1, ())
        parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in self.prerelease)
        return (self.core, 0, parts)


def run_git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in GIT_ENV_STRIP:
        env.pop(key, None)
    git_bin = shutil.which("git", path=env.get("PATH")) or "git"
    try:
        completed = subprocess.run(
            [git_bin, "-C", str(repo), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )
    except OSError as exc:
        raise GitError(f"git {' '.join(args)}: {exc}") from exc
    if check and completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip() or "unknown Git error"
        raise GitError(f"git {' '.join(args)}: {detail}")
    return completed


def parse_semver(tag: str, prefix: str = "v") -> Optional[SemVer]:
    if prefix and not tag.startswith(prefix):
        return None
    raw = tag[len(prefix) :]
    match = SEMVER_RE.fullmatch(raw)
    if not match:
        return None
    prerelease = tuple(match.group(4).split(".")) if match.group(4) else ()
    if any(part.isdigit() and len(part) > 1 and part.startswith("0") for part in prerelease):
        return None
    build = tuple(match.group(5).split(".")) if match.group(5) else ()
    return SemVer(int(match.group(1)), int(match.group(2)), int(match.group(3)), prerelease, build)


def parse_created_tag(tag: str, prefix: str = "v") -> Optional[SemVer]:
    version = parse_semver(tag, prefix)
    if version is None or version.build:
        return None
    if version.prerelease and not CREATED_PRERELEASE_RE.fullmatch(".".join(version.prerelease)):
        return None
    return version


def increment(version: SemVer, bump: str, prefix: str = "v") -> str:
    if bump == "major":
        core = (version.major + 1, 0, 0)
    elif bump == "minor":
        core = (version.major, version.minor + 1, 0)
    elif bump == "patch":
        core = (version.major, version.minor, version.patch + 1)
    else:
        raise ValueError(f"unsupported bump: {bump}")
    return f"{prefix}{core[0]}.{core[1]}.{core[2]}"


def tag_exists(repo: Path, tag: str) -> bool:
    return run_git(repo, "show-ref", "--verify", "--quiet", f"refs/tags/{tag}", check=False).returncode == 0


def peel_tag(repo: Path, tag: str) -> str:
    return run_git(repo, "rev-parse", f"refs/tags/{tag}^{{commit}}").stdout.strip()


def read_commits(repo: Path, revision: str) -> List[Dict[str, str]]:
    """Read the entire commit range in one `git log` invocation (no N+1 `git show`)."""
    output = run_git(
        repo,
        "log",
        "--no-show-signature",
        "--format=%H%x00%h%x00%P%x00%s%x00%b%x00",
        revision,
        "--",
    ).stdout
    if not output:
        return []
    parts = output.split("\x00")
    commits: List[Dict[str, str]] = []
    for idx in range(0, len(parts) - 4, 5):
        commits.append(
            {
                "hash": parts[idx].strip(),
                "short_hash": parts[idx + 1].strip(),
                "parents": parts[idx + 2].strip(),
                "subject": parts[idx + 3].strip(),
                "body": parts[idx + 4].strip(),
            }
        )
    return commits


def classify_commits(commits: Iterable[Dict[str, str]]) -> Tuple[List[Dict[str, str]], Dict[str, List[str]]]:
    classified: List[Dict[str, str]] = []
    groups: Dict[str, List[str]] = {"breaking": [], "feature": [], "patch": [], "merge": [], "unclassified": []}
    for commit in commits:
        subject, body = commit["subject"], commit["body"]
        match = CONVENTIONAL_RE.match(subject)
        if (match and match.group(2)) or BREAKING_FOOTER_RE.search(body):
            kind = "breaking"
        elif match and match.group(1).lower() == "feat":
            kind = "feature"
        elif match and match.group(1).lower() in PATCH_TYPES:
            kind = "patch"
        elif len(commit["parents"].split()) > 1:
            kind = "merge"
        else:
            kind = "unclassified"
        classified.append(
            {"hash": commit["hash"], "short_hash": commit["short_hash"], "subject": subject, "kind": kind}
        )
        groups[kind].append(commit["short_hash"])
    return classified, groups


def infer_bump(groups: Dict[str, List[str]]) -> Optional[str]:
    if groups["breaking"]:
        return "major"
    if groups["feature"]:
        return "minor"
    if groups["patch"]:
        return "patch"
    return None


def resolve_repo(path: str) -> Path:
    return Path(run_git(Path(path).resolve(), "rev-parse", "--show-toplevel").stdout.strip()).resolve()


def active_git_operations(repo: Path) -> List[str]:
    git_dir_raw = run_git(repo, "rev-parse", "--git-dir").stdout.strip()
    git_dir = Path(git_dir_raw)
    if not git_dir.is_absolute():
        git_dir = repo / git_dir
    return [
        op
        for op, markers in GIT_OPERATION_MARKERS.items()
        if any((git_dir / marker).exists() for marker in markers)
    ]


def resolve_highest_unique(repo: Path, items: List[Tuple[str, SemVer]]) -> Tuple[Optional[str], Optional[SemVer], Optional[str], Dict[str, str]]:
    ordered = sorted(items, key=lambda pair: pair[1].sort_key())
    top_version = ordered[-1][1]
    top_key = top_version.sort_key()
    tied = [tag for tag, ver in ordered if ver.sort_key() == top_key]
    peeled = {tag: peel_tag(repo, tag) for tag in tied}
    unique_commits = sorted(set(peeled.values()))
    if len(unique_commits) != 1:
        return None, top_version, None, peeled
    return sorted(peeled)[0], top_version, unique_commits[0], peeled


def analysis_scope_name(prefix: str) -> str:
    if prefix == "v":
        return "local-v-prefixed-semver"
    if not prefix:
        return "local-unprefixed-semver"
    return f"local-{prefix}-prefixed-semver"


def validate_tag_prefix(repo: Path, prefix: str) -> None:
    if any(ch in prefix for ch in ("\x00", "\r", "\n", "\t", " ")):
        raise ValueError(f"invalid --tag-prefix {prefix!r}: must not contain whitespace or control characters")
    if prefix:
        cp = run_git(repo, "check-ref-format", f"refs/tags/{prefix}0.1.0", check=False)
        if cp.returncode != 0:
            raise ValueError(f"invalid --tag-prefix {prefix!r}: does not produce a valid Git tag reference")


def build_plan(
    repo_arg: str,
    target: Optional[str],
    release_branch: Optional[str] = None,
    tag_prefix: str = "v",
) -> Dict[str, Any]:
    repo = resolve_repo(repo_arg)
    validate_tag_prefix(repo, tag_prefix)
    checks: List[Dict[str, Any]] = []
    attention: List[Dict[str, str]] = []
    warnings: List[str] = []

    def add_check(check_id: str, status: str, summary: str, **details: Any) -> None:
        checks.append({"id": check_id, "status": status, "summary": summary, **details})

    def require_attention(item_id: str, message: str) -> None:
        attention.append({"id": item_id, "message": message})

    branch_cp = run_git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    branch = branch_cp.stdout.strip() if branch_cp.returncode == 0 else None
    if branch:
        add_check("attached-head", "ok", f"HEAD is attached to {branch}")
        expected_branch = (release_branch or "").strip()
        if expected_branch:
            if branch == expected_branch:
                add_check("release-line", "ok", f"HEAD matches the supplied release branch {branch}")
            else:
                add_check("release-line", "attention", "HEAD differs from the supplied release branch")
                require_attention("release-line", f"Expected {expected_branch}, found {branch}.")
        else:
            add_check("release-line", "not_checked", "No repository release branch was supplied")
            warnings.append("Release branch policy was not checked; supply --release-branch from repository policy when known.")
    else:
        add_check("attached-head", "attention", "HEAD is detached")
        require_attention("attached-head", "Release work requires an attached branch before mutation.")

    operations = active_git_operations(repo)
    if operations:
        add_check("operation-state", "attention", "A Git operation is in progress", operations=operations)
        require_attention("operation-state", "Finish or abort the active Git operation before release planning.")
    else:
        add_check("operation-state", "ok", "No Git operation is in progress")

    dirty_paths = [line for line in run_git(repo, "status", "--porcelain").stdout.splitlines() if line]
    if dirty_paths:
        add_check("clean-worktree", "attention", "Working tree is not clean", paths=dirty_paths)
        require_attention("clean-worktree", "Commit, move, or discard in-scope changes before release planning.")
    else:
        add_check("clean-worktree", "ok", "Working tree is clean")

    shallow = run_git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    incomplete_roots: List[str] = []
    if shallow:
        for root in run_git(repo, "rev-list", "--max-parents=0", "HEAD").stdout.splitlines():
            headers = run_git(repo, "cat-file", "-p", root).stdout.split("\n\n", 1)[0].splitlines()
            if any(line.startswith("parent ") for line in headers):
                incomplete_roots.append(root)
    history_complete = not incomplete_roots
    if history_complete:
        add_check(
            "complete-head-history",
            "ok",
            "HEAD history is complete for base selection" if shallow else "Repository is not shallow",
        )
    else:
        add_check("complete-head-history", "attention", "HEAD reaches a shallow boundary", roots=incomplete_roots)
        require_attention("complete-head-history", "Deepen or unshallow HEAD history before selecting a release base.")

    result: Dict[str, Any] = {
        "schema_version": 2,
        "status": "attention",
        "analysis_scope": analysis_scope_name(tag_prefix),
        "release_policy": "not_verified",
        "repo": str(repo),
        "branch": branch,
        "requested_tag": target,
        "selected_tag": None,
        "inferred_bump": None,
        "inferred_tag": None,
        "base": None,
        "release_notes_base": None,
        "ignored_invalid_tags": [],
        "other_format_tags": [],
        "commits": [],
        "checks": checks,
        "attention": attention,
        "warnings": warnings,
    }
    if not history_complete:
        return result

    candidates: List[Tuple[str, SemVer]] = []
    invalid_tags: List[str] = []
    other_format_tags: List[str] = []
    for tag in run_git(repo, "tag", "--merged", "HEAD").stdout.splitlines():
        rest = tag[len(tag_prefix) :] if tag.startswith(tag_prefix) else ""
        if tag.startswith(tag_prefix) and SEMVER_SHAPED_RE.fullmatch(rest):
            version = parse_semver(tag, tag_prefix)
            if version is None:
                invalid_tags.append(tag)
            else:
                candidates.append((tag, version))
        else:
            other_format_tags.append(tag)
    result["ignored_invalid_tags"] = sorted(invalid_tags)
    result["other_format_tags"] = sorted(other_format_tags)
    if other_format_tags:
        warnings.append(
            f"Tags outside the {tag_prefix or 'unprefixed'} SemVer model are listed in other_format_tags; "
            "confirm repository tag policy before using this calculation."
        )
        if not candidates:
            add_check("tag-format", "attention", "Other tags exist but no modeled release base is reachable")
            require_attention(
                "tag-format",
                "Use repository policy or --tag-prefix to resolve the release model; "
                "this analyzer cannot establish a first release from these tags.",
            )
            return result

    base_tag: Optional[str] = None
    base_version: Optional[SemVer] = None
    base_commit: Optional[str] = None
    if candidates:
        base_tag, base_version, base_commit, peeled = resolve_highest_unique(repo, candidates)
        if base_commit is None:
            add_check("reachable-semver-base", "attention", "Highest-precedence tags resolve to different commits", tags=peeled)
            require_attention("reachable-semver-base", "Resolve equal-precedence build-metadata tag ambiguity before releasing.")
            return result
        if run_git(repo, "merge-base", "--is-ancestor", base_commit, "HEAD", check=False).returncode != 0:
            add_check("reachable-semver-base", "attention", "Selected base is not an ancestor of HEAD")
            require_attention("reachable-semver-base", "Repair the local history or tag set before releasing.")
            return result
        add_check("reachable-semver-base", "ok", f"Selected {base_tag}", tags=sorted(peeled), commit=base_commit)
        result["base"] = {"tag": base_tag, "tags": sorted(peeled), "commit": base_commit}
    else:
        add_check("reachable-semver-base", "ok", "No reachable modeled tag; calculating an initial version")

    revision = f"{base_commit}..HEAD" if base_commit else "HEAD"
    commit_details = read_commits(repo, revision)
    classified, groups = classify_commits(commit_details)
    bump = infer_bump(groups)
    result["commits"] = classified
    result["inferred_bump"] = bump

    inferred_tag: Optional[str] = None
    if base_version is None and commit_details:
        inferred_tag = f"{tag_prefix}0.1.0"
    elif base_version is not None and not base_version.prerelease and bump:
        inferred_tag = increment(base_version, bump, tag_prefix)
    result["inferred_tag"] = inferred_tag

    if target is not None:
        target_version = parse_created_tag(target, tag_prefix)
        if target_version is None:
            add_check("target-tag", "attention", "Requested tag is not a supported new release tag", tag=target)
            require_attention(
                "target-tag",
                f"Use {tag_prefix}X.Y.Z or {tag_prefix}X.Y.Z-<lowercase-label>.N without build metadata.",
            )
        elif tag_exists(repo, target):
            add_check("target-tag", "attention", "Requested tag already exists", tag=target)
            require_attention("target-tag", "Choose a new tag; never move or replace an existing tag.")
        elif base_version is not None and target_version.sort_key() <= base_version.sort_key():
            add_check("target-tag", "attention", "Requested tag is not newer than the reachable base", tag=target)
            require_attention("target-tag", "Choose a version with greater SemVer precedence than the base.")
        else:
            add_check("target-tag", "ok", f"Requested tag {target} is available")
            result["selected_tag"] = target
            if inferred_tag and target != inferred_tag:
                warnings.append(f"Requested {target} differs from inferred {inferred_tag}; explicit target retained.")
    elif base_version is not None and base_version.prerelease:
        add_check("target-tag", "attention", "Prerelease history requires an explicit next target")
        require_attention("target-tag", "Choose the next numbered prerelease or the stable promotion target.")
    elif inferred_tag is None:
        add_check("target-tag", "attention", "No release bump can be inferred")
        require_attention("target-tag", "Choose an exact target or add classifiable release commits.")
    elif tag_exists(repo, inferred_tag):
        add_check("target-tag", "attention", "Inferred tag already exists", tag=inferred_tag)
        require_attention("target-tag", "Choose a new target; never move or replace an existing tag.")
    else:
        add_check("target-tag", "ok", f"Inferred tag {inferred_tag} is available")
        result["selected_tag"] = inferred_tag

    if not commit_details:
        require_attention("release-commits", "No commits exist after the selected base.")
    if groups["unclassified"]:
        message = "Unclassified commit subjects: " + ", ".join(groups["unclassified"])
        if target is None and not groups["breaking"]:
            require_attention("unclassified-commits", message + "; confirm the bump or choose an exact target.")
        else:
            warnings.append(message)
    if target is None and bump == "major" and base_version is not None and base_version.major == 0:
        require_attention("pre-1-breaking", "Confirm whether the project promotes this breaking change to 1.0.0.")

    selected_version = parse_created_tag(result["selected_tag"], tag_prefix) if result["selected_tag"] else None
    if selected_version and not selected_version.prerelease and candidates and any(
        ver.core == selected_version.core and ver.prerelease for _, ver in candidates
    ):
        stable_candidates = [
            (tag, ver)
            for tag, ver in candidates
            if not ver.prerelease and ver.sort_key() < selected_version.sort_key()
        ]
        if stable_candidates:
            prev_tag, _, prev_commit, prev_peeled = resolve_highest_unique(repo, stable_candidates)
            if prev_commit is None:
                add_check("release-notes-base", "attention", "Previous stable tags resolve to different commits", tags=prev_peeled)
                require_attention(
                    "release-notes-base",
                    "Resolve equal-precedence stable tag ambiguity before selecting promotion notes.",
                )
            else:
                result["release_notes_base"] = {"tag": prev_tag, "commit": prev_commit}
        else:
            result["release_notes_base"] = {"tag": None, "commit": None}
    else:
        result["release_notes_base"] = result["base"]

    result["status"] = "analyzed" if not attention else "attention"
    return result


def emit(plan: Dict[str, Any], args: argparse.Namespace) -> None:
    if not args.human:
        report = plan if args.verbose else {
            k: v for k, v in plan.items()
            if k in {"status", "release_policy", "analysis_scope", "base", "release_notes_base", "inferred_bump",
                     "selected_tag", "attention", "warnings", "error", "other_format_tags"} and v
        }
        print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
        return
    base = plan.get("base") or {}
    print(f"status: {plan['status']}")
    print(f"scope: {plan.get('analysis_scope', 'local-v-prefixed-semver')}; repository release policy not verified")
    print(f"repo: {plan.get('repo', '-')}")
    print(f"branch: {plan.get('branch') or '(detached)'}")
    print(f"base: {base.get('tag') or '(no modeled base)'}")
    print(f"bump: {plan.get('inferred_bump') or '(undetermined)'}")
    print(f"target: {plan.get('selected_tag') or '(attention required)'}")
    for item in plan.get("attention", []):
        print(f"attention[{item['id']}]: {item['message']}")
    for warning in plan.get("warnings", []):
        print(f"warning: {warning}")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="repository path (default: current directory)")
    parser.add_argument("--target", help="exact target tag, e.g. v1.2.0 or v2.0.0-rc.1")
    parser.add_argument("--release-branch", help="expected release branch from repository policy")
    parser.add_argument("--tag-prefix", default="v", help="tag prefix before X.Y.Z (default: 'v'; pass '' for unprefixed)")
    parser.add_argument("--human", action="store_true", help="render a readable summary")
    parser.add_argument("--verbose", action="store_true", help="include all checks and commits")
    raw = list(sys.argv[1:] if argv is None else argv)
    if any(value in ("-h", "--help") for value in raw) and raw not in (["-h"], ["--help"]):
        parser.error("-h/--help cannot be combined with other arguments")
    return parser.parse_args(raw)


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass
    args = parse_args(argv)
    try:
        plan = build_plan(args.repo, args.target, args.release_branch, args.tag_prefix)
    except (GitError, OSError, ValueError) as exc:
        plan = {
            "schema_version": 2,
            "status": "error",
            "analysis_scope": analysis_scope_name(args.tag_prefix),
            "release_policy": "not_verified",
            "error": str(exc),
            "repo": str(Path(args.repo).resolve()),
            "checks": [],
            "attention": [],
            "warnings": [],
        }
        emit(plan, args)
        return 2
    emit(plan, args)
    return 0 if plan["status"] == "analyzed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
