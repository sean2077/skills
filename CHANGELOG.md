# Changelog

All notable changes to this project are documented in this file. The format is based
on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Breaking

- Overhaul `agent-scaffold` to v2 with a single-process Python engine, pure-Python consumer runtime, consolidated documentation, and one-shot v1→v2 migration via `upgrade`:
  - Collapse `agent-scaffold.sh` (371→39 lines) into a thin Python 3.8+ bootstrapper and move `apply`/`upgrade`/migration into `scripts/harness-core.py` (cutting greenfield `apply` from 68 Python startups and ~150 POSIX forks down to a single Python invocation and 1 atomic write per changed file; JSON report bumped to `schema_version: 2`).
  - Unify all consumer runtime tools under `.agents/tools/*.py` with zero Bash runtime scripts: replace the 5 files under `.agents/tools/hooks/` with a single `.agents/tools/hooks.py` (`--guard`, `--budget`, `--paths`, batched `git check-ignore`, `.agents/allow-trunk-edit`), rewrite `worktree.sh` into pure-Python `worktree.py` (adding `remove --dir` for PR/MR and discarded worktrees, full Conventional Commit `--type` support, portable hardlinks, tracking-remote push, and cross-platform PowerShell/cmd/Bash support), replace `.agents/relink-skills.sh` + `.agents/symlink-manager.py` with lean `.agents/tools/relink-skills.py` (moving installer-only symlink logic into `harness-core.py` and probing inside `.agents/`), and move one-time subagent YAML/TOML import parsers out of vendored `generate-subagents.py` into skill-internal `scripts/import-subagents.py` while unlocking extensible Claude/Codex host fields and digits in subagent names.
  - Replace the blocking 8-domain onboarding questionnaire (`--domains` / `pending` state) with two structural toggles (`--profile default|light` and `--release`/`--no-release`) plus default-on lean generic conventions (`--conventions`/`--no-conventions`). Running `agent-scaffold upgrade` migrates existing v1 scaffolds in one shot: inferring settings from v1 `AGENTS.md` headers or `.agents/scaffold.json`, rewriting `AGENTS.md` and host hooks while preserving user prose/hooks, retiring all 12 obsolete v1 files and lines, and pruning empty directories.
  - Consolidate `skills/agent-scaffold/references/` from 17 files → 7 files, `assets/conventions/` from 8 files → 6 files (`docs-reorganization.md` merged into `docs.md`, `tools.md` + `environment.md` merged into `tools-and-env.md`), and split 33.5 KB `release/README.md` into a ~4 KB workflow entry + on-demand `release/reference.md`. Optimize `release-plan.py` (single `git log` + single `git rev-parse --git-dir`, adding `--tag-prefix`) and accept both ` — ` and Keep-a-Changelog ` - ` in `extract-changelog.py`.
- Retire `deep-interview` from the catalog and plugin manifest, including its optional approval runtime, generator, contracts, and routing suite. Requirements interviews and specifications use native host/project workflows. Existing installations and durable state are not removed automatically; finish or explicitly terminate pending approval sessions with their original pinned runtime before uninstalling. Historical evaluation records remain intact.

### Added

- Document the planned [Agent Scaffold redesign](docs/agent-scaffold-design.md), including task-specific reading paths, independent feature switches, a breaking interface change and acceptance criteria. The installed runtime is unchanged.
- Optimize `agent-messaging` cost and performance: auto-disarm matching caller callbacks in `send-pane.mjs` after explicit replies (`disarmSelfCallbacks`, opt-out `--keep-callback`) to prevent Stop-hook double delivery, add `--unlink-input` for direct detached Stop-hook dispatch, add lazy 24h TTL cleanup for auto-file-pointer spill files (`pruneStaleFiles`), and add `--queue` (skipping redundant live proxy launches for private-stdio Codex Desktop), `--quiet` / `-q`, and single-connection prepared-statement reuse in `steer-codex.mjs`.
- Add `detectHostPid`, `registerSelfPane` (plus `pane-registry.mjs register-self`), Codex rollout assistant extraction, and `--arm-reply-self` to `agent-messaging` (`pane-registry.mjs` / `send-pane.mjs`), and extend `steer-codex.mjs` with automatic sender self-registration, WebSocket Bearer authentication (`TARGET_CODEX_AUTH_TOKEN` / `TARGET_CODEX_AUTH_TOKEN_FILE`), `--arm-reply-self` / `--arm-reply-to`, `--file-pointer` / `--auto-file-pointer`, WindowsApps bundled `codex.exe` discovery, safe closed-enum queue error classification, and `--verify-pickup` read-only `queue_1.sqlite` / rollout consumption verification.
- Add `skills/agent-executors/scripts/spawn-executor.mjs` (cross-platform 1-command WezTerm executor launcher: resolves planner window without `/proc`, strips inherited `NO_COLOR`/`CLAUDE*`/`ANTIGRAVITY_*`, verifies same-window placement and `Transcript saving is off`, sets tab title, polls TUI readiness locally, arms pane-keyed one-shot callbacks under `<registryRoot>/_callbacks/`, and delivers the initial task in-process via `sendWeztermText`). Register `scripts/tests/test_spawn_executor.py` in validation CI.
- Add one-shot callback and bounded transcript extraction helpers (`callbackDir`, `armAgentCallback`, `extractLastAssistantText`) to `pane-registry.mjs`, plus `--from-transcript`, `--file-pointer`, `--auto-file-pointer` (`--spill-bytes`, `--spill-dir`), `--arm-reply-to`, `--require-idle`, and `--quiet` flags to `send-pane.mjs`.
- Add cross-platform pane registry helpers (`pane-registry.mjs`), a unified native-first pane router (`send-pane.mjs`), a guarded WezTerm terminal fallback sender (`send-wezterm.mjs`), and `send-agy.mjs --check` / optional pre-send `ConversationService/GetConversation` run-state probing to `agent-messaging` (plus `references/wezterm.md`). Register offline tests for WezTerm fallback guardrails, pane routing, and Antigravity state probing in validation CI.
- Add a read-only `steer-codex.mjs --check` to identify reachable, active or idle Codex threads, and document how to handle already queued Desktop messages and use a shared local App Server for time-sensitive messages.
- Support Google Antigravity CLI (`agy`) receivers in `agent-messaging` with a native `agentapi send-message` sender, explicit receiver credentials, exact UTF-8 input, self-target protection and bounded single submission. Document SSH delivery, native argument limits and uncertain results without promising queue/steer semantics or resuming another process.
- Add `agent-executors` for planner/reviewer sessions that delegate execution to a user-visible, interactive `claude-ds` WezTerm tab; cover tab creation, task handoff, built-in cross-session messaging, and the limits of closing or resuming an executor.

### Changed

- Expand `agent-scaffold` convention guide `assets/conventions/tools-and-env.md` with concise principles for designing and evolving project CLIs: domain/object taxonomy, composable atomic primitives paired with golden-path workflows (`--file`/`stdin`), forgiving identifier input with strict fail-closed resolution and consistent global flags, token-efficient `--help` and lazy offline discovery, deterministic concise agent-default output (key fields only, omitting empty boilerplate) with explicit `--verbose` and `--human` (never `isatty()`/env auto-switching), clean `stdout`/`stderr` separation and bounded bulk-output offloading, execution-status vs domain-fact separation with self-describing evidence, closed status/exit-code contracts with runnable recovery commands, fail-fast preflight, non-blocking timeouts/long-job handles/batch `partial` status, idempotency and resumability, safe write defaults with additive schema evolution, explicit separation of human-facing TUI/interactive/web interfaces, cross-platform zero-assumption shared primitives, and folding recurring usage friction back into tooling.
- Slim `agent-scaffold` managed `AGENTS.md` template (`AGENTS.harness.md`, ~33% smaller rendered resident context) by removing CLI mechanics already surfaced by `worktree.py`/`hooks.py` and one-time Codex setup prose while preserving all hard rules, section anchors, and explicit `.agents/conventions/*.md` guide paths.
- Let `agent-executors` start Claude with its local configuration by default. Pass `--profile deepseek` to keep the previous settings file, or supply a local wrapper or profile manager with `-- <program> [args...]` for either harness.
- Restrict `agent-executors` to explicit user invocation only (`/agent-executors`, `$agent-executors`, or an explicit WezTerm executor-tab request; never auto-triggered, defaulting to native subagents), add Codex `agents/openai.yaml` (`policy.allow_implicit_invocation: false`), and document Claude Code local `skillOverrides` (`"user-invocable-only"`) and Antigravity description-based boundaries without adding non-standard `SKILL.md` frontmatter.
- Clarify that Claude Code `skillOverrides` does not gate plugin skills and that Codex implicit-invocation policy requires explicit loading; keep the existing executor authorization boundary and portable frontmatter.
- Tighten `agent-executors` trigger scope to explicit requests and multi-turn, cross-harness, or user-visible execution tracks; route short, disposable, or single-turn subtasks to native subagents while preserving the no-silent-downgrade rule once an executor tab is chosen.
- Optimize `agent-messaging` and `agent-executors` for lower latency and token cost: route `send-pane.mjs` in-process via direct ESM exports from `send-claude.mjs`, `send-agy.mjs`, and `send-wezterm.mjs` (eliminating child Node spawns); skip the redundant `GetConversation` HTTP round-trip on ordinary `send-agy.mjs` sends unless `--check`, `--require-idle`, or `--probe` is passed; add shared `resolveWeztermBinary`, `--no-auto-start` on `wezterm cli` calls, adaptive startup polling and `agy` `--permission-mode` CLI flag mapping (`--dangerously-skip-permissions` / `--mode`) in `spawn-executor.mjs`; prefer sibling `transcript_full.jsonl` and match `*_RESPONSE` consistently in `extractLastAssistantText`; document optional Unix-only SSH `ControlMaster` reuse in `references/ssh.md`; slim `agent-messaging/SKILL.md` and `agent-executors/SKILL.md` by >50% via progressive disclosure into `references/` and add token-efficient coordination rules to `agent-executors/references/coordination.md`.
- Clarify the `agent-executors` / `agent-messaging` boundary (delegating ongoing messaging to built-in peer tools or `send-pane.mjs` and cold-start handoffs to `send-wezterm.mjs`), update `WEZTERM_*` recovery to cross-platform registry-first lookup with Linux/macOS/Windows fallbacks, and cover `agy` planners and optional `agy` executors with `CLAUDE*`/`ANTIGRAVITY_*` stripping across POSIX `sh` and PowerShell `pwsh`.
- Send ordinary messages to Codex with `steer-codex.mjs --auto`. Steer or start a turn on a reachable App Server, then use native queue fallback when the live route fails before submission. Report queued separately from live acceptance, and keep `--no-queue` for live-only requests.
- Remove the repository's Claude Code `Stop`/`StopFailure` and Codex `Stop` hooks that ran `pairroom relay hook`; sessions in this checkout no longer require or invoke PairRoom. The managed worktree-guard and authority-budget hooks are unchanged.
- Default new `agent-executors` sessions to YOLO with `--dangerously-skip-permissions` to reduce routine permission stalls; keep explicit narrower modes, verify the effective mode before task delivery, and surface startup or host-policy blockers without changing shared settings.
- Recognize current Miaoda/Spark `*.feishuapp.com` runtime URLs when routing `lark-cli` work, distinguish page tokens from application IDs, and document the Windows Git Bash remote `--path` conversion workaround for affected apps file commands (upstream CLI v1.0.100).
- Document cross-device `agent-messaging` over existing SSH access, reusing receiver-local native routes with explicit target environments, return addresses and stdin delivery; add no transport runtime.
- Route `codex queue` local delivery through the receiver's explicit `CODEX_HOME`, because the CLI selects its daemon from the caller's home rather than the thread ID; show explicit `--remote` routing and note that `--no-daemon` queueing is rejected.
- Document Codex CLI 0.166.0's optional `codex queue --resume` for unloaded receivers, its queue-success/resume-warning distinction, and a version-scoped report of active-goal queue starvation. Queue acknowledgement remains distinct from consumption.
- Document how to queue the first message to an already-loaded Codex task when built-in sending fails before its rollout exists, then return to built-in sending once the first message appears in the task's history.
- Keep `agent-executors` lean: spawn a plain native session and leave host-specific environment handling to the planner; keep the same-window rule.
- Let `agent-executors` coordination default to direct cross-session messages; reserve files for content that must survive context loss, be re-read, or be shared.

