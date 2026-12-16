"""Helper setup recovery and one outcome per shared transfer. Synthetic Ollama only."""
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
from system.local_agent import LocalAgent


class Fixture(unittest.TestCase):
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
        self.requests = []
        stack.enter_context(patch.object(providers._http, "open", side_effect=self._request))
        self.tags, self.show = [], {"capabilities": ["completion"]}
        self.started, self.release = threading.Event(), threading.Event()
        self.addCleanup(self.release.set)
        self.pull = stack.enter_context(patch.object(providers, "pull", side_effect=self._pull))
        self.engine = Engine(self.home / "data")
        self.addCleanup(self.engine.workflows.close)
        self.listener = _show_in_library(self.engine)
        setup.DOWNLOADS.listen(self.listener)
        self.addCleanup(setup.DOWNLOADS.unlisten, self.listener)

    def _request(self, req, timeout):
        method = req.full_url.rsplit("/", 1)[-1]
        self.requests.append(method)
        if method == "tags":
            return io.BytesIO(json.dumps({"models": self.tags}).encode())
        self.assertEqual(method, "show")
        return io.BytesIO(json.dumps(self.show).encode())

    def _pull(self, name, emit, cancel):
        emit({"status": "pulling", "completed": 1, "total": 4})
        self.started.set()
        while not self.release.wait(0.02):
            if cancel.is_set():
                raise InterruptedError()
        if cancel.is_set():
            raise InterruptedError()
        self.tags = [{"name": name}]
        emit({"status": "success", "completed": 4, "total": 4})

    def row(self, job):
        with self.engine.store.connect() as db:
            return db.execute("SELECT status, reason FROM jobs WHERE id=?", (job,)).fetchone()

    def downloads(self):
        with self.engine.store.connect() as db:
            return [r["id"] for r in db.execute("SELECT id FROM jobs WHERE kind='download'")]

    def settle(self, helper=None):
        # The helper publishes its Library job on the worker thread.
        # Join it before waiting for the final Activity write.
        if helper:
            helper.thread.join(5)
            self.assertFalse(helper.thread.is_alive())
        deadline = time.monotonic() + 5
        while self.engine.active and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(self.engine.active)
        self.assertIsNone(setup.DOWNLOADS.active(setup.MODEL))

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(predicate())


class AgentStatusTests(Fixture):
    """The agent never shows a stale "ready" and always offers Retry afterwards."""

    def agent(self, inventory):
        helper = setup.HelperSetup(self.home)
        helper._status.update(state="ready", message="ready", progress=100)
        self.engine.inventory = lambda force=False: inventory
        agent = LocalAgent(self.engine, helper, self.home / "Agent")
        agent._browser = lambda: False
        self.addCleanup(agent.close)
        return agent, helper

    def test_removed_helper_model_is_not_ready_and_can_retry(self):
        agent, helper = self.agent({"online": True, "cloud": [], "models": [{"name": "other:1b"}]})
        status = agent.change("status", {})["setup"]
        self.assertEqual(status["state"], "deferred")
        self.assertIn("no longer installed", status["message"])
        self.assertEqual(helper.status()["state"], "deferred")
        with patch.object(helper, "retry", return_value=True) as retry:
            agent.change("setup-retry", {})
        retry.assert_called_once_with()

    def test_offline_ollama_is_not_ready_and_can_retry(self):
        agent, helper = self.agent({"online": False, "cloud": [], "models": []})
        status = agent.change("status", {})["setup"]
        self.assertEqual(status["state"], "unavailable")
        self.assertIn("not responding", status["message"])
        self.assertEqual(helper.status()["state"], "unavailable")
        with patch.object(helper, "retry", return_value=True) as retry:
            agent.change("setup-retry", {})
        retry.assert_called_once_with()

    def test_listed_model_stays_ready_and_reinstall_recovers(self):
        inventory = {"online": True, "cloud": [], "models": [{"name": setup.MODEL}]}
        agent, helper = self.agent(inventory)
        self.assertEqual(agent.change("status", {})["setup"]["state"], "ready")
        self.assertEqual(helper.status()["state"], "ready")
        inventory["models"] = []
        self.assertEqual(agent.change("status", {})["setup"]["state"], "deferred")
        # Installed again from the Library: reported ready without a helper run.
        inventory["models"] = [{"name": setup.MODEL}]
        self.assertEqual(agent.change("status", {})["setup"]["state"], "ready")

    def test_guest_with_open_relay_and_dead_upstream_gets_recovery(self):
        with patch.dict(os.environ, AIOS_GUEST="1"), patch.object(setup, "_relay_reachable", return_value=True):
            agent, helper = self.agent({"online": False, "cloud": [], "models": []})
            helper._guest()
            result = agent.change("status", {})["setup"]
            self.assertEqual(result["state"], "unavailable")
            self.assertEqual(helper.status()["state"], "unavailable")
            self.assertIn("host", result["message"].lower())
            self.pull.assert_not_called()

    def test_running_setup_is_not_invalidated(self):
        helper = setup.HelperSetup(self.home)
        gate = threading.Event()
        helper.thread = threading.Thread(target=gate.wait, daemon=True)
        helper.thread.start()
        self.addCleanup(gate.set)
        helper._status.update(state="ready")
        self.assertFalse(helper.invalidate(True))
        self.assertEqual(helper.status()["state"], "ready")
        for state in ("failed", "disabled", "external"):
            idle = setup.HelperSetup(self.home)
            idle._status.update(state=state)
            self.assertFalse(idle.invalidate(False))
            self.assertEqual(idle.status()["state"], state)


