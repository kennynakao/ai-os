"""Regression tests for system/cli_cloud.py process cleanup. No CLI, account or network."""

import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import cli_cloud

SLEEPER = [sys.executable, "-B", "-I", "-c", "import time; time.sleep(30)"]


class GroupKillFailureTests(unittest.TestCase):
    def _cancel_soon(self, cancel):
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)

    def _run_with_failing_killpg(self, error):
        cancel = threading.Event()
        self._cancel_soon(cancel)
        started = []
        real_popen = cli_cloud.subprocess.Popen

        def tracking_popen(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            started.append(child)
            return child

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(cli_cloud.subprocess, "Popen", tracking_popen), \
                patch.object(cli_cloud.os, "killpg", side_effect=error) as killpg:
            env = {"PATH": os.environ.get("PATH", "")}
            with self.assertRaises(InterruptedError):
                cli_cloud._run(SLEEPER, folder, env, cancel, timeout=20)
        self.assertTrue(killpg.called)
        self.assertEqual(len(started), 1)
        # The child was still killed and reaped, and its pipes closed.
        self.assertIsNotNone(started[0].returncode)
        self.assertTrue(started[0].stdout.closed)

    def test_eperm_from_killpg_keeps_cancellation_and_reaps_child(self):
        # macOS may answer killpg with EPERM; that must not replace
        # InterruptedError with an OSError ("could not start the CLI").
        self._run_with_failing_killpg(PermissionError(1, "Operation not permitted"))

    def test_missing_group_still_reaps_child(self):
        self._run_with_failing_killpg(ProcessLookupError(3, "No such process"))

    def test_timeout_message_survives_killpg_failure(self):
        cancel = threading.Event()
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(cli_cloud.os, "killpg", side_effect=PermissionError(1, "x")):
            env = {"PATH": os.environ.get("PATH", "")}
            with self.assertRaises(cli_cloud.CliError) as caught:
                cli_cloud._run(SLEEPER, folder, env, cancel, timeout=0.5)
        self.assertIn("timed out", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
