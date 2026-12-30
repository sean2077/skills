"""Distribution checks for agent-scaffold; execution tests own its behavior."""
from __future__ import annotations

from pathlib import Path

from catalog_core import SKILLS_DIR, errors

SKILL = "agent-scaffold"
REQUIRED_PATHS = (
    "SKILL.md",
    "agent-scaffold.sh",
    "scripts/harness-core.py",
    "scripts/import-subagents.py",
    "scripts/managed-assets.json",
    "references/project-conventions.md",
    "references/harness-architecture.md",
    "references/host-integration.md",
    "references/subagents.md",
    "references/platform-support.md",
    "references/line-endings.md",
    "references/diagnostics.md",
    "assets/scaffold/AGENTS.harness.md",
    "assets/runtime/hooks.py",
    "assets/runtime/worktree.py",
    "assets/runtime/relink-skills.py",
    "assets/runtime/generate-subagents.py",
)


def validate_agent_scaffold_contract(skill_dir: Path | None = None) -> None:
    root = skill_dir or SKILLS_DIR / SKILL
    missing = [path for path in REQUIRED_PATHS if not (root / path).is_file()]
    if missing:
        errors.append(f"{SKILL}: missing required payload: {missing}")


def validate(*, readme_text: str | None = None) -> None:
    validate_agent_scaffold_contract()
