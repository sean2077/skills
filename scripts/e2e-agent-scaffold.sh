#!/usr/bin/env bash
# e2e-agent-scaffold.sh — throwaway E2E suite for agent-scaffold v2.
#
# Usage: bash scripts/e2e-agent-scaffold.sh [-h|--help]
# Exercises real Git repositories, real symlinks, Python discovery fallback,
# pure-Python runtime tools, hooks, subagent import/projection, and feature switches.
# Exit 0 = all checks passed, 1 = failure. Needs git, bash, and Python 3.8+.
set -uo pipefail

usage() { sed -n '2,7p' "$0" | sed 's/^# //; s/^#$//'; exit "${1:-0}"; }
case "$#" in
  0) ;;
  1) case "$1" in -h|--help) usage 0 ;; *) usage 2 ;; esac ;;
  *) usage 2 ;;
esac

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
H="$repo/skills/agent-scaffold/agent-scaffold.sh"
IMPORTER="$repo/skills/agent-scaffold/scripts/import-subagents.py"
[ -f "$H" ] || { echo "installer not found: $H" >&2; exit 1; }

# Pick a real Python 3.8+ interpreter for assertions (avoids WindowsApps stub).
PY=""
for cand in "${PYTHON_BIN:-}" python python3; do
  [ -n "$cand" ] || continue
  if PYTHONUTF8=1 "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
    PY="$cand"
    break
  fi
done
if [ -z "$PY" ] && PYTHONUTF8=1 py -3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
  PY="py -3"
fi
[ -n "$PY" ] || { echo "Python 3.8+ required" >&2; exit 1; }
run_py() {
  # shellcheck disable=SC2086
  PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 $PY "$@"
}

fails=0
ok()  { printf '  [PASS] %s\n' "$*"; }
bad() { printf '  [FAIL] %s\n' "$*" >&2; fails=$((fails + 1)); }
check() { local d="$1"; shift; if "$@"; then ok "$d"; else bad "$d"; fi; }

work="$(mktemp -d "${TMPDIR:-/tmp}/agent-scaffold-e2e.XXXXXX")" \
  || { echo "mktemp failed" >&2; exit 1; }
trap 'rm -rf -- "$work"' EXIT

init_repo() {
  local dir="$1"
  mkdir -p "$dir"
  git -C "$dir" init -q -b main
  git -C "$dir" config user.email "e2e@example.invalid"
  git -C "$dir" config user.name "E2E Tester"
  git -C "$dir" config commit.gpgsign false
  git -C "$dir" config core.autocrlf false
  git -C "$dir" config core.symlinks true
  printf '# Demo\n' > "$dir/README.md"
  git -C "$dir" add README.md
  git -C "$dir" commit -q -m "chore: init"
}

echo "== 1. CLI guards & Python discovery =="
( bash "$H" --help ) >/dev/null 2>&1; check "--help exits 0" test "$?" = 0
( bash "$H" --help --bogus ) >/dev/null 2>&1; check "--help does not mask unknown flag" test "$?" = 2
( bash "$H" apply --help --bogus ) >/dev/null 2>&1; check "apply --help does not mask unknown flag" test "$?" = 2

# PYTHON_BIN with spaces
PY_EXE="$(run_py -c 'import sys; print(sys.executable)')"
SPACE_DIR="$work/py with space"
mkdir -p "$SPACE_DIR"
cat > "$SPACE_DIR/py wrapper.sh" <<EOF
#!/usr/bin/env bash
exec "$PY_EXE" "\$@"
EOF
chmod +x "$SPACE_DIR/py wrapper.sh"
( PYTHON_BIN="$SPACE_DIR/py wrapper.sh" bash "$H" --help ) >/dev/null 2>&1
check "PYTHON_BIN with spaces works" test "$?" = 0

echo "== 2. Fresh apply, real symlinks, verify, idempotency =="
A="$work/fresh-default"
init_repo "$A"
if [ "${AGENT_SCAFFOLD_E2E_REQUIRE_SYMLINKS:-0}" = "1" ]; then
  ( cd "$A" && bash "$H" doctor ) > "$work/doctor.json" 2>&1
  check "mandatory real-symlink doctor passes" run_py -c 'import json,sys; d=json.load(open(sys.argv[1], encoding="utf-8")); assert d["ok"] is True' "$work/doctor.json"
fi
( cd "$A" && bash "$H" plan ) > "$work/plan.json" 2>&1
check "plan exits 0" test "$?" = 0
check "plan selects apply" run_py -c 'import json,sys; d=json.load(open(sys.argv[1], encoding="utf-8")); assert d["ok"] and d["action"]=="apply"' "$work/plan.json"

( cd "$A" && bash "$H" apply --release ) > "$work/apply.out" 2>&1
check "apply --release exits 0" test "$?" = 0
check "CLAUDE.md is real symlink to AGENTS.md" test -L "$A/CLAUDE.md"
check "worktree.py installed" test -f "$A/.agents/tools/worktree.py"
check "hooks.py installed" test -f "$A/.agents/tools/hooks.py"
check "relink-skills.py installed" test -f "$A/.agents/tools/relink-skills.py"
check "release runtime installed" test -f "$A/.agents/tools/release/reference.md"
check "no .sh files in installed .agents/" test -z "$(find "$A/.agents" -type f -name '*.sh')"
check "verify passes after apply" bash -c "cd \"$A\" && bash \"$H\" verify >/dev/null"

