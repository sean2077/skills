#!/usr/bin/env bash
# e2e-agent-scaffold-preflight.sh — fail-closed preflight and subagent-import suite for v2.
#
# Usage: bash scripts/tests/e2e-agent-scaffold-preflight.sh [-h|--help]
# Exit 0 = all checks passed, 1 = failure. Needs git, bash, and Python 3.8+.
set -uo pipefail

usage() { sed -n '2,5p' "$0" | sed 's/^# //; s/^#$//'; exit "${1:-0}"; }
case "$#" in
  0) ;;
  1) case "$1" in -h|--help) usage 0 ;; *) usage 2 ;; esac ;;
  *) usage 2 ;;
esac

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
H="$repo/skills/agent-scaffold/agent-scaffold.sh"
IMPORTER="$repo/skills/agent-scaffold/scripts/import-subagents.py"
GEN="$repo/skills/agent-scaffold/assets/runtime/generate-subagents.py"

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

work="$(mktemp -d "${TMPDIR:-/tmp}/agent-scaffold-preflight.XXXXXX")" \
  || { echo "mktemp failed" >&2; exit 1; }
trap 'rm -rf -- "$work"' EXIT

init_repo() {
  local dir="$1"
  mkdir -p "$dir"
  git -C "$dir" init -q -b main
  git -C "$dir" config user.email "preflight@example.invalid"
  git -C "$dir" config user.name "Preflight"
  git -C "$dir" config core.symlinks true
  git -C "$dir" commit -q --allow-empty -m "init"
}

echo "== 1. Generator CLI guards =="
G="$work/gen-cli"
mkdir -p "$G"
run_py "$GEN" --help --bogus >/dev/null 2>&1
check "generator --help does not mask unknown option" test "$?" = 2
run_py "$GEN" --bogus >/dev/null 2>&1
check "generator unknown option exits 2" test "$?" = 2

echo "== 2. Malformed AGENTS.md markers fail before mutation =="
B="$work/bad-markers"
init_repo "$B"
printf '# Keep\n\n<!-- agent-scaffold:start -->\nUSER_TAIL\n' > "$B/AGENTS.md"
git -C "$B" add AGENTS.md && git -C "$B" commit -q -m "bad markers"
before="$(git -C "$B" hash-object AGENTS.md)"
( cd "$B" && bash "$H" plan ) >"$work/bad-plan.out" 2>&1
check "plan exits 2 on malformed markers" test "$?" = 2
check "plan explains malformed markers" grep -qF "malformed agent-scaffold markers" "$work/bad-plan.out"
( cd "$B" && AGENT_SCAFFOLD_TEST_DENY_SYMLINKS=1 bash "$H" upgrade ) >"$work/bad-up.out" 2>&1
check "upgrade exits 2 before doctor" grep -qF "malformed agent-scaffold markers" "$work/bad-up.out"
check "AGENTS.md untouched" test "$(git -C "$B" hash-object AGENTS.md)" = "$before"
check "no .agents created on failure" test ! -e "$B/.agents"

echo "== 3. Invalid hook JSON fails closed before symlink probe =="
for case_name in syntax root hooks-list bad-cmd nan overflow surrogate; do
  J="$work/bad-hook-$case_name"
  init_repo "$J"
  mkdir -p "$J/.claude" "$J/.codex"
  case "$case_name" in
    syntax)     printf '{"hooks":' > "$J/.claude/settings.json" ;;
    root)       printf '[]\n' > "$J/.codex/hooks.json" ;;
    hooks-list) printf '{"hooks":[]}\n' > "$J/.codex/hooks.json" ;;
    bad-cmd)    printf '{"hooks":{"PreToolUse":[{"matcher":"Edit","hooks":[{"type":"command","command":[]}]}]}}\n' > "$J/.claude/settings.json" ;;
    nan)        printf '{"x":NaN}\n' > "$J/.codex/hooks.json" ;;
    overflow)   printf '{"x":1e9999}\n' > "$J/.codex/hooks.json" ;;
    surrogate)  printf '{"label":"\\ud800"}\n' > "$J/.claude/settings.json" ;;
  esac
  git -C "$J" add . && git -C "$J" commit -q -m "bad hook"
  ( cd "$J" && AGENT_SCAFFOLD_TEST_DENY_SYMLINKS=1 bash "$H" apply ) >"$work/bad-$case_name.out" 2>&1
  rc=$?
  check "$case_name exits 2" test "$rc" = 2
  check "$case_name stops before symlink probe" bash -c "! grep -qF 'symlink capability denied' \"$work/bad-$case_name.out\""
  check "$case_name prints no traceback" bash -c "! grep -qF 'Traceback' \"$work/bad-$case_name.out\""
  check "$case_name leaves repo clean" test -z "$(git -C "$J" status --porcelain)"
done

echo "== 4. Subagent importer fail-closed checks =="
D="$work/divergent"
init_repo "$D"
mkdir -p "$D/.claude/agents" "$D/.codex/agents"
printf -- '---\nname: dual\ndescription: shared\n---\n\nCLAUDE_BODY\n' > "$D/.claude/agents/dual.md"
printf 'name = "dual"\ndescription = "shared"\ndeveloper_instructions = "CODEX_BODY"\n' > "$D/.codex/agents/dual.toml"
run_py "$IMPORTER" --repo "$D" >"$work/div.out" 2>&1
check "divergent dual-host instructions fail" test "$?" != 0
check "divergent error explains conflict" grep -qF "different instructions" "$work/div.out"
check "divergent writes no SSOT" test ! -e "$D/.agents/subagents"

