"""Stop must interrupt a stalled provider stream promptly.

A synthetic HTTP server on a temporary loopback port sends the first chunk
and then stalls. No Ollama, credentials, user files or outside network.
"""

import io
import json
import os
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from system import providers as p

MODEL = "qwen2.5:0.5b"
PROMPT = [{"role": "user", "content": "Hello"}]
FAST = 2.0  # Generous bound. Without the fix these calls block for minutes.


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.mode = "stall_body"
        self.release = threading.Event()
        self.disconnected = threading.Event()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self._route()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self._route()

    def _send(self, kind, body=b""):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def _stall(self):
        """Hold the connection like a slow model, noticing when the client leaves."""
        self.connection.settimeout(0.02)
        deadline = time.monotonic() + 15
        while not self.server.release.is_set() and time.monotonic() < deadline:
            try:
                if self.connection.recv(1) == b"":
                    break
            except socket.timeout:
                continue
            except OSError:
                break
        else:
            return
        self.server.disconnected.set()

    def _route(self):
        mode, path = self.server.mode, self.path
        try:
            if path.endswith("/tags"):
                self._send("application/json", json.dumps(
                    {"models": [{"name": MODEL, "size": 1, "digest": "sha256:test"}]}).encode())
            elif path.endswith("/show"):
                self._send("application/json", json.dumps({"capabilities": ["completion"]}).encode())
            elif mode == "stall_headers":
                self._stall()
            elif path.endswith("/chat"):
                first = {"message": {"content": "Hel"}}
                if mode == "complete":
                    last = {"message": {"content": "lo"}, "done": True, "done_reason": "stop"}
                    self._send("application/x-ndjson",
                               json.dumps(first).encode() + b"\n" + json.dumps(last).encode() + b"\n")
                    return
                self._send("application/x-ndjson", json.dumps(first).encode() + b"\n")
                self._stall()
            elif path.endswith("/pull"):
                self._send("application/x-ndjson",
                           b'{"status": "pulling", "completed": 1, "total": 10}\n')
                self._stall()
            elif path.endswith("/responses"):
                event = {"type": "response.output_text.delta", "delta": "Hi"}
                self._send("text/event-stream", b"data: " + json.dumps(event).encode() + b"\n\n")
                self._stall()
        except OSError:
            pass


def _watchers():
    return [t for t in threading.enumerate() if t.name == "provider-cancel" and t.is_alive()]


class _OnlyIsSet:
    """Duck-typed cancel flag, like helper_setup._Either."""

    def __init__(self):
        self.flag = False

    def is_set(self):
        return self.flag

    def set(self):
        self.flag = True


