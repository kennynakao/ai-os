"""Mac and Linux selection clients. No users' files, clipboard or browsers are used."""

import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from companion import aios, ask
from system import __version__
from system.__main__ import WorkspaceServer

IDENT = "ab" * 16
KEY = b'{"id":"0123456789abcdef0123456789abcdef"}'


def body(version=__version__, workspace=IDENT):
    health = {"app": "ai-os", "version": version}
    if workspace:
        health["workspace"] = workspace
    return health


class AskCompanionTests(unittest.TestCase):
    def test_command_line_handoff_keeps_paths_out_of_workspace_and_text_out_of_url(self):
        with tempfile.TemporaryDirectory() as folder, WorkspaceServer(0) as server:
            server.engine = object()  # The handoff can never import or submit a message.
            server.workspace = IDENT
            server_port = server.server_port
            item = Path(folder) / "A friend's note.md"
            item.write_bytes("Morning ☀️\r\n".encode("utf-8-sig"))
            home = Path(folder) / "home"
            home.mkdir()
            env = dict(os.environ, AIOS_HOME=str(home))
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                cmd = [sys.executable, "-B", str(aios.ROOT / "companion" / "aios.py"),
                       "ask", "--port", str(server_port), "--no-browser", "--stdin", "--", str(item)]
                # Another workspace on this port gets nothing.
                refused = subprocess.run(cmd, input=b"secret", capture_output=True,
                                         timeout=10, env=env)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(b"different workspace", refused.stderr)
                self.assertIn(b"Nothing was sent", refused.stderr)
                self.assertFalse(refused.stdout)
                (home / "workspace.id").write_text(IDENT, "ascii")
                result = subprocess.run(cmd, input="Compare 星".encode(), check=True,
                                        capture_output=True, timeout=10, env=env)
                self.assertFalse(result.stderr)
                url = result.stdout.decode().strip()
                self.assertRegex(url, rf"^http://127\.0\.0\.1:{server_port}/#handoff/[0-9a-f]{{32}}$")
                key = url.rsplit("/", 1)[-1]
                self.assertEqual(server.handoffs.take(key), {
                    "text": "Compare 星",
                    "files": [{"name": item.name, "text": "Morning ☀️\r\n"}],
                })
            finally:
                server.shutdown()
                thread.join(5)

    def test_rejects_invalid_input_before_contacting_workspace(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ask, "identify") as health:
            path = Path(folder) / "movie"
            for data in (b"\x00", b"\xff", b"  ", b"a" * 250_001):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    ask.handoff([path])
            path.write_text("valid")
            for paths in ([path] * 5, [folder], [path, Path(folder) / "missing"]):
                with self.assertRaises(ValueError):
                    ask.handoff(paths)
            if os.name == "posix":
                alias = Path(folder) / "shortcut"
                alias.symlink_to(path)
                with self.assertRaises(ValueError):
                    ask.handoff([alias])
            for text in ("", " ", "a\0b", "🌊" * 6001):
                with self.assertRaises(ValueError):
                    ask.handoff(text=text)
            for data in (b"\xff", b"x" * 50_000):
                with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data))):
                    with self.assertRaises(RuntimeError):
                        aios.main(["ask", "--stdin"])
            health.assert_not_called()

    def test_unrecognized_local_service_gets_no_selection(self):
        with patch.object(ask.http.client, "HTTPConnection") as connection:
            server = connection.return_value
            server.getresponse.return_value.status = 200
            server.getresponse.return_value.read.return_value = b'{"app":"different"}'
            with self.assertRaises(RuntimeError):
                ask.handoff(text="local draft")
            server.request.assert_called_once_with("GET", "/api/health")
            server.close.assert_called_once()

    def test_rejects_redirect_and_injected_link(self):
        with patch.object(ask, "identify", return_value=body()), \
                patch.object(ask.http.client, "HTTPConnection") as connection:
            for status, payload in [(307, b'{"id":"0123456789abcdef0123456789abcdef"}'),
                                    (200, b'{"id":"//example.com"}'), (200, b'{')]:
                connection.reset_mock()
                response = connection.return_value.getresponse.return_value
                response.status = status
                response.read.return_value = payload
                with self.assertRaises(RuntimeError):
                    ask.handoff(text="draft")
                connection.assert_called_once_with("127.0.0.1", 8765, timeout=5)
                self.assertEqual(connection.return_value.request.call_count, 1)
                connection.return_value.close.assert_called_once()

    def test_finder_starts_visible_service_only_if_needed_and_opens_review_url(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.dict(os.environ, {"AIOS_HOME": home}), \
                patch.object(sys, "platform", "darwin"), patch.object(aios, "require_free"), \
                patch.object(aios, "health", return_value=True), patch.object(subprocess, "run") as run, \
                patch.object(ask, "identify", side_effect=[None, body(), body()]), \
                patch.object(ask.http.client, "HTTPConnection") as connection:
            Path(home, "workspace.id").write_text(IDENT, "ascii")
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = KEY
            for _ in range(2):
                aios.main(["ask", "--finder", "--", str(aios.ROOT / "README.md")])
            service = aios.ROOT / "companion" / "Start Service.command"
            self.assertTrue(service.is_file())
            launch = ["/usr/bin/open", "-a", "Terminal", str(service)]
            show = ["/usr/bin/open", "http://127.0.0.1:8765/#handoff/0123456789abcdef0123456789abcdef"]
            self.assertEqual([call.args[0] for call in run.call_args_list], [launch, show, show])

    def _local_ask(self, health, *argv, owner=None):
        """Run aios ask against a mocked service. Returns the mocked connection class."""
        with tempfile.TemporaryDirectory() as home, \
                patch.dict(os.environ, {"AIOS_HOME": home}), \
                patch.object(aios, "workspace_owner", return_value=owner), \
                patch.object(ask, "identify", side_effect=health), \
                patch.object(ask.http.client, "HTTPConnection") as connection, \
                patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"selected"))), \
                patch("builtins.print"):
            Path(home, "workspace.id").write_text(IDENT, "ascii")
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = KEY
            try:
                aios.main(["ask", "--stdin", "--no-browser", *argv])
            finally:
                self.connection = connection
        return connection

    def test_local_ask_refuses_older_or_other_workspace_without_sending(self):
        cases = [
            (body(version="0.0.1"), "runs AI OS 0.0.1"),
            ({"app": "ai-os"}, "older version"),
            (body(workspace="cd" * 16), "different workspace"),
            (body(workspace=None), "different workspace"),
        ]
        for health, reason in cases:
            with self.subTest(health=health):
                with self.assertRaisesRegex(RuntimeError, reason) as caught:
                    self._local_ask([health])
                self.assertIn("Nothing was sent", str(caught.exception))
                self.assertIn("--remote", str(caught.exception))
                self.connection.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "open on port 9001. Retry with --port 9001"):
            self._local_ask([body(workspace="cd" * 16)], owner=9001)
        self.connection.assert_not_called()

    def test_local_ask_sends_to_matching_service(self):
        connection = self._local_ask([body()])
        connection.assert_called_once_with("127.0.0.1", 8765, timeout=5)
        self.assertEqual(connection.return_value.request.call_args.args[:2], ("POST", "/api/handoff"))

    def test_finder_rechecks_service_after_starting_it(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.dict(os.environ, {"AIOS_HOME": home}), \
                patch.object(sys, "platform", "darwin"), \
                patch.object(aios, "start_for_finder") as start, \
                patch.object(ask, "identify", side_effect=[None, body(workspace="cd" * 16)]), \
                patch.object(ask.http.client, "HTTPConnection") as connection:
            Path(home, "workspace.id").write_text(IDENT, "ascii")
            with self.assertRaisesRegex(RuntimeError, "different workspace.*Nothing was sent"):
                aios.main(["ask", "--finder", "--", str(aios.ROOT / "README.md")])
            start.assert_called_once_with(8765)
            connection.assert_not_called()
        with patch.object(ask, "identify", side_effect=[None, None]), \
                patch.object(ask.http.client, "HTTPConnection") as connection:
            with self.assertRaisesRegex(RuntimeError, "Nothing was sent"):
                ask.handoff(text="draft", start_service=lambda _port: None)
            connection.assert_not_called()

    def test_remote_tunnel_and_linux_desktop_skip_local_identity(self):
        pi = body(version="0.0.1", workspace="cd" * 16)
        for argv, number in ((["--remote", "--port", "9100"], 9100), (["--port", "8766"], 8766)):
            with self.subTest(argv=argv):
                connection = self._local_ask([pi], *argv)
                connection.assert_called_once_with("127.0.0.1", number, timeout=5)
        # The standalone Linux client passes no verifier and keeps app-only recognition.
        with patch.object(ask, "identify", return_value={"app": "ai-os"}), \
                patch.object(ask.http.client, "HTTPConnection") as connection:
            connection.return_value.getresponse.return_value.status = 200
            connection.return_value.getresponse.return_value.read.return_value = KEY
            self.assertTrue(ask.handoff(text="draft").endswith("/#handoff/0123456789abcdef0123456789abcdef"))
