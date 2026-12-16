"""A timeout may occur after the server has durably accepted a send."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system.engine import Engine
from system.store import uid


class SubmissionRetry(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        keys = patch.dict(os.environ, AIOS_KEY_DIR=str(self.home / "keys"))
        keys.start()
        self.addCleanup(keys.stop)
        self.app = self.open_engine()
        self.app.store.set_prefs(True, "ask")
        self.body = dict(prompt="What changed?", chat="", model="openai", request_id=uid())

    def open_engine(self):
        app = Engine(self.home / "workspace")
        self.addCleanup(app.workflows.close)
        app.inventory = lambda: {"online": True, "models": [], "cloud": ["openai"]}
        return app

    def test_no_duplicate_approval_across_overlapping_retries_and_restart(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(self.app.submit, [self.body] * 4))
        self.assertEqual(replies, [replies[0]] * 4)
        self.assertEqual(len(self.app.active), 1)
        self.assertEqual(len(self.app.store.state()["jobs"]), 1)
        restarted = self.open_engine()
        self.assertEqual(restarted.submit(self.body), replies[0])
        self.assertFalse(restarted.active)
        self.assertEqual(len(restarted.store.state()["jobs"]), 1)
        restarted.store.delete("chat", replies[0]["chat"])
        with restarted.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM submissions").fetchone()[0], 0)

    def test_checking_status_never_enqueues_a_request(self):
        request = {"request_id": self.body["request_id"]}
        self.assertIsNone(self.app.change("submission-status", request)["receipt"])
        self.assertFalse(self.app.active)
        ref = self.app.submit(self.body)
        self.assertEqual(self.app.change("submission-status", request), {"receipt": ref})
        self.assertEqual(len(self.app.active), 1)

    def test_replay_only_matches_the_exact_intent(self):
        a, b = [self.app.store.upload(n, "source") for n in ("a.txt", "b.txt")]
        data = dict(self.body, files=[a, b])
        ref = self.app.submit(data)
        for change in [dict(files=[b, a]), dict(prompt="different"), dict(chat=ref["chat"]),
                       dict(model="auto"), dict(harness="compare"), dict(request_id=123)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.app.submit(dict(data, **change))
        self.assertEqual(self.app.submit(data), ref)
        # New intentional submissions can repeat the text.
        other = self.app.submit(dict(data, request_id=uid()))
        self.assertNotEqual(other["id"], ref["id"])
