"""Unsaved terminal outcomes are retried, and every live or active run stays listed."""

import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from system import workflows
from system.engine import Engine
from system.store import uid


class WorkflowStatusRepairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        guest = patch.dict(os.environ, AIOS_GUEST="0")
        guest.start()
        self.addCleanup(guest.stop)
        inventory = {"models": [dict(name="tiny:1b", size=100 << 20, loaded=True)],
                     "online": True, "cloud": []}
        hw = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                  thermal="nominal", source="test", temp_c=None)
        for name, value in (("compute.hardware", hw), ("providers.inventory", inventory),
                            ("providers.chat", "Summary"), ("desktop_actions.available", False),
                            ("desktop_actions.execute", "Opened.")):
            fake = patch("system.workflows." + name, return_value=value)
            setattr(self, name.split(".")[-1], fake.start())
            self.addCleanup(fake.stop)
        self.engine = Engine(Path(tmp.name))
        self.w = self.engine.workflows
        self.addCleanup(self.w.close)

    def save(self, index, **fields):
        rule = dict(self.w.state()["templates"][index], **fields)
        return self.w.change("save", {"workflow": rule})["workflow"]

    def settle(self):
        worker = self.w.worker
        if worker:
            worker.join(3)
            self.assertFalse(worker.is_alive())

    def stored(self, sql, args=()):
        with self.engine.store.connect() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def test_stop_during_failed_write_is_tracked_and_saved_later(self):
        self.available.return_value = True
        rule = self.save(3)
        run = self.w.change("run", dict(id=rule["id"]))["id"]
        self.settle()
        self.assertEqual(self.w.state()["runs"][0]["status"], "approval")
        failure = sqlite3.OperationalError("database or disk is full")
        with patch.object(self.w, "_write", side_effect=failure):
            self.w.change("stop", dict(id=run))
            self.assertNotIn(run, self.w.live)
            row, = self.w.state()["runs"]
            self.assertEqual((row["status"], row.get("unsaved")), ("stopped", True))
            self.assertEqual(self.w.state()["warning"], workflows.UNSAVED)
        self.assertEqual(self.stored("SELECT status FROM workflow_runs")[0]["status"], "approval")
        state = self.w.state()
        self.assertEqual(state["warning"], "")
        row, = state["runs"]
        self.assertEqual(row["status"], "stopped")
        self.assertNotIn("unsaved", row)
        self.assertEqual(self.stored("SELECT status FROM workflow_runs")[0]["status"], "stopped")
        self.assertEqual(self.execute.call_count, 0)

    def test_failed_finish_never_leaves_activity_running(self):
        rule = self.save(2)
        real = self.engine.store.finish
        calls = []

        def flaky(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise sqlite3.OperationalError("database or disk is full")
            return real(*args, **kwargs)

        with patch.object(self.engine.store, "finish", side_effect=flaky):
            run = self.w.change("run", dict(id=rule["id"], input="sample"))["id"]
            self.settle()
            job, = self.stored("SELECT id, status FROM jobs WHERE chat=?", (run,))
            self.assertEqual(job["status"], "running")
            self.assertEqual(self.w.warning, workflows.UNSAVED)
            state = self.w.state()
        self.assertEqual(state["runs"][0]["status"], "done")
        self.assertEqual(state["warning"], "")
        job, = self.stored("SELECT id, status FROM jobs WHERE chat=?", (run,))
        self.assertEqual(job["status"], "done")
        # The save ran once and its outcome events were stored once.
        self.assertEqual(len(self.stored("SELECT id FROM files WHERE name='answer.md'")), 1)
        writes = self.stored("SELECT * FROM events WHERE job=? AND action='write'", (job["id"],))
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.w.state()["warning"], "")
        self.assertEqual(len(calls), 2)

    def test_done_status_write_failure_is_not_reported_as_failed(self):
        rule = self.save(2)
        real = self.w._write

        def flaky(run, step, state, message, file_id):
            if state == "done":
                raise sqlite3.OperationalError("database or disk is full")
            return real(run, step, state, message, file_id)

        with patch.object(self.w, "_write", side_effect=flaky):
            run = self.w.change("run", dict(id=rule["id"], input="sample"))["id"]
            self.settle()
            self.assertNotIn(run, self.w.live)
            row, = self.w.state()["runs"]
            self.assertEqual((row["status"], row.get("unsaved")), ("done", True))
        row, = self.w.state()["runs"]
        self.assertEqual(row["status"], "done")
        self.assertEqual(row["result_status"], "available")

    def test_every_active_and_live_run_is_listed_beyond_recent_limit(self):
        now = time.time()
        rows = [(uid(), "approval", now - 1000 - i) for i in range(workflows.MAX_LIVE - 1)]
        rows += [(uid(), "done", now - i) for i in range(workflows.RECENT + 10)]
        stale = uid()
        rows.append((stale, "skipped", now - 5000))
        with self.engine.store.connect() as db:
            db.executemany("INSERT INTO workflow_runs VALUES(?,?,?,?,?,?,?,?,?)",
                           [(key, uid(), "Test", status, 0, created, "Manual", "", None)
                            for key, status, created in rows])
        # A live run whose stored state is stale must still be addressable.
        with self.engine.lock:
            self.w.live[stale] = dict(id=stale, rule=dict(id=uid(), steps=[]), step=0,
                                      stop=threading.Event(), text="", sources=[], key=None)
        try:
            runs = self.w.state()["runs"]
        finally:
            with self.engine.lock:
                self.w.live.pop(stale, None)
        ids = [r["id"] for r in runs]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sum(r["status"] == "approval" for r in runs), workflows.MAX_LIVE - 1)
        self.assertIn(stale, ids)
        self.assertEqual(sum(r["status"] == "done" for r in runs), workflows.RECENT)
        # Active and live runs come first, newest first.
        self.assertEqual({r["status"] for r in runs[:workflows.MAX_LIVE]}, {"approval", "skipped"})
        self.assertEqual(runs[workflows.MAX_LIVE - 1]["id"], stale)


if __name__ == "__main__":
    unittest.main()
