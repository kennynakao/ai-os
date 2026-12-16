"""Keep the direct workspace and guest browser launchers independent."""
from contextlib import redirect_stdout
from pathlib import Path
import io
from tempfile import TemporaryDirectory
import subprocess
import unittest
from unittest.mock import patch

from companion import aios


class DirectTest(unittest.TestCase):
    def test_chrome_app_uses_local_route_and_can_be_suppressed(self):
        with patch.object(aios, "health", return_value=True), \
             patch.object(aios, "identify", return_value={"version": aios.expected_version(), "workspace": "1"*32}), \
             patch.object(aios, "read_identity", return_value="1"*32), \
             patch.object(aios.sys, "platform", "darwin"), \
             patch.object(Path, "is_file", return_value=True), \
             patch.object(subprocess, "Popen") as proc, redirect_stdout(io.StringIO()):
            aios.main(["start", "--chrome", "--port", "18765", "--no-browser"])
            proc.assert_not_called()
            aios.main(["start", "--chrome", "--port", "18765"])
            self.assertEqual(proc.call_args.args[0], [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "--app=http://127.0.0.1:18765/",
            ])

    def test_monitor_command_reuses_server_and_respects_no_browser(self):
        with patch.object(aios, "health", return_value=True), \
             patch.object(aios, "identify", return_value={"version": aios.expected_version(), "workspace": "1"*32}), \
             patch.object(aios, "read_identity", return_value="1"*32), \
             patch.object(aios.webbrowser, "open", return_value=True) as show, \
             redirect_stdout(io.StringIO()) as output:
            aios.main(["start", "--monitor", "--port", "18685", "--no-browser"])
            show.assert_not_called()
            self.assertIn("http://127.0.0.1:18685/monitor", output.getvalue())
            aios.main(["start", "--monitor"])
            show.assert_called_once_with("http://127.0.0.1:8765/monitor")

    def test_external_venv_copies_python(self):
        with TemporaryDirectory() as root, patch.object(aios, "ROOT", Path(root)), \
             patch.dict(aios.os.environ), redirect_stdout(io.StringIO()):
            (Path(root) / "PORTABLE.json").write_text("{}")
            python = aios.environment()
            self.assertFalse(python.is_symlink())
            subprocess.run([str(python), "-B", "-c", "import sqlite3, venv"], check=True)
