<!-- agent-scaffold managed convention guide; project docs win where more specific -->
# Commands, Tools & Environment

## Existing entry points first

- **Discover real entry points before inventing commands**: inspect `Makefile`, `package.json`, `pyproject.toml`, `justfile`, CI workflows, and project scripts; prefer existing wrappers over ad-hoc command sequences.
- **Check cwd and side effects before running**: `--help` or `--dry-run` is not universally safe for unfamiliar tools — inspect the script/entrypoint first when uncertain.
- **Edit sources, not generated artifacts**: regenerate outputs through their declared command and verify with `--check` when available.

## Designing & evolving project CLIs

- **Organize by domain and object**: group subcommands around owning domains/objects with clear budgets and one entry point per action — never scatter ad-hoc scripts or keep synonym aliases.
- **Keep `--help` accurate and token-efficient**: state purpose, required/common options, and minimal usage concisely; keep long prose in docs and keep `--help` / discovery offline and fast via lazy imports.
- **One deterministic default for agents (`--human` / `--verbose` opt-in)**: agent-facing commands emit one compact structured result on `stdout` by default (UTF-8, minimal whitespace, key fields only — omit empty boilerplate collections/nulls and verbose traces); expose `--verbose` for full diagnostic metadata/details and `--human` for human-readable terminal rendering. Never auto-switch output format on `isatty()` or inherited environment variables.
- **Keep `stdout` clean and outputs bounded**: `stdout` carries only the machine-parseable result; progress, logs, warnings, and color go to `stderr` (libraries must not print to `stdout`). Offload bulk logs, diffs, or large lists to files and return a summary plus path/cursor.
- **Failure is structured and actionable**: map a closed status vocabulary to stable exit codes (`ok: false` never exits 0); report concrete root cause with real values and 1–3 runnable recovery commands, never leaking secrets.
- **Never block; bound long and batch work**: no interactive prompts, password reads, or pagers on agent paths; every remote/device call has a timeout; long-running work returns a handle plus a status/poll command (or bounded `--wait --timeout`); batch runs report per-target status with `partial` distinct from full pass/fail.
- **Safe write defaults & schema evolution**: high-impact remote/device/publish writes preview by default or require explicit apply, and mark uncertain writes non-retryable; keep result schema changes additive within a version.
- **Separate human-facing interfaces**: interactive consoles, web UIs, and rich TUIs (e.g. Textual) are explicitly classified as human-facing, lazily import UI dependencies so agent commands stay fast, declare a paired non-interactive agent command, and fail closed without a TTY (pointing callers to the agent pair).

## Environment, dependencies & shared state

- **Do not mutate dependencies, lockfiles, daemons, system/global config, or shared external resources without explicit authorization**: prefer the project's declared package manager and locked/offline workflows.
- **Keep secrets out of code, fixtures, logs, and docs**: never commit credentials, tokens, or `.env` files, and never echo secrets into command output or transcripts.
- **Respect one writer per mutable state**: coordinate shared databases, ports, caches, and background processes; avoid spawning duplicate servers or overwriting sibling work.

## Reporting

Distinguish commands actually executed, files inspected without execution, and checks unavailable in the current environment. Never imply a check passed when it was skipped or blocked.
