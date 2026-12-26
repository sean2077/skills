#!/usr/bin/env python3
"""Feature switches and content protection tests on real Git repos."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "skills/agent-scaffold/agent-scaffold.sh"
CORE = ROOT / "skills/agent-scaffold/scripts/harness-core.py"


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="scaffold-settings-")
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name).resolve() / "target repo"
        self.repo.mkdir()
        self.env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("GIT_", "WORKTREE_", "AGENT_SCAFFOLD_"))
        }
        self.env.update(
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONUTF8="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_OPTIONAL_LOCKS="0",
        )
        # Ensure real `python` precedes WindowsApps stub when running under venv/non-default Python.
        py_dir = str(Path(sys.executable).resolve().parent)
        self.env["PATH"] = py_dir + os.pathsep + self.env.get("PATH", "")
        self.git("init", "-q", "-b", "main")
        for k, v in (
            ("user.name", "Migration Test"),
            ("user.email", "migrate@example.invalid"),
            ("core.autocrlf", "false"),
            ("core.symlinks", "true"),
            ("commit.gpgsign", "false"),
        ):
            self.git("config", k, v)
        self.write("README.md", "# Demo\n")
        self.git("add", ".")
        self.git("commit", "-qm", "init")

    def git(self, *args: str) -> str:
        cp = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        return cp.stdout

    def write(self, rel: str, text: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_cli(self, *args: str, expected: int = 0) -> subprocess.CompletedProcess:
        cp = subprocess.run(
            [sys.executable, str(CORE), *args, "--repo", str(self.repo)],
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        self.assertEqual(cp.returncode, expected, cp.stdout + cp.stderr)
        return cp

    def report(self, *args, expected=0):
        cp = self.run_cli(*args, expected=expected)
        self.assertEqual(len(cp.stdout.splitlines()), 1)
        return json.loads(cp.stdout)

    def test_all_switches_with_repeated_upgrade_and_verify(self):
        import itertools
        self.write("AGENTS.md", "# Owner\n\nUse our runner.\n")
        self.assertTrue(self.report("apply")["verified"])
        self.assertFalse((self.repo / ".editorconfig").exists())
        self.assertNotIn("* text=auto", (self.repo / ".gitattributes").read_text())
        for worktree, guides, release in itertools.product([False, True], repeat=3):
            with self.subTest(worktree=worktree, guides=guides, release=release):
                switches = [("--" if enabled else "--no-") + key for key, enabled in
                            zip(("worktree", "conventions", "release"), (worktree, guides, release))]
                result = self.report("upgrade", *switches)
                self.assertTrue(result["verified"])
                report = self.report("verify", "--verbose")
                self.assertEqual([report[k] for k in ("worktree", "conventions", "release")], [worktree, guides, release])
                block = (self.repo / "AGENTS.md").read_text(encoding="utf-8")
                self.assertTrue(block.startswith("# Owner\n\nUse our runner.\n"))
                for path, enabled in ((".agents/tools/worktree.py", worktree),
                                      (".agents/conventions/docs.md", guides),
                                      (".agents/conventions/cli-design.md", guides),
                                      (".agents/tools/release/README.md", release),
                                      (".agents/README.md", True)):
                    self.assertEqual((self.repo / path).is_file(), enabled)
                    self.assertEqual(path in block, enabled)
                for path in (".claude/settings.json", ".codex/hooks.json"):
                    config = (self.repo / path).read_text()
                    self.assertEqual("--guard" in config, worktree)
                    self.assertNotIn("--budget", config)
                self.assertEqual("Regression tests" in block, guides)
                self.assertEqual(self.report("plan")["action"], "none")
                self.assertNotIn("changes", self.report("upgrade"))

    def test_modified_retirements_and_symlinks_block_before_writes(self):
        self.report("apply")
        block = (self.repo / "AGENTS.md").read_bytes()
        custom = self.write(".agents/conventions/git.md", "my own rules\n")
        self.assertEqual(self.report("plan", expected=1)["action"], "resolve")
        self.report("upgrade", "--release", expected=2)
        self.assertEqual(custom.read_text(), "my own rules\n")
        custom.unlink()
        custom.symlink_to(self.repo / "README.md")
        self.report("upgrade", "--release", expected=2)
        self.assertTrue(custom.is_symlink())
        self.assertEqual((self.repo / "AGENTS.md").read_bytes(), block)
        self.assertFalse((self.repo / ".agents/tools/release").exists())

    def test_customized_disabled_guide_is_preserved(self):
        self.report("apply")
        custom = self.write(".agents/conventions/docs.md", "Local guidance\n")
        self.report("upgrade", "--no-conventions", expected=2)
        self.assertEqual(custom.read_text(), "Local guidance\n")

    def test_old_inputs_not_supported(self):
        for arg in ("--json", "--profile=light", "--domains=none"):
            self.report("apply", arg, expected=2)
        self.write(".agents/scaffold.json", "{}")
        self.report("upgrade", expected=2)
        self.assertFalse((self.repo / "AGENTS.md").exists())

    def test_oversize_warnings_do_not_block(self):
        self.write("AGENTS.md", "x" * 8100)
        self.write("nested/AGENTS.md", "字" * 4001)
        self.write("exact/AGENTS.md", "x" * 4000)
        self.write("lines/AGENTS.md", "\n" * 1000)
        report = self.report("apply")
        self.assertTrue(report["ok"])
        self.assertEqual([w["limit"] for w in report["warnings"]], [8000, 4000])
        self.assertEqual(report["warnings"][1]["total"], 4001)
        self.assertGreater(report["warnings"][0]["managed"], 0)
        self.assertEqual(self.report("verify")["warnings"], report["warnings"])

    def test_host_only_agents_survive_but_collisions_fail(self):
        own = self.write(".claude/agents/tool.md", "---\n# host syntax\nname: tool\n---\nHost only.\n")
        original = own.read_bytes()
        self.report("apply")
        self.report("upgrade")
        self.assertEqual(self.report("plan")["action"], "none")
        self.assertFalse((self.repo / ".codex/agents/tool.toml").exists())
        self.assertFalse((self.repo / ".agents/subagents/tool").exists())
        self.write(".agents/subagents/tool/metadata.json", '{"name":"tool","description":"x"}')
        self.write(".agents/subagents/tool/instructions.md", "Shared.\n")
        self.report("upgrade", expected=2)
        self.assertEqual(own.read_bytes(), original)

    def test_maintenance_route_is_required_and_project_owned(self):
        self.report("apply")
        page = self.write(".agents/README.md", "# Custom help\n")
        self.report("upgrade")
        self.assertEqual(page.read_text(), "# Custom help\n")
        page.unlink()
        self.assertEqual(self.report("verify", expected=1)["errors"][0]["path"], ".agents/README.md")
        self.report("upgrade")
        self.assertTrue(page.is_file())

    def test_hook_interpreter_failure_precedes_any_write(self):
        from unittest.mock import patch
        import runpy
        core = runpy.run_path(str(CORE))
        target = self.repo / "AGENTS.md"
        unavailable = dict(id="prerequisite.hook-python", status="fail", path="python", fix="repair PATH")
        with patch.dict(core["build_plan"].__globals__, {"hook_python_check": lambda: unavailable}):
            with self.assertRaisesRegex(core["CoreError"], "repair PATH"):
                core["apply_harness"](self.repo, core["Settings"](True, True, False), core["load_manifest"](), "apply")
            self.assertFalse(target.exists())
            core["apply_harness"](self.repo, core["Settings"](False, True, False), core["load_manifest"](), "apply")
            self.assertTrue(target.exists())

    def test_plan_detects_projection_only_changes(self):
        self.report("apply")
        self.write(".agents/skills/foo/SKILL.md", "# foo\n")
        self.assertNotEqual(self.report("plan")["action"], "none")
        self.report("upgrade")
        self.assertTrue((self.repo / ".claude/skills/foo").is_symlink())
        self.assertEqual(self.report("plan")["action"], "none")


if __name__ == "__main__":
    unittest.main(verbosity=2)
