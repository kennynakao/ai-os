"""A lost upload response may be retried without importing or triggering twice."""

from concurrent.futures import ThreadPoolExecutor
import errno
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from system import vault, workflows
from system.engine import Engine
from system.store import SCHEMA, Store, uid

REAL_WRITE = vault._write


class UploadReceipts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home = root / "workspace"
        keys = root / "keys"
        keys.mkdir(mode=0o700)
        env = patch.dict(os.environ, AIOS_KEY_DIR=str(keys), AIOS_GUEST="0")
        env.start()
        self.addCleanup(env.stop)
        self.engine = self.open_engine()
        hook = patch.object(self.engine.workflows, "imported")
        self.imported = hook.start()
        self.addCleanup(hook.stop)
        self.items = [dict(name="a.md", content="private-alpha"), dict(name="b.md", content="private-beta")]

    def open_engine(self):
        engine = Engine(self.home)
        self.addCleanup(engine.workflows.close)
        return engine

    def files(self, engine=None):
        return [(f["id"], f["name"]) for f in (engine or self.engine).store.state()["files"]]

    def receipts(self):
        with vault.transaction(self.home / "workspace.sqlite3", SCHEMA) as db:
            return [dict(r) for r in db.execute("SELECT * FROM upload_receipts")]

    def many(self, rid, items=None, engine=None):
        return (engine or self.engine).change(
            "upload-many", {"items": self.items if items is None else items, "request_id": rid})

    # Exact replay

    def test_exact_retry_returns_original_ids_once(self):
        rid = uid()
        first = self.many(rid)
        self.assertEqual(set(first), {"ids"})
        again = self.many(rid)
        self.assertEqual(again, dict(first, replayed=True))
        self.assertEqual(len(self.files()), 2)
        self.assertEqual(self.imported.call_count, 2)  # Once per file, never again.

        one = dict(name="c.md", content="private-gamma", request_id=uid())
        ref = self.engine.change("upload", one)
        self.assertEqual(set(ref), {"id"})
        self.assertEqual(self.engine.change("upload", one), dict(ref, replayed=True))
        self.assertEqual(len(self.files()), 3)
        self.assertEqual(self.imported.call_count, 3)

    def test_legacy_callers_are_unchanged(self):
        one = dict(name="a.md", content="same")
        a = self.engine.change("upload", one)
        b = self.engine.change("upload", one)
        self.assertEqual(set(a), {"id"})
        self.assertNotEqual(a["id"], b["id"])
        many = self.engine.change("upload-many", {"items": self.items})
        self.assertEqual(set(many), {"ids"})
        self.assertEqual(len(self.files()), 4)
        self.assertEqual(self.receipts(), [])
        self.assertEqual(len(self.engine.store.upload_many(self.items)), 2)

    def test_retry_survives_restart(self):
        rid = uid()
        first = self.many(rid)
        restarted = self.open_engine()
        with patch.object(restarted.workflows, "imported") as hook:
            self.assertEqual(self.many(rid, engine=restarted), dict(first, replayed=True))
            hook.assert_not_called()
        self.assertEqual(len(self.files(restarted)), 2)

    # Mismatch and invalid IDs

    def test_same_id_for_a_different_upload_is_refused(self):
        rid = uid()
        self.many(rid)
        a, b = self.items
        changes = [
            [b, a],                                      # Order is part of the intent.
            [a],
            [a, dict(b, content="private-beta!")],
            [a, dict(b, name="c.md")],
        ]
        for items in changes:
            with self.subTest(items=items), self.assertRaisesRegex(ValueError, "different upload"):
                self.many(rid, items)
        # The same selection sent to the other endpoint is a different request.
        single = uid()
        self.engine.change("upload", dict(a, request_id=single))
        with self.assertRaisesRegex(ValueError, "different upload"):
            self.many(single, [a])
        self.assertEqual(len(self.files()), 3)
        self.assertEqual(self.imported.call_count, 3)

    def test_invalid_request_ids_are_refused_before_saving(self):
        for bad in (None, 7, "", "A" * 32, uid()[:31], uid() + "0", "g" * 32, " " + uid()[1:]):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "Invalid identifier"):
                    self.many(bad)
                with self.assertRaisesRegex(ValueError, "Invalid identifier"):
                    self.engine.change("upload", dict(self.items[0], request_id=bad))
        with self.assertRaisesRegex(ValueError, "Invalid identifier"):
            self.engine.store.receipted_upload("upload", [self.items[0]], "x")
        self.assertEqual(self.files(), [])
        self.imported.assert_not_called()

    def test_invalid_selection_reuses_store_validation(self):
        rid = uid()
        for items in ([], self.items * 3, [dict(name="bad/name", content="x")],
                      [self.items[0], dict(name="empty.md", content=" ")]):
            with self.subTest(items=items), self.assertRaises(ValueError):
                self.many(rid, items)
        self.assertEqual(self.receipts(), [])
        # The ID was never consumed by a refused selection.
        self.assertEqual(set(self.many(rid)), {"ids"})

    # Deletion fails closed

    def test_retry_after_deleting_a_file_never_recreates_it(self):
        rid = uid()
        first, second = self.many(rid)["ids"]
        self.engine.change("delete", dict(kind="file", id=second))
        with self.assertRaisesRegex(ValueError, "deleted"):
            self.many(rid)
        self.assertEqual([fid for fid, _ in self.files()], [first])
        self.assertEqual(self.imported.call_count, 2)
        # Still refused after a restart.
        with self.assertRaisesRegex(ValueError, "deleted"):
            self.many(rid, engine=self.open_engine())
        self.assertEqual(len(self.files()), 1)

    # Storage failures

    def test_failed_vault_write_saves_nothing_and_retry_imports_once(self):
        rid = uid()
        failures = []

        def disk(path, data, *, new=False):
            if path.name == "workspace.sqlite3" and not failures:
                failures.append(path)
                raise OSError(errno.ENOSPC, "No space left on device")
            return REAL_WRITE(path, data, new=new)

        with patch.object(vault, "_write", disk):
            with self.assertRaises(OSError):
                self.many(rid)
            self.assertEqual(failures, [self.home / "workspace.sqlite3"])
            self.assertEqual(self.files(), [])
            self.assertEqual(self.receipts(), [])
            self.imported.assert_not_called()
            first = self.many(rid)
        self.assertEqual(set(first), {"ids"})
        self.assertEqual(self.many(rid), dict(first, replayed=True))
        self.assertEqual(len(self.files()), 2)
        self.assertEqual(self.imported.call_count, 2)

    def test_unconfirmed_sync_is_committed_and_replayed(self):
        # The rename took effect but the directory sync failed: the import is
        # committed, so a retry must replay it rather than import again.
        rid = uid()
        with patch.object(vault, "_sync_dir", side_effect=OSError("sync failed")):
            first = self.many(rid)
        self.assertTrue(self.engine.store.warning)
        self.assertEqual(self.many(rid), dict(first, replayed=True))
        self.assertEqual(len(self.files()), 2)

    def test_lost_response_after_commit_replays_without_reimport(self):
        rid = uid()
        with patch.object(self.engine.workflows, "imported", side_effect=ConnectionResetError):
            with self.assertRaises(ConnectionResetError):
                self.many(rid)
        replay = self.many(rid)
        self.assertTrue(replay["replayed"])
        self.assertEqual(len(self.files()), 2)
        self.imported.assert_not_called()

    # Concurrency

    def test_concurrent_retries_import_once(self):
        rid = uid()
        with ThreadPoolExecutor(max_workers=6) as pool:
            replies = list(pool.map(lambda _: self.many(rid), range(6)))
        fresh = [r for r in replies if "replayed" not in r]
        self.assertEqual(len(fresh), 1)
        self.assertTrue(all(r == dict(fresh[0], replayed=True) for r in replies if r is not fresh[0]))
        self.assertEqual(len(self.files()), 2)
        self.assertEqual(self.imported.call_count, 2)

    def test_concurrent_retries_from_separate_servers_import_once(self):
        # Two Store objects share only the file lock, as separate processes do.
        rid = uid()
        stores = [Store(self.home) for _ in range(4)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(
                lambda s: s.receipted_upload("upload-many", self.items, rid), stores))
        self.assertEqual(sorted(flag for _, flag in replies), [False, True, True, True])
        self.assertEqual(len({tuple(ids) for ids, _ in replies}), 1)
        self.assertEqual(len(self.files()), 2)
        self.assertEqual(len(self.receipts()), 1)

    # Privacy

    def test_receipt_holds_no_names_or_contents_and_never_syncs(self):
        rid = uid()
        ids = self.many(rid)["ids"]
        row, = self.receipts()
        self.assertEqual(set(row), {"request_id", "digest", "ids", "created"})
        self.assertEqual(json.loads(row["ids"]), ids)
        self.assertRegex(row["digest"], "^[0-9a-f]{64}$")
        dumped = json.dumps(row)
        for item in self.items:
            self.assertNotIn(item["name"], dumped)
            self.assertNotIn(item["content"], dumped)
        # Everything sync publishes from storage and workflows, without probing providers.
        state = json.dumps([self.engine.store.state(), self.engine.workflows.state(),
                            self.engine.store.messages(uid())])
        self.assertNotIn(row["digest"], state)
        self.assertNotIn(rid, state)
        self.assertNotIn("upload_receipts", state)
        raw = (self.home / "workspace.sqlite3").read_bytes()
        self.assertNotIn(rid.encode(), raw)
        self.assertNotIn(b"private-alpha", raw)

    def test_digest_is_salted_by_request_id(self):
        rows = Store._upload_rows(self.items)
        a = Store.upload_digest("upload-many", uid(), rows)
        b = Store.upload_digest("upload-many", uid(), rows)
        self.assertNotEqual(a, b)
        # Field boundaries cannot be shifted to collide.
        x = Store._upload_rows([dict(name="ab", content="c")])
        y = Store._upload_rows([dict(name="a", content="bc")])
        rid = uid()
        self.assertNotEqual(Store.upload_digest("upload", rid, x), Store.upload_digest("upload", rid, y))

    # Schema and retention

    def test_receipt_table_is_absent_from_snapshot_until_used(self):
        self.engine.change("upload", self.items[0])
        with self.engine.store.connect() as db:
            self.assertNotIn("upload_receipts", json.loads(vault._dump(db)))
        self.many(uid())
        with self.engine.store.connect() as db:
            self.assertIn("upload_receipts", json.loads(vault._dump(db)))

    def test_old_snapshot_without_receipt_table_migrates(self):
        old = SCHEMA[:SCHEMA.index("CREATE TABLE IF NOT EXISTS upload_receipts")]
        with vault.transaction(self.home / "workspace.sqlite3", old) as db:
            self.assertNotIn("upload_receipts",
                             {r[0] for r in db.execute("SELECT name FROM sqlite_master")})
            db.execute("INSERT INTO files VALUES(?,?,?,?,?)", (uid(), "old.md", 4, "kept", 1.0))
        rid = uid()
        ids, replayed = Store(self.home).receipted_upload("upload", [self.items[0]], rid)
        self.assertFalse(replayed)
        reopened = Store(self.home)
        self.assertEqual(reopened.receipted_upload("upload", [self.items[0]], rid), (ids, True))
        self.assertEqual(sorted(f["name"] for f in reopened.state()["files"]), ["a.md", "old.md"])

    def set_ages(self, *ages):
        now = time.time()
        with self.engine.store.connect() as db:
            for n, age in enumerate(ages):
                db.execute("INSERT INTO upload_receipts VALUES(?,?,?,?)",
                           (uid(), "0" * 64, json.dumps([uid()]), now - age - n * 1e-3))

    def ages(self):
        now = time.time()
        return sorted(round((now - r["created"]) / 3600) for r in self.receipts())

    def test_retention_drops_expired_receipts(self):
        day = 24 * 3600
        self.set_ages(8 * day, 2 * day, 60)
        self.many(uid())
        self.assertEqual(self.ages(), [0, 0, 48])

    def test_many_recent_uploads_do_not_block_new_imports_or_displace_receipts(self):
        rid = uid()
        original = self.many(rid)
        self.set_ages(*([60] * 1000))
        self.many(uid())
        self.assertEqual(self.many(rid), dict(original, replayed=True))
        self.assertEqual(len(self.receipts()), 1002)
        self.assertEqual(self.imported.call_count, 4)

    def test_missing_or_expired_retry_cannot_restore_deleted_files(self):
        rid = uid()
        retry = dict(request_id=rid, items=self.items, replay_only=True)
        with self.assertRaisesRegex(ValueError, "No upload receipt"):
            self.engine.change("upload-many", retry)
        original = self.many(rid)
        self.assertEqual(self.engine.change("upload-many", retry), dict(original, replayed=True))
        for fid in original["ids"]:
            self.engine.change("delete", dict(kind="file", id=fid))
        with self.engine.store.connect() as db:
            db.execute("UPDATE upload_receipts SET created=0")
        self.many(uid(), [dict(name="other.txt", content="other")])
        with self.assertRaisesRegex(ValueError, "No upload receipt"):
            self.engine.change("upload-many", retry)
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(self.imported.call_count, 3)
        for invalid in (None, "false", 1):
            with self.assertRaises(ValueError):
                self.engine.change("upload-many", dict(retry, replay_only=invalid))
        with self.assertRaises(ValueError):
            self.engine.change("upload", dict(self.items[0], replay_only=True))

    def test_failed_write_cannot_prune_receipt(self):
        rid = uid()
        original = self.many(rid)
        with self.engine.store.connect() as db:
            db.execute("UPDATE upload_receipts SET created=0")
        with patch.object(vault, "_write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.many(uid())
        self.assertEqual(self.many(rid), dict(original, replayed=True))
        self.assertEqual(self.imported.call_count, 2)


class UploadReceiptWorkflows(unittest.TestCase):
    """End to end with a real file_imported rule: one run per imported file."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "keys").mkdir(mode=0o700)
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(root / "keys"))
        env.start()
        self.addCleanup(env.stop)
        hw = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                  thermal="nominal", source="test", temp_c=None)
        inventory = {"models": [dict(name="tiny:1b", size=100 << 20, loaded=True)],
                     "online": True, "cloud": ["openai"]}
        for name, value in (("compute.hardware", hw), ("providers.inventory", inventory),
                            ("providers.chat", "Summary"), ("desktop_actions.available", False)):
            fake = patch("system.workflows." + name, return_value=value)
            fake.start()
            self.addCleanup(fake.stop)
        self.home = root / "workspace"
        self.engine = Engine(self.home)
        self.addCleanup(self.engine.workflows.close)

    def runs(self, engine):
        worker = engine.workflows.worker
        if worker:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        return engine.workflows.state()["runs"]

    def test_replays_and_failed_writes_never_duplicate_file_imported_runs(self):
        w = self.engine.workflows
        rule = next(t for t in w.state()["templates"] if t["trigger"] == "file_imported")
        self.engine.change("workflow/save", {"workflow": dict(rule, enabled=True)})
        body = {"items": [dict(name="a.md", content="x"), dict(name="b.md", content="y")],
                "request_id": uid()}
        failed = []

        def disk(path, data, *, new=False):
            if path.name == "workspace.sqlite3" and not failed:
                failed.append(True)
                raise OSError(errno.ENOSPC, "No space left on device")
            return REAL_WRITE(path, data, new=new)

        with patch.object(vault, "_write", disk):
            with self.assertRaises(OSError):
                self.engine.change("upload-many", body)
        self.assertEqual(self.runs(self.engine), [])
        first = self.engine.change("upload-many", body)
        self.assertEqual(self.engine.change("upload-many", body), dict(first, replayed=True))
        rows = self.runs(self.engine)
        self.assertEqual(sorted(r["source"] for r in rows), ["a.md", "b.md"])
        restarted = Engine(self.home)
        self.addCleanup(restarted.workflows.close)
        self.assertTrue(restarted.change("upload-many", body)["replayed"])
        self.assertEqual(sorted(r["source"] for r in self.runs(restarted)), ["a.md", "b.md"])
        self.assertEqual(workflows.providers.chat.call_count, 2)


if __name__ == "__main__":
    unittest.main()
