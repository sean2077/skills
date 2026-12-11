# Release conventions

Read only when selecting a version, preparing release notes, tagging, publishing, or verifying a release. Project release documentation wins on concrete tag format, version authorities, publisher, and completion boundary. Do not hand-edit files in `.agents/tools/release/`; they are refreshed by `agent-scaffold upgrade`.

For ecosystem version-file tables, prerelease promotion walkthroughs, or changelog-backed CI adoption, read [reference.md](reference.md).

## Invariants

- **Honor explicit versions**: keep a valid user-supplied target; infer a bump only when none was given. Surface mismatches, but do not reopen an explicit choice.
- **Plan before mutating**: resolve base, target, workflow, and version authorities before editing release files.
- **Clean release line**: release from a clean, attached approved branch/worktree with no active Git operation (merge, rebase, cherry-pick, revert, bisect, sequencer). Supply `--release-branch <name>` from project policy; never guess it from the remote default branch.
- **Preserve repository contracts**: keep the project's exact tag format (`vX.Y.Z`, `X.Y.Z`, `release-X.Y.Z`), release-note authority, and publisher. Never invent a root `CHANGELOG.md`, forge release, or CI redesign without authorization.
- **Align identities and never move tags**: keep package manifests semantically aligned with the tag (including prerelease suffixes); never move, replace, or recreate an existing tag.
- **Verify the real completion boundary**: a commit, pushed tag, CI run, registry package, and forge release are distinct states. Treat a pushed tag as terminal only when project policy explicitly says so.

## Workflow

1. **Inspect policy and fetch tags**: check release docs, remotes, version sources, tag format, changelog/notes owner, signing rules, and CI workflows; fetch tags before selecting a base.
2. **Run the read-only analyzer** (Python 3.8+):
   ```bash
   python .agents/tools/release/release-plan.py --repo <repo-root> --json [--target <tag>] [--release-branch <name>] [--tag-prefix <prefix>]
   ```
   - Exit `0` (`status: analyzed`) means local SemVer calculation completed; repository policy and authorization remain caller-verified (`release_policy: not_verified`).
   - Exit `1` (`attention`) must be resolved before mutation; exit `2` is an error.
   - Check `other_format_tags` against project policy; use `--tag-prefix ""` for unprefixed `X.Y.Z` or `--tag-prefix <prefix>` for custom prefixes.
   - Pre-1.0 (`0.y.z`) breaking changes require explicit confirmation before jumping to `1.0.0`.
3. **Update version files and release notes**:
   - Synchronize authoritative package manifests (see [reference.md](reference.md#version-file-sync)). Skip if the repo has no version files.
   - Build notes from `release_notes_base..HEAD` using the project's release-note owner (committed changelog, fragments, workflow-generated, or temporary notes file). For stable promotion after prereleases, consolidate from the previous stable tag (see [reference.md](reference.md#prerelease-promotion)). Obtain the release date from the environment.
4. **Gate, commit, tag, and push**:
   - Run repository release gates. Stage only release files, check `git diff --cached --check` and status, commit with the project convention (e.g., `release: <exact-tag>`), and confirm a clean tree.
   - Create the required signed or annotated tag matching the workflow's accepted pattern. Push the release branch and tag without `--force`.
5. **Observe or run publication**:
   - **Tag-only / external handoff**: stop after verifying remote branch + peeled tag and record the handoff.
   - **Tag-triggered workflow**: wait for CI and verify every output it owns; never race it with a manual publisher.
   - **Changelog-backed CI**: extract notes strictly via `extract-changelog.py` before publication; never fall back to generated notes on extractor failure.
   - **Project-owned direct publisher / direct forge release**: run the established command (`gh release create <exact-tag> --title <exact-tag> --notes-file <path> --verify-tag` only when the forge is the established surface and no workflow owns it).
6. **Verify and report**: confirm the release commit is reachable from the remote release line, local and remote tags peel to that commit, and every downstream surface owned by the boundary matches (CI status, version/artifact identity, forge release non-draft/prerelease state and body). Report partial failures explicitly instead of collapsing a pushed tag into "released."

## Manual bump rules (fallback when analyzer does not apply)

Check `git status --long --branch` (confirm clean + no active Git operation), verify HEAD history is not truncated at a shallow boundary, and rank HEAD-reachable tags by SemVer 2.0.0 precedence (never `git tag --sort=version:refname` or `sort -V`).

| Signal in subjects or bodies (`<base>..HEAD`) | Bump |
|---|---|
| `!:` before subject colon or uppercase `BREAKING CHANGE:` / `BREAKING-CHANGE:` footer | MAJOR |
| `feat:` / `feat(scope):` (case-insensitive type) | MINOR |
| `fix:`, `perf:`, `refactor:`, `docs:`, `chore:`, `test:`, `build:`, `style:`, `ci:` | PATCH |

Default to stable releases. Cut numbered prereleases only when requested: `-alpha.1` → `-beta.1` → `-rc.1` → final.
