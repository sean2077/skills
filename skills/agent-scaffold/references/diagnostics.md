# Results and recovery

The default is one compact JSON object. Add `--verbose` for all checks and selected switches, or `--human` for text. Preview with `plan` only when needed. A clean preview returns `{"ok":true,"mode":"plan","action":"none"}`.

| Exit | Meaning |
|---|---|
| 0 | Completed. Size advisories are nonblocking. |
| 1 | A check failed or needs attention. Inspect the reported paths and effects. |
| 2 | Invalid input, preflight refusal or execution error. Inspect state before retrying a write. |
| 3 | Worktree cleanup pending. Earlier integration may have completed. |

- `apply` and `upgrade` verify the resulting assets. Check `verified`, `changes`, `errors` and `warnings`. Project guidance, working credentials and host trust require separate evidence.
- `prerequisite.hook-python` requires a working literal `python` on the hook PATH. Check `doctor` under the target environment. For symlink or locked-directory failures see [platform support](platform-support.md).
- Resolve conflicting files in their owning sources. Check the installed link and staged Git mode after adopting a tracked `CLAUDE.md`. Stage both source and link before independent verification.
- An unsupported managed header or old settings file requires an explicit clean replacement. Preserve project prose, local modifications and user hooks. Compare owned files to their known distribution before removing anything. Never delete a directory just to silence a conflict.
- For `authority.characters` inspect the reported project and managed counts. Shorten repeated guidance or link exceptional procedures. Preserve high-frequency commands.
- `worktree.py done` reports the merge, push and cleanup separately. Inspect remote state after errors, keep the task checkout on push failure, and retry only the remaining work. Never force a push to resolve a failed delivery.
