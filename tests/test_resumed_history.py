"""Guest resume can roll the wall clock back or give many writes the same timestamp."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system.engine import Engine
from system.store import Store, uid
from system.workflows import RECENT


class ResumedHistory(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        keys = patch.dict(os.environ, AIOS_KEY_DIR=str(root / "keys"))
        keys.start()
        self.addCleanup(keys.stop)
        self.home = root / "data"
        self.engine = Engine(self.home)
        self.addCleanup(self.engine.workflows.close)
        self.store = self.engine.store

    def turn(self, chat, question):
        key = self.store.new_job(chat, question, "test")
        self.store.update(key, "done", answer="Answer")
        return key

    def test_sidebar_order_and_last_turn_time_after_restart(self):
        chats = ["1" * 32, "2" * 32, "3" * 32, "4" * 32]
        with self.store.batch():
            for i, now in enumerate((900, 800, 1200, 310)):
                with patch("system.store.time.time", return_value=now):
                    self.turn(chats[i], f"Chat {i}")
            with patch("system.store.time.time", return_value=310):
                self.turn(chats[1], "Continue")
        self.store.edit_chat(chats[0], dict(pinned=True))
        rows = Store(self.home).state()["chats"]
        self.assertEqual([x["id"] for x in rows], [chats[i] for i in (0, 1, 3, 2)])
        self.assertEqual((rows[1]["title"], rows[1]["count"], rows[1]["updated"]),
                         ("Chat 1", 2, 310))

    def test_data_map_and_search_agree_despite_clock_correction(self):
        files, jobs = [], []
        with self.store.batch():
            for i in range(210):
                with patch("system.store.time.time", return_value=600 - i // 2):
                    jobs.append(self.turn(uid(), "example " + str(i)))
                    files.append(self.store.upload(f"{i}.md", "example"))
        reopened = Store(self.home)
        state = reopened.state()
        self.assertEqual([f["id"] for f in state["files"]], files[::-1])
        self.assertEqual([j["id"] for j in state["jobs"]], jobs[:-201:-1])
        results = reopened.search("example")["matches"]
        self.assertEqual([r["job"] for r in results if r["kind"] == "chat"], jobs[:-7:-1])
        self.assertEqual([r["id"] for r in results if r["kind"] == "file"], files[:-7:-1])

    def test_most_recent_run_remains_visible_and_survives_next_run(self):
        hooks = self.engine.workflows
        rule = hooks.change("save", {"workflow": dict(name="Copy", trigger="manual",
                            enabled=False, steps=[dict(action="save", name="copy.md")])})["workflow"]
        with self.store.connect() as db:
            db.executemany("INSERT INTO workflow_runs VALUES (?,?,?,?,?,?,?,?,?)",
                           [(uid(), rule["id"], "Copy", "done", 0, 999, "Manual", "", None)
                            for _ in range(RECENT)])
        recent = []
        for text in ("one", "two"):
            with patch("system.workflows.time.time", return_value=100):
                ref = hooks.change("run", dict(id=rule["id"], input=text))
                worker = hooks.worker
                if worker:
                    worker.join(5)
                    self.assertFalse(worker.is_alive())
            recent.insert(0, ref["id"])
        rows = hooks.state()["runs"]
        self.assertEqual(len(rows), RECENT)
        self.assertEqual([r["id"] for r in rows[:2]], recent)
        self.assertEqual([self.store.file(r["file_id"])["content"] for r in rows[:2]],
                         ["two", "one"])
