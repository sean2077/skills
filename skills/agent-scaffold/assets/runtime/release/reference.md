# Release reference (on-demand)

Read only the section needed for version-file synchronization, prerelease promotion, changelog-backed CI adoption or manual version calculation.

## Version-file sync

Align package manifests with the exact published identity (never publish a prerelease tag from a final version manifest). Ecosystem tools sync files only — they do not own the release commit, tag, or push, and must not widen into dependency upgrades.

| Ecosystem | Prerelease (`1.2.0-beta.1`) | Final (`1.2.0`) | Coupled files / bounded update |
|---|---|---|---|
| Node (npm) | `1.2.0-beta.1` | `1.2.0` | Inspect `preversion`/`version`/`postversion` first. If unneeded, run `npm version <ver> --no-git-tag-version --ignore-scripts` and verify `package.json` + `package-lock.json` versions match. |
| Rust | `1.2.0-beta.1` | `1.2.0` | Update `[workspace.package].version` if inherited, else `[package].version`. With existing `Cargo.lock`, run `cargo update --workspace && cargo metadata --locked --format-version 1`. |
| Python | PEP 440: `alpha.N`→`aN`, `beta.N`→`bN`, `rc.N`→`rcN` | `1.2.0` | Update static version field or follow dynamic-versioning config. Stop if an unmapped label (e.g. `canary.1`) has no documented mapping; never guess `.devN`. |
| C/C++ (CMake) | Numeric `VERSION 1.2.0` + separate suffix `beta.1` | Clear suffix | Stop and ask if no suffix mechanism exists for prerelease artifacts. |
| Generic `VERSION` | `1.2.0-beta.1` (or documented format) | `1.2.0` | Regenerate any declared version mirrors via their owning command. |

Monorepo / multi-package repos with independent version lines must use per-package or dedicated monorepo tooling rather than a single repo-wide tag.

## Prerelease promotion

When promoting to stable `<prefix>X.Y.Z` after same-`X.Y.Z` prereleases (`-alpha.N`, `-beta.N`, `-rc.N`):

- **`release_notes_base`**: previous HEAD-reachable stable tag (or repo root if none), skipping same-`X.Y.Z` prereleases so final notes cover the whole span once. If equal-precedence previous-stable tags resolve to different commits, stop and resolve ambiguity before continuing.
- **Manifests**: rewrite prerelease manifest values (`1.2.0-rc.2` / `1.2.0rc2`) to final `1.2.0` (CMake clears suffix).
- **Committed changelog**: replace the same-`X.Y.Z` prerelease sections with one consolidated stable section covering `previous-stable..HEAD` (preserving existing format and order). Cutting another prerelease (`-rc.2`) appends instead of consolidating.

## Committed changelog & fail-closed extraction

Create a committed changelog only when project policy, the user, or a publication consumer requires one. Fallback shape when adopting a new changelog:

```markdown
# Changelog

## [<exact-tag>] — YYYY-MM-DD

### Breaking
- <impact and migration note>

### Added
- <feat subject> (`<short-hash>`)

### Fixed
- <fix subject> (`<short-hash>`)

### Changed
- <refactor or perf subject> (`<short-hash>`)
```

Omit empty sections and preserve the file's ordering with bounded edits. Extract release notes fail-closed (matches ` — ` or ` - ` date separators, rejects missing/duplicate/malformed/invalid-date/empty sections, never writes output on failure):

```bash
python .agents/tools/release/extract-changelog.py \
  --changelog <changelog-path> \
  --tag "<exact-tag>" \
  --output <temporary-notes-path>
```

## Changelog-backed CI adoption

Adopt or change CI only with authorization, and land CI changes before pushing the release tag.

1. Use the exact pushed tag (`$GITHUB_REF_NAME`) as the join key across workflow trigger, changelog heading, publisher, and verification.
2. Validate tag pattern, commit reachability on the release branch, and extract notes via `extract-changelog.py` **before** publishing. Fail hard if extraction fails — never fall back to `--generate-notes`.
3. Guard against duplicate publication (check whether the release already exists) and keep `permissions: contents: write` scoped strictly to the publisher job.
4. After publishing, verify the published release tag, peeled commit, draft/prerelease flags, and body match the extracted notes.

CI may invoke `.agents/tools/release/extract-changelog.py` directly or copy it into a repository-owned tool path if the project wants independent ownership.

## Manual bump rules (fallback when analyzer does not apply)

Check `git status --long --branch` (confirm clean + no active Git operation), verify HEAD history is not truncated at a shallow boundary, and rank HEAD-reachable tags by SemVer 2.0.0 precedence (never `git tag --sort=version:refname` or `sort -V`).

| Signal in subjects or bodies (`<base>..HEAD`) | Bump |
|---|---|
| `!:` before subject colon or uppercase `BREAKING CHANGE:` / `BREAKING-CHANGE:` footer | MAJOR |
| `feat:` / `feat(scope):` (case-insensitive type) | MINOR |
| `fix:`, `perf:`, `refactor:`, `docs:`, `chore:`, `test:`, `build:`, `style:`, `ci:` | PATCH |

Default to stable releases. Cut numbered prereleases only when requested: `-alpha.1` → `-beta.1` → `-rc.1` → final.
