<!-- agent-scaffold managed convention guide; project docs win where more specific -->
# Documentation & Restructuring

## Ownership & source of truth

- **One owning document per durable topic**: link instead of copying; when updating behavior, update its owning document in the same change.
- **Derive code-owned facts from code**: verify CLI flags, defaults, schemas, routes, and versions against actual implementation/configs rather than paraphrasing stale prose.
- **Edit sources, not generated docs**: update the generator or source input and rerun it; never patch generated output to hide drift.
- **Preserve layout and language**: keep the repository's existing doc tree, naming, and language unless restructuring is explicitly requested.

## Status, plans & dated history

- **Distinguish current docs from proposals and history**: never present a draft, proposal, or unimplemented plan as active behavior.
- **Retire completed plans cleanly**: once implemented, mark the plan completed/superseded at the top, stop its next-steps from instructing readers, route readers to the current architecture/behavior owner, and **preserve unique rationale and dated measurements verbatim**.
- **Keep dated evidence immutable**: dated audit reports, benchmarks, validation records, and incident logs record what held at that revision/date — never retroactively rewrite them when current defaults or configuration change; update the current configuration/owner doc instead.
- **Lightweight metadata**: use concise `status` / `updated` markers only where helpful; never modify schema-owned frontmatter (e.g. `SKILL.md`) or introduce unrequested registries.

## Moving, merging, or deleting docs

1. **Protect unique information**: before removing or merging a page, move any still-valid rules, rationale, or evidence to its successor; never delete a page solely because it looks old without verifying it has no live references or uncaptured facts.
2. **Audit incoming and outgoing links**: search the repo (`rg -n --hidden --glob '!.git/**' "<old-path-or-stem>"`) before and after moves; rebase relative links and verify heading anchors (`#fragment`) still resolve.
3. **Keep entry points navigable**: ensure a new reader starting from `AGENTS.md` / `README.md` reaches current owners without hitting dead links or stale stubs.

## Verification

Check changed links, headings, and example commands safely (never execute destructive/setup commands just to verify prose); report verified vs unverified claims honestly.
