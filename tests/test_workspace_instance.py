"""Launcher reuse checks version and workspace identity. One live service per workspace."""
from contextlib import ExitStack, redirect_stdout
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from companion import aios
from system import __version__, instance
from system.__main__ import WorkspaceServer, serve
from system.engine import Engine
from system.store import uid


def fake_service(body):
    class Old(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Old)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    return server


class LauncherReuseTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (self.root / "system").mkdir()
        (self.root / "system" / "__init__.py").write_text(f'__version__ = "{__version__}"\n')
        self.home = self.root / "data"
        self.home.mkdir()
        stack.enter_context(patch.object(aios, "ROOT", self.root))
        stack.enter_context(patch.dict(os.environ, {"AIOS_HOME": str(self.home)}))
        self.out = stack.enter_context(redirect_stdout(io.StringIO()))
        self.show = stack.enter_context(patch.object(aios, "open_workspace"))
        self.run = stack.enter_context(patch.object(aios, "supervise", return_value=0))
        self.runtime = stack.enter_context(patch.object(aios, "prepare_runtime"))
        stack.enter_context(patch.object(aios, "environment", return_value="python"))

    def serve(self, body):
        server = fake_service(body)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def test_older_server_on_port_is_reported_and_left_running(self):
        port = self.serve({"app": "ai-os", "version": "0.7.0"})
        with self.assertRaisesRegex(RuntimeError, "0.7.0"):
            aios.start(port, False, confirm=lambda question: False)
        self.assertIn("0.7.0", self.out.getvalue())
        self.show.assert_not_called()
        self.run.assert_not_called()
        self.runtime.assert_not_called()
        self.assertTrue(aios.health(port))  # Never stopped.
        # The user may still choose to reconnect explicitly.
        self.assertEqual(aios.start(port, False, confirm=lambda question: True), 0)
        self.show.assert_called_once_with(port, False, monitor=False)

    def test_same_version_other_workspace_is_not_reused(self):
        (self.home / "workspace.id").write_text("cd" * 16)
        port = self.serve({"app": "ai-os", "version": __version__, "workspace": "ab" * 16})
        with self.assertRaisesRegex(RuntimeError, "different workspace"):
            aios.start(port, False, confirm=lambda question: False)
        self.show.assert_not_called()
        self.run.assert_not_called()

    def test_matching_version_and_workspace_reconnects(self):
        (self.home / "workspace.id").write_text("ab" * 16)
        port = self.serve({"app": "ai-os", "version": __version__, "workspace": "ab" * 16})
        asked = []
        self.assertEqual(aios.start(port, False, confirm=asked.append), 0)
        self.assertEqual(asked, [])
        self.show.assert_called_once_with(port, False, monitor=False)
        self.run.assert_not_called()

    def test_openssl_checked_before_large_download(self):
        with patch.object(aios, "health", return_value=False), patch.object(aios, "require_free"), \
                patch.object(aios, "crypto_problem", return_value="OpenSSL 3.5+ required"):
            with self.assertRaisesRegex(RuntimeError, "No download was started"):
                aios.start(8765, False)
        self.runtime.assert_not_called()
        self.run.assert_not_called()


@unittest.skipUnless(os.name == "posix", "The vault requires POSIX")
class SingleServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name) / "data"

    def approval(self, engine):
        job = engine.store.new_job(uid(), "Question", "openai")
        engine.store.update(job, "approval")
        return job

    def status(self, engine, job):
        with engine.store.connect() as db:
            return db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()["status"]

    def test_second_service_leaves_live_job_intact(self):
        first = instance.Lease(self.home, 4321)
        self.addCleanup(first.close)
        engine = Engine(self.home)
        job = self.approval(engine)
        with patch("system.__main__.Engine") as other:
            with self.assertRaises(instance.WorkspaceBusy) as caught:
                serve(0, str(self.home))
        other.assert_not_called()
        self.assertEqual(caught.exception.port, 4321)
        self.assertIn("4321", str(caught.exception))
        self.assertEqual(self.status(engine, job), "approval")
        self.assertEqual(aios.workspace_owner(self.home), 4321)
        self.assertEqual(instance.owner(self.home), 4321)
        identity = first.identity
        first.close()
        self.assertIsNone(aios.workspace_owner(self.home))
        # A real restart may recover afterwards, and keeps the same identity.
        with instance.Lease(self.home, 4322) as second:
            self.assertEqual(second.identity, identity)
            self.assertEqual(aios.read_identity(self.home), identity)

    def test_launcher_offers_running_port_for_the_same_workspace(self):
        lease = instance.Lease(self.home, 4321)
        self.addCleanup(lease.close)
        body = {"app": "ai-os", "version": __version__, "workspace": lease.identity}
        with ExitStack() as stack:
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(patch.dict(os.environ, {"AIOS_HOME": str(self.home)}))
            stack.enter_context(patch.object(aios, "health", return_value=False))
            stack.enter_context(patch.object(aios, "identify", return_value=body))
            stack.enter_context(patch.object(aios, "expected_version", return_value=__version__))
            show = stack.enter_context(patch.object(aios, "open_workspace"))
            run = stack.enter_context(patch.object(aios, "supervise"))
            with self.assertRaisesRegex(RuntimeError, "already open"):
                aios.start(8765, False, confirm=lambda question: False)
            show.assert_not_called()
            self.assertEqual(aios.start(8765, False, confirm=lambda question: True), 0)
            show.assert_called_once_with(4321, False, monitor=False)
            run.assert_not_called()

    def test_health_reports_version_and_opaque_workspace(self):
        with WorkspaceServer(0) as server:
            server.workspace = "ef" * 16
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
            try:
                client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                client.request("GET", "/api/health")
                body = json.loads(client.getresponse().read())
                client.close()
            finally:
                server.shutdown()
        self.assertEqual(body, {"app": "ai-os", "version": __version__, "workspace": "ef" * 16})


if __name__ == "__main__":
    unittest.main()
