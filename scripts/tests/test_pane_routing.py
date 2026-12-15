#!/usr/bin/env python3
"""Offline tests for pane-registry.mjs and send-pane.mjs."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "skills/agent-messaging/scripts/pane-registry.mjs"
ROUTER = ROOT / "skills/agent-messaging/scripts/send-pane.mjs"
NODE = shutil.which("node")
if NODE is None:
    raise RuntimeError("Node.js is required to test pane registry and router")

CC_TOKEN = "secret-cc-inbox-token-never-echo"
AGY_CSRF = "secret-agy-csrf-token-never-echo"
TEXT = '\ufeff跨会话消息 "quotes" \\ backslash\nline 2\n'

CLAUDE_RECEIVER = r"""
import net from "node:net";
import { writeFileSync } from "node:fs";
const [address, capture] = process.argv.slice(1);
const server = net.createServer(connection => {
  const chunks = [];
  connection.on("data", chunk => chunks.push(chunk));
  connection.on("end", () => {
    writeFileSync(capture, Buffer.concat(chunks));
    server.close();
  });
});
server.on("error", error => {
  console.error(error.code);
  process.exit(1);
});
server.listen(address, () => console.log("ready"));
setTimeout(() => process.exit(2), 15000).unref();
"""

MOCK_AGY_SCRIPT = r"""
import json
import os
import sys

with open(os.environ["FIXTURE_AGY_CAPTURE"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "argv": sys.argv[1:],
        "address": os.environ.get("ANTIGRAVITY_LS_ADDRESS"),
        "token": os.environ.get("ANTIGRAVITY_CSRF_TOKEN"),
    }) + "\n")

mode = os.environ.get("FIXTURE_AGY_MODE", "success")
if mode == "failure":
    print(os.environ.get("ANTIGRAVITY_CSRF_TOKEN", ""), file=sys.stderr)
    raise SystemExit(7)
