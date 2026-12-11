#!/usr/bin/env bash
# check-agent-scaffold.sh — static quality gate for the agent-scaffold v2 skill.
#
# Usage: bash scripts/check-agent-scaffold.sh [-h|--help]
# Checks syntax, LF/executable contracts, manifest validity, host hook wiring,
# runtime invariants, and this repository's dogfooded v2 copies.
# Exit 0 clean, 1 on any failed invariant. Requires bash, git, and Python 3.8+.
set -uo pipefail

usage() { sed -n '2,7p' "$0" | sed 's/^# //; s/^#$//'; exit "${1:-0}"; }
case "$#" in
  0) ;;
  1) case "$1" in -h|--help) usage 0 ;; *) usage 2 ;; esac ;;
  *) usage 2 ;;
esac

repo="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
skill="$repo/skills/agent-scaffold"
core="$skill/scripts/harness-core.py"
fails=0
fail() { printf 'FAIL: %s\n' "$*"; fails=$((fails + 1)); }

[ -d "$skill" ] || { echo "agent-scaffold skill not present -- nothing to check"; exit 0; }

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
[ -n "$PY" ] || { fail "python 3.8+ unavailable (required by agent-scaffold)"; exit 1; }
run_py() {
  # shellcheck disable=SC2086
  PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 $PY "$@"
}

for entrypoint in \
  "$repo/scripts/e2e-agent-scaffold.sh" \
  "$repo/scripts/tests/e2e-agent-scaffold-preflight.sh"; do
  [ -f "$entrypoint" ] || continue
  bash "$entrypoint" --not-a-real-option >/dev/null 2>&1
  [ "$?" = 2 ] || fail "unknown option does not exit 2: ${entrypoint#"$repo"/}"
  bash "$entrypoint" --help --not-a-real-option >/dev/null 2>&1
  [ "$?" = 2 ] || fail "help masks an unknown option: ${entrypoint#"$repo"/}"
done

if ! run_py "$core" assets validate >/dev/null 2>&1; then
  fail "managed-assets manifest is invalid or references a missing source"
fi

while IFS= read -r file; do
  bash -n "$file" 2>/dev/null || fail "bash syntax error: ${file#"$repo"/}"
  [ -n "$(tr -dc '\015' < "$file")" ] \
    && fail "CRLF line endings -- must be LF: ${file#"$repo"/}"
done < <(find "$skill" -type f -name '*.sh' -print)

while IFS= read -r file; do
  run_py -c 'import ast,sys; ast.parse(open(sys.argv[1], encoding="utf-8").read())' "$file" 2>/dev/null \
    || fail "python syntax error: ${file#"$repo"/}"
  [ -n "$(tr -dc '\015' < "$file")" ] \
    && fail "CRLF line endings -- must be LF: ${file#"$repo"/}"
done < <(find "$skill" -type f -name '*.py' -print)

# Consumer runtime must ship zero Bash scripts.
if [ -n "$(find "$skill/assets/runtime" -type f -name '*.sh' -print)" ]; then
  fail "consumer assets/runtime must be pure Python (found .sh file)"
fi

if grep -En '(^|[^[:alnum:]_])(declare|local)[[:space:]]+-A|(^|[^[:alnum:]_])(mapfile|readarray)([^[:alnum:]_]|$)' \
    "$skill/agent-scaffold.sh" >/dev/null 2>&1; then
  fail "Bash 4-only construct found in agent-scaffold.sh"
fi

# Verify executable git mode for tracked entrypoint and executable copy assets.
check_exec_mode() {
  local rel="$1" label="$2"
  local mode
  mode="$(git -C "$repo" ls-files -s -- ":(literal)$rel" | awk 'NR==1{print $1}')"
  if [ "$mode" != 100755 ]; then
    fail "git mode is ${mode:-untracked}, expected 100755: $rel ($label)"
  fi
}
check_exec_mode "skills/agent-scaffold/agent-scaffold.sh" "entrypoint"
all_assets=""
if ! all_assets="$(run_py "$core" assets list)"; then
  fail "harness-core.py assets list failed"
else
  while IFS=$'\t' read -r id source _target strategy executable; do
    [ -n "$id" ] || continue
    executable="${executable%$'\r'}"
    [ "$strategy" = copy ] || continue
    [ "$executable" = 1 ] || continue
    check_exec_mode "skills/agent-scaffold/$source" "$id"
  done <<< "$all_assets"
fi

# Host-specific hook wiring invariants.
claude_config="$skill/assets/host/claude.settings.json"
codex_config="$skill/assets/host/codex.hooks.json"

# shellcheck disable=SC2016
grep -qF 'python -X utf8 \"${CLAUDE_PROJECT_DIR}/.agents/tools/hooks.py\" --guard' "$claude_config" \
  || fail "claude.settings.json does not anchor --guard on \${CLAUDE_PROJECT_DIR}/.agents/tools/hooks.py"
