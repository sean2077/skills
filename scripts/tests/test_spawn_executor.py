#!/usr/bin/env python3
"""Offline tests for skills/agent-executors/scripts/spawn-executor.mjs."""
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
SPAWNER = ROOT / "skills/agent-executors/scripts/spawn-executor.mjs"
EXECUTOR_DIR = SPAWNER.parent.parent
NODE = shutil.which("node")
if NODE is None:
    raise RuntimeError("Node.js is required to test spawn-executor.mjs")

PRIVATE_SCREEN_SECRET = "TOP-SECRET-SCREEN-LINE-NEVER-LEAK"

READY_CLAUDE_SCREEN = (
    f"banner {PRIVATE_SCREEN_SECRET}\n"
    "────────────────────────────────────────\n"
    "❯ \n"
    "────────────────────────────────────────\n"
    "  ⏵⏵ bypass permissions on (shift+tab to cycle)   ? for shortcuts\n"
)

READY_AGY_SCREEN = (
    "Antigravity CLI\n"
    "› \n"
    "  Ask anything · ? for help\n"
)

MOCK_WEZTERM = r"""
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";

const args = process.argv.slice(2);
const statePath = process.env.FIXTURE_WEZ_STATE;
const capturePath = process.env.FIXTURE_WEZ_CAPTURE;
const stdinText = readFileSync(0).toString("utf8");

appendFileSync(
  capturePath,
  JSON.stringify({
    argv: args,
    socket: process.env.WEZTERM_UNIX_SOCKET ?? null,
    pane_env: process.env.WEZTERM_PANE ?? null,
    stdin: stdinText,
  }) + "\n",
);

const state = JSON.parse(readFileSync(statePath, "utf8"));
if (args[0] !== "cli" || args[1] !== "--no-auto-start") {
  process.stderr.write("unexpected command");
  process.exit(2);
}

const sub = args[2];

if (sub === "list") {
  process.stdout.write(JSON.stringify(state.panes || []));
  process.exit(0);
}

if (sub === "spawn") {
  if (state.fail_spawn) {
    process.stderr.write("spawn failed");
    process.exit(1);
  }
  const newPaneId = state.spawn_pane_id ?? 7;
  const newTabId = state.spawn_tab_id ?? 4;
  const newWindowId = state.spawn_window_id ?? 0;
  state.panes = state.panes || [];
  state.panes.push({
    pane_id: newPaneId,
    tab_id: newTabId,
    window_id: newWindowId,
    title: "new-pane",
    tty_name: null,
  });
  writeFileSync(statePath, JSON.stringify(state));
  process.stdout.write(`${newPaneId}\n`);
  process.exit(0);
}

if (sub === "set-tab-title") {
  process.exit(0);
}

if (sub === "kill-pane") {
  const idx = args.indexOf("--pane-id");
  const target = idx >= 0 ? String(args[idx + 1]) : null;
  state.killed = state.killed || [];
  state.killed.push(target);
  state.panes = (state.panes || []).filter(p => String(p.pane_id) !== target);
  writeFileSync(statePath, JSON.stringify(state));
  process.exit(0);
}

if (sub === "get-text") {
  const seq = state.screens || [];
  const count = state.get_count || 0;
  state.get_count = count + 1;
  let screen;
  if (state.post_send_screen !== undefined) {
    screen = state.post_send_screen;
  } else if (seq.length > 0) {
    screen = seq[Math.min(count, seq.length - 1)];
  } else {
    screen = "";
  }
  writeFileSync(statePath, JSON.stringify(state));
  process.stdout.write(screen);
  process.exit(0);
}

if (sub === "send-text") {
  if (state.fail_send) process.exit(1);
  if (args.includes("--no-paste")) {
    const seq = state.screens || [];
    const last = seq.length > 0 ? seq[seq.length - 1] : "";
    state.post_send_screen = state.only_redraw ? last + "\nQuota refreshed" : last + "\n❯ submitted\n✶ Working… (esc to interrupt)\n";
    writeFileSync(statePath, JSON.stringify(state));
  }
  process.exit(0);
}

process.exit(1);
"""


class SpawnExecutorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="spawn-exec-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.checkout = self.work / "repo checkout"
        self.checkout.mkdir()
        self.panes_dir = self.work / "panes"
        self.panes_dir.mkdir()
        self.state_path = self.work / "wez-state.json"
        self.capture_path = self.work / "wez-calls.jsonl"
        self.mock_wez = self.work / "mock-wezterm.mjs"
        self.mock_wez.write_text(MOCK_WEZTERM, encoding="utf-8")

        self.socket = (
            r"C:\Users\sean\.local\share\wezterm\gui-sock-main"
            if os.name == "nt"
            else "/run/user/1000/wezterm/gui-sock-main"
        )
        self.instance_key = "gui-sock-main"

        self.env = os.environ.copy()
        for key in list(self.env):
            if key.startswith((
                "WEZTERM_", "CLAUDE_CODE_", "ANTIGRAVITY_", "TARGET_", "CODEX_",
                "FIXTURE_", "AGENT_PANES_", "SPAWN_",
            )):
                del self.env[key]
        for key in ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_BIN", "AGY_BIN", "NO_COLOR", "MESSAGING_SKILL_DIR"):
            self.env.pop(key, None)

        self.env.update({
            "AGENT_PANES_DIR": str(self.panes_dir),
            "WEZTERM_BIN": str(self.mock_wez),
            "SPAWN_POLL_MS": "0",
            "WEZTERM_SUBMIT_DELAY_MS": "0",
            "FIXTURE_WEZ_STATE": str(self.state_path),
            "FIXTURE_WEZ_CAPTURE": str(self.capture_path),
            "PYTHONUTF8": "1",
        })
        self.write_state()

    def write_state(self, **overrides):
        state = {
            "panes": [
                {"pane_id": 2, "tab_id": 0, "window_id": 0, "title": "planner", "tty_name": None},
            ],
            "spawn_pane_id": 7,
            "spawn_tab_id": 4,
            "spawn_window_id": 0,
            "screens": ["", "Loading...\n", READY_CLAUDE_SCREEN],
        }
        state.update(overrides)
        self.state_path.write_text(json.dumps(state), encoding="utf-8")

    def register_planner(self, pane_id="2", session_id="planner-sess-2"):
        inst_dir = self.panes_dir / self.instance_key
        inst_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "version": 1,
            "harness": "claude",
            "pane_id": str(pane_id),
            "wezterm_socket": self.socket,
            "instance_key": self.instance_key,
            "pid": os.getpid(),
            "cwd": str(self.checkout),
            "session_id": session_id,
            "session_name": "planner",
            "updated_at": "2026-11-30T10:00:00Z",
            "native": {},
        }
        (inst_dir / f"{pane_id}.json").write_text(json.dumps(record), encoding="utf-8")

    def run_spawner(self, *args, text=None, env=None):
        result = subprocess.run(
            [NODE, str(SPAWNER), *map(str, args)],
            cwd=self.work,
            env=self.env if env is None else env,
            input=text if text is None or isinstance(text, bytes) else text.encode("utf-8"),
            capture_output=True,
            timeout=20,
        )
        result.stdout = result.stdout.decode("utf-8")
        result.stderr = result.stderr.decode("utf-8")
        return result

    def calls(self):
        if not self.capture_path.exists():
            return []
        return [json.loads(line) for line in self.capture_path.read_text(encoding="utf-8").splitlines()]

    def eval_spawner(self, code: str):
        full = f"import * as sp from {json.dumps(SPAWNER.as_uri())};\n{code}\n"
        res = subprocess.run(
            [NODE, "--input-type=module", "-e", full],
            cwd=self.work,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        return json.loads(res.stdout)

    def test_happy_path_registry_recovery_title_poll_callback_and_task_file(self):
        # Planner resolves from pane registry even with WEZTERM_* stripped from env!
        self.register_planner("2", "planner-sess-2")
        task_file = self.work / "T1-TASK.md"
        task_file.write_text("# Task 1\nDo work\n", encoding="utf-8")
        result_file = self.work / "T1-RESULT.md"

        env = self.env.copy()
        env["CLAUDE_CODE_SESSION_ID"] = "planner-sess-2"
        res = self.run_spawner(
            "--cwd", str(self.checkout),
            "--title", "T1 perf-opt",
            "--name", "exec-t1",
            "--task-file", str(task_file),
            "--reply-to-self",
            "--result-file", str(result_file),
            env=env,
        )
        self.assertEqual(0, res.returncode, f"stdout={res.stdout!r} stderr={res.stderr!r}")
        self.assertEqual("", res.stderr)
        self.assertNotIn(PRIVATE_SCREEN_SECRET, res.stdout)
        data = json.loads(res.stdout)
        self.assertEqual("started", data["status"])
        self.assertEqual("7", data["pane_id"])
        self.assertEqual("4", data["tab_id"])
        self.assertEqual("0", data["window_id"])
        self.assertEqual("claude", data["harness"])
        self.assertEqual("T1 perf-opt", data["title"])
        self.assertEqual(data["delivery"], "submitted")
        self.assertEqual(data["callback"], "armed")
        self.assertIsInstance(data["startup_ms"], int)

        calls = self.calls()
        subs = [c["argv"][2] for c in calls]
        self.assertIn("spawn", subs)
        self.assertIn("set-tab-title", subs)
        self.assertIn("send-text", subs)
        self.assertNotIn("kill-pane", subs)

        spawn_call = next(c for c in calls if c["argv"][2] == "spawn")
        self.assertEqual(self.socket, spawn_call["socket"])
        self.assertIn("--pane-id", spawn_call["argv"])
        self.assertEqual("2", spawn_call["argv"][spawn_call["argv"].index("--pane-id") + 1])
        self.assertEqual(str(self.checkout), spawn_call["argv"][spawn_call["argv"].index("--cwd") + 1])

        launch = spawn_call["argv"][spawn_call["argv"].index("--") + 1:]
        if os.name == "nt":
            self.assertIn("& 'claude' '--dangerously-skip-permissions'", launch[-1])
        else:
            self.assertEqual(["claude", "--dangerously-skip-permissions", "--effort", "max", "-n", "exec-t1"], launch[4:])
        self.assertNotIn("--settings", " ".join(launch))

        title_call = next(c for c in calls if c["argv"][2] == "set-tab-title")
        self.assertEqual(["cli", "--no-auto-start", "set-tab-title", "--pane-id", "7", "T1 perf-opt"], title_call["argv"])

        send_calls = [c for c in calls if c["argv"][2] == "send-text"]
        self.assertEqual(2, len(send_calls))
        self.assertIn(str(task_file), send_calls[0]["stdin"])
        self.assertIn(str(result_file), send_calls[0]["stdin"])
        self.assertIn("pane 2", send_calls[0]["stdin"])
        self.assertEqual("\r", send_calls[1]["stdin"])

        # Verify pane-keyed one-shot callback contract
        cb_path = self.panes_dir / "_callbacks" / f"pane__{self.instance_key}__7.json"
        self.assertTrue(cb_path.is_file())
        cb = json.loads(cb_path.read_text(encoding="utf-8"))
        self.assertEqual(1, cb["version"])
        self.assertEqual({"pane": "2", "socket": self.socket, "session": "", "name": ""}, cb["target"])
        self.assertEqual("exec-t1 (pane 7)", cb["sender_label"])
        self.assertEqual(str(result_file), cb["result_file"])
        self.assertFalse(cb["fallback_terminal"])
        self.assertEqual(str(EXECUTOR_DIR.resolve()), cb["skills_dir"])
        self.assertIsInstance(cb["armed_at"], int)
        if os.name != "nt":
            self.assertEqual(0o600, cb_path.stat().st_mode & 0o777)

    def test_happy_path_agy_harness_inline_task_and_quiet_output(self):
        self.write_state(screens=[READY_AGY_SCREEN])
        res = self.run_spawner(
            "--cwd", str(self.checkout),
            "--title", "Agy Worker",
            "--harness", "agy",
            "--planner-pane", "2",
            "--planner-socket", self.socket,
            "--task", "Check repository health and report.",
            "--reply-to-pane", "2",
            "--quiet",
        )
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertEqual("", res.stderr)
        line = res.stdout.strip()
        self.assertTrue(line.startswith("ok pane=7 tab=4 window=0 harness=agy delivery=submitted callback=armed startup_ms="), line)

        send_calls = [c for c in self.calls() if c["argv"][2] == "send-text"]
        self.assertEqual("Check repository health and report.", send_calls[0]["stdin"])

    def test_agy_launch_waits_for_a_stable_editor_not_the_banner(self):
        self.write_state(screens=[
            "Antigravity CLI 1.6.4\n", READY_AGY_SCREEN,
            "Antigravity CLI 1.6.4\nConnecting…\n",
            "Antigravity CLI 1.6.4\n> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)\nagy v1.6.4\n",
        ])
        cp = self.run_spawner("--cwd", self.checkout, "--title", "Cold", "--harness", "agy",
                              "--planner-pane", "2", "--planner-socket", self.socket, "--task", "Check once")
        self.assertEqual(0, cp.returncode, cp.stderr)
        calls = [c["argv"][2] for c in self.calls()]
        self.assertGreaterEqual(calls[:calls.index("send-text")].count("get-text"), 5)
        self.assertEqual(calls.count("send-text"), 2)

    def test_agy_status_redraw_is_not_submission_evidence(self):
        self.write_state(screens=[READY_AGY_SCREEN], only_redraw=True)
        cp = self.run_spawner("--cwd", self.checkout, "--title", "Cold", "--harness", "agy",
                              "--planner-pane", "2", "--planner-socket", self.socket, "--task", "Check once")
        self.assertEqual(2, cp.returncode, cp.stderr)
        report = json.loads(cp.stderr)
        self.assertEqual("unconfirmed", report["delivery"])
        self.assertEqual("armed", report["callback"])
        self.assertEqual(sum(c["argv"][2] == "send-text" for c in self.calls()), 2)

    def test_agy_banner_followed_by_dialog_never_receives_a_paste(self):
        self.write_state(screens=["Antigravity CLI 1.6.4\n"] * 3 + ["Do you trust the files in this folder?\n"])
        cp = self.run_spawner("--cwd", self.checkout, "--title", "Cold", "--harness", "agy",
                              "--planner-pane", "2", "--planner-socket", self.socket, "--task", "Never paste")
        self.assertEqual(json.loads(cp.stderr)["status"], "prompt_blocked")
        self.assertFalse(any(c["argv"][2] == "send-text" for c in self.calls()))

    def test_desktop_reply_uses_thread_not_anchor_pane(self):
        env = dict(self.env, CODEX_THREAD_ID="desktop-fixture", CODEX_HOME=str(self.work))
        cp = self.run_spawner("--cwd", self.checkout, "--title", "Desktop",
                              "--planner-socket", self.socket, "--task", "Verify", env=env)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        cb = self.panes_dir / "_callbacks" / f"pane__{self.instance_key}__7.json"
        target = json.loads(cb.read_text())["target"]
        self.assertEqual(target["codex_thread"], "desktop-fixture")
        self.assertEqual(target["pane"], "")
        self.assertEqual(json.loads(cp.stdout)["callback"], "armed")

    def test_desktop_does_not_guess_window(self):
        self.write_state(panes=[{"window_id": 0, "pane_id": 2}, {"window_id": 1, "pane_id": 8}])
        cp = self.run_spawner("--cwd", self.checkout, "--title", "Desktop", "--planner-socket", self.socket,
                               "--task", "Must not run", env=dict(self.env, CODEX_THREAD_ID="desktop-fixture"))
        self.assertEqual(json.loads(cp.stderr)["status"], "ambiguous_window")
        self.assertFalse(any(c["argv"][2] == "spawn" for c in self.calls()))

    def test_uncertain_delivery_does_not_retry_or_claim_failure_to_submit(self):
        self.write_state(fail_send=True)
        cp = self.run_spawner("--cwd", self.checkout, "--title", "Uncertain", "--planner-socket",
                              self.socket, "--planner-pane", "2", "--task", "Verify")
        self.assertEqual(cp.returncode, 2, cp.stderr)
        data = json.loads(cp.stderr)
        self.assertEqual((data["delivery"], data["callback"]), ("unconfirmed", "armed"))
        self.assertNotIn("delivered", data)
        self.assertEqual(len([c for c in self.calls() if c["argv"][2] == "send-text"]), 1)

    def test_installed_alone_needs_no_sibling_or_global_messaging(self):
        installed = self.work / "standalone"
        shutil.copytree(EXECUTOR_DIR, installed)
        env = dict(self.env, HOME=str(self.work), USERPROFILE=str(self.work))
        cp = subprocess.run([NODE, str(installed / "scripts/spawn-executor.mjs"), "--cwd", str(self.checkout),
                             "--title", "Standalone", "--planner-socket", self.socket, "--planner-pane", "2",
                             "--task", "Verify", "--no-reply"], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout)["callback"], "none")

    def test_misplaced_window_auto_kills_pane(self):
        self.write_state(spawn_window_id=99)
        res = self.run_spawner(
            "--cwd", str(self.checkout),
            "--title", "T2 misplaced",
            "--planner-pane", "2",
            "--planner-socket", self.socket,
            "--task", "Must not be sent",
        )
        self.assertEqual(1, res.returncode)
        self.assertEqual("", res.stdout)
        data = json.loads(res.stderr)
        self.assertEqual("misplaced", data["status"])
        self.assertEqual("0", data["expected_window_id"])
        self.assertEqual("99", data["actual_window_id"])

        calls = self.calls()
        kill_calls = [c for c in calls if c["argv"][2] == "kill-pane"]
        self.assertEqual(1, len(kill_calls))
        self.assertEqual(["cli", "--no-auto-start", "kill-pane", "--pane-id", "7"], kill_calls[0]["argv"])
        self.assertFalse(any(c["argv"][2] in ("set-tab-title", "send-text") for c in calls))

    def test_transcript_saving_off_auto_kills_pane(self):
        self.write_state(screens=[
            "Claude Code\n❯ \n  Transcript saving is off · bypass permissions on\n",
        ])
        res = self.run_spawner(
            "--cwd", str(self.checkout),
            "--title", "T3 bad-env",
            "--planner-pane", "2",
            "--planner-socket", self.socket,
            "--reply-to-self",
            "--task", "Must not be sent",
        )
        self.assertEqual(1, res.returncode)
        data = json.loads(res.stderr)
        self.assertEqual("transcript_saving_off", data["status"])
        calls = self.calls()
        self.assertTrue(any(c["argv"] == ["cli", "--no-auto-start", "kill-pane", "--pane-id", "7"] for c in calls))
        self.assertFalse(any(c["argv"][2] == "send-text" for c in calls))
        self.assertFalse((self.panes_dir / "_callbacks" / f"pane__{self.instance_key}__7.json").exists())

    def test_prompt_blocked_leaves_pane_open_with_concise_hint(self):
        self.write_state(screens=[
            f"unprinted {PRIVATE_SCREEN_SECRET}\nQuick safety check\nDo you trust the files in this folder?\n1. Yes, proceed\n2. No, exit\n",
        ])
        res = self.run_spawner(
            "--cwd", str(self.checkout),
            "--title", "T4 dialog",
            "--planner-pane", "2",
            "--planner-socket", self.socket,
            "--task", "Wait for trust",
        )
        self.assertEqual(1, res.returncode)
        self.assertEqual("", res.stdout)
        self.assertNotIn(PRIVATE_SCREEN_SECRET, res.stderr)
        data = json.loads(res.stderr)
        self.assertEqual("prompt_blocked", data["status"])
        self.assertEqual("7", data["pane_id"])
        self.assertIn("Quick safety check", data["hint"])
        calls = self.calls()
        self.assertFalse(any(c["argv"][2] == "kill-pane" for c in calls), "prompt_blocked must leave pane open")
        self.assertFalse(any(c["argv"][2] == "send-text" for c in calls))

    def test_startup_timeout_leaves_pane_open_without_sending(self):
        self.write_state(screens=["Loading...\n"])
        res = self.run_spawner(
            "--cwd", str(self.checkout),
            "--title", "T5 slow",
            "--planner-pane", "2",
            "--planner-socket", self.socket,
            "--ready-timeout-ms", "80",
            "--task", "Too slow",
        )
        self.assertEqual(1, res.returncode)
        data = json.loads(res.stderr)
        self.assertEqual("startup_timeout", data["status"])
        self.assertEqual("7", data["pane_id"])
        self.assertFalse(any(c["argv"][2] == "send-text" for c in self.calls()))

    def test_clean_env_argv_unix_and_windows_quoting(self):
        res = self.eval_spawner(r"""
        const unixDeepseek = sp.buildCleanLaunchArgv({
          harness: "claude",
          profile: "deepseek",
          permissionMode: "yolo",
          name: "exec t1's",
          platform: "linux",
          homeDir: "/home/my user",
        });
        const unixNarrow = sp.buildCleanLaunchArgv({
          harness: "claude",
          profile: "default",
          effort: "high",
          model: "claude-opus-4",
          permissionMode: "default",
          keepShell: true,
          platform: "darwin",
          homeDir: "/Users/alice",
        });
        const winClaude = sp.buildCleanLaunchArgv({
          harness: "claude",
          profile: "C:\\Users\\O'Brien Space\\.claude\\custom.json",
          permissionMode: "yolo",
          name: "O’Brien's executor",
          keepShell: true,
          platform: "win32",
          homeDir: "C:\\Users\\O'Brien Space",
        });
        const winAgy = sp.buildCleanLaunchArgv({
          harness: "agy",
          platform: "win32",
          homeDir: "C:\\Users\\sean",
        });
        console.log(JSON.stringify({ unixDeepseek, unixNarrow, winClaude, winAgy }));
        """)

        u = res["unixDeepseek"]
        self.assertEqual(["sh", "-c"], u[:2])
        self.assertEqual("spawn-executor", u[3])
        self.assertEqual(
            ["claude", "--settings", "/home/my user/.claude/deepseek.json", "--dangerously-skip-permissions", "--effort", "max", "-n", "exec t1's"],
            u[4:],
        )

        un = res["unixNarrow"]
        self.assertIn('exec "${SHELL:-sh}"', un[2])
        self.assertNotIn("--settings", un[4:])
        self.assertNotIn("--dangerously-skip-permissions", un[4:])
        self.assertEqual(
            ["claude", "--permission-mode", "default", "--effort", "high", "--model", "claude-opus-4"],
            un[4:],
        )

        wc = res["winClaude"]
        self.assertEqual(["pwsh", "-NoProfile", "-NoExit", "-Command"], wc[:4])
        ps_cmd = wc[4]
        self.assertIn("Remove-Item Env:NO_COLOR", ps_cmd)
        self.assertIn("CLAUDECODE|CLAUDE_PID|CLAUDE_CODE_|ANTIGRAVITY_", ps_cmd)
        self.assertIn(r"'C:\Users\O''Brien Space\.claude\custom.json'", ps_cmd)
        self.assertIn("'O’’Brien''s executor'", ps_cmd)

        wa = res["winAgy"]
        self.assertEqual(["pwsh", "-NoProfile", "-Command"], wa[:3])
        self.assertIn("& 'agy.exe' '--dangerously-skip-permissions'", wa[3])

        # Verify agy permission modes map cleanly to agy CLI flags
        agy_modes = self.eval_spawner("""
        console.log(JSON.stringify({
          yolo: sp.buildCleanLaunchArgv({ harness: "agy", permissionMode: "yolo", platform: "linux" }),
          acceptEdits: sp.buildCleanLaunchArgv({ harness: "agy", permissionMode: "acceptEdits", platform: "linux" }),
          plan: sp.buildCleanLaunchArgv({ harness: "agy", permissionMode: "plan", platform: "linux" }),
          defaultMode: sp.buildCleanLaunchArgv({ harness: "agy", permissionMode: "default", platform: "linux" }),
        }));
        """)
        self.assertEqual(["agy", "--dangerously-skip-permissions"], agy_modes["yolo"][4:])
        self.assertEqual(["agy", "--mode", "accept-edits"], agy_modes["acceptEdits"][4:])
        self.assertEqual(["agy", "--mode", "plan"], agy_modes["plan"][4:])
        self.assertEqual(["agy"], agy_modes["defaultMode"][4:])

    def test_manager_command_and_arguments_reach_the_executor(self):
        self.write_state(screens=[READY_CLAUDE_SCREEN])
        # Stand in for a profile manager and observe exactly what the pane would run.
        session_vars = (
            "NO_COLOR", "CLAUDECODE", "CLAUDE_PID", "CLAUDE_CODE_CHILD_SESSION", "ANTIGRAVITY_CSRF_TOKEN",
            "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CODEX_TOOL_CALL_ID", "CODEX_APP_TOOLS_PIPE_PATH",
            "CODEX_MCP_PARENT_PID", "CODEX_MCP_PARENT_BINDING", "CODEX_TASK_WORKSPACE_VERIFYING_IDENTITY",
        )
        probe = self.work / "profile manager.py"
        probe.write_text(
            "import json, os, sys\n"
            f"inherited = [name for name in {session_vars!r} if name in os.environ]\n"
            "print(json.dumps([sys.argv[1:], inherited, os.getenv('CLAUDE_CONFIG_DIR'), os.getenv('CODEX_HOME')]))\n",
            encoding="utf-8",
        )
        prefix = ["run", "O’Brien's work & $HOME", "", "--", "claude", "--help"]
        env = self.env.copy()
        env.update(dict.fromkeys(session_vars, "inherited"))
        env["CLAUDE_BIN"] = "unused-env-wrapper"
        env["CLAUDE_CONFIG_DIR"] = str(self.work / "config dir")
        env["CODEX_HOME"] = str(self.work / "codex config")
        res = self.run_spawner(
            "--cwd", self.checkout, "--title", "Work account",
            "--planner-pane", "2", "--planner-socket", self.socket,
            "--permission-mode", "plan", "--model", "my-model",
            "--", sys.executable, probe, *prefix, env=env,
        )
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertEqual("claude", json.loads(res.stdout)["harness"])
        spawn = next(c["argv"] for c in self.calls() if c["argv"][2] == "spawn")
        run = subprocess.run(
            spawn[spawn.index("--") + 1:],
            env=env, capture_output=True, text=True, check=True, timeout=15,
        )
        args, inherited, config_dir, codex_home = json.loads(run.stdout)
        self.assertEqual(env["CODEX_HOME"], codex_home)
        self.assertEqual(prefix + ["--permission-mode", "plan", "--effort", "max", "--model", "my-model"], args)
        self.assertEqual([], inherited)
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], config_dir)

    def test_per_harness_binary_fallback_and_explicit_wrapper(self):
        result = self.eval_spawner("""
        const env = {CLAUDE_BIN: "/custom dir/claude", AGY_BIN: "agy-work"};
        const blankEnv = {CLAUDE_BIN: "   ", AGY_BIN: "  "};
        const targets = ["claude", "agy"].flatMap(harness =>
          [null, ["my-wrapper"]].map(commandArgv =>
            sp.buildCleanLaunchArgv({harness, env, commandArgv, platform: "linux"}).slice(4)
          )
        );
        const blankFallback = ["claude", "agy"].map(harness =>
          sp.buildCleanLaunchArgv({harness, env: blankEnv, platform: "linux"}).slice(4)
        );
        const invalidErrors = [[], [""], ["  "], [123]].map(commandArgv => {
          try {
            sp.buildCleanLaunchArgv({commandArgv, platform: "linux"});
            return null;
          } catch (err) {
            return err.message;
          }
        });
        console.log(JSON.stringify({targets, blankFallback, invalidErrors}));
        """)
        claude_flags = ["--dangerously-skip-permissions", "--effort", "max"]
        agy_flags = ["--dangerously-skip-permissions"]
        self.assertEqual([
            ["/custom dir/claude", *claude_flags], ["my-wrapper", *claude_flags],
            ["agy-work", *agy_flags], ["my-wrapper", *agy_flags],
        ], result["targets"])
        self.assertEqual([
            ["claude", *claude_flags],
            ["agy", *agy_flags],
        ], result["blankFallback"])
        self.assertEqual(["Expected an executor program after --"] * 4, result["invalidErrors"])

    def test_validation_rejects_bad_args_and_cmd_wrappers_before_spawn(self):
        # Missing required flags
        self.assertEqual(1, self.run_spawner("--title", "no-cwd").returncode)
        self.assertEqual(1, self.run_spawner("--cwd", str(self.checkout)).returncode)
        for suffix in (["--"], ["--", ""], ["--", "  ", "arg"]):
            with self.subTest(suffix=suffix):
                res = self.run_spawner(
                    "--cwd", self.checkout, "--title", "Missing command",
                    "--planner-pane", "2", "--planner-socket", self.socket, *suffix,
                )
                self.assertEqual(1, res.returncode, res.stdout)
        # Missing task file
        self.assertEqual(
            1,
            self.run_spawner(
                "--cwd", str(self.checkout), "--title", "bad-task-file",
                "--task-file", str(self.work / "absent.md"),
                "--planner-pane", "2", "--planner-socket", self.socket,
            ).returncode,
        )
        # Reject .cmd wrapper
        env = self.env.copy()
        env["WEZTERM_BIN"] = str(self.work / "wezterm.cmd")
        self.assertEqual(
            1,
            self.run_spawner(
                "--cwd", str(self.checkout), "--title", "cmd-bin",
                "--planner-pane", "2", "--planner-socket", self.socket,
                env=env,
            ).returncode,
        )
        self.assertEqual([], self.calls())


if __name__ == "__main__":
    unittest.main()
