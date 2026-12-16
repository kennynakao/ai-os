"""Engine.submit decrypts the workspace once for its reads and once for its write.

Every store call outside a batch re-reads and decrypts the whole snapshot, which
for a large workspace dominated the cost of sending a message. These tests count
vault._open (one per decrypted snapshot) and vault._write (one per published
snapshot) around submit, including retries, refusals and failed writes.
"""

import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from system import providers, vault
from system.engine import Engine, StaleTurn
from system.store import uid

REAL_OPEN = vault._open
REAL_WRITE = vault._write


class Counter:
    """Wrap vault._open and vault._write; optionally fail selected calls."""

    def __init__(self):
        self.opens = self.writes = 0
        self.fail_open = self.fail_write = False

    def open(self, private, data):
        self.opens += 1
        if self.fail_open:
            self.fail_open = False
            raise vault.VaultError("Simulated decrypt failure.")
        return REAL_OPEN(private, data)

    def write(self, path, data, *, new=False):
        if path.name == "workspace.sqlite3":
            self.writes += 1
            if self.fail_write:
                raise OSError(errno.ENOSPC, "No space left on device")
        return REAL_WRITE(path, data, new=new)

    def mark(self):
        return self.opens, self.writes

    def since(self, mark):
        return self.opens - mark[0], self.writes - mark[1]


