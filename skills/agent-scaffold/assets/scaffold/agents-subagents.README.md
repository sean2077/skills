# Project Subagents (SSOT)

Subagent definitions live here — one directory per subagent:

```text
.agents/subagents/<name>/
├── metadata.json     # name, description, optional claude: {}, codex: {}
└── instructions.md   # system prompt shared by both hosts
```

Run `python .agents/tools/generate-subagents.py` to project `.claude/agents/<name>.md` and `.codex/agents/<name>.toml`. Commit source and generated projections together.

Run `python .agents/tools/generate-subagents.py --check` in CI to catch drift. To adopt existing hand-authored host agents, run `agent-scaffold upgrade`. Directories prefixed with `_` are ignored.