T="$work/codex-table"
init_repo "$T"
mkdir -p "$T/.codex/agents"
printf 'name = "rich"\ndescription = "d"\ndeveloper_instructions = "body"\n[mcp_servers.docs]\ncommand = "x"\n' > "$T/.codex/agents/rich.toml"
run_py "$IMPORTER" --repo "$T" >"$work/table.out" 2>&1
check "unsupported Codex TOML table fails closed" test "$?" != 0
check "TOML table error names field" grep -qF "mcp_servers.docs" "$work/table.out"
check "TOML table writes no SSOT" test ! -e "$T/.agents/subagents"

M="$work/name-mismatch"
init_repo "$M"
mkdir -p "$M/.codex/agents"
printf 'name = "other"\ndescription = "d"\ndeveloper_instructions = "body"\n' > "$M/.codex/agents/file-name.toml"
run_py "$IMPORTER" --repo "$M" >"$work/mismatch.out" 2>&1
check "filename/name mismatch fails closed" test "$?" != 0
check "mismatch rename error names declared filename" grep -qF "other.toml" "$work/mismatch.out"
check "mismatch writes no SSOT" test ! -e "$M/.agents/subagents"

# Atomicity: existing subagent failing Codex render (triple single-quotes) blocks new imports BEFORE any write
AT="$work/atomic-import"
init_repo "$AT"
mkdir -p "$AT/.agents/subagents/broken" "$AT/.claude/agents"
printf '{"name":"broken","description":"d"}\n' > "$AT/.agents/subagents/broken/metadata.json"
printf "Contains ''' triple quotes\n" > "$AT/.agents/subagents/broken/instructions.md"
printf -- '---\nname: fresh\ndescription: "valid agent"\n---\n\nClean body.\n' > "$AT/.claude/agents/fresh.md"
run_py "$IMPORTER" --repo "$AT" >"$work/atomic.out" 2>&1
check "broken existing subagent fails importer before writing new SSOT" test "$?" != 0
check "no partial fresh SSOT written on existing-agent render failure" test ! -e "$AT/.agents/subagents/fresh"

# Leading-zero ints and invalid TOML array escape rejected
LZ="$work/leading-zero"
init_repo "$LZ"
mkdir -p "$LZ/.codex/agents"
printf 'name = "bad-int"\ndescription = "d"\nmax_turns = 0123\ndeveloper_instructions = "body"\n' > "$LZ/.codex/agents/bad-int.toml"
run_py "$IMPORTER" --repo "$LZ" >/dev/null 2>&1
check "leading-zero integer in Codex TOML fails closed" test "$?" != 0

EA="$work/bad-array-escape"
init_repo "$EA"
mkdir -p "$EA/.codex/agents"
printf 'name = "bad-arr"\ndescription = "d"\nnickname_candidates = ["a\\/b"]\ndeveloper_instructions = "body"\n' > "$EA/.codex/agents/bad-arr.toml"
run_py "$IMPORTER" --repo "$EA" >/dev/null 2>&1
check "illegal TOML escape in string array fails closed" test "$?" != 0

echo "== 5. Symlinked hook config, CLAUDE.md conflict/placeholder, invalid PYTHON_BIN, denied symlinks =="
SL="$work/symlink-hook"
init_repo "$SL"
mkdir -p "$SL/.claude"
printf '{}\n' > "$work/outside-settings.json"
run_py -c 'import os,sys; os.symlink(sys.argv[1], sys.argv[2])' "$work/outside-settings.json" "$SL/.claude/settings.json"
( cd "$SL" && bash "$H" apply ) >"$work/sl.out" 2>&1
check "symlinked hook config exits 2" test "$?" = 2
check "symlinked hook config explains rejection" grep -qF "symlinked or non-regular hook configs are unsupported" "$work/sl.out"

# Explicit invalid PYTHON_BIN must fail closed (never silently fall back)
( PYTHON_BIN="$work/no-such-python-bin" bash "$H" --help ) >/dev/null 2>&1
check "invalid explicit PYTHON_BIN fails closed (exit 2)" test "$?" = 2

# Denied symlink doctor leaves repo untouched
DN="$work/deny-sym"
init_repo "$DN"
( cd "$DN" && AGENT_SCAFFOLD_TEST_DENY_SYMLINKS=1 bash "$H" apply ) >/dev/null 2>&1
check "denied symlinks exits 2" test "$?" = 2
check "denied symlinks leaves repo clean" test -z "$(git -C "$DN" status --porcelain)"

# CLAUDE.md conflict alongside AGENTS.md refuses; placeholder materializes cleanly
CC="$work/claude-conflict"
init_repo "$CC"
printf '# Agents\n' > "$CC/AGENTS.md"
printf '# Different Claude\n' > "$CC/CLAUDE.md"
git -C "$CC" add . && git -C "$CC" commit -q -m "both files"
( cd "$CC" && bash "$H" apply ) >/dev/null 2>&1
check "conflicting CLAUDE.md + AGENTS.md exits 2" test "$?" = 2
check "conflicting CLAUDE.md untouched" grep -qF "Different Claude" "$CC/CLAUDE.md"

printf 'AGENTS.md\n' > "$CC/CLAUDE.md"
( cd "$CC" && bash "$H" apply --profile light ) >/dev/null 2>&1
check "placeholder CLAUDE.md materializes cleanly" test "$?" = 0
check "placeholder CLAUDE.md is now a real symlink" test -L "$CC/CLAUDE.md"

if [ "$fails" -eq 0 ]; then
  echo "OK: e2e-agent-scaffold-preflight passed"
  exit 0
fi
echo "FAIL: $fails preflight check(s) failed" >&2
exit 1
