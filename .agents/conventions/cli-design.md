# Designing Agent-facing commands

Respect existing project contracts. Apply these defaults when developing a CLI.

- Pair composable operations with a direct command for a frequent workflow. Accept files or stdin for large input. Keep help short, offline and fast.
- Accept familiar identifiers. Stop with actionable candidates on ambiguity. Validate prerequisites together before expensive or irreversible work.
- Emit one compact structured result on stdout. Keep logs on stderr, offer `--verbose` for details and `--human` for interactive display. Avoid implicit format changes with TTY detection. Return a path or cursor for bulk output.
- Distinguish execution, observed domain state and verification. Surface partial results and actionable failures with a nonzero exit. Keep secrets out of diagnostics.
- Bound remote calls and retries. Return a handle for long jobs, support resuming batches and make repeat operations safe. Never repeat an uncertain write blindly.
- Require clear authority for consequential writes. Keep machine paths free of prompts, pagers and UI dependencies. Handle UTF-8, paths and process cleanup across supported platforms.
