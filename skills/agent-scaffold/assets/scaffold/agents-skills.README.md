# Project Skills (SSOT)

Project-specific skills live here — one directory per skill containing `SKILL.md` (and optional `references/`, `scripts/`, `assets/`).

- **Codex** reads `.agents/skills/` natively.
- **Claude Code** reads `.claude/skills/`, projected via relative symlinks.

After adding, renaming, or removing a skill directory, run:

```bash
python .agents/tools/relink-skills.py
```

Commit both `.agents/skills/<name>/` and the `.claude/skills/<name>` symlink. Directories prefixed with `_` (e.g. `_draft/`) are ignored by relinking. Third-party skills follow project-owned placement policy; unrelated entries in `.claude/skills/` are preserved.
