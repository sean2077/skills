#!/usr/bin/env python3
"""Retained distribution checks; not model-performance claims."""
from __future__ import annotations
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from catalog_core import errors
from contracts.agent_scaffold import REQUIRED_PATHS, validate_agent_scaffold_contract
from validate_skills import validate_category_references


class ScaffoldDistributionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(errors.clear)
        errors.clear()
        self.skill = Path(self.temp.name) / "agent-scaffold"
        shutil.copytree(ROOT / "skills/agent-scaffold", self.skill)

    def test_independent_install_has_contained_references(self):
        validate_agent_scaffold_contract(self.skill)
        validate_category_references(self.skill, (self.skill / "SKILL.md").read_text())
        self.assertEqual([], errors)
        self.assertEqual([self.skill], list(Path(self.temp.name).iterdir()))

    def test_required_distribution_files_are_checked(self):
        for relative in REQUIRED_PATHS:
            with self.subTest(path=relative):
                path = self.skill / relative
                data = path.read_bytes()
                path.unlink()
                errors.clear()
                validate_agent_scaffold_contract(self.skill)
                self.assertTrue(errors)
                path.write_bytes(data)

    def test_equivalent_skill_prose_does_not_fail_distribution(self):
        (self.skill / "SKILL.md").write_text("# Alternate task guidance\nEquivalent meaning.\n")
        validate_agent_scaffold_contract(self.skill)
        self.assertEqual([], errors)

    def test_direct_python_invocation_does_not_emit_pycache(self):
        repo = Path(self.temp.name) / "repo"
        repo.mkdir()
        init = subprocess.run(["git", "init", str(repo)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(0, init.returncode, init.stderr)
        env = os.environ.copy()
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        for cmd in (
            [sys.executable, str(self.skill / "scripts/harness-core.py"), "plan", "--repo", str(repo)],
            [sys.executable, str(self.skill / "scripts/import-subagents.py"), "--repo", str(repo), "--preflight"],
        ):
            with self.subTest(cmd=cmd[1]):
                result = subprocess.run(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([], list(self.skill.rglob("__pycache__")))
        self.assertEqual([], list(self.skill.rglob("*.pyc")))


if __name__ == "__main__":
    unittest.main()
