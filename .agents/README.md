# Maintaining the Agent harness

Follow the target checkout's authority documents. Run these commands from its root. Preserve project-specific files and host settings. Commit sources and projections together.

| Change | Action |
|---|---|
| Add, rename or remove a project skill directory under `.agents/skills/` | `python .agents/tools/relink-skills.py` reconciles relative Claude links. Codex reads the source. Content edits need no relink. |
| Edit shared subagents under `.agents/subagents/<name>/` | Edit `metadata.json` and `instructions.md`. Run `python .agents/tools/generate-subagents.py` for Claude Markdown and Codex TOML. Leave host-only files alone unless explicitly adopting them with the catalog importer. |
| Check either projection | Append `--check` to the appropriate command. Restore tracked symlinks with Git after resolving local edits. |
| Refresh managed files | Use the catalog's `agent-scaffold upgrade`. Preserve custom guidance outside the managed block. Review host trust and changed hook definitions separately. |

Keep one owner per worktree. Switching directories leaves session permissions and loaded instructions unchanged. Give peers the target path and revision. When worktrees are enabled, run `python .agents/tools/worktree.py remove --dir <path>` from outside for merged PRs or authorized discards. Use `cleanup` only for an empty, unregistered residue after releasing locks.

Test and terminology guidance adapted from Matt Pocock's skills. See [the MIT notice](NOTICE.md).
