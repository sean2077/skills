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
if (args[1] === "list") {
  process.stdout.write(JSON.stringify(state.panes || []));
  process.exit(0);
}
if (args[1] === "get-text") {
  process.stdout.write(state.current_screen ?? state.screen ?? "❯ \n  bypass permissions on\n");
  process.exit(0);
}
if (args[1] === "send-text") {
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
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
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
        return f"{host}:{port}"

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

    def test_route_agy_native_check_send_and_large_advisory(self):
        addr = self.start_agy_http("RUN_STATE_RUNNING")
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

        # Normal message (<= 2048 bytes): no advisory
        sent = self.run_router("--pane", "21", "--socket", self.socket, "-", text=TEXT)
        self.assertEqual(0, sent.returncode, sent.stderr)
        self.assert_no_secrets(sent)
        sent_data = json.loads(sent.stdout)
        self.assertEqual("submitted", sent_data["status"])
        self.assertEqual("agy", sent_data["route"])
        self.assertEqual("RUN_STATE_RUNNING", sent_data["runState"])
        self.assertNotIn("advisory", sent_data)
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


if __name__ == "__main__":
    unittest.main()
