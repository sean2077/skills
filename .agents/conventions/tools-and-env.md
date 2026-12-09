<!-- agent-scaffold managed convention guide; project docs win where more specific -->
# Commands, Tools & Environment

## Existing entry points first

- **Discover real entry points before inventing commands**: inspect `Makefile`, `package.json`, `pyproject.toml`, `justfile`, CI workflows, and project scripts; prefer existing wrappers over ad-hoc command sequences.
- **Check cwd and side effects before running**: `--help` or `--dry-run` is not universally safe for unfamiliar tools — inspect the script/entrypoint first when uncertain.
- **Edit sources, not generated artifacts**: regenerate outputs through their declared command and verify with `--check` when available.

## Environment, dependencies & shared state

- **Do not mutate dependencies, lockfiles, daemons, system/global config, or shared external resources without explicit authorization**: prefer the project's declared package manager and locked/offline workflows.
- **Keep secrets out of code, fixtures, logs, and docs**: never commit credentials, tokens, or `.env` files, and never echo secrets into command output or transcripts.
- **Respect one writer per mutable state**: coordinate shared databases, ports, caches, and background processes; avoid spawning duplicate servers or overwriting sibling work.

## Reporting

Distinguish commands actually executed, files inspected without execution, and checks unavailable in the current environment. Never imply a check passed when it was skipped or blocked.
