"""First launch setup and Library share one transfer per model and host. No live Ollama."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from system import helper_setup as setup
from system import providers
from system.__main__ import _show_in_library
from system.engine import Engine


class SharedDownloadTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        env = {"HOME": str(self.home)}
        if os.environ.get("AIOS_LIBCRYPTO"):
            env["AIOS_LIBCRYPTO"] = os.environ["AIOS_LIBCRYPTO"]
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(setup, "_RETRY_DELAYS", (0, 0, 0, 0)))
        self.free = stack.enter_context(patch.object(setup, "_free", return_value=setup.MIN_FREE))
        stack.enter_context(patch.object(providers._http, "open", side_effect=self._request))
        self.tags = []
        self.started, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)
        self.pull = stack.enter_context(patch.object(providers, "pull", side_effect=self._pull))
        self.engine = Engine(self.home / "data")
        self.listener = _show_in_library(self.engine)
        setup.DOWNLOADS.listen(self.listener)
        self.addCleanup(setup.DOWNLOADS.unlisten, self.listener)

    def _request(self, req, timeout):
        method = req.full_url.rsplit("/", 1)[-1]
        if method == "tags":
            return io.BytesIO(json.dumps({"models": self.tags}).encode())
        self.assertEqual(method, "show")
        return io.BytesIO(json.dumps({"capabilities": ["completion"]}).encode())

    def _pull(self, name, emit, cancel):
        emit({"status": "pulling", "completed": 3, "total": 4})
        self.started.set()
        while not self.release.wait(0.02):
            if cancel.is_set():
                raise InterruptedError()
        if cancel.is_set():
            raise InterruptedError()
        self.tags = [{"name": name}]
        emit({"status": "success", "completed": 4, "total": 4})

    def status(self, job):
        with self.engine.store.connect() as db:
            return db.execute("SELECT status, reason FROM jobs WHERE id=?", (job,)).fetchone()

    def downloads(self):
        with self.engine.store.connect() as db:
            return [r["id"] for r in db.execute("SELECT id FROM jobs WHERE kind='download'")]

    def settle(self, helper=None):
        deadline = time.monotonic() + 5
        while self.engine.active and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(self.engine.active)
        if helper:
            helper.thread.join(5)
            self.assertFalse(helper.thread.is_alive())
        self.assertIsNone(setup.DOWNLOADS.active(setup.MODEL))

    def test_first_launch_then_manual_install_share_one_pull_and_row(self):
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        self.assertTrue(self.started.wait(3))
        # The helper transfer is already listed in Library.
        rows = self.downloads()
        self.assertEqual(len(rows), 1)
        first = self.engine.pull(setup.MODEL)
        again = self.engine.pull(setup.MODEL)
        self.assertEqual(first["id"], rows[0])
        self.assertEqual(again["id"], rows[0])
        self.assertTrue(first.get("shared"))
        deadline = time.monotonic() + 3
        while self.engine.active[rows[0]]["progress"] is None and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.engine.active[rows[0]]["progress"]["host"], "host")
        self.assertEqual(helper.status()["progress"], 75)
        self.assertIn("this computer", self.status(rows[0])["reason"])
        self.release.set()
        self.settle(helper)
        self.assertEqual(self.pull.call_count, 1)
        self.assertEqual(self.downloads(), rows)
        self.assertEqual(self.status(rows[0])["status"], "done")
        self.assertEqual(helper.status()["state"], "ready")

    def test_manual_install_then_first_launch_follow_the_same_pull(self):
        job = self.engine.pull(setup.MODEL)["id"]
        self.assertTrue(self.started.wait(3))
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        deadline = time.monotonic() + 3
        while helper.status()["state"] != "downloading" and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(helper.status()["state"], "downloading")
        self.release.set()
        self.settle(helper)
        self.assertEqual(self.pull.call_count, 1)
        self.assertEqual(self.downloads(), [job])
        self.assertEqual(self.status(job)["status"], "done")
        self.assertEqual(helper.status()["state"], "ready")

    def test_cancel_in_library_cancels_shared_pull_then_retry(self):
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        self.assertTrue(self.started.wait(3))
        job = self.downloads()[0]
        self.engine.control(job, "stop")
        self.settle(helper)
        self.assertEqual(self.status(job)["status"], "stopped")
        self.assertEqual(helper.status()["state"], "deferred")
        # Retry starts a fresh transfer with a fresh token.
        self.started.clear()
        self.release.set()
        self.assertTrue(helper.retry())
        self.settle(helper)
        self.assertEqual(helper.status()["state"], "ready")
        self.assertEqual(self.pull.call_count, 2)

    def test_library_checks_actual_model_drive_and_allows_retry(self):
        self.free.return_value = setup.MIN_FREE - 1
        job = self.engine.pull("small:1b")["id"]
        self.settle()
        row = self.status(job)
        self.assertEqual(row["status"], "failed")
        self.assertIn(str(setup._volume(setup._INSTALL)), row["reason"])
        self.pull.assert_not_called()
        self.free.return_value = setup.MIN_FREE
        self.release.set()
        job = self.engine.pull("small:1b")["id"]
        self.settle()
        self.assertEqual(self.status(job)["status"], "done")
        self.assertEqual(self.pull.call_count, 1)

    def test_helper_model_busy_in_another_process_is_reported(self):
        @contextlib.contextmanager
        def other():
            yield "other"

        with patch.object(setup, "_claim_lease", other):
            job = self.engine.pull(setup.MODEL)["id"]
            self.settle()
        row = self.status(job)
        self.assertEqual(row["status"], "failed")
        self.assertIn("Another AI OS launcher", row["reason"])
        self.pull.assert_not_called()

    def test_guest_library_pull_without_relay_names_recovery(self):
        with patch.dict(os.environ, {"AIOS_GUEST": "1"}), \
                patch.object(setup, "_relay_reachable", return_value=False):
            job = self.engine.pull("small:1b")["id"]
            self.settle()
        row = self.status(job)
        self.assertEqual(row["status"], "failed")
        self.assertIn("local-ollama.sh start", row["reason"])
        self.pull.assert_not_called()


class RegistryTests(unittest.TestCase):
    def test_follower_sees_creator_failure_and_registry_clears(self):
        registry = setup.Downloads()
        entry, created = registry.claim("small:1b", "engine")
        self.assertTrue(created)
        same, again = registry.claim("SMALL:1b", "helper")
        self.assertIs(same, entry)
        self.assertFalse(again)
        errors = []

        def follow():
            try:
                registry.run(entry, False)
            except providers.ProviderError as error:
                errors.append(str(error))

        thread = threading.Thread(target=follow)
        thread.start()
        with patch.object(providers, "pull", side_effect=providers.ProviderError("Ollama is unreachable.")):
            with self.assertRaises(providers.ProviderError):
                registry.run(entry, True)
        thread.join(3)
        self.assertEqual(errors, ["Ollama is unreachable."])
        self.assertIsNone(registry.active("small:1b"))


if __name__ == "__main__":
    unittest.main()
