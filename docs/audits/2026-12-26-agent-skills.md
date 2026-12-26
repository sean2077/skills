# Agent skill comparison · 2026-12-26

We compared [the baseline](https://github.com/sean2077/skills/tree/b02e837854e2802734a581288892d228bb933b28) with [the implementation](https://github.com/sean2077/skills/tree/4678d32959f8bfb470915b0875cd870fb29f4faf) on Windows. Both used the same Python 3.14.7 interpreter. The three changes with the clearest evidence are a smaller installed contract, one verified upgrade call, and standalone executor startup in a simulated WezTerm environment.

## Context cost

These are ordinary text tokens counted offline with `tiktoken 0.14.0`, `o200k_base`, after converting CRLF to LF. Sum the counts for individual strings. Full entry files include frontmatter. Descriptions are also reported separately because hosts can expose them before loading an entry. Do not add the two rows as a universal per-turn cost.

| Text inspected | Baseline | Implementation |
|---|---:|---:|
| Discovery descriptions of all three skills | 193 | 102 |
| `agent-scaffold/SKILL.md` | 1,225 | 398 |
| `agent-messaging/SKILL.md` | 700 | 471 |
| `agent-executors/SKILL.md` | 989 | 384 |
| Default managed block only | 475 | 215 |
| Unchanged project, `plan` output | 376 | 13 |
| Unchanged project, complete recommended upgrade sequence output | 930 | 27 |

For the installed block, the corresponding character count was **2,170 → 1,058**. A developer who previously read all of `tools-and-env.md`, `testing.md` and `git.md` would have loaded another 1,681 tokens. That is a conditional example. These figures exclude project-owned instructions, tools' internal work, cached context, reasoning and generated answers. We did not measure billed model usage.

## Repeated upgrade

Export each revision's three catalog directories using `git archive`. For each arm create an independent Git repository on `main` with real symlinks, `core.autocrlf=false` and a single committed LF file `README.md` containing `# Fixture` and a newline. Use a working literal `python` on the process PATH. Disable system and global Git configuration. Run the revision's `scripts/harness-core.py` from that fixture with defaults. Install and independently verify each arm, then warm up its sequence once. Check that the warmed file snapshot is unchanged and the Git index tree is unchanged throughout the measured trials.

Time each CLI invocation using a monotonic clock and sum the calls for the sequence. Capture stdout and stderr. Alternate which arm runs first in six pairs. Index checks, setup and tokenizer work are outside the timed interval. Each invocation had to exit successfully. The old sequence ended with a successful independent verification. The new sequence returned `verified=true`.

| Recommended sequence | Calls | Samples in milliseconds | Median |
|---|---:|---|---:|
| Baseline `plan → upgrade → verify` | 3 | 736.28, 692.60, 738.53, 663.82, 678.55, 649.72 | 685.58 ms |
| Implementation `upgrade` | 1 | 439.07, 462.02, 464.78, 454.97, 463.06, 464.53 | 462.54 ms |

The median fell by 32.5% for this small, already-current fixture. This compares the full recommended workflows. It includes fewer process starts, different verification scope and the removal of redundant checks. It cannot isolate the benefit from each change or predict cold installs, larger repositories or other hosts.

An initial Windows control wrote the fixture with CRLF. The baseline applied repository-wide LF defaults and its verification flagged the existing file. We restarted **both** arms with identical explicit LF bytes so that the comparison required success on both sides. The implementation preserves existing project EOL policy. The configured Codex PostToolUse budget commands also fell from one to zero. We did not time a live host edit.

## Independent reading trials

Each dry run started a fresh reader with one revision, the same task and access to the skill and any needed references. Readers could inspect the checkout's authority and glossary. They were asked for proposed commands, completion evidence and a list of the files they read. No message or external executor was launched. Counts are reader-reported skill files only. They exclude project instructions.

| Request | Baseline | First revision [`caeceff`](https://github.com/sean2077/skills/tree/caeceffb082df87fbf8135c2efdce65d480d4c2f) | Revised entry [`21cd491`](https://github.com/sean2077/skills/tree/21cd491bf7a88f43686eb7d7ca73822ae96caacd) |
|---|---|---|---|
| Send a 300-byte local brief to the known agy reviewer in pane 12 and request one reply | 3 files, separate check and send | 3 files, one send with unsolicited fallback enabled | 1 file, one `--delegate` send, no automatic resend on uncertainty |
| Launch a visible agy worker for one retry regression check, then report back | 3 files, one launch | 3 files, one launch | 1 file, one launch with default reply, completion judged from returned evidence |

Both early readers still opened general references after the first shortening pass. We made the direct route explicit and named the circumstances that warrant deeper reading. The later implementation commit retained these entry files. This is a tuning observation with one dry run per cell, using the same examples throughout. There was no held-out live-host trial. The observed one-file paths are feasible, with no claim about how frequently other models choose them.

## Behavior checks and limits

- The local Python 3.14 regression inventory across 21 test modules ran 435 tests, with 430 passes and five platform-specific skips. The real-symlink installer suite reported 99 passing checks. The three-case offline evaluation suite validated adapter and verifier behavior. It does not measure the three catalog skills' real routing accuracy.
- [Worktree tests](../../scripts/tests/test_worktree_cleanup.py) use disposable local remotes, including failed push recovery, divergence and unpublished trunk commits. [Selection tests](../../scripts/tests/test_guidance_selection.py) exercise all eight combinations, size warnings, host-only files and retirement conflicts.
- [Executor tests](../../scripts/tests/test_spawn_executor.py) use a mock terminal. They exercise a standalone installation, Desktop reply identity, ambiguous windows and uncertain first submission. [Pane routing](../../scripts/tests/test_pane_routing.py) and [Codex transport tests](../../scripts/tests/test_codex_steer.py) exercise callback and transport boundaries with fixtures. Generated copies increase executor installation size to remove its sibling dependency. [Distribution parity](../../scripts/generate_executor_runtime.py) guards against divergence.
- No authenticated conversation, actual Stop-hook round trip, live GUI, permission approval or remote publication was used as a test fixture. Submission and callback registration remain distinct from consumption and completed work.
