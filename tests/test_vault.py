"""End-to-end encrypted storage tests with isolated data and key directories."""

import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from system import vault
from system.memory import Memory
from system.store import Store, uid


class VaultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home, self.keys = root / "data", root / "keys"
        self.home.mkdir(mode=0o700)
        self.keys.mkdir(mode=0o700)
        self.db = self.home / "workspace.sqlite3"
        env = patch.dict(os.environ, AIOS_KEY_DIR=str(self.keys))
        env.start()
        self.addCleanup(env.stop)

    def assert_sealed(self, *markers):
        self.assertGreater(self.db.stat().st_size, 0)
        key, = self.keys.glob("*.key")
        self.assertEqual(key.stat().st_mode & 0o077, 0)
        for path in self.home.rglob("*"):
            if path.is_file():
                raw = path.read_bytes()
                for marker in [b"SQLite format 3", key.read_bytes(), *(m.encode() for m in markers)]:
                    self.assertFalse(marker in raw, f"Plaintext found in {path.name}")

    def _interrupted(self):
        store = Store(self.home)
        store.upload("kept.txt", "committed")
        # Simulate death after the staged file was synced but before rename.
        # Suppress the cleanup that a normal exception would have run.
        with patch("system.vault.os.replace", side_effect=OSError("interrupted")), \
                patch("system.vault.os.unlink", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                store.upload("partial.txt", "unpublished")
        staged, = self.home.glob(".saving-*")
        return staged

    def test_abandoned_snapshot_removed_only_after_successful_restore(self):
        staged = self._interrupted()
        live = self.db.read_bytes()
        unrelated = self.home / ".saving-elsewhere"
        unrelated.write_bytes(staged.read_bytes())
        self.db.write_bytes(live[:-1])
        with self.assertRaises(vault.pq.CryptoError):
            Store(self.home)
        self.assertTrue(staged.exists())
        self.db.write_bytes(live)
        self.assertEqual([r["name"] for r in Store(self.home).state()["files"]], ["kept.txt"])
        self.assertFalse(staged.exists())
        self.assertTrue(unrelated.exists())
        self.assertEqual(self.db.read_bytes(), live)

    def test_unrelated_file_at_staging_path_is_not_replaced_or_removed(self):
        staged = self._interrupted()
        backup = self.home / "backup"
        staged.rename(backup)
        staged.symlink_to(backup)
        Store(self.home).upload("second.txt", "new")
        self.assertTrue(staged.is_symlink())
        staged.unlink()
        os.link(backup, staged)
        Store(self.home).upload("third.txt", "new")
        self.assertTrue(staged.samefile(backup))
        staged.unlink()
        staged.write_bytes(b"other file")
        staged.chmod(0o600)
        Store(self.home).upload("fourth.txt", "new")
        self.assertEqual(staged.read_bytes(), b"other file")
        self.assertEqual(len(Store(self.home).state()["files"]), 4)

    def test_history_files_context_and_search_after_restart(self):
        store, chat = Store(self.home), uid()
        note, title = "Internal timetable 週末", "Unannounced launch"
        prompt, answer = "Review payment retries", "Disable duplicate submission"
        name, body = "private-checkout.md", "Replace the checkout button"
        Memory(store).change("save", dict(text=note, enabled=True, version=0))
        fid = store.upload(name, body)
        job = store.new_job(chat, prompt, "test")
        store.update(job, "done", answer=answer)
        store.edit_chat(chat, dict(title=title))
        reopened = Store(self.home)
        self.assertEqual(Memory(reopened).background(), note)
        self.assertEqual([row["content"] for row in reopened.history(chat)], [prompt, answer])
        self.assertEqual(reopened.file(fid)["content"], body)
        self.assertEqual(reopened.search("duplicate")["matches"][0]["title"], title)
        self.assertEqual(reopened.search("button")["matches"][0]["title"], name)
        self.assert_sealed(note, title, prompt, answer, name, body)

    def test_encrypted_workspace_without_receipts_keeps_context_and_history(self):
        # Version 0.9.0 omitted submissions. Write the old schema using
        # the same encrypted envelope and reopen it with the current store.
        from system.store import SCHEMA
        old = SCHEMA[:SCHEMA.index("CREATE TABLE IF NOT EXISTS submissions")] + \
              SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS events"):]
        note, chat, request = "Before the upgrade", uid(), uid()
        with vault.transaction(self.db, old) as db:
            db.execute("INSERT INTO workspace_context VALUES(1, ?, 1, 5)", (note,))
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (uid(), chat, "Old question", "Old reply", "local", "done", "", 1, 1, "chat"))
        store = Store(self.home)
        self.assertEqual(Memory(store).background(), note)
        new = store.new_job(chat, "New question", "local", receipt=(request, "test-digest"))
        store.update(new, "done", answer="New reply")
        reopened = Store(self.home)
        self.assertEqual(reopened.receipt(request), dict(id=new, chat=chat))
        self.assertEqual([r["content"] for r in reopened.history(chat)],
                         ["Old question", "Old reply", "New question", "New reply"])
        self.assert_sealed(note, "Old question", "New reply", request)

    def test_migration_recovers_committed_wal_and_preserves_versions(self):
        # Copy a quiescent database before closing the writer so its last commit
        # exists only in the WAL, as it would after an unexpected exit.
        source = self.home.parent / "legacy"
        note = "Keep the launch date private"
        with closing(sqlite3.connect(source)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE workspace_context(id INTEGER PRIMARY KEY, "
                       "note TEXT, enabled INTEGER, version INTEGER)")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("INSERT INTO workspace_context VALUES(1, ?, 1, 7)", (note,))
            db.commit()
            shutil.copyfile(source, self.db)
            shutil.copyfile(str(source) + "-wal", str(self.db) + "-wal")
        self.assertNotIn(note.encode(), self.db.read_bytes())
        first = Memory(Store(self.home))
        self.assertEqual(first.background(), note)
        self.assert_sealed(note)
        second = Memory(Store(self.home))
        for version in (7, 8):
            value = f"Updated project details {version}"
            second.change("save", dict(text=value, enabled=True, version=version))
            self.assertEqual(first.background(), value)
            self.assertEqual(Memory(Store(self.home)).background(), value)
            self.assert_sealed(note, value)

    def test_modified_ciphertext_is_rejected_without_overwrite(self):
        Store(self.home).upload("file.md", "Retain this content")
        raw = bytearray(self.db.read_bytes())
        raw[-1] ^= 1
        self.db.write_bytes(raw)
        with self.assertRaises(RuntimeError):
            Store(self.home)
        self.assertEqual(self.db.read_bytes(), raw)

    def test_missing_or_wrong_key_never_resets_workspace(self):
        fid = Store(self.home).upload("original.txt", "Keep this file")
        original = self.db.read_bytes()
        key, = self.keys.glob("*.key")
        seed = key.read_bytes()
        key.unlink()
        with self.assertRaises(RuntimeError):
            Store(self.home)
        self.assertEqual(list(self.keys.glob("*.key")), [])
        self.assertEqual(self.db.read_bytes(), original)
        wrong = os.urandom(len(seed))
        key.touch(mode=0o600)
        key.write_bytes(wrong)
        with self.assertRaises(RuntimeError):
            Store(self.home)
        self.assertEqual(key.read_bytes(), wrong)
        self.assertEqual(self.db.read_bytes(), original)
        key.write_bytes(seed)
        self.assertEqual(Store(self.home).file(fid)["content"], "Keep this file")

    def test_mismatched_workspace_or_missing_snapshot_does_not_reset(self):
        Store(self.home)
        other = Store(self.home.parent / "different")
        self.db.write_bytes(other.db.read_bytes())
        with self.assertRaisesRegex(RuntimeError, "another workspace"):
            Store(self.home)
        self.db.unlink()
        with self.assertRaisesRegex(RuntimeError, "missing"):
            Store(self.home)
        self.assertFalse(self.db.exists())

    def test_write_failure_preserves_last_snapshot_and_revision(self):
        store = Store(self.home)
        fid = store.upload("a.txt", "first")
        initial, revision = self.db.read_bytes(), store.revision
        with patch("system.vault.os.replace", side_effect=OSError("Disk full")):
            with self.assertRaises(OSError):
                store.upload("b.txt", "should not persist")
        self.assertEqual(store.revision, revision)
        self.assertEqual(self.db.read_bytes(), initial)
        self.assertEqual(Store(self.home).file(fid)["content"], "first")
        self.assertFalse(list(self.home.glob(".saving-*")))

    def test_no_crypto_does_not_fall_back_to_plaintext(self):
        from system import pqcrypto
        with patch.object(pqcrypto, "_lib", side_effect=pqcrypto.CryptoError("Unavailable")):
            with self.assertRaises(pqcrypto.CryptoError):
                Store(self.home)
        self.assertFalse(self.db.exists())

    def test_parallel_stores_keep_all_commits(self):
        from concurrent.futures import ThreadPoolExecutor
        stores = [Store(self.home) for _ in range(3)]
        with ThreadPoolExecutor(max_workers=3) as workers:
            ids = list(workers.map(lambda i: stores[i % 3].upload("memo.txt", str(i)), range(18)))
        reopened = Store(self.home)
        self.assertEqual([reopened.file(fid)["content"] for fid in ids], list(map(str, range(18))))

    def test_drafts_are_not_saved_in_browser_storage(self):
        web = Path(__file__).resolve().parents[1] / "web"
        for name in ("workspace.js", "actions.js"):
            self.assertNotIn("sessionStorage", (web / name).read_text())
        self.assertIn('id="prompt" autocomplete="off"', (web / "index.html").read_text())

    def test_workflows_and_events_are_sealed(self):
        import json
        from system.engine import Engine
        engine = Engine(self.home)
        self.addCleanup(engine.workflows.close)
        marker = "Delegate payment verification"
        rule = dict(engine.workflows.state()["templates"][2], name=marker)
        engine.workflows.change("save", {"workflow": rule})
        job = engine.store.new_job(uid(), "message", "test")
        engine.store.event(job, "read", "Private memo attached")
        restored = Engine(self.home)
        self.addCleanup(restored.workflows.close)
        self.assertIn(marker, json.dumps(restored.workflows.state()))
        self.assertIn("Private memo attached", json.dumps(restored.store.state()))
        self.assert_sealed(marker, "Private memo attached")

    def test_unsupported_legacy_schema_does_not_get_replaced(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("CREATE TABLE attachments(id INTEGER);"
                             "CREATE TABLE workspace_context(id INTEGER, note TEXT);"
                             "INSERT INTO workspace_context VALUES(1, 'keep this');")
        with self.assertRaisesRegex(RuntimeError, "Unrecognized workspace tables"):
            Store(self.home)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT note FROM workspace_context").fetchone()[0], "keep this")
        self.assertFalse(list(self.keys.glob("*.key")))

    def test_capsule_header_and_ciphertext_are_checked(self):
        store = Store(self.home)
        mem = Memory(store)
        first = self.db.read_bytes()
        mem.change("save", dict(text="This is private", enabled=True, version=0))
        second = self.db.read_bytes()
        self.assertNotEqual(first[24:1112], second[24:1112])
        for index in [7, 10, 28, 1115, 1148, -1]:
            damaged = bytearray(second)
            damaged[index] ^= 1
            self.db.write_bytes(damaged)
            with self.assertRaises(RuntimeError):
                mem.background()
            self.assertEqual(self.db.read_bytes(), damaged)
        self.db.write_bytes(second)
        self.assertEqual(mem.background(), "This is private")
