"""Full workspace refreshes decrypt the snapshot as few times as the boundaries allow.

Each vault transaction reads and decrypts the whole sealed snapshot, so the
number of vault._open calls is the cost that grows with a large data map.
"""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from system import vault
from system.engine import Engine
from system.store import uid


class SyncReads(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        for stub in (
            patch.dict(os.environ, AIOS_KEY_DIR=str(base / "keys"), AIOS_GUEST="0"),
            patch("system.providers.inventory",
                  return_value={"models": [], "online": False, "cloud": []}),
            patch("system.compute.hardware",
                  return_value={"thermal": "nominal", "cpu_count": 4}),
        ):
            stub.start()
            self.addCleanup(stub.stop)
        self.engine = Engine(base / "home")
        self.addCleanup(self.engine.workflows.close)
        self.store = self.engine.store
        self.chat, self.other = uid(), uid()
        self.secret_file = "private file body " * 50
        self.fid = self.store.upload("notes.txt", self.secret_file)
        self.jobs = []
        for n in range(3):
            job = self.store.new_job(self.chat, f"question {n}", "test")
            self.store.event(job, "read", "notes.txt", self.fid)
            self.store.update(job, "done", answer=f"answer {n}")
            self.jobs.append(job)
        hidden = self.store.new_job(self.other, "other question", "test")
        self.store.update(hidden, "done", answer="other conversation answer")
        self.engine.active[self.jobs[-1]] = dict(chat=self.chat, partial="live", progress=None)

    def opens(self, call, *args):
        """Run call and return (result, number of snapshot decryptions)."""
        with patch("system.vault._open", wraps=vault._open) as spy:
            result = call(*args)
        return result, spy.call_count

    def sync(self, **body):
        return self.engine.change("sync", {"chat": self.chat, **body})

    def snapshot(self):
        return self.store.db.read_bytes()

    def test_full_chat_sync_reads_store_once(self):
        # Standalone state and messages open the snapshot once each.
        _, legacy = self.opens(lambda: (self.engine.state(), self.engine.messages(self.chat)))
        self.assertEqual(legacy, 2)
        before = self.snapshot()
        result, count = self.opens(self.sync)
        self.assertEqual(count, 1)
        # A read-only refresh never rewrites the snapshot or moves the cursor.
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(result["revision"], self.store.revision + self.chat)
        turns = result["turns"]
        self.assertEqual([t["id"] for t in turns], self.jobs)
        self.assertEqual(turns, self.engine.messages(self.chat))
        self.assertEqual(turns[-1]["answer"], "live")
        self.assertEqual([len(t["events"]) for t in turns], [1, 1, 1])
        self.assertEqual(result["state"]["jobs"], self.engine.state()["jobs"])
        self.assertIn("workflows", result["state"])

    def test_idle_chatless_and_brief_polls(self):
        revision = self.sync()["revision"]
        with patch.object(self.store, "messages", side_effect=AssertionError):
            result, count = self.opens_since(revision)
        self.assertEqual(count, 1)
        self.assertNotIn("turns", result)
        self.assertEqual(result["updates"], {self.jobs[-1]: {"answer": "live"}})
        result, count = self.opens(lambda: self.sync(chat=""))
        self.assertEqual((count, result["turns"]), (1, []))
        result, count = self.opens(lambda: self.sync(since=revision, brief=True))
        self.assertEqual(count, 0)
        self.assertEqual(result, {"updates": {self.jobs[-1]: {"answer": "live"}}})

    def opens_since(self, revision):
        return self.opens(lambda: self.sync(since=revision))

    def test_reads_join_a_batch_with_explicit_begin(self):
        # Two explicit-BEGIN reads in one batch, and reads after a write in it.
        with patch("system.vault._open", wraps=vault._open) as spy:
            with self.store.batch():
                state = self.store.state()
                turns = self.store.messages(self.chat)
                self.assertIn("matches", self.store.search("notes"))
                self.assertIn("total", self.store.local_usage())
            self.assertEqual(spy.call_count, 1)
        self.assertEqual(len(state["jobs"]), 4)
        self.assertEqual(len(turns), 3)
        revision = self.store.revision
        with self.store.batch():
            self.store.event(self.jobs[0], "note", "added")
            self.assertEqual(len(self.store.messages(self.chat)[0]["events"]), 2)
            self.assertEqual(len(self.store.state()["events"]), 4)
        self.assertNotEqual(self.store.revision, revision)
        self.assertEqual(len(self.store.messages(self.chat)[0]["events"]), 2)
        # Standalone calls still take their own read transaction.
        self.assertEqual(len(self.store.state()["jobs"]), 4)

    def test_failed_read_aborts_batch_without_writing(self):
        revision = self.sync()["revision"]
        before = self.snapshot()
        with patch.object(self.store, "messages", side_effect=RuntimeError("read failed")):
            with self.assertRaises(RuntimeError):
                self.sync()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.store.revision + self.chat, revision)
        self.assertIsNone(getattr(self.store._batch, "db", None))
        result, count = self.opens(self.sync)
        self.assertEqual(count, 1)
        self.assertEqual(len(result["turns"]), 3)

    def test_no_probe_or_workflow_recovery_holds_the_file_lock(self):
        held = []

        def probe(value):
            def run(*args, **kwargs):
                held.append(getattr(self.store._batch, "db", None) is not None)
                if held[-1]:
                    self.fail("A probe ran inside the vault transaction")
                # A worker thread needs the workspace lock. It must not be held here.
                worker = threading.Thread(target=self.store.prefs)
                worker.start()
                worker.join(10)
                held.append(worker.is_alive())
                return value(*args, **kwargs) if callable(value) else value
            return run

        recover = self.engine.workflows._recover
        with patch("system.providers.inventory",
                   side_effect=probe({"models": [], "online": False, "cloud": []})), \
             patch("system.compute.hardware",
                   side_effect=probe({"thermal": "nominal", "cpu_count": 4})), \
             patch("system.desktop_actions.available", side_effect=probe(False)), \
             patch.object(self.engine.workflows, "_recover", side_effect=probe(recover)):
            self.engine.catalog = None
            result = self.sync()
        self.assertEqual(len(result["turns"]), 3)
        self.assertGreaterEqual(len(held), 8)
        self.assertFalse(any(held))

    def test_stale_or_unknown_chat_refreshes_cleanly(self):
        revision = self.sync()["revision"]
        self.engine.active.clear()
        self.engine.change("delete", {"kind": "chat", "id": self.chat})
        result, count = self.opens_since(revision)
        self.assertEqual(count, 1)
        self.assertNotEqual(result["revision"], revision)
        self.assertEqual(result["turns"], [])
        self.assertNotIn(self.chat, [c["id"] for c in result["state"]["chats"]])
        result, count = self.opens(lambda: self.sync(chat=uid()))
        self.assertEqual((count, result["turns"]), (1, []))

    def test_refresh_keeps_data_boundaries_and_unsaved_overlays(self):
        job = self.jobs[0]
        self.engine._unsettled[job] = dict(events=[], status="error", usage=None,
                                           changes={"reason": "disk full", "answer": "kept"})
        self.engine._retry_at = float("inf")
        result, count = self.opens(self.sync)
        self.assertEqual(count, 1)
        text = json.dumps(result)
        self.assertNotIn(self.secret_file.strip(), text)
        self.assertNotIn("other conversation answer", text)
        self.assertNotIn("content", result["state"]["files"][0])
        turn = result["turns"][0]
        self.assertEqual((turn["status"], turn["answer"], turn["reason"]),
                         ("error", "kept", "disk full"))
        item = next(j for j in result["state"]["jobs"] if j["id"] == job)
        self.assertEqual(item["status"], "error")
        self.assertIn("only in memory", result["state"]["storage_warning"])


if __name__ == "__main__":
    unittest.main()
