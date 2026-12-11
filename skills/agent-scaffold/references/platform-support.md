# Platform Support (Windows, Symlinks, Worktree Locks & Checkpoints)

## Real symlinks on Windows

`agent-scaffold` requires real relative OS symlinks (`CLAUDE.md -> AGENTS.md` and `.claude/skills/<name> -> ../../.agents/skills/<name>`) tracked with Git mode `120000`. It never degrades to file copies.

1. Enable **Windows Developer Mode** (Settings → System → For developers) or run with `SeCreateSymbolicLinkPrivilege`, then restart your shell.
2. Enable Git symlinks globally and remove any repo-local `false` override:
   ```bash
   git config --global core.symlinks true
   git config --local --unset core.symlinks 2>/dev/null || true
   git config --show-origin --get core.symlinks
   ```
3. Verify with `bash <skill-dir>/agent-scaffold.sh doctor`.

### Repairing mode-`120000` text placeholders

If a repo was cloned before `core.symlinks=true`, Git wrote plain files containing target text (e.g. `AGENTS.md`). Repair them:

```bash
git config --local core.symlinks true
rm -f CLAUDE.md
git checkout -- CLAUDE.md
python .agents/tools/relink-skills.py
```

If a regular file was accidentally committed as `100644` instead of `120000`, remove the file, recreate it via `relink-skills.py` / `agent-scaffold upgrade`, and stage the mode change cleanly.

## Windows locked-directory worktree cleanup

On Windows, any process whose current directory (`SetCurrentDirectory`) is inside `.worktrees/<name>` prevents directory removal — and a child `cd` or `git -C` **cannot** release the parent shell or IDE terminal's directory handle. In PowerShell, `Set-Location` also does not always update `[Environment]::CurrentDirectory` unless updated or the process exits.

- `worktree.py done` and `remove` run a Win32 `CreateFileW` delete-access preflight **before** merging, pushing, or unregistering, refusing with exit `2` if the target is locked or the caller is inside it.
- If Git unregisters a worktree but directory removal still fails (exit `3`, **cleanup pending**):
  1. Completed merges/pushes remain intact and the local branch is kept for safety.
  2. Close or move the owning shell/session out of `.worktrees/<name>` (in PowerShell, also ensure `[Environment]::CurrentDirectory` is outside the target).
  3. Run `cleanup` from the primary checkout (idempotent; removes only an empty, unregistered, plain direct child of `.worktrees/` — never symlinks, NTFS junctions, or non-empty dirs):
     ```bash
     python .agents/tools/worktree.py cleanup --dir "<absolute-path-to-.worktrees/name>"
     ```
  4. Delete any retained merged branch manually (`git branch -d <branch>`) if desired.

## Claude Code `/rewind` checkpoint limitation

Claude Code checkpoints do not reliably restore real symlinks or mode-`120000` entries. After a `/rewind` or interrupted edit, restore symlinks with Git (`git checkout -- CLAUDE.md .claude/skills`) and re-verify with `python .agents/tools/relink-skills.py --check`.
