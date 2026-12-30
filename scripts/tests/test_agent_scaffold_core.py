#!/usr/bin/env python3
"""Unit tests for the single-process agent-scaffold core engine."""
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
    spec = importlib.util.spec_from_file_location("harness_core_test", CORE_PATH)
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

    def test_manifest_tracks_retired_content_and_rejects_unsafe_paths(self):
        manifest = CORE.load_manifest()
        self.assertEqual(manifest["schema_version"], 3)
        self.assertIn(".agents/conventions/git.md", manifest["retired_assets"])
        self.assertIn(".agents/NOTICE.md", manifest["retired_assets"])
        self.assertTrue(all(len(v) == 64 for v in manifest["retired_assets"].values()))
        with self.assertRaises(CORE.CoreError):
            CORE._safe_relative("../escape", "asset")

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

    def test_render_and_parse_switches(self):
        import itertools
        for values in itertools.product((True, False), repeat=3):
            settings = CORE.Settings(*values)
            block = CORE.render_agents_template(SKILL / "assets/scaffold/AGENTS.harness.md", settings)
            self.assertEqual(CORE.resolve_settings(self.root, agents_text=block), settings)
            self.assertEqual("worktree.py" in block, settings.worktree)
            self.assertEqual("cli-design.md" in block, settings.conventions)
            self.assertEqual("release/README.md" in block, settings.release)

    def test_malformed_markers_rejected(self):
        (self.root / "AGENTS.md").write_text("<!-- agent-scaffold:start -->\nno end\n", encoding="utf-8")
        with self.assertRaises(CORE.CoreError):
            CORE.extract_managed_block((self.root / "AGENTS.md").read_text(encoding="utf-8"))

    def test_duplicate_empty_unknown_and_mixed_header_metadata_rejected(self):
        bad_headers = (
            "<!-- agent-scaffold:start (managed; edit outside) profile=default profile=light conventions=on release=off -->",
            "<!-- agent-scaffold:start (managed; edit outside) profile= conventions=on release=off -->",
            "<!-- agent-scaffold:start (managed; edit outside) profile=default bogus=1 -->",
            "<!-- agent-scaffold:start (managed; edit outside) profile=default domains=docs conventions=on release=off -->",
            "<!-- agent-scaffold:start (managed; edit outside) profile=default",
        )
        for header in bad_headers:
            with self.subTest(header=header):
                block = f"{header}\n## Agent Harness\n<!-- agent-scaffold:end -->\n"
                with self.assertRaises(CORE.CoreError):
                    CORE.parse_managed_header(block)

    def test_unsupported_settings_are_never_inferred(self):
        (self.root / "CLAUDE.md").write_text(
            "<!-- agent-scaffold:start (managed; edit outside) profile=light -->\n<!-- agent-scaffold:end -->\n")
        with self.assertRaises(CORE.CoreError):
            CORE.resolve_settings(self.root)


