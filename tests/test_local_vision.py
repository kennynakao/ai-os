"""Engine to disposable loopback Ollama. No live models, keys or downloads."""
import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
import zlib

from system import cli_cloud, cli_image, compute, providers
from system.engine import Engine


MODEL = "test-local:vision"
CAPS = ["completion", "vision"]
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="


class Ollama(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        size = int(self.headers.get("Content-Length", "0"))
        data = json.loads(self.rfile.read(size)) if size else None
        self.server.requests.append((self.path, data))
        if self.path == "/api/tags":
            result = {"models": self.server.models}
        elif self.path == "/api/ps":
            result = {"models": []}
        elif self.path == "/api/show":
            result = self.server.meta
        elif self.path == "/api/chat":
            result = self.server.reply
        else:
            self.send_error(404)
            return
        raw = json.dumps(result).encode() + b"\n"
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_POST = do_GET


class LocalVisionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        server = self.server = HTTPServer(("127.0.0.1", 0), Ollama)
        self.addCleanup(server.server_close)
        server.models = [dict(name=MODEL, digest="unique", size=100),
                         dict(name="other", capabilities=["completion"], size=50)]
        server.meta = dict(capabilities=CAPS)
        server.reply = dict(done=True, message=dict(content="Stub reply"))
        server.requests = []
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        for context in (
            patch.dict(os.environ, {"AIOS_KEY_DIR": directory.name + "/keys"}, clear=True),
            patch.dict(providers._CAPS, clear=True),
            patch.object(providers, "_OLLAMA", f"http://127.0.0.1:{server.server_port}/api/"),
            patch.object(providers, "_key", return_value=None),
            patch.object(cli_cloud, "executable", return_value=None),
            patch.object(compute, "hardware", return_value=dict(cpu_count=8, thermal="nominal",
                         ram_total=8 << 30, ram_available=7 << 30, temp_c=None, source="test")),
        ):
            context.start()
            self.addCleanup(context.stop)
        engine = self.engine = Engine(Path(directory.name) / "workspace")
        self.addCleanup(engine.workflows.close)
        engine._start = lambda job: engine._run(job, engine.active[job])

    def chats(self):
        return [body for path, body in self.server.requests if path == "/api/chat"]

    def test_current_image_only_and_lost_receipt_recovery(self):
        app = self.engine
        self.assertEqual(app.inventory()["models"][0]["capabilities"], CAPS)
        body = dict(model=MODEL, prompt="Describe it", image=PNG, request_id="a"*32)
        ref = app.submit(body)
        row, = app.messages(ref["chat"])
        self.assertEqual(row["answer"], "Stub reply", row["reason"])
        self.assertNotIn(PNG, json.dumps(app.sync({"chat": ref["chat"]})))
        first, = self.chats()
        self.assertEqual(first["messages"], [dict(role="user", content="Describe it", images=[PNG])])
        self.assertIs(first["truncate"], False)
        self.assertEqual(first["model"], MODEL)
        app.submit(dict(model=MODEL, prompt="And now?", chat=ref["chat"]))
        self.assertNotIn(PNG, json.dumps(self.chats()[1]))
        self.server.models = []
        app.inventory(True)
        self.assertEqual(app.submit(body), ref)
        self.assertEqual(len(self.chats()), 2)

    def test_no_auto_text_only_or_unavailable_model(self):
        with self.assertRaisesRegex(ValueError, "one PNG"):
            self.engine.submit(dict(model=MODEL, prompt="Describe", images=[PNG]))
        for model in ("auto", "search", "offline", "other", "missing", "openai", "anthropic"):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "vision"):
                self.engine.submit(dict(model=model, prompt="Describe", image=PNG))
        self.assertFalse(self.engine.store.state()["jobs"])
        self.assertFalse(self.chats())

    def test_changed_model_rechecked_before_any_message(self):
        app = self.engine
        inventory = app.inventory()
        app.inventory = lambda: inventory
        for meta in (dict(capabilities=["completion"]), {}, dict(capabilities="vision"),
                     dict(capabilities=CAPS, remote_model="other")):
            self.server.meta = meta
            ref = app.submit(dict(model=MODEL, prompt="sensitive question", image=PNG))
            self.assertEqual(app.messages(ref["chat"])[0]["status"], "failed")
        self.assertFalse(self.chats())
        self.assertNotIn(PNG, repr(self.server.requests))
        self.assertNotIn("sensitive question", repr(self.server.requests))

    def test_ollama_failure_does_not_retry_as_text_or_cloud(self):
        self.server.reply = dict(error="private server error")
        with patch.object(providers, "_cloud_request") as api, patch.object(cli_cloud, "generate") as cli:
            ref = self.engine.submit(dict(model=MODEL, prompt="Describe", image=PNG))
            row, = self.engine.messages(ref["chat"])
            self.assertEqual(row["status"], "failed")
            self.assertNotIn("private server error", row["reason"])
            self.assertEqual(len(self.chats()), 1)
            api.assert_not_called()
            cli.assert_not_called()

    def test_provider_rejects_cloud_or_nested_attachments(self):
        message = dict(role="user", content="Describe")
        for provider in ("openai", "anthropic", "codex-cli", "claude-cli"):
            with self.assertRaises(providers.ProviderError):
                providers.chat(provider, [message], False, None, threading.Event(), image=cli_image.parse(PNG))
        with self.assertRaises(providers.ProviderError):
            providers.chat(MODEL, [dict(message, images=[PNG])], False, None, threading.Event())
        self.assertFalse(self.server.requests)

    def test_limits_precede_local_request(self):
        raw = bytearray(base64.b64decode(PNG))
        struct.pack_into(">I", raw, 16, 4097)
        struct.pack_into(">I", raw, 29, zlib.crc32(raw[12:29]))
        for value in (base64.b64encode(raw).decode(), "A"*(cli_image.MAX_BASE64+1)):
            with self.assertRaisesRegex(ValueError, "PNG"):
                self.engine.submit(dict(model=MODEL, prompt="Describe", image=value))
        self.assertFalse(self.chats())
