"""Companion tests. No real SSH, browser or AI service is required."""

import argparse
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from companion import aios


class CompanionTests(unittest.TestCase):
    def setUp(self):
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def test_validate_destination_and_ports(self):
        for value in ["-oProxyCommand=hi", "pi@-host", "root@pi;date", "my host", ""]:
            with self.assertRaises(argparse.ArgumentTypeError):
                aios.destination(value)
        for value in ["0", "65536", "-1", "port"]:
            with self.assertRaises(argparse.ArgumentTypeError):
                aios.port(value)
        self.assertEqual(aios.destination("dev@raspberrypi.local"), "dev@raspberrypi.local")

    def test_tunnel_is_loopback_only(self):
        with patch.object(aios, "require_free"), patch.object(aios, "supervise") as run:
            aios.main(["connect", "pi-home", "--no-browser"])
        command, number, browser = run.call_args.args
        self.assertEqual(command[-2:], ["--", "pi-home"])
        self.assertIn("127.0.0.1:8766:127.0.0.1:8765", command)
        self.assertIn("ExitOnForwardFailure=yes", command)
        self.assertTrue(run.call_args.kwargs["remote"])
        self.assertEqual(number, 8766)
        self.assertFalse(browser)

    def test_pi_shell(self):
        with patch("subprocess.call") as call:
            aios.main(["shell", "--pi", "dev@pi"])
        command = call.call_args.args[0]
        self.assertEqual(command[-2], "dev@pi")
        self.assertIn("/opt/ai-os/.venv/bin/activate", command[-1])

    def test_blocks_occupied_port(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen(1)
            with self.assertRaises(RuntimeError):
                aios.require_free(other.getsockname()[1])

    @unittest.skipUnless(os.name == "posix", "POSIX socket semantics")
    def test_restart_after_serving_request(self):
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            listener.listen(1)
            with socket.create_connection(listener.getsockname(), timeout=2) as client:
                connection, _ = listener.accept()
                connection.close()
                self.assertEqual(client.recv(1), b"")
        aios.require_free(port)

    def test_reuse_workspace(self):
        ident = "ab" * 16
        with (
            patch.object(aios, "health", return_value=True),
            patch.object(aios, "identify", return_value={
                "app": "ai-os", "version": aios.expected_version(), "workspace": ident}),
            patch.object(aios, "read_identity", return_value=ident),
            patch.object(aios, "supervise") as run,
            patch.object(aios, "open_workspace") as show,
        ):
            self.assertEqual(aios.main([]), 0)
        run.assert_not_called()
        show.assert_called_once_with(8765, True, monitor=False)

    def test_runtime_failure_keeps_local_workspace_available(self):
        with (
            patch.object(aios, "health", return_value=False),
            patch.object(aios, "workspace_owner", return_value=None),
            patch.object(aios, "crypto_problem", return_value=None),
            patch.object(aios, "require_free"),
            patch.object(aios, "environment", return_value="python"),
            patch("os.access", return_value=True),
            patch(
                "subprocess.run", side_effect=subprocess.CalledProcessError(1, "ollama")
            ) as start,
            patch.object(aios, "supervise") as run,
        ):
            aios.main(["start", "--no-browser"])
        self.assertEqual(start.call_args.args[0][-1], "start")
        self.assertIn("system", run.call_args.args[0])
        self.assertFalse(run.call_args.args[2])

    def test_environment_is_scoped_and_custom_home_respected(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(aios, "ROOT", Path(folder)),
            patch.dict(os.environ),
        ):
            os.environ.pop("AIOS_HOME", None)
            (Path(folder) / ".venv").mkdir()
            with self.assertRaises(RuntimeError):
                aios.environment()
            self.assertEqual(os.environ["AIOS_HOME"], str(Path(folder) / ".runtime" / "data"))
            os.environ["AIOS_HOME"] = folder
            with self.assertRaises(RuntimeError):
                aios.environment()
            self.assertEqual(os.environ["AIOS_HOME"], folder)
