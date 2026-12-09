# Subagents (SSOT & Projection)

Author reusable project subagents once under `.agents/subagents/<name>/` and project them into `.claude/agents/<name>.md` and `.codex/agents/<name>.toml`.

## Source layout & naming

```text
.agents/subagents/<name>/
├── metadata.json
└── instructions.md
```

- **Name**: lowercase letters/digits separated by single hyphens (`^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$`), matching directory name and `metadata.json` `"name"`, excluding Windows reserved device names (`con`, `prn`, `aux`, `nul`, `com1`–`com9`, `lpt1`–`lpt9`) and case-insensitive collisions.
- **Ignored entries**: `.gitkeep`, `README.md`, and `_`-prefixed directories (e.g. `_draft/`).

## `metadata.json` schema

```json
{
  "name": "code-reviewer",
  "description": "Review changes for correctness, edge cases, and regressions.",
  "claude": {
    "tools": ["Read", "Grep", "Glob"],
    "model": "sonnet",
    "permissionMode": "plan"
  },
  "codex": {
    "model": "gpt-5.4",
    "model_reasoning_effort": "high",
    "sandbox_mode": "read-only",
    "nickname_candidates": ["Reviewer", "Auditor"]
  }
}
```

- Required top-level keys: `name`, `description`. Optional: `claude`, `codex`.
- **Extensible host fields**: inside `claude` and `codex`, string, boolean, integer, and string-list values are safely projected (e.g. Claude `tools`, `disallowedTools`, `model`, `permissionMode`, `maxTurns`, `skills`, `isolation`, `memory`, `background`; Codex `model`, `model_reasoning_effort`, `sandbox_mode`, `nickname_candidates`). Nested objects or reserved identity keys (`name`, `description`, `developer_instructions`) fail closed.
- `instructions.md` cannot contain `'''` (TOML multiline literal delimiter).

## Projection & CI drift check

```bash
python .agents/tools/generate-subagents.py          # write/update projections & prune stale generated files
python .agents/tools/generate-subagents.py --check  # exit 1 on drift or orphaned projections (CI)
```

Commit `.agents/subagents/<name>/` together with its generated `.claude/agents/<name>.md` and `.codex/agents/<name>.toml`. Never hand-edit generated files.

## Adopting hand-authored host agents

The skill-internal importer (`<skill-dir>/scripts/import-subagents.py`) runs automatically during `agent-scaffold apply` and `upgrade` (and preflights during `plan`):

- Generated projections (with the position-bound banner) are skipped; hand-authored `.claude/agents/<name>.md` and `.codex/agents/<name>.toml` files are merged into `.agents/subagents/<name>/` and re-projected.
- **Fail-closed conflict checks**: refuses adoption before any write if an `.agents/subagents/<name>/` source already exists, if filename != declared `name`, if Claude and Codex copies disagree on `description` or instructions, or if unsupported YAML/TOML structures (comments, nested tables, non-UTF-8 escapes) would be lost on projection.
- To adopt new hand-authored host agents later, run `agent-scaffold upgrade` (or `python <skill-dir>/scripts/import-subagents.py --repo <repo>`).
