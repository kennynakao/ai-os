"""Test first install with a synthetic Ollama transport and no live registry."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import helper_setup as setup
from system import providers


class SetupTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ,
                           {"HOME": str(self.home), "OPENAI_API_KEY": "must-not-leave"}, clear=True))
        self.log = stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(setup, "_RETRY_DELAYS", (0, 0, 0, 0)))
        self.free = stack.enter_context(patch.object(setup, "_free", return_value=setup.MIN_FREE))
        self.transport = stack.enter_context(patch.object(providers._http, "open", side_effect=self._request))
        self.tags, self.show = [], {"capabilities": ["completion", "tools"]}
        self.attempts = self.unavailable = self.pulls = 0

    def _request(self, req, timeout):
        self.assertTrue(req.full_url.startswith("http://127.0.0.1:11434/api/"))
        self.assertNotIn("Authorization", req.headers)
        method = req.full_url.rsplit("/", 1)[-1]
        if method == "tags":
            self.assertIsNone(req.data)
            self.attempts += 1
            if self.attempts <= self.unavailable:
                raise OSError()
            result = dict(models=self.tags)
        elif method == "pull":
            self.assertEqual(json.loads(req.data), {"model": setup.MODEL, "stream": True})
            self.pulls += 1
            self.tags = [{"name": setup.MODEL}]
            return io.BytesIO(b'{"status":"pulling","completed":3,"total":4}\n{"status":"success"}\n')
        else:
            self.assertEqual(method, "show")
            self.assertEqual(json.loads(req.data), {"model": setup.MODEL})
            result = self.show
        return io.BytesIO(json.dumps(result).encode())

    def _run(self):
        helper = setup.start(self.home)
        helper.thread.join(3)
        self.assertFalse(helper.thread.is_alive())
        self.assertNotIn("must-not-leave", self.log.getvalue())
        return helper.status()

    def test_thread_start_failure_preserves_workspace_and_can_retry(self):
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("no threads")):
            helper = setup.start(self.home)
            self.assertEqual(helper.status()["state"], "failed")
            self.assertTrue(helper.retry())
            self.assertEqual(helper.status()["state"], "failed")
            self.assertEqual(self.pulls, 0)
        self.assertTrue(helper.retry())
        helper.thread.join(3)
        self.assertEqual(helper.status()["state"], "ready")
        self.assertEqual(self.pulls, 1)

    def test_new_install_then_restart_reuses_verified_model(self):
        status = self._run()
        self.assertEqual(status["state"], "ready")
        self.assertEqual(status["progress"], 100)
        self.assertIn("523 MB", self.log.getvalue())
        self.assertEqual(self._run()["state"], "ready")
        self.assertEqual(self.pulls, 1)
        self.free.assert_called_once_with(self.home)

    def test_guest_and_disabled_never_contact_ollama(self):
        # The guest only opens a TCP probe to its relay. No Ollama request is made.
        with patch.object(setup, "_relay_reachable", return_value=True):
            for env, state in [({"AIOS_GUEST": "1"}, "external"), ({"AIOS_HELPER_AUTO": "0"}, "disabled")]:
                with patch.dict(os.environ, env):
                    self.assertEqual(self._run()["state"], state)
        self.transport.assert_not_called()

    def test_missing_guest_relay_gives_specific_recovery(self):
        with patch.object(setup, "_relay_reachable", return_value=False) as probe, \
                patch.dict(os.environ, {"AIOS_GUEST": "1"}):
            status = self._run()
        self.assertEqual(status["state"], "unavailable")
        self.assertEqual(status["host"], "guest")
        self.assertIn("local-ollama.sh start", status["message"])
        self.assertIn("relay", status["message"])
        self.assertEqual(probe.call_count, len(setup._RETRY_DELAYS))
        self.transport.assert_not_called()

    def test_metered_and_offline_connections_skip_missing_but_use_installed(self):
        for flag in ("AIOS_OFFLINE", "AIOS_METERED"):
            with patch.dict(os.environ, {flag: "1"}):
                self.tags = []
                self.assertEqual(self._run()["state"], "deferred")
                self.tags = [{"name": setup.MODEL}]
                self.assertEqual(self._run()["state"], "ready")
        self.assertEqual(self.pulls, 0)

    def test_insufficient_space_and_volume_selection(self):
        self.free.return_value = setup.MIN_FREE - 1
        self.assertEqual(self._run()["state"], "deferred")
        self.assertEqual(self.pulls, 0)
        folder = self.home / ".runtime"
        (folder / "ollama").mkdir(parents=True)
        (folder / "ollama" / "ollama").touch()
        self.assertEqual(setup._volume(self.home), folder / "models")

    def test_service_startup_retry_then_offline_limit(self):
        self.unavailable = 2
        self.assertEqual(self._run()["state"], "ready")
        self.assertEqual(self.pulls, 1)
        self.unavailable = 100
        before = self.attempts
        self.assertEqual(self._run()["state"], "unavailable")
        self.assertEqual(self.attempts - before, 4)
        self.assertEqual(self.pulls, 1)

    def test_aliases_and_non_chat_models_never_replaced(self):
        self.tags = [{"name": setup.MODEL, "remote_model": "other"}]
        self.assertEqual(self._run()["state"], "failed")
        self.tags = [{"name": setup.MODEL}]
        self.show = {"remote_host": "https://untrusted.invalid"}
        self.assertEqual(self._run()["state"], "failed")
        self.show = {"capabilities": ["embedding"]}
        self.assertEqual(self._run()["state"], "failed")
        self.assertEqual(self.pulls, 0)

    def test_failed_pull_waits_for_next_launch(self):
        with patch.object(providers, "pull", side_effect=providers.ProviderError("private URL")) as pull:
            self.assertEqual(self._run()["state"], "failed")
            self.assertEqual(pull.call_count, 1)
            self.assertNotIn("private URL", self.log.getvalue())
        self.assertEqual(self._run()["state"], "ready")

    def test_background_worker_and_duplicate_launcher(self):
        started, release = threading.Event(), threading.Event()

        def slow_pull(name, emit, cancel):
            emit(dict(total=4, completed=3))
            started.set()
            release.wait(timeout=3)
            if cancel.is_set():
                raise InterruptedError()

        with patch.object(providers, "pull", side_effect=slow_pull) as pull:
            helper = setup.start(self.home)
            try:
                self.assertTrue(started.wait(timeout=2))
                self.assertEqual(helper.status()["progress"], 75)
                self.assertEqual(self._run()["state"], "external")
                self.assertEqual(pull.call_count, 1)
                helper.close()
            finally:
                release.set()
                helper.thread.join(3)
            self.assertEqual(helper.status()["state"], "deferred")