# Skill relinking & third-party preservation
mkdir -p "$A/.agents/skills/demo-skill" "$A/.claude/skills/third-party-dir"
printf -- '---\nname: demo-skill\ndescription: demo\n---\n' > "$A/.agents/skills/demo-skill/SKILL.md"
printf 'keep\n' > "$A/.claude/skills/third-party-dir/README.md"
( cd "$A" && run_py .agents/tools/relink-skills.py ) >/dev/null 2>&1
check "relink-skills.py creates symlink for project skill" test -L "$A/.claude/skills/demo-skill"
check "relink-skills.py preserves unrelated third-party entry" test -f "$A/.claude/skills/third-party-dir/README.md"
( cd "$A" && run_py .agents/tools/relink-skills.py --check ) >/dev/null 2>&1
check "relink-skills.py --check passes" test "$?" = 0

echo "== 3. Hooks (--guard, --paths) & worktree.py lifecycle =="
git -C "$A" add -A && git -C "$A" commit -q -m "chore: install scaffold"
run_py -c 'import json,sys; print(json.dumps({"cwd":sys.argv[1],"tool_input":{"file_path":"README.md"}}))' "$A" \
  | run_py -X utf8 "$A/.agents/tools/hooks.py" --guard >"$work/guard.out" 2>&1
check "hooks.py --guard blocks primary worktree (exit 2)" test "$?" = 2
check "guard reports BLOCKED" grep -qF "trunk_edit_guard: BLOCKED" "$work/guard.out"

( cd "$A" && run_py .agents/tools/worktree.py new --type refactor demo-wt ) >"$work/wt-new.out" 2>&1
check "worktree.py new --type refactor succeeds" test "$?" = 0
WT="$A/.worktrees/demo-wt"
run_py -c 'import json,sys; print(json.dumps({"cwd":sys.argv[1],"tool_input":{"file_path":"README.md"}}))' "$WT" \
  | run_py -X utf8 "$A/.agents/tools/hooks.py" --guard >/dev/null 2>&1
check "hooks.py --guard allows linked worktree (exit 0)" test "$?" = 0

printf 'change\n' >> "$WT/README.md"
git -C "$WT" add README.md && git -C "$WT" commit -q -m "refactor: demo"
( cd "$A" && run_py .agents/tools/worktree.py "done" --dir "$WT" --no-push ) >/dev/null 2>&1
check "worktree.py done --no-push integrates and removes worktree" test "$?" = 0
check "worktree directory removed after done" test ! -e "$WT"

( cd "$A" && run_py .agents/tools/worktree.py new --type feat pr-wt ) >/dev/null 2>&1
( cd "$A" && run_py .agents/tools/worktree.py remove --dir "$A/.worktrees/pr-wt" --delete-branch ) >/dev/null 2>&1
check "worktree.py remove cleans PR worktree without merge" test "$?" = 0
check "pr-wt directory removed" test ! -e "$A/.worktrees/pr-wt"

echo "== 4. CLAUDE.md adoption without worktree support =="
L="$work/adopt-light"
init_repo "$L"
printf '# Existing Claude Contract\nKeep this prose.\n' > "$L/CLAUDE.md"
git -C "$L" add CLAUDE.md && git -C "$L" commit -q -m "add CLAUDE.md"
( cd "$L" && bash "$H" apply --no-worktree --no-conventions ) >/dev/null 2>&1
check "unguarded apply adopting CLAUDE.md exits 0" test "$?" = 0
check "AGENTS.md preserves CLAUDE.md prose" grep -qF "Keep this prose." "$L/AGENTS.md"
check "CLAUDE.md replaced with symlink" test -L "$L/CLAUDE.md"
check "--no-worktree omits worktree.py" test ! -e "$L/.agents/tools/worktree.py"
check "no-conventions omits .agents/conventions" test ! -e "$L/.agents/conventions"
# Staging the adopted symlink updates git index mode from 100644 to 120000 before verify.
git -C "$L" add AGENTS.md CLAUDE.md
check "unguarded verify passes after staging adopted symlink" bash -c "cd \"$L\" && bash \"$H\" verify >/dev/null"

echo "== 5. Subagent extensible schema & import =="
S="$work/subagent-ext"
init_repo "$S"
mkdir -p "$S/.claude/agents"
cat > "$S/.claude/agents/api-v2-reviewer.md" <<'EOF'
---
name: api-v2-reviewer
description: "Review API v2 changes"
tools: "Read, Grep"
permissionMode: "plan"
maxTurns: 8
---

Check API compatibility carefully.
EOF
( cd "$S" && bash "$H" apply --no-worktree ) >"$work/subagent-apply.out" 2>&1
check "apply with extensible hand-authored Claude agent exits 0" test "$?" = 0
check "apply leaves host-specific file alone" test ! -e "$S/.codex/agents/api-v2-reviewer.toml"
run_py "$IMPORTER" --repo "$S" >"$work/subagent-import.out" 2>&1
check "explicit import succeeds" test "$?" = 0
check "import adopts extensible Claude agent with digits in name" test -f "$S/.agents/subagents/api-v2-reviewer/metadata.json"
check "permissionMode preserved in projection" grep -qF 'permissionMode: "plan"' "$S/.claude/agents/api-v2-reviewer.md"
check "maxTurns preserved in projection" grep -qF 'maxTurns: 8' "$S/.claude/agents/api-v2-reviewer.md"
check "Codex projection generated" test -f "$S/.codex/agents/api-v2-reviewer.toml"
( cd "$S" && run_py .agents/tools/generate-subagents.py --check ) >/dev/null 2>&1
check "generate-subagents --check passes" test "$?" = 0
check "standalone importer helper exists" test -f "$IMPORTER"

echo "== 6. Preflight sub-suite =="
bash "$repo/scripts/tests/e2e-agent-scaffold-preflight.sh"
check "preflight sub-suite passed" test "$?" = 0

if [ "$fails" -eq 0 ]; then
  echo "OK: e2e-agent-scaffold passed"
  exit 0
fi
echo "FAIL: $fails e2e check(s) failed" >&2
exit 1
