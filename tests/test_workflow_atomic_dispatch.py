"""Atomic multi-rule dispatch, stop-and-delete during a model call and in-place
inbox rewrites. Every provider and desktop app is fake."""
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from system import vault, workflows
from system.engine import Engine


class AtomicDispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(self.home/"keys"))
        env.start()
        self.addCleanup(env.stop)
        inventory = {"models": [dict(name="tiny:1b", size=100 << 20, loaded=True)],
                     "online": True, "cloud": []}
        hw = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                  thermal="nominal", source="test", temp_c=None)
        for name, value in (("compute.hardware", hw), ("providers.inventory", inventory),
                            ("providers.chat", "Review"), ("desktop_actions.available", False),
                            ("desktop_actions.execute", "Opened.")):
            fake = patch("system.workflows." + name, return_value=value)
            setattr(self, name.split(".")[-1], fake.start())
            self.addCleanup(fake.stop)
        self.engine = Engine(self.home/"data")
        self.w = self.engine.workflows
        self.addCleanup(self.w.close)

    def save(self, index=0, **fields):
        rule = dict(self.w.state()["templates"][index], **fields)
        return self.w.change("save", {"workflow": rule})["workflow"]

    def two_rules(self):
        for n in range(2):
            self.save(enabled=True, name=f"Copy {n}", steps=[dict(action="save", name=f"{n}.md")])

    def runs(self):
        worker = self.w.worker
        if worker:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        return self.w.state()["runs"]

    def assert_nothing_dispatched(self, remembered):
        self.assertEqual(self.w.live, {})
        self.assertEqual(list(self.w.queue), [])
        self.assertIsNone(self.w.worker)
        self.assertEqual(len(self.w._dispatched), remembered, "phantom dedup key")
        self.assertEqual(self.runs(), [])

    def test_inbox_write_failure_dispatches_nothing_then_retry_runs_each_once(self):
        self.two_rules()
        remembered = len(self.w._dispatched)
        body = {"name": "file.py", "content": "test"}
        with self.w.lock, patch.object(vault, "_write", side_effect=OSError("disk full")):
            with self.assertRaises((OSError, RuntimeError, ValueError)):
                self.w.change("inbox", body)
        self.assert_nothing_dispatched(remembered)
        result = self.w.change("inbox", body)
        self.assertEqual(result["matched"], 2)
        done = sorted(r["name"] for r in self.runs() if r["status"] == "done")
        self.assertEqual(done, ["Copy 0", "Copy 1"])

    def test_inbox_rows_commit_in_one_write(self):
        self.two_rules()
        writes = []
        publish = vault._write

        def count(*args, **kw):
            writes.append(1)
            return publish(*args, **kw)
        with self.w.lock, patch.object(vault, "_write", side_effect=count):
            self.w.change("inbox", {"name": "file.py", "content": "test"})
        self.assertEqual(len(writes), 1)
        self.assertEqual(len(self.runs()), 2)

    def test_scan_write_failure_keeps_change_and_dispatches_every_rule_once(self):
        self.two_rules()
        (self.w.folder/"a.py").write_text("code")
        self.w.scan()
        remembered = len(self.w._dispatched)
        with patch.object(vault, "_write", side_effect=OSError("disk full")):
            self.w.scan()
        self.assertTrue(self.w.warning)
        self.assert_nothing_dispatched(remembered)
        self.w.scan()
        self.w.scan()
        done = sorted(r["name"] for r in self.runs() if r["status"] == "done")
        self.assertEqual(done, ["Copy 0", "Copy 1"])

    def test_trigger_inside_an_open_batch_is_refused(self):
        self.two_rules()
        with self.engine.store.connect():
            with self.assertRaises(RuntimeError):
                self.w._trigger("file_saved", "a.py", "code", ref=["inbox", "x" * 32])
            self.assertEqual(self.w.live, {})
            self.assertEqual(list(self.w.queue), [])
        self.assertEqual(self.runs(), [])

    def test_release_frees_source_but_keeps_model_slot_until_call_returns(self):
        started, unblock = threading.Event(), threading.Event()

        def slow(*args, **kw):
            started.set()
            unblock.wait(5)
            return "late result"
        self.chat.side_effect = slow
        self.save(1, enabled=True)
        fid = self.engine.change("upload", {"name": "private.md", "content": "test"})["id"]
        try:
            self.assertTrue(started.wait(3))
            self.assertEqual(self.engine.change("workflow/release", {"file_id": fid})["stopped"], 1)
            with self.engine.lock:
                helpers = [h for h in self.engine.active.values() if h.get("workflow")]
            # The slot stays reserved while the call is still running.
            self.assertEqual(len(helpers), 1)
            self.assertEqual(helpers[0]["files"], [])
            self.assertTrue(helpers[0]["stop"].is_set())
            self.engine.change("delete", {"kind": "file", "id": fid})
        finally:
            unblock.set()
            runs = self.runs()
        self.assertEqual([r["status"] for r in runs], ["stopped"])
        self.assertFalse(self.engine.active)
        self.assertEqual(self.engine.store.state()["files"], [])
        # Nothing reappears on later polls.
        time.sleep(0.05)
        self.assertEqual([r["status"] for r in self.runs()], ["stopped"])
        self.assertEqual(self.engine.store.state()["files"], [])

    def test_live_run_still_guards_its_source(self):
        started, unblock = threading.Event(), threading.Event()

        def slow(*args, **kw):
            started.set()
            unblock.wait(5)
            return "late result"
        self.chat.side_effect = slow
        self.save(1, enabled=True)
        fid = self.engine.change("upload", {"name": "private.md", "content": "test"})["id"]
        try:
            self.assertTrue(started.wait(3))
            with self.assertRaises(ValueError):
                self.engine.change("delete", {"kind": "file", "id": fid})
        finally:
            unblock.set()
            self.runs()
        self.assertEqual(len(self.engine.store.state()["files"]), 2)

    def test_same_tick_rewrite_with_unchanged_metadata_runs_again(self):
        # Simulate a coarse clock: the rewrite leaves every stat field unchanged.
        coarse = lambda i: (i.st_ino, i.st_mtime_ns, i.st_size, 0)
        with patch.object(workflows, "_version", side_effect=coarse):
            self.save(enabled=True)
            source = self.w.folder/"file.py"
            source.write_text("old")
            self.w.scan()
            self.w.scan()
            self.assertEqual(len(self.runs()), 1)
            previous = source.stat()
            with source.open("r+b") as f:
                f.write(b"new")
            os.utime(source, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            for _ in range(3):
                self.w.scan()
            self.assertEqual(len(self.runs()), 2)
            self.assertIn("new", self.chat.call_args.args[1][0]["content"])
            for _ in range(3):
                self.w.scan()
            self.assertEqual(len(self.runs()), 2)

    def test_old_unchanged_file_is_not_reread(self):
        self.save(enabled=True)
        source = self.w.folder/"file.py"
        source.write_text("old")
        self.w.scan()
        self.w.scan()
        self.assertEqual(len(self.runs()), 1)
        with patch.object(workflows, "_racy", return_value=False), \
                patch.object(workflows, "_read", side_effect=AssertionError("reread")):
            for _ in range(3):
                self.w.scan()
        self.assertEqual(len(self.runs()), 1)

    def test_metadata_only_change_does_not_rerun(self):
        self.save(enabled=True)
        source = self.w.folder/"file.py"
        source.write_text("same")
        self.w.scan()
        self.w.scan()
        self.assertEqual(len(self.runs()), 1)
        source.chmod(0o640)
        for _ in range(3):
            self.w.scan()
        self.assertEqual(len(self.runs()), 1)

    def test_baseline_does_not_dispatch_existing_files(self):
        self.w.folder.mkdir(parents=True, exist_ok=True)
        (self.w.folder/"file.py").write_text("before")
        self.save(enabled=True)
        for _ in range(3):
            self.w.scan()
        self.assertEqual(self.runs(), [])


if __name__ == "__main__":
    unittest.main()