class VerificationAgreementTests(Fixture):
    """Local-model verification happens before the shared entry ends."""

    def test_helper_transfer_failing_verification_fails_library_row(self):
        self.show = {"remote_host": "https://untrusted.invalid"}
        self.release.set()
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        self.settle(helper)
        rows = self.downloads()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.row(rows[0])["status"], "failed")
        self.assertIn("Remote Ollama aliases", self.row(rows[0])["reason"])
        self.assertEqual(helper.status()["state"], "failed")

    def test_library_transfer_failing_verification_fails_helper_too(self):
        job = self.engine.pull(setup.MODEL)["id"]
        self.assertTrue(self.started.wait(3))
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        self.wait_for(lambda: helper.status()["state"] == "downloading")
        self.show = {"capabilities": ["embedding"]}
        self.release.set()
        self.settle(helper)
        self.assertEqual(self.row(job)["status"], "failed")
        self.assertIn("does not support chat", self.row(job)["reason"])
        self.assertEqual(helper.status()["state"], "failed")
        self.assertEqual(self.pull.call_count, 1)

    def test_shared_success_verifies_once(self):
        job = self.engine.pull(setup.MODEL)["id"]
        self.assertTrue(self.started.wait(3))
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        self.wait_for(lambda: helper.status()["state"] == "downloading")
        self.release.set()
        self.settle(helper)
        self.assertEqual(self.row(job)["status"], "done")
        self.assertEqual(helper.status()["state"], "ready")
        self.assertEqual(self.requests.count("show"), 1)

    def test_other_library_models_are_not_verified(self):
        self.release.set()
        job = self.engine.pull("small:1b")["id"]
        self.settle()
        self.assertEqual(self.row(job)["status"], "done")
        self.assertNotIn("show", self.requests)


