#!/usr/bin/env python3
"""Exercise live and queued sends without a live Codex session."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SENDER = ROOT / "skills/agent-messaging/scripts/steer-codex.mjs"
NODE = shutil.which("node")
if NODE is None:
    raise RuntimeError("Node.js is required to test the bundled steer sender")

THREAD = "11111111-2222-4333-8444-555555555555"
QUEUE = "99999999-1111-4777-8888-999999999999"
TURN = "active-turn-fixture"
NEW_TURN = "started-turn-fixture"
# A leading U+FEFF also checks that decoding preserves a literal UTF-8 BOM.
TEXT = '\ufeff消息 "quotes" \\ backslash `backtick` $literal\r\nsecond line\n'

# A raw-byte relay stands in for the native Codex executable. This verifies the
# bridge/launcher boundary, not Codex's AF_UNIX implementation or authentication.
PROXY = r"""
import net from "node:net";
import { writeFileSync } from "node:fs";
writeFileSync(process.env.FIXTURE_PROXY_CAPTURE, JSON.stringify(process.argv.slice(2)));
const connection = net.createConnection({
  host: "127.0.0.1", port: Number(process.env.FIXTURE_PROXY_PORT),
});
connection.on("error", () => process.exit(3));
connection.on("close", () => process.exit(0));
process.stdin.pipe(connection);
connection.pipe(process.stdout);
"""

# Exit without completing the upgrade. Stderr can arrive after the proxy's
# stdout closes, so the native socket diagnostic must survive that ordering.
FAILED_PROXY = r"""
import { closeSync, writeFileSync } from "node:fs";
closeSync(1);
setImmediate(() => {
  writeFileSync(2, process.env.FIXTURE_PROXY_ERROR);
  process.exitCode = 3;
});
"""

# Capture each native command and simulate a missing Unix proxy or a queue reply.
NATIVE_CODEX = r"""
import { appendFileSync } from "node:fs";
import { constants } from "node:os";
const args = process.argv.slice(2);
appendFileSync(process.env.FIXTURE_NATIVE_CAPTURE,
  JSON.stringify({args, cwd: process.cwd(), home: process.env.CODEX_HOME, sqliteHome: process.env.CODEX_SQLITE_HOME ?? null}) + "\n");