# shellcheck disable=SC2016
grep -qF 'python -X utf8 \"${CLAUDE_PROJECT_DIR}/.agents/tools/hooks.py\" --budget' "$claude_config" \
  || fail "claude.settings.json does not anchor --budget on \${CLAUDE_PROJECT_DIR}/.agents/tools/hooks.py"
if grep -qE '\$\{[A-Za-z_][A-Za-z0-9_]*:-' "$claude_config"; then
  fail "claude.settings.json uses bash \${VAR:-default}"
fi

grep -qF 'python -X utf8 .agents/tools/hooks.py --guard' "$codex_config" \
  || fail "codex.hooks.json does not invoke .agents/tools/hooks.py --guard"
grep -qF 'python -X utf8 .agents/tools/hooks.py --budget' "$codex_config" \
  || fail "codex.hooks.json does not invoke .agents/tools/hooks.py --budget"
if grep -qF '$' "$codex_config"; then
  fail "codex.hooks.json contains a \$ expansion"
fi

for config in claude.settings.json codex.hooks.json; do
  file="$skill/assets/host/$config"
  if grep -Eq 'python -X utf8 -c |alias\.agent-scaffold-hook|"command": "bash ' "$file"; then
    fail "$config uses a retired shell/alias/python-c hook launcher"
  fi
done

# Template structural anchors.
harness_template="$skill/assets/scaffold/AGENTS.harness.md"
for marker in \
  '<!-- agent-scaffold:worktree:start -->' \
  '<!-- agent-scaffold:conventions:start -->' \
  '<!-- agent-scaffold:release:start -->' \
  '## Agent Harness' \
  '### Session and task context' \
  '### Authority documents (hard rules)' \
  '### Project terminology (hard rule)' \
  '### Sources and projections'; do
  grep -qF "$marker" "$harness_template" \
    || fail "AGENTS.harness.md lost required anchor: $marker"
done

# Runtime behavioral invariants.
worktree_helper="$skill/assets/runtime/worktree.py"
grep -qF 'removed clean detached release worktree' "$worktree_helper" \
  || fail "worktree.py lost guarded detached-release cleanup"
grep -qF 'symbolic-ref' "$worktree_helper" \
  || fail "worktree.py no longer derives default trunk from primary worktree"
grep -qF 'agentScaffoldTrunk' "$worktree_helper" \
  || fail "worktree.py no longer records branch trunk"
if grep -qF 'git worktree remove --force' "$worktree_helper" >/dev/null 2>&1; then
  fail "worktree.py suggests force-removing worktrees"
fi

hooks_runtime="$skill/assets/runtime/hooks.py"
grep -qF 'active trunk branch' "$hooks_runtime" \
  || fail "hooks.py lost dynamic active-trunk diagnostics"

relink_runtime="$skill/assets/runtime/relink-skills.py"
grep -qF 'agent-scaffold-link-' "$relink_runtime" \
  || fail "relink-skills.py lost unique temporary link names"
if grep -qF 'shutil.rmtree(path)' "$relink_runtime" >/dev/null 2>&1; then
  fail "relink-skills.py recursively removes an untrusted projection path"
fi

if grep -Eq '<init\|retrofit|(^|[^[:alnum:]_])(init|retrofit)([^[:alnum:]_]|$).*Mode|Modes:.*(init|retrofit)' \
    "$skill/SKILL.md" "$skill/agent-scaffold.sh"; then
  fail "retired init/retrofit command surface remains"
fi

[ -f "$repo/CONTEXT.md" ] || fail "dogfood project terminology source missing: CONTEXT.md"
grep -qE '\]\((\./)?CONTEXT\.md\)' "$repo/AGENTS.md" \
  || fail "dogfood AGENTS.md no longer declares CONTEXT.md as the terminology source"

# Dogfood parity via the single-process v2 verifier + exact copy check.
if [ -d "$repo/.agents/tools" ]; then
  dogfood_assets=""
  if ! dogfood_assets="$(run_py "$core" assets list --target "$repo")"; then
    fail "harness-core.py assets list --target failed"
  else
    while IFS=$'\t' read -r id source target strategy _executable; do
      [ -n "$id" ] || continue
      [ "$strategy" = copy ] || continue
      installed="$repo/$target"
      bundled="$skill/$source"
      if [ ! -f "$installed" ]; then
        fail "dogfood harness file missing: $target (run agent-scaffold upgrade)"
      elif ! cmp -s "$bundled" "$installed"; then
        fail "dogfood drift: $target differs from $source"
      fi
    done <<< "$dogfood_assets"
  fi

  if ! run_py "$core" verify --repo "$repo" >/dev/null 2>&1; then
    fail "dogfood repository failed 'harness-core.py verify' (run agent-scaffold upgrade)"
  fi
fi

if [ "$fails" -eq 0 ]; then
  echo "OK: agent-scaffold checks passed"
  exit 0
fi
echo "FAIL: $fails agent-scaffold check(s) failed"
exit 1
