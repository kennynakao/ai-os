"""Workflows.close: bounded graceful shutdown. Every model and desktop app is fake."""
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from system import desktop_actions, workflows
from system.engine import Engine


class WorkflowCloseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(self.home / "keys"))
        env.start()
        self.addCleanup(env.stop)
        inventory = {"models": [dict(name="tiny:1b", size=100 << 20, loaded=True)],
                     "online": True, "cloud": []}
        hw = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                  thermal="nominal", source="test", temp_c=None)
        for name, value in (("compute.hardware", hw), ("providers.inventory", inventory),
                            ("providers.chat", "Answer"), ("desktop_actions.available", True),
                            ("desktop_actions.execute", "Opened.")):
            fake = patch("system.workflows." + name, return_value=value)
            setattr(self, name.split(".")[-1], fake.start())
            self.addCleanup(fake.stop)
        self.engine = Engine(self.home / "data")
        self.w = self.engine.workflows
        self.store = self.engine.store
        self.gate = threading.Event()
        self.addCleanup(self.w.close)
        self.addCleanup(self.gate.set)  # Runs first: never leave a fake blocked.

    # ----- helpers ---------------------------------------------------------

    def rule(self, *steps):
        rule = dict(name="Sample", trigger="manual", steps=list(steps))
        return self.w.change("save", {"workflow": rule})["workflow"]

    def rows(self, sql):
        with self.store.connect() as db:
            return [tuple(r) for r in db.execute(sql)]

    def runs(self):
        return self.rows("SELECT status, message FROM workflow_runs")

    def jobs(self):
        return self.rows("SELECT model, status FROM jobs WHERE kind='workflow' ORDER BY created")

    def wait_for(self, check, timeout=3):
        end = time.monotonic() + timeout
        while not check():
            if time.monotonic() > end:
                self.fail("Timed out waiting for the test condition.")
            time.sleep(0.005)

    def close_in_background(self, timeout=3):
        result = {}

        def run():
            result["value"] = self.w.close(timeout=timeout)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.wait_for(lambda: not self.w.live and self.w.closing.is_set())
        return thread, result

    def approve_desktop_run(self):
        rule = self.rule(dict(action="open_app", app="browser"), dict(action="open_app", app="editor"))
        run = self.w.change("run", {"id": rule["id"]})["id"]
        self.wait_for(lambda: self.w.live.get(run, {}).get("token"))
        token = self.w.live[run]["token"]
        self.w.change("approve", {"id": run, "token": token, "step": 0})
        return run

    # ----- tests -----------------------------------------------------------

    def test_close_waits_for_a_model_call_and_saves_its_outcome_before_release(self):
        started = threading.Event()

        def chat(model, messages, stream, monitor, stop, **kw):
            started.set()
            stop.wait(5)  # A model that honors the stop signal.
            return "late answer"

        self.chat.side_effect = chat
        rule = self.rule(dict(action="prompt", prompt="Shorten"), dict(action="save", name="out.md"))
        self.w.change("run", {"id": rule["id"], "input": "some text"})
        self.assertTrue(started.wait(3))
        worker = self.w.worker
        began = time.monotonic()
        self.assertTrue(self.w.close(timeout=3))
        self.assertLess(time.monotonic() - began, 2.5)
        worker.join(1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(self.runs(), [("stopped", "Stopped. No further steps will run.")])
        # The model call's Activity record was settled, not left running.
        self.assertEqual(self.jobs(), [("tiny:1b", "stopped")])
        self.assertEqual(self.rows("SELECT name FROM files"), [])
        self.assertFalse(self.engine.active)

    def test_hung_model_is_abandoned_and_writes_nothing_after_release(self):
        started = threading.Event()

        def chat(model, messages, stream, monitor, stop, *, report, **kw):
            started.set()
            self.gate.wait(10)  # Ignores the stop signal.
            report("metric", "Late model metrics")
            return "late answer"

        self.chat.side_effect = chat
        rule = self.rule(dict(action="prompt", prompt="Shorten"), dict(action="save", name="out.md"))
        self.w.change("run", {"id": rule["id"], "input": "some text"})
        self.assertTrue(started.wait(3))
        worker = self.w.worker
        began = time.monotonic()
        self.assertFalse(self.w.close(timeout=0.4))
        self.assertLess(time.monotonic() - began, 2)
        # The stop was recorded before the wait. The call itself is abandoned;
        # its record stays running for startup recovery to mark interrupted.
        runs, jobs = self.runs(), self.jobs()
        self.assertEqual(runs, [("stopped", "Stopped. No further steps will run.")])
        self.assertEqual(jobs, [("tiny:1b", "running")])
        revision = self.store.revision
        spies = {name: patch.object(self.store, name, wraps=getattr(self.store, name))
                 for name in ("record", "finish", "event", "upload", "upload_many")}
        mocks = {name: spy.start() for name, spy in spies.items()}
        for spy in spies.values():
            self.addCleanup(spy.stop)
        self.gate.set()  # The straggler returns after the workspace was handed on.
        worker.join(5)
        self.assertFalse(worker.is_alive())
        for name, mock in mocks.items():
            self.assertFalse(mock.called, name)
        self.assertEqual(self.store.revision, revision)
        self.assertEqual((self.runs(), self.jobs()), (runs, jobs))
        self.assertEqual(self.rows("SELECT name FROM files"), [])
        # A late status write and a state refresh are refused or memory only.
        with self.assertRaises(RuntimeError):
            self.w._write("0" * 32, 0, "done", "late", None)
        self.w.state()
        self.assertEqual(self.store.revision, revision)

    def test_dispatched_desktop_action_records_its_result_once_before_release(self):
        dispatched = threading.Event()

        def execute(step, *, approved=False, commit=None):
            if not commit():
                raise desktop_actions.Cancelled("Stopped before dispatch. Nothing was launched.")
            dispatched.set()
            self.gate.wait(5)  # The launch is still returning when shutdown starts.
            return "Opened browser."

        self.execute.side_effect = execute
        self.approve_desktop_run()
        self.assertTrue(dispatched.wait(3))
        closer, result = self.close_in_background()
        self.gate.set()
        closer.join(5)
        self.assertFalse(closer.is_alive())
        self.assertIs(result["value"], True)
        # Dispatched once. The second step never ran and nothing was repeated.
        self.assertEqual(self.execute.call_count, 1)
        self.assertEqual(self.runs(), [("stopped", workflows.COMMITTED)])
        self.assertEqual(self.jobs(), [("desktop", "done")])
        self.assertIn(("desktop", "Opened browser."),
                      self.rows("SELECT action, label FROM events"))

    def test_approved_action_not_yet_dispatched_is_never_launched_by_shutdown(self):
        entered, launched = threading.Event(), threading.Event()

        def execute(step, *, approved=False, commit=None):
            entered.set()
            self.gate.wait(5)  # A slow lookup before the launch.
            if not commit():
                raise desktop_actions.Cancelled("Stopped before dispatch. Nothing was launched.")
            launched.set()
            return "Opened browser."

        self.execute.side_effect = execute
        self.approve_desktop_run()
        self.assertTrue(entered.wait(3))
        closer, result = self.close_in_background()
        self.gate.set()
        closer.join(5)
        self.assertIs(result["value"], True)
        self.assertFalse(launched.is_set())
        self.assertEqual(self.execute.call_count, 1)
        self.assertEqual(self.runs(), [("stopped", "Stopped. No further steps will run.")])
        self.assertEqual(self.jobs(), [("desktop", "stopped")])

    def test_closing_refuses_approvals_and_drafts_but_user_stop_still_works(self):
        rule = self.rule(dict(action="open_app", app="browser"))
        run = self.w.change("run", {"id": rule["id"]})["id"]
        self.wait_for(lambda: self.w.live.get(run, {}).get("token"))
        token = self.w.live[run]["token"]
        self.w.closing.set()  # Shutdown has begun; close() has not stopped runs yet.
        with self.assertRaisesRegex(ValueError, workflows.CLOSING):
            self.w.change("approve", {"id": run, "token": token})
        with self.assertRaisesRegex(ValueError, workflows.CLOSING):
            self.w.change("draft", {"prompt": "Open my browser"})
        with self.assertRaisesRegex(ValueError, workflows.CLOSING):
            self.w.change("run", {"id": rule["id"]})
        self.assertEqual(self.w.change("stop", {"id": run}), {"committed": False})
        self.assertEqual(self.runs(), [("stopped", "Stopped. No further steps will run.")])
        self.execute.assert_not_called()
        self.chat.assert_not_called()

    def test_engine_closing_already_blocks_new_work_and_pending_dispatch(self):
        entered, launched = threading.Event(), threading.Event()

        def execute(step, *, approved=False, commit=None):
            entered.set()
            self.gate.wait(5)
            if not commit():
                raise desktop_actions.Cancelled("Stopped before dispatch.")
            launched.set()
            return "Opened."

        self.execute.side_effect = execute
        self.approve_desktop_run()
        self.assertTrue(entered.wait(3))
        worker = self.w.worker
        # serve() stops admission before it closes helpers and workflows.
        self.engine.closing.set()
        self.assertFalse(self.w.closing.is_set())
        self.gate.set()
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertFalse(launched.is_set())
        self.assertEqual(self.jobs(), [("desktop", "stopped")])
        self.assertEqual(self.runs()[0][0], "stopped")
        with self.assertRaisesRegex(ValueError, workflows.CLOSING):
            self.w.change("draft", {"prompt": "Open a new window"})
        with self.assertRaisesRegex(ValueError, workflows.CLOSING):
            self.rule(dict(action="open_app", app="editor"))
        self.chat.assert_not_called()

    def test_close_waits_for_an_inflight_draft(self):
        started = threading.Event()

        def chat(model, messages, stream, monitor, stop, **kw):
            started.set()
            stop.wait(5)
            return '{"name":"x"}'

        self.chat.side_effect = chat
        outcome = {}

        def draft():
            try:
                self.w.change("draft", {"prompt": "Open my browser"})
            except ValueError as error:
                outcome["error"] = str(error)

        thread = threading.Thread(target=draft, daemon=True)
        thread.start()
        self.assertTrue(started.wait(3))
        self.assertTrue(self.w.close(timeout=3))
        thread.join(1)
        self.assertEqual(outcome, {"error": "Workflow drafting interrupted."})
        self.assertEqual(self.jobs(), [("tiny:1b", "stopped")])

    def test_close_from_the_worker_thread_does_not_wait_for_itself(self):
        outcome = {}

        def chat(model, messages, stream, monitor, stop, **kw):
            began = time.monotonic()
            outcome["closed"] = self.w.close(timeout=5)
            outcome["seconds"] = time.monotonic() - began
            return "answer"

        self.chat.side_effect = chat
        rule = self.rule(dict(action="prompt", prompt="Shorten"), dict(action="save", name="out.md"))
        self.w.change("run", {"id": rule["id"], "input": "text"})
        self.wait_for(lambda: "seconds" in outcome, timeout=5)
        self.assertTrue(outcome["closed"])
        self.assertLess(outcome["seconds"], 2)
        self.assertEqual(self.runs(), [("stopped", "Stopped. No further steps will run.")])
        self.assertEqual(self.rows("SELECT name FROM files"), [])

    def test_close_saves_an_earlier_unsaved_stop_before_release(self):
        rule = self.rule(dict(action="open_app", app="browser"))
        run = self.w.change("run", {"id": rule["id"]})["id"]
        self.wait_for(lambda: self.w.live.get(run, {}).get("token"))
        with patch.object(self.w, "_write", side_effect=OSError("disk full")):
            self.w.change("stop", {"id": run})
        self.assertEqual(self.runs()[0][0], "approval")
        self.assertIn(run, self.w._pending)
        self.assertTrue(self.w.close(timeout=3))
        self.assertEqual(self.runs(), [("stopped", "Stopped. No further steps will run.")])
        self.assertFalse(self.w._pending)

    def test_close_is_bounded_when_the_engine_lock_is_stuck(self):
        held, done = threading.Event(), threading.Event()

        def holder():
            with self.engine.lock:
                held.set()
                done.wait(5)

        thread = threading.Thread(target=holder, daemon=True)
        thread.start()
        self.assertTrue(held.wait(3))
        try:
            began = time.monotonic()
            self.assertFalse(self.w.close(timeout=0.3))
            self.assertLess(time.monotonic() - began, 1.5)
        finally:
            done.set()
            thread.join(2)
        with self.assertRaises(RuntimeError):
            self.w._write("0" * 32, 0, "done", "late", None)


if __name__ == "__main__":
    unittest.main()
