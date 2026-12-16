"""Disk faults at every snapshot write never wedge work, lose commits or repeat actions."""

import errno
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from system import providers, vault
from system.engine import Engine
from system.store import SCHEMA, Store, uid

REAL_WRITE = vault._write
TERMINAL = {"done", "failed", "stopped", "interrupted"}


class Disk:
    """Count workspace snapshot writes and fail selected ones before anything is published."""

    def __init__(self):
        self.calls = self.bytes = 0
        self.fail = set()
        self.full = False

    def __call__(self, path, data, *, new=False):
        if path.name == "workspace.sqlite3":
            self.calls += 1
            if self.full or self.calls in self.fail:
                raise OSError(errno.ENOSPC, "No space left on device")
            self.bytes += len(data)
        return REAL_WRITE(path, data, new=new)

    def fail_next(self, *offsets):
        self.fail = {self.calls + n for n in offsets}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home, keys = root / "data", root / "keys"
        keys.mkdir(mode=0o700)
        for target in (
            patch.dict(os.environ, AIOS_KEY_DIR=str(keys)),
            patch("system.compute.hardware", return_value=dict(
                cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
                thermal="nominal", temp_c=None, source="test")),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.catalog = {"online": True, "cloud": ["openai", "anthropic"], "models": [
            {"name": "small:1b", "size": 10, "loaded": False},
            {"name": "ready:2b", "size": 20, "loaded": True},
        ]}
        stubs = {}
        for name, result in (("inventory", self.catalog), ("chat", "Reply"), ("pull", None)):
            stub = patch.object(providers, name, return_value=result)
            stubs[name] = stub.start()
            self.addCleanup(stub.stop)
        self.chat = stubs["chat"]
        self.disk = Disk()
        writer = patch.object(vault, "_write", self.disk)
        writer.start()
        self.addCleanup(writer.stop)
        self.engine = self.open()

    def open(self):
        engine = Engine(self.home)
        self.addCleanup(engine.workflows.close)
        engine._start = lambda job: engine._run(job, engine.active[job])
        return engine

    def saved(self, job):
        # Read without Store(), which would simulate a restart.
        with vault.transaction(self.home / "workspace.sqlite3", SCHEMA) as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
            events = [r["action"] for r in db.execute("SELECT action FROM events WHERE job=? ORDER BY id", (job,))]
        return (dict(row) if row else None), events

    def status(self, job):
        return next(j["status"] for j in self.engine.state()["jobs"] if j["id"] == job)

    def assert_usable(self):
        """Sync works, nothing is reserved, and a fresh task completes without a restart."""
        engine = self.engine
        self.assertEqual(engine.active, {})
        self.assertIn("state", engine.sync({}))
        for item in engine.state()["jobs"]:
            self.assertIn(item["status"], TERMINAL, item)
        calls = self.chat.call_count
        ref = engine.submit({"prompt": "After recovery"})
        self.assertEqual(self.status(ref["id"]), "done")
        self.assertEqual(self.chat.call_count, calls + 1)
        self.assertEqual(engine.active, {})
        self.assertEqual(engine._unsettled, {})
        chat = engine.sync({"chat": ref["chat"]})
        self.assertEqual(chat["turns"][0]["answer"], "Reply")


class EngineFaultTests(Base):
    def test_local_chat_uses_two_writes(self):
        before = self.disk.calls
        ref = self.engine.submit({"prompt": "Short question"})
        self.assertEqual(self.disk.calls - before, 2)
        row, events = self.saved(ref["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(events, ["route", "compute", "harness", "model", "write"])

    def test_each_local_chat_write_failure_recovers(self):
        for offset in (1, 2):
            with self.subTest(failed_write=offset):
                calls = self.chat.call_count
                self.disk.fail_next(offset)
                try:
                    ref = self.engine.submit({"prompt": "Question %d" % offset})
                except OSError:
                    ref = None
                self.assertEqual(self.engine.active, {})
                if ref is None:
                    # Nothing committed, nothing reserved, no model call.
                    self.assertEqual(self.chat.call_count, calls)
                else:
                    # The answer was produced once and is kept for a later save.
                    self.assertEqual(self.chat.call_count, calls + 1)
                    self.assertEqual(self.status(ref["id"]), "done")
                    self.assertEqual(self.saved(ref["id"])[0]["status"], "running")
                self.disk.fail = set()
                self.assert_usable()
                if ref is not None:
                    row, events = self.saved(ref["id"])
                    self.assertEqual((row["status"], row["answer"]), ("done", "Reply"))
                    self.assertEqual(events.count("write"), 1)

    def test_followup_waits_for_unsaved_answer_and_retries_once(self):
        # Lose the final write and the next attempt to save it. A smaller
        # submission would still fit on disk, but its history would be wrong.
        first = dict(prompt="Find the issue", request_id=uid())
        self.disk.fail_next(2)
        ref = self.engine.submit(first)
        self.assertEqual(self.engine.messages(ref["chat"])[0]["answer"], "Reply")
        self.assertEqual(self.saved(ref["id"])[0]["status"], "running")
        next_turn = dict(chat=ref["chat"], prompt="Continue", request_id=uid(),
                         expected_last_turn=ref["id"])
        self.disk.fail_next(1)
        with self.assertRaisesRegex(ValueError, "previous reply"):
            self.engine.submit(next_turn)
        self.assertIsNone(self.engine.store.receipt(next_turn["request_id"]))
        self.assertEqual(self.chat.call_count, 1)
        self.assertEqual(len(self.engine.messages(ref["chat"])), 1)
        self.disk.fail_next(1)
        self.assertEqual(self.engine.submit(first), ref)  # A lost receipt is safe to replay.
        self.assertEqual(self.chat.call_count, 1)
        self.assertIn(ref["id"], self.engine._unsettled)
        receipt = self.engine.submit(next_turn)
        self.assertEqual(self.engine.submit(next_turn), receipt)
        self.assertEqual(self.chat.call_count, 2)
        messages = self.chat.call_args.args[1]
        self.assertEqual([m["content"] for m in messages], ["Find the issue", "Reply", "Continue"])
        self.assertEqual(self.engine._unsettled, {})

    def test_unsaved_answer_does_not_block_other_chats(self):
        self.disk.fail_next(2)
        first = self.engine.submit({"prompt": "First"})
        self.disk.fail_next(1)
        second = self.engine.submit({"prompt": "Separate conversation"})
        self.assertNotEqual(first["chat"], second["chat"])
        self.assertEqual(self.chat.call_count, 2)
        self.assertEqual(len(self.chat.call_args.args[1]), 1)
        self.assertEqual(self.engine._unsettled, {})

    def test_thread_start_failure_releases_reservation(self):
        with patch.object(self.engine, "_start", side_effect=RuntimeError("can't start new thread")):
            with self.assertRaisesRegex(ValueError, "Could not start"):
                self.engine.submit({"prompt": "Never starts"})
            with self.assertRaisesRegex(ValueError, "Could not start"):
                self.engine.pull("small:1b")
        self.assertEqual(self.engine.active, {})
        statuses = [j["status"] for j in self.engine.state()["jobs"]]
        self.assertEqual(statuses, ["failed", "failed"])
        self.chat.assert_not_called()
        self.assert_usable()

    def test_full_disk_stop_and_thread_failure_never_leave_job_stopping(self):
        engine = self.engine
        engine._start = lambda job: None
        job = engine.submit({"prompt": "Long job"})["id"]
        work = engine.active[job]
        self.disk.full = True
        self.assertEqual(engine.control(job, "stop"), {})
        engine._run(job, work)
        self.assertEqual(engine.active, {})
        self.assertEqual(self.status(job), "stopped")
        self.disk.full = False
        engine._start = lambda j: engine._run(j, engine.active[j])
        self.assert_usable()
        self.assertEqual(self.saved(job)[0]["status"], "stopped")

    def cloud(self, prompt="Send this"):
        self.engine.store.set_prefs(True, "ask")
        ref = self.engine.submit({"prompt": prompt, "model": "openai"})
        self.assertEqual(self.status(ref["id"]), "approval")
        return ref["id"]

    def test_failed_approval_write_does_not_grant(self):
        job = self.cloud()
        self.disk.fail_next(1)
        with self.assertRaises(OSError):
            self.engine.control(job, "approve", self.engine.review(job)["digest"])
        self.assertFalse(self.engine.active[job].get("granted"))
        self.assertEqual(self.saved(job)[0]["status"], "approval")
        self.assertIn("state", self.engine.sync({}))
        self.chat.assert_not_called()
        self.engine.control(job, "approve", self.engine.review(job)["digest"])
        self.chat.assert_called_once()
        self.assertEqual(self.status(job), "done")
        with self.assertRaises(ValueError):
            self.engine.control(job, "approve", self.engine.review(job)["digest"])
        self.chat.assert_called_once()

    def test_approval_without_worker_is_interrupted_and_needs_new_review(self):
        job = self.cloud()
        with patch.object(self.engine, "_start", side_effect=RuntimeError("can't start new thread")):
            with self.assertRaisesRegex(ValueError, "No request was sent"):
                self.engine.control(job, "approve", self.engine.review(job)["digest"])
        self.assertEqual(self.status(job), "interrupted")
        with self.assertRaisesRegex(ValueError, "already ended"):
            self.engine.control(job, "approve")
        self.chat.assert_not_called()
        self.assert_usable()

    def test_unsaved_attempt_record_blocks_cloud_call(self):
        job = self.cloud()
        self.disk.fail_next(2)  # Approval saves. The attempt record does not.
        self.engine.control(job, "approve", self.engine.review(job)["digest"])
        self.chat.assert_not_called()
        row, events = self.saved(job)
        self.assertEqual(row["status"], "failed")
        self.assertIn("No request was sent", row["reason"])
        self.assertNotIn("attempt", events)
        self.assertNotIn("outbound", events)
        self.assert_usable()

    def test_each_cloud_write_failure_recovers_without_repeat(self):
        for offset in (1, 2, 3, 4):
            with self.subTest(failed_write=offset):
                calls = self.chat.call_count
                self.engine.store.set_prefs(True, "ask")
                self.disk.fail_next(offset)
                job = None
                try:
                    job = self.engine.submit({"prompt": "Cloud %d" % offset, "model": "openai"})["id"]
                    self.engine.control(job, "approve", self.engine.review(job)["digest"])
                except OSError:
                    pass
                if job in self.engine.active:
                    self.engine.control(job, "stop")
                self.assertLessEqual(self.chat.call_count, calls + 1)
                self.disk.fail = set()
                self.engine.store.set_prefs(True, "off")
                self.assert_usable()
                if job is not None:
                    self.assertIn(self.saved(job)[0]["status"], TERMINAL)

    def test_declining_on_full_disk_releases_and_saves_later(self):
        job = self.cloud()
        self.disk.full = True
        self.engine.control(job, "stop")
        self.assertEqual(self.engine.active, {})
        self.assertEqual(self.status(job), "stopped")
        self.assertIn("state", self.engine.sync({"brief": True}))
        self.disk.full = False
        self.assert_usable()
        row, events = self.saved(job)
        self.assertEqual(row["status"], "stopped")
        self.assertEqual(events[-1], "deny")
        self.chat.assert_called_once()  # Only the recovery check.

    def test_restart_interrupts_unsaved_outcomes_without_rerun(self):
        self.disk.fail_next(2)
        ref = self.engine.submit({"prompt": "Unsaved answer"})
        self.assertEqual(self.engine.active, {})
        restarted = self.open()
        self.assertEqual(self.saved(ref["id"])[0]["status"], "interrupted")
        self.assertEqual(restarted.active, {})
        self.chat.assert_called_once()


class VaultFaultTests(Base):
    def test_sync_failure_after_rename_keeps_commit_and_warns(self):
        store = self.engine.store
        revision = store.revision
        with patch.object(vault, "_sync_dir", side_effect=OSError(errno.EIO, "I/O error")):
            fid = store.upload("kept.txt", "committed")
        self.assertNotEqual(store.revision, revision)
        self.assertTrue(store.warning)
        self.assertEqual(store.state()["storage_warning"], store.warning)
        self.assertEqual(Store(self.home).file(fid)["content"], "committed")
        store.upload("next.txt", "confirmed")
        self.assertEqual(store.warning, "")
        self.assertFalse(list(self.home.glob(".saving-*")))

    def test_rename_reported_failed_but_applied_is_committed(self):
        real = os.replace

        def applied_then_error(src, dst):
            real(src, dst)
            raise OSError(errno.EIO, "I/O error")

        with patch("system.vault.os.replace", side_effect=applied_then_error):
            fid = self.engine.store.upload("there.txt", "present")
        self.assertEqual(Store(self.home).file(fid)["content"], "present")

    def test_chat_reports_success_when_only_directory_sync_fails(self):
        with patch.object(vault, "_sync_dir", side_effect=OSError(errno.EIO, "I/O error")):
            ref = self.engine.submit({"prompt": "Durability unknown"})
        self.assertEqual(self.saved(ref["id"])[0]["status"], "done")
        self.assertTrue(self.engine.store.warning)
        self.chat.assert_called_once()

    def test_unconfirmed_new_key_is_not_used(self):
        fresh = self.home.parent / "fresh"
        with patch.object(vault, "_sync_dir", side_effect=OSError(errno.EIO, "I/O error")):
            with self.assertRaisesRegex(RuntimeError, "key"):
                Store(fresh)
        self.assertFalse((fresh / "workspace.sqlite3").exists())
        Store(fresh).upload("a.txt", "works")

    def test_lock_mark_failure_is_deferred(self):
        fresh = self.home.parent / "marked"
        with patch("system.vault.os.pwrite", side_effect=OSError(errno.ENOSPC, "full")):
            store = Store(fresh)
        self.assertTrue(store.warning)
        lock = Path(str(store.db) + ".lock")
        self.assertEqual(lock.read_bytes(), b"")
        fid = store.upload("a.txt", "kept")
        self.assertEqual(lock.read_bytes()[:len(vault.MAGIC)], vault.MAGIC)
        self.assertEqual(Store(fresh).file(fid)["content"], "kept")

    def test_batch_is_atomic_even_if_inner_error_is_caught(self):
        store = self.engine.store
        revision, before = store.revision, self.disk.calls
        with self.assertRaises(RuntimeError):
            with store.batch():
                job = store.new_job(uid(), "Never saved", "test")
                store.event(job, "route", "x")
                try:
                    store.file(uid())
                except ValueError:
                    pass
        self.assertEqual(store.revision, revision)
        self.assertEqual(self.disk.calls, before)
        self.assertEqual(self.saved(job), (None, []))
        with store.batch():
            job = store.new_job(uid(), "Saved once", "test")
            store.record_outcome(job, [("route", "x", None, 1.0)], "done", answer="ok")
        self.assertEqual(self.disk.calls, before + 1)
        self.assertEqual(self.saved(job)[1], ["route"])


@unittest.skipUnless(os.getenv("AIOS_BENCH") == "1", "Set AIOS_BENCH=1 for 1, 10 and 100 MB fixtures.")
class SnapshotBenchmark(Base):
    def test_short_chat_bytes_latency_and_recovery(self):
        for megabytes in (1, 10, 100):
            with self.subTest(size=megabytes):
                with self.engine.store.connect() as db:
                    db.execute("DELETE FROM files")
                    block = ("lorem ipsum " * 20000)[:200000]
                    db.executemany("INSERT INTO files VALUES(?,?,?,?,?)", [
                        (uid(), "f%d.txt" % i, len(block), block, time.time())
                        for i in range(megabytes * 5)])
                snapshot = self.engine.store.db.stat().st_size
                calls, written = self.disk.calls, self.disk.bytes
                started = time.perf_counter()
                ref = self.engine.submit({"prompt": "Short"})
                elapsed = time.perf_counter() - started
                writes = self.disk.calls - calls
                print("\n%3d MB: %d writes, %.2f MB written, %.2f s" % (
                    megabytes, writes, (self.disk.bytes - written) / 1e6, elapsed))
                self.assertLessEqual(writes, 2)
                self.assertLess(self.disk.bytes - written, 2.1 * snapshot + 1e6)
                started = time.perf_counter()
                self.assertEqual(self.saved(ref["id"])[0]["answer"], "Reply")
                print("        reopen %.2f s" % (time.perf_counter() - started))
        raw = bytearray(self.engine.store.db.read_bytes())
        raw[-1] ^= 1
        self.engine.store.db.write_bytes(raw)
        with self.assertRaises(RuntimeError):
            Store(self.home)


if __name__ == "__main__":
    unittest.main()
