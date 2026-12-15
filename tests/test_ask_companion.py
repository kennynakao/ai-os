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
from system.__main__ import WorkspaceServer


class AskCompanionTests(unittest.TestCase):
    def test_command_line_handoff_keeps_paths_out_of_workspace_and_text_out_of_url(self):
        with tempfile.TemporaryDirectory() as folder, WorkspaceServer(0) as server:
            server.engine = object()  # The handoff can never import or submit a message.
            server_port = server.server_port
            item = Path(folder) / "A friend's note.md"
            item.write_bytes("Morning ☀️\r\n".encode("utf-8-sig"))
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                cmd = [sys.executable, "-B", str(aios.ROOT / "companion" / "aios.py"),
                       "ask", "--port", str(server_port), "--no-browser", "--stdin", "--", str(item)]
                result = subprocess.run(cmd, input="Compare 星".encode(), check=True,
                                        capture_output=True, timeout=10)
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
        with tempfile.TemporaryDirectory() as folder, patch.object(ask, "health") as health:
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
        with patch.object(ask, "health", return_value=True), \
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
        with patch.object(sys, "platform", "darwin"), patch.object(aios, "require_free"), \
                patch.object(aios, "health", return_value=True), patch.object(subprocess, "run") as run, \
                patch.object(ask, "health", side_effect=[False, True]), \
                patch.object(ask.http.client, "HTTPConnection") as connection:
            response = connection.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"id":"0123456789abcdef0123456789abcdef"}'
            for _ in range(2):
                aios.main(["ask", "--finder", "--", str(aios.ROOT / "README.md")])
            service = aios.ROOT / "companion" / "Start Service.command"
            self.assertTrue(service.is_file())
            launch = ["/usr/bin/open", "-a", "Terminal", str(service)]
            show = ["/usr/bin/open", "http://127.0.0.1:8765/#handoff/0123456789abcdef0123456789abcdef"]
            self.assertEqual([call.args[0] for call in run.call_args_list], [launch, show, show])