class CancellationAgreementTests(Fixture):
    """A cancelled shared transfer ends the same way for every party."""

    def test_late_library_stop_after_completion_reports_done_for_both(self):
        verifying, proceed = threading.Event(), threading.Event()
        self.addCleanup(proceed.set)

        def slow_check(name):
            verifying.set()
            proceed.wait(3)
            return {}

        job = self.engine.pull(setup.MODEL)["id"]
        self.assertTrue(self.started.wait(3))
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        self.wait_for(lambda: helper.status()["state"] == "downloading")
        with patch.object(providers, "_check_local", side_effect=slow_check):
            self.release.set()
            self.assertTrue(verifying.wait(3))
            self.engine.control(job, "stop")
            proceed.set()
            self.settle(helper)
        self.assertEqual(self.row(job)["status"], "done")
        self.assertEqual(helper.status()["state"], "ready")

    def test_follower_stop_during_verification_waits_for_outcome(self):
        registry = setup.Downloads()
        entry, _ = registry.claim("small:1b", "engine")
        stop, results = threading.Event(), []
        verifying, proceed = threading.Event(), threading.Event()
        self.addCleanup(proceed.set)

        def finishing_pull(name, emit, cancel):
            emit({"status": "success"})
            verifying.set()
            proceed.wait(3)  # Ollama confirmed before the stop arrived.

        def follow():
            try:
                registry.run(entry, False, stop=stop)
                results.append("done")
            except InterruptedError:
                results.append("cancelled")

        thread = threading.Thread(target=follow)
        thread.start()
        with patch.object(providers, "pull", side_effect=finishing_pull):
            owner = threading.Thread(target=registry.run, args=(entry, True))
            owner.start()
            self.assertTrue(verifying.wait(3))
            # The owner already passed its final cancel check; emulate that by
            # stopping only once its success is certain.
            with patch.object(setup._Either, "is_set", return_value=False):
                stop.set()
                time.sleep(0.25)
                self.assertEqual(results, [])  # Still waiting for the owner.
                proceed.set()
                owner.join(3)
        thread.join(3)
        self.assertIsNone(entry.error)
        self.assertEqual(results, ["done"])

    def test_transport_error_after_cancel_is_cancelled_for_everyone(self):
        registry = setup.Downloads()
        entry, _ = registry.claim("small:1b", "engine")
        stop, outcomes = threading.Event(), {}

        def broken_pull(name, emit, cancel):
            # No progress callback, so only the transport error can end the pull.
            while not cancel.is_set():
                time.sleep(0.01)
            raise providers.ProviderError("Connection reset.")

        def follow():
            try:
                registry.run(entry, False, stop=stop)
                outcomes["follower"] = "done"
            except InterruptedError:
                outcomes["follower"] = "cancelled"
            except providers.ProviderError:
                outcomes["follower"] = "failed"

        thread = threading.Thread(target=follow)
        thread.start()
        stop.set()
        with patch.object(providers, "pull", side_effect=broken_pull):
            try:
                registry.run(entry, True)
                outcomes["owner"] = "done"
            except InterruptedError:
                outcomes["owner"] = "cancelled"
            except providers.ProviderError:
                outcomes["owner"] = "failed"
        thread.join(3)
        self.assertEqual(outcomes, {"owner": "cancelled", "follower": "cancelled"})
        self.assertIsInstance(entry.error, InterruptedError)

    def test_library_stop_with_transport_error_matches_helper(self):
        def broken_pull(name, emit, cancel):
            emit({"status": "pulling", "completed": 1, "total": 4})
            self.started.set()
            while not cancel.is_set():
                time.sleep(0.01)
            raise providers.ProviderError("Connection reset.")

        self.pull.side_effect = broken_pull
        job = self.engine.pull(setup.MODEL)["id"]
        self.assertTrue(self.started.wait(3))
        helper = setup.start(self.home)
        self.addCleanup(helper.close)
        self.wait_for(lambda: helper.status()["state"] == "downloading")
        helper.cancel()
        self.settle(helper)
        self.assertEqual(self.row(job)["status"], "stopped")
        self.assertEqual(helper.status()["state"], "deferred")

    def test_helper_follower_signals_owner_before_next_poll(self):
        entry, _ = setup.DOWNLOADS.claim(setup.MODEL, "engine")
        entered, resume = threading.Event(), threading.Event()
        original = entry.done.wait

        def paused(*args, **kwargs):
            entered.set()
            resume.wait(3)
            return original(*args, **kwargs)

        with patch.object(entry.done, "wait", side_effect=paused):
            helper = setup.start(self.home)
            try:
                self.assertTrue(entered.wait(2))
                helper.cancel()
                self.assertTrue(entry.cancel.is_set())
            finally:
                setup.DOWNLOADS.release(entry, InterruptedError())
                resume.set()
                helper.thread.join(2)
        self.assertEqual(helper.status()["state"], "deferred")

    def test_library_follower_signals_owner_before_next_poll(self):
        # Hold the follower still so the test cannot pass by coincidence
        # when the follower happens to poll during a slow database write.
        entered, resume = threading.Event(), threading.Event()
        original = setup.Downloads._follow

        def paused(*args, **kwargs):
            entered.set()
            resume.wait(3)
            return original(*args, **kwargs)

        with patch.object(setup.Downloads, "_follow", side_effect=paused):
            helper = setup.start(self.home)
            try:
                self.assertTrue(entered.wait(2))
                entry = setup.DOWNLOADS.active(setup.MODEL)
                job, = self.downloads()
                self.engine.control(job, "stop")
                self.assertTrue(entry.cancel.is_set())
            finally:
                resume.set()
                self.release.set()
                self.settle(helper)
        self.assertEqual(self.row(job)["status"], "stopped")

    def test_cancel_before_joining_never_cancels_library_transfer(self):
        entry, created = setup.DOWNLOADS.claim(setup.MODEL, "engine")
        self.assertTrue(created)
        self.addCleanup(setup.DOWNLOADS.release, entry)
        helper = setup.HelperSetup(self.home)

        def installed():
            helper.cancel()  # Clicked while the status still said "checking".
            return False

        with patch.object(setup, "_installed", side_effect=installed):
            worker = threading.Thread(target=helper._run, daemon=True)
            worker.start()
            worker.join(2)
            finished = not worker.is_alive()
            cancelled = entry.cancel.is_set()
            setup.DOWNLOADS.release(entry)
            worker.join(2)
        self.assertTrue(finished)
        self.assertFalse(cancelled)
        self.assertEqual(helper.status()["state"], "deferred")

    def test_cancel_while_claiming_releases_the_new_entry(self):
        helper = setup.HelperSetup(self.home)
        follower = []

        def cancel_on_claim(entry):
            follower.append(entry)
            helper.cancel()

        setup.DOWNLOADS.listen(cancel_on_claim)
        self.addCleanup(setup.DOWNLOADS.unlisten, cancel_on_claim)
        helper._run()
        self.settle()
        self.assertEqual(helper.status()["state"], "deferred")
        self.pull.assert_not_called()
        self.assertEqual(len(follower), 1)
        self.assertIsInstance(follower[0].error, InterruptedError)
        rows = self.downloads()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.row(rows[0])["status"], "stopped")


if __name__ == "__main__":
    unittest.main()