"""

MOCK_WEZTERM = r"""
import { appendFileSync, readFileSync, writeFileSync } from "node:fs";
const args = process.argv.slice(2);
const statePath = process.env.FIXTURE_WEZ_STATE;
const capturePath = process.env.FIXTURE_WEZ_CAPTURE;
const stdinText = readFileSync(0).toString("utf8");
appendFileSync(capturePath, JSON.stringify({
  argv: args,
  socket: process.env.WEZTERM_UNIX_SOCKET ?? null,
  stdin: stdinText,
}) + "\n");
const state = JSON.parse(readFileSync(statePath, "utf8"));
const sub = args[1] === "--no-auto-start" ? args[2] : args[1];
if (sub === "list") {
  process.stdout.write(JSON.stringify(state.panes || []));
  process.exit(0);
}
if (sub === "get-text") {
  process.stdout.write(state.current_screen ?? state.screen ?? "❯ \n  bypass permissions on\n");
  process.exit(0);
}
if (sub === "send-text") {
  if (args.includes("--no-paste")) {
    state.current_screen = (state.current_screen ?? state.screen ?? "") + "\n❯ submitted\n";
    writeFileSync(statePath, JSON.stringify(state));
  }
  process.exit(0);
}
process.exit(1);
"""


def get_dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait(timeout=10)
    return proc.pid


class PaneRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pane-reg-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.panes_dir = self.work / "panes"
        self.panes_dir.mkdir()

    def eval_registry(self, code: str, env: dict | None = None):
        full = f"import * as reg from {json.dumps(REGISTRY.as_uri())};\n{code}\n"
        result = subprocess.run(
            [NODE, "--input-type=module", "-e", full],
            cwd=self.work,
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        return json.loads(result.stdout)

    def write_record(self, subdir: str, filename: str, record: dict):
        d = self.panes_dir / subdir
        d.mkdir(parents=True, exist_ok=True)
        (d / filename).write_text(json.dumps(record), encoding="utf-8")

    def test_registry_root_cross_platform(self):
        res = self.eval_registry(r"""
        console.log(JSON.stringify({
          override: reg.registryRoot({ AGENT_PANES_DIR: "/custom/dir" }, "win32", "C:\\Users\\a"),
          win_local: reg.registryRoot({ LOCALAPPDATA: "C:\\Users\\a\\AppData\\Local" }, "win32", "C:\\Users\\a"),
          win_fallback: reg.registryRoot({}, "win32", "C:\\Users\\a"),
          darwin: reg.registryRoot({ XDG_RUNTIME_DIR: "/ignored" }, "darwin", "/Users/a"),
          linux_xdg: reg.registryRoot({ XDG_RUNTIME_DIR: "/run/user/1000" }, "linux", "/home/a"),
          linux_fallback: reg.registryRoot({}, "linux", "/home/a"),
        }));
        """)
        self.assertEqual("/custom/dir", res["override"])
        self.assertEqual(r"C:\Users\a\AppData\Local\agent-panes", res["win_local"])
        self.assertEqual(r"C:\Users\a\AppData\Local\agent-panes", res["win_fallback"])
        self.assertEqual("/Users/a/Library/Caches/agent-panes", res["darwin"])
        self.assertEqual("/run/user/1000/agent-panes", res["linux_xdg"])
        self.assertEqual("/home/a/.local/state/agent-panes", res["linux_fallback"])

    def test_instance_key_from_socket_edge_cases(self):
        res = self.eval_registry(r"""
        console.log(JSON.stringify({
          unix: reg.instanceKeyFromSocket("/run/user/1000/wezterm/gui-sock-123", "linux"),
          trailing: reg.instanceKeyFromSocket("/run/user/1000/wezterm/gui-sock-123/", "linux"),
          win_case: reg.instanceKeyFromSocket("C:\\Users\\Sean\\WezTerm\\GUI-Sock-99", "win32"),
          linux_case: reg.instanceKeyFromSocket("/tmp/GUI-Sock-99", "linux"),
          win_pipe: reg.instanceKeyFromSocket("\\\\.\\pipe\\WezTerm-GUI-99", "win32"),
          chars: reg.instanceKeyFromSocket("/tmp/sock with:chars@1", "linux"),
          dot: reg.instanceKeyFromSocket("/tmp/.", "linux"),
          dotdot: reg.instanceKeyFromSocket("/tmp/..", "linux"),
          empty: reg.instanceKeyFromSocket("", "linux"),
          slashes: reg.instanceKeyFromSocket("///", "linux"),
          nil: reg.instanceKeyFromSocket(null, "linux"),
        }));
        """)
        self.assertEqual("gui-sock-123", res["unix"])
        self.assertEqual("gui-sock-123", res["trailing"])
        self.assertEqual("gui-sock-99", res["win_case"])
        self.assertEqual("GUI-Sock-99", res["linux_case"])
        self.assertEqual("wezterm-gui-99", res["win_pipe"])
        self.assertEqual("sock_with_chars_1", res["chars"])
        for bad in ("dot", "dotdot", "empty", "slashes", "nil"):
            self.assertEqual("_nosock", res[bad], bad)

    def test_is_pid_alive_live_dead_and_invalid(self):
        dead_pid = get_dead_pid()
        res = self.eval_registry(f"""
        console.log(JSON.stringify({{
          live: reg.isPidAlive({os.getpid()}),
          dead: reg.isPidAlive({dead_pid}),
          zero: reg.isPidAlive(0),
          neg: reg.isPidAlive(-1),
          str_bad: reg.isPidAlive("abc"),
          nil: reg.isPidAlive(null),
        }}));
        """)
        self.assertTrue(res["live"])
        self.assertFalse(res["dead"])
        self.assertFalse(res["zero"])
        self.assertFalse(res["neg"])
        self.assertFalse(res["str_bad"])
        self.assertFalse(res["nil"])

    def test_list_self_recovery_and_target_resolution(self):
        dead_pid = get_dead_pid()
        live_pid = os.getpid()
        sock_a = "/run/user/1000/wezterm/gui-sock-a"
        sock_b = "/run/user/1000/wezterm/gui-sock-b"

        self.write_record("gui-sock-a", "10.json", {
            "version": 1, "harness": "claude", "pane_id": "10",
            "wezterm_socket": sock_a, "instance_key": "gui-sock-a",
            "pid": live_pid, "cwd": "/repo", "session_id": "cc-self",
            "session_name": "planner", "updated_at": "2026-11-30T10:00:00Z",
            "native": {"messaging_socket": "/tmp/self.sock", "messaging_token": CC_TOKEN},
        })
        self.write_record("gui-sock-a", "11.json", {
            "version": 1, "harness": "agy", "pane_id": "11",
            "wezterm_socket": sock_a, "instance_key": "gui-sock-a",
            "pid": live_pid, "cwd": "/repo", "session_id": "agy-conv-11",
            "session_name": "shared-name", "updated_at": "2026-11-30T10:01:00Z",
            "native": {"ls_address": "127.0.0.1:40001", "csrf_token": AGY_CSRF, "conversation_id": "agy-conv-11"},
        })
        self.write_record("gui-sock-b", "11.json", {
            "version": 1, "harness": "claude", "pane_id": "11",
            "wezterm_socket": sock_b, "instance_key": "gui-sock-b",
            "pid": live_pid, "cwd": "/repo", "session_id": "cc-other",
            "session_name": "shared-name", "updated_at": "2026-11-30T10:02:00Z",
            "native": {"messaging_socket": "/tmp/other.sock", "messaging_token": CC_TOKEN},
        })
        self.write_record("gui-sock-a", "99.json", {
            "version": 1, "harness": "claude", "pane_id": "99",
            "wezterm_socket": sock_a, "instance_key": "gui-sock-a",
            "pid": dead_pid, "cwd": "/repo", "session_id": "dead-sess",
            "session_name": "dead-worker", "updated_at": "2026-11-30T09:00:00Z",
            "native": {},
        })
        self.write_record("_nosock", "headless.json", {
            "version": 1, "harness": "agy", "pane_id": None,
            "wezterm_socket": None, "instance_key": "_nosock",
            "pid": live_pid, "cwd": "/repo", "session_id": "nosock-agy",
            "session_name": "headless-agy", "updated_at": "2026-11-30T10:03:00Z",
            "native": {"ls_address": "127.0.0.1:40002", "csrf_token": AGY_CSRF, "conversation_id": "nosock-agy"},
        })
        # Corrupt file and temp file must be ignored cleanly
        (self.panes_dir / "gui-sock-a" / "broken.json").write_text("{not json", encoding="utf-8")
        (self.panes_dir / "gui-sock-a" / "12.json.tmp").write_text("{}", encoding="utf-8")

        res = self.eval_registry(f"""
        const rootDir = {json.dumps(str(self.panes_dir))};
        const live = reg.listRegisteredPanes({{ rootDir }});
        const selfCC = reg.resolveSelfPane({{ CLAUDE_CODE_SESSION_ID: "cc-self" }}, {{ rootDir }});
        const selfAgy = reg.resolveSelfPane({{ ANTIGRAVITY_CONVERSATION_ID: "agy-conv-11" }}, {{ rootDir }});
        const ambigName = reg.resolvePaneTarget({{ name: "shared-name", env: {{}}, rootDir }});
        const ambigPane = reg.resolvePaneTarget({{ pane: "11", env: {{}}, rootDir }});
        const scopedPane = reg.resolvePaneTarget({{ pane: "11", socket: {json.dumps(sock_a)}, env: {{}}, rootDir }});
        const selfReject = reg.resolvePaneTarget({{ name: "planner", env: {{ CLAUDE_CODE_SESSION_ID: "cc-self" }}, rootDir }});
        const nosockTarget = reg.resolvePaneTarget({{ name: "headless-agy", env: {{}}, rootDir }});
        const deadTarget = reg.resolvePaneTarget({{ name: "dead-worker", env: {{}}, rootDir }});
        console.log(JSON.stringify({{
          liveCount: live.length,
          selfCC, selfAgy, ambigName, ambigPane,
          scopedSession: scopedPane.ok ? scopedPane.record.session_id : null,
          selfReject,
          nosockSession: nosockTarget.ok ? nosockTarget.record.session_id : null,
          deadTarget,
        }}));
        """)
        self.assertEqual(4, res["liveCount"])
        self.assertEqual("10", res["selfCC"]["pane_id"])
        self.assertEqual(sock_a, res["selfCC"]["wezterm_socket"])
        self.assertEqual("registry", res["selfCC"]["source"])
        self.assertEqual("11", res["selfAgy"]["pane_id"])
        self.assertEqual(sock_a, res["selfAgy"]["wezterm_socket"])
        self.assertFalse(res["ambigName"]["ok"])
        self.assertEqual("ambiguous", res["ambigName"]["reason"])
        self.assertNotIn(CC_TOKEN, json.dumps(res["ambigName"]))
        self.assertNotIn(AGY_CSRF, json.dumps(res["ambigName"]))
        self.assertFalse(res["ambigPane"]["ok"])
        self.assertEqual("ambiguous", res["ambigPane"]["reason"])
        self.assertEqual("agy-conv-11", res["scopedSession"])
        self.assertFalse(res["selfReject"]["ok"])
        self.assertEqual("self_target", res["selfReject"]["reason"])
        self.assertEqual("nosock-agy", res["nosockSession"])
        self.assertFalse(res["deadTarget"]["ok"])
        self.assertEqual("not_found", res["deadTarget"]["reason"])

        # CLI self recovery and list output contain zero secrets
        cli_env = os.environ.copy()
        for k in list(cli_env):
            if k.startswith(("WEZTERM_", "CLAUDE_CODE_", "ANTIGRAVITY_")):
                del cli_env[k]
        cli_env["AGENT_PANES_DIR"] = str(self.panes_dir)
        cli_env["CLAUDE_CODE_SESSION_ID"] = "cc-self"
        cli_self = subprocess.run(
            [NODE, str(REGISTRY), "self"], env=cli_env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(0, cli_self.returncode, cli_self.stderr)
        self.assertEqual("10", json.loads(cli_self.stdout)["pane_id"])
        self.assertNotIn(CC_TOKEN, cli_self.stdout)

    def test_callback_dir_and_arm_agent_callback_contract(self):
        res = self.eval_registry(f"""
        const rootDir = {json.dumps(str(self.panes_dir))};
        const dirs = {{
          override: reg.callbackDir({{ env: {{ AGENT_PANES_DIR: "/custom/dir" }}, platform: "linux" }}),
          win: reg.callbackDir({{ env: {{ LOCALAPPDATA: "C:\\\\Users\\\\a\\\\AppData\\\\Local" }}, platform: "win32", homeDir: "C:\\\\Users\\\\a" }}),
          darwin: reg.callbackDir({{ env: {{}}, platform: "darwin", homeDir: "/Users/a" }}),
          linux: reg.callbackDir({{ env: {{ XDG_RUNTIME_DIR: "/run/user/1000" }}, platform: "linux", homeDir: "/home/a" }}),
        }};
        const paneCb = reg.armAgentCallback({{
          instanceKey: "gui-sock-main",
          paneId: "7",
          target: {{ pane: "2", socket: "/run/user/1000/wezterm/gui-sock-main", session: "", name: "" }},
          senderLabel: "exec-t1 (pane 7)",
          resultFile: "/abs/path/to/RESULT.md",
          fallbackTerminal: false,
          skillsDir: "/abs/path/to/skills/agent-messaging",
          armedAt: 1796033000000,
          rootDir,
        }});
        const sessCb = reg.armAgentCallback({{
          sessionId: "sess/with:chars-9",
          target: {{ pane: "2", socket: "/run/user/1000/wezterm/gui-sock-main" }},
          senderLabel: "worker-9",
          rootDir,
        }});
        const listed = reg.listRegisteredPanes({{ rootDir }});
        console.log(JSON.stringify({{ dirs, paneCb, sessCb, listedCount: listed.length }}));
        """)
        self.assertEqual("/custom/dir/_callbacks", res["dirs"]["override"])
        self.assertEqual(r"C:\Users\a\AppData\Local\agent-panes\_callbacks", res["dirs"]["win"])
        self.assertEqual("/Users/a/Library/Caches/agent-panes/_callbacks", res["dirs"]["darwin"])
        self.assertEqual("/run/user/1000/agent-panes/_callbacks", res["dirs"]["linux"])
        self.assertEqual(0, res["listedCount"], "_callbacks dir must not appear as registered panes")

        pane_path = Path(res["paneCb"]["path"])
        self.assertEqual("pane__gui-sock-main__7.json", pane_path.name)
        self.assertEqual("_callbacks", pane_path.parent.name)
        pane_data = json.loads(pane_path.read_text(encoding="utf-8"))
        self.assertEqual({
            "version": 1,
            "target": {
                "pane": "2",
                "socket": "/run/user/1000/wezterm/gui-sock-main",
                "session": "",
                "name": "",
            },
            "sender_label": "exec-t1 (pane 7)",
            "result_file": "/abs/path/to/RESULT.md",
            "fallback_terminal": False,
            "skills_dir": "/abs/path/to/skills/agent-messaging",
            "armed_at": 1796033000000,
        }, pane_data)

        sess_path = Path(res["sessCb"]["path"])
        self.assertEqual("session__sess_with_chars-9.json", sess_path.name)
        if os.name != "nt":
            self.assertEqual(0o600, pane_path.stat().st_mode & 0o777)
            self.assertEqual(0o600, sess_path.stat().st_mode & 0o777)

    def test_extract_last_assistant_text_claude_agy_and_progressive_tail(self):
        fake_home = self.work / "home"
        # 1. Claude Code JSONL with thinking, tool_use, sidechain, and grouped text blocks
        cc_proj = fake_home / ".claude" / "projects" / "my-proj"
        cc_proj.mkdir(parents=True)
        cc_file = cc_proj / "cc-sess-1.jsonl"
        cc_lines = [
            json.dumps({"type": "user", "message": {"role": "user", "content": "Run checks"}}),
            json.dumps({"type": "assistant", "isSidechain": False, "message": {"id": "m1", "role": "assistant", "content": [{"type": "thinking", "thinking": "secret thought"}]}}),
            json.dumps({"type": "assistant", "isSidechain": False, "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "Part 1: tests passed."}]}}),
            json.dumps({"type": "assistant", "isSidechain": False, "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "Part 2: ready for review."}]}}),
            json.dumps({"type": "assistant", "isSidechain": True, "message": {"id": "m-side", "role": "assistant", "content": [{"type": "text", "text": "Sidechain must be ignored"}]}}),
            json.dumps({"type": "assistant", "isSidechain": False, "message": {"id": "m2", "role": "assistant", "content": [{"type": "thinking", "thinking": "next thought"}, {"type": "tool_use", "name": "Bash"}]}}),
        ]
        cc_file.write_text("\n".join(cc_lines) + "\n", encoding="utf-8")

        # 2. Antigravity transcript_full.jsonl (preferred) + fallback transcript.jsonl
        agy_logs_1 = fake_home / ".gemini" / "antigravity-cli" / "brain" / "agy-conv-1" / ".system_generated" / "logs"
        agy_logs_1.mkdir(parents=True)
        (agy_logs_1 / "transcript_full.jsonl").write_text("\n".join([
            json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "content": "Do work"}),
            json.dumps({"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "thinking": "hidden plan", "content": "Full agy final answer.", "tool_calls": []}),
            json.dumps({"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "thinking": "only thinking", "tool_calls": [{"name": "run"}]}),
            json.dumps({"step_index": 3, "source": "MODEL", "type": "GENERIC", "content": "Created At: tool stdout must be skipped"}),
        ]) + "\n", encoding="utf-8")
        (agy_logs_1 / "transcript.jsonl").write_text(
            json.dumps({"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Compact fallback"}) + "\n",
            encoding="utf-8",
        )

        agy_logs_2 = fake_home / ".gemini" / "antigravity-cli" / "brain" / "agy-conv-2" / ".system_generated" / "logs"
        agy_logs_2.mkdir(parents=True)
        (agy_logs_2 / "transcript.jsonl").write_text(
            json.dumps({"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "content": "Fallback transcript.jsonl answer"}) + "\n",
            encoding="utf-8",
        )

        # 3. Large >90 KiB JSONL where assistant text is buried >70 KiB back behind tool outputs
        big_file = self.work / "big-cc.jsonl"
        big_lines = [
            json.dumps({"type": "assistant", "message": {"id": "m-old", "role": "assistant", "content": [{"type": "text", "text": "Buried assistant report behind large tool output"}]}}),
        ]
        for idx in range(10):
            big_lines.append(json.dumps({"type": "user", "message": {"role": "user", "content": f"tool-{idx}-" + ("z" * 8000)}}))
        big_file.write_text("\n".join(big_lines) + "\n", encoding="utf-8")

        res = self.eval_registry(f"""
        const homeDir = {json.dumps(str(fake_home))};
        const rootDir = {json.dumps(str(self.panes_dir))};
        console.log(JSON.stringify({{
          cc: reg.extractLastAssistantText({{ env: {{ CLAUDE_CODE_SESSION_ID: "cc-sess-1" }}, homeDir, rootDir }}),
          agyFull: reg.extractLastAssistantText({{ env: {{ ANTIGRAVITY_CONVERSATION_ID: "agy-conv-1" }}, homeDir, rootDir }}),
          agyFallback: reg.extractLastAssistantText({{ env: {{ ANTIGRAVITY_CONVERSATION_ID: "agy-conv-2" }}, homeDir, rootDir }}),
          bigTail: reg.extractLastAssistantText({{ transcriptPath: {json.dumps(str(big_file))}, homeDir, rootDir }}),
          missing: reg.extractLastAssistantText({{ transcriptPath: {json.dumps(str(self.work / "absent.jsonl"))}, homeDir, rootDir }}),
        }}));
        """)
        self.assertEqual("Part 1: tests passed.\nPart 2: ready for review.", res["cc"])
        self.assertEqual("Full agy final answer.", res["agyFull"])
        self.assertEqual("Fallback transcript.jsonl answer", res["agyFallback"])
        self.assertEqual("Buried assistant report behind large tool output", res["bigTail"])
        self.assertIsNone(res["missing"])


class SendPaneRouterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="send-pane-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.panes_dir = self.work / "panes"
        self.panes_dir.mkdir()
        self.agy_capture = self.work / "agy-calls.jsonl"
        (self.work / "agentapi").write_text(MOCK_AGY_SCRIPT, encoding="utf-8")
        self.wez_state = self.work / "wez-state.json"
        self.wez_capture = self.work / "wez-calls.jsonl"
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
                "WEZTERM_", "CLAUDE_CODE_", "ANTIGRAVITY_", "TARGET_",
                "FIXTURE_", "AGENT_PANES_",
            )):
                del self.env[key]
        for key in ("MESSAGE", "AGY_BIN", "PS_BIN"):
            self.env.pop(key, None)

        self.env.update({
            "AGENT_PANES_DIR": str(self.panes_dir),
            "AGY_BIN": sys.executable,
            "WEZTERM_BIN": str(self.mock_wez),
            "WEZTERM_SUBMIT_DELAY_MS": "0",
            "FIXTURE_AGY_CAPTURE": str(self.agy_capture),
            "FIXTURE_WEZ_STATE": str(self.wez_state),
            "FIXTURE_WEZ_CAPTURE": str(self.wez_capture),
            "PYTHONUTF8": "1",
        })
        self.wez_state.write_text(json.dumps({
            "panes": [
                {"pane_id": 20, "title": "cc-exec", "tty_name": "/dev/pts/20" if os.name != "nt" else None},
                {"pane_id": 21, "title": "agy-peer", "tty_name": "/dev/pts/21" if os.name != "nt" else None},
                {"pane_id": 22, "title": "codex-peer", "tty_name": "/dev/pts/22" if os.name != "nt" else None},
            ],
            "screen": "❯ \n  bypass permissions on\n",
        }), encoding="utf-8")

    def register(self, pane_id, harness, *, pid=None, session_id=None, session_name=None, native=None):
        inst_dir = self.panes_dir / self.instance_key
        inst_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "version": 1,
            "harness": harness,
            "pane_id": str(pane_id),
            "wezterm_socket": self.socket,
            "instance_key": self.instance_key,
            "pid": os.getpid() if pid is None else pid,
            "cwd": str(self.work),
            "session_id": session_id or f"sess-{pane_id}",
            "session_name": session_name or f"name-{pane_id}",
            "updated_at": "2026-11-30T10:00:00Z",
            "native": native if native is not None else {},
        }
        (inst_dir / f"{pane_id}.json").write_text(json.dumps(record), encoding="utf-8")

    def run_router(self, *args, text=None, env=None):
        res = subprocess.run(
            [NODE, str(ROUTER), *map(str, args)],
            cwd=self.work,
            env=self.env if env is None else env,
            input=text if text is None or isinstance(text, bytes) else text.encode("utf-8"),
            capture_output=True,
            timeout=20,
        )
        res.stdout = res.stdout.decode("utf-8")
        res.stderr = res.stderr.decode("utf-8")
        return res

    def wez_calls(self):
        if not self.wez_capture.exists():
            return []
        return [json.loads(line) for line in self.wez_capture.read_text(encoding="utf-8").splitlines()]

    def agy_calls(self):
        if not self.agy_capture.exists():
            return []
        return [json.loads(line) for line in self.agy_capture.read_text(encoding="utf-8").splitlines()]

    def assert_no_secrets(self, result):
        combined = result.stdout + result.stderr
        for secret in (CC_TOKEN, AGY_CSRF):
            self.assertNotIn(secret, combined)

    @contextmanager
    def claude_receiver(self):
        address = (
            r"\\.\pipe\pane-cc-" + uuid.uuid4().hex
            if os.name == "nt"
            else str(self.work / f"cc-{uuid.uuid4().hex[:8]}.sock")
        )
        capture = self.work / f"wire-{uuid.uuid4().hex[:8]}.bin"
        proc = subprocess.Popen(
            [NODE, "--input-type=module", "-e", CLAUDE_RECEIVER, address, str(capture)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            self.assertEqual("ready\n", proc.stdout.readline())
            yield address, proc, capture
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=5)

    def start_agy_http(self, run_state="RUN_STATE_IDLE"):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                requests.append({"path": self.path, "body": body})
                data = json.dumps({
                    "id": body.get("conversationId"),
                    "annotations": {"title": "Agy Peer"},
                    "state": {"runState": run_state, "summary": "Ready"},
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(3)))
        host, port = server.server_address
        return f"{host}:{port}", requests

    def test_list_and_peers_hide_tokens_and_filter_dead(self):
        dead_pid = get_dead_pid()
        self.register("20", "claude", session_name="exec-cc", native={
            "messaging_socket": "/tmp/cc.sock",
            "messaging_token": CC_TOKEN,
        })
        self.register("21", "agy", session_name="peer-agy", native={
            "ls_address": "127.0.0.1:41000",
            "csrf_token": AGY_CSRF,
            "conversation_id": "conv-21",
        })
        self.register("22", "codex", session_name="peer-codex", native={})
        self.register("23", "claude", pid=dead_pid, session_name="dead-cc", native={
            "messaging_socket": "/tmp/dead.sock",
            "messaging_token": CC_TOKEN,
        })

        for flag in ("--list", "--peers"):
            res = self.run_router(flag)
            self.assertEqual(0, res.returncode, res.stderr)
            self.assertEqual("", res.stderr)
            self.assert_no_secrets(res)
            items = json.loads(res.stdout)
            self.assertEqual(3, len(items))
            by_name = {item["session_name"]: item for item in items}
            self.assertTrue(by_name["exec-cc"]["native_ready"])
            self.assertTrue(by_name["peer-agy"]["native_ready"])
            self.assertFalse(by_name["peer-codex"]["native_ready"])
            for item in items:
                self.assertNotIn("native", item)

    def test_route_claude_native_and_check(self):
        with self.claude_receiver() as (cc_sock, proc, capture):
            self.register("20", "claude", session_id="cc-20", session_name="exec-cc", native={
                "messaging_socket": cc_sock,
                "messaging_token": CC_TOKEN,
            })

            chk = self.run_router("--name", "exec-cc", "--check")
            self.assertEqual(0, chk.returncode, chk.stderr)
            self.assert_no_secrets(chk)
            chk_data = json.loads(chk.stdout)
            self.assertEqual("ready", chk_data["status"])
            self.assertEqual("claude", chk_data["route"])
            self.assertTrue(chk_data["native_ready"])

            sent = self.run_router("--name", "exec-cc", "-", text=TEXT)
            self.assertEqual(0, sent.returncode, sent.stderr)
            self.assert_no_secrets(sent)
            data = json.loads(sent.stdout)
            self.assertEqual("submitted", data["status"])
            self.assertEqual("claude", data["route"])
            self.assertEqual([], self.wez_calls())

            proc.communicate(timeout=10)
            frames = [json.loads(line) for line in capture.read_bytes().splitlines()]
            self.assertEqual([
                {"type": "auth", "token": CC_TOKEN},
                {"type": "user", "message": {"role": "user", "content": TEXT}},
            ], frames)

    def test_route_agy_native_check_send_require_idle_and_large_advisory(self):
        addr, reqs = self.start_agy_http("RUN_STATE_RUNNING")
        self.register("21", "agy", session_id="conv-21", session_name="peer-agy", native={
            "ls_address": addr,
            "csrf_token": AGY_CSRF,
            "conversation_id": "conv-21",
        })

        chk = self.run_router("--session", "conv-21", "--check")
        self.assertEqual(0, chk.returncode, chk.stderr)
        self.assert_no_secrets(chk)
        chk_data = json.loads(chk.stdout)
        self.assertEqual("running", chk_data["status"])
        self.assertEqual("RUN_STATE_RUNNING", chk_data["runState"])
        self.assertEqual("agy", chk_data["route"])
        self.assertEqual(1, len(reqs))

        # Ordinary send skips GetConversation HTTP RTT (fast 1-hop) and has no advisory for <= 2048 bytes
        reqs.clear()
        sent = self.run_router("--pane", "21", "--socket", self.socket, "-", text=TEXT)
        self.assertEqual(0, sent.returncode, sent.stderr)
        self.assert_no_secrets(sent)
        sent_data = json.loads(sent.stdout)
        self.assertEqual("submitted", sent_data["status"])
        self.assertEqual("agy", sent_data["route"])
        self.assertNotIn("runState", sent_data)
        self.assertNotIn("advisory", sent_data)
        self.assertEqual([], reqs, "Ordinary send-pane to agy must not incur GetConversation HTTP RTT")
        self.assertEqual([], self.wez_calls())

        # --require-idle refuses busy agy target and never falls back to WezTerm even with --fallback-terminal
        busy = self.run_router(
            "--name", "peer-agy", "--require-idle", "--fallback-terminal", "-", text="wait",
        )
        self.assertEqual(1, busy.returncode)
        busy_data = json.loads(busy.stderr)
        self.assertEqual("busy", busy_data["status"])
        self.assertEqual("RUN_STATE_RUNNING", busy_data["runState"])
        self.assertEqual(1, len(reqs))
        self.assertEqual([], self.wez_calls())

        # Large message (> 2048 bytes): includes advisory unless --inline-large is passed
        large_msg = "x" * 2500
        sent_large = self.run_router("--name", "peer-agy", "-", text=large_msg)
        self.assertEqual(0, sent_large.returncode, sent_large.stderr)
        self.assertIn("advisory", json.loads(sent_large.stdout))

        sent_inline = self.run_router("--name", "peer-agy", "--inline-large", "-", text=large_msg)
        self.assertEqual(0, sent_inline.returncode, sent_inline.stderr)
        self.assertNotIn("advisory", json.loads(sent_inline.stdout))

    def test_self_target_refused_even_with_fallback_terminal(self):
        self.register("20", "claude", session_id="cc-self", session_name="self-pane", native={})
        env = self.env.copy()
        env["CLAUDE_CODE_SESSION_ID"] = "cc-self"
        res = self.run_router("--name", "self-pane", "--fallback-terminal", "-", text="hi", env=env)
        self.assertEqual(1, res.returncode)
        data = json.loads(res.stderr)
        self.assertEqual("not_sent", data["status"])
        self.assertEqual("self_target", data["reason"])
        self.assertEqual([], self.wez_calls())

    def test_fallback_terminal_behavior_and_large_advisory(self):
        # Missing native credentials without --fallback-terminal -> not_sent
        self.register("20", "claude", session_name="no-creds", native={})
        res_no = self.run_router("--name", "no-creds", "-", text="hello")
        self.assertEqual(1, res_no.returncode)
        self.assertEqual("not_sent", json.loads(res_no.stderr)["status"])
        self.assertEqual([], self.wez_calls())

        # With --fallback-terminal -> routes via send-wezterm.mjs
        large_text = "b" * 2200
        res_fb = self.run_router("--name", "no-creds", "--fallback-terminal", "-", text=large_text)
        self.assertEqual(0, res_fb.returncode, res_fb.stderr)
        self.assert_no_secrets(res_fb)
        fb_data = json.loads(res_fb.stdout)
        self.assertEqual("submitted", fb_data["status"])
        self.assertEqual("wezterm", fb_data["route"])
        self.assertEqual("claude", fb_data["fallback_from"])
        self.assertIn("advisory", fb_data)
        self.assertTrue(len(self.wez_calls()) >= 4)

        # Native agy pre-submission not_sent (missing AGY_BIN) + --fallback-terminal -> falls back
        self.wez_capture.unlink(missing_ok=True)
        self.wez_state.write_text(json.dumps({
            "panes": [{"pane_id": 21, "title": "agy-peer", "tty_name": None}],
            "screen": "❯ \n  ready\n",
        }), encoding="utf-8")
        self.register("21", "agy", session_id="conv-21", session_name="agy-missing-bin", native={
            "ls_address": "127.0.0.1:43219",
            "csrf_token": AGY_CSRF,
            "conversation_id": "conv-21",
        })
        env = self.env.copy()
        env["AGY_BIN"] = str(self.work / "absent-agy-bin")
        res_agy_fb = self.run_router(
            "--name", "agy-missing-bin", "--fallback-terminal", "-", text="hello", env=env
        )
        self.assertEqual(0, res_agy_fb.returncode, res_agy_fb.stderr)
        self.assert_no_secrets(res_agy_fb)
        agy_fb_data = json.loads(res_agy_fb.stdout)
        self.assertEqual("submitted", agy_fb_data["status"])
        self.assertEqual("wezterm", agy_fb_data["route"])
        self.assertEqual("agy", agy_fb_data["fallback_from"])

    def test_never_falls_back_after_unconfirmed(self):
        self.register("21", "agy", session_id="conv-21", session_name="agy-unconf", native={
            "ls_address": "127.0.0.1:43219",
            "csrf_token": AGY_CSRF,
            "conversation_id": "conv-21",
        })
        env = self.env.copy()
        env["FIXTURE_AGY_MODE"] = "failure"
        res = self.run_router(
            "--name", "agy-unconf", "--fallback-terminal", "-", text="do not duplicate", env=env
        )
        self.assertEqual(2, res.returncode, f"stdout={res.stdout!r} stderr={res.stderr!r}")
        self.assertEqual("", res.stdout)
        self.assert_no_secrets(res)
        data = json.loads(res.stderr)
        self.assertEqual("unconfirmed", data["status"])
        self.assertEqual("agy", data["route"])
        self.assertEqual(1, len(self.agy_calls()))
        self.assertEqual([], self.wez_calls(), "Must NEVER fall back to WezTerm after unconfirmed")

    def test_codex_registry_entry_requires_fallback_flag(self):
        self.register("22", "codex", session_name="peer-codex", native={})
        res_no = self.run_router("--name", "peer-codex", "-", text="hi")
        self.assertEqual(1, res_no.returncode)
        self.assertEqual("native_unavailable", json.loads(res_no.stderr)["reason"])

        res_yes = self.run_router("--name", "peer-codex", "--fallback-terminal", "-", text="hi")
        self.assertEqual(0, res_yes.returncode, res_yes.stderr)
        data = json.loads(res_yes.stdout)
        self.assertEqual("submitted", data["status"])
        self.assertEqual("wezterm", data["route"])

    def test_from_transcript_claude_and_agy(self):
        fake_home = self.work / "tx-home"
        cc_dir = fake_home / ".claude" / "projects" / "p1"
        cc_dir.mkdir(parents=True)
        (cc_dir / "sender-cc.jsonl").write_text("\n".join([
            json.dumps({"type": "assistant", "message": {"id": "m1", "role": "assistant", "content": [{"type": "thinking", "thinking": "private"}]}}),
            json.dumps({"type": "assistant", "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "CC latest report OK"}]}}),
        ]) + "\n", encoding="utf-8")

        agy_dir = fake_home / ".gemini" / "antigravity-cli" / "brain" / "sender-agy" / ".system_generated" / "logs"
        agy_dir.mkdir(parents=True)
        (agy_dir / "transcript_full.jsonl").write_text("\n".join([
            json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "thinking": "hidden", "content": "AGY latest summary OK"}),
            json.dumps({"source": "MODEL", "type": "GENERIC", "content": "tool stdout noise"}),
        ]) + "\n", encoding="utf-8")

        # 1. Auto-detect CC sender via CLAUDE_CODE_SESSION_ID -> deliver in-process to CC receiver
        with self.claude_receiver() as (cc_sock, proc, capture):
            self.register("20", "claude", session_id="recv-cc", session_name="exec-cc", native={
                "messaging_socket": cc_sock,
                "messaging_token": CC_TOKEN,
            })
            env = self.env.copy()
            env["HOME"] = str(fake_home)
            env["USERPROFILE"] = str(fake_home)
            env["CLAUDE_CONFIG_DIR"] = str(fake_home / ".claude")
            env["CLAUDE_CODE_SESSION_ID"] = "sender-cc"
            res = self.run_router("--name", "exec-cc", "--from-transcript", env=env)
            self.assertEqual(0, res.returncode, res.stderr)
            proc.communicate(timeout=10)
            frames = [json.loads(line) for line in capture.read_bytes().splitlines()]
            self.assertEqual("CC latest report OK", frames[-1]["message"]["content"])

        # 2. Auto-detect agy sender via ANTIGRAVITY_CONVERSATION_ID -> deliver to agy receiver
        self.register("21", "agy", session_id="recv-agy", session_name="peer-agy", native={
            "ls_address": "127.0.0.1:43219",
            "csrf_token": AGY_CSRF,
            "conversation_id": "recv-agy",
        })
        env2 = self.env.copy()
        env2["ANTIGRAVITY_CLI_DATA_DIR"] = str(fake_home / ".gemini" / "antigravity-cli")
        env2["ANTIGRAVITY_CONVERSATION_ID"] = "sender-agy"
        res2 = self.run_router("--name", "peer-agy", "--from-transcript", env=env2)
        self.assertEqual(0, res2.returncode, res2.stderr)
        calls = self.agy_calls()
        self.assertEqual("AGY latest summary OK", calls[-1]["argv"][-1])

        # 3. Missing transcript fails cleanly with not_sent
        res_missing = self.run_router(
            "--name", "peer-agy", "--from-transcript", "--transcript-path", str(self.work / "none.jsonl"),
        )
        self.assertEqual(1, res_missing.returncode)
        self.assertEqual("not_sent", json.loads(res_missing.stderr)["status"])

    def test_auto_file_pointer_and_explicit_file_pointer(self):
        spill_dir = self.work / "spills"
        self.register("21", "agy", session_id="conv-21", session_name="peer-agy", native={
            "ls_address": "127.0.0.1:43219",
            "csrf_token": AGY_CSRF,
            "conversation_id": "conv-21",
        })

        # Long message exceeds --spill-bytes 200 -> atomically spills and sends pointer + summary
        long_lines = [f"Line {i}: details about milestone {i}" for i in range(1, 20)]
        long_text = "\n".join(long_lines) + "\n"
        res_spill = self.run_router(
            "--name", "peer-agy", "--auto-file-pointer",
            "--spill-bytes", "200", "--spill-dir", str(spill_dir),
            "-", text=long_text,
        )
        self.assertEqual(0, res_spill.returncode, res_spill.stderr)
        data = json.loads(res_spill.stdout)
        self.assertIn("spilled_to", data)
        self.assertEqual(len(long_text.encode("utf-8")), data["original_bytes"])
        self.assertNotIn("advisory", data)
        spilled_path = Path(data["spilled_to"])
        self.assertTrue(spilled_path.is_file())
        self.assertEqual(long_text, spilled_path.read_text(encoding="utf-8"))
        if os.name != "nt":
            self.assertEqual(0o600, spilled_path.stat().st_mode & 0o777)

        delivered = self.agy_calls()[-1]["argv"][-1]
        self.assertIn(f"[Full message ({len(long_text.encode('utf-8'))} bytes) saved to: {spilled_path}]", delivered)
        self.assertIn("Line 1:", delivered)
        self.assertIn("Line 5:", delivered)
        self.assertNotIn("Line 6:", delivered)

        # Reusing a caller-owned spill directory must not change its permissions.
        if os.name != "nt":
            self.assertEqual(0o700, spill_dir.stat().st_mode & 0o777)
            spill_dir.chmod(0o750)
            res_existing = self.run_router(
                "--name", "peer-agy", "--auto-file-pointer",
                "--spill-bytes", "200", "--spill-dir", str(spill_dir),
                "-", text=long_text,
            )
            self.assertEqual(0, res_existing.returncode, res_existing.stderr)
            self.assertEqual(0o750, spill_dir.stat().st_mode & 0o777)
            existing_spill = Path(json.loads(res_existing.stdout)["spilled_to"])
            self.assertEqual(0o600, existing_spill.stat().st_mode & 0o777)
            self.assertEqual(long_text, existing_spill.read_text(encoding="utf-8"))

        # Short message <= 200 bytes -> stays inline, no new spill file
        before_count = len(list(spill_dir.iterdir()))
        res_short = self.run_router(
            "--name", "peer-agy", "--auto-file-pointer",
            "--spill-bytes", "200", "--spill-dir", str(spill_dir),
            "-", text="short msg",
        )
        self.assertEqual(0, res_short.returncode, res_short.stderr)
        self.assertNotIn("spilled_to", json.loads(res_short.stdout))
        self.assertEqual("short msg", self.agy_calls()[-1]["argv"][-1])
        self.assertEqual(before_count, len(list(spill_dir.iterdir())))

        # Explicit --file-pointer with --summary
        report = self.work / "REPORT.md"
        report.write_text("SECRET BODY NOT INLINED\n" * 50, encoding="utf-8")
        res_ptr = self.run_router(
            "--name", "peer-agy", "--file-pointer", str(report),
            "--summary", "All 12 checks passed",
        )
        self.assertEqual(0, res_ptr.returncode, res_ptr.stderr)
        ptr_delivered = self.agy_calls()[-1]["argv"][-1]
        self.assertIn(str(report), ptr_delivered)
        self.assertIn("Summary: All 12 checks passed", ptr_delivered)
        self.assertNotIn("SECRET BODY NOT INLINED", ptr_delivered)

        # Missing --file-pointer fails before send
        res_bad = self.run_router("--name", "peer-agy", "--file-pointer", str(self.work / "missing.md"))
        self.assertEqual(1, res_bad.returncode)
        self.assertEqual("not_sent", json.loads(res_bad.stderr)["status"])

    def test_arm_reply_to_and_quiet_output(self):
        result_file = self.work / "T1-RESULT.md"
        with self.claude_receiver() as (cc_sock, proc, _capture):
            self.register("20", "claude", session_id="exec-sess-20", session_name="exec-cc", native={
                "messaging_socket": cc_sock,
                "messaging_token": CC_TOKEN,
            })
            res = self.run_router(
                "--name", "exec-cc",
                "--arm-reply-to", "2",
                "--reply-socket", self.socket,
                "--result-file", str(result_file),
                "--quiet",
                "-", text="Please run tests",
            )
            self.assertEqual(0, res.returncode, res.stderr)
            self.assertEqual("", res.stderr)
            self.assertEqual("ok route=claude pane=20 callback=armed", res.stdout.strip())
            proc.communicate(timeout=10)

        cb_path = self.panes_dir / "_callbacks" / "session__exec-sess-20.json"
        self.assertTrue(cb_path.is_file())
        cb_data = json.loads(cb_path.read_text(encoding="utf-8"))
        self.assertEqual(1, cb_data["version"])
        self.assertEqual("2", cb_data["target"]["pane"])
        self.assertEqual(self.socket, cb_data["target"]["socket"])
        self.assertEqual("exec-cc (pane 20)", cb_data["sender_label"])
        self.assertEqual(str(result_file), cb_data["result_file"])
        self.assertFalse(cb_data["fallback_terminal"])

        # Pre-send failure cleans up callback file
        cb_path.unlink()
        self.register("25", "claude", session_id="fail-sess-25", session_name="dead-inbox", native={
            "messaging_socket": str(self.work / "no-such.sock"),
            "messaging_token": CC_TOKEN,
        })
        res_fail = self.run_router(
            "--name", "dead-inbox", "--arm-reply-to", "2", "--reply-socket", self.socket,
            "-", text="will fail",
        )
        self.assertEqual(1, res_fail.returncode)
        self.assertFalse((self.panes_dir / "_callbacks" / "session__fail-sess-25.json").exists())

        # Quiet --list and --check
        res_list = self.run_router("--list", "-q")
        self.assertEqual(0, res_list.returncode, res_list.stderr)
        self.assertIn("pane=20 harness=claude name=exec-cc", res_list.stdout)

        addr, _ = self.start_agy_http("RUN_STATE_IDLE")
        self.register("21", "agy", session_id="conv-21", session_name="peer-agy", native={
            "ls_address": addr, "csrf_token": AGY_CSRF, "conversation_id": "conv-21",
        })
        res_chk = self.run_router("--name", "peer-agy", "--check", "-q")
        self.assertEqual(0, res_chk.returncode, res_chk.stderr)
        self.assertEqual("ok route=agy status=idle pane=21", res_chk.stdout.strip())

    def test_explicit_transcript_prefers_full_sibling_and_resolve_wezterm_binary(self):
        logs_dir = self.work / "agy-explicit"
        logs_dir.mkdir(parents=True)
        compact = logs_dir / "transcript.jsonl"
        full = logs_dir / "transcript_full.jsonl"
        compact.write_text(
            json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "content": "truncated"}) + "\n",
            encoding="utf-8",
        )
        full.write_text(
            json.dumps({"source": "MODEL", "type": "DIRECT_RESPONSE", "content": "full untruncated body"}) + "\n",
            encoding="utf-8",
        )
        fake_wez_dir = self.work / "wez-bin"
        fake_wez_dir.mkdir(parents=True)
        fake_wez = fake_wez_dir / ("wezterm.exe" if os.name == "nt" else "wezterm")
        fake_wez.write_text("bin", encoding="utf-8")

        out = subprocess.run(
            [
                NODE,
                "--input-type=module",
                "-e",
                f"""
                import * as reg from {json.dumps(REGISTRY.as_uri())};
                console.log(JSON.stringify({{
                  extracted: reg.extractLastAssistantText({{ transcriptPath: {json.dumps(str(compact))} }}),
                  resolvedFromDir: reg.resolveWeztermBinary({{ WEZTERM_EXECUTABLE_DIR: {json.dumps(str(fake_wez_dir))} }}),
                  resolvedFallback: reg.resolveWeztermBinary({{}}, "darwin", "/nonexistent-home"),
                }}));
                """,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(out.stdout)
        self.assertEqual("full untruncated body", data["extracted"])
        self.assertEqual(str(fake_wez), data["resolvedFromDir"])
        self.assertIn("wezterm", data["resolvedFallback"])

    def test_detect_host_pid_and_register_self_pane_merges_agy_credentials(self):
        dead_pid = get_dead_pid()
        live_pid = os.getpid()
        sock = "/run/user/1000/wezterm/gui-sock-self"
        # Seed a stale-PID agy record missing ls_address/csrf_token (simulating Windows cmd.exe hook bug).
        seed_dir = self.panes_dir / "gui-sock-self"
        seed_dir.mkdir(parents=True, exist_ok=True)
        (seed_dir / "3.json").write_text(json.dumps({
            "version": 1, "harness": "agy", "pane_id": "3",
            "wezterm_socket": sock, "instance_key": "gui-sock-self",
            "pid": dead_pid, "cwd": "/repo", "session_id": "agy-self-3",
            "session_name": "planner-agy", "updated_at": 100,
            "native": {"conversation_id": "agy-self-3"},
            "workspace_vars": True,
        }), encoding="utf-8")
        out = subprocess.run(
            [
                NODE,
                "--input-type=module",
                "-e",
                f"""
                import * as reg from {json.dumps(REGISTRY.as_uri())};
                let walkCalls = 0;
                const walked = reg.detectHostPid("agy", {{
                  env: {{}},
                  platform: "win32",
                  existingPid: {dead_pid},
                  ppid: 9001,
                  ancestorWalker: () => {{
                    walkCalls += 1;
                    return [
                      {{ pid: 9001, ppid: 9000, name: "cmd.exe" }},
                      {{ pid: 9000, ppid: 8000, name: "agy.exe.1797261.old" }},
                      {{ pid: 8000, ppid: 1, name: "zsh.exe" }},
                    ];
                  }},
                }});
                const reused = reg.detectHostPid("agy", {{
                  env: {{}},
                  platform: "win32",
                  existingPid: {live_pid},
                  ppid: 9001,
                  ancestorWalker: () => {{ walkCalls += 1; return []; }},
                }});
                const regRes = reg.registerSelfPane({{
                  rootDir: {json.dumps(str(self.panes_dir))},
                  env: {{
                    ANTIGRAVITY_CONVERSATION_ID: "agy-self-3",
                    ANTIGRAVITY_LS_ADDRESS: "127.0.0.1:45555",
                    ANTIGRAVITY_CSRF_TOKEN: {json.dumps(AGY_CSRF)},
                  }},
                  platform: "linux",
                  pid: {live_pid},
                }});
                console.log(JSON.stringify({{ walked, reused, walkCalls, regRes }}));
                """,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertNotIn(AGY_CSRF, out.stdout)
        data = json.loads(out.stdout)
        self.assertEqual(9000, data["walked"])
        self.assertEqual(live_pid, data["reused"])
        self.assertEqual(1, data["walkCalls"])
        self.assertTrue(data["regRes"]["ok"])
        self.assertTrue(data["regRes"]["record"]["alive"])
        self.assertTrue(data["regRes"]["record"]["native_ready"])
        self.assertEqual("3", data["regRes"]["record"]["pane_id"])
        self.assertEqual("planner-agy", data["regRes"]["record"]["session_name"])
        raw = json.loads((self.panes_dir / "gui-sock-self" / "3.json").read_text(encoding="utf-8"))
        self.assertEqual(live_pid, raw["pid"])
        self.assertEqual("127.0.0.1:45555", raw["native"]["ls_address"])
        self.assertEqual(AGY_CSRF, raw["native"]["csrf_token"])
        self.assertTrue(raw["workspace_vars"])

        # CLI `register-self` succeeds and never leaks CSRF token.
        cli_env = {
            **self.env,
            "ANTIGRAVITY_CONVERSATION_ID": "agy-cli-self",
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:45556",
            "ANTIGRAVITY_CSRF_TOKEN": AGY_CSRF,
            "WEZTERM_PANE": "4",
            "WEZTERM_UNIX_SOCKET": sock,
        }
        cli = subprocess.run([NODE, str(REGISTRY), "register-self"], env=cli_env, capture_output=True, text=True, timeout=15)
        self.assertEqual(0, cli.returncode, cli.stderr)
        self.assertNotIn(AGY_CSRF, cli.stdout + cli.stderr)
        self.assertEqual("registered", json.loads(cli.stdout)["status"])

    def test_send_pane_rescues_stale_pid_agy_with_live_ls_and_reports_diagnostics(self):
        dead_pid = get_dead_pid()
        addr, _ = self.start_agy_http("RUN_STATE_IDLE")
        # 1) Stale PID + live LS credentials -> rescued via GetConversation probe.
        self.register("30", "agy", pid=dead_pid, session_id="conv-stale-live", session_name="stale-live", native={
            "ls_address": addr, "csrf_token": AGY_CSRF, "conversation_id": "conv-stale-live",
        })
        chk = self.run_router("--session", "conv-stale-live", "--check")
        self.assertEqual(0, chk.returncode, chk.stderr)
        self.assertEqual("idle", json.loads(chk.stdout)["status"])
        sent = self.run_router("--session", "conv-stale-live", env={**self.env, "MESSAGE": "Rescued reply"})
        self.assertEqual(0, sent.returncode, sent.stderr)
        self.assertEqual("submitted", json.loads(sent.stdout)["status"])
        self.assertNotIn(AGY_CSRF, sent.stdout + sent.stderr)

        # 2) Stale PID without reachable LS -> not_found with stale_registration=True and zero secrets.
        self.register("31", "agy", pid=dead_pid, session_id="conv-stale-dead", session_name="stale-dead", native={
            "conversation_id": "conv-stale-dead",
        })
        dead_chk = self.run_router("--session", "conv-stale-dead", "--check")
        self.assertEqual(1, dead_chk.returncode)
        dead_payload = json.loads(dead_chk.stderr)
        self.assertEqual("not_found", dead_payload["reason"])
        self.assertTrue(dead_payload.get("stale_registration"))
        self.assertNotIn(AGY_CSRF, dead_chk.stderr)

        # 3) Live agy missing LS credentials -> native_unavailable + missing_agy_ls_credentials detail.
        self.register("32", "agy", session_id="conv-no-creds", session_name="no-creds", native={
            "conversation_id": "conv-no-creds",
        })
        no_creds = self.run_router("--session", "conv-no-creds", env={**self.env, "MESSAGE": "hi"})
        self.assertEqual(1, no_creds.returncode)
        no_creds_payload = json.loads(no_creds.stderr)
        self.assertEqual("native_unavailable", no_creds_payload["reason"])
        self.assertEqual("missing_agy_ls_credentials", no_creds_payload.get("detail"))

    def test_arm_reply_self_and_codex_rollout_extraction(self):
        addr, _ = self.start_agy_http("RUN_STATE_IDLE")
        self.register("40", "agy", session_id="conv-recv-40", session_name="recv-40", native={
            "ls_address": addr, "csrf_token": AGY_CSRF, "conversation_id": "conv-recv-40",
        })
        res = self.run_router(
            "--session", "conv-recv-40", "--arm-reply-self",
            env={**self.env, "MESSAGE": "ping", "ANTIGRAVITY_CONVERSATION_ID": "conv-sender-self"},
        )
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertTrue(json.loads(res.stdout).get("callback_armed"))
        cb = json.loads((self.panes_dir / "_callbacks" / "session__conv-recv-40.json").read_text(encoding="utf-8"))
        self.assertEqual("conv-sender-self", cb["target"]["session"])

        rollout = self.work / "codex-rollout.jsonl"
        rollout.write_text(
            json.dumps({
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Codex rollout reply"}],
                },
            }) + "\n",
            encoding="utf-8",
        )
        ext = subprocess.run(
            [
                NODE,
                "--input-type=module",
                "-e",
                f"""
                import * as reg from {json.dumps(REGISTRY.as_uri())};
                console.log(JSON.stringify(reg.extractLastAssistantText({{ transcriptPath: {json.dumps(str(rollout))} }})));
                """,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual("Codex rollout reply", json.loads(ext.stdout))

    def test_explicit_reply_auto_disarms_matching_callback_and_unlink_input(self):
        addr, _ = self.start_agy_http("RUN_STATE_IDLE")
        self.register("41", "agy", session_id="conv-parent-41", session_name="parent-41", native={
            "ls_address": addr, "csrf_token": AGY_CSRF, "conversation_id": "conv-parent-41",
        })
        cb_dir = self.panes_dir / "_callbacks"
        cb_dir.mkdir(parents=True, exist_ok=True)
        caller_thread = "01a2751e-1111-2222-3333-444455556666"
        cb_file = cb_dir / f"session__{caller_thread}.json"
        cb_payload = json.dumps({
            "version": 1,
            "target": {"session": "conv-parent-41"},
            "sender_label": "codex",
            "armed_at": 4_102_444_800_000,
        })

        # 1) --keep-callback preserves caller callback for intermediate progress updates.
        cb_file.write_text(cb_payload, encoding="utf-8")
        res_keep = self.run_router(
            "--session", "conv-parent-41", "--keep-callback",
            env={**self.env, "MESSAGE": "progress 50%", "CODEX_THREAD_ID": caller_thread},
        )
        self.assertEqual(0, res_keep.returncode, res_keep.stderr)
        self.assertTrue(cb_file.exists())
        self.assertNotIn("callbacks_disarmed", json.loads(res_keep.stdout))

        # 2) Explicit reply without --keep-callback auto-disarms matching callback to prevent Stop double delivery.
        msg_file = self.work / "temp-reply.txt"
        msg_file.write_text("final reply body", encoding="utf-8")
        res_disarm = self.run_router(
            "--session", "conv-parent-41", "--unlink-input", str(msg_file),
            env={**self.env, "CODEX_THREAD_ID": caller_thread},
        )
        self.assertEqual(0, res_disarm.returncode, res_disarm.stderr)
        self.assertEqual(1, json.loads(res_disarm.stdout).get("callbacks_disarmed"))
        self.assertFalse(cb_file.exists())
        self.assertFalse(msg_file.exists())

        # 3) --unlink-input rejects non-file sources cleanly.
        res_bad = self.run_router("--session", "conv-parent-41", "--unlink-input", "-", text="nope")
        self.assertEqual(1, res_bad.returncode)

        # 4) pruneStaleFiles removes only expired regular files and preserves fresh ones.
        spill_dir = self.work / "ttl-spill"
        spill_dir.mkdir()
        old_f = spill_dir / "msg-old.md"
        new_f = spill_dir / "msg-new.md"
        old_f.write_text("old", encoding="utf-8")
        new_f.write_text("new", encoding="utf-8")
        old_ts = os.path.getmtime(old_f) - 48 * 3600
        os.utime(old_f, (old_ts, old_ts))
        out = subprocess.run(
            [
                NODE, "--input-type=module", "-e",
                f"import {{ pruneStaleFiles }} from {json.dumps(REGISTRY.as_uri())}; console.log(pruneStaleFiles({json.dumps(str(spill_dir))}, {{ prefix: 'msg-', suffix: '.md' }}));",
            ],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual("1", out.stdout.strip())
        self.assertFalse(old_f.exists())
        self.assertTrue(new_f.exists())

    def test_register_self_isolates_agy_child_conversation_and_backfills_root_creds(self):
        sock = "/tmp/gui-sock-child"
        live_pid = os.getpid()
        root_dir = self.panes_dir / "gui-sock-child"
        root_dir.mkdir(parents=True)
        root_file = root_dir / "0.json"
        root_file.write_text(
            json.dumps({
                "version": 1,
                "harness": "agy",
                "pane_id": "0",
                "wezterm_socket": sock,
                "instance_key": "gui-sock-child",
                "pid": live_pid,
                "cwd": "/repo",
                "session_id": "conv-root-0",
                "session_name": "coordinator",
                "updated_at": 1000,
                "workspace_vars": True,
                "native": {"conversation_id": "conv-root-0"},
            }),
            encoding="utf-8",
        )
        out = subprocess.run(
            [
                NODE,
                "--input-type=module",
                "-e",
                f"""
                import * as reg from {json.dumps(REGISTRY.as_uri())};
                const childRes = reg.registerSelfPane({{
                  rootDir: {json.dumps(str(self.panes_dir))},
                  env: {{
                    ANTIGRAVITY_CONVERSATION_ID: "conv-worker-1",
                    ANTIGRAVITY_ROOT_CONVERSATION_ID: "conv-root-0",
                    ANTIGRAVITY_LS_ADDRESS: "127.0.0.1:46666",
                    ANTIGRAVITY_CSRF_TOKEN: {json.dumps(AGY_CSRF)},
                    WEZTERM_PANE: "0",
                    WEZTERM_UNIX_SOCKET: {json.dumps(sock)},
                  }},
                  platform: "linux",
                  pid: {live_pid},
                  force: true,
                }});
                const switchRes = reg.registerSelfPane({{
                  rootDir: {json.dumps(str(self.panes_dir))},
                  env: {{
                    ANTIGRAVITY_CONVERSATION_ID: "conv-root-next",
                    ANTIGRAVITY_ROOT_CONVERSATION_ID: "conv-root-next",
                    WEZTERM_PANE: "0",
                    WEZTERM_UNIX_SOCKET: {json.dumps(sock)},
                  }},
                  platform: "linux",
                  pid: {live_pid},
                  force: true,
                }});
                console.log(JSON.stringify({{ childRes, switchRes }}));
                """,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertNotIn(AGY_CSRF, out.stdout)
        data = json.loads(out.stdout)
        self.assertTrue(data["childRes"]["ok"])
        self.assertEqual("_nosock", data["childRes"]["record"]["instance_key"])
        self.assertEqual("conv-worker-1", data["childRes"]["record"]["session_id"])
        child_file = self.panes_dir / "_nosock" / "conv-worker-1.json"
        self.assertTrue(child_file.is_file())
        child_raw = json.loads(child_file.read_text(encoding="utf-8"))
        self.assertEqual("127.0.0.1:46666", child_raw["native"]["ls_address"])
        self.assertEqual(AGY_CSRF, child_raw["native"]["csrf_token"])

        # Same-PID root conversation switch kept backfilled LS creds from the child step.
        self.assertTrue(data["switchRes"]["ok"])
        self.assertTrue(data["switchRes"]["record"]["native_ready"])
        root_after = json.loads(root_file.read_text(encoding="utf-8"))
        self.assertEqual("conv-root-next", root_after["session_id"])
        self.assertEqual("127.0.0.1:46666", root_after["native"]["ls_address"])
        self.assertEqual(AGY_CSRF, root_after["native"]["csrf_token"])

    def test_send_pane_arm_reply_self_from_codex_thread_arms_codex_target(self):
        addr, _ = self.start_agy_http("RUN_STATE_IDLE")
        self.register("42", "agy", session_id="conv-recv-42", session_name="recv-42", native={
            "ls_address": addr, "csrf_token": AGY_CSRF, "conversation_id": "conv-recv-42",
        })
        codex_tid = "01a27820-2b36-7e73-a329-ff5f63ad4fa4"
        codex_home = str(self.work / "sender-codex-home")
        codex_env = {
            **self.env,
            "MESSAGE": "Please start Round 2",
            "CODEX_THREAD_ID": codex_tid,
            "CODEX_HOME": codex_home,
        }
        codex_env.pop("WEZTERM_PANE", None)
        codex_env.pop("WEZTERM_UNIX_SOCKET", None)
        codex_env.pop("ANTIGRAVITY_CONVERSATION_ID", None)
        codex_env.pop("CLAUDE_CODE_SESSION_ID", None)
        res = self.run_router("--session", "conv-recv-42", "--arm-reply-self", env=codex_env)
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertTrue(json.loads(res.stdout).get("callback_armed"))
        cb = json.loads((self.panes_dir / "_callbacks" / "session__conv-recv-42.json").read_text(encoding="utf-8"))
        self.assertEqual(codex_tid, cb["target"]["codex_thread"])
        self.assertEqual(codex_home, cb["target"]["codex_home"])
        self.assertEqual("", cb["target"]["session"])
        self.assertEqual("", cb["target"]["pane"])


if __name__ == "__main__":
    unittest.main()
