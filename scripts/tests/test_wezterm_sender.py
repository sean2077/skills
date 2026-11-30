#!/usr/bin/env python3
"""Offline tests for the guarded WezTerm terminal fallback sender."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENDER = ROOT / "skills/agent-messaging/scripts/send-wezterm.mjs"
NODE = shutil.which("node")
if NODE is None:
    raise RuntimeError("Node.js is required to test the bundled WezTerm sender")

TEXT = '\ufeff任务消息 "quotes" \\ backslash `backtick` $literal\r\nsecond line\n'
SCREEN_SECRET_MARKER = "PRIVATE-SCREEN-CONTENT-NEVER-DUMP"

READY_SCREEN = (
    f"Previous output line containing {SCREEN_SECRET_MARKER}\n"
    "────────────────────────────────────────\n"
    "❯ \n"
    "────────────────────────────────────────\n"
    "  ⏵⏵ bypass permissions on (shift+tab to cycle)   ? for shortcuts\n"
)

BUSY_SCREEN = (
    f"Working on {SCREEN_SECRET_MARKER}\n"
    "✶ Reading files… (esc to interrupt · 4s)\n"
    "────────────────────────────────────────\n"
    "❯ \n"
)

MOCK_WEZTERM = r"""
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";

const args = process.argv.slice(2);
const statePath = process.env.FIXTURE_WEZ_STATE;
const capturePath = process.env.FIXTURE_WEZ_CAPTURE;
const stdinBuf = readFileSync(0);
const stdinText = stdinBuf.toString("utf8");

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
  process.stderr.write("unexpected subcommand");
  process.exit(2);
}

const sub = args[2];
if (sub === "list") {
  if (state.fail_list) {
    process.stderr.write("cannot connect to mux");
    process.exit(1);
  }
  process.stdout.write(JSON.stringify(state.panes || []));
  process.exit(0);
}

if (sub === "get-text") {
  state.get_count = (state.get_count || 0) + 1;
  writeFileSync(statePath, JSON.stringify(state));
  if (state.get_count === 1 && state.fail_before_get) {
    process.exit(1);
  }
  if (state.get_count >= 2 && state.fail_after_get) {
    process.exit(1);
  }
  process.stdout.write(state.current_screen ?? state.screen ?? "");
  process.exit(0);
}

if (sub === "send-text") {
  const noPaste = args.includes("--no-paste");
  if (!noPaste) {
    if (state.fail_paste) {
      process.stderr.write("paste failed");
      process.exit(1);
    }
    state.pasted = stdinText;
    writeFileSync(statePath, JSON.stringify(state));
    process.exit(0);
  }
  if (state.fail_enter) {
    process.stderr.write("enter failed");
    process.exit(1);
  }
  if (state.after_mode === "unchanged") {
    // Keep screen unchanged intentionally.
  } else if (state.screen_after !== undefined) {
    state.current_screen = state.screen_after;
  } else {
    state.current_screen = (state.current_screen ?? state.screen ?? "") + "\n❯ submitted\n✶ Pondering… (esc to interrupt)\n";
  }
  writeFileSync(statePath, JSON.stringify(state));
  process.exit(0);
}