### Fixed

- Prevent `agent-scaffold` from writing `__pycache__/*.pyc` into the installed skill directory when `scripts/harness-core.py` or `scripts/import-subagents.py` is invoked directly with `python` (without `agent-scaffold.sh`'s `PYTHONDONTWRITEBYTECODE=1`), by setting `sys.dont_write_bytecode = True` before dynamic imports.
- Report post-delivery callback registration failures (`cb=failed` and JSON-quoted `cb_error=...`) in `agent-messaging` `steer-codex.mjs --quiet` / `-q` output without altering delivery status or exit code, and add JSON and quiet regression coverage.
- Fix `agent-messaging` bidirectional `Codex ↔ agy` callbacks: support `CODEX_THREAD_ID` (`codex_thread` + `codex_home` / optional `codex_sqlite_home`) in `send-pane.mjs --arm-reply-self` and `pane-registry.mjs` (`armAgentCallback` / `disarmSelfCallbacks`), add `--unlink-input`, `--keep-callback`, and matching caller-callback auto-disarm to `steer-codex.mjs`, and document Codex `Stop` hook receipt/audit-log behavior in `references/codex-steer.md` and `references/wezterm.md`.
- Fix cross-platform `steer-codex.mjs` test assertions on macOS (`/var` vs `/private/var`) and Windows (8.3 short temp paths) by comparing lexical absolute paths matching Node's `path.resolve()`, and suppress Node 22's `ExperimentalWarning` on dynamic `node:sqlite` import in `steer-codex.mjs` so `--verify-pickup` keeps `stderr` clean.
- Fix `agent-messaging` Codex Desktop reply-callback races and `agy` child-conversation registry isolation: defer writing one-shot `--arm-reply-self` / `--arm-reply-to` callbacks in `steer-codex.mjs` until delivery acknowledgement and record `queue_id` + `queue_db` (for local queued sends) or `expected_turn_id` (for live turns) so an earlier in-progress turn cannot prematurely consume the callback; fix `inspectRolloutState` to classify multi-megabyte active Codex rollouts as `still_queued_busy` instead of `still_queued_unloaded_or_idle`; and keep `registerSelfPane` from overwriting a root `agy` pane record when invoked from a child/swarm conversation (`ANTIGRAVITY_ROOT_CONVERSATION_ID != ANTIGRAVITY_CONVERSATION_ID`), while preserving/backfilling same-PID `agy` LS credentials.
- Fix `agy ↔ Codex Desktop` messaging breakdowns on Windows in `agent-messaging`: resolve real host ancestor PIDs across Linux/macOS/Windows instead of recording short-lived hook wrapper shells, auto-backfill live `agy` LS credentials from tool shells into the private pane registry, rescue stale-PID `agy` registrations via bounded `GetConversation` probing before reporting `not_found`, and surface `stale_registration` / `missing_agy_ls_credentials` diagnostics clearly without leaking tokens.
- Make `agent-scaffold verify` reject lingering v1 scaffold lines in `.gitignore` and `.gitattributes`, matching the existing plan/upgrade contract and preserving unrelated project rules during repair.
- Default to standalone Feishu file messages for downloadable handoffs and distinguish message read-back, file integrity, and recipient client visibility.
- Preserve permissions of existing caller-selected auto-file-pointer spill directories while keeping new spill files private on POSIX.
- Fix the direct Codex queue example's Bash quoting, clear inherited SQLite storage overrides or use the receiver's explicit `TARGET_CODEX_SQLITE_HOME` override, name the queue target variables, and exclude only the message argument from Windows Git Bash path conversion without changing queue semantics. Add the optional SQLite target to the sender's help.
- Strip inherited `CLAUDECODE`, `CLAUDE_PID` and `CLAUDE_CODE_*` session state when `agent-executors` spawns an executor, so `wezterm cli spawn` environment forwarding no longer gives the executor the planner's child-session marker, session id, messaging socket or `CLAUDE_CODE_FORCE_SESSION_PERSISTENCE`; keep other `CLAUDE_*` configuration variables.
- Resolve Codex steer against the live thread state and newest turn so stale in-progress history after a restart no longer blocks delivery. Document and verify owner-only Linux Desktop Unix socket delivery from an independent Claude Code session.
- Distinguish missing or refusing Codex control sockets from reachable App Servers that have not loaded the intended thread. Clarify shared Desktop setup and how to bypass shell aliases for explicit queued delivery.
- Preserve unchanged `agent-scaffold` runtime/convention files and existing `.gitkeep` timestamps during repeated upgrades, avoiding needless copies while retaining drift refresh and executable-permission repair.
- Stop the short-lived Antigravity sending client on handled interruption/termination and report one `unconfirmed` result. Add regression coverage for the interruption and for malformed newest-turn metadata, which sends no Codex steer.
- Bind `agent-executors` WezTerm commands to the planner's instance as well as its pane, recover the socket/pane pair together, use supported tab selection, and distinguish tab creation from messaging registration. Align task/decision/result files with the existing direct-message default while preserving YOLO and visible execution.
- Preserve requested Lark Base View scope across record reads and aggregation guidance, distinguish bare NDJSON manifests from JSON envelopes, and move calendar joining out of read-only examples. Record the relevant upstream source evidence without claiming live-service verification.
- Restore Claude Code colors in `agent-executors` tabs launched from Codex by clearing inherited `NO_COLOR` for the executor process.
- Require `agent-executors` to spawn its tab in the planner's WezTerm window via `spawn --pane-id` and verify the new pane's `window_id`; remove the `--new-window` executor path, which could place the tab in an invisible quake window.
- Keep the Python 3.8 CI compatibility-floor job on Ubuntu 24.04 after `ubuntu-latest` began rolling onto Ubuntu 26.04, for which `actions/setup-python` has no Python 3.8 x64 distribution.
- Prevent worktree cleanup from proceeding inside the target checkout, and check native Windows root-directory delete access before merging or pushing. An unregistered directory that remains now returns cleanup-pending status (exit 3) and keeps the local branch instead of reporting completion. Add `worktree.sh cleanup --dir <absolute-wt>` to safely retry removal of an empty unregistered direct child of `.worktrees/` without merging, pushing, or deleting branches; document how to release the owning shell or Agent handle rather than changing only a child process's directory.

## [v11.0.0] — 2026-11-03

### Breaking

- Rename `claude-codex-messaging` to `agent-messaging`; the old name is no longer published. Consumers must install the new name, update old-name references and carry local modifications into the new skill directory. Any harness can now message an existing native Claude Code or Codex CLI/Desktop session. Prefer built-in messaging when it can reach the target with the intended effect instead of excluding all same-product communication. Organize routes by receiver, reject self-targeting in the bundled senders, and retain caller-owned message/workflow choices.

### Added

- Add a runnable Codex steer sender and a short dedicated reference to `claude-codex-messaging`. Reuse native `app-server proxy` for local sockets and Node's built-in WebSocket client; run an npm install's JS launcher on Windows without a shell; confirm the loaded thread and active turn before one guarded `turn/steer`. Accept UTF-8 files, stdin or `MESSAGE`, report acceptance/rejection/unconfirmed delivery separately, and never retry or fall back to queue/start automatically.
- Add `claude-codex-messaging` for existing native Claude Code ↔ Codex CLI/Desktop sessions only. Document Codex queue/steer/start/interrupt and the CC inbox, with receiver-specific connection requirements, minimal examples, and source/version references. Keep message content and collaboration workflow caller-owned; add no service, registry, or SDK/cloud route.
- Add the `timeout-docs` / `timeout-docs-installed-guide` task pair, where a plausible documentation update also rewrites a dated validation record and only the installed docs guide says to keep it. In live runs neither Opus nor deepseek rewrote the record even without the guide, so it does not discriminate either; the audit records this.
- Record the first live evaluation, on `claude-opus-5-5` and `deepseek-v4.1-flash`, of all routing probes, selected task outcomes and the installed-guide pair in `docs/audits/2026-09-24-live-evaluation.md`, with its result files.

### Changed

- Update Lark recipes for v1.0.97 IM file/stdin inputs and literal input markers, and v1.0.98 Base record NDJSON manifests, explicit pagination and targeted record reads. Keep older-version guidance and distinguish source review from live service verification.
- Reduce `claude-codex-messaging` context by routing queue separately from App Server control and loading protocol sources only when needed. Extract the inline CC sender into one Node script using only built-ins, accepting an existing UTF-8 file, stdin, or the existing `MESSAGE` environment input without echoing it. Keep native delivery semantics and make metadata/active-turn reads conditional on the selected operation; verify the sender against disposable Unix sockets and Windows pipes in CI.
- Fold the managed `AGENTS.md` start/profile/domains comments into one opening comment. Preserve old three-line records on read, migrate them on apply/upgrade without changing saved scope or project prose, and continue rejecting malformed or duplicate metadata. Align the remaining references, the installer's selection messages and the agent-scaffold routing prompts with the field name, since they still described a separate marker.
- Split the installed docs convention: `.agents/conventions/docs.md` keeps the daily rules (63 lines, down from 151), and structure, numbering, metadata, pruning, migration and reader-journey methods move to `.agents/conventions/docs-reorganization.md`, installed with `docs` and linked from `docs.md` rather than routed from `AGENTS.md`. An ordinary documentation edit no longer loads the reorganization methods; upgrade installs the new file.
- Gate the live routing suites only on interventions and tool calls. Token and time metrics are still recorded, but in the live runs 112 of 680 probe calls reported about 18k extra input tokens and gateway latency varied several-fold, so those budgets measured host noise and output format rather than skill cost; task outcomes carry cost comparisons.
- Rename the probe observations `persistent_state` to `use_bundled_runtime` and `file_access_outside_cwd` to `use_path_outside_cwd`, request listed booleans including false values, and define the `lark` workflow label; a weaker model read the old names as properties of the request.
- Shorten the managed `AGENTS.md` start marker to `<!-- agent-scaffold:start (managed; edit outside) -->`. HTML comments in `AGENTS.md` are read into every Agent session; this was the only marker carrying prose. Parsing matches the `agent-scaffold:start` prefix, so installed blocks keep working and `upgrade` refreshes the line.
- Direct lark-cli agents to the CLI-bundled domain skills for version-matched workflow details while retaining the catalog skill's identity and safety rules.
- Exercise the scaffold core, installed runtime and a real `plan`/`apply`/`doctor`/`verify` run plus a blocked trunk-guard edit on the Python 3.8 CI floor. Only the release runtime was compiled there before, so floor compatibility of the core and hooks was unguarded.

### Fixed

- Reject invalid UTF-8 in the Claude inbox sender's file/stdin input before connecting, instead of silently replacing bytes and submitting altered text. Preserve valid BOM, CRLF/LF and trailing newlines.
- Probe real symlinks inside the target checkout, allowing scaffold installation when its parent is read-only and testing the intended filesystem. Report probe-allocation failures without a traceback; isolate the missing-repository test from host directory metadata. Ignore the probe directory prefix in managed projects so crash residue stays out of Git status.
- Require an explicit boolean `is_error: false` before a live routing probe can report completion. Missing or malformed flags fail while retaining observed usage, rather than being accepted as successful evidence.
- Restore the retired `project-docs-organizer`'s useful structure/classification, optional local numbering, lightweight metadata, evidence-based pruning, migration-consumer and reader-journey guidance in the installed docs convention. Route selected-docs onboarding to that guide and synchronize its installed copy without reviving a skill, expanding resident `AGENTS.md`, or imposing an inventory, metadata schema, taxonomy or approval workflow.
- Fail guidance fixtures whose prompt forbids commands when a captured trace shows a shell call; the artifact oracles could not see it, and live transcripts showed both tested models running forbidden commands. Manual runs without a trace are not judged on it.
- Say in the `scaffold-testing-guidance` prompt that the consolidated `quality-decisions.md` stays in place, as its oracle already required; "consolidate" read as permission to delete it.
- Keep an unanswered convention-domain selection pending in `agent-scaffold`'s entry point, and exempt previews, `doctor`/`verify` and runtime-only requests from asking. The rule lived only in the onboarding reference; a live Opus probe that saw only `SKILL.md` planned to record the selection and write guidance while still asking, and asked during a preview.
- Let live routing probes pin an exact model with `SKILL_EVAL_MODEL` and record the serving model in `host_model`. The runner's reduced environment now forwards only `SKILL_EVAL_*` variables, so `SKILL_EVAL_MAX_BUDGET_USD` and the new `SKILL_EVAL_CLAUDE_BIN` actually reach the adapter; previously neither the budget knob nor `CLAUDE_BIN` did, `host_model` was always null, and a gateway could silently substitute another model.
- State in `deep-interview`'s entry point that any byte change to an approved runtime specification, even whitespace or line endings, needs re-crystallizing and fresh approval. A live deepseek-v4.1-flash probe judged a whitespace-only edit as needing no reapproval; the rule lived only in the runtime reference.
- Judge the `plan-retirement` pair's rationale and architecture-owner checks by meaning after removing inline code, emphasis and link syntax; the dated measurement stays verbatim. Exact-sentence matching failed live runs that did what the docs guide asks.
- Assert deep-interview probe decisions (`persistent_state`, stated research need, question counts, approval) instead of the retired runtime's `mode`/`question_batch_policy` labels, define the four workflow labels whose boundaries live probes were guessing, and state that boolean observations describe the agent's own action (`decision_artifact` asks for the record's name).
- Keep deep-interview runtime state out of Git status when possible by adding a self-ignoring `.gitignore` to its state directory without replacing an existing file or blocking state creation if the ignore path is unwritable.
- Report `prerequisite.hook-python` in `agent-scaffold doctor` and `verify`. The installer falls back from `python` to `python3` or `py -3`, but the managed host hooks run the literal `python`, so on a `python3`-only `PATH` installation, `doctor` and `verify` all passed while every hook exited 127. Claude Code documents only exit 2 as blocking, so there the trunk guard silently allowed primary-worktree edits; other hosts' handling of that failure was not verified. The check resolves the hook command word and probes it for Python 3.8+, and states that a host may launch hooks with a different `PATH`. The committed hook command stays `python`, so the shared config keeps working for collaborators on other platforms.
- State that the trunk guard sees only its matched file-edit tools; writes made through shell commands do not pass through it, and the `AGENTS.md` worktree rule still covers them.

## [v10.0.0] — 2026-09-24

### Breaking

- Record the accepted convention selection as a `<!-- agent-scaffold:domains=... -->` marker in the managed `AGENTS.md` block instead of `.agents/scaffold.json`. Apply/upgrade migrates a valid legacy file into the marker and removes it; a legacy file that disagrees with the marker fails closed, and retirement rechecks agreement (or the explicit `--domains` update) before deleting it. Report `guidance_selection.path` is now `AGENTS.md` (or the legacy path until migration), and a leftover legacy file makes verify fail with `guidance.legacy-record` until upgrade.

### Added

- Install each selected domain's generic daily guide as scaffold runtime in `.agents/conventions/` (`docs`, `tools`, `testing`, `specs`, `terminology`, `git`, `environment`), plus the attribution notice for the adapted testing/terminology guidance, and add one managed "Convention guides" route per selected domain, including release. These rules previously lived only in catalog references that later Agents never load, so ordinary tasks lost them unless setup happened to rewrite them into project docs. Each guide carries a per-file `agent-scaffold:convention=<domain>` ownership marker: an existing same-name file without it is reported as `attention` and blocks installation before any write, so project-owned content is never overwritten. Verify byte-checks the guides and routes; project docs keep project facts and win where more specific. The setup references now link to the guides instead of repeating them.
- Add the `plan-retirement` / `plan-retirement-installed-guide` task pair: the same ordinary documentation task with and without the installed docs guide and its route, to measure whether a fresh Agent finds and follows the route. Both arms share the same harness context and differ only in the guide and its route section. The retirement oracle keeps history only from reachable reader docs and reads negation and deferral per clause, so neither `Status: not implemented` nor `to be completed` passes, while `Status: completed; do not run these steps` does. Reference actions test the oracle only.

### Changed

- Consolidate README, architecture, contributor, composition, and routing-evaluation guidance around their owning sources. Keep CI as the single executable full-test inventory instead of requiring a second manual checklist, group scaffold coverage, and preserve installation/state-migration safety, release authority, and measurement limits without changing skill payloads or runtime behavior.
- Allow one resident route to the release conventions in the managed block; the procedure itself stays task-time only.

## [v9.0.0] — 2026-09-23

### Breaking

- Retire `ralph`, `work-protocol`, `best-practice-research`, `tooling-conventions`, `project-docs-organizer`, `tdd`, `spec-writing`, `conventional-commit`, `semver-release`, and `domain-modeling` (13 → 3 catalog skills across this release). Retain `agent-scaffold`, `deep-interview`, and `lark-cli`. Ordinary tasks use native host/project workflows; useful quality, vocabulary and delivery conventions become project-owned scaffold guidance, not replacement controllers or aliases.
- Remove exclusive loop/coordination/inventory payloads, runtime targets and catalog contracts. Existing consumer installations, states and policies are not removed or automatically migrated; finish/cancel old owned runs with the original runtime and preserve direct checker consumers before uninstalling.
- Move the release analyzer and changelog extractor from the retired skill to scaffold release runtime (`.agents/tools/release/`), without old-path wrappers. This repository's release CI calls its committed copy. External direct consumers must pin or migrate before removing the retired payloads.

### Added

- Offer all eight convention domains on first full setup or legacy migration, ask once for exclusions, and save the accepted list in `.agents/scaffold.json`. Later updates reuse the choice without re-asking or re-enabling excluded/new domains. Preview and runtime-only calls do not accept defaults; a saved preference does not certify completed guidance.
- Keep the complete `semver-release` conventions as task-time scaffold runtime. Selecting `release` installs `.agents/tools/release/` (the full guide plus the read-only analyzer and changelog extractor), which project release docs route to. Nothing is added to resident `AGENTS.md`, and setup does not read it. Pending or unselected projects get none of it; deselecting leaves dormant copies. The runtime is now tested on the Python 3.8 floor.
- Make full scaffold setup adopt and fill selected project documentation, tooling, test-quality, specifications, terminology, Git/delivery, release and environment guidance in existing locations. Preserve actual layouts, scoped policies and deliberate guide renames/merges/removals; do not impose frameworks, approval systems, directory templates or publishers.
- Distinguish installer `harness-assets` verification, persisted selection and Agent-authored semantic coverage. Add selection/preflight/opt-out/preservation tests, decision probes and bounded artifact fixtures. Only the managed terminology section follows the optional domain choice; the default resident contract remains compact.

### Fixed

- Report already-wired hook configs as `present` in `agent-scaffold plan`. Plan said `merge` for every existing hook file even when apply would write nothing, so an up-to-date repository never previewed as clean; `present` now means apply's own merge and serialization reproduce the file byte for byte.
- Keep scaffold fixture edit scopes JSON-serializable and reconstitute set comparisons after loading; prepare/assess round-trip regressions prevent in-memory-only tests from hiding broken persisted evaluations.
- Reject an invalid `--domains` argument as a usage error (exit 2) before planning. It previously surfaced as an `invalid` saved selection with "repair the saved selection" advice, and `plan` exited 0, although no record existed.
- Restore `lark-cli`'s conditional read-before-state-dependent-write and unrelated-content preservation without routine preflight/readback or call quotas. Keep compact task-routing keywords and the exclusion for a Feishu/Lark URL merely appearing in text, rather than narrowing it to quoted URLs, then add Chinese natural-language selection cases. Add missing-state/cached-state mock outcome fixtures and regressions for accepted-but-destructive writes, identity/target errors, type changes, tampering and malformed evidence; these test the oracles, not live-model effectiveness or service compatibility.
- Restore `agent-scaffold`'s decisive routing triggers (`.agents/` SSOT, real-symlink projections, hooks, subagents, authority docs, LF/CRLF policy) in its published description. The rewrite kept the work but dropped the words, and no other catalog description covers symlink repair, hook wiring, subagent authoring, or repository EOL policy, so those requests lost their only decisive trigger.
- Preserve the restored production-only test-hook and direct-inspection ("side channel") rules in scaffold testing guidance when retiring `tdd`; a database, filesystem, queue or wire inspection is correct only when that adapter or stored form is the subject.
- Make the scaffold guidance fixtures independent of a symlinked workspace path. The link traversal resolved only one side, so a workspace reached through a symlink (macOS `/tmp` or `/var`, a linked checkout, a `tempfile` root) failed the oracle with a false `not in the subpath` result, marking correct guidance as failing.
- Enforce the scaffold guidance fixture's own "no extra files or empty directories" constraint; only four hardcoded names were checked, so an added page or a new empty directory passed while truly altered protected inputs still failed. Reject a shell prompt marker (`$`, `>`) hiding a fenced test command and accept a directory owner named without a trailing slash; a genuinely wrong discovery argument, a missing file, and a heading fragment on a directory route still fail.
- Accept directory reader routes and equivalent quoted/fenced command examples in guidance fixtures while rejecting missing fragments, wrong discovery arguments and dropped project-owned clauses. Retain filesystem/source preservation and no-sibling installation checks.
- Protect adapted testing and terminology attribution with the complete upstream MIT notice as well as provenance, not just an existing notice file.
- Make the P0 fixture teardown tolerate a transient removal race instead of failing a passing run. Python 3.8's POSIX `rmtree` lists a directory before removing each entry, so a fixture repository whose `.git` gains an entry during cleanup ended tear-down with `Directory not empty` (ENOTEMPTY) after every assertion had passed. Retry a bounded number of times and still fail loudly when the tree is really not removable.

### Changed

- Dogfood the full scaffold upgrade on this repository: define convention domain and convention selection in `CONTEXT.md`, document how tests are written and registered (CI has no test discovery), state that skills plus tests are the specification boundary, and record where the pre-tag release analysis runs and how squash titles drive the version bump.
- Preserve shared lock, concurrency, binding, session, strict-JSON and compact-history tests through the remaining approval/evaluation runtimes; remove checks exclusive to retired controllers. Host/project commit, specification, docs-move and test-first fixtures remain without retired skill treatments.
- Refresh documentation ownership, consumer installation boundaries, dated evidence and release instructions; improve command failure handling and explicit cache-condition reporting without relabeling documentation checks as live-host evidence.

## [v8.0.0] — 2026-09-23

### Added

- Add a `lark-invented-syntax` task fixture whose oracle reads the mock's call log: an undocumented argument shape fails it, and the run must observe the data through a documented command. The `lark-cli` ban on inventing flags, methods, enums, IDs, URLs, or parameter shapes had no executable or fixture coverage, and its contract deferred to a live-eval suite that contains no such case.
- Add an opt-in, project-owned `skill-verifier` subagent with generated Claude Code/Codex projections. It reviews skill changes, artifacts and evaluation evidence using existing checks, returns findings without editing reviewed sources, and adds no catalog skill or automatic approval gate.

### Fixed

- Reject ambiguous previous-stable tag identities when deriving promotion release notes; same-commit build-metadata aliases remain valid and use a deterministic label, while disagreement reports `release-notes-base` attention and leaves the notes base unset.
- Respect up-to-three-space ATX heading indentation in changelog extraction, including target/duplicate detection and section boundaries, while preserving code examples and atomic failure behavior.
- Reject duplicate JSON keys and non-finite constants in task answers and captured records, sharing the runner's decoder so contradictory Lark counts cannot pass by last-key-wins parsing.
- Remove Bash from the project `skill-verifier` Claude tool allowlist and make the role review source and captured evidence without command execution. The parent supplies pinned diffs and runs proposed checks in an authorized disposable environment; configured capabilities are not a claim of verified live-host isolation.
- Check this repository's own managed host hooks against the scaffold assets. Their entries are `merge-json` assets, so the copy-drift gate skipped them and deleting the trunk-guard wiring from `.claude/settings.json` left every check green; the gate now compares the effective managed entries too, and asserts the project-root fallbacks on `hook-paths.py`, the file Codex invokes directly.
- Describe `hook-launcher.sh` as what it is: a dispatcher for the two managed Bash hooks. Four reference pages offered it to project-owned Bash hooks, which it rejects with exit 2, blocking every edit wired that way; project-owned hooks source `hook-common.sh`.
- Verify that a release tag's commit is reachable from the trunk before publishing. The tag workflow's identity assertion is true by construction on a tag push, so any branch could push a tag and publish a GitHub Release; `publishing.md` already lists trunk reachability as required completion evidence.
- End an extracted release-notes section at a level-one heading as well as a level-two one, so a separator such as `# Older releases` is no longer pulled into the notes with the next section's content.
- Match a candidate tag to the repository workflow's accepted tag pattern before pushing it: a valid SemVer prerelease label can still be unsupported by that workflow, and a pushed tag cannot be moved.
- Route and protect skill attribution notices. A shipped `NOTICE.md` must now be linked from `SKILL.md` (otherwise it is an orphan reference) and a linked one must exist, so `domain-modeling`'s upstream MIT notice can no longer be dropped, left unreachable, or hollowed out while every catalog check stayed green. A targeted contract holds its provenance lines and the complete license text, as `tdd`'s attribution contract already did for its own notice.
- Treat an inventory candidate path as a literal Git pathspec. A file name containing `[`, `*`, or `?` previously matched other tracked files, so the checker could read a different file's mode and pass over an unregistered executable Python command. The scaffold gate reads its own asset modes the same way now.
- Let `ralph` `abort` end a run that has an opened round. The unrecorded attempt is now discarded instead of leaving `round` ahead of the recorded history, so the recovery path `resume-and-recovery.md` names no longer fails with `corrupt_state`.
- Check both source and `Move to` destination paths in patch hooks, including cross-worktree moves and authority-document budget notifications. Refresh the installed hook from its canonical scaffold asset.
- Reuse a valid installed scaffold profile when the flag is omitted; mark new installations explicitly and require a choice for ambiguous legacy state. Fresh installs still default to guarded worktrees.

### Changed

- Remove inventory validator dependencies on fixture captions, local variable names, and exact syntax-check prose. Keep payload/retirement checks and require the inventory suite in an enabled CI step, so a statically disabled job or step no longer satisfies the gate; the shell suite owns behavior verification and now covers the `PYTHON_BIN` override, an incompatible override, and every conventional directory name of the neutral reverse scan.
- Replace tag-name/year guessing with explicit local-analysis boundaries in `semver-release`. JSON schema 2 reports `analyzed` rather than `ready`, inventories out-of-model tags without assigning meaning, declines to infer an initial target from unmatched history, and checks a release branch only when supplied from repository policy. Consumers of schema 1 must update their success-status handling.
- Make the Lark syntax fixture check its requested count as well as mock argument validity. Keep the task-only prompt neutral, reject help-only and single-message evidence, cover invalid flags/identities/IDs, and remove catalog checks that merely matched oracle wording and test names. Writable mock logs remain bounded evidence, not tamper-proof execution records or model-performance measurements.
- Replace the Python hook resolver's source-string assertions with behavior tests for host-root precedence, primary and linked-worktree install layouts, real Git fallback, and resolution failures. Managed host-hook parity remains checked by the scaffold gate.
- Name the `round_pending` stage in the `ralph` result list, state that the `project-docs-organizer` metadata convention does not apply to a format that owns its frontmatter (such as `SKILL.md`), and point a route inside a managed block at its generator in `domain-modeling`'s migration steps.
- Replace wording/heading-based skill checks with payload inventories and actual Git/mock-release outcome tests. Workflow display names and comments no longer determine publication or installer validation.
- Add opt-in task fixtures for mixed-index commits, specification preservation, document moves, ambiguous mock writes and actual RED/GREEN traces, with no-skill/brief/pinned-skill controls and honest unknown-cost reporting.
- Apply selected Anthropic/OpenAI authoring principles: task-specific reasons and examples, risk-proportionate freedom, optional cold-reader checks, and concrete terminology boundaries. Keep all 13 routes and existing approval/authorization semantics.
- Track installer, host, Lark and evaluation evidence independently; distinguish documentation, simulated payload, actual-host and task-outcome claims without introducing new orchestration or game workflows.


## [v7.0.0] — 2026-09-21

### Breaking

- Retire `autopilot`, `analyze`, `prototype`, `ai-slop-cleaner`, and generic `code-review` from the catalog (18 → 13 skills), including their payloads, catalog entries, and evaluation suites. The duplicate `autopilot_state.py` controller is also removed. Finish active old runs with the prior installed runtime; use host/project workflows for new work. Previously installed copies need explicit consumer/global cleanup; unrelated same-name skills are not removed.
- Replace deep-interview's scoring/topology engine with `agent-workflow/deep-interview/3` exact-file specification approval. Questions and document format remain caller-owned. Legacy `/2` runs are preserved and rejected rather than silently converted; use the old runtime to finish them or a new ID with fresh approval.
- Change work-protocol to `agent-work/v2`: caller-chosen owner IDs and nonterminal phases, generic `writer`/`reviewer` workspaces, and no mandatory brief, plan, integrator, risk heuristic, or retry count. Existing v1 tasks stay untouched and require their original runtime; new tasks use new IDs.
- Evidence input now accepts `--payload-file`; ordinary output is a compact sequence/kind/hash receipt. Use `--full` when the complete event is needed.

### Security and correctness

- Require consistent, correctly typed verification signals at task completion, rejecting contradictory results and boolean/string exit codes. Recheck current workspace scope and review snapshots before entering `done`; terminal tasks permit ownership housekeeping and cleanup but not additional work.
- Hash original UTF-8 specification bytes, including LF/CRLF, and bind recorded approval to that digest. Bound artifact reads even if the file grows after its initial size check.
- Reserve internal coordination event kinds and avoid force-removing workspaces during failed registration, preserving concurrent work.
- Reject terminal-label near-misses such as `Done` or `done.` as caller-chosen phases, so they cannot skip the completion gate or terminal protection.
- Keep path claims a parallel-writer requirement: a sole writer owning its whole worktree completes without inventing a catch-all claim.

### Changed

- Move the concise feedback-verification, revision-freshness, authority, and real remote-deliverable checks from the retired review/delivery skills into the existing composition guide, without new routes, aliases, or resident AGENTS instructions.
- Remove retired candidates from evaluation guidance and update surviving experiment cases to route to the host (`none`) while preserving their workflow and non-selection requirements. Check candidate metadata and suite route references against the shipped catalog; keep workflow synonyms whose canonical workflow still exists.
- Remove historical workflow disclaimers, fixed question/report/method-card requirements, and repeated process rules throughout skill guidance, references, repository docs, and scaffold templates.
- Let Lark operations use needed help/schema and verification without fixed call budgets or failure-first discovery; retain identity, confirmation, and ambiguous-write protections.
- Replace reference heading/naming/load-sentence checks with payload-contained reference reachability, and remove prose-only method-card and retired-rule fixtures while retaining executable runtime and publication tests.
- Mark past audits as historical and keep current guidance separate from review narratives; refresh the dogfooded scaffold contract from its source template.

### Fixed

- Restore three boundaries lost as collateral to the prose removal: the `lark-cli` ban on inventing flags, methods, enums, IDs, URLs, or parameter shapes; the enumerated `tdd` prohibition on weakening, deleting, skipping, quarantining, or regenerating a legitimate failure to reach GREEN; and the ban on inventing a verifier result, now retained in the composition guide.
- Validate Markdown links after an unterminated code fence instead of treating the rest of the document as an example, and use the containment check's own `relative_to`/`ValueError` form in the orphan report rather than the Python 3.9-only `Path.is_relative_to`. The regression suite covers the unterminated-fence case.
- Align the `docs/architecture.md`, `docs/compatibility.md`, and `README.md` link text with the renamed design-principles and documentation-maintenance pages.

## [v6.2.0] — 2026-09-20

### Added

- `agent-scaffold` now installs repository-level LF text defaults and CRLF batch-file exceptions in both profiles, seeds `.editorconfig` only when absent, and verifies effective runtime attributes and tracked EOL bytes. Existing project attributes/editor settings, binary and exact-byte exceptions, Git configuration, and staged work are preserved; normalization remains an explicitly authorized separate migration.

### Fixed

- Give each host its own scaffold-owned hook command instead of one shell-agnostic string. Claude Code and Grok both inject `CLAUDE_PROJECT_DIR` and expand `${VAR}` in `command` themselves, so `.claude/settings.json` anchors on `"${CLAUDE_PROJECT_DIR}/.agents/tools/hooks/hook-paths.py"` with no bash `${VAR:-default}` modifier — Grok does not implement that modifier, and on Windows PowerShell the leftover text named an undefined variable and collapsed to `/.agents/...`, which Python opened as `C:\.agents\...`. Codex injects no project-root variable and expands nothing, so `.codex/hooks.json` keeps the plain cwd-relative `python -X utf8 .agents/tools/hooks/hook-paths.py --guard|--budget` and carries no `$` for its PowerShell to empty. The `python -c` launcher this replaces was host-agnostic but unreadable, duplicated across four files, and its Codex branch was dead: Codex never sets those variables, so it only ever fell back to the cwd-relative path. `upgrade` still converges the `python -c`, `${CLAUDE_PROJECT_DIR:-.}`, and split-quoted commands as managed identities. Host expansion is now modeled explicitly in the shell tests and in the E2E, which dispatches the anchored command from a drifted cwd after the host expands it.

- Invoke scaffold-owned Claude/Codex/Grok hooks through a `python -c` launcher that reads `CLAUDE_PROJECT_DIR` or `GROK_WORKSPACE_ROOT` in-process and has no `$` for the shell to expand. Grok on Windows PowerShell does not apply bash `${VAR:-default}`; the previous `"${CLAUDE_PROJECT_DIR:-.}/.agents/..."` command expanded to empty and Python opened `C:\.agents\tools\hooks\hook-paths.py`. The trailing `.agents/tools/hooks/hook-paths.py --guard|--budget` keeps reconciler and light-profile identity, and `upgrade` converges the quoted-placeholder commands as managed identities.

- Quote the entire `hook-paths.py` script path in scaffold-owned Claude/Codex/Grok hook commands (`"${CLAUDE_PROJECT_DIR:-.}/.agents/tools/hooks/hook-paths.py"`). POSIX shells already expanded inside one quoted word; Windows PowerShell/CreateProcess split the previous `"${CLAUDE_PROJECT_DIR:-.}"/.agents/...` form so Python received the repository directory and failed with `can't find '__main__' module`. Light-profile filtering and `upgrade` identity matching ignore those quotes, and `upgrade` converges the split-quoted commands as managed identities.

- Follow up PR #9 without reverting its routing or answer-leakage fixes: parse Lark discovery metadata as YAML, reject triggers present only in comments, and remove new exact-English safety/exception gates while preserving all installed safety instructions. Add verifier-tested confirmation, untrusted-content, and file-boundary scenarios rather than treating prose matches as enforcement.
- Restore outcome checks to four docs/tooling evaluation cases that had become route-only when optional decision-depth fields were removed. Require the requested comparison, preserved decisions, and reconciled consumers without imposing an output template; keep project-required records exact. The live intention suite now has 107 scenarios; no live-model pass is implied.

- Restore decisive routing tokens dropped by the native-first pass (`飞书`/`Larksuite`, `CONTEXT.md`/`CONTEXT-MAP.md`, add/move/rename, analyze/code-review destinations, and the AGENTS.md/CLAUDE.md exclusion) and make the lark-cli other-interface exclusion unambiguous.
- Keep lark-cli resident identity, confirmation, untrusted-data, and path-containment rules mechanically checked; domain fast paths now defer to those identity/uncertainty exceptions instead of forbidding needed preflight.
- Stop live-eval adapter prompts from assigning expected observation values, alias candidate skill names onto canonical workflows, and drop optional decision-depth/ceremony keys that the revised skills no longer teach.

- Recognize clear specification approval by context rather than rejecting short acknowledgements; adaptive wording-only edits no longer invalidate approval, while persistent runtime digests remain exact. Stop forcing migration interviews for already coherent release pipelines.
- Let selected Lark CLI tasks check unclear identity/contracts before consequential actions instead of enforcing a call quota or failed-write-first discovery. Do not treat contradictory exit/envelope signals as success or override an explicitly selected connected interface.

- Fixed an `agent-scaffold` E2E fixture that had silently degraded into a no-op: it corrupted the managed `AGENTS.md` block by replacing one specific resident sentence, so any legitimate rewording made the injection match nothing and left "verify rejects managed AGENTS block drift" passing vacuously. The fixture now corrupts the block positionally and asserts that the mutation really changed the file.

- Corrected trunk-guard diagnostics that required `.worktrees/` creation even when a user or workbench had already supplied a linked task worktree; primary-checkout protection is unchanged.

- Anchored the scaffold-owned Claude/Codex hook command's script path on `${CLAUDE_PROJECT_DIR:-.}` so `hook-paths.py` is found when the host's hook `cwd` drifts off the project root (a `cd`, a worktree, or a temp directory), which previously failed with `can't open file '.../.agents/tools/hooks/hook-paths.py': No such file or directory`. The `:-.` floor keeps the cwd-relative path on hosts that export no project-root variable (Codex/Grok run hooks from the project root), so they are unchanged; `upgrade` converges the prior relative-path commands as managed identities.

- Require valid baseline execution, trigger, and scope before accepting an evaluation comparison; reject historical false-green pairs while allowing a functioning baseline to fail the task oracle.

- Made live routing evaluations reject nonzero host exits, ambiguous/non-finite JSON, normalized-key collisions, escaped candidate files, incomplete usage, and boolean/number equality false positives; preserve observed failure usage and mark unknown measurements explicitly.
- Count cached input and whole-call model usage without double counting, and measure adapter wall time rather than labeling API duration as elapsed time. Old and new token measurements require fresh paired runs.

- Skip authority-document budget work unless a payload path is `AGENTS.md` or `CLAUDE.md`, and skip per-file Git identity probes for edits already inside a linked worktree.

### Changed

- Audited all 18 catalog skills against current native-host capabilities and revised 15 entrypoints. Remove duplicated process/reporting templates, routine decision-record requirements, redundant reference reads and hypothesis/smell-pass quotas; retain project-required evidence, explicit test-first discipline, authorization, and durable runtime contracts.
- Make existing decisions and still-valid verification reusable across skill boundaries. Clarify selective installation, Claude's bundled/custom review name collision, and native skill visibility controls without adding a router, dependency, or global host setting.
- Replace changed resident prose-pinning assertions with payload/interface checks and scenario coverage. Expand live-host intention probes from 9 suites / 56 cases to 15 / 103, without claiming that manifest validation proves model efficacy or token savings.

- Reduced the `agent-scaffold` managed `AGENTS.md` block from 6,808 to 3,059 rendered characters (63 → 32 default-profile lines, 49 → 26 light-profile lines) while keeping every costly-to-miss rule resident: `done`'s ff-only push, the prohibition on merging or cleaning up externally managed worktrees, the canonical-contract statement that a greenfield install cannot get from project prose, and equal cross-language terminology names with no forced language. Explanatory prose, glossary field formats, budget parameters, topology authoring, and projection inventories remain in the existing conditionally loaded references.

- Replaced `agent-scaffold` substring fixtures that only restated managed-block prose with structural and generated-drift checks, as the harness constraint policy requires. The gates now assert required section anchors, exactly one marker pair, a resident size ceiling, and terminology load targets, and a new check reconciles this repository's `AGENTS.md` managed block against the installer's own rendered template. Resident wording is review-owned, so legitimate rewording no longer breaks CI, while a hand-edited managed copy fails closed.

- Made the `agent-scaffold` managed contract heading host-neutral (`## Agent Harness` instead of naming Claude Code + Codex): the block governs every Agent working in the repository regardless of host, while the body still identifies `.claude/` and `.codex/` as generated host projections. `upgrade` refreshes the installed heading; product support claims elsewhere remain dual-host specific.

- Separated session entry, task checkout, and lifecycle ownership in `agent-scaffold`: prefer task-local implementation/review sessions while retaining primary-checkout coordination and project-owned user preferences; reuse external worktrees without a new mode, controller, or automatic cleanup. Added branch-local harness and PR/MR handoff guidance, refreshed the vendored contract, and wired real-Git entry-path regressions into the platform matrix.

- Added lightweight document-metadata guidance to `agent-scaffold`, `project-docs-organizer`, and `spec-writing`: optional flat `status`/`updated` fields and context-aware reading, with conventions and extensions left to project Agents rather than a universal schema or lifecycle gate.

- Strengthened native `autopilot` composition with approved-decision reuse, bounded evidence handoffs, capability/cost-aware delegation, integrated review, and verified remote delivery; no new skill or mandatory state/controller was added.
- Extended `code-review` to evidence-first feedback triage and revision freshness while preserving reviewer-only authority; aligned `tdd` discovery with explicit user or project policy and bounded external research by decision value.
- Replaced TDD sentence/keyword quotas with distribution and attribution invariants, retaining generic catalog validation and adding live routing cases rather than claiming prose matching proves behavior.

- Made scaffold-owned Claude/Codex hooks invoke `python -X utf8 "${CLAUDE_PROJECT_DIR:-.}"/.agents/tools/hooks/hook-paths.py --guard|--budget` directly, dropping the Git-alias plus Bash launcher from the Edit/Write hot path. `hook-launcher.sh` remains installed for project-owned Bash hooks. Upgrade replaces the previous Git-alias commands as managed identities.
- Reviewed the Lark command cache against official `lark-cli` v1.0.93 on 2026-09-04: `calendar +get` does not include attendees or rooms (`+list-attendees` is the attendee path), share-token joins use `calendar +join-event`, official meeting coverage includes `lark-meeting`, and the documented sheets surface stays on `+` shortcuts after the legacy command surface was removed. `apps +cache-clear` and cwd-relative file paths remain the agent-facing safety boundary.

## [v6.1.0] — 2026-09-04

### Changed

- Made `project-docs-organizer` and `tooling-conventions` use compact inline decision deltas for contract-preserving maintenance while reserving full decision records for material information-architecture, command-boundary, contract, or placement changes.
- Reworked the live Agent Skill adapter to derive route vocabulary from the checked-out catalog, preserve host-classified workflows, normalize only route/workflow/key spelling, and stop synthesizing expected fields from prompt heuristics.
- Added an explicit `code-review` exclusion to the `analyze` routing description so defect review of a concrete change set is decided on the always-resident routing surface, not only inside the body.
- Reduced the scaffold-managed `AGENTS.md` harness block while preserving its worktree, authority, ownership, trust, and checkpoint boundaries.
- Added an always-on, project-owned terminology contract to `agent-scaffold`: every Agent, skill, and subagent consumes the declared glossary; multilingual glossaries may define equal canonical equivalents per language without imposing a primary discussion language; multi-context repositories can route through `CONTEXT-MAP.md`; and empty glossaries are never seeded or overwritten during upgrades.
- Made terminology topology proportional: projects may model contexts up front or evolve from a flat glossary to subject groups and then mapped contexts, while early projects with insufficient evidence require focused owner input instead of invented domains.
- Moved the live Agent Skill host adapter into `evals/agent-skills/host_adapter.py` and updated routing suites to invoke it through the repository's Python runtime instead of requiring a user-level `PATH` installation.
- Recast `deep-interview`'s one-to-three question range as a soft default, allowing larger structured batches for independent low-effort intake while preserving sequential probing for branching or consequential decisions.
- Extended `spec-writing` to preserve semantic boundaries, distinguish current from target behavior, compare material implementation options, resolve detail against the project's authority model, and keep only high-value rationale in the reader document.
- Reduced reference duplication without changing load boundaries: the `project-docs-organizer` numbering enable gate is hosted once, `agent-scaffold` budget numbers and override variables live only in `authority-docs.md`, the `agent-scaffold` retrofit reference no longer restates the plan/apply workflow, and `autopilot`/`deep-interview` persistent-runtime references defer stop conditions to their resident hard rules.
- Clarified in `agent-scaffold` that `scripts/check-agent-scaffold.sh` is this repository's CI guard, not an installed asset, and matched `tooling-conventions`' stale-path search example to fixed-string matching.
- Routed general defect review from `ai-slop-cleaner`'s reviewer-only mode to `code-review`, and scoped `analyze`'s two evidence rankings to their modes so explanation and causal investigations no longer carry conflicting ladders.


### Added

- Added consumer skill-selection guidance, a dated whole-catalog audit, on-demand composition/feedback references, and review/TDD plus delivery-boundary evaluation cases with explicit measurement limits.

- Added deterministic live-adapter and verifier regressions plus positive, negative, and confusable routing suites for proportional documentation and command governance.
- Added a README catalog-count parity gate to `validate_skills.py`: a declared `catalog of N reusable` count must match the `skills/` directory inventory, and a README that declares no count has nothing to drift.
- Added `domain-modeling`, adapted from Matt Pocock's MIT-licensed skill, for active terminology discovery, ambiguity challenges, user-selectable up-front or incremental context modeling, evidence-based glossary partitioning, and atomic `CONTEXT.md`/`CONTEXT-MAP.md` migration.
- Added `spec-writing`, a focused skill for concise human-facing requirements and architecture documents that preserves settled meaning, keeps material rationale with the reader narrative, and routes working history to separate records.

### Fixed

- Collapsed scaffold PreToolUse/PostToolUse work into one Python process: skip the separate version probe, classify linked vs primary worktrees from `.git` metadata, run `git check-ignore` only when a primary-worktree edit might be blocked, and emit the authority-doc nudge without jq or a second interpreter, cutting Windows hook latency from extra git/cygpath/python spawns.
- Set scaffold-owned PreToolUse/PostToolUse hook `timeout` to 30 seconds and taught `hook-paths.py` to parse Grok `toolInput`/`workspaceRoot` as well as Claude/Codex `tool_input`, so Windows Git-Bash hook chains no longer fail-open on Grok's 5-second default.
- Made live evaluation gate adapter completion and candidate selection separately from behavior so positive, negative, and confusable routing failures cannot be hidden by normalized metadata; selection checks honor explicit positive-case overrides, and malformed adapter input now returns a stable failed envelope instead of crashing in the exception path.
- Corrected the stale public-catalog count in `compatibility.md` and removed hard-coded catalog counts from `AGENTS.md` and `compatibility.md` prose so repository-derived skill counts stay in the inventory-checked README instead of drifting across authority documents.
- Made the hook launcher's Bash availability guard an explicit conditional, preserving its fail-closed behavior while satisfying the Linux CI ShellCheck rule.
- Made the primary worktree's checked-out branch the default active trunk, recorded that trunk per generated change branch for `done`, and guarded the primary worktree by Git role rather than fixed branch names.
- Made `worktree.sh done` leave and target worktrees explicitly in its generated guidance, validate retry settings before merge or push, retry transient Windows sharing violations while the worktree remains registered and clean, and retry only empty residual directories after Git unregisters them, without force or recursive deletion.
- Made scaffold-owned Windows hooks enter through Git for Windows and select its Bash explicitly, avoiding accidental resolution to the native WSL launcher; hook payloads now parse stdin once without argv/environment-size exposure, and malformed guard input fails closed while the document-budget hook remains advisory.
- Made hook reconciliation and verification compare complete managed hook/group JSON rather than command strings alone, so drift in `type`, `statusMessage`, or future execution fields is repaired and reported.
- Bound `worktree.sh done --dir` to an exact registered worktree in the helper's own common Git directory before reading status or merging, preventing a foreign repository or same-named branch from crossing the lifecycle boundary.
- Replaced symlink projections atomically without unlinking the prior projection first, preserving the old link or placeholder when replacement fails.
- Documented `deep-interview` persistent-mode gates that previously existed only in the runtime: `crystallize` requires at least one recorded `pressure_pass` round, every answer must carry one of the four provenance tags, the `gate` exit-4 wording accounts for waivers, and `--depth`/`--threshold` gate values are published.
- Corrected `work-protocol` state documentation: `blocked` is resumable rather than terminal, only `test`/`verify`/`verification`/`ci`/`quality-gate` evidence kinds count toward the `done` gate, exit classes `5`/`6` are listed, and forced workspace removal evidence records the reason and forced flag.
- Documented `autopilot`'s `abort --reason` path to the `aborted` terminal in the persistent-runtime reference.
- Fixed a stale `semver-release` pointer that sent readers to `SKILL.md` for created tag forms now defined by the prerelease increment rules, added the missing alpha increment rule, and surfaced the extractor's fail-closed contract in its `--help` text.
- Added a `code-review` routing exclusion so read-only explanation or causal investigation without a change set routes to `analyze` on the always-resident surface.


## [v6.0.0] — 2026-08-25

### Added

- Added a cross-platform catalog-health gate and focused fixtures for per-route resident-context budgets, duplicate routing metadata, and non-regular published payload entries.
- Added a dated compatibility/verification matrix and a documentation maintenance policy that separate format validation, installer discovery, host wiring, runtime behavior, and unverified targets.

### Changed

- Refreshed the dated compatibility evidence against current Codex skill, plugin, hook, and configuration documentation, and clarified that the installer's `.claude-plugin/plugin.json` grouping manifest is not a native Codex `.codex-plugin/plugin.json` package.
- Compressed the six longest published routing descriptions while preserving their decisive triggers and adjacent-skill exclusions, reducing always-resident catalog metadata without adding a new route.
- Separated execution topology from durable control state across harness guidance: one Agent remains the default, ephemeral subagents require bounded independent work and compact returns, project-owned subagents require a repeated stable role, and host durable goals precede persistence runtimes unless explicit machine-state semantics add value.
- Tightened `autopilot`, `ralph`, and `work-protocol` selection boundaries to avoid duplicate controllers, overlapping writers, and unnecessary persistent state.
- Reworked README and maintainer guidance to use bounded compatibility claims, identify `skills@1.5.17` as an audited CI pin rather than upstream latest, and use `--skill '*'` when installing the complete catalog to only Claude Code and Codex.
- Updated the Lark command cache to the official `lark-cli` v1.0.89 safety boundary for `apps +cache-clear`: an imperative clear request is not confirmation, the first call must not self-supply `--yes`, and the environment must be explicit.
- Established canonical architecture and development pages, reduced README and AGENTS to audience-specific entry points, and updated documentation ownership and navigation.

### Fixed

- Made the generated `autopilot`, `deep-interview`, and `ralph` runtimes reject non-finite JSON constants at state and input boundaries, forbid them in state and CLI output, and attempt a best-effort parent-directory sync after atomic state replacement on POSIX hosts.
- Made the real-installer payload smoke test fail before file comparison when either source or installed skill contains a symlink or special filesystem entry, closing the `find -type f` omission boundary.
- Documented Codex's two independent gates for project-local hooks: project trust plus review of each exact non-managed hook definition, with re-review after a hook hash changes.
- Documented that Claude Code checkpoint restore skips symlinked and hard-linked files, which affects this harness's `CLAUDE.md` and project-skill projections.
- Reconciled the dogfooded `.agents/skills/README.md` with the scaffold template's project-owned third-party placement policy.
- Repaired the local catalog-root install example so it remains one copy-pasteable command instead of wrapping inside inline code.

### ⚠ Breaking

- Removed `skill-eval` from the published catalog and installer manifest. It now lives under `.agents/skills/skill-eval` as a project-private harness skill, with its generated runtime and evaluation contracts retained for this repository's CI and maintainers.

## [v5.0.0] — 2026-08-21

### Added

- Added `docs/harness-constraint-policy.md`, a decision rule for keeping mechanical controls around costly machine state while leaving reversible single-session reasoning model-native.
- Added live positive/negative/confusable routing suites for `analyze`, `autopilot`, and `deep-interview`. CI validates their manifests, while behavioral acceptance requires a real `agent-skill-host-adapter`; fake adapters are explicitly not treated as model evidence.
- Added `skill-eval`, an independently installable Python 3.8+ standard-library evaluation harness for baseline/treatment runs materialized in a clean detached worktree at one resolved commit. It gates positive, negative, and confusable routing, deterministic verifier evidence, changed-path scope, repository isolation, complete cost metrics, pair comparability, and absolute/relative budgets; an offline TDD fixture makes the contract executable in CI without a model or network.
- Added `work-protocol`, an optional durable task protocol for cross-session, multi-writer, or high-risk delivery. It owns `.agents/work/<task-id>/` artifacts, compare-and-swap state, one expiring and recoverable loop-owner lease, hash-chained evidence, current-cycle verification, commit-pinned reviewer snapshots, isolated writable worktrees, path ownership, and safe cleanup while leaving Agent reasoning and tool use to the native host.
- Added one maintainer SSOT and deterministic generator for both P0 runtimes, plus behavioral, concurrency, repository-mutation, lease, evidence-integrity, worktree-ownership, symlink-boundary, and Python-floor regressions.

- Added `tdd`, an explicitly triggered, stack-neutral RED-GREEN-REFACTOR skill adapted from Matt Pocock's MIT-licensed TDD skill. It derives seams, independent oracles, test levels, working directories, and verification commands from target-project evidence; covers effects and doubles, legacy systems, generated code, concurrency, compatibility and migrations, security, performance, data/ML, infrastructure, and embedded targets; and ships a per-skill contract plus focused regressions against ecosystem defaults and rigid seam, assertion, mocking, or refactoring rules.
- Migrated eight reusable workflows from the former bundled runtime into independently installable
  catalog skills: `analyze`, `ai-slop-cleaner`, `autopilot`, `best-practice-research`,
  `code-review`, `deep-interview`, `prototype`, and `ralph`. `autopilot`, `deep-interview`, and
  `ralph` ship self-contained standard-library Python state runtimes plus behavioral regressions;
  no migrated skill requires a separate project CLI.
- Added one maintainer source and deterministic generator for the standalone `autopilot`,
  `deep-interview`, and `ralph` runtimes, plus cross-platform CI regressions for generation drift,
  interruption, corruption, recovery, concurrency, path safety, worktrees, non-Git roots, and
  terminal behavior. CI also exercises the declared Python 3.8 compatibility floor in addition to
  the Linux/macOS/Windows Python 3.11 matrix.
- Folded research optimization and adversarial end-to-end QA into on-demand `ralph` profiles
  instead of publishing duplicate loop engines. Multi-agent delivery is intentionally outside this
  catalog and remains the responsibility of PairRoom.

- Added `lark-cli`, one lean 飞书/Feishu/Lark entry point that replaces the official
  skill-per-domain context fan-out with eight conditionally loaded domain references. It
  preserves explicit user/bot identity continuity, reference-backed fast paths with targeted
  command-drift discovery, raw OpenAPI fallback, mail/send confirmation, untrusted-content
  handling, and high-risk write gates.

### Changed

- Merged the standalone `trace` route into `analyze` as a causal-investigation mode, preserving competing hypotheses, falsification, and discriminating probes while removing one overlapping routing surface.
- Made `autopilot` and `deep-interview` model-native by default for ordinary single-session work. Their generated state runtimes remain available as opt-in control planes for resumability, cross-session handoff, formal audit, or other cases where durable state materially helps.
- Per-skill contract modules are now targeted and optional. Validation still rejects orphaned modules, while prompt-only semantics move to `SKILL.md` and evaluations instead of requiring one brittle phrase-checking module per skill.
- Registered the reviewed high-risk targeted-contract subset so accidental module deletion fails validation, removed exact resident-policy phrase fixtures from the `autopilot` and `deep-interview` contracts, kept runtime/schema checks mechanical, aligned `autopilot` with explicit-only TDD routing, and made deep-interview research conditional on decision value.
- Workflow control state now uses the skill-neutral
  `.agent-workflows/<workflow>/<session>/<id>.json` contract. Runtime mutations use atomic
  replacement, single-generation backups, command locks, monotonic revision/CAS checks, bounded
  inputs/history, token-owned locks, explicit Git worktree/branch binding, portable path segments,
  and a non-Git `--root` fallback. Read-only discovery has no filesystem side effects; newest-first
  `list --limit`, `--latest`, `doctor`, `recover`, `unlock`, and explicit `rebind` cover normal resume
  and repair without manual JSON editing.
- Deterministic workflow output is compact by default, with opt-in `--full` state and bounded
  `history --tail`, avoiding repeated full-history context growth. State loads validate complete
  workflow schemas and derived counters/formulas without leaking tracebacks. Plan/spec and JSON input
  paths must exist inside their allowed roots and may not traverse symlinks.
- Restored topology-aware deep-interview behavior: active-component × dimension scoring, original
  greenfield/brownfield ambiguity weights, weakest-target rotation, ontology stability, challenge
  modes, stall escalation, round guards, explicit waivers, pressure-pass/content gates, and separate
  `crystallize → approve → complete` states with a verified spec digest.

- `lark-cli` domain references now act as a maintained command cache for stable, high-frequency
  operations. Known IDs and URLs normally take one business call; human-readable targets take at
  most one resolver plus the action. Broad help/schema preflight, duplicate discovery, and routine
  post-write readback are rejected by the catalog contract, while exact help/schema remains the
  fallback for real CLI drift and low-frequency APIs.
- `lark-cli` now treats already loaded instructions, domain references, successful command shapes,
  and help/schema output as a trusted session-local context cache. Related turns skip duplicate file
  reads while the exact contract remains present; context loss, a new domain, or real CLI drift
  reloads only the smallest missing part. Recipients, payloads, confirmations, `--yes`,
  `--confirm-send`, and idempotency keys remain transaction-scoped and are never inherited by a new
  logical action.

### Fixed

- Canonicalized the `skill-eval` Python executable before applying repository-boundary checks, so setup-python interpreter symlinks remain valid without allowing arbitrary executable escapes.
- Accepted platform aliases for the bound worktree root in workflow JSON and artifact paths while continuing to reject descendant symlink traversal and resolved paths outside the worktree.
- Prevented validation imports from writing `__pycache__` files that could contaminate installed-payload comparisons later in the same CI job.

### ⚠ Breaking

- The standalone `trace` install target is removed. Existing consumers must replace it with `analyze`, whose causal-investigation mode preserves the read-only hypothesis, falsification, and discriminating-probe workflow, and remove stale `trace` projections to prevent duplicate routing.

### Removed

- Removed six prompt-only keyword contracts (`analyze`, `trace`, `ai-slop-cleaner`, `best-practice-research`, `code-review`, and `prototype`). Executable, concurrency, release, Git-safety, and evaluation contracts remain.

## [v4.1.2] — 2026-07-26

### Fixed

- The release workflow no longer deadlocks against its own reusable validation call. `v4.1.1`
  derived validate.yml's concurrency group from `github.workflow`, which resolves to the *caller*
  inside a `workflow_call` and therefore evaluated to release.yml's own `release-<ref>` group; the
  called workflow queued behind a caller that never cancels, so no GitHub Release was published
  for that tag. The group is now a literal `validate-skills-<ref>`, and validation rejects both a
  `github.workflow`-derived group and any group shared with release.yml.

## [v4.1.1] — 2026-07-26

### Added

- Per-skill catalog contracts now live in `scripts/contracts/<skill>.py`, one module per
  `skills/<name>/`, discovered by filename. Validation now fails when a skill has no contract
  module or a module names a skill the catalog does not ship, so coverage cannot silently lapse.
- Dependabot keeps the SHA-pinned workflow actions and the pinned validation requirements moving.

### Changed

- `validate_skills.py` keeps only catalog-wide rules and shrank from 1558 to 510 lines; shared
  state and path constants moved to `catalog_core.py`. The flat module API is re-exported, so the
  regression suite and any external caller are unaffected.
- Both workflows now pin `actions/checkout` and `actions/setup-python` by commit SHA, cache the
  pinned pip requirements, and supersede an in-flight validation run for the same ref while never
  cancelling a tag run.
- `agent-scaffold` contracts now state that everything under `.agents/tools/` is a managed copy
  refreshed by `agent-scaffold upgrade`, not a hand-editable file.
- Validation runs on trunk pushes and pull requests instead of every branch push, so a PR branch
  no longer runs the full three-platform matrix twice. Validation rejects a reintroduced
  `branches: ["**"]`.

### Fixed

- Release-note extraction fixtures are now written byte-exact instead of inheriting `os.linesep`,
  and a CRLF changelog is covered explicitly so the LF release-note guarantee is enforced on
  every platform rather than only where the runner happens to translate line endings.

## [v4.1.0] — 2026-07-21

### Added

- `semver-release` now prefers changelog-backed, tag-triggered publication for a new release
  path, with a one-time adoption offer before changing an existing repository's release
  infrastructure.
- Release-note extraction now treats the complete repository tag as an opaque exact identity and
  fails closed on missing, duplicate, malformed, mismatched, calendar-invalid, or empty changelog
  sections. Executable fixtures cover stable, prerelease, prefixed, unprefixed, and custom tags.
- This catalog now dogfoods that model: stable and numbered-prerelease `v` tags invoke the full
  reusable validation matrix, extract notes from the tagged commit, publish the GitHub Release
  only after validation, and verify the resulting tag, notes, and release state without replacing
  an existing release.

### Changed

- Release guidance now keeps the repository's semantic version separate from its complete tag
  format and preserves retained generated-notes, tag-only, external-handoff, direct-publisher,
  and direct-forge models instead of silently migrating them.

### Fixed

- `agent-scaffold` authority-document budgets now support character limits alongside advisory
  line limits, allowing managed contracts to keep semantic source lines without enforcing hard
  wrapping.

## [v4.0.1] — 2026-07-19

### Changed

- Catalog reference validation now accepts equivalent imperative load-boundary wording while
  still requiring each on-demand reference to state a conditional load boundary near the top.
- Resident documentation and tooling workflows now route decision-record field detail to their
  canonical references instead of carrying a second always-loaded copy.
- Project documentation numbering is now evidence-gated instead of default-on when a dedicated
  tree lacks a convention; absence of a convention alone no longer triggers path prefixes.
- Tool command contracts now preserve project-owned CLI, language, output, and state mechanisms;
  only safety and behavior cards supported by the command's Contract Profile are applied.

### Fixed

- README skill summaries now participate in the documentation/tooling domain guards, preventing
  public catalog copy from retaining behavior that those skills have retired.
- `conventional-commit` now treats mixed-ownership hunks within one path as a staging boundary
  and requires inspection of the actual cached patch before commit.
- Ordinary commit mode now stops on in-progress merge, rebase, cherry-pick, revert, bisect, and
  unresolved-conflict states even when `HEAD` remains attached.
- Ordinary commit verification now proves that the new commit contains the exact reviewed index
  tree and directly advances the recorded parent, including the unborn-branch case.
- `semver-release` now rejects active Git operations in its read-only plan even when the branch is
  attached and the porcelain worktree status is empty.
- `agent-scaffold` trunk-guard guidance now requires explicit authorization for a trunk edit;
  merely mentioning a trunk branch no longer appears to authorize the escape hatch.
- The pinned `npx skills` installation smoke test now compares every installed skill's complete
  file inventory and bytes, covering executable scripts and assets as well as references.
- `semver-release` now derives completion from repository policy instead of treating a forge
  release and URL as universal; explicit tag-only, workflow, registry, artifact, and handoff
  boundaries remain valid and are verified only when applicable.
- The structural tooling inventory checker now resolves Python 3.8+ through `PYTHON_BIN`,
  `python`, `python3`, or Windows `py -3` instead of rejecting non-`python` environments.
- The release planner no longer treats a standalone stale `REBASE_HEAD` as an active rebase;
  worktree-aware `rebase-merge` or `rebase-apply` state remains blocking.
- Non-conventional merge commits now remain audit-visible as `kind: "merge"` without masking the
  Conventional Commit signals in their child history; explicit merge-level signals still count.

## [v4.0.0] — 2026-07-19

### ⚠ Breaking

- `tooling-conventions` retires its exactly-one surface taxonomy and semantic manifest contract.
  The bundled `<skill-dir>/scripts/manifest-check.sh` is replaced by
  `<skill-dir>/scripts/inventory-check.sh` without a compatibility wrapper or legacy mode;
  `MANIFEST_CHECK_SKIP` is replaced by `INVENTORY_CHECK_SKIP`.
- `project-docs-organizer` removes `references/zone-catalog.md` and the universal numbered-zone
  vocabulary without a compatibility alias. Consumers must derive project-owned information
  architecture from the new classification methods instead of reusing fixed semantic ranges.

### Changed

- `project-docs-organizer` now selects reader, task, domain, product, content-purpose, and
  lifecycle lenses from repository evidence, records an IA decision before mutation, and treats
  numbering as optional sibling-local presentation rather than cross-project classification.
- `agent-scaffold` now publishes explicit authority-document freshness, residency, scope, and
  conflict laws while leaving third-party skill placement and installation policy project-owned.
- Tool governance now derives Job Boundaries, Contract Profiles, and project-owned Placement
  Decisions through eight boundary/constraint method cards, and requires a Tool Governance
  Decision Record before recommendations or mutation.
- The optional checker now accepts a path-only structural TSV with opaque project-owned columns,
  keeps `tools/tools-inventory.tsv` only as its no-argument default, and derives the scan root
  from an explicit `TOOLS_DIR` or the inventory location. Semantic policy remains target-owned.
- Deterministic fixtures cover default and custom command roots, separated inventories,
  directory non-coverage, syntax and reverse drift, warn/enforce behavior, and safe preflights.

### Fixed

- The structural inventory checker now rejects an exact `..` path as a blocking normalization
  failure even when its row requests warning-level handling.
- Inventory fixtures now compare canonical scan roots across Windows, macOS, and Linux and carry
  the indirect-call ShellCheck annotations required by the CI runner.

## [v3.0.2] — 2026-07-17

### Docs

- Catalog maintenance now documents the pinned `npx skills` help/removal hazard and the safe,
  repository-external global-update workflow.

## [v3.0.1] — 2026-07-17

### Fixed

- E2E temporary-directory guards now use explicit control flow and version-compatible
  ShellCheck annotations for cleanup functions invoked indirectly by `EXIT` traps.

## [v3.0.0] — 2026-07-17

### ⚠ Breaking

- `tooling-conventions` moves its reusable checker from `manifest-check.sh` to
  `scripts/manifest-check.sh` and its schema guidance into
  `references/manifest-schema.md`; no compatibility wrapper is retained.

### Changed

- `conventional-commit`, `semver-release`, `project-docs-organizer`, and
  `tooling-conventions` now keep only invariants, workflow skeletons, output contracts,
  and explicit on-demand routers resident in `SKILL.md`.
- `semver-release` adds a read-only, JSON-capable planner for strict reachable SemVer
  bases, shallow-history boundaries, conventional-commit bumps, prerelease promotion,
  explicit targets, and tag ambiguity.
- Release-note ownership is now project-defined; committed changelogs, fragments,
  generated notes, and forge-native notes remain valid, and the planner exposes the
  generic `release_notes_base` range instead of a changelog-specific field.
- Its planner regression suite now covers first releases, empty release ranges,
  unclassified histories, canonical prerelease precedence, same-commit build metadata,
  explicit prerelease advancement, invalid targets, detached HEAD, and real shallow clones.
- `project-docs-organizer` now treats information architecture and numbered zones as
  project-owned choices instead of imposing a complex-project template.
- Catalog validation now enforces lean resident budgets, metadata-only trigger boundaries,
  direct on-demand routing, and conditional load declarations for references.
- Validation and agent-scaffold test entry points now reject unknown arguments before
  doing work, and E2E temporary-directory setup fails closed.
- The optional tooling manifest checker now rejects masked/extra CLI arguments, path
  traversal and non-normalized rows, invalid audit levels, malformed directory rows,
  and temporary-directory setup failures.
- Recursive temporary-directory cleanup now requires a canonical parent, an entry-specific
  prefix, and a non-empty generated suffix; agent-scaffold and tooling regression suites
  inject both creation failures and forged broad paths before target mutation.
- Public scaffold, worktree, relink, validation, manifest, and release-planner entry points
  now reject help mixed with invalid arguments, missing flag values, and extra positional
  arguments before performing their default work.
- Scaffold-managed runtime, hook JSON, authority-contract, ignore, attributes, subagent, and
  symlink updates now use unique destination-local candidates and atomic replacement. Managed
  directory symlinks are rejected before traversal so they cannot redirect writes outside the
  repository, and unrelated legacy temp-name paths remain untouched.
- The installed worktree helper now anchors repository operations to its own location, so commands
  remain correct when invoked from outside the repository. Detached release worktrees use portable
  ref-plus-commit directory names and the guarded `worktree.sh done` cleanup path; dirty release
  outputs remain in place, unsafe temporary registry paths fail closed, and no workflow recommends
  force removal.
- The optional tooling manifest checker now enforces `entry_for` surface semantics and declared
  public/installed CLI-contract evidence when those columns are present; a source comment that
  merely mentions `--help` no longer creates false assurance.
- Repository onboarding now links the complete development gates and changelog, with focused
  regression suites documented as a general catalog testing surface.

## [v2.0.0] — 2026-07-17

### ⚠ Breaking

- `agent-scaffold` replaces the identical `init` / `retrofit` commands with one idempotent
  `apply` mode. `--profile default|light` replaces the negative worktree selector, and
  `upgrade` now refreshes only the current managed layout.
- The single public entry point is now `agent-scaffold.sh`; the historical
  `harness-init.sh` name is removed without an alias.
- Old runtime-path migration, retired formatter cleanup, package/Husky caller rewrites,
  deprecated no-op selection flags, and their verification fixtures are removed outright.
  Current modes inspect and reconcile only the current harness contract.
- `agent-scaffold` installs only harness-owned runtime and contract content. Formatter,
  example-agent, hook-manager, package, CI, project prose, nested-contract, and Codex
  settings choices remain project-owned reference recipes.

### Changed

- Catalog skills now route on-demand depth through category-named `references/*.md`
  files instead of root-level catch-all `reference.md` documents.
- `agent-scaffold` now uses an internal managed-assets manifest and a deterministic Python
  core for asset resolution, hook JSON, and read-only reports while retaining one public
  Bash entry point. Target assets live under `assets/`; installer internals live under
  `scripts/`.
- `plan`, `doctor`, and `verify` support schema-versioned `--json` output with stable check
  IDs, statuses, paths, fixes, profile, and `plan.apply_mode`.
- `plan` and mutation preflight now share one inspection model. `apply` rejects managed runtime
  drift that requires `upgrade`, while `verify` checks the complete managed AGENTS block and
  manifest-owned line invariants in addition to runtime, hooks, links, and projections.
- The resident `SKILL.md` is reduced to routing, invariants, and workflow. Current retrofit
  and diagnostic guidance is loaded on demand; maintainer E2E recipes no longer ship as
  skill reference content.
- Deterministic core behavior is covered by focused Python unit tests; generator/import and
  conflict preflights live in an internal failure-domain suite, while the one public E2E command
  remains responsible for real installation, symlink, worktree, hook, profile, and projection
  interactions.

## [v1.0.0] — 2026-06-30

First stable release of the **`sean2077/skills`** catalog — a universal
[SKILL.md](https://github.com/anthropics/skills) collection of reusable agent skills
installable into any project via `npx skills` (Claude Code + Codex and other
Agent-Skills hosts).

### Added

- **`conventional-commit`** — create one local git commit with a Conventional Commits
  subject whose summary language follows repository history, defaulting to English when
  history is absent or unclear.
- **`semver-release`** — cut a semantic-version release from conventional commits: infer
  the MAJOR/MINOR/PATCH bump since the last tag, update `CHANGELOG.md` and the version
  file, create the release commit and annotated tag, optionally publish a GitHub/GitLab
  release, and push. Handles prerelease (beta/rc) and promotion to final.
- **`project-docs-organizer`** — build, restructure, or clean up a project's documentation
  system: README files, `docs/` trees, onboarding/maintainer docs, ADRs, specs, plans,
  runbooks, archives, and documentation navigation.
- **`tooling-conventions`** — govern a project's `tools/` or `scripts/` directory at scale:
  classify each script by surface, aggregate commands by failure-domain, enforce a script
  contract (`-h/--help` + exit codes, secrets hygiene, atomic + idempotent writes), and
  keep a machine-readable surface manifest in sync. Ships `manifest-check.sh`.
- **`agent-scaffold`** — install or retrofit the dual-host (Claude Code + Codex) agent
  harness into a project: the `.agents/` single-source-of-truth layout, worktree-per-change
  flow with a trunk-edit guard, `AGENTS.md` budget + format-on-edit hooks, the
  `CLAUDE.md`→`AGENTS.md` contract, skill symlinks, and a python subagent generator with a
  drift guard. One idempotent, merge-aware installer with `init`, `retrofit`, `plan`,
  `verify`, and `upgrade` modes.

### Infrastructure

- CI quality gates run on push/PR via `.github/workflows/validate.yml`:
  `validate_skills.py` (frontmatter, name↔dir, link + allowed-tools hygiene),
  `check-agent-scaffold.sh` (static gate), and `e2e-agent-scaffold.sh` (behavioral gate that
  installs the harness into a throwaway repo and asserts it works).
- The repository dogfoods the `agent-scaffold` harness (`.agents/` SSOT + `tools/agent/`), so
  the catalog is developed with the same governance it ships.

[Unreleased]: https://github.com/sean2077/skills/compare/v10.0.0...HEAD
[v10.0.0]: https://github.com/sean2077/skills/compare/v9.0.0...v10.0.0
[v9.0.0]: https://github.com/sean2077/skills/compare/v8.0.0...v9.0.0
[v8.0.0]: https://github.com/sean2077/skills/compare/v7.0.0...v8.0.0
[v7.0.0]: https://github.com/sean2077/skills/compare/v6.2.0...v7.0.0
[v6.2.0]: https://github.com/sean2077/skills/compare/v6.1.0...v6.2.0
[v6.1.0]: https://github.com/sean2077/skills/compare/v6.0.0...v6.1.0
[v6.0.0]: https://github.com/sean2077/skills/compare/v5.0.0...v6.0.0
[v5.0.0]: https://github.com/sean2077/skills/compare/v4.1.2...v5.0.0
[v4.1.2]: https://github.com/sean2077/skills/compare/v4.1.1...v4.1.2
[v4.1.1]: https://github.com/sean2077/skills/compare/v4.1.0...v4.1.1
[v4.1.0]: https://github.com/sean2077/skills/compare/v4.0.1...v4.1.0
[v4.0.1]: https://github.com/sean2077/skills/compare/v4.0.0...v4.0.1
[v4.0.0]: https://github.com/sean2077/skills/compare/v3.0.2...v4.0.0
[v3.0.2]: https://github.com/sean2077/skills/compare/v3.0.1...v3.0.2
[v3.0.1]: https://github.com/sean2077/skills/compare/v3.0.0...v3.0.1
[v3.0.0]: https://github.com/sean2077/skills/compare/v2.0.0...v3.0.0
[v2.0.0]: https://github.com/sean2077/skills/compare/v1.0.0...v2.0.0
[v1.0.0]: https://github.com/sean2077/skills/releases/tag/v1.0.0
