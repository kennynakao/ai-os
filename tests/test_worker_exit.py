"""Engine workers end, and record how they ended, before the lease is released.

No real model, network or lease. Providers are replaced by synthetic workers
gated on events; snapshot writes go through a counting fault injector.
"""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import errno
import io
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from system import providers, vault
import system.__main__ as main
from system.engine import CLOSING, SHUTDOWN_DECLINE, SHUTDOWN_STOP, Engine
from system.store import SCHEMA

REAL_WRITE = vault._write


class Disk:
    def __init__(self):
        self.calls = 0
        self.full = False

    def __call__(self, path, data, *, new=False):
        if path.name == "workspace.sqlite3":
            if self.full:
                raise OSError(errno.ENOSPC, "No space left on device")
            self.calls += 1
        return REAL_WRITE(path, data, new=new)


def until(check, timeout=5):
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached")
        time.sleep(0.01)


class Worker:
    """A synthetic model call. Shows a partial, then waits on a gate or cancel."""

    def __init__(self, honours_cancel=True, reply="Whole reply"):
        self.honours_cancel = honours_cancel
        self.reply = reply
        self.started = threading.Event()
        self.gate = threading.Event()
        self.calls = 0
        self.ended = threading.Event()

    def __call__(self, model, messages, stream, emit, cancel, **kw):
        self.calls += 1
        try:
            emit("Partial answer")
            self.started.set()
            while not self.gate.wait(0.01):
                if self.honours_cancel and cancel.is_set():
                    emit(" more")  # The engine raises InterruptedError here.
            return self.reply
        finally:
            self.ended.set()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home, keys = root / "data", root / "keys"
        keys.mkdir(mode=0o700)
        catalog = {"online": True, "cloud": ["openai"], "models": [
            {"name": "small:1b", "size": 10, "loaded": True}]}
        self.worker = Worker()
        self.disk = Disk()
        for target in (
            patch.dict(os.environ, AIOS_KEY_DIR=str(keys)),
            patch("system.compute.hardware", return_value=dict(
                cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
                thermal="nominal", temp_c=None, source="test")),
            patch.object(providers, "inventory", return_value=catalog),
            patch.object(providers, "pull", return_value=None),
            patch.object(providers, "chat", side_effect=lambda *a, **k: self.worker(*a, **k)),
            patch.object(vault, "_write", self.disk),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.engine = Engine(self.home)
        self.addCleanup(self.engine.workflows.close)
        # Never leave a gated worker thread blocked after a test.
        self.addCleanup(lambda: self.worker.gate.set())
        self.engine.store.set_prefs(True, "ask")

    def saved(self, job):
        """Read the committed row without Store(), which would simulate a restart."""
        with vault.transaction(self.home / "workspace.sqlite3", SCHEMA) as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
            events = [r["action"] for r in db.execute(
                "SELECT action FROM events WHERE job=? ORDER BY id", (job,))]
        return dict(row), events

    def running(self, model="auto"):
        ref = self.engine.submit({"prompt": "Explain", "model": model})
        self.assertTrue(self.worker.started.wait(5))
        return ref


class EngineShutdownTests(Base):
    def test_visible_partial_is_saved_before_release(self):
        ref = self.running()
        self.assertEqual(self.engine.messages(ref["chat"])[0]["answer"], "Partial answer")
        self.assertTrue(self.engine.shutdown(5))
        self.assertEqual(self.engine.active, {})
        self.assertEqual(self.engine._unsettled, {})
        row, events = self.saved(ref["id"])
        self.assertEqual((row["status"], row["answer"]), ("stopped", "Partial answer"))
        self.assertEqual(row["reason"], SHUTDOWN_STOP)
        self.assertEqual(events[-1], "stop")
        self.assertEqual(self.worker.calls, 1)  # Ended, never re-run.

    def test_new_work_is_refused_after_shutdown_starts(self):
        self.assertTrue(self.engine.shutdown(1))
        writes = self.disk.calls
        for action, body in (
            ("submit", {"prompt": "Late"}),
            ("pull", {"model": "small:1b"}),
            ("upload", {"name": "a.txt", "content": "text"}),
            ("upload-many", {"items": [{"name": "b.txt", "content": "text"}]}),
        ):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, CLOSING):
                self.engine.change(action, body)
        self.assertEqual(self.worker.calls, 0)
        self.assertEqual(self.disk.calls, writes)
        self.assertEqual(self.engine.active, {})

    def test_pending_review_is_declined_without_a_request(self):
        ref = self.engine.submit({"prompt": "Send this", "model": "openai"})
        opened = self.engine.review(ref["id"])
        self.assertTrue(self.engine.shutdown(5))
        row, events = self.saved(ref["id"])
        self.assertEqual((row["status"], row["reason"]), ("stopped", SHUTDOWN_DECLINE))
        self.assertIn("deny", events)
        self.assertNotIn("attempt", events)
        with self.assertRaises(ValueError):
            self.engine.change("approve", {"id": ref["id"], "digest": opened["digest"]})
        self.assertEqual(self.worker.calls, 0)
        self.assertEqual(self.engine.state()["reviews"], [])

    def test_approved_request_whose_worker_had_not_started_is_not_sent(self):
        ref = self.engine.submit({"prompt": "Send this", "model": "openai"})
        digest = self.engine.review(ref["id"])["digest"]
        with patch.object(self.engine, "_start"):  # Approved; the thread is slow to run.
            self.engine.control(ref["id"], "approve", digest)
        work = self.engine.active[ref["id"]]
        result = []
        closer = threading.Thread(target=lambda: result.append(self.engine.shutdown(5)))
        closer.start()
        until(work["stop"].is_set)
        self.engine._run(ref["id"], work)  # The late worker now runs.
        closer.join(5)
        self.assertEqual(result, [True])
        self.assertEqual(self.worker.calls, 0)
        row, events = self.saved(ref["id"])
        self.assertEqual((row["status"], row["reason"]), ("stopped", SHUTDOWN_STOP))
        self.assertNotIn("attempt", events)

    def test_approval_during_shutdown_is_refused(self):
        ref = self.engine.submit({"prompt": "Send this", "model": "openai"})
        digest = self.engine.review(ref["id"])["digest"]
        self.engine.closing.set()  # Shutdown has begun but not yet declined reviews.
        with self.assertRaisesRegex(ValueError, CLOSING):
            self.engine.control(ref["id"], "approve", digest)
        self.assertFalse(self.engine.active[ref["id"]].get("granted"))
        self.assertTrue(self.engine.shutdown(5))
        self.assertEqual(self.worker.calls, 0)

    def test_reply_received_as_shutdown_starts_is_kept(self):
        self.worker.honours_cancel = False
        ref = self.running()
        result = []
        closer = threading.Thread(target=lambda: result.append(self.engine.shutdown(5)))
        closer.start()
        until(lambda: self.engine.active[ref["id"]]["stop"].is_set())
        self.worker.gate.set()  # chat() had already returned the whole reply.
        closer.join(5)
        self.assertEqual(result, [True])
        row, _ = self.saved(ref["id"])
        self.assertEqual((row["status"], row["answer"]), ("done", "Whole reply"))

    def test_failed_outcome_write_is_retried_before_release(self):
        self.worker.honours_cancel = False
        ref = self.running()
        self.disk.full = True
        self.worker.gate.set()
        until(lambda: not self.engine.active)
        self.assertIn(ref["id"], self.engine._unsettled)
        self.engine._retry_at = time.monotonic() + 60  # Ordinary retry far away.
        threading.Timer(0.2, lambda: setattr(self.disk, "full", False)).start()
        self.assertTrue(self.engine.shutdown(5))
        self.assertEqual(self.engine._unsettled, {})
        row, events = self.saved(ref["id"])
        self.assertEqual((row["status"], row["answer"]), ("done", "Whole reply"))
        self.assertEqual(events.count("write"), 1)
        self.assertEqual(self.worker.calls, 1)

    def test_full_disk_is_bounded(self):
        self.worker.honours_cancel = False
        ref = self.running()
        self.disk.full = True
        self.worker.gate.set()
        until(lambda: not self.engine.active)
        started = time.monotonic()
        self.assertFalse(self.engine.shutdown(0.3))
        self.assertLess(time.monotonic() - started, 2)
        self.disk.full = False
        # Released: the pending outcome stays in memory, never written late.
        self.assertFalse(self.engine._settle())
        self.assertEqual(self.saved(ref["id"])[0]["status"], "running")

    def test_stalled_worker_is_abandoned_without_holding_the_lock(self):
        self.worker.honours_cancel = False  # Ignores cancel, like a hung socket.
        ref = self.running()
        result = []
        closer = threading.Thread(target=lambda: result.append(self.engine.shutdown(1.0)))
        started = time.monotonic()
        closer.start()
        until(lambda: self.engine.active[ref["id"]]["stop"].is_set())
        # Other threads still get the lock while shutdown waits.
        self.assertTrue(self.engine.lock.acquire(timeout=0.5))
        self.engine.lock.release()
        self.assertIn("state", self.engine.sync({}))
        closer.join(5)
        self.assertEqual(result, [False])
        self.assertLess(time.monotonic() - started, 3)
        writes = self.disk.calls
        self.worker.gate.set()  # The straggler finishes after release.
        until(lambda: not self.engine.active)
        self.assertEqual(self.disk.calls, writes)
        self.assertEqual(self.saved(ref["id"])[0]["status"], "running")
        self.assertEqual(self.worker.calls, 1)

    def test_user_stop_keeps_its_reason(self):
        ref = self.running()
        self.engine.control(ref["id"], "stop")
        self.assertTrue(self.engine.shutdown(5))
        self.assertEqual(self.saved(ref["id"])[0]["reason"], "Stopped by user.")

    def test_workflow_model_calls_are_left_to_workflows(self):
        stop = threading.Event()
        self.engine.active["f" * 32] = dict(workflow=True, stop=stop, chat=None, files=[],
                                            model="small:1b", partial="", progress=None)
        self.addCleanup(lambda: self.engine.active.pop("f" * 32, None))
        self.assertTrue(self.engine.shutdown(1))
        self.assertFalse(stop.is_set())
        self.assertIn("f" * 32, self.engine.active)


