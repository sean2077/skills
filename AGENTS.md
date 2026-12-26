# Skills — Agent Contract

`skills/` is the published catalog. `.agents/skills/` is this repository's private harness; its `skill-eval` route is not a public install target.

## Editing and verification

Edit canonical sources using the [ownership map](docs/architecture.md). Generate the project `skill-eval` runtime from `scripts/p0_runtime/`; update scaffold-owned copies through `agent-scaffold upgrade`. Regenerate executor transports from `agent-messaging` with `python scripts/generate_executor_runtime.py`.

From the task root run `python scripts/catalog_health.py` and `python scripts/validate_skills.py`. Select further checks from [development](docs/development.md). `.github/workflows/validate.yml` defines CI. Add an Unreleased entry for user- or maintainer-visible changes. Use Conventional Commits without `Co-Authored-By`.

Keep frontmatter strict-YAML compatible; quote scalars containing `: `. Published descriptions use one physical line within the 320-character routing budget. Installer examples use quoted globs and `./` for local skill directories. Project-scope `skills remove` from the catalog root can remove catalog files.

Skills target Linux, macOS, and Windows through Git Bash, with LF source and real symlinks where required. Distinguish format, installation, wiring, and behavior evidence in support claims.

## References

| Topic | Source |
|---|---|
| Product surfaces and source/generated ownership | [Architecture](docs/architecture.md) |
| Commands, checks, and releases | [Development](docs/development.md) |
| Dated host and installer verification | [Compatibility](docs/compatibility.md) |
| Documentation ownership and freshness | [Documentation maintenance](docs/documentation-maintenance.md) |
| Skill and control design | [Harness principles](docs/harness-constraint-policy.md) |
| Canonical project terminology | [CONTEXT.md](CONTEXT.md) |
| Pending and historical release changes | [CHANGELOG.md](CHANGELOG.md) |

<!-- agent-scaffold:start (managed; edit outside) worktree=on conventions=on release=on -->
## Agent Harness

Follow the applicable `AGENTS.md` chain in the task checkout. Preserve unrelated changes, including staged work.

Never edit the primary worktree. Reuse an assigned linked worktree or run `python .agents/tools/worktree.py new <name>` (`--sync` to fast-forward first). Leave external cleanup to its owner.

For authorized direct delivery, run `python .agents/tools/worktree.py done --dir <path>` from outside to merge, push and clean up. Respect mandatory reviews. Guard bypass requires explicit authorization.

Test observable behavior against independent expectations. Regression tests should expose the defect. Never weaken checks to pass. Update directly affected docs.

- CLI design → `.agents/conventions/cli-design.md`
- Specs and docs restructuring → `.agents/conventions/docs.md`
- Release → `.agents/tools/release/README.md`
- Harness maintenance → `.agents/README.md`. Edit sources, never projections. Refresh managed files with `agent-scaffold upgrade`.
<!-- agent-scaffold:end -->
