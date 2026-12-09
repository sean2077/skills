# Harness Architecture

## Installed layout (`.agents/` SSOT)

```text
<repo>/
├── AGENTS.md                        # Canonical authority doc (only marker-bounded block is managed)
├── CLAUDE.md -> AGENTS.md           # Tracked relative real symlink (git mode 120000)
├── .gitattributes                   # Managed EOL header block + LF rules; project rules preserved
├── .editorconfig                    # Seeded only when absent (project-owned thereafter)
├── .gitignore                       # Managed ignore lines appended; project entries preserved
├── .claude/
│   ├── settings.json                # Merged PreToolUse/PostToolUse hooks (user hooks preserved)
│   ├── skills/<name> -> ../../.agents/skills/<name>
│   └── agents/<name>.md             # Generated subagent projections
├── .codex/
│   ├── hooks.json                   # Merged PreToolUse/PostToolUse hooks (user hooks preserved)
│   └── agents/<name>.toml           # Generated subagent projections
└── .agents/
    ├── skills/                      # Project-owned skills (SSOT; Codex reads natively)
    ├── subagents/                   # Project-owned subagents (SSOT)
    ├── conventions/                 # Managed generic guides (when conventions=on)
    └── tools/
        ├── hooks.py                 # Unified --guard, --budget, --paths runner
        ├── relink-skills.py         # Projects .agents/skills/* -> .claude/skills/*
        ├── generate-subagents.py    # Projects .agents/subagents/* -> Claude + Codex
        ├── worktree.py              # Worktree lifecycle (default profile only)
        └── release/                 # Release guide, reference, planner, extractor (when release=on)
```

All installed consumer tools are stdlib Python 3.8+ (no Bash runtime dependency in target repos). Third-party skills follow project-owned placement policy; `relink-skills.py` manages only links pointing into `../../.agents/skills/` and preserves unrelated entries.

## Profiles & feature toggles

| Switch | Values | Effect |
|---|---|---|
| `--profile` | `default` (fresh default), `light` | `default` installs `.agents/tools/worktree.py`, `.worktrees/`/`.agents/allow-trunk-edit` gitignores, and the PreToolUse primary-worktree edit guard. `light` omits all three. |
| `--conventions` / `--no-conventions` | `on` (fresh default) / `off` | Installs and routes `.agents/conventions/*.md` + `NOTICE.md`. |
| `--release` / `--no-release` | `off` (fresh default) / `on` | Installs and routes `.agents/tools/release/{README.md,reference.md,release-plan.py,extract-changelog.py}`. |

Settings are persisted in the single-line opening comment of the `AGENTS.md` managed block:
`<!-- agent-scaffold:start (managed; edit outside) profile=default conventions=on release=off -->`.

## One-shot migration from v1 scaffolds (`upgrade`)

Running `upgrade` migrates an existing v1 scaffold repository to v2 in a single atomic pass:
1. **Settings inference**: reads v1 `profile=` and `domains=` (compact or 3-line headers) or `.agents/scaffold.json` (plus existing `.agents/tools/release/`). `domains=none` maps to `conventions=off release=off`; `domains` containing `release` maps to `release=on`; explicit CLI flags override inference. Corrupt or conflicting `.agents/scaffold.json` fails closed until resolved or overridden.
2. **Contract & hooks**: rewrites `AGENTS.md` to the v2 managed block and replaces all legacy hook entries (`trunk_edit_guard.sh`, `authority_doc_budget.sh`, `hook-launcher.sh`, `hook-paths.py`, `python -c`, `alias.agent-scaffold-hook`) with `hooks.py` while keeping user hooks untouched.
3. **Clean retirement**: removes retired v1 scaffold files (`.agents/relink-skills.sh`, `.agents/symlink-manager.py`, `.agents/tools/worktree.sh`, `.agents/tools/hooks/*`, `.agents/conventions/{docs-reorganization,tools,environment}.md`, `.agents/scaffold.json`), removes obsolete v1 `.gitattributes`/`.gitignore` lines, and prunes empty directories. Symlinked targets are never deleted (fail closed).

## Authority documents & `CLAUDE.md` adoption

- **Adopting standalone `CLAUDE.md`**: if `AGENTS.md` is absent and `CLAUDE.md` is a regular non-symlink file, `apply`/`upgrade` copies `CLAUDE.md` byte-for-byte into `AGENTS.md`, appends the managed block, and replaces `CLAUDE.md` with a relative symlink to `AGENTS.md`. If both exist as regular files, preflight refuses with a projection conflict until merged manually.
- **Malformed markers**: duplicate, unclosed, or reversed `agent-scaffold:start`/`end` markers abort before any write.
- **Budget hook defaults (`hooks.py --budget`)**: warns (non-blocking) when root `AGENTS.md` exceeds `320` lines / `25600` chars or nested `AGENTS.md` exceeds `120` lines / `9600` chars. Override via `AUTHORITY_DOC_MAX_ROOT`, `AUTHORITY_DOC_MAX_NESTED`, `AUTHORITY_DOC_MAX_ROOT_CHARS`, and `AUTHORITY_DOC_MAX_NESTED_CHARS`.
- **Nested `AGENTS.md`**: create only for genuine local differences; include a parent pointer at top (e.g., `<!-- Parent: ../../AGENTS.md -->`).

## Workspace context & external worktrees

Resolve checkout context read-only before mutating:

```bash
git -C "$task" rev-parse --show-toplevel --git-dir --git-common-dir
git -C "$task" status --short --branch
git -C "$task" rev-parse HEAD
```

- When `--git-dir` differs from `--git-common-dir`, the checkout is a linked worktree (`hooks.py --guard` allows edits there regardless of directory name or `--profile`).
- Never symlink `.agents/` from a linked worktree back to the primary checkout: relative projections must follow the task branch's revision.
- Bare or multi-repo workspaces: scope scaffold operations strictly to the authorized repository; never initialize sibling repos or override an external worktree manager's lifecycle.
- `worktree.py` subcommands: `new <name> [--type <cc-type>] [--trunk <branch>]`, `done --dir <wt>` (local `--no-ff` merge + ff-only push + remove), `remove --dir <wt> [--delete-branch] [--force]` (PR/MR-merged or discarded worktrees), `cleanup --dir <abs-wt>` (empty unregistered `.worktrees/` residue), `release <ref>`, `list`.
