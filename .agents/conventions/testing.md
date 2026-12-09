<!-- agent-scaffold managed convention guide; project docs win where more specific -->
# Testing

*(Adapted from `mattpocock/skills`; see [NOTICE.md](NOTICE.md).)*

## Oracles & test design

- **Independent oracles**: derive expected outputs from the specification, protocol, or contract — never by calling the code under test or copying its formula into the test.
- **Assert on public seams**: verify observable behavior, outputs, exit codes, and persisted state rather than private helpers or incidental prose wording.
- **Real regressions fail without the fix**: verify a new regression test actually exercises the failing boundary (and fails before the fix) rather than passing vacuously.
- **Keep doubles honest**: prefer real local dependencies (temp dirs, real Git repos, in-memory SQLite) when fast and deterministic; reserve mocks/fakes for external networks, credentials, or paid/destructive services, and never claim a mock proves live service compatibility.

## Reproducibility & gates

- **Deterministic and isolated**: control clocks, random seeds, environment variables, temp dirs, and locale/encoding (`PYTHONUTF8=1`); keep credentials out of fixtures and never contact production.
- **Never weaken gates to go green**: do not lower coverage floors, delete failing assertions, add blind retries/sleeps, or bulk-update golden snapshots without reviewing each diff against the contract.
- **Respect project TDD & coverage policy**: test-first (RED → GREEN → REFACTOR) is valuable where appropriate, but enforce TDD only when the user or scoped module policy requires it; preserve existing test locations, runners, and coverage thresholds.

## Reporting

Report the exact test command, scope run, and pass/fail/skip counts; distinguish unit/mock checks from integration, E2E, or live-environment verification.
