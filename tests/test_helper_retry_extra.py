"""A host setup that deferred to another launcher regains Retry once that launcher ends.

Synthetic Ollama only: no network, no real pulls, a temporary HOME for the lease.
"""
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
from system.engine import Engine
from system.local_agent import LocalAgent


class ExternalRecoveryTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        env = {"HOME": str(self.home), "AIOS_KEY_DIR": str(self.home / "keys")}
        if os.environ.get("AIOS_LIBCRYPTO"):
            env["AIOS_LIBCRYPTO"] = os.environ["AIOS_LIBCRYPTO"]
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(setup, "_RETRY_DELAYS", (0, 0, 0, 0)))
        stack.enter_context(patch.object(setup, "_free", return_value=setup.MIN_FREE))
        stack.enter_context(patch.object(providers._http, "open", side_effect=self._request))
        self.tags = []
        self.started, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)
        self.pull = stack.enter_context(patch.object(providers, "pull", side_effect=self._pull))
        self.engine = Engine(self.home / "data")
        self.addCleanup(self.engine.workflows.close)
        self.inventory = {"online": True, "cloud": [], "models": []}
        self.engine.inventory = lambda force=False: self.inventory

    def _request(self, req, timeout):
        method = req.full_url.rsplit("/", 1)[-1]
        if method == "tags":
            return io.BytesIO(json.dumps({"models": self.tags}).encode())
        self.assertEqual(method, "show")
        return io.BytesIO(json.dumps({"capabilities": ["completion"]}).encode())

    def _pull(self, name, emit, cancel):
        emit({"status": "pulling", "completed": 1, "total": 4})
        self.started.set()
        while not self.release.wait(0.02):
            if cancel.is_set():
                raise InterruptedError()
        if cancel.is_set():
            raise InterruptedError()
        self.tags = [{"name": name}]

    def agent(self, helper):
        agent = LocalAgent(self.engine, helper, self.home / "Agent")
        agent._browser = lambda: False
        self.addCleanup(agent.close)
        return agent

    def test_cancelled_launcher_in_this_process_leaves_retry_for_the_other(self):
        first = setup.start(self.home)
        self.addCleanup(first.close)
        self.assertTrue(self.started.wait(3))
        second = setup.HelperSetup(self.home)
        second._run()
        self.assertEqual(second.status()["state"], "external")
        agent = self.agent(second)

        # While the first launcher still downloads, keep deferring to it.
        self.assertEqual(agent.change("status", {})["setup"]["state"], "external")
        with self.assertRaises(ValueError):
            agent.change("setup-retry", {})

        first.cancel()
        first.thread.join(3)
        self.assertEqual(first.status()["state"], "deferred")

        status = agent.change("status", {})["setup"]
        self.assertEqual(status["state"], "deferred")
        self.assertIn("Retry", status["message"])
        self.assertEqual(second.status()["state"], "deferred")

        # Retry is now accepted and installs the helper model. List it for the
        # agent too, so a fast finish is not mistaken for a removed model.
        self.release.set()
        self.inventory = {"online": True, "cloud": [], "models": [{"name": setup.MODEL}]}
        agent.change("setup-retry", {})
        second.thread.join(3)
        self.assertFalse(second.thread.is_alive())
        self.assertEqual(second.status()["state"], "ready")
        self.assertEqual(self.pull.call_count, 2)

    @unittest.skipUnless(os.name == "posix", "per-account lease is a POSIX file lock")
    def test_other_process_lease_released_without_model_offers_retry(self):
        import fcntl
        folder = self.home / ".cache" / "ai-os"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        # A separate open file description conflicts like another process would.
        other = open(folder / "helper.lock", "a+b")
        self.addCleanup(other.close)
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)

        helper = setup.HelperSetup(self.home)
        helper._run()
        self.assertEqual(helper.status()["state"], "external")
        agent = self.agent(helper)
        self.assertEqual(agent.change("status", {})["setup"]["state"], "external")
        self.assertEqual(helper.status()["state"], "external")

        other.close()  # The other launcher ended without installing the model.
        self.inventory = {"online": False, "cloud": [], "models": []}
        status = agent.change("status", {})["setup"]
        self.assertEqual(status["state"], "unavailable")
        self.assertIn("not responding", status["message"])
        self.pull.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "per-account lease is a POSIX file lock")
    def test_busy_probe_does_not_bypass_the_library_guard(self):
        import fcntl
        helper = setup.HelperSetup(self.home)
        helper._status.update(state="external")
        checking, finish = threading.Event(), threading.Event()

        def busy(fd, flags):
            if threading.current_thread() is probe:
                checking.set()
                finish.wait(3)
            raise BlockingIOError()

        # An installer in a different process holds the file lock. A status
        # check here must not be mistaken for a local owner of that lock.
        probe = threading.Thread(target=helper.recover_external, args=(True,), daemon=True)
        with patch.object(fcntl, "flock", side_effect=busy):
            probe.start()
            try:
                self.assertTrue(checking.wait(2))
                with self.assertRaisesRegex(providers.ProviderError, "Another AI OS launcher"):
                    with setup.library_guard(setup.MODEL):
                        self.fail("Status polling let a second download start.")
            finally:
                finish.set()
                probe.join(3)
        self.assertFalse(probe.is_alive())
        self.assertEqual(helper.status()["state"], "external")
        self.pull.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "per-account lease is a POSIX file lock")
    def test_lock_failure_never_starts_a_transfer(self):
        helper = setup.HelperSetup(self.home)
        helper._status.update(state="external")
        with patch.object(setup.os, "open", side_effect=PermissionError()):
            self.assertFalse(helper.recover_external(True))
        self.assertEqual(helper.status()["state"], "external")
        self.pull.assert_not_called()

    def test_other_launcher_success_still_reports_ready(self):
        helper = setup.HelperSetup(self.home)
        helper._status.update(state="external", message="Another launcher is setting up the helper.")
        agent = self.agent(helper)
        self.inventory = {"online": True, "cloud": [], "models": [{"name": setup.MODEL}]}
        self.assertEqual(agent.change("status", {})["setup"]["state"], "ready")
        # Never touched by recovery while the model is listed.
        self.assertEqual(helper.status()["state"], "external")

    def test_guest_external_is_not_recovered_by_host_lease(self):
        with patch.dict(os.environ, AIOS_GUEST="1"):
            helper = setup.HelperSetup(self.home)
            helper._status.update(state="external", message="The host manages the helper model.")
            self.assertFalse(helper.recover_external(True))
            self.assertEqual(helper.status()["state"], "external")


if __name__ == "__main__":
    unittest.main()
