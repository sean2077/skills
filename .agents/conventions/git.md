<!-- agent-scaffold managed convention guide; project docs win where more specific -->
# Commits & Delivery

- **Scope commits tightly**: stage only hunks belonging to the task (`git add -p` when needed); preserve unrelated staged and unstaged changes in the index and working tree.
- **Follow repository commit conventions**: match existing commit style (e.g., Conventional Commits), sign-off/trailer rules, and branch/PR policies; never add `Co-Authored-By` trailers unless project policy requires them.
- **Recheck after hooks**: if pre-commit or commit-msg hooks run, inspect `git status` and `git show --stat HEAD` to confirm no unexpected files were staged or left dirty.
- **Separate delivery authorities**: a local commit does not authorize `git push`, opening/merging a PR, rewriting shared history (`--force`, amend/rebase pushed commits), tagging, or publishing a release. Confirm authorization for each boundary.
- **Verify and report honestly**: report commit hash, branch, and actual checks run; never claim a remote push, PR, CI run, or release succeeded without observing it.
