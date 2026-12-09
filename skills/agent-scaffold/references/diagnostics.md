# Diagnostics & JSON Report Schema (v2)

## Exit codes

| Command | Exit `0` | Exit `1` | Exit `2` | Exit `3` |
|---|---|---|---|---|
| `plan` | Plan produced (inspect `ok` & `apply_mode`) | — | CLI/repo/manifest/marker/legacy-conflict error | — |
| `doctor` / `verify` | All checks passed (`ok: true`) | One or more `fail` / `attention` checks (`ok: false`) | CLI/repo/manifest/fatal error | — |
| `apply` / `upgrade` | Completed cleanly | — | Preflight attention, drift on `apply`, or error (no partial writes before preflight) | — |
| `worktree.py` | Completed cleanly | — | Refused / failed (no mutation before preflight) | Unregistered cleanup pending (Windows lock) |

## JSON report schema (`--json` on `plan`, `verify`, `doctor`)

```json
{
  "schema_version": 2,
  "scope": "harness-assets",
  "project_guidance": "not-assessed",
  "mode": "plan",
  "target": "/abs/path/to/repo",
  "profile": "default",
  "conventions": true,
  "release": false,
  "apply_mode": "apply",
  "ok": true,
  "checks": [
    {"id": "contract.agents", "status": "create", "path": "AGENTS.md", "fix": ""}
  ]
}
```

- `scope: "harness-assets"` and `project_guidance: "not-assessed"` distinguish asset checks from Phase 2 project-guidance readiness.
- `checks[].status`: `pass`, `fail`, `create`, `adopt`, `refresh`, `remove`, `present`, `attention`.
- `ok`: `true` iff no check has status `fail` or `attention`.

## Common check IDs & fixes

| Check ID | Meaning & resolution |
|---|---|
| `prerequisite.symlinks` | Real symlinks or Windows `core.symlinks=true` unavailable. See [Platform support](platform-support.md). |
| `prerequisite.hook-python` | Literal `python` (3.8+) missing from `PATH`. Host hooks invoke `python` directly; Claude Code treats exit `127` as fail-open. Install `python-is-python3` or add `python` to `PATH`. |
| `contract.agents` | Managed block missing, drifted, or malformed markers. Run `upgrade` (or fix broken markers first). |
| `projection.claude-md` / `projection.symlinks` | `CLAUDE.md` or `.claude/skills/*` conflict, placeholder, or non-`120000` mode. Merge conflicting files manually, then run `upgrade` or `python .agents/tools/relink-skills.py`. |
| `retired.<path>` / `retired-lines.<file>` | Obsolete v1 scaffold asset or deactivated feature file still present. Run `upgrade` for one-shot v1→v2 cleanup. |
| `host.claude-hooks` / `host.codex-hooks` | Managed hook entries missing, outdated (e.g. v1 `hook-paths.py`/`.sh`), or config file is invalid JSON / symlinked. Run `upgrade` (or repair invalid JSON/symlink first). |
| `eol.managed-attributes` / `eol.tracked-crlf` | Managed runtime files lack effective `eol=lf`, or tracked files have CRLF in index. See [Line endings](line-endings.md). |
| `projection.subagents` / `preflight.subagents` | Subagent drift or hand-authored conflict. Run `python .agents/tools/generate-subagents.py` or resolve conflicts before `upgrade`. |
| Corrupt / conflicting `.agents/scaffold.json` | Malformed legacy `.agents/scaffold.json` always fails closed — repair or delete it before retrying. When valid JSON conflicts with `AGENTS.md`, pass explicit `--conventions/--no-conventions` and `--release/--no-release` to `upgrade`. |
