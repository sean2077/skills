# Compatibility and verification matrix

## Evidence baselines

Track each interface independently. A repository change does not invalidate every host observation, and an editorial update is not a new runtime certification. The dates below are the original evidence/review dates, not the last edit date of this page. A static configuration file, a simulated payload, an actual host invocation, and a task outcome are different levels of evidence.

| Surface | Basis | Evidence and limit |
|---|---|---|
| Installer | CI pin `skills@1.5.17`; initial review 2026-08-25 | [CI](../.github/workflows/validate.yml) checks real discovery, installation, regular-file inventory, and byte fidelity. The pin is not a latest-version claim. |
| Claude / Codex scaffold | Layout review 2026-08-25; overlap review 2026-09-20; subagent review 2026-09-22 | Core/workspace/E2E tests cover source/projection ownership and simulated hook payloads. Authenticated discovery, trust, and effective permissions need actual host observations. |
| Codex Desktop ↔ agy, Windows | Live check on 2026-12-26 with Desktop 26.1218.6710.0, agy 1.6.4, Node 26.15.1 and the user's WezTerm build | Observed the first task and an automatic Stop reply in a new tab, a native follow-up with a second reply, and a reverse queue delivery with a native reply to agy. Each result appeared once in the receiving history. The reverse queue write needed one-time permission outside the project sandbox. These checks used the repository scripts and locally configured Stop hooks. They do not certify other installations. |
| Grok-compatible payloads | Explicit branches in the shared hook parser | Simulated payload/expansion tests, not independent Grok installation or live-host certification. |
| Lark CLI | Recipes reviewed against v1.0.93 on 2026-09-04 | Domain references and mock task cases are not live CLI/service certification. Preserve recipe-specific evidence when changing syntax. |
| Lark Miaoda/Spark routing and Git Bash remote storage paths | Upstream `lark-cli` v1.0.100 (2026-11-10), [runtime domain PR #2906](https://github.com/larksuite/cli/pull/2906) and [MSYS path PR #2899](https://github.com/larksuite/cli/pull/2899) reviewed 2026-11-20 | The current `*.feishuapp.com` app runtime domain is included in discovery, while older `*.aiforce.cloud` links remain recognizable in on-demand guidance. Windows Git Bash `--path` conversion can affect remote storage operations; use scoped `MSYS_NO_PATHCONV=1` when necessary. This is official-source review, **not** an installed CLI, Windows-native, or live service test. |
| Lark IM inputs and Base record reads | Official v1.0.97/v1.0.98 release/source review on 2026-10-30; pinned sources in [messaging](../skills/lark-cli/references/messaging.md) and [Base](../skills/lark-cli/references/tables-and-records.md) | IM file/stdin/literal-marker semantics and Base NDJSON manifests/pagination checked against source. No authenticated CLI/service operation; the earlier recipe baseline remains historical evidence. |
| Native Claude–Codex messaging | Official docs, Codex 0.163.0 source, and Pairroom `5d43855` reviewed 2026-10-22; sources in the [protocol references](../skills/agent-messaging/references/sources.md) | Route documentation, not authenticated CLI/Desktop certification. Direct control needs the original live endpoint; CC inbox framing follows a pinned implementation. Windows transport support must not be inferred from Linux checks. Any-harness use still needs a host that can run the bundled Node.js sender or the Codex CLI; no other integration is provided. |
| Codex queue routing, activation and goal-mode caveat | Codex CLI 0.166.0 release and PR #57232 reviewed 2026-11-06; queue home/daemon selection source-reviewed at 0.166.0 on 2026-11-13; Windows App 26.1002.7124.0 / CLI 0.160.1 issue #52705 | `--resume` optionally tries to activate an unloaded receiver; resume failure warns while queueing succeeds. Local queue delivery selects the daemon by `CODEX_HOME` or the caller's default, independent of the thread ID, and rejects `--no-daemon`; remote selection must be explicit. Goal-mode queue starvation is an open version-specific report, not reproduced here. Source review does not certify live consumption. See [queue reference](../skills/agent-messaging/references/codex-queue.md) and [upstream PR](https://github.com/openai/codex/pull/57232). |
| Codex automatic queue fallback and dispatch | Linux CLI 0.172.0 and Desktop-bundled App Server 0.171.0-alpha.13.2 exercised 2026-11-25 with disposable homes, real binaries and a mock model | Native queue storage worked through private stdio and with no persistent listener. The idle CLI started promptly, and busy CLI and Desktop backend runs consumed queued input on a later turn. The automatic sender verified the queued ID and exact input for both local offline and reachable unloaded cases. Desktop GUI visibility and native Windows timing remain unverified in these runs. [Queue evidence](../skills/agent-messaging/references/sources.md#queue-and-fallback) |
| Bundled CC inbox sender | Extraction and local Linux fixture/install checks 2026-10-23; [sender tests](../scripts/tests/test_claude_inbox.py) also run in the three-platform CI matrix | Disposable IPC endpoints check frames, input fidelity, failures, and timeout; pinned installation preserves all six payload files. Windows fixtures use native named pipes. These checks do not certify authenticated CC acceptance or native CLI/Desktop end-to-end communication. |
| CC inbox sender UTF-8 validation | Linux Node 24.22.1 disposable IPC checks and the three-platform CI matrix on 2026-10-30 | Invalid file/stdin bytes are rejected before connection; valid BOM, CRLF/LF and trailing newlines are preserved. Windows coverage uses native named pipes. These checks remain transport evidence, not authenticated receiver acceptance or native-session certification. |
| Codex native socket proxy | Codex 0.163.0 `app-server proxy --sock` source review and actual Linux executable checks on 2026-10-25; [pinned sources](../skills/agent-messaging/references/sources.md#codex) | The native proxy connected to disposable Unix WebSocket fixtures for accepted, rejected and mismatched-acknowledgement cases. This checks byte transport without starting an app-server; it is not authenticated CLI/Desktop or native Windows execution. |
| Bundled Codex steer sender | Linux Node 22.4.1 / 24.22.1 and pinned installer checks on 2026-10-25; native Windows Node 24.19.0 read-only probe of a live Codex 0.164.0 control socket through the npm JS launcher on 2026-10-25; [23 sender tests](../scripts/tests/test_codex_steer.py), two Windows-only, registered in three-platform CI | Real WebSocket fixtures check guarded single delivery, pagination, input fidelity, UTF-8 rejection and uncertain acknowledgements. `skills@1.5.17` installs all eight payload files byte-identically for CC/Codex. The Windows probe used an unloaded thread ID, so it checked AF_UNIX proxy transport, handshake, initialization and loaded-thread listing without sending a steer. Fixtures, including a fake proxy launcher, do not certify steer acceptance, model consumption or authenticated sessions. |
| Bundled sender self-target guard | Local Windows Node 24.22.1 fixture checks on 2026-11-03; [CC inbox](../scripts/tests/test_claude_inbox.py) and [Codex steer](../scripts/tests/test_codex_steer.py) tests also registered in the three-platform CI matrix | The senders refuse a target equal to the sender's own inherited CC socket or Codex thread ID before connecting. The queue and raw App Server routes state the rule without an executable guard. Fixtures do not prove every host launch exports those identity variables. |
| Antigravity (`agy`) native sender | Official CLI 1.5.14 Linux x64 executable and Node 24.22.3 checked 2026-11-22; [sources](../skills/agent-messaging/references/sources.md#antigravity-agy), [sender tests](../scripts/tests/test_agy_sender.py) registered in three-platform CI | Disposable native-client fixtures check one submission, receiver credentials, exact text, source-context isolation and uncertain acknowledgements; subprocess fixtures check input/launch failures and output redaction. No authenticated session, model-consumption timing, exact busy-target steer/queue behavior or native Windows agy certification. |
| Explicit-only invocation controls (`agent-executors`) | Official docs reviewed 2026-12-06: [Claude skills](https://code.claude.com/docs/en/skills), [OpenAI Codex skills](https://developers.openai.com/codex/skills), and [Antigravity skills](https://antigravity.google/docs/skills) | Codex reads `agents/openai.yaml` (`policy.allow_implicit_invocation: false`); Claude Code supports local `skillOverrides` (`"user-invocable-only"` / `/skills` `user-only`) without non-standard `SKILL.md` frontmatter (which fails pinned `skills-ref`); Antigravity documents no skill-level model-invocation opt-out and relies on `description` boundaries. Documentation review and payload/install checks, not live-host enforcement certification. |
| Live model runs | [2026-09-24 evaluation](audits/2026-09-24-live-evaluation.md): Claude Code 2.1.280, `claude-opus-5-5` and `deepseek-v4.1-flash` through a gateway | Routing probes and bounded task outcomes at named revisions; uncontrolled cache accounting makes token budgets unreliable there. Not a certification of other models, hosts, or native discovery. |
| Task capture | Claude CLI/stream documentation reviewed 2026-09-22 | Importer/negative-fixture tests; actual host runs require a configured CLI and retained results. Unknown usage stays unknown. |

For a new observation retain version, platform, relevant configuration, operation, source revision, command/result, and the supported claim in its existing result or review record. Recheck the changed interface, not every interface on a recurring schedule.

The initial installer review used revision `8fa013752416a7aa082d023489e8141a0764f8b6` and observed upstream `v1.5.23`. These are historical facts, not current-main or latest-release labels. An installer upgrade needs its own discovery/install/payload evidence.

## Support layers

| Layer | Repository evidence | Does not establish |
|---|---|---|
| Agent Skills format | Catalog validators and pinned official `skills-ref` | Identical discovery, optional fields, or executable-language support across clients |
| Installer discovery/copying | Pinned catalog-root discovery and byte-compared install smoke tests | Runtime support for every installer target |
| Host wiring | Scaffold core/workspace/static/E2E checks | Trust, hook approval, organization policy, cloud variants, or effective live-host permissions |
| Owned runtime behavior | Workflow/evaluation/hardening and adapter/oracle tests | Universal task effectiveness, model compliance, or token savings |

The catalog is the set under `skills/`. Project `skill-eval` under `.agents/skills/` is excluded by its internal metadata, manifest/README boundary, and normal discovery filtering; explicitly enabling internal discovery is a different operation. The [architecture](architecture.md) owns source and generated-file details. Routing probes and task outcomes have separate [measurement guides](../evals/agent-skills/README.md).

## Native overlap and visibility (2026-09-20)

This dated documentation review does not certify authenticated runs or refresh the installer, hook, or Lark evidence.

| Documented capability at review | Catalog decision |
|---|---|
| Codex discovers names/descriptions before selected instructions, with a discovery-context budget | Keep routing descriptions focused and install needed routes rather than loading every workflow. |
| Native planning, continuation, and subagents support ordinary delivery | Use the host/project workflow; keep formal runtimes for their required owned semantics. |
| Claude Code bundles review, debugging, looping, and app run/verify skills | Do not repeat adequate native work; app verification does not replace unrelated project tests. |
| A local Claude `code-review` shadows bundled `/code-review`, not `/review` | The catalog no longer ships it; remove only obsolete copies from this catalog, not unrelated same-name skills. |
| Claude exposes `/skills` visibility and `/skill-doctor` usage/cost controls | Prefer available host-local controls over shared-frontmatter edits or a custom always-on router. |

Check the installed host's actual menus and organization policy. Plugin namespaces are separate from this catalog's installer grouping metadata. Native tools do not expand user authorization, bypass worktree ownership, or prove a remote deliverable exists.

Sources reviewed 2026-09-20: [OpenAI skills](https://learn.chatgpt.com/docs/build-skills), [OpenAI prompt/skill adaptation](https://developers.openai.com/blog/rethinking-skills-and-prompts-for-gpt-6-astra), [Claude skills](https://code.claude.com/docs/en/skills), and [Claude best practices](https://code.claude.com/docs/en/best-practices).

## Native goals (2026-09-23)

Documentation review only; no authenticated goal execution or measured quality/cost comparison was performed.

| Host | Documented interface | Boundary |
|---|---|---|
| Codex | `/goal <objective>` sets a durable objective; `/goal` shows status, with `pause`, `resume`, and `clear` actions. If unavailable, check the documented `features.goals` setting. | Verify availability and policy in the installed host; this catalog does not enable features or change global configuration. |
| Claude Code | v2.1.139+ supports `/goal <condition>`, status via `/goal`, and `/goal clear`; unmet conditions continue after each turn. | The evaluator judges conversation evidence, not independent tool runs. Active conditions survive session resume, but turn/time/spend counters reset. Workspace trust and enabled hooks are required; permissions do not expand. |

Sources reviewed 2026-09-23: [Codex goals](https://learn.chatgpt.com/use-cases/follow-goals) and [Claude Code goals](https://code.claude.com/docs/en/goal), with the `/goal` version floor read from that host's [changelog entry for v2.1.139](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md). Their interfaces are not interchangeable, and this review makes no corresponding Grok claim.

The catalog decision is to retire `ralph`, not certify feature parity. Goal continuation does not replace real tests, exact persisted attempt/stall/plateau rules, ownership, or external-delivery checks. Claude's turn/time clause is model-evaluated, not a substitute for a hard limit. Use the host/project workflow when goals are unavailable; see [retirement and existing-state handling](skill-composition.md#retired-installations-and-direct-consumers).

## Project subagent definitions (2026-09-22)

The documentation review recorded Claude project definitions at `.claude/agents/<name>.md` with `name`, `description`, and an optional comma-separated `tools` allowlist; omitting `tools` inherits all subagent tools. Codex project definitions are `.codex/agents/<name>.toml` with `name`, `description`, and `developer_instructions`; `sandbox_mode` requests an agent permission level. Both use trusted project layers. Codex parent-turn overrides can affect the effective child sandbox, so configured `read-only` is not enforcement evidence.

The project `skill-verifier` declares Claude Read/Grep/Glob and Codex `read-only`, and instructs both not to execute commands. [Private-harness tests](../scripts/tests/test_private_skill_eval_contract.py) and generator parity check the definitions, not host reload, inherited context, or actual permissions. No authenticated run certifies this revision's effective boundaries. See [invocation and execution ownership](development.md#optional-skill-verifier); the parent runs checks in an authorized environment, and a worktree/clone is not a process sandbox.

Sources reviewed 2026-09-22: [Claude subagents](https://code.claude.com/docs/en/sub-agents) and [Codex subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents).

## Codex facts

Documentation reviewed 2026-08-25 recorded these contracts:

- Codex scans `.agents/skills` from the working directory through the repository root and follows symlinked skill directories.
- Native plugins use `.codex-plugin/plugin.json`; this is not the catalog's `.claude-plugin/plugin.json` installer grouping format.
- Project configuration, hooks, and rules require a trusted project layer. Scaffold command hooks are non-managed hooks: trust and hook-definition approval are independent. Approval is recorded against the exact definition hash, so an unreviewed or changed hook stays skipped until it is reviewed again in `/hooks`.

Sources: [skills](https://developers.openai.com/codex/build-skills), [plugins](https://developers.openai.com/codex/build-plugins), [hooks](https://developers.openai.com/codex/hooks), and [configuration](https://developers.openai.com/codex/config-reference).

## Claude Code facts

Documentation reviewed 2026-08-25 recorded these contracts:

- Project skills use `.claude/skills/<name>/SKILL.md`; symlinked directories are followed.
- Managed settings, command-line overrides, and project-local settings take precedence over shared project settings. Trust-gated keys such as `permissions.allow`, `permissions.additionalDirectories`, `extraKnownMarketplaces`, and most `env` values require folder trust; `deny` and `ask` rules apply immediately.
- Checkpoints do not rewind symlinked or hard-linked targets. After `/rewind`, inspect actual `AGENTS.md` and project skill sources reached through projections; restore with Git or an explicit reverse edit when needed.

Sources: [skills](https://code.claude.com/docs/en/skills), [settings](https://code.claude.com/docs/en/settings), and [checkpointing](https://code.claude.com/docs/en/checkpointing).

## Installer semantics

The source supplies the catalog; the command's working directory determines the project installation destination. Keep the **catalog checkout** and **consumer project** distinct.

```bash
# Discovery only, from the catalog checkout; no consumer installation
NO_COLOR=1 DISABLE_TELEMETRY=1 npx --yes skills@1.5.17 add . -l

# Installation from a separate consumer project
# Replace both absolute paths before running.
(
  cd /absolute/path/to/consumer || exit 1
  npx --yes skills@1.5.17 add /absolute/path/to/skills --skill agent-scaffold -a codex
)
```

The [README](../README.md#install) owns remote-source examples. Keep the catalog root as the local source to use `.claude-plugin/plugin.json` grouping. A direct skill-directory source bypasses that metadata: use an explicit `./` or `../` prefix for relative paths (for example `./skills/agent-scaffold`), or an absolute path, rather than `skills/agent-scaffold`. Do not install into this repository merely because it holds the source.

Repeat `--skill` and `-a` to select skills and targets. Omitting `--skill` opens selection in the audited flow. Quote `'*'`; `--all` is broader, selecting all discovered skills and all supported agents without prompts. `npx --yes` approves obtaining the CLI; it is distinct from the CLI's own selection/confirmation options.

Inspect options with `npx --yes skills@1.5.17 --help`. With this pin, `add <source> --help` may execute the add flow. Choose global scope explicitly using the CLI's documented option and inspect intended targets; changing source paths does not select global scope. Remove installations of renamed or retired skills only from the consumer project or intended global scope, preserving unrelated entries and local modifications. **Project-scope removal from the catalog root can delete `skills/*` product files.** See [installation cleanup guidance](skill-composition.md#retired-installations-and-direct-consumers).

Installer target lists are discovery metadata, not certification. Upgrading the pin is an explicit dependency change with discovery, installation, payload, and platform checks. Official installer reference: [vercel-labs/skills](https://github.com/vercel-labs/skills).

## Scaffold guidance scope

Installation and upgrade verify assets. Inspect `--verbose` for individual checks. Guidance is authored by the Agent during setup and maintained where affected during upgrades. This distinction does not change the host evidence dates above.

## Maintenance trigger

Reverify the affected claim when host paths, trust, hook schemas, installer semantics, pins, or catalog boundaries change. Preserve older evidence dates unless the underlying observation was actually repeated. Follow [documentation maintenance](documentation-maintenance.md); prefer bounded claims to “universal,” “all hosts,” or unqualified “latest.”

## Commit and convention consolidation (2026-09-23)

This documentation review supports using native Git work with project-owned conventions;
it is not a live-host test or proof of every mixed-index boundary. Claude's [common workflows](https://code.claude.com/docs/en/common-workflows)
describe ordinary Git/PR tasks; Anthropic's [commit command](https://github.com/anthropics/claude-code/blob/main/plugins/commit-commands/commands/commit.md)
is an optional plugin definition, not a mandatory dependency or universal built-in command.
Codex's [review surface](https://developers.openai.com/codex/app/review/) documents staging
changes at diff/file/hunk scope. Neither source establishes this project's exact commit
style, attribution, release policy, or automatic preservation of every pre-staged hunk.

The scaffold therefore retains small project-specific scope/style/delivery rules while
retiring the generic commit route; it does not import a particular model's historical
system prompt as universal host behavior. No plugin installation, host-permission change
or global configuration change is required by this consolidation.