process.exit(1);
"""

MOCK_PS = r"""
import { appendFileSync } from "node:fs";
if (process.env.FIXTURE_PS_CAPTURE) {
  appendFileSync(process.env.FIXTURE_PS_CAPTURE, JSON.stringify(process.argv.slice(2)) + "\n");
}
if (process.env.FIXTURE_PS_FAIL === "1") {
  process.exit(1);
}
process.stdout.write(process.env.FIXTURE_PS_OUTPUT || "");
"""


class WeztermSenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wezterm-msg-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.panes_dir = self.work / "panes"
        self.panes_dir.mkdir()
        self.state_path = self.work / "wez-state.json"
        self.capture_path = self.work / "wez-calls.jsonl"
        self.ps_capture = self.work / "ps-calls.jsonl"
        self.mock_wez = self.work / "mock-wezterm.mjs"
        self.mock_ps = self.work / "mock-ps.mjs"
        self.mock_wez.write_text(MOCK_WEZTERM, encoding="utf-8")
        self.mock_ps.write_text(MOCK_PS, encoding="utf-8")

        self.socket = (
            r"C:\Users\sean\.local\share\wezterm\gui-sock-42"
            if os.name == "nt"
            else "/run/user/1000/wezterm/gui-sock-42"
        )
        self.instance_key = "gui-sock-42"

        self.env = os.environ.copy()
        for key in list(self.env):
            if key.startswith((
                "WEZTERM_", "CLAUDE_CODE_", "ANTIGRAVITY_", "TARGET_",
                "FIXTURE_", "AGENT_PANES_",
            )):
                del self.env[key]
        for key in ("MESSAGE", "PS_BIN", "AGY_BIN"):
            self.env.pop(key, None)

        self.env.update({
            "AGENT_PANES_DIR": str(self.panes_dir),
            "WEZTERM_BIN": str(self.mock_wez),
            "PS_BIN": str(self.mock_ps),
            "WEZTERM_SUBMIT_DELAY_MS": "0",
            "FIXTURE_WEZ_STATE": str(self.state_path),
            "FIXTURE_WEZ_CAPTURE": str(self.capture_path),
            "FIXTURE_PS_CAPTURE": str(self.ps_capture),
        })
        self.write_wez_state()

    def write_wez_state(self, **overrides):
        state = {
            "panes": [
                {
                    "pane_id": 12,
                    "tab_id": 2,
                    "window_id": 0,
                    "title": "T1 exec-worker",
                    "tty_name": "/dev/pts/9" if os.name != "nt" else None,
                }
            ],
            "screen": READY_SCREEN,
        }
        state.update(overrides)
        self.state_path.write_text(json.dumps(state), encoding="utf-8")

    def register_pane(self, pane_id="12", harness="claude", pid=None, instance_key=None, **extra):
        ik = instance_key or self.instance_key
        inst_dir = self.panes_dir / ik
        inst_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "version": 1,
            "harness": harness,
            "pane_id": str(pane_id),
            "wezterm_socket": self.socket,
            "instance_key": ik,
            "pid": os.getpid() if pid is None else pid,
            "cwd": str(self.work),
            "session_id": f"sess-{pane_id}",
            "session_name": f"exec-{pane_id}",
            "transcript_path": None,
            "updated_at": "2026-11-30T10:00:00Z",
            "native": {
                "messaging_socket": "/tmp/fake.sock",
                "messaging_token": "secret-cc-token-never-echo",
                "ls_address": "127.0.0.1:41111",
                "csrf_token": "secret-csrf-token-never-echo",
                "conversation_id": f"conv-{pane_id}",
            },
        }
        record.update(extra)
        path = inst_dir / f"{pane_id}.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return path

    def run_sender(self, *args, text=None, env=None):
        result = subprocess.run(
            [NODE, str(SENDER), *map(str, args)],
            cwd=self.work,
            env=self.env if env is None else env,
            input=text if text is None or isinstance(text, bytes) else text.encode("utf-8"),
            capture_output=True,
            timeout=15,
        )
        result.stdout = result.stdout.decode("utf-8")
        result.stderr = result.stderr.decode("utf-8")
        return result

    def calls(self):
        if not self.capture_path.exists():
            return []
        return [json.loads(line) for line in self.capture_path.read_text(encoding="utf-8").splitlines()]

    def assert_json_result(self, result, expected_status, expected_code):
        self.assertEqual(expected_code, result.returncode, f"stdout={result.stdout!r} stderr={result.stderr!r}")
        out = result.stdout if expected_code == 0 else result.stderr
        other = result.stderr if expected_code == 0 else result.stdout
        self.assertEqual("", other)
        data = json.loads(out)
        self.assertEqual(expected_status, data["status"])
        for forbidden in (
            SCREEN_SECRET_MARKER,
            "secret-cc-token-never-echo",
            "secret-csrf-token-never-echo",
            TEXT,
        ):
            self.assertNotIn(forbidden, out)
        return data

    def test_help_needs_no_socket(self):
        res = self.run_sender("--help")
        self.assertEqual(0, res.returncode)
        self.assertEqual("", res.stderr)
        self.assertIn("Usage:", res.stdout)
        self.assertEqual([], self.calls())

    def test_requires_explicit_socket_and_refuses_self_pane(self):
        self.register_pane("12", "claude")
        # Missing socket -> not_sent
        res = self.run_sender("--pane", "12", "--check")
        self.assert_json_result(res, "not_sent", 1)
        self.assertEqual([], self.calls())

        # Same pane from env WEZTERM_PANE + WEZTERM_UNIX_SOCKET
        env = self.env.copy()
        env["WEZTERM_UNIX_SOCKET"] = self.socket
        env["WEZTERM_PANE"] = "12"
        res_self_env = self.run_sender("--pane", "12", "--check", env=env)
        self.assert_json_result(res_self_env, "not_sent", 1)
        self.assertEqual([], self.calls())

        # Same pane recovered from registry via CLAUDE_CODE_SESSION_ID (even with WEZTERM_PANE stripped)
        env2 = self.env.copy()
        env2["CLAUDE_CODE_SESSION_ID"] = "sess-12"
        res_self_reg = self.run_sender("--pane", "12", "--socket", self.socket, "--check", env=env2)
        self.assert_json_result(res_self_reg, "not_sent", 1)
        self.assertEqual([], self.calls())

    def test_rejects_shell_wrappers_and_invalid_inputs_before_launching(self):
        self.register_pane("12", "claude")
        for suffix in (".cmd", ".BAT"):
            env = self.env.copy()
            env["WEZTERM_BIN"] = str(self.work / ("wezterm" + suffix))
            res = self.run_sender("--pane", "12", "--socket", self.socket, "--check", env=env)
            self.assert_json_result(res, "not_sent", 1)

        # Invalid UTF-8, NUL, empty, missing, non-numeric pane, invalid --expect
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket, "-", text=b"bad \xff bytes"),
            "not_sent", 1,
        )
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket, "-", text=b"a\x00b"),
            "not_sent", 1,
        )
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket, "-", text=""),
            "not_sent", 1,
        )
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket),
            "not_sent", 1,
        )
        self.assert_json_result(
            self.run_sender("--pane", "abc", "--socket", self.socket, "--check"),
            "not_sent", 1,
        )
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket, "--expect", "vim", "--check"),
            "not_sent", 1,
        )
        self.assertEqual([], self.calls())

    def test_not_found_when_pane_missing_from_wezterm_list(self):
        self.register_pane("99", "claude")
        res = self.run_sender("--pane", "99", "--socket", self.socket, "--check")
        data = self.assert_json_result(res, "not_found", 1)
        self.assertEqual("99", data["pane_id"])

    def test_tier1_registry_check_and_submit_delivery_sequence(self):
        self.register_pane("12", "claude")
        chk = self.run_sender("--pane", "12", "--socket", self.socket, "--expect", "claude", "--check")
        chk_data = self.assert_json_result(chk, "ready", 0)
        self.assertEqual("12", chk_data["pane_id"])
        self.assertEqual("claude", chk_data["harness"])
        self.assertEqual("T1 exec-worker", chk_data["title"])

        self.capture_path.unlink(missing_ok=True)
        self.write_wez_state()
        sent = self.run_sender("--pane", "12", "--socket", self.socket, "--expect", "claude", "-", text=TEXT)
        sent_data = self.assert_json_result(sent, "submitted", 0)
        self.assertEqual("claude", sent_data["harness"])

        calls = self.calls()
        self.assertEqual(
            [
                ["cli", "--no-auto-start", "list", "--format", "json"],
                ["cli", "--no-auto-start", "get-text", "--pane-id", "12"],
                ["cli", "--no-auto-start", "send-text", "--pane-id", "12"],
                ["cli", "--no-auto-start", "send-text", "--no-paste", "--pane-id", "12"],
                ["cli", "--no-auto-start", "get-text", "--pane-id", "12"],
            ],
            [c["argv"] for c in calls],
        )
        for call in calls:
            self.assertEqual(self.socket, call["socket"])
        self.assertEqual(TEXT, calls[2]["stdin"])
        self.assertEqual("\r", calls[3]["stdin"])
        self.assertFalse(self.ps_capture.exists(), "Tier 1 should not need ps")

    def test_tier1_rejects_expect_mismatch_and_bare_shell_prompts(self):
        self.register_pane("12", "agy")
        res_mismatch = self.run_sender(
            "--pane", "12", "--socket", self.socket, "--expect", "claude", "--check"
        )
        self.assert_json_result(res_mismatch, "refused_unverified_process", 1)

        shell_screens = [
            "Resume this session later\nsean@u26:~/repo$ \n",
            "old output\nPS C:\\Users\\sean> \n",
            "old output\nC:\\Users\\sean>\n",
            "old output\nzsh% \n",
            "old output\n[sean@box workspace]# \n",
            "old output\n~/workspace (main) %\n",
        ]
        for screen in shell_screens:
            with self.subTest(screen=screen.splitlines()[-1]):
                self.capture_path.unlink(missing_ok=True)
                self.write_wez_state(screen=screen)
                res = self.run_sender(
                    "--pane", "12", "--socket", self.socket, "-", text="hello"
                )
                self.assert_json_result(res, "refused_shell_active", 1)
                self.assertFalse(any(c["argv"][2] == "send-text" for c in self.calls()))

    @unittest.skipIf(os.name == "nt", "POSIX ps Tier 2 is Unix-only; Windows fails closed")
    def test_tier2_unix_ps_allows_harness_and_rejects_shells_and_unknown(self):
        # Foreground claude allowed
        env = self.env.copy()
        env["FIXTURE_PS_OUTPUT"] = "Ss   zsh\nSl+  claude\n"
        res_ok = self.run_sender("--pane", "12", "--socket", self.socket, "--check", env=env)
        data = self.assert_json_result(res_ok, "ready", 0)
        self.assertEqual("claude", data["harness"])
        ps_calls = [json.loads(line) for line in self.ps_capture.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([["-t", "pts/9", "-o", "stat=,comm="]], ps_calls)

        # Suspended claude (background) + foreground zsh -> refused_shell_active
        env["FIXTURE_PS_OUTPUT"] = "T    claude\nSs+  zsh\n"
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket, "-", text="hi", env=env),
            "refused_shell_active", 1,
        )

        # Foreground bash / pwsh -> refused_shell_active
        for shell_comm in ("-bash", "fish", "pwsh"):
            env["FIXTURE_PS_OUTPUT"] = f"Ss+  {shell_comm}\n"
            self.assert_json_result(
                self.run_sender("--pane", "12", "--socket", self.socket, "--check", env=env),
                "refused_shell_active", 1,
            )

        # Foreground vim or empty ps -> refused_unverified_process
        env["FIXTURE_PS_OUTPUT"] = "S+   vim\n"
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket, "--check", env=env),
            "refused_unverified_process", 1,
        )

        # Harness mismatch against --expect
        env["FIXTURE_PS_OUTPUT"] = "Sl+  claude\n"
        self.assert_json_result(
            self.run_sender("--pane", "12", "--socket", self.socket, "--expect", "agy", "--check", env=env),
            "refused_unverified_process", 1,
        )

    def test_windows_and_missing_tty_fail_closed_without_registry(self):
        # CLI with null tty_name fails closed on every OS
        self.write_wez_state(panes=[{"pane_id": 12, "title": "win-pane", "tty_name": None}])
        res = self.run_sender("--pane", "12", "--socket", self.socket, "--check")
        self.assert_json_result(res, "refused_unverified_process", 1)

        # Direct ESM check: explicit platform="win32" ALWAYS fails closed without registry,
        # even if a ttyName is supplied, and never invokes psRunner.
        probe_script = f"""
        import {{ verifyForegroundProcess }} from {json.dumps(SENDER.as_uri())};
        let psCalled = false;
        const winRes = await verifyForegroundProcess({{
          paneId: "12",
          socket: "C:\\\\wezterm\\\\gui-sock-1",
          ttyName: "/dev/pts/9",
          env: {{ AGENT_PANES_DIR: {json.dumps(str(self.panes_dir))} }},
          platform: "win32",
          psRunner: async () => {{ psCalled = true; return {{ code: 0, stdout: "Sl+ claude\\n" }}; }},
        }});
        const macRes = await verifyForegroundProcess({{
          paneId: "12",
          socket: "/tmp/gui-sock-1",
          ttyName: "/dev/ttys003",
          env: {{ AGENT_PANES_DIR: {json.dumps(str(self.panes_dir))} }},
          platform: "darwin",
          psRunner: async tty => ({{ code: 0, stdout: tty === "ttys003" ? "S+ /usr/local/bin/agy\\n" : "" }}),
        }});
        console.log(JSON.stringify({{ psCalled, winRes, macRes }}));
        """
        out = subprocess.run(
            [NODE, "--input-type=module", "-e", probe_script],
            capture_output=True, text=True, check=True, timeout=10,
        )
        parsed = json.loads(out.stdout)
        self.assertFalse(parsed["psCalled"])
        self.assertFalse(parsed["winRes"]["ok"])
        self.assertEqual("refused_unverified_process", parsed["winRes"]["status"])
        self.assertTrue(parsed["macRes"]["ok"])
        self.assertEqual("agy", parsed["macRes"]["harness"])

    def test_prompt_blocked_dialogs_refuse_delivery(self):
        self.register_pane("12", "claude")
        dialogs = [
            "Quick safety check\nDo you trust the files in this folder?\n1. Yes, proceed\n2. No, exit\n",
            "Bash command\nDo you want to proceed?\n1. Yes\n2. Yes, allow during this session\n3. No\n",
            "WARNING: Bypass Permissions mode\n2. Yes, I accept\n",
            "Continue operation? [y/N]\n",
        ]
        for dialog in dialogs:
            with self.subTest(line=dialog.splitlines()[0]):
                self.capture_path.unlink(missing_ok=True)
                self.write_wez_state(screen=dialog)
                chk = self.run_sender("--pane", "12", "--socket", self.socket, "--check")
                self.assert_json_result(chk, "prompt_blocked", 1)
                send = self.run_sender("--pane", "12", "--socket", self.socket, "-", text="hello")
                self.assert_json_result(send, "prompt_blocked", 1)
                self.assertFalse(any(c["argv"][2] == "send-text" for c in self.calls()))

    def test_busy_screen_check_and_allow_busy(self):
        self.register_pane("12", "claude")
        self.write_wez_state(screen=BUSY_SCREEN)
        chk = self.run_sender("--pane", "12", "--socket", self.socket, "--check")
        self.assert_json_result(chk, "busy", 0)

        blocked = self.run_sender("--pane", "12", "--socket", self.socket, "-", text="hello")
        data = self.assert_json_result(blocked, "not_sent", 1)
        self.assertEqual("busy", data["reason"])

        allowed = self.run_sender("--pane", "12", "--socket", self.socket, "--allow-busy", "-", text="hello")
        self.assert_json_result(allowed, "submitted", 0)

    def test_unconfirmed_delivery_modes_never_auto_retry(self):
        self.register_pane("12", "claude")
        scenarios = [
            ("unchanged", {"after_mode": "unchanged"}, 2),
            ("fail_enter", {"fail_enter": True}, 2),
            ("fail_paste", {"fail_paste": True}, 1),
            ("dialog_after", {"screen_after": "Do you want to proceed?\n1. Yes\n2. No\n"}, 2),
            ("shell_after", {"screen_after": "sean@u26:~/repo$ \n"}, 2),
            ("fail_after_get", {"fail_after_get": True}, 2),
        ]
        for name, state_overrides, expected_send_calls in scenarios:
            with self.subTest(scenario=name):
                self.capture_path.unlink(missing_ok=True)
                self.write_wez_state(**state_overrides)
                res = self.run_sender("--pane", "12", "--socket", self.socket, "-", text="hello")
                self.assert_json_result(res, "unconfirmed", 2)
                send_calls = [c for c in self.calls() if c["argv"][2] == "send-text"]
                self.assertEqual(expected_send_calls, len(send_calls))


if __name__ == "__main__":
    unittest.main()
