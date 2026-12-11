#!/usr/bin/env python3
"""Feature selection and one-shot v1 -> v2 migration tests on real Git repos."""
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


class V2SelectionAndMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="scaffold-v2-migrate-")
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

    def seed_v1_scaffold(self, *, header: str, include_release: bool = True, scaffold_json: str | None = None):
        self.write(
            "AGENTS.md",
            f"# Project Header\n\n{header}\n## Agent Harness\nLegacy v1 body\n<!-- agent-scaffold:end -->\n",
        )
        (self.repo / "CLAUDE.md").symlink_to("AGENTS.md")
        # All retired v1 runtime & convention files
        for rel in (
            ".agents/relink-skills.sh",
            ".agents/symlink-manager.py",
            ".agents/tools/worktree.sh",
            ".agents/tools/hooks/hook-paths.py",
            ".agents/tools/hooks/hook-common.sh",
            ".agents/tools/hooks/hook-launcher.sh",
            ".agents/tools/hooks/trunk_edit_guard.sh",
            ".agents/tools/hooks/authority_doc_budget.sh",
            ".agents/tools/generate-subagents.py",
            ".agents/conventions/docs.md",
            ".agents/conventions/docs-reorganization.md",
            ".agents/conventions/tools.md",
            ".agents/conventions/environment.md",
            ".agents/conventions/testing.md",
            ".agents/conventions/specs.md",
            ".agents/conventions/terminology.md",
            ".agents/conventions/git.md",
            ".agents/conventions/NOTICE.md",
        ):
            self.write(rel, f"# legacy v1 {rel}\n")
        if include_release:
            for rel in (
                ".agents/tools/release/README.md",
                ".agents/tools/release/release-plan.py",
                ".agents/tools/release/extract-changelog.py",
            ):
                self.write(rel, f"# legacy v1 {rel}\n")
        if scaffold_json is not None:
            self.write(".agents/scaffold.json", scaffold_json)
        # Legacy v1 hook configs with custom user hooks mixed in
        self.write(
            ".claude/settings.json",
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Edit|MultiEdit|Write|NotebookEdit",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": 'python -X utf8 "${CLAUDE_PROJECT_DIR}/.agents/tools/hooks/hook-paths.py" --guard',
                                        "timeout": 30,
                                    },
                                    {"type": "command", "command": "echo keep-claude-user-hook", "timeout": 10},
                                ],
                            }
                        ],
                        "PostToolUse": [
                            {
                                "matcher": "Edit|MultiEdit|Write",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": 'python -X utf8 "${CLAUDE_PROJECT_DIR}/.agents/tools/hooks/hook-paths.py" --budget',
                                        "timeout": 30,
                                    }
                                ],
                            }
                        ],
                    }
                },
                indent=2,
            )
            + "\n",
        )
        self.write(
            ".codex/hooks.json",
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {
                                "matcher": "Edit|Write|apply_patch",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "python -X utf8 .agents/tools/hooks/hook-paths.py --guard",
                                        "statusMessage": "Checking worktree policy",
                                        "timeout": 30,
                                    }
                                ],
                            }
                        ],
                        "PostToolUse": [
                            {
                                "matcher": "Edit|Write|apply_patch",
                                "hooks": [
                                    {
                                        "type": "command",
                                        "command": "python -X utf8 .agents/tools/hooks/hook-paths.py --budget",
                                        "statusMessage": "Checking AGENTS.md budget",
                                        "timeout": 30,
                                    },
                                    {"type": "command", "command": "echo keep-codex-user-hook", "timeout": 10},
                                ],
                            }
                        ],
                    }
                },
                indent=2,
            )
            + "\n",
        )
        self.write(
            ".gitignore",
            "user-ignore/\n.worktrees/\n.claude/settings.local.json\n.claude/allow-trunk-edit\n.agent-scaffold-symlink-*/\n",
        )
        self.write(
            ".gitattributes",
            "# agent-scaffold:line-endings:start\n* text=auto eol=lf\n# agent-scaffold:line-endings:end\n"
            "*.custom binary\n"
            ".agents/tools/*.sh text eol=lf\n"
            ".agents/tools/hooks/*.sh text eol=lf\n"
            ".agents/tools/hooks/*.py text eol=lf\n"
            ".agents/relink-skills.sh text eol=lf\n"
            ".agents/*.py text eol=lf\n",
        )

    def test_fresh_defaults_install_conventions_without_release_or_prompt(self):
        self.run_cli("apply")
        self.assertTrue((self.repo / ".agents/tools/hooks.py").is_file())
        self.assertTrue((self.repo / ".agents/tools/worktree.py").is_file())
        self.assertTrue((self.repo / ".agents/tools/relink-skills.py").is_file())
        self.assertTrue((self.repo / ".agents/conventions/docs.md").is_file())
        self.assertTrue((self.repo / ".agents/conventions/tools-and-env.md").is_file())
        self.assertFalse((self.repo / ".agents/tools/release").exists())
        verify = json.loads(self.run_cli("verify", "--json").stdout)
        self.assertTrue(verify["ok"])
        self.assertEqual((verify["profile"], verify["conventions"], verify["release"]), ("default", True, False))

    def test_one_shot_v1_to_v2_migration_full_domains(self):
        self.seed_v1_scaffold(
            header="<!-- agent-scaffold:start (managed; edit outside) profile=default domains=docs,tools,testing,specs,terminology,git,release,environment -->"
        )
        plan = json.loads(self.run_cli("plan", "--json").stdout)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["apply_mode"], "upgrade")
        self.assertEqual((plan["profile"], plan["conventions"], plan["release"]), ("default", True, True))
        # Plain apply refuses unmigrated v1 scaffold
        self.run_cli("apply", expected=2)

        # Single upgrade migrates everything cleanly
        self.run_cli("upgrade")
        for retired in (
            ".agents/relink-skills.sh",
            ".agents/symlink-manager.py",
            ".agents/tools/worktree.sh",
            ".agents/tools/hooks",
            ".agents/conventions/docs-reorganization.md",
            ".agents/conventions/tools.md",
            ".agents/conventions/environment.md",
        ):
            self.assertFalse((self.repo / retired).exists(), f"retired path lingered: {retired}")
        self.assertTrue((self.repo / ".agents/tools/hooks.py").is_file())
        self.assertTrue((self.repo / ".agents/tools/worktree.py").is_file())
        self.assertTrue((self.repo / ".agents/tools/relink-skills.py").is_file())
        self.assertTrue((self.repo / ".agents/tools/release/reference.md").is_file())
        self.assertTrue((self.repo / ".agents/conventions/tools-and-env.md").is_file())

        # Project prose, user hooks, and project .gitattributes/.gitignore rules survive
        agents_text = (self.repo / "AGENTS.md").read_text(encoding="utf-8")
        self.assertTrue(agents_text.startswith("# Project Header\n"))
        self.assertIn("profile=default conventions=on release=on", agents_text)
        claude_cfg = json.loads((self.repo / ".claude/settings.json").read_text(encoding="utf-8"))
        codex_cfg = json.loads((self.repo / ".codex/hooks.json").read_text(encoding="utf-8"))
        self.assertIn("echo keep-claude-user-hook", json.dumps(claude_cfg))
        self.assertIn("echo keep-codex-user-hook", json.dumps(codex_cfg))
        self.assertNotIn("hook-paths.py", json.dumps(claude_cfg))
        self.assertNotIn("hook-paths.py", json.dumps(codex_cfg))
        gitattr = (self.repo / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.custom binary", gitattr)
        self.assertNotIn(".agents/tools/*.sh", gitattr)
        gitignore = (self.repo / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("user-ignore/", gitignore)
        self.assertNotIn(".agent-scaffold-symlink-*/", gitignore)

        verify = json.loads(self.run_cli("verify", "--json").stdout)
        self.assertTrue(verify["ok"], verify)

    def test_verify_rejects_retired_lines_and_upgrade_preserves_project_rules(self):
        self.run_cli("apply")
        retired = {
            ".gitignore": (".agent-scaffold-symlink-*/", "user-ignore/"),
            ".gitattributes": (".agents/tools/*.sh text eol=lf", "*.custom binary"),
        }
        for path, (obsolete, custom) in retired.items():
            with (self.repo / path).open("ab") as handle:
                handle.write(f"{obsolete}\n{custom}\n".encode("utf-8"))

        plan = json.loads(self.run_cli("plan", "--json").stdout)
        self.assertTrue(plan["ok"], plan)
        self.assertEqual(plan["apply_mode"], "upgrade")
        before = {path: (self.repo / path).read_bytes() for path in retired}
        verify = json.loads(self.run_cli("verify", "--json", expected=1).stdout)
        self.assertFalse(verify["ok"], verify)
        failures = {check["id"]: check for check in verify["checks"] if check["status"] == "fail"}
        for path in retired:
            self.assertEqual(failures[f"retired-lines.{path}"]["path"], path)
            self.assertEqual((self.repo / path).read_bytes(), before[path])

        self.run_cli("upgrade")
        for path, (obsolete, custom) in retired.items():
            lines = (self.repo / path).read_text(encoding="utf-8").splitlines()
            self.assertNotIn(obsolete, lines)
            self.assertIn(custom, lines)
        verify = json.loads(self.run_cli("verify", "--json").stdout)
        self.assertTrue(verify["ok"], verify)

    def test_v1_domains_none_and_legacy_scaffold_json_migration(self):
        self.seed_v1_scaffold(
            header="<!-- agent-scaffold:start (managed; edit outside) profile=light -->",
            include_release=False,
            scaffold_json=json.dumps({"schema_version": 1, "domains": []}) + "\n",
        )
        self.run_cli("upgrade")
        self.assertFalse((self.repo / ".agents/scaffold.json").exists())
        self.assertFalse((self.repo / ".agents/conventions").exists())
        self.assertFalse((self.repo / ".agents/tools/worktree.py").exists())
        verify = json.loads(self.run_cli("verify", "--json").stdout)
        self.assertTrue(verify["ok"], verify)
        self.assertEqual((verify["profile"], verify["conventions"], verify["release"]), ("light", False, False))

    def test_corrupt_scaffold_json_fails_closed(self):
        self.seed_v1_scaffold(
            header="<!-- agent-scaffold:start (managed; edit outside) profile=default -->",
            scaffold_json='{"domains": ["docs"], "domains": ["git"]}\n',
        )
        self.run_cli("plan", expected=2)
        self.run_cli("upgrade", expected=2)

    def test_upgrade_refuses_to_delete_symlinked_retired_file(self):
        self.seed_v1_scaffold(
            header="<!-- agent-scaffold:start (managed; edit outside) profile=default domains=docs -->",
            include_release=False,
        )
        outside = Path(self.temp.name) / "external.sh"
        outside.write_text("keep\n", encoding="utf-8")
        retired = self.repo / ".agents/relink-skills.sh"
        retired.unlink()
        retired.symlink_to(outside)
        plan = json.loads(self.run_cli("plan", "--json").stdout)
        self.assertFalse(plan["ok"])
        self.run_cli("upgrade", expected=2)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep\n")

    def test_feature_and_profile_downgrade_cleans_deactivated_files(self):
        self.run_cli("apply", "--release")
        self.assertTrue((self.repo / ".agents/tools/worktree.py").is_file())
        self.assertTrue((self.repo / ".agents/tools/release/release-plan.py").is_file())
        self.assertTrue((self.repo / ".agents/conventions/docs.md").is_file())

        self.run_cli("upgrade", "--profile", "light", "--no-release", "--no-conventions")
        self.assertFalse((self.repo / ".agents/tools/worktree.py").exists())
        self.assertFalse((self.repo / ".agents/tools/release").exists())
        self.assertFalse((self.repo / ".agents/conventions").exists())
        verify = json.loads(self.run_cli("verify", "--json").stdout)
        self.assertTrue(verify["ok"], verify)
        self.assertEqual((verify["profile"], verify["conventions"], verify["release"]), ("light", False, False))

    def test_corrupt_scaffold_json_emits_valid_json_on_plan_and_verify(self):
        self.seed_v1_scaffold(
            header="<!-- agent-scaffold:start (managed; edit outside) profile=default -->",
            scaffold_json='{"domains": ["docs"], "domains": ["git"]}\n',
        )
        for mode in ("plan", "verify"):
            cp = self.run_cli(mode, "--json", expected=2)
            rep = json.loads(cp.stdout)
            self.assertFalse(rep["ok"])
            self.assertEqual(rep["checks"][0]["id"], "contract.settings")

    def test_symlink_boundaries_block_hooks_release_gitignore_and_dangling_gitattributes(self):
        outside_dir = Path(self.temp.name).resolve() / "outside-dir"
        outside_dir.mkdir()
        outside_file = outside_dir / "keep.txt"
        outside_file.write_text("keep\n", encoding="utf-8")

        # Symlinked .agents/tools/release -> outside_dir
        (self.repo / ".agents/tools").mkdir(parents=True)
        (self.repo / ".agents/tools/release").symlink_to(outside_dir, target_is_directory=True)
        self.run_cli("apply", "--release", expected=2)
        self.assertFalse((outside_dir / "release-plan.py").exists())
        (self.repo / ".agents/tools/release").unlink() if not os.name == "nt" else os.rmdir(self.repo / ".agents/tools/release")

        # Symlinked .agents/tools/hooks -> outside_dir (must not unlink outside_dir files on upgrade)
        (outside_dir / "hook-paths.py").write_text("keep\n", encoding="utf-8")
        (self.repo / ".agents/tools/hooks").symlink_to(outside_dir, target_is_directory=True)
        self.run_cli("upgrade", expected=2)
        self.assertTrue((outside_dir / "hook-paths.py").is_file())
        (self.repo / ".agents/tools/hooks").unlink() if not os.name == "nt" else os.rmdir(self.repo / ".agents/tools/hooks")

        # Symlinked .gitignore rejected
        (self.repo / ".gitignore").symlink_to(outside_file)
        self.run_cli("apply", expected=2)
        self.assertEqual(outside_file.read_text(encoding="utf-8"), "keep\n")
        (self.repo / ".gitignore").unlink()

        # Dangling .gitattributes rejected
        (self.repo / ".gitattributes").symlink_to(outside_dir / "missing.attr")
        self.run_cli("apply", expected=2)
        self.assertFalse((outside_dir / "missing.attr").exists())

    def test_malformed_claude_md_adoption_never_unlinks_claude_md(self):
        bad_claude = "# Prose\n<!-- agent-scaffold:start -->\nunclosed\n"
        self.write("CLAUDE.md", bad_claude)
        self.run_cli("apply", expected=2)
        self.assertTrue((self.repo / "CLAUDE.md").is_file())
        self.assertFalse((self.repo / "CLAUDE.md").is_symlink())
        self.assertEqual((self.repo / "CLAUDE.md").read_text(encoding="utf-8"), bad_claude)
        self.assertFalse((self.repo / "AGENTS.md").exists())

    def test_v1_claude_md_only_repo_migrates_preserving_settings_and_prose(self):
        self.write(
            "CLAUDE.md",
            "# Claude Only\n\n<!-- agent-scaffold:start (managed; edit outside) profile=light domains=release -->\n"
            "## Agent Harness\nLegacy\n<!-- agent-scaffold:end -->\n",
        )
        self.run_cli("upgrade")
        self.assertTrue((self.repo / "CLAUDE.md").is_symlink())
        agents = (self.repo / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("# Claude Only", agents)
        self.assertIn("profile=light conventions=off release=on", agents)
        self.assertTrue((self.repo / ".agents/tools/release/release-plan.py").is_file())
        self.assertFalse((self.repo / ".agents/conventions").exists())
        self.assertFalse((self.repo / ".agents/tools/worktree.py").exists())

    def test_directory_at_retired_path_refused_and_user_paths_hook_preserved(self):
        self.seed_v1_scaffold(
            header="<!-- agent-scaffold:start (managed; edit outside) profile=default domains=docs -->",
            include_release=False,
        )
        # Add a user PostToolUse hook calling hooks.py --paths
        cfg_path = self.repo / ".claude/settings.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["hooks"]["PostToolUse"][0]["hooks"].append(
            {"type": "command", "command": "python -X utf8 .agents/tools/hooks.py --paths | xargs prettier -w", "timeout": 30}
        )
        cfg_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

        # Replace retired worktree.sh with a directory containing user content
        wt_sh = self.repo / ".agents/tools/worktree.sh"
        wt_sh.unlink()
        wt_sh.mkdir()
        (wt_sh / "keep.txt").write_text("user\n", encoding="utf-8")
        plan = json.loads(self.run_cli("plan", "--json").stdout)
        self.assertFalse(plan["ok"])
        self.run_cli("upgrade", expected=2)
        self.assertTrue((wt_sh / "keep.txt").is_file())

        # Remove directory and upgrade cleanly -> user --paths hook survives!
        shutil.rmtree(wt_sh)
        self.run_cli("upgrade")
        upgraded = cfg_path.read_text(encoding="utf-8")
        self.assertIn("hooks.py --paths | xargs prettier -w", upgraded)


if __name__ == "__main__":
    unittest.main(verbosity=2)