class HookReconciliationTests(unittest.TestCase):
    def test_preserve_user_hooks_and_remove_only_scaffold_hooks(self):
        source = CORE.load_json(SKILL / "assets/host/codex.hooks.json")
        user = {"type": "command", "command": "python -X utf8 .agents/tools/hooks.py --guard --custom"}
        budget = {"type": "command", "command": "python -X utf8 .agents/tools/hooks.py --budget"}
        config = {"hooks": {"PostToolUse": [{"matcher":"Edit", "hooks":[user, budget]}]}, "custom": True}
        installed = CORE.merge_hooks(config, CORE.prepare_hooks(source, True))
        self.assertEqual(installed["hooks"]["PostToolUse"][0]["hooks"], [user])
        self.assertEqual(CORE.verify_hooks(installed, source), [])
        self.assertEqual(CORE.merge_hooks(installed, source), installed)
        disabled = CORE.merge_hooks(installed, CORE.prepare_hooks(source, False))
        self.assertTrue(disabled["custom"])
        self.assertEqual(list(disabled["hooks"]), ["PostToolUse"])

    def test_null_hooks_and_invalid_hook_json_handled_without_crash(self):
        claude_src = CORE.load_json(SKILL / "assets/host/claude.settings.json")
        addition = CORE.prepare_hooks(claude_src, True)
        merged = CORE.merge_hooks({"hooks": None, "theme": "light"}, addition)
        self.assertEqual([], CORE.verify_hooks(merged, addition))
        self.assertEqual([], CORE.verify_hooks({"hooks": None}, {"hooks": None}))
        self.assertTrue(CORE.verify_hooks({"hooks": None}, addition))

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / ".claude").mkdir()
            (repo / ".claude/settings.json").write_text("[]\n", encoding="utf-8")
            manifest = CORE.load_manifest(CORE.DEFAULT_MANIFEST)
            item = CORE.asset_by_id(manifest, "host.claude-hooks")
            settings = CORE.Settings(True, True, False)
            rec = CORE._inspect_hooks(SKILL, repo, settings, item, for_verify=False)
            self.assertEqual(rec["status"], "attention")
            rec_v = CORE._inspect_hooks(SKILL, repo, settings, item, for_verify=True)
            self.assertEqual(rec_v["status"], "fail")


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
        dst.write_bytes(b"*.bin binary\nfixtures/** -text\n")
        candidate = CORE.line_endings_candidate(dst, src).decode("utf-8")
        self.assertTrue(candidate.startswith(CORE.EOL_START))
        self.assertIn("*.bin binary\nfixtures/** -text\n", candidate)
        dst.write_bytes(candidate.encode("utf-8"))
        self.assertEqual(CORE.line_endings_candidate(dst, src).decode("utf-8"), candidate)

    def test_reconcile_lines_adds_required_and_strips_retired_only(self):
        existing = "keep-user\n.agents/tools/*.sh text eol=lf\n"
        updated = CORE.reconcile_lines(
            existing,
            [".agents/tools/*.py text eol=lf"],
            remove_lines=[".agents/tools/*.sh text eol=lf"],
        )
        self.assertEqual(updated, "keep-user\n.agents/tools/*.py text eol=lf\n")

    def test_line_endings_candidate_preserves_bom_crlf_hoists_block_and_rejects_dangling_symlink(self):
        src = SKILL / "assets/scaffold/gitattributes"
        dst = self.root / ".gitattributes"
        # BOM + CRLF + existing rules before managed block -> BOM stays at byte 0, CRLF preserved, block hoisted to top
        raw = (
            b"\xef\xbb\xbf*.bin binary\r\n"
            b"# agent-scaffold:line-endings:start\r\n* text=auto\r\n# agent-scaffold:line-endings:end\r\n"
            b"fixtures/** -text\r\n"
        )
        dst.write_bytes(raw)
        out = CORE.line_endings_candidate(dst, src)
        self.assertTrue(out.startswith(b"\xef\xbb\xbf# agent-scaffold:line-endings:start\r\n"))
        self.assertIn(b"\r\n*.bin binary\r\nfixtures/** -text\r\n", out)
        self.assertEqual(out.count(b"\xef\xbb\xbf"), 1)
        dst.write_bytes(out)
        self.assertEqual(CORE.line_endings_candidate(dst, src), out)

        # Dangling symlink rejected before .exists()
        dst.unlink()
        dst.symlink_to(self.root / "nonexistent-gitattributes")
        with self.assertRaises(CORE.CoreError):
            CORE.line_endings_candidate(dst, src)

    def test_line_endings_checks_detects_crlf_honors_exceptions_and_catches_minus_text(self):
        repo = self.root / "eol-repo"
        repo.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        def git(*args):
            cp = subprocess.run(["git", "-C", str(repo), *args], env=env, capture_output=True, text=True)
            self.assertEqual(cp.returncode, 0, cp.stderr)
        git("init", "-q", "-b", "main")
        git("config", "user.name", "EOL Test")
        git("config", "user.email", "eol@example.invalid")
        git("config", "core.autocrlf", "false")
        (repo / ".agents/tools").mkdir(parents=True)
        (repo / ".agents/tools/hooks.py").write_bytes(b"print('ok')\n")
        (repo / "crlf.txt").write_bytes(b"a\r\nb\r\n")
        (repo / "win.bat").write_bytes(b"@echo off\r\n")
        (repo / "raw.dat").write_bytes(b"a\r\nb\r\n")
        git("add", ".")
        git("commit", "-qm", "seed crlf")
        # Now write .gitattributes with eol=lf defaults + -text exception for raw.dat
        (repo / ".gitattributes").write_bytes(
            (SKILL / "assets/scaffold/gitattributes").read_bytes()
            + b"\n.agents/tools/*.py text eol=lf\nraw.dat -text\n"
        )
        checks = {c["id"]: c for c in CORE.line_endings_checks(repo, [".agents/tools/hooks.py"])}
        self.assertEqual(checks["eol.managed-attributes"]["status"], "pass")
        self.assertNotIn("eol.tracked-crlf", checks)
        checks = {c["id"]: c for c in CORE.line_endings_checks(repo, ["crlf.txt", "win.bat", "raw.dat"])}
        self.assertIn("eol.tracked-crlf", checks)
        self.assertEqual(checks["eol.tracked-crlf"]["status"], "attention")
        self.assertIn("crlf.txt", checks["eol.tracked-crlf"]["detail"])
        self.assertNotIn("win.bat", checks["eol.tracked-crlf"]["detail"])
        self.assertNotIn("raw.dat", checks["eol.tracked-crlf"]["detail"])

        # Overriding managed runtime with -text must fail eol.managed-attributes!
        (repo / ".gitattributes").write_bytes(
            (repo / ".gitattributes").read_bytes() + b".agents/tools/hooks.py -text\n"
        )
        checks2 = {c["id"]: c for c in CORE.line_endings_checks(repo, [".agents/tools/hooks.py"])}
        self.assertEqual(checks2["eol.managed-attributes"]["status"], "fail")


class RuntimeRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="scaffold-rt-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def _init_repo(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        for args in (
            ("init", "-q", "-b", "main"),
            ("config", "user.name", "RT"),
            ("config", "user.email", "rt@example.invalid"),
            ("config", "core.autocrlf", "false"),
            ("config", "core.symlinks", "true"),
            ("config", "commit.gpgsign", "false"),
        ):
            cp = subprocess.run(["git", "-C", str(path), *args], env=env, capture_output=True, text=True)
            self.assertEqual(cp.returncode, 0, cp.stderr)

    def test_hooks_blocks_symlink_bypasses_and_allow_trunk_edit_write(self):
        repo = self.root / "primary"
        self._init_repo(repo)
        (repo / ".gitignore").write_text("ignored/\n.agents/allow-trunk-edit\n", encoding="utf-8")
        (repo / "AGENTS.md").write_text("# Root\n", encoding="utf-8")
        hooks_dst = repo / ".agents/tools/hooks.py"
        hooks_dst.parent.mkdir(parents=True, exist_ok=True)
        hooks_dst.write_bytes((SKILL / "assets/runtime/hooks.py").read_bytes())
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "WORKTREE_", "CLAUDE_"))}
        env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        subprocess.run(["git", "-C", str(repo), "add", "."], env=env, check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], env=env, check=True)

        wt = self.root / "linked"
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-qb", "feat/x", str(wt)], env=env, check=True)
        # 1. Symlink inside linked worktree -> primary AGENTS.md
        (wt / "escape.md").symlink_to(repo / "AGENTS.md")
        # 2. Dangling symlink inside linked worktree -> primary NEW.md
        (wt / "dangling.md").symlink_to(repo / "NEW.md")
        # 3. Symlink inside primary ignored/ -> primary AGENTS.md
        (repo / "ignored").mkdir()
        (repo / "ignored/escape.md").symlink_to(repo / "AGENTS.md")

        for cwd, target in (
            (wt, wt / "escape.md"),
            (wt, wt / "dangling.md"),
            (repo, repo / "ignored/escape.md"),
            (repo, repo / ".agents/allow-trunk-edit"),
        ):
            with self.subTest(target=str(target)):
                payload = json.dumps({"cwd": str(cwd), "tool_input": {"file_path": str(target)}})
                cp = subprocess.run(
                    [sys.executable, "-X", "utf8", str(wt / ".agents/tools/hooks.py"), "--guard"],
                    input=payload, env=env, capture_output=True, text=True, encoding="utf-8",
                )
                self.assertEqual(cp.returncode, 2, cp.stdout + cp.stderr)

        self.assertEqual([c["limit"] for c in CORE.budget_checks(repo) if c["path"] == "AGENTS.md"], [8000])

    def test_relink_replaces_dir_symlinks_and_detects_non_120000_mode(self):
        relink = CORE._relink_mod()
        self.assertFalse(relink.managed_skill_target("../../.agents/skills/../../vendor/x"))
        self.assertTrue(relink.managed_skill_target("../../.agents/skills/demo"))

        repo = self.root / "relink-repo"
        self._init_repo(repo)
        (repo / ".agents/skills/demo").mkdir(parents=True)
        (repo / ".agents/skills/demo/SKILL.md").write_text("---\nname: demo\ndescription: x\n---\n", encoding="utf-8")
        (repo / ".claude/skills").mkdir(parents=True)
        # Placeholder file materialized into real directory symlink (tests Windows dir-symlink swap!)
        (repo / ".claude/skills/demo").write_text("../../.agents/skills/demo\n", encoding="utf-8")
        self.assertEqual(relink.sync_skills(repo), 0)
        self.assertTrue((repo / ".claude/skills/demo").is_symlink())
        self.assertEqual(relink.check_skills(repo), 0)

        # Wrong managed target replaced cleanly on Windows & POSIX
        relink.unlink_entry(repo / ".claude/skills/demo")
        (repo / ".agents/skills/other").mkdir(parents=True)
        os.symlink(relink.native_target("../../.agents/skills/other"), repo / ".claude/skills/demo", target_is_directory=True)
        self.assertEqual(relink.sync_skills(repo), 0)
        self.assertEqual(relink.read_target(repo / ".claude/skills/demo"), "../../.agents/skills/demo")

        # Non-120000 index entry caught by --check
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        blob = subprocess.check_output(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=b"../../.agents/skills/demo\n", env=env,
        ).decode().strip()
        subprocess.run(
            ["git", "-C", str(repo), "update-index", "--add", "--cacheinfo", f"100644,{blob},.claude/skills/demo"],
            env=env, check=True,
        )
        self.assertEqual(relink.check_skills(repo), 1)

    def test_worktree_hardlink_tree_preserves_symlinks_and_dangling_links(self):
        wt_mod = CORE._load_module("agent_scaffold_worktree_test", SKILL / "assets/runtime/worktree.py")
        src = self.root / "share-src"
        dst = self.root / "share-dst"
        (src / "real-sub").mkdir(parents=True)
        (src / "real-sub/data.txt").write_text("hello\n", encoding="utf-8")
        (src / "dir-link").symlink_to("real-sub", target_is_directory=True)
        (src / "file-link").symlink_to("real-sub/data.txt")
        (src / "dangling-link").symlink_to("does-not-exist.txt")

        wt_mod._hardlink_tree(src, dst)
        self.assertTrue((dst / "dir-link").is_symlink())
        self.assertTrue((dst / "file-link").is_symlink())
        self.assertTrue((dst / "dangling-link").is_symlink())
        self.assertEqual((dst / "real-sub/data.txt").read_text(encoding="utf-8"), "hello\n")

    def test_generate_subagents_reserved_names_duplicate_keys_and_empty_dirs(self):
        gen = CORE._subagent_mod()
        for bad in ("com1", "com9", "lpt1", "lpt9", "con", "nul"):
            with self.subTest(bad=bad):
                with self.assertRaises(SystemExit):
                    gen.validate_agent_name(bad, "test")
        # 0 subagents must not create empty .claude/agents or .codex/agents
        empty_repo = self.root / "empty-sa"
        empty_repo.mkdir()
        self.assertEqual(gen.run(empty_repo, check=False, quiet=True), 0)
        self.assertFalse((empty_repo / ".claude/agents").exists())
        self.assertFalse((empty_repo / ".codex/agents").exists())

        # Duplicate JSON key rejected; YAML keyword key quoted; Codex int bounds checked
        sa_dir = empty_repo / ".agents/subagents/reviewer"
        sa_dir.mkdir(parents=True)
        (sa_dir / "metadata.json").write_text('{"name":"reviewer","name":"reviewer","description":"d"}\n', encoding="utf-8")
        (sa_dir / "instructions.md").write_text("Review.\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            gen.load_subagents(empty_repo)

        with self.assertRaises(SystemExit):
            gen.validate_source("reviewer", {"name": "reviewer", "description": "d", "codex": {"limit": 2**64}}, "ok")
        with self.assertRaises(SystemExit):
            gen.validate_source("reviewer", {"name": "reviewer", "description": "d", "claude": {"model": 123}}, "ok")
        rendered = gen.render_claude({"name": "reviewer", "meta": {"name": "reviewer", "description": "d", "claude": {"on": True}}, "instructions": "ok\n"})
        self.assertIn('"on": true', rendered)

    def test_release_plan_signature_control_bytes_calver_and_prefix_validation(self):
        planner = SKILL / "assets/runtime/release/release-plan.py"
        extractor = SKILL / "assets/runtime/release/extract-changelog.py"
        repo = self.root / "rel-repo"
        self._init_repo(repo)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        # File named HEAD + commit body containing \x1e/\x1f + log.showSignature=true
        (repo / "HEAD").write_text("not a ref\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "config", "log.showSignature", "true"], env=env, check=True)
        subprocess.run(["git", "-C", str(repo), "add", "HEAD"], env=env, check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "feat: handle control", "-m", "body\x1e\x1fwith controls"], env=env, check=True)

        cp = subprocess.run([sys.executable, str(planner), "--repo", str(repo), "--verbose"], env=env, capture_output=True, text=True)
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        data = json.loads(cp.stdout)
        self.assertEqual(data["selected_tag"], "v0.1.0")
        self.assertEqual(len(data["commits"]), 1)

        # Invalid --tag-prefix exits 2
        bad = subprocess.run([sys.executable, str(planner), "--repo", str(repo), "--tag-prefix", "bad prefix", "--verbose"], env=env, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)

        # Unprefixed CalVer tag triggers tag-format attention (not ignored as invalid SemVer)
        subprocess.run(["git", "-C", str(repo), "tag", "-a", "2026.07", "-m", "calver"], env=env, check=True)
        cal = subprocess.run([sys.executable, str(planner), "--repo", str(repo), "--tag-prefix", "", "--verbose"], env=env, capture_output=True, text=True)
        self.assertEqual(cal.returncode, 1, cal.stdout + cal.stderr)
        cal_data = json.loads(cal.stdout)
        self.assertIn("2026.07", cal_data["other_format_tags"])
        self.assertTrue(any(a["id"] == "tag-format" for a in cal_data["attention"]))

        # Invalid UTF-8 changelog exits 1 cleanly without traceback
        bad_cl = self.root / "bad-changelog.md"
        bad_cl.write_bytes(b"\xff\xfeinvalid")
        ex = subprocess.run(
            [sys.executable, str(extractor), "--changelog", str(bad_cl), "--tag", "v1.0.0", "--output", str(self.root / "notes.md")],
            env=env, capture_output=True, text=True,
        )
        self.assertEqual(ex.returncode, 1)
        self.assertNotIn("Traceback", ex.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
