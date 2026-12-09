#!/usr/bin/env python3
"""Unit tests for the single-process v2 agent-scaffold core engine."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills/agent-scaffold"
CORE_PATH = SKILL / "scripts/harness-core.py"


def _load_core():
    spec = importlib.util.spec_from_file_location("harness_core_v2_test", CORE_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


CORE = _load_core()


class ManifestAndJsonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_default_manifest_validates_schema_v2(self):
        manifest = CORE.load_manifest(CORE.DEFAULT_MANIFEST)
        self.assertEqual(manifest["schema_version"], 2)
        self.assertIn(".agents/tools/worktree.sh", manifest["retired_assets"])
        self.assertIn(".agents/tools/hooks/hook-paths.py", manifest["retired_assets"])

    def test_strict_json_rejects_duplicate_keys_nonfinite_and_surrogates(self):
        for name, raw in (
            ("dup.json", '{"a": 1, "a": 2}\n'),
            ("nan.json", '{"a": NaN}\n'),
            ("inf.json", '{"a": 1e9999}\n'),
            ("surrogate.json", '{"a": "\\ud800"}\n'),
        ):
            with self.subTest(name=name):
                path = self.root / name
                path.write_text(raw, encoding="utf-8")
                with self.assertRaises(CORE.CoreError):
                    CORE.load_json(path)

    def test_valid_unicode_pair_and_null_hooks_accepted(self):
        path = self.root / "ok.json"
        path.write_text('{"label":"\\ud83d\\ude00","hooks":null}\n', encoding="utf-8")
        data = CORE.load_json(path)
        self.assertEqual(data["label"], "\U0001f600")
        CORE.validate_hook_config(data, "ok.json")

    def test_atomic_replace_preserves_mtime_when_unchanged_and_repairs_exec_bit(self):
        src = self.root / "src.py"
        dst = self.root / "dst.py"
        src.write_bytes(b"#!/usr/bin/env python\nprint('ok')\n")
        self.assertTrue(CORE.atomic_replace_file(src, dst, executable=True))
        os.utime(dst, ns=(946684800000000000, 946684800000000000))
        if os.name != "nt":
            dst.chmod(0o644)
        self.assertFalse(CORE.atomic_replace_file(src, dst, executable=True))
        self.assertEqual(dst.stat().st_mtime_ns, 946684800000000000)
        if os.name != "nt":
            self.assertTrue(stat.S_IMODE(dst.stat().st_mode) & 0o111)


class HeaderAndSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.template = SKILL / "assets/scaffold/AGENTS.harness.md"

    def test_render_and_parse_v2_header_combinations(self):
        for profile in ("default", "light"):
            for conv in (True, False):
                for rel in (True, False):
                    with self.subTest(profile=profile, conv=conv, rel=rel):
                        settings = CORE.Settings(profile=profile, conventions=conv, release=rel)
                        rendered = CORE.render_agents_template(self.template, settings)
                        self.assertIn(
                            f"profile={profile} conventions={'on' if conv else 'off'} release={'on' if rel else 'off'}",
                            rendered.splitlines()[0],
                        )
                        self.assertEqual("Worktree-per-change" in rendered, profile == "default")
                        self.assertEqual(".agents/conventions/docs.md" in rendered, conv)
                        self.assertEqual(".agents/tools/release/README.md" in rendered, rel)
                        self.assertEqual("### Convention guides" in rendered, conv or rel)
                        (self.root / "AGENTS.md").write_text("# Project\n\n" + rendered, encoding="utf-8")
                        parsed = CORE.resolve_settings(self.root)
                        self.assertEqual((parsed.profile, parsed.conventions, parsed.release), (profile, conv, rel))
                        self.assertFalse(parsed.migrated_from_v1)

    def test_resolve_v1_compact_3line_and_unmarked_headers(self):
        # Compact v1 header with all domains
        (self.root / "AGENTS.md").write_text(
            "<!-- agent-scaffold:start (managed; edit outside) profile=default domains=docs,testing,release -->\n"
            "## Agent Harness\n<!-- agent-scaffold:end -->\n",
            encoding="utf-8",
        )
        s = CORE.resolve_settings(self.root)
        self.assertEqual((s.profile, s.conventions, s.release, s.migrated_from_v1), ("default", True, True, True))

        # Compact v1 header with domains=none
        (self.root / "AGENTS.md").write_text(
            "<!-- agent-scaffold:start (managed; edit outside) profile=light domains=none -->\n"
            "## Agent Harness\n<!-- agent-scaffold:end -->\n",
            encoding="utf-8",
        )
        s = CORE.resolve_settings(self.root)
        self.assertEqual((s.profile, s.conventions, s.release, s.migrated_from_v1), ("light", False, False, True))

        # Legacy 3-line v1 header
        (self.root / "AGENTS.md").write_text(
            "<!-- agent-scaffold:start -->\n"
            "<!-- agent-scaffold:profile=light -->\n"
            "<!-- agent-scaffold:domains=docs,git -->\n"
            "## Agent Harness\n<!-- agent-scaffold:end -->\n",
            encoding="utf-8",
        )
        s = CORE.resolve_settings(self.root)
        self.assertEqual((s.profile, s.conventions, s.release, s.migrated_from_v1), ("light", True, False, True))

        # Unmarked legacy default block
        (self.root / "AGENTS.md").write_text(
            "<!-- agent-scaffold:start -->\n### Worktree-per-change (hard rule)\n<!-- agent-scaffold:end -->\n",
            encoding="utf-8",
        )
        s = CORE.resolve_settings(self.root)
        self.assertEqual((s.profile, s.conventions, s.release, s.migrated_from_v1), ("default", True, False, True))

        # Ambiguous unmarked block refuses without explicit --profile
        (self.root / "AGENTS.md").write_text(
            "<!-- agent-scaffold:start -->\nCustom body\n<!-- agent-scaffold:end -->\n",
            encoding="utf-8",
        )
        with self.assertRaises(CORE.CoreError):
            CORE.resolve_settings(self.root)
        s = CORE.resolve_settings(self.root, profile="light")
        self.assertEqual(s.profile, "light")

    def test_malformed_markers_rejected(self):
        (self.root / "AGENTS.md").write_text("<!-- agent-scaffold:start -->\nno end\n", encoding="utf-8")
        with self.assertRaises(CORE.CoreError):
            CORE.extract_managed_block((self.root / "AGENTS.md").read_text(encoding="utf-8"))


class HookReconciliationTests(unittest.TestCase):
    def test_prepare_and_merge_upgrades_all_v1_hook_commands_and_preserves_user_hooks(self):
        claude_src = CORE.load_json(SKILL / "assets/host/claude.settings.json")
        addition_default = CORE.prepare_hooks(claude_src, "default")
        addition_light = CORE.prepare_hooks(claude_src, "light")
        self.assertIn("PreToolUse", addition_default["hooks"])
        self.assertNotIn("PreToolUse", addition_light["hooks"])

        legacy_existing = {
            "theme": "dark",
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Edit|MultiEdit|Write|NotebookEdit",
                        "hooks": [
                            {"type": "command", "command": "python -X utf8 \"${CLAUDE_PROJECT_DIR}/.agents/tools/hooks/hook-paths.py\" --guard", "timeout": 30},
                            {"type": "command", "command": "bash .agents/tools/hooks/trunk_edit_guard.sh", "timeout": 30},
                            {"type": "command", "command": "echo user-pre-hook", "timeout": 10},
                        ],
                    }
                ],
                "PostToolUse": [
                    {
                        "matcher": "Edit|MultiEdit|Write",
                        "hooks": [
                            {"type": "command", "command": "git -c alias.agent-scaffold-hook=!sh .agents/tools/hooks/hook-launcher.sh .agents/tools/hooks/authority_doc_budget.sh", "timeout": 30},
                            {"type": "command", "command": "python .agents/hooks/format-on-edit.py", "timeout": 15},
                        ],
                    }
                ],
            },
        }
        merged_default = CORE.merge_hooks(legacy_existing, addition_default)
        self.assertEqual(merged_default["theme"], "dark")
        self.assertEqual([], CORE.verify_hooks(merged_default, addition_default))
        pre_cmds = [h["command"] for h in merged_default["hooks"]["PreToolUse"][0]["hooks"]]
        post_cmds = [h["command"] for h in merged_default["hooks"]["PostToolUse"][0]["hooks"]]
        self.assertIn("echo user-pre-hook", pre_cmds)
        self.assertIn("python .agents/hooks/format-on-edit.py", post_cmds)
        self.assertEqual(len(pre_cmds), 2)
        self.assertEqual(len(post_cmds), 2)

        # Switching to light removes managed --guard while preserving user PreToolUse hook!
        merged_light = CORE.merge_hooks(merged_default, addition_light)
        self.assertEqual([], CORE.verify_hooks(merged_light, addition_light))
        light_pre_cmds = [h["command"] for h in merged_light["hooks"]["PreToolUse"][0]["hooks"]]
        self.assertEqual(light_pre_cmds, ["echo user-pre-hook"])


class HookPythonProbeTests(unittest.TestCase):
    def test_missing_python_reports_fail(self):
        with mock.patch.object(CORE.shutil, "which", return_value=None):
            rec = CORE.hook_python_check()
        self.assertEqual(rec["status"], "fail")
        self.assertIn("127", rec["detail"])

    def test_working_python_reports_pass(self):
        with mock.patch.object(CORE.shutil, "which", return_value=sys.executable):
            rec = CORE.hook_python_check()
        self.assertEqual(rec["status"], "pass")


class CliParsingTests(unittest.TestCase):
    def test_cli_validation_and_help_no_masking(self):
        self.assertEqual(CORE.main(["--help"]), 0)
        self.assertEqual(CORE.main(["apply", "--help"]), 0)
        for bad in (
            [],
            ["--help", "--unknown"],
            ["apply", "--help", "--unknown"],
            ["init"],
            ["apply", "--json"],
            ["upgrade", "--json"],
            ["apply", "--conventions", "--no-conventions"],
            ["apply", "--release", "--no-release"],
            ["doctor", "--profile", "light"],
            ["apply", "--domains", "all"],
        ):
            with self.subTest(bad=bad):
                self.assertEqual(CORE.main(bad), 2)


class EolAndLineReconcileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_line_endings_candidate_prepends_and_preserves_project_rules(self):
        src = SKILL / "assets/scaffold/gitattributes"
        dst = self.root / ".gitattributes"
        dst.write_text("*.bin binary\nfixtures/** -text\n", encoding="utf-8")
        candidate = CORE.line_endings_candidate(dst, src).decode("utf-8")
        self.assertTrue(candidate.startswith(CORE.EOL_START))
        self.assertIn("*.bin binary\nfixtures/** -text\n", candidate)
        dst.write_text(candidate, encoding="utf-8")
        self.assertEqual(CORE.line_endings_candidate(dst, src).decode("utf-8"), candidate)

    def test_reconcile_lines_adds_required_and_strips_retired_only(self):
        existing = "keep-user\n.agents/tools/*.sh text eol=lf\n"
        updated = CORE.reconcile_lines(
            existing,
            [".agents/tools/*.py text eol=lf"],
            remove_lines=[".agents/tools/*.sh text eol=lf"],
        )
        self.assertEqual(updated, "keep-user\n.agents/tools/*.py text eol=lf\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
