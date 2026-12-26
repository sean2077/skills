# Agent Scaffold design specification

**Status — Target design, implementation pending.** This specification describes a breaking redesign of `agent-scaffold`. [Architecture](architecture.md#project-convention-ownership), the [catalog skill](../skills/agent-scaffold/SKILL.md) and its tests describe the current implementation. The comparison baseline is `181b4bfc49040b212ecd6807d3b9a28e4d996ebb`. All examples below describe the target interface.

A developer should be able to fix a bug, test it and deliver it without opening a generic guide. A new Agent must be able to maintain the installed project even if the catalog skill is unavailable. Preserve the project's own knowledge, the boundaries that protect work and the tools that perform repeatable operations. Rely on the model and host for general engineering judgment.

[Reading paths](#reading-paths) · [Project contract](#project-contract) · [Installation](#installation) · [Worktrees](#worktrees) · [Ownership](#ownership) · [Breaking transition](#breaking-transition) · [Acceptance](#acceptance)

## Reading paths

Depth and frequency are independent. L0 helps the Agent select a route, L1 is enough to perform the task, and L2 holds exceptional cases and detailed reference material. Put frequent L1 commands directly beside L0 rules. A known destination can be opened directly. Keep the existing files and links as the navigation mechanism. No layer metadata, search service, mandatory index traversal or unified CLI is needed.

| Entry point | Immediately available | Read only for the relevant task |
|---|---|---|
| Catalog skill | A short discovery description selects setup, upgrade, verification and guidance audits. `SKILL.md` gives modes, switches, common calls, authority and result interpretation. | Link directly to project guidance, layout, host integration, subagent import, platform recovery, line endings and diagnostics. Keep catalog references inside the installable payload. |
| Installed project | The applicable `AGENTS.md` chain gives the rules and frequently used commands. Project facts live outside the managed block. | Link directly to the relevant glossary, project manual or installed guide. Ordinary work must have no dependency on the catalog. |

Count additional scaffold documents after the entry point. Applicable authority documents, project evidence, source inspection and tool calls are separate costs. A guide that only points to another guide adds a hop. The following paths assume the corresponding features are enabled.

| Task | Expected route | Extra generic reads |
|---|---|---|
| Fix a bug, add a regression test, commit, deliver or correct a README value | Use the project commands and applicable rules directly. | 0 |
| Change a domain concept | Read the relevant project glossary directly. Use the map only if the destination is unknown. | 0 |
| Design an Agent-facing CLI | Open `.agents/conventions/cli-design.md`. | 1 |
| Restructure documentation or maintain a formal specification | Open `.agents/conventions/docs.md`. | 1 |
| Add a project skill or regenerate a subagent | Open `.agents/README.md` for the command, or call the known helper directly. | 0–1 |
| Release | Use the installed release workflow when enabled. Open the detailed reference for exceptional cases. | 1, then details if needed |
| Routine asset upgrade or verification | Call the requested mode from `SKILL.md`. Follow diagnostics on failure. | 0 on success |

## Project contract

The following default rendering illustrates the information to keep resident. Preserve the managed markers and feature switches. The prose can evolve. Keep real project facts and local exceptions in project-owned text.

```markdown
<!-- agent-scaffold:start (managed; edit outside) worktree=on conventions=on release=off -->
## Agent Harness

Follow the applicable `AGENTS.md` chain in the task checkout. Preserve unrelated changes, including staged work.

Never edit the primary worktree. Reuse an assigned linked worktree or run `python .agents/tools/worktree.py new <name>` (`--sync` to fast-forward first). Leave external cleanup to its owner.

For authorized direct delivery, run `python .agents/tools/worktree.py done --dir <path>` from outside to merge, push and clean up. Respect mandatory reviews. Guard bypass requires explicit authorization.

Test observable behavior against independent expectations. Regression tests should expose the defect. Never weaken checks to pass. Update directly affected docs.

- CLI design → `.agents/conventions/cli-design.md`
- Specs and docs restructuring → `.agents/conventions/docs.md`
- Harness maintenance → `.agents/README.md`. Edit sources, never projections. Refresh managed files with `agent-scaffold upgrade`.
<!-- agent-scaffold:end -->
```

### Project-owned guidance

- During initial setup, reuse existing docs, language, layout, build system and policies. Put a few stable, frequently used commands beside their required working directory in the appropriate authority document. Intentional duplication of a short entry point is useful. Keep flags, environment variants, side effects and exceptional cases in the owning manual. Update directly affected shortcuts when commands change.
- Record project-specific source and generation relationships, test discovery and gates, delivery policy, responsibility for merges and any publication boundary. Preserve existing TDD requirements, review gates and authorizations. A prior grant stays valid within its scope. Routine edits do not trigger an unrelated documentation audit.
- For domain modeling, API naming and domain documentation, follow the project's declared glossary. During setup, look for an existing `CONTEXT-MAP.md` or `CONTEXT.md` when no route is declared. Link the real owner. Skip the lookup for unrelated work. Avoid empty glossaries. Keep language equivalents and avoided names in the glossary itself. Update durable concepts with the change, preserving exact identifiers and historical or compatibility uses of old terms.
- Keep checkout switching and handoff details where they matter. Changing directory leaves host permissions and loaded instructions unchanged. Recheck the applicable authority when switching. Give collaborators the absolute checkout and revision. Avoid a fixed startup checklist for every task.

### Installed guides

| Existing content | Destination and trigger |
|---|---|
| `tools-and-env.md` | Retire the file. Move CLI design into `cli-design.md`. Keep compact structured output, composable commands and common operations, strict disambiguation, bounded diagnostics, offline help, timeouts, resumability, safe writes and portable behavior. Let projects decide the implementation. Running a command never requires this guide. |
| `testing.md` | Retire the file. Keep independent expectations, observable behavior, meaningful regressions and intact quality gates in the enabled managed block. Let the project choose the test runner, mocks, coverage and TDD. Reproducing a defect does not require a prescribed execution sequence. |
| `git.md` | Retire the file. Keep user work protection and delivery authority visible. Use project and user rules for commit style, trailers and publication. |
| `terminology.md` | Retire the file. Put lookup examples and glossary creation guidance in setup references. Project terminology stays with its owner. |
| `specs.md` and `docs.md` | Retire `specs.md`. Combine formal records and restructuring in `docs.md`. Protect status, unresolved decisions, normative strength, units, unique rationale, dated evidence, ownership and links during moves and retirement. |
| [Third-party notices](../skills/agent-scaffold/NOTICE.md) | Preserve attribution with retained adaptations, including material moved into a different file. Ensure the notice remains reachable in each relevant distribution. |

## Installation

### Independent switches

Persist exactly three switches in the managed opening comment. Explicit choices override current-format selections. Fresh defaults apply on first installation. An omitted switch on upgrade keeps its recorded value. Contradictory options or corrupt selections fail before writes. There is no setup questionnaire.

| Switch pair | Default | Enabled behavior | Disabled behavior |
|---|---|---|---|
| `--worktree` / `--no-worktree` | On | Install `worktree.py`, its rules, ignore entries and the primary-worktree guard. | Omit scaffold worktree policy, tooling and guard. Respect any independent project policy. |
| `--conventions` / `--no-conventions` | On | Install both guides, their direct routes and the generic testing and documentation rules. | Omit the guides, routes **and** generic quality sentences. Preserve project instructions, glossary links and protections for existing work. |
| `--release` / `--no-release` | Off | Install the release runtime and one direct route to `.agents/tools/release/README.md`. | Omit the release assets and route. Preserve the project's own release process. |

All eight combinations must work. Keep the maintenance route independent of these switches. A feature selection says which assets are installed. It grants no authority to deliver or publish.

### Operations

Run from the authorized checkout. Keep the direct Python entry point and the thin Git Bash launcher. The installed runtime uses Python 3.8+ and the standard library on Linux, macOS and Windows. Require real symlinks. Keep installer interpreter discovery separate from host hook prerequisites.

| Intent | Operation | Responsibility |
|---|---|---|
| Initialize | `apply` | Preflight, install and verify assets in one invocation. Refuse managed drift that requires `upgrade`. The Agent adds only missing project facts for full setup. |
| Refresh | `upgrade` | Preflight, reconcile owned assets and verify the result in one invocation. The Agent repairs only guidance affected by that upgrade. |
| Preview | `plan` | Report the actual pending changes, conflicts and recommended action. Return `none` only when no asset, projection or other requested change remains. |
| Check | `verify` | Check the installed state, including active and retired assets, routes, hook wiring, links, projections, effective line endings and size advisories. |
| Diagnose | `doctor` | Probe the relevant interpreter and symlink prerequisites. Explain failures with a concrete remedy. |
| Audit project guidance | Agent-led review on request | Walk the project from its authority documents and check actual commands, owners, terminology and delivery boundaries against project evidence. |

`plan`, `verify` and `doctor` leave project state unchanged. Clean up transient capability probes. Skip a separate preview for routine authorized mutations. Always preflight the current state immediately before writing, even after a preview. Check the actual post-write state before reporting success. A failed post-check reports what changed and what remains. Repeating a successful operation with identical inputs leaves files unchanged.

Asset-only requests skip project prose edits. For full setup or affected guidance edits, verify the changed reader paths and rerun `verify` if the installed contract changed. Report asset verification, project-guidance coverage and observed host activation separately.

For example, a maintainer who wants to enable releases on an existing current-format installation runs `python <skill-dir>/scripts/harness-core.py upgrade --release` from the target checkout. The installer keeps the recorded worktree and conventions choices. It installs the release route and tools, verifies the result and returns one report. The Agent checks affected project references. No tag or release is created.

### Result contract

Use the individual tools directly. The installer and Agent-facing maintenance commands return one compact UTF-8 JSON result on stdout by default. `--verbose` adds diagnostics and per-item detail. `--human` requests a readable rendering. Keep progress off stdout. Host hook replies, file payloads and path streams keep their purpose-specific protocols. A subprocess starting successfully says nothing about the state it was supposed to change.

Keep successful results short. Include change counts and affected identities when useful. Preserve warnings, partial effects, failure reasons and a scoped recovery action in compact mode. A blocking error or incomplete operation returns a nonzero status. Omit empty fields and never emit secrets. These examples illustrate distinct outcomes.

```json
{"ok":true,"mode":"plan","action":"none"}
```

```json
{"ok":true,"mode":"upgrade","updated":4,"removed":2,"verified":true,"scope":"harness-assets","project_guidance":"not-assessed"}
```

```json
{"ok":false,"mode":"done","merged":true,"pushed":true,"cleaned":false,"reason":"cleanup_pending","next":"Close the lock holder and inspect the remaining directory before cleanup."}
```

## Worktrees

With `worktree=on`, every change, including documentation, uses an isolated linked worktree. Reuse an assigned one wherever it lives. Leave creation and cleanup to its lifecycle owner. Enforce the primary-worktree prohibition in the resident instructions and through the edit guard. Worktree creation and direct delivery each have a single common command. Preserve separate primitives for PRs, release packaging and recovery.

### Creation and synchronization

`python .agents/tools/worktree.py new <name>` uses the local trunk without network access. Preserve explicit trunk and branch-type selection. Return the absolute checkout, branch, trunk, base revision and sync state. Record the trunk for delivery. Add `--sync` only when remote synchronization is wanted.

| Observed after fetching the configured upstream with `--sync` | Required outcome |
|---|---|
| Equal | Create at the checked revision. |
| Behind, safe fast-forward | Fast-forward the identified trunk and create from the updated tip. |
| Ahead | Preserve local commits, create from the local tip and report the ahead count. |
| Diverged or an update could overwrite user work | Stop before updating the trunk or creating the worktree. Report the conflict. |
| Missing upstream, ambiguous target, network or authentication failure | Fail visibly. Do not fall back to an unsynchronized checkout. |

Do not rebase, reset or force-push to make synchronization succeed. If a later step fails after a fast-forward, report the new trunk revision. `WORKTREE_SHARE` remains an explicit advanced option. Keep path and tracked-content guards. Explain that writing a hardlinked file in place can affect both trees. Do not infer directories or assume dependency compatibility.

### Delivery and recovery

- Use `done --dir <path>` from outside a scaffold-owned worktree only with explicit delivery authority and a permitted direct-merge path. Existing authorization applies within its scope. Check cleanliness, repository identity, trunk, target path and Windows locks. Identify all commits that would be pushed, including earlier local commits and concurrent trunk changes. Stop before publishing anything outside the grant.
- Keep merge, push, worktree removal and branch cleanup in one operation. Skip an already integrated merge on retry. Preserve the task branch and worktree after push failure. Report local merge state separately from remote delivery. Never solve conflicts, bypass review or publish a tag automatically. `--no-push` requests local integration and cleanup only.
- Use `remove --dir <path>` for a merged PR/MR or an authorized discard without local integration or push. Retain `list`, detached `release <ref>` for packaging, and narrowly scoped `cleanup` for empty, unregistered residual directories. Preserve caller, primary checkout, link, dirty-tree and path containment protections. A lock or nonempty residue must not trigger forced deletion. Recovery after successful publication must not repeat it.

## Ownership

### Hooks and document budgets

Keep the primary edit guard on the supported file-edit events, including both paths of a rename. Check actual worktree identity and resolved targets. Preserve protection for the bypass mechanism. Require separate authorization to bypass. File-edit hooks cannot cover arbitrary shell writes. Retain `hooks.py --paths` for project integrations.

When a scaffold Python hook is enabled, preflight the literal `python` command used by that hook, including its version and ability to execute. Fail before writes if it cannot run, even if another interpreter launched the installer. Omit this hook prerequisite when no such hook is enabled. Keep host trust, permissions and effective invocation separate from wiring checks.

Remove the managed PostToolUse budget registration and its old dispatch. No ordinary edit should start a budget process. `verify` counts characters only, with advisory thresholds of **8,000** for the root `AGENTS.md` and **4,000** per nested `AGENTS.md`. Report the file, total and threshold on excess. Separate managed and project contributions where present. Count the `CLAUDE.md` link only once with its target. A size warning alone never changes success to failure. No tokenizer dependency or line-count gate.

### Sources and projections

[Asset ownership](architecture.md#source-and-generated-ownership) continues to govern updates. The installed `.agents/README.md` gives the direct maintenance commands, ownership boundaries and recovery links. Preserve project-authored guidance if that path is already occupied. Keep ordinary development independent of this file.

| Owner | Behavior |
|---|---|
| Authority documents | Keep `AGENTS.md` canonical and `CLAUDE.md` a real relative symlink. Preserve text outside the managed block. Adopt a standalone regular `CLAUDE.md` without losing its content. Stop on competing sources or malformed markers. |
| Project skills | Keep `.agents/skills/` as source. Codex uses it directly. `relink-skills.py` reconciles relative links under `.claude/skills/` on directory additions, removals or renames. Content edits need no relink. Preserve third-party entries. Check target, real link and tracked mode. |
| Shared subagents | Keep `.agents/subagents/<name>/{metadata.json,instructions.md}` and `generate-subagents.py`. Generate the Claude Markdown and Codex TOML projections, validate drift with `--check`, and prune only proven generated orphans. Commit sources and projections together. |
| Host-specific agents | Leave independent hand-authored files in place through plan, apply, upgrade, generation and verification. Their presence alone is valid. Block actual destination collisions. Use the skill's importer only on an explicit adoption request. Reject divergent instructions, name conflicts and lossy conversions before writing. |
| Host settings | Reconcile only owned hook entries. Preserve user settings, hooks, permissions and custom integrations. Claude Code and Codex are the full targets. Retain existing shared Grok behavior. Evaluate Antigravity (`agy`) next against actual gaps before adding projections. |

### Line endings and releases

For a new project, provide LF defaults, CRLF exceptions for batch and command files, and a missing-only `.editorconfig` seed. Respect explicit project rules. In an existing project, keep its policies, including any previously adopted defaults. Ensure effective LF for managed assets. First scaffold installation alone does not establish that a project is new. Limit routine verification to managed scope. Audit the whole repository on request. Never normalize unrelated files or the index implicitly.

Release stays optional and local to the project. Keep `release-plan.py` for read-only version analysis and `extract-changelog.py` for exact notes, including [release CI](../.github/workflows/release.yml). Keep the short workflow in `README.md`. Move manual version calculation, ecosystem details and exceptional promotions to `reference.md`. Respect existing release documentation, version authorities, publisher and completion boundary. A calculation, a pushed tag and a verified publication are distinct results. Require publication authority and never move tags or race an existing publisher.

## Breaking transition

**Ship a single interface.** Remove `--profile`, its persisted field, legacy `domains=` and `.agents/scaffold.json` inference, the old `--json` switch and the schema-v2 report contract. No aliases, dual output paths, compatibility flags or continuing version-migration module. Fail clearly on unsupported inputs. Keep `upgrade` for refreshing an installation in the new format.

For the implementation change, preserve this repository's enabled features by selecting `worktree=on conventions=on release=on` explicitly. Update the canonical assets and installer first. Use the installer to regenerate the checked-in runtime, hooks and managed block. Preserve project prose and project-owned files. Update callers together, including [validation CI](../.github/workflows/validate.yml), [E2E](../scripts/e2e-agent-scaffold.sh), [static checks](../scripts/check-agent-scaffold.sh), contracts, fixtures, manuals, glossary and release examples. Keep historical evidence intact.

Protect data during replacement. A path alone does not prove ownership. Compare candidates for retirement against known prior content, such as a digest from the pinned source, and identify exact managed hook entries. Remove only confirmed unchanged assets. If content is unknown, modified or redirected through a link, identify the conflict before writing anything. Preserve project knowledge in its proper home before retrying. Other old installations require an explicit clean replacement with chosen settings. Do not silently infer choices, overwrite customizations or retain a permanent historical parser.

## Acceptance

### Static comparison

The figures below count Unicode characters after LF normalization, including the final newline. The baseline uses the [existing renderer](../skills/agent-scaffold/scripts/harness-core.py) at the revision above. The candidate uses the example block with sections included by switch. These are design measurements. They do not establish token usage, latency or model quality.

| Worktree | Conventions | Release | Baseline | Candidate |
|---|---|---|---:|---:|
| On | On | Off | 2,170 | 1,058 |
| On | On | On | 2,214 | 1,103 |
| On | Off | Off | 1,581 | 782 |
| On | Off | On | 1,716 | 827 |
| Off | On | Off | 1,798 | 662 |
| Off | On | On | 1,842 | 707 |
| Off | Off | Off | 1,209 | 386 |
| Off | Off | On | 1,344 | 431 |

For this comparison, switching off worktrees removes the two worktree paragraphs. Switching off conventions removes the quality paragraph and the first two routes. Enabling release inserts ``- Release → `.agents/tools/release/README.md` `` before the maintenance route. Change the corresponding header values.

Aim for 150–200 characters in the discovery description, about 2,000 in `SKILL.md` and about 1,000 in the default managed block. These are design targets. Keep the catalog's existing 320-character description limit. Measure project-specific additions separately so moving text out of the block cannot hide the cost.

### Implementation checks

| Exercise | Observable result |
|---|---|
| Render, install, verify, toggle and repeat all eight switch combinations in real Git fixtures | Correct files and routes, no absent targets, no new changes on repeat, real symlinks and intact user files. |
| Try old flags, malformed state, unknown retired content and unrelated hooks | Unsupported inputs and conflicts fail before writes. Known owned assets can be replaced. User hooks and custom text survive. |
| Simulate a missing hook interpreter, a routine edit, a rename into the primary tree and an oversized authority document | Fail installation only for the relevant prerequisite, block the prohibited edit, start no budget hook and report size only as a warning in verification. |
| Use local bare remotes for each sync state, unrelated ahead commits, rejected pushes and retries | Preserve work and history, publish only authorized commits, avoid duplicate merges and return accurate partial outcomes. Exercise lock and residue recovery on Windows. |
| Edit skill contents, rename a skill, add a host-only agent, explicitly import and introduce a collision | Relink only for structural changes. Host-only files survive untouched until requested adoption. Generated drift and collisions remain detectable. |
| Use a new project, an existing mixed-EOL project and a project with release CI | Respect exceptions and the index. Verify managed LF. Extract exact notes without publishing. Test failure paths separately. |

Use the [development checks](development.md#select-checks-by-changed-surface) and existing [task fixtures](../evals/tasks/README.md). Compare matched runs of a bug fix through delivery, a domain rename, CLI design, historical-document maintenance and an upgrade with a host-only agent. Record correctness, unintended edits, generic reads, tool calls, output size, elapsed time and observed token use. Record model, host, revision, permissions and cache conditions. Keep unknown usage unknown. Test installation, wiring and live behavior separately. Do not add a new evaluation system or prose-length gate.

When implemented, move operating instructions to their owning sources, mark this decision implemented or superseded, and link the current owners. Retain the rationale and dated measurements.