class ServeWiringTests(unittest.TestCase):
    """serve() quiesces engine workers after workflows close and before release."""

    def run_serve(self, shutdown):
        log = []
        closing = threading.Event()

        class Lease:
            identity = "ab" * 16

            def __init__(self, home, port):
                pass

            def close(self):
                log.append("lease.close")

        class Workflows:
            def start(self):
                raise KeyboardInterrupt  # Ctrl+C right after startup.

            def close(self):
                log.append("workflows.close")

        class FakeEngine:
            def __init__(self, home):
                self.closing = closing
                self.workflows = Workflows()

            def pull(self, model):
                pass

            def shutdown(self, timeout):
                log.append(("engine.shutdown", timeout))
                return shutdown()

        class Helper:
            def close(self):
                log.append(("closed admission", closing.is_set()))

        class Agent:
            def __init__(self, engine, helper):
                pass

            def expire(self):
                pass

            def close(self):
                pass

        class Downloads:
            def listen(self, callback):
                pass

            def unlisten(self, callback):
                pass

        class Server(main.WorkspaceServer):
            def __init__(self, port):
                super().__init__(0)

            def server_close(self):
                log.append("server.close")
                super().server_close()

        stderr = io.StringIO()
        with ExitStack() as stack:
            for item in (
                patch.object(main.instance, "Lease", Lease),
                patch.object(main, "Engine", FakeEngine),
                patch.object(main, "LocalAgent", Agent),
                patch.object(main, "WorkspaceServer", Server),
                patch.object(main.helper_setup, "start", Helper),
                patch.object(main.helper_setup, "DOWNLOADS", Downloads()),
                patch.object(main, "_install_stop_signals", lambda server: {}),
                redirect_stdout(io.StringIO()),
                redirect_stderr(stderr),
            ):
                stack.enter_context(item)
            main.serve(0, "unused-home")
        return log, stderr.getvalue()

    def test_order(self):
        log, err = self.run_serve(lambda: True)
        self.assertEqual(log, [("closed admission", True), "workflows.close", ("engine.shutdown", main.WORKER_SECONDS),
                               "server.close", "lease.close"])
        self.assertEqual(err, "")

    def test_straggler_is_reported(self):
        log, err = self.run_serve(lambda: False)
        self.assertIn("a task was still ending", err)
        self.assertEqual(log[-2:], ["server.close", "lease.close"])

    def test_failure_never_skips_release(self):
        def boom():
            raise RuntimeError("secret detail")

        log, err = self.run_serve(boom)
        self.assertIn("could not close workers (RuntimeError)", err)
        self.assertNotIn("secret detail", err)
        self.assertEqual(log[-2:], ["server.close", "lease.close"])


if __name__ == "__main__":
    unittest.main()
