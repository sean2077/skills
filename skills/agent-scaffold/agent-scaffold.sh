#!/usr/bin/env bash
# agent-scaffold.sh — install, plan, verify, or upgrade the v2 Agent harness.
#
# Usage:
#   bash agent-scaffold.sh <apply|upgrade|plan|verify|doctor> [flags]
#
# Requires git, Python 3.8+, and real symlinks. You may also invoke
# `python <skill-dir>/scripts/harness-core.py <mode> [flags]` directly.
set -euo pipefail

SKILL_DIR="$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CORE="$SKILL_DIR/scripts/harness-core.py"

python_compatible() {
  PYTHONUTF8=1 "$@" -c \
    'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3, 8) else 1)' \
    >/dev/null 2>&1
}

PYTHON_CMD=()
if [[ -n "${PYTHON_BIN:-}" ]]; then
  if python_compatible "$PYTHON_BIN"; then
    PYTHON_CMD=("$PYTHON_BIN")
  else
    printf '[harness] ABORT: PYTHON_BIN=%s is not a working Python 3.8+ interpreter\n' "$PYTHON_BIN" >&2
    exit 2
  fi
elif python_compatible python; then
  PYTHON_CMD=(python)
elif python_compatible python3; then
  PYTHON_CMD=(python3)
elif python_compatible py -3; then
  PYTHON_CMD=(py -3)
else
  printf '[harness] ABORT: python 3.8+ is required (set PYTHON_BIN, or install python/python3/py -3)\n' >&2
  exit 2
fi

PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 exec "${PYTHON_CMD[@]}" "$CORE" "$@"
