<!-- agent-scaffold managed convention guide; project docs win where more specific -->
# Project Terminology

*(Adapted from `mattpocock/skills`; see [NOTICE.md](NOTICE.md).)*

## Resolution & usage

- **Glossary lookup order**: follow the glossary declared in `AGENTS.md`, else root `CONTEXT-MAP.md`, then root `CONTEXT.md`. Read only the context(s) relevant to the task.
- **Multilingual equivalence**: a canonical term and its declared equivalents in other languages name one concept equally — use whichever fits the language of the document or conversation without forcing one language. Preserve exact code, CLI, API, and schema identifiers verbatim.
- **Avoided names**: reserve `_Avoid_` terms for historical records, migration notes, or compatibility boundaries.

## Maintaining glossaries

- Update the glossary in the same change when durable project terms are introduced, renamed, or clarified with owner intent; do not invent speculative jargon for one-off concepts.
- Entry shape (adapt to existing glossary format):

```markdown
**Worktree** / **工作树**:
An isolated Git working tree checked out for one task branch.
_Avoid_: workspace clone
```

- For multi-context repositories, a root `CONTEXT-MAP.md` routes bounded contexts to their local glossaries:

```markdown
# Context Map

| Context | Scope | Glossary |
|---|---|---|
| Billing | `services/billing/` | [services/billing/CONTEXT.md](services/billing/CONTEXT.md) |
| Catalog | `services/catalog/` | [services/catalog/CONTEXT.md](services/catalog/CONTEXT.md) |
```