if (args[0] === "app-server" && args[1] === "proxy") {
  process.stderr.write(`Error: failed to connect to socket at ${args[3]}\n\nCaused by:\n    No such file or directory (os error ${constants.errno.ENOENT})\n`);
  process.exitCode = 3;
} else if (args[0] === "queue") {
  if (process.env.FIXTURE_QUEUE_FAILURE) {
    process.stderr.write((process.env.FIXTURE_QUEUE_STDERR || "private queue diagnostic: ") + args.find(arg => arg.startsWith("--message=")));
    process.exitCode = 7;
  } else {
    process.stdout.write(process.env.FIXTURE_QUEUE_ACK);
  }
} else {
  throw new Error("Unexpected native Codex command");
}
"""


class WebSocketFixture:
    """Small RFC 6455 server with literal App Server response fixtures."""

    def __init__(self, mode="accept", expected_auth=None):
        self.mode = mode
        self.expected_auth = expected_auth
        self.auth_header = None
        self.messages = []
        self.connections = 0
        self.upgraded = False
        self.error = None
        self.finished = threading.Event()
        self.stop = threading.Event()
        self.connection = None
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.listener.settimeout(0.2)
        self.endpoint = "ws://127.0.0.1:{}".format(self.listener.getsockname()[1])
        self.worker = threading.Thread(target=self.serve, daemon=True)

    def __enter__(self):
        self.worker.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        if self.connection is not None:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.connection.close()
        self.listener.close()
        self.worker.join(3)
        if self.worker.is_alive():
            raise AssertionError("WebSocket fixture did not stop")
        if self.error is not None and exc[0] is None:
            raise self.error

    def send(self, value, opcode=1, then_close=False):
        data = self.frame(value, opcode)
        if then_close:
            data += self.frame(struct.pack("!H", 1001), opcode=8)
        self.connection.sendall(data)

    @staticmethod
    def frame(value, opcode=1):
        payload = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8")
        size = len(payload)
        header = bytes([0x80 | opcode])
        if size < 126:
            header += bytes([size])
        elif size < 65536:
            header += b"\x7e" + struct.pack("!H", size)
        else:
            header += b"\x7f" + struct.pack("!Q", size)
        return header + payload

    def receive(self, stream):
        chunks = []
        while True:
            head = stream.read(2)
            if not head:
                return None
            if len(head) != 2 or not head[1] & 0x80:
                raise AssertionError("Client must send complete, masked WebSocket frames")
            opcode, size = head[0] & 15, head[1] & 127
            if size in (126, 127):
                width = 2 if size == 126 else 8
                size = int.from_bytes(stream.read(width), "big")
            if size > 2 * 1024 * 1024:
                raise AssertionError("Unexpectedly large fixture frame")
            mask, payload = stream.read(4), stream.read(size)
            if len(mask) != 4 or len(payload) != size:
                return None
            payload = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
            if opcode == 8:
                self.send(payload, opcode=8)
                return None
            if opcode == 9:
                self.send(payload, opcode=10)
                continue
            if opcode not in (0, 1):
                raise AssertionError("Expected a text frame")
            chunks.append(payload)
            if head[0] & 0x80:
                return json.loads(b"".join(chunks))

    def serve(self):
        try:
            while not self.stop.is_set():
                try:
                    self.connection, _ = self.listener.accept()
                    break
                except socket.timeout:
                    continue
            else:
                return
            self.connections += 1
            self.connection.settimeout(25)
            with self.connection.makefile("rb") as stream:
                request = stream.readline()
                if not request.startswith(b"GET "):
                    raise AssertionError("Expected WebSocket HTTP Upgrade")
                headers = {}
                for _ in range(50):
                    line = stream.readline()
                    if line in (b"\r\n", b""):
                        break
                    name, value = line.decode("ascii").split(":", 1)
                    headers[name.lower()] = value.strip()
                self.auth_header = headers.get("authorization")
                if self.expected_auth is not None and self.auth_header != self.expected_auth:
                    self.connection.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n")
                    return
                accept = base64.b64encode(hashlib.sha1(
                    (headers["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
                    .encode("ascii")
                ).digest())
                self.connection.sendall(
                    b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                    b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n"
                )
                self.upgraded = True
                while not self.stop.is_set():
                    message = self.receive(stream)
                    if message is None:
                        break
                    self.messages.append(message)
                    if not self.respond(message):
                        break
        except (BrokenPipeError, ConnectionResetError):
            pass  # Abrupt sender cleanup is a valid transport close.
        except OSError as error:
            if not self.stop.is_set():
                self.error = error
        except BaseException as error:
            self.error = error
        finally:
            if self.connection is not None:
                self.connection.close()
            self.finished.set()

    def respond(self, message):
        method = message.get("method")
        if method == "initialized":
            return True
        request_id = message["id"]
        if method == "initialize":
            if self.mode == "initialize-error":
                self.send({"id": request_id, "error": {"code": -32602, "message": TEXT}})
                return True
            result = {"userAgent": "codex-fixture"}
        elif method == "thread/loaded/list":
            if self.mode == "unloaded":
                result = {"data": [], "nextCursor": None}
            elif self.mode == "cursor-loop":
                result = {"data": ["unrelated-thread"], "nextCursor": "same-cursor"}
            elif self.mode == "paginate" and "cursor" not in message["params"]:
                result = {"data": ["unrelated-thread"], "nextCursor": "page-two"}
            else:
                result = {"data": [THREAD], "nextCursor": None}
        elif method == "thread/read":
            status = "idle" if self.mode in ("idle", "idle-stale-history", "fresh-idle") else "active"
            result = {"thread": {"id": THREAD, "status": {"type": status}}}
        elif method == "thread/turns/list":
            if self.mode in ("fresh-idle", "fresh-active"):
                self.send({"id": request_id, "error": {"code": -32600, "message": "Thread is not materialized"}})
                return True
            newest_status = "completed" if self.mode in ("idle", "latest-completed") else "inProgress"
            data = [{"id": TURN, "status": newest_status, "items": []},
                    {"id": "earlier-turn", "status": "completed", "items": []}]
            if self.mode in ("stale-history", "idle-stale-history", "latest-completed"):
                data.append({"id": "stale-active-turn", "status": "inProgress", "items": []})
            data = data[:message["params"]["limit"]]
            if self.mode == "ambiguous-turn":
                data.append({"id": "other-active-turn", "status": "inProgress", "items": []})
            if self.mode == "missing-turn-status":
                data = [{"id": "unknown-turn"}]
            elif self.mode == "unknown-turn-status":
                data = [{"id": "unknown-turn", "status": "not-a-turn-status"}]
            elif self.mode == "malformed-turn-with-active":
                data.append(None)
            elif self.mode == "missing-turn-id":
                data = [{"status": "completed"}]
            result = {"data": data, "nextCursor": None}
        elif method in ("turn/start", "turn/steer"):
            if self.mode == "rejected":
                self.send({"id": request_id, "error": {"code": -32600, "message": TEXT}})
                return True
            if self.mode == "disconnect":
                return False
            if self.mode == "stall":
                return True
            if self.mode == "invalid-json":
                self.send(b"{invalid-json")
                return True
            if self.mode == "missing-result":
                self.send({"id": request_id})
                return True
            if self.mode == "mixed-result-error":
                self.send({"id": request_id, "result": {"turnId": TURN},
                           "error": {"code": -32600, "message": TEXT}})
                return True
            if method == "turn/start":
                turn_id = NEW_TURN if self.mode == "fresh-idle" else TURN
                result = {} if self.mode == "missing-start-turn" else {"turn": {"id": turn_id}}
            else:
                result = {"turnId": "different-turn" if self.mode == "wrong-turn" else TURN}
        else:
            raise AssertionError("Unexpected operation: " + str(method))
        if self.mode == "notifications":
            self.send({"method": "turn/started", "params": {"threadId": "unrelated-thread"}})
            self.send({"id": "unrelated-id", "result": {"turnId": "wrong-turn"}})
        if self.mode == "close-before-steer" and method == "thread/turns/list":
            # One write delivers the reply and close together, as a stopping server can.
            self.send({"id": request_id, "result": result}, then_close=True)
            return True
        self.send({"id": request_id, "result": result})
        return True


class CodexSteerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="codex-steer-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.env = os.environ.copy()
        for name in ("TARGET_CODEX_ENDPOINT", "TARGET_CODEX_HOME", "TARGET_CODEX_SQLITE_HOME",
                     "CODEX_THREAD_ID", "FIXTURE_QUEUE_FAILURE"):
            self.env.pop(name, None)
        launcher = self.work / "fake Codex.mjs"
        launcher.write_text(NATIVE_CODEX, encoding="utf-8")
        self.native_capture = self.work / "native-calls.jsonl"
        self.env.update(
            TARGET_THREAD_ID=THREAD, MESSAGE=TEXT, CODEX_BIN=str(launcher),
            CODEX_HOME=str(self.work / "sender home"), FIXTURE_NATIVE_CAPTURE=str(self.native_capture),
            FIXTURE_QUEUE_ACK=f"Queued message {QUEUE} for thread {THREAD}.\n",
        )

    def native_calls(self):
        if not self.native_capture.exists():
            return []
        return [json.loads(line) for line in self.native_capture.read_text(encoding="utf-8").splitlines()]

    def run_sender(self, fixture=None, *args, text=None, env=None, script=SENDER, set_endpoint=True):
        env = (self.env if env is None else env).copy()
        if fixture is not None and set_endpoint:
            env["TARGET_CODEX_ENDPOINT"] = fixture.endpoint
        result = subprocess.run(
            [NODE, str(script), *map(str, args)], cwd=self.work, env=env,
            input=text if text is None or isinstance(text, bytes) else text.encode("utf-8"),
            capture_output=True, timeout=20,
        )
        result.stdout = result.stdout.decode("utf-8")
        result.stderr = result.stderr.decode("utf-8")
        if fixture is not None and fixture.connections:
            self.assertTrue(fixture.finished.wait(3), "Sender left its WebSocket open")
            if fixture.error is not None:
                raise fixture.error
            if fixture.upgraded:
                fixture.listener.setblocking(False)
                try:
                    unexpected, _ = fixture.listener.accept()
                except BlockingIOError:
                    pass
                else:
                    unexpected.close()
                    self.fail("Sender retried on a second connection")
                finally:
                    fixture.listener.settimeout(0.2)
        return result

    def assert_status(self, result, status, code):
        self.assertEqual(code, result.returncode, result.stdout + result.stderr)
        output, empty = (result.stdout, result.stderr) if code == 0 else (result.stderr, result.stdout)
        self.assertEqual("", empty)
        self.assertLess(len(output), 600)
        self.assertNotIn(TEXT, output)
        value = json.loads(output)
        self.assertEqual(status, value["status"])
        return value

    def assert_trace(self, fixture, *, steers=1, starts=0, pages=1, turns=1, reads=1):
        methods = [message["method"] for message in fixture.messages]
        self.assertEqual(
            ["initialize", "initialized"] + ["thread/loaded/list"] * pages
            + ["thread/read"] * reads + ["thread/turns/list"] * turns
            + ["turn/steer"] * steers + ["turn/start"] * starts,
            methods,
        )
        self.assertNotIn("id", fixture.messages[1])
        for message in fixture.messages:
            if message["method"] == "thread/loaded/list":
                self.assertEqual(50, message["params"]["limit"])
            elif message["method"] == "thread/turns/list":
                self.assertEqual({"threadId": THREAD, "limit": 1,
                                  "sortDirection": "desc", "itemsView": "notLoaded"},
                                 message["params"])
            elif message["method"] == "thread/read":
                self.assertEqual({"threadId": THREAD, "includeTurns": False}, message["params"])

    def assert_accepted(self, fixture, result, content=TEXT, pages=1):
        self.assertEqual({"status": "accepted", "threadId": THREAD, "turnId": TURN},
                         self.assert_status(result, "accepted", 0))
        self.assert_trace(fixture, pages=pages)
        self.assertEqual({"threadId": THREAD, "expectedTurnId": TURN,
                          "input": [{"type": "text", "text": content}]},
                         fixture.messages[-1]["params"])

    def test_environment_message_and_exact_rpc_sequence(self):
        with WebSocketFixture() as fixture:
            self.assert_accepted(fixture, self.run_sender(fixture))

    def test_auto_submits_exact_input_once_without_a_live_turn_snapshot(self):
        for mode, turn_id in (("fresh-idle", NEW_TURN), ("active", TURN)):
            with self.subTest(mode=mode), WebSocketFixture(mode) as fixture:
                result = self.run_sender(fixture, "--auto", "-", text=TEXT)
                self.assertEqual({"status": "accepted", "threadId": THREAD, "turnId": turn_id},
                                 self.assert_status(result, "accepted", 0))
                self.assert_trace(fixture, steers=0, starts=1, turns=0, reads=0)
                self.assertEqual({"threadId": THREAD, "input": [{"type": "text", "text": TEXT}]},
                                 fixture.messages[-1]["params"])
                self.assertEqual([], self.native_calls())

    def test_auto_queues_once_on_the_same_endpoint_when_thread_is_unloaded(self):
        with WebSocketFixture("unloaded") as fixture:
            value = self.assert_status(self.run_sender(fixture, "--auto"), "queued", 0)
            self.assertEqual(THREAD, value["threadId"])
            self.assertEqual(QUEUE, value["queueId"])
            self.assertEqual("thread_not_loaded", value["reason"])
            self.assert_trace(fixture, steers=0, turns=0, reads=0)
            call, = self.native_calls()
            self.assertEqual("queue", call["args"][0])
            self.assertCountEqual(["--remote", fixture.endpoint, "--thread", THREAD, "--message=" + TEXT],
                                  call["args"][1:])

    def test_auto_queues_once_with_the_receiver_home_when_its_control_socket_is_missing(self):
        receiver_home = self.work / "接收方 home"
        receiver_home.mkdir()
        receiver_sqlite_home = self.work / "receiver sqlite"
        receiver_sqlite_home.mkdir()
        sqlite_key = "Codex_Sqlite_Home" if os.name == "nt" else "CODEX_SQLITE_HOME"
        self.env.pop("CODEX_SQLITE_HOME", None)
        self.env[sqlite_key] = str(self.work / "sender sqlite")
        self.env["TARGET_CODEX_HOME"] = str(receiver_home)
        text = "--resume\n" + TEXT
        for sqlite_home in (None, str(receiver_sqlite_home)):
            with self.subTest(sqlite_home=sqlite_home):
                env = self.env.copy()
                env["CODEX_BIN"] = Path(env["CODEX_BIN"]).name
                if sqlite_home:
                    env["TARGET_CODEX_SQLITE_HOME"] = sqlite_home
                result = self.run_sender(None, "--auto", "-", text=text, env=env)
                value = self.assert_status(result, "queued", 0)
                self.assertEqual(THREAD, value["threadId"])
                self.assertEqual(QUEUE, value["queueId"])
                self.assertEqual("control_socket_missing", value["reason"])
                proxy, queue = self.native_calls()
                self.assertEqual(["app-server", "proxy", "--sock",
                                  str(receiver_home / "app-server-control/app-server-control.sock")], proxy["args"])
                self.assertEqual(str(receiver_home), queue["home"])
                self.assertEqual(receiver_home.resolve(), Path(queue["cwd"]).resolve())
                self.assertEqual(sqlite_home, queue["sqliteHome"])
                self.assertEqual("queue", queue["args"][0])
                self.assertCountEqual(["--thread", THREAD, "--message=" + text], queue["args"][1:])
                self.native_capture.unlink()

    def test_auto_cannot_queue_to_an_unreachable_endpoint_without_an_explicit_receiver_home(self):
        # Keep the port reserved without listening so no other process can take it.
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            self.env["TARGET_CODEX_ENDPOINT"] = "ws://127.0.0.1:{}".format(reserved.getsockname()[1])
            self.assert_status(self.run_sender(None, "--auto"), "not_sent", 1)
        self.assertEqual([], self.native_calls())

    def test_send_modes_without_fallback_cannot_queue_an_unloaded_thread(self):
        for args in (("--auto", "--no-queue"), ("--check",), ()):
            with self.subTest(args=args), WebSocketFixture("unloaded") as fixture:
                value = self.assert_status(self.run_sender(fixture, *args), "not_sent", 1)
                self.assertEqual("thread_not_loaded", value["reason"])
                self.assert_trace(fixture, steers=0, turns=0, reads=0)
                self.assertEqual([], self.native_calls())

    def test_auto_cannot_queue_invalid_input_its_own_thread_or_a_name(self):
        for case in ("invalid-utf8", "self", "name"):
            with self.subTest(case=case), WebSocketFixture("unloaded") as fixture:
                env = self.env.copy()
                text = b"bad\xff" if case == "invalid-utf8" else TEXT
                if case == "self":
                    env["CODEX_THREAD_ID"] = THREAD
                elif case == "name":
                    env["TARGET_THREAD_ID"] = "ambiguous thread name"
                self.assert_status(self.run_sender(fixture, "--auto", "-", env=env, text=text), "not_sent", 1)
                if case in ("invalid-utf8", "self"):
                    self.assertEqual(0, fixture.connections)
                self.assertEqual([], self.native_calls())

    def test_failed_queue_process_does_not_retry_or_echo_its_output(self):
        with WebSocketFixture("unloaded") as fixture:
            self.env["FIXTURE_QUEUE_FAILURE"] = "1"
            result = self.run_sender(fixture, "--auto")
            self.assert_status(result, "unconfirmed", 2)
            self.assertNotIn("private queue diagnostic", result.stderr)
            self.assertNotIn("second line", result.stderr)
            call, = self.native_calls()
            self.assertEqual("queue", call["args"][0])
            self.assert_trace(fixture, steers=0, turns=0, reads=0)

    def test_queue_requires_an_acknowledgement_for_the_expected_thread(self):
        for acknowledgement in ("", f"Queued message {QUEUE} for thread {QUEUE}.\n"):
            with self.subTest(acknowledgement=acknowledgement), WebSocketFixture("unloaded") as fixture:
                self.env["FIXTURE_QUEUE_ACK"] = acknowledgement
                self.assert_status(self.run_sender(fixture, "--auto"), "unconfirmed", 2)
                call, = self.native_calls()
                self.assertEqual("queue", call["args"][0])
                self.assert_trace(fixture, steers=0, turns=0, reads=0)
                self.native_capture.unlink()

    def test_queue_launcher_missing_before_spawn_is_unsent(self):
        with WebSocketFixture("unloaded") as fixture:
            self.env["CODEX_BIN"] = str(self.work / "missing-codex.exe")
            self.assert_status(self.run_sender(fixture, "--auto"), "not_sent", 1)
            self.assertEqual([], self.native_calls())
            self.assert_trace(fixture, steers=0, turns=0, reads=0)

    def test_auto_does_not_retry_rejected_or_unconfirmed_input(self):
        for mode, status, code in (
            ("rejected", "rejected", 1),
            ("disconnect", "unconfirmed", 2),
            ("missing-start-turn", "unconfirmed", 2),
        ):
            with self.subTest(mode=mode), WebSocketFixture(mode) as fixture:
                self.assert_status(self.run_sender(fixture, "--auto"), status, code)
                self.assert_trace(fixture, steers=0, starts=1, turns=0, reads=0)
                self.assertEqual([], self.native_calls())

    def test_check_reports_active_turn_without_sending_environment_message(self):
        with WebSocketFixture() as fixture:
            result = self.run_sender(fixture, "--check")
            self.assertEqual({"status": "active", "threadId": THREAD, "turnId": TURN},
                             self.assert_status(result, "active", 0))
            self.assert_trace(fixture, steers=0)

    def test_check_reports_idle_thread_without_message_input(self):
        self.env.pop("MESSAGE")
        with WebSocketFixture("idle") as fixture:
            result = self.run_sender(fixture, "--check")
            self.assertEqual({"status": "idle", "threadId": THREAD},
                             self.assert_status(result, "idle", 0))
            self.assert_trace(fixture, steers=0, turns=0)

    def test_check_distinguishes_unloaded_target_from_idle_thread(self):
        with WebSocketFixture("unloaded") as fixture:
            value = self.assert_status(self.run_sender(fixture, "--check"), "not_sent", 1)
            self.assertEqual("thread_not_loaded", value.get("reason"))
            self.assert_trace(fixture, steers=0, turns=0, reads=0)

    def test_live_turn_is_selected_when_earlier_history_is_still_in_progress(self):
        with WebSocketFixture("stale-history") as fixture:
            self.assert_accepted(fixture, self.run_sender(fixture))

    def test_idle_live_state_overrides_stale_in_progress_history(self):
        with WebSocketFixture("idle-stale-history") as fixture:
            self.assertEqual({"status": "idle", "threadId": THREAD},
                             self.assert_status(self.run_sender(fixture, "--check"), "idle", 0))
            self.assert_trace(fixture, steers=0, turns=0)

    def test_malformed_turn_metadata_is_not_idle_or_safe_to_steer(self):
        for mode in ("missing-turn-status", "unknown-turn-status", "malformed-turn-with-active", "missing-turn-id"):
            for check_only in (False, True):
                with self.subTest(mode=mode, check_only=check_only), WebSocketFixture(mode) as fixture:
                    args = ("--check",) if check_only else ()
                    self.assert_status(self.run_sender(fixture, *args), "not_sent", 1)
                    self.assert_trace(fixture, steers=0)

    def test_check_reports_fresh_thread_idle_only_when_live_metadata_agrees(self):
        with WebSocketFixture("fresh-idle") as fixture:
            result = self.run_sender(fixture, "--check")
            self.assertEqual({"status": "idle", "threadId": THREAD},
                             self.assert_status(result, "idle", 0))
            self.assert_trace(fixture, steers=0, turns=0)
        with WebSocketFixture("fresh-active") as fixture:
            self.assert_status(self.run_sender(fixture, "--check"), "not_sent", 1)
            self.assert_trace(fixture, steers=0)

    def test_file_from_installed_path_overrides_environment_without_text_loss(self):
        text = TEXT * 6000
        message = self.work / "发送 note.txt"
        message.write_bytes(text.encode("utf-8"))
        installed = self.work / "installed skill" / "scripts" / SENDER.name
        installed.parent.mkdir(parents=True)
        shutil.copyfile(SENDER, installed)
        self.env["MESSAGE"] = "stale environment"
        with WebSocketFixture() as fixture:
            self.assert_accepted(fixture, self.run_sender(fixture, message.name, script=installed), text)

    def test_stdin_overrides_environment_and_preserves_line_endings(self):
        self.env["MESSAGE"] = "stale environment"
        with WebSocketFixture() as fixture:
            self.assert_accepted(fixture, self.run_sender(fixture, "-", text=TEXT))

    def test_empty_text_remains_an_explicit_input_item(self):
        self.env["MESSAGE"] = ""
        with WebSocketFixture() as fixture:
            self.assert_accepted(fixture, self.run_sender(fixture), "")

    def test_loaded_threads_are_paginated_and_stop_when_target_is_found(self):
        with WebSocketFixture("paginate") as fixture:
            self.assert_accepted(fixture, self.run_sender(fixture), pages=2)
            self.assertEqual({"limit": 50}, fixture.messages[2]["params"])
            self.assertEqual({"limit": 50, "cursor": "page-two"}, fixture.messages[3]["params"])

    def test_repeated_cursor_cannot_loop_or_fall_back(self):
        with WebSocketFixture("cursor-loop") as fixture:
            self.assert_status(self.run_sender(fixture), "not_sent", 1)
            self.assert_trace(fixture, steers=0, pages=2, turns=0, reads=0)

    def test_unloaded_thread_is_not_resumed_or_queued(self):
        with WebSocketFixture("unloaded") as fixture:
            self.assert_status(self.run_sender(fixture), "not_sent", 1)
            self.assert_trace(fixture, steers=0, turns=0, reads=0)

    def test_no_unique_active_turn_does_not_start_or_send(self):
        for mode in ("idle", "ambiguous-turn", "latest-completed"):
            with self.subTest(mode=mode), WebSocketFixture(mode) as fixture:
                self.assert_status(self.run_sender(fixture), "not_sent", 1)
                self.assert_trace(fixture, steers=0, turns=0 if mode == "idle" else 1)

    def test_initialization_error_is_unsent_and_does_not_echo_server_text(self):
        with WebSocketFixture("initialize-error") as fixture:
            self.assert_status(self.run_sender(fixture), "not_sent", 1)
            self.assertEqual(["initialize"], [message["method"] for message in fixture.messages])

    def test_steer_rejection_is_not_retried_or_changed_to_another_operation(self):
        with WebSocketFixture("rejected") as fixture:
            self.assert_status(self.run_sender(fixture), "rejected", 1)
            self.assert_trace(fixture)

    def test_lost_or_invalid_confirmation_is_reported_as_unconfirmed(self):
        for mode in ("disconnect", "wrong-turn", "missing-result", "mixed-result-error", "invalid-json"):
            with self.subTest(mode=mode), WebSocketFixture(mode) as fixture:
                self.assert_status(self.run_sender(fixture), "unconfirmed", 2)
                self.assert_trace(fixture)

    def test_connection_closing_before_steer_is_reported_unsent(self):
        with WebSocketFixture("close-before-steer") as fixture:
            self.assert_status(self.run_sender(fixture), "not_sent", 1)
            self.assert_trace(fixture, steers=0)

    @unittest.skipUnless(os.name == "nt", "synchronous spawn failures are Windows-specific")
    def test_launcher_rejected_by_windows_spawn_still_reports_status(self):
        launcher = self.work / "codex.ps1"
        launcher.write_text("exit 9\n", encoding="utf-8")
        self.env.update(CODEX_BIN=str(launcher), TARGET_CODEX_HOME=str(self.work / "receiver home"))
        value = self.assert_status(self.run_sender(), "not_sent", 1)
        self.assertIn("CODEX_BIN", value["error"])

    def test_missing_confirmation_times_out_without_resending(self):
        with WebSocketFixture("stall") as fixture:
            self.assert_status(self.run_sender(fixture), "unconfirmed", 2)
            self.assert_trace(fixture)

    def test_notifications_and_unrelated_responses_do_not_acknowledge_requests(self):
        with WebSocketFixture("notifications") as fixture:
            self.assert_accepted(fixture, self.run_sender(fixture))

    def test_local_endpoint_uses_raw_proxy_and_explicit_target_paths(self):
        launcher = self.work / "codex launcher.mjs"
        launcher.write_text(PROXY, encoding="utf-8")
        capture = self.work / "proxy-args.json"
        for explicit in (False, True):
            with self.subTest(explicit=explicit), WebSocketFixture() as fixture:
                env = self.env.copy()
                env.update(
                    CODEX_BIN=str(launcher), TARGET_CODEX_HOME=str(self.work / "接收方 home"),
                    FIXTURE_PROXY_CAPTURE=str(capture),
                    FIXTURE_PROXY_PORT=str(fixture.listener.getsockname()[1]),
                )
                address = Path(env["TARGET_CODEX_HOME"]) / "app-server-control/app-server-control.sock"
                if explicit:
                    address = self.work / "explicit socket.sock"
                    env["TARGET_CODEX_ENDPOINT"] = "unix://" + str(address)
                self.assert_accepted(fixture, self.run_sender(fixture, env=env, set_endpoint=False))
                self.assertEqual(["app-server", "proxy", "--sock", str(address)],
                                 json.loads(capture.read_text(encoding="utf-8")))

    @unittest.skipUnless(sys.platform.startswith("linux"), "fixture uses native Linux socket error numbers")
    def test_check_identifies_native_proxy_socket_failure_without_leaking_stderr(self):
        launcher = self.work / "failing proxy.mjs"
        launcher.write_text(FAILED_PROXY, encoding="utf-8")
        stderr_header = "Error: failed to connect to socket at /private-proxy-path-marker.sock\n\nCaused by:\n    "
        for reason, stderr in (
            ("control_socket_refused", stderr_header + "Connection refused (os error 111)\n"),
            ("control_socket_missing", stderr_header + "No such file or directory (os error 2)\n"),
            (None, "Unrelated private-proxy-path-marker failure (os error 111)\n"),
        ):
            with self.subTest(reason=reason):
                env = self.env.copy()
                env.update(
                    CODEX_BIN=str(launcher), TARGET_CODEX_HOME=str(self.work / "receiver home"),
                    FIXTURE_PROXY_ERROR=stderr,
                )
                result = self.run_sender(None, "--check", env=env)
                value = self.assert_status(result, "not_sent", 1)
                if reason is None:
                    self.assertNotIn(value.get("reason"), {"control_socket_refused", "control_socket_missing"})
                else:
                    self.assertEqual(reason, value.get("reason"))
                self.assertNotIn("private-proxy-path-marker", result.stderr)

    @unittest.skipUnless(os.name == "nt", "npm .cmd shim resolution is Windows-only")
    def test_windows_npm_shim_runs_its_js_launcher_without_a_shell(self):
        bin_dir = self.work / "npm prefix"
        package = bin_dir / "node_modules/@openai/codex"
        (package / "bin").mkdir(parents=True)
        (package / "package.json").write_text('{"type": "module"}', encoding="utf-8")
        (package / "bin/codex.js").write_text(PROXY, encoding="utf-8")
        (bin_dir / "codex.cmd").write_text("@exit /b 9\r\n", encoding="utf-8")
        capture = self.work / "proxy-args.json"
        with WebSocketFixture() as fixture:
            env = self.env.copy()
            env.pop("CODEX_BIN")
            env.update(
                PATH=str(bin_dir) + os.pathsep + env.get("PATH", ""),
                TARGET_CODEX_HOME=str(self.work / "receiver home"),
                FIXTURE_PROXY_CAPTURE=str(capture),
                FIXTURE_PROXY_PORT=str(fixture.listener.getsockname()[1]),
            )
            self.assert_accepted(fixture, self.run_sender(fixture, env=env, set_endpoint=False))
            self.assertEqual("--sock", json.loads(capture.read_text(encoding="utf-8"))[2])

    def test_invalid_input_is_rejected_before_connecting(self):
        for case in ("missing-thread", "missing-input", "missing-file", "extra-args"):
            with self.subTest(case=case), WebSocketFixture() as fixture:
                env = self.env.copy()
                args = []
                if case == "missing-thread":
                    env["CODEX_THREAD_ID"] = env.pop("TARGET_THREAD_ID")
                elif case == "missing-input":
                    env.pop("MESSAGE")
                elif case == "missing-file":
                    args = ["absent-message.txt"]
                else:
                    args = ["one", "two"]
                self.assert_status(self.run_sender(fixture, *args, env=env), "not_sent", 1)
                self.assertEqual(0, fixture.connections)
                self.assertEqual([], fixture.messages)

    def test_refuses_senders_own_thread(self):
        self.env["CODEX_THREAD_ID"] = self.env["TARGET_THREAD_ID"]
        with WebSocketFixture() as fixture:
            self.assert_status(self.run_sender(fixture), "not_sent", 1)
            self.assertEqual(0, fixture.connections)
            self.assertEqual([], fixture.messages)

    def test_missing_target_does_not_use_senders_home_or_history(self):
        self.env["CODEX_HOME"] = str(self.work / "senders-home")
        self.assert_status(self.run_sender(), "not_sent", 1)

    def test_invalid_utf8_is_rejected_before_connecting(self):
        source = self.work / "invalid-utf8.txt"
        source.write_bytes(b"before \xff after\n")
        for from_stdin in (False, True):
            with self.subTest(stdin=from_stdin), WebSocketFixture() as fixture:
                result = self.run_sender(
                    fixture, "-" if from_stdin else str(source),
                    text=source.read_bytes() if from_stdin else None,
                )
                self.assert_status(result, "not_sent", 1)
                self.assertEqual(0, fixture.connections)
                self.assertEqual([], fixture.messages)

    def test_unsupported_endpoint_is_unsent(self):
        self.env["TARGET_CODEX_ENDPOINT"] = "https://127.0.0.1:1"
        self.assert_status(self.run_sender(), "not_sent", 1)

    def test_unavailable_endpoint_is_unsent(self):
        # Keep a reserved socket bound but not listening, avoiding a port-reuse race.
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            self.env["TARGET_CODEX_ENDPOINT"] = "ws://127.0.0.1:{}".format(reserved.getsockname()[1])
            self.assert_status(self.run_sender(), "not_sent", 1)

    def test_help_needs_no_receiver(self):
        env = self.env.copy()
        env.pop("TARGET_THREAD_ID")
        result = self.run_sender(None, "--help", env=env)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stderr)
        self.assertIn("Usage:", result.stdout)

    def test_ws_bearer_auth_env_and_file_without_echoing_secret(self):
        secret = "cap-tok-never-echo-xyz"
        token_file = self.work / "ws-token.txt"
        token_file.write_text(f"  {secret}\n", encoding="utf-8")

        # 1) Missing auth against protected WS fails closed without leaking.
        with WebSocketFixture("accept", expected_auth=f"Bearer {secret}") as fixture:
            res = self.run_sender(fixture, "--auto", "--no-queue")
            self.assert_status(res, "not_sent", 1)
            self.assertIsNone(fixture.auth_header)
            self.assertEqual([], fixture.messages)

        # 2) Direct env token authenticates and never echoes secret.
        with WebSocketFixture("accept", expected_auth=f"Bearer {secret}") as fixture:
            env = self.env.copy()
            env["TARGET_CODEX_AUTH_TOKEN"] = secret
            res = self.run_sender(fixture, "--auto", "--no-queue", env=env)
            self.assert_status(res, "accepted", 0)
            self.assertEqual(f"Bearer {secret}", fixture.auth_header)
            self.assertNotIn(secret, res.stdout + res.stderr)

        # 3) Token file authenticates and never echoes secret.
        with WebSocketFixture("accept", expected_auth=f"Bearer {secret}") as fixture:
            env = self.env.copy()
            env["TARGET_CODEX_AUTH_TOKEN_FILE"] = str(token_file)
            res = self.run_sender(fixture, "--auto", "--no-queue", env=env)
            self.assert_status(res, "accepted", 0)
            self.assertEqual(f"Bearer {secret}", fixture.auth_header)
            self.assertNotIn(secret, res.stdout + res.stderr)

        # 4) Both env and file set -> rejected before connecting.
        with WebSocketFixture("accept", expected_auth=f"Bearer {secret}") as fixture:
            env = self.env.copy()
            env["TARGET_CODEX_AUTH_TOKEN"] = secret
            env["TARGET_CODEX_AUTH_TOKEN_FILE"] = str(token_file)
            res = self.run_sender(fixture, "--auto", "--no-queue", env=env)
            self.assert_status(res, "not_sent", 1)
            self.assertEqual(0, fixture.connections)

    def test_auto_file_pointer_and_explicit_file_pointer(self):
        brief = self.work / "design-brief.md"
        brief.write_text("# Brief\nContent body\n", encoding="utf-8")
        with WebSocketFixture("accept") as fixture:
            env = self.env.copy()
            env.pop("MESSAGE", None)
            res = self.run_sender(fixture, "--auto", "--file-pointer", str(brief), "--summary", "Design summary", env=env)
            self.assert_status(res, "accepted", 0)
            sent_text = fixture.messages[-1]["params"]["input"][0]["text"]
            self.assertIn(os.path.abspath(brief), sent_text)
            self.assertIn("Summary: Design summary", sent_text)

        spill_dir = self.work / "spill"
        big = "Line of detailed prompt text.\n" * 40
        with WebSocketFixture("accept") as fixture:
            env = self.env.copy()
            env["MESSAGE"] = big
            res = self.run_sender(
                fixture, "--auto", "--auto-file-pointer", "--spill-bytes", "64", "--spill-dir", str(spill_dir), env=env,
            )
            payload = self.assert_status(res, "accepted", 0)
            spilled = Path(payload["spilled_to"])
            self.assertTrue(spilled.is_file())
            self.assertEqual(big, spilled.read_text(encoding="utf-8"))
            sent_text = fixture.messages[-1]["params"]["input"][0]["text"]
            self.assertIn(str(spilled), sent_text)

    def test_arm_reply_self_and_agy_self_registration_on_send(self):
        panes_dir = self.work / "panes"
        panes_dir.mkdir()
        csrf = "agy-csrf-never-echo-999"
        result_file = self.work / "reply.md"
        env = self.env.copy()
        env.update({
            "AGENT_PANES_DIR": str(panes_dir),
            "ANTIGRAVITY_CONVERSATION_ID": "agy-caller-conv",
            "ANTIGRAVITY_LS_ADDRESS": "127.0.0.1:49999",
            "ANTIGRAVITY_CSRF_TOKEN": csrf,
        })
        env.pop("AGENT_PANES_DISABLE_SELF_REGISTER", None)
        with WebSocketFixture("accept") as fixture:
            res = self.run_sender(
                fixture, "--auto", "--arm-reply-self", "--result-file", str(result_file), env=env,
            )
            payload = self.assert_status(res, "accepted", 0)
            self.assertTrue(payload.get("callback_armed"))
            self.assertNotIn(csrf, res.stdout + res.stderr)
        cb_path = panes_dir / "_callbacks" / f"session__{THREAD}.json"
        self.assertTrue(cb_path.is_file())
        cb = json.loads(cb_path.read_text(encoding="utf-8"))
        self.assertEqual("agy-caller-conv", cb["target"]["session"])
        self.assertEqual(os.path.abspath(result_file), cb["result_file"])
        self.assertEqual(TURN, cb["expected_turn_id"])
        self.assertNotIn("queue_id", cb)
        # Self-registration wrote the caller's live LS credentials privately.
        reg_files = list(panes_dir.glob("*/*.json"))
        reg_files = [f for f in reg_files if f.parent.name != "_callbacks"]
        self.assertEqual(1, len(reg_files))
        reg_data = json.loads(reg_files[0].read_text(encoding="utf-8"))
        self.assertEqual("127.0.0.1:49999", reg_data["native"]["ls_address"])
        self.assertEqual(csrf, reg_data["native"]["csrf_token"])

        # Pre-send failure cleans up the unused callback file.
        cb_path.unlink()
        with WebSocketFixture("unloaded") as fixture:
            res_fail = self.run_sender(fixture, "--auto", "--no-queue", "--arm-reply-self", env=env)
            self.assert_status(res_fail, "not_sent", 1)
        self.assertFalse(cb_path.exists())

    def test_verify_pickup_reports_consumed_busy_interrupted_and_unloaded(self):
        receiver_home = self.work / "codex-home"
        receiver_home.mkdir()
        queue_db = receiver_home / "queue_1.sqlite"
        state_db = receiver_home / "state_5.sqlite"
        rollout = receiver_home / "rollout.jsonl"

        con_q = sqlite3.connect(queue_db)
        con_q.execute("CREATE TABLE queued_items (id TEXT PRIMARY KEY, thread_id TEXT)")
        con_q.commit()
        con_q.close()

        con_s = sqlite3.connect(state_db)
        con_s.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT)")
        con_s.execute("INSERT INTO threads (id, rollout_path) VALUES (?, ?)", (THREAD, str(rollout)))
        con_s.commit()
        con_s.close()

        # 1) Absent from queued_items -> consumed immediately.
        env = self.env.copy()
        env["TARGET_CODEX_HOME"] = str(receiver_home)
        res = self.run_sender(None, "--auto", "--verify-pickup=2", env=env)
        payload = self.assert_status(res, "queued", 0)
        self.assertEqual("consumed", payload.get("pickup"))

        # 2) Present in queued_items with different rollout tail events -> distinct pickup states.
        con_q = sqlite3.connect(queue_db)
        con_q.execute("INSERT INTO queued_items (id, thread_id) VALUES (?, ?)", (QUEUE, THREAD))
        con_q.commit()
        con_q.close()
        for event_type, expected_pickup in (
            ("task_started", "still_queued_busy"),
            ("turn_aborted", "still_queued_interrupted"),
            ("task_complete", "still_queued_unloaded_or_idle"),
        ):
            with self.subTest(event_type=event_type):
                rollout.write_text(
                    json.dumps({"type": "event_msg", "payload": {"type": event_type}}) + "\n",
                    encoding="utf-8",
                )
                res_q = self.run_sender(None, "--auto", "--verify-pickup=1", env=env)
                p_q = self.assert_status(res_q, "queued", 0)
                self.assertEqual(expected_pickup, p_q.get("pickup"))
                self.assertIn("pickup_hint", p_q)

    def test_queue_failure_classifies_archived_without_leaking_stderr(self):
        with WebSocketFixture("unloaded") as fixture:
            self.env["FIXTURE_QUEUE_FAILURE"] = "1"
            self.env["FIXTURE_QUEUE_STDERR"] = "Error: thread is archived secret-marker: "
            result = self.run_sender(fixture, "--auto")
            payload = self.assert_status(result, "unconfirmed", 2)
            self.assertIn("archived", payload["error"])
            self.assertNotIn("secret-marker", result.stderr)
            self.assertNotIn("second line", result.stderr)

    def test_direct_queue_skips_live_proxy_and_quiet_emits_single_line(self):
        receiver_home = self.work / "direct-queue-home"
        receiver_home.mkdir()
        env = self.env.copy()
        env["TARGET_CODEX_HOME"] = str(receiver_home)
        env.pop("TARGET_CODEX_ENDPOINT", None)

        # 1) --queue skips `app-server proxy` completely and calls only `codex queue`.
        res = self.run_sender(None, "--queue", env=env)
        payload = self.assert_status(res, "queued", 0)
        self.assertEqual("direct_queue", payload["reason"])
        calls = self.native_calls()
        self.assertEqual(1, len(calls))
        self.assertEqual("queue", calls[0]["args"][0])
        self.native_capture.unlink()

        # 2) --queue -q emits compact 1-line summary (zero JSON bloat, zero message echo).
        res_q = self.run_sender(None, "--queue", "-q", env=env)
        self.assertEqual(0, res_q.returncode, res_q.stderr)
        self.assertEqual("", res_q.stderr)
        line = res_q.stdout.strip()
        self.assertEqual(1, len(line.splitlines()))
        self.assertIn("ok status=queued", line)
        self.assertIn(f"queue={QUEUE}", line)
        self.assertNotIn(TEXT, line)

        # 3) --queue cannot combine with --auto or --no-queue.
        res_conflict = self.run_sender(None, "--queue", "--auto", env=env)
        self.assert_status(res_conflict, "not_sent", 1)

    def test_queued_arm_reply_self_binds_queue_id_and_queue_db(self):
        panes_dir = self.work / "panes-queue-cb"
        panes_dir.mkdir()
        receiver_home = self.work / "codex-home-cb"
        receiver_home.mkdir()
        queue_db = receiver_home / "queue_1.sqlite"
        con = sqlite3.connect(queue_db)
        con.execute("CREATE TABLE queued_items (id TEXT PRIMARY KEY, thread_id TEXT)")
        con.commit()
        con.close()

        env = self.env.copy()
        env.pop("TARGET_CODEX_ENDPOINT", None)
        env.update({
            "TARGET_CODEX_HOME": str(receiver_home),
            "AGENT_PANES_DIR": str(panes_dir),
            "ANTIGRAVITY_CONVERSATION_ID": "agy-root-conv",
        })
        res = self.run_sender(None, "--queue", "--arm-reply-self", env=env)
        payload = self.assert_status(res, "queued", 0)
        self.assertTrue(payload.get("callback_armed"))

        cb_path = panes_dir / "_callbacks" / f"session__{THREAD}.json"
        self.assertTrue(cb_path.is_file())
        cb = json.loads(cb_path.read_text(encoding="utf-8"))
        self.assertEqual("agy-root-conv", cb["target"]["session"])
        self.assertEqual(QUEUE, cb["queue_id"])
        self.assertEqual(str(queue_db), cb["queue_db"])
        self.assertNotIn("expected_turn_id", cb)

        # Pre-send failure does not write a callback file.
        cb_path.unlink()
        bad_env = env.copy()
        bad_env["TARGET_CODEX_HOME"] = str(self.work / "missing-codex-home")
        res_fail = self.run_sender(None, "--queue", "--arm-reply-self", env=bad_env)
        self.assert_status(res_fail, "not_sent", 1)
        self.assertFalse(cb_path.exists())

    def test_verify_pickup_classifies_large_active_rollout_as_busy(self):
        receiver_home = self.work / "codex-home-large"
        receiver_home.mkdir()
        queue_db = receiver_home / "queue_1.sqlite"
        state_db = receiver_home / "state_5.sqlite"
        rollout = receiver_home / "large-rollout.jsonl"

        con_q = sqlite3.connect(queue_db)
        con_q.execute("CREATE TABLE queued_items (id TEXT PRIMARY KEY, thread_id TEXT)")
        con_q.execute("INSERT INTO queued_items (id, thread_id) VALUES (?, ?)", (QUEUE, THREAD))
        con_q.commit()
        con_q.close()

        con_s = sqlite3.connect(state_db)
        con_s.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT)")
        con_s.execute("INSERT INTO threads (id, rollout_path) VALUES (?, ?)", (THREAD, str(rollout)))
        con_s.commit()
        con_s.close()

        # >1.2 MiB active turn pushes task_started past the 1 MiB tail window.
        padding_line = json.dumps({
            "type": "response_item",
            "payload": {"type": "custom_tool_call_output", "output": "x" * 2048},
        }) + "\n"
        with rollout.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "event_msg", "payload": {"type": "task_started"}}) + "\n")
            for _ in range(650):
                fh.write(padding_line)
        self.assertGreater(rollout.stat().st_size, 1_200_000)

        env = self.env.copy()
        env.pop("TARGET_CODEX_ENDPOINT", None)
        env["TARGET_CODEX_HOME"] = str(receiver_home)
        res_busy = self.run_sender(None, "--queue", "--verify-pickup=1", env=env)
        p_busy = self.assert_status(res_busy, "queued", 0)
        self.assertEqual("still_queued_busy", p_busy.get("pickup"))

        # Appending task_complete at the tail immediately classifies the large rollout as idle.
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}) + "\n")
        res_idle = self.run_sender(None, "--queue", "--verify-pickup=1", env=env)
        p_idle = self.assert_status(res_idle, "queued", 0)
        self.assertEqual("still_queued_unloaded_or_idle", p_idle.get("pickup"))

    def test_steer_codex_auto_disarms_matching_codex_callback_and_unlinks_input(self):
        panes_dir = self.work / "panes-disarm-codex"
        cb_dir = panes_dir / "_callbacks"
        cb_dir.mkdir(parents=True)
        receiver_home = self.work / "codex-home-disarm"
        receiver_home.mkdir()
        caller_conv = "agy-conv-disarm-1"
        cb_file = cb_dir / f"session__{caller_conv}.json"
        cb_payload = json.dumps({
            "version": 1,
            "target": {"codex_thread": THREAD, "codex_home": str(receiver_home)},
            "sender_label": "agy (pane 0)",
            "armed_at": 4_102_444_800_000,
        })

        env = self.env.copy()
        env.pop("TARGET_CODEX_ENDPOINT", None)
        env.update({
            "TARGET_CODEX_HOME": str(receiver_home),
            "AGENT_PANES_DIR": str(panes_dir),
            "ANTIGRAVITY_CONVERSATION_ID": caller_conv,
        })

        # 1) --keep-callback keeps the caller's callback intact.
        cb_file.write_text(cb_payload, encoding="utf-8")
        res_keep = self.run_sender(None, "--queue", "--keep-callback", env=env)
        p_keep = self.assert_status(res_keep, "queued", 0)
        self.assertNotIn("callbacks_disarmed", p_keep)
        self.assertTrue(cb_file.exists())

        # 2) Explicit reply without --keep-callback auto-disarms matching codex_thread callback & unlinks input file.
        msg_file = self.work / "temp-to-codex.txt"
        msg_file.write_text("Round 2 ready for review", encoding="utf-8")
        env_no_msg = {k: v for k, v in env.items() if k != "MESSAGE"}
        res_disarm = self.run_sender(None, "--queue", "--unlink-input", str(msg_file), env=env_no_msg)
        p_disarm = self.assert_status(res_disarm, "queued", 0)
        self.assertEqual(1, p_disarm.get("callbacks_disarmed"))
        self.assertFalse(cb_file.exists())
        self.assertFalse(msg_file.exists())

        # 3) --unlink-input rejects invalid combinations without deleting any file.
        keep_file = self.work / "do-not-delete.txt"
        keep_file.write_text("safe", encoding="utf-8")
        res_bad = self.run_sender(None, "--check", "--unlink-input", str(keep_file), env=env_no_msg)
        self.assert_status(res_bad, "not_sent", 1)
        self.assertTrue(keep_file.exists())

    def test_callback_arm_failure_preserves_delivery_and_surfaces_in_json_and_quiet(self):
        # A regular file at <panes_dir>/_callbacks forces armAgentCallback to fail
        # deterministically across Linux, macOS, and Windows after delivery ack.
        blocked_panes = self.work / "panes-cb-blocked"
        blocked_panes.mkdir()
        (blocked_panes / "_callbacks").write_text("blocker", encoding="utf-8")

        receiver_home = self.work / "codex-home-cb-fail"
        receiver_home.mkdir()
        env = self.env.copy()
        env.update({
            "TARGET_CODEX_HOME": str(receiver_home),
            "AGENT_PANES_DIR": str(blocked_panes),
            "ANTIGRAVITY_CONVERSATION_ID": "agy-cb-fail-conv",
        })

        # 1) Live accepted delivery: JSON reports callback_armed=false + callback_error, exit 0.
        with WebSocketFixture("accept") as fixture:
            res_json = self.run_sender(fixture, "--auto", "--no-queue", "--arm-reply-self", env=env)
            payload = self.assert_status(res_json, "accepted", 0)
            self.assertIs(payload.get("callback_armed"), False)
            self.assertIsInstance(payload.get("callback_error"), str)
            self.assertTrue(payload["callback_error"].strip())

        # 2) Live accepted delivery in quiet mode (-q): reports cb=failed + cb_error, single line, exit 0.
        with WebSocketFixture("accept") as fixture:
            res_quiet = self.run_sender(fixture, "--auto", "--no-queue", "--arm-reply-self", "-q", env=env)
            self.assertEqual(0, res_quiet.returncode, res_quiet.stderr)
            self.assertEqual("", res_quiet.stderr)
            line = res_quiet.stdout.strip()
            self.assertEqual(1, len(line.splitlines()))
            self.assertIn("ok status=accepted", line)
            self.assertIn("cb=failed", line)
            self.assertNotIn("cb=armed", line)
            self.assertIn('cb_error="', line)
            self.assertNotIn(TEXT, line)

        # 3) Queued delivery in quiet mode (-q): reports cb=failed + cb_error without breaking status=queued.
        env_q = env.copy()
        env_q.pop("TARGET_CODEX_ENDPOINT", None)
        res_q_fail = self.run_sender(None, "--queue", "--arm-reply-self", "-q", env=env_q)
        self.assertEqual(0, res_q_fail.returncode, res_q_fail.stderr)
        self.assertEqual("", res_q_fail.stderr)
        q_line = res_q_fail.stdout.strip()
        self.assertEqual(1, len(q_line.splitlines()))
        self.assertIn("ok status=queued", q_line)
        self.assertIn(f"queue={QUEUE}", q_line)
        self.assertIn("cb=failed", q_line)
        self.assertNotIn("cb=armed", q_line)
        self.assertIn('cb_error="', q_line)
        self.assertNotIn(TEXT, q_line)

        # 4) Healthy quiet delivery still reports cb=armed with no failure tokens.
        healthy_panes = self.work / "panes-cb-ok"
        healthy_panes.mkdir()
        env_ok = env_q.copy()
        env_ok["AGENT_PANES_DIR"] = str(healthy_panes)
        res_q_ok = self.run_sender(None, "--queue", "--arm-reply-self", "-q", env=env_ok)
        self.assertEqual(0, res_q_ok.returncode, res_q_ok.stderr)
        self.assertEqual("", res_q_ok.stderr)
        ok_line = res_q_ok.stdout.strip()
        self.assertEqual(1, len(ok_line.splitlines()))
        self.assertIn("ok status=queued", ok_line)
        self.assertIn("cb=armed", ok_line)
        self.assertNotIn("cb=failed", ok_line)
        self.assertNotIn("cb_error=", ok_line)


if __name__ == "__main__":
    unittest.main()