class StalledStreamCancelTests(unittest.TestCase):
    def setUp(self):
        self.server = _Server()
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                         daemon=True).start()
        self.addCleanup(self._close)
        base = "http://127.0.0.1:%d/" % self.server.server_address[1]
        for target in (
            patch.object(p, "_OLLAMA", base + "api/"),
            patch.dict(p._CLOUD, {"openai": (base + "v1/responses", "test-model")}),
            patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}),
            patch.dict(p._CAPS, clear=True),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.cancel = threading.Event()
        self.cancelled_at = None
        self.parts = []

    def _close(self):
        self.server.release.set()
        self.server.shutdown()
        self.server.server_close()

    def _stop_later(self, delay=0.2):
        def fire():
            self.cancelled_at = time.monotonic()
            self.cancel.set()
        timer = threading.Timer(delay, fire)
        timer.daemon = True
        timer.start()
        self.addCleanup(timer.cancel)

    def _emit(self, part):
        self.parts.append(part)
        if len(self.parts) == 1:
            self._stop_later()

    def _run(self, call):
        """Run in a worker so a regression fails the test rather than hanging it."""
        outcome = {}

        def work():
            try:
                outcome["value"] = call()
            except BaseException as exc:  # Reported to the test thread.
                outcome["error"] = exc
            outcome["end"] = time.monotonic()

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(FAST + 1)
        self.assertFalse(worker.is_alive(), "Stop did not interrupt the stalled stream.")
        return outcome

    def _assert_cancelled(self, outcome):
        self.assertIsInstance(outcome.get("error"), InterruptedError, outcome)
        self.assertIsNotNone(self.cancelled_at)
        self.assertLess(outcome["end"] - self.cancelled_at, FAST)
        # The synthetic server also observes a disconnect.
        self.assertTrue(self.server.disconnected.wait(FAST))
        self.assertEqual(_watchers(), [])

    def test_local_stream_stalled_after_first_token(self):
        outcome = self._run(lambda: p.chat(MODEL, PROMPT, True, self._emit, self.cancel))
        self.assertEqual(self.parts, ["Hel"])
        self._assert_cancelled(outcome)

    def test_local_buffered_with_tick_stalled(self):
        outcome = self._run(lambda: p.chat(MODEL, PROMPT, False, self._emit, self.cancel,
                                           tick=lambda: self._emit("")))
        self.assertEqual(self.parts[:1], [""])
        self._assert_cancelled(outcome)

    def test_local_stall_before_headers(self):
        self.server.mode = "stall_headers"
        self._stop_later(0.3)
        outcome = self._run(lambda: p.chat(MODEL, PROMPT, True, self._emit, self.cancel))
        self.assertEqual(self.parts, [])
        self._assert_cancelled(outcome)

    def test_cloud_stream_stalled(self):
        outcome = self._run(lambda: p.chat("openai", PROMPT, True, self._emit, self.cancel))
        self.assertEqual(self.parts, ["Hi"])
        self._assert_cancelled(outcome)

    def test_pull_stalled(self):
        outcome = self._run(lambda: p.pull(MODEL, self._emit, self.cancel))
        self.assertEqual(self.parts, [{"status": "pulling", "completed": 1, "total": 10}])
        self._assert_cancelled(outcome)

    def test_duck_typed_cancel_flag(self):
        self.cancel = _OnlyIsSet()
        outcome = self._run(lambda: p.pull(MODEL, self._emit, self.cancel))
        self._assert_cancelled(outcome)

    def test_completed_stream_is_untouched(self):
        self.server.mode = "complete"
        outcome = self._run(lambda: p.chat(MODEL, PROMPT, True, self.parts.append, self.cancel))
        self.assertEqual(outcome.get("value"), "Hello", outcome)
        self.assertEqual(self.parts, ["Hel", "lo"])
        self.assertEqual(_watchers(), [])

    def test_unrelated_eof_is_not_reported_as_cancel(self):
        # A provider that drops the stream without Stop stays a ProviderError.
        self.server.mode = "stall_body"
        threading.Timer(0.2, self.server.release.set).start()
        outcome = self._run(lambda: p.chat(MODEL, PROMPT, True, self.parts.append, self.cancel))
        self.assertIsInstance(outcome.get("error"), p.ProviderError, outcome)
        self.assertEqual(_watchers(), [])


class WatchBoundaryTests(unittest.TestCase):
    def test_uncancellable_local_calls_start_no_watcher(self):
        with patch.object(p._http, "open", return_value=io.BytesIO(b'{"models": []}')), \
                patch.object(p, "_Watch", side_effect=AssertionError("watcher started")):
            self.assertTrue(p.inventory()["online"])

    def test_non_socket_fake_with_cancel(self):
        cancel = threading.Event()
        body = io.BytesIO(b'{"status": "pulling"}\n{"status": "pulling"}\n')

        def emit(item):
            cancel.set()

        with patch.object(p._http, "open", return_value=body):
            with self.assertRaises(InterruptedError):
                p.pull(MODEL, emit, cancel)
        self.assertEqual(_watchers(), [])

    def test_no_thread_available_keeps_chunk_boundary_cancel(self):
        cancel = threading.Event()
        body = io.BytesIO(b'{"status": "pulling"}\n{"status": "success"}\n')
        with patch.object(p._http, "open", return_value=body), \
                patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")):
            p.pull(MODEL, lambda item: None, cancel)
            body = io.BytesIO(b'{"status": "pulling"}\n{"status": "pulling"}\n')
            with patch.object(p._http, "open", return_value=body), self.assertRaises(InterruptedError):
                p.pull(MODEL, lambda item: cancel.set(), cancel)

    def test_cancel_during_connect_does_not_send_a_body(self):
        cancel = threading.Event()
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        attempts = []

        def connect(connection):
            attempts.append(connection)
            connection.sock = left
            cancel.set()

        with patch.object(p.HTTPConnection, "connect", connect):
            with self.assertRaises(InterruptedError):
                p.pull(MODEL, self.fail, cancel)
        self.assertEqual(len(attempts), 1)
        right.settimeout(1)
        self.assertEqual(right.recv(1), b"")
        self.assertEqual(_watchers(), [])

    def test_stop_is_idempotent_and_never_fires_afterwards(self):
        cancel = threading.Event()
        watch = p._Watch(cancel)
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        watch.attach(left)
        self.assertFalse(watch.stop())
        cancel.set()
        time.sleep(p._Watch.POLL * 3)
        self.assertFalse(watch.stop())
        right.sendall(b"x")
        self.assertEqual(left.recv(1), b"x")  # Still open: no late shutdown.
        self.assertEqual(_watchers(), [])


if __name__ == "__main__":
    unittest.main()