class SubmitReads(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home, keys = root / "data", root / "keys"
        keys.mkdir(mode=0o700)
        self.catalog = {"online": True, "cloud": ["openai", "anthropic"], "models": [
            {"name": "small:1b", "size": 10, "loaded": False},
            {"name": "ready:2b", "size": 20, "loaded": True},
        ]}
        self.counter = Counter()
        for target in (
            patch.dict(os.environ, AIOS_KEY_DIR=str(keys)),
            patch("system.compute.hardware", return_value=dict(
                cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
                thermal="nominal", temp_c=None, source="test")),
            patch.object(providers, "inventory", return_value=self.catalog),
            patch.object(providers, "chat", return_value="Reply"),
            patch.object(providers, "pull", return_value=None),
            patch.object(vault, "_open", self.counter.open),
            patch.object(vault, "_write", self.counter.write),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.engine = Engine(self.home)
        self.addCleanup(self.engine.workflows.close)
        # Keep accepted work reserved and run nothing, so only submit is measured.
        self.engine._start = lambda job: None
        self.store = self.engine.store

    # Helpers -----------------------------------------------------------------

    def jobs(self):
        with self.store.connect() as db:
            return [dict(r) for r in db.execute("SELECT id, chat, status FROM jobs")]

    def finished_turn(self, chat):
        """A completed earlier turn, as a follow-up's expected_last_turn."""
        with self.store.batch():
            job = self.store.new_job(chat, "Earlier", "small:1b")
            self.store.update(job, "done", answer="Earlier answer")
        return job

    def legacy_reads(self, receipt, chat, expected, ids):
        """The read sequence submit used before: one decrypt per store call."""
        if receipt:
            self.store.submission(*receipt)
        if expected is not None:
            with self.store.connect() as db:
                db.execute("SELECT id FROM jobs WHERE chat=? AND kind='chat' "
                           "ORDER BY created DESC,rowid DESC LIMIT 1", (chat,)).fetchone()
        self.store.prefs()
        for fid in ids:
            self.store.file(fid)

    def assert_unchanged(self, revision, jobs):
        self.assertEqual(self.store.revision, revision)
        self.assertEqual(self.jobs(), jobs)
        self.assertEqual(self.engine.active, {})

    # Decrypt counts ----------------------------------------------------------

    def test_follow_up_with_files_and_receipt_decrypts_twice(self):
        chat = uid()
        last = self.finished_turn(chat)
        ids = [self.store.upload(n, "Text of " + n) for n in ("a.txt", "b.txt")]
        body = dict(prompt="Compare", chat=chat, files=ids, request_id=uid(),
                    expected_last_turn=last)

        # Baseline: the previous per-call reads alone cost 3 + len(files) decrypts,
        # plus one more for the job write.
        mark = self.counter.mark()
        self.legacy_reads(("f" * 32, "digest"), chat, last, ids)
        self.assertEqual(self.counter.since(mark), (3 + len(ids), 0))

        mark = self.counter.mark()
        ref = self.engine.submit(body)
        # One read snapshot, one write transaction that publishes once.
        self.assertEqual(self.counter.since(mark), (2, 1))
        self.assertEqual(ref["chat"], chat)
        work = self.engine.active[ref["id"]]
        self.assertEqual([f["id"] for f in work["files"]], ids)
        self.assertEqual(work["files"][1]["content"], "Text of b.txt")
        with self.store.connect() as db:
            events = [r["action"] for r in db.execute(
                "SELECT action FROM events WHERE job=? ORDER BY id", (ref["id"],))]
            saved = db.execute("SELECT status FROM jobs WHERE id=?", (ref["id"],)).fetchone()
        self.assertEqual(events.count("read"), 2)
        self.assertEqual(saved["status"], "running")

    def test_new_chat_without_files_decrypts_twice(self):
        mark = self.counter.mark()
        self.engine.submit({"prompt": "Short question"})
        self.assertEqual(self.counter.since(mark), (2, 1))

    def test_cloud_review_submit_decrypts_twice(self):
        self.store.set_prefs(True, "ask")
        fid = self.store.upload("notes.txt", "Notes")
        mark = self.counter.mark()
        ref = self.engine.submit({"prompt": "Send", "model": "openai", "files": [fid]})
        self.assertEqual(self.counter.since(mark), (2, 1))
        self.assertIn("payload", self.engine.active[ref["id"]])
        providers.chat.assert_not_called()

    def test_successful_chat_still_uses_two_writes(self):
        engine = self.engine
        engine._start = lambda job: engine._run(job, engine.active[job])
        fid = self.store.upload("a.txt", "Facts")
        mark = self.counter.mark()
        ref = engine.submit({"prompt": "Use the file", "files": [fid]})
        # One read for validation, one to save the request, a combined
        # note and history read, and one to save the answer.
        self.assertEqual(self.counter.since(mark), (4, 2))
        self.assertEqual(engine.active, {})
        turns = engine.messages(ref["chat"])
        self.assertEqual((turns[0]["status"], turns[0]["answer"]), ("done", "Reply"))

    # Lost replies -------------------------------------------------------------

    def test_lost_reply_retry_reads_once_and_writes_nothing(self):
        body = dict(prompt="Did this arrive?", chat="", request_id=uid())
        ref = self.engine.submit(body)
        # The first reply was lost. The job is still running in this chat, and
        # the retry must answer with it rather than "finish the previous turn".
        revision, jobs = self.store.revision, self.jobs()
        mark = self.counter.mark()
        self.assertEqual(self.engine.submit(body), ref)
        self.assertEqual(self.counter.since(mark), (1, 0))
        self.assertEqual(self.store.revision, revision)
        self.assertEqual(self.jobs(), jobs)
        self.assertEqual(list(self.engine.active), [ref["id"]])

        restarted = Engine(self.home)
        self.addCleanup(restarted.workflows.close)
        mark = self.counter.mark()
        self.assertEqual(restarted.submit(body), ref)
        self.assertEqual(self.counter.since(mark), (1, 0))
        self.assertEqual(restarted.active, {})

    def test_reused_request_id_for_different_message_is_refused(self):
        body = dict(prompt="First", chat="", request_id=uid())
        self.engine.submit(body)
        revision, jobs = self.store.revision, self.jobs()
        mark = self.counter.mark()
        with self.assertRaisesRegex(ValueError, "different message"):
            self.engine.submit(dict(body, prompt="Second"))
        self.assertEqual(self.counter.since(mark), (1, 0))
        self.assertEqual(self.store.revision, revision)
        self.assertEqual(self.jobs(), jobs)

    # Refusals inside the read snapshot ---------------------------------------

    def test_stale_turn_reads_once_and_leaves_store_usable(self):
        chat = uid()
        self.finished_turn(chat)
        revision, jobs = self.store.revision, self.jobs()
        mark = self.counter.mark()
        with self.assertRaises(StaleTurn):
            self.engine.submit(dict(prompt="Again", chat=chat, expected_last_turn=uid()))
        self.assertEqual(self.counter.since(mark), (1, 0))
        self.assert_unchanged(revision, jobs)
        # The refusal is not left behind as a failed batch on this thread.
        self.assertIsNone(getattr(self.store._batch, "db", None))
        ref = self.engine.submit(dict(prompt="Fresh", chat=chat))
        self.assertIn(ref["id"], self.engine.active)

    def test_missing_attachment_keeps_its_message_not_a_batch_error(self):
        kept = self.store.upload("kept.txt", "Kept")
        revision, jobs = self.store.revision, self.jobs()
        mark = self.counter.mark()
        with self.assertRaisesRegex(ValueError, "File no longer available") as caught:
            self.engine.submit({"prompt": "Read", "files": [kept, uid()]})
        self.assertNotIsInstance(caught.exception, vault.VaultError)
        self.assertEqual(self.counter.since(mark), (1, 0))
        self.assert_unchanged(revision, jobs)
        self.engine.submit({"prompt": "Read", "files": [kept]})
        self.assertEqual(len(self.engine.active), 1)

    def test_busy_chat_is_reported_before_attachment_errors(self):
        ref = self.engine.submit({"prompt": "Long running"})
        with self.assertRaisesRegex(ValueError, "previous turn"):
            self.engine.submit({"prompt": "Next", "chat": ref["chat"], "files": [uid()]})
        self.assertEqual(list(self.engine.active), [ref["id"]])

    # Rollback ----------------------------------------------------------------

    def test_failed_job_write_reserves_nothing_and_retry_creates_one_job(self):
        body = dict(prompt="Save me", chat="", request_id=uid())
        revision, jobs = self.store.revision, self.jobs()
        self.counter.fail_write = True
        mark = self.counter.mark()
        with self.assertRaises(OSError):
            self.engine.submit(body)
        self.assertEqual(self.counter.since(mark), (2, 1))
        self.counter.fail_write = False
        self.assert_unchanged(revision, jobs)
        self.assertIsNone(self.store.receipt(body["request_id"]))

        ref = self.engine.submit(body)
        self.assertEqual([j["id"] for j in self.jobs()], [ref["id"]])
        self.assertEqual(self.engine.submit(body), ref)
        self.assertEqual(len(self.jobs()), 1)

    def test_failed_decrypt_during_reads_reserves_nothing(self):
        revision, jobs = self.store.revision, self.jobs()
        self.counter.fail_open = True
        mark = self.counter.mark()
        with self.assertRaises(vault.VaultError):
            self.engine.submit({"prompt": "Unreadable for now"})
        self.assertEqual(self.counter.since(mark), (1, 0))
        self.assert_unchanged(revision, jobs)
        self.assertIsNone(getattr(self.store._batch, "db", None))
        self.engine.submit({"prompt": "Readable again"})
        self.assertEqual(len(self.engine.active), 1)

    def test_pending_outcome_keeps_its_own_write(self):
        # An outcome that could not be saved earlier is settled in its own
        # transaction, separate from the new job and from submit's reads.
        ref = self.engine.submit({"prompt": "Earlier"})
        work = self.engine.active[ref["id"]]
        self.counter.fail_write = True
        self.engine._finish(ref["id"], work, "done", answer="Saved later")
        self.counter.fail_write = False
        self.assertIn(ref["id"], self.engine._unsettled)
        mark = self.counter.mark()
        self.engine.submit({"prompt": "Next"})
        self.assertEqual(self.counter.since(mark)[1], 2)
        self.assertEqual(self.engine._unsettled, {})
        statuses = {j["id"]: j["status"] for j in self.jobs()}
        self.assertEqual(statuses[ref["id"]], "done")


if __name__ == "__main__":
    unittest.main()
