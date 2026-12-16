"""Cross-device follow-ups use the transcript that was visible at Send."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system.engine import Engine
from system.store import uid


class FollowUpTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        keys = patch.dict(os.environ, AIOS_KEY_DIR=str(home / "keys"))
        keys.start()
        self.addCleanup(keys.stop)
        self.app = Engine(home / "workspace")
        self.addCleanup(self.app.workflows.close)
        # Stop at the approval prompt. Never make a provider call.
        self.app.inventory = lambda: dict(online=True, models=[], cloud=["openai"])
        self.app.store.set_prefs(True, "ask")
        self.chat = uid()
        self.first = self.add_turn("First question")
        self.request = dict(chat=self.chat, prompt="Follow-up", model="openai",
                            request_id=uid(), expected_last_turn=self.first)

    def add_turn(self, question):
        job = self.app.store.new_job(self.chat, question, "local")
        self.app.store.update(job, "done", answer="Answer")
        return job

    def rejected(self, request):
        before = self.app.store.messages(self.chat)
        with self.assertRaises(ValueError):
            self.app.submit(request)
        self.assertEqual(self.app.store.messages(self.chat), before)
        self.assertIsNone(self.app.store.receipt(request["request_id"]))
        self.assertFalse(self.app.active)

    def test_blank_chat_never_has_a_previous_turn(self):
        self.rejected(dict(self.request, chat=""))

    def test_reusing_a_receipt_with_a_different_parent_is_rejected(self):
        accepted = self.app.submit(self.request)
        self.app.control(accepted["id"], "stop")
        with self.assertRaisesRegex(ValueError, "different message"):
            self.app.submit(dict(self.request, expected_last_turn=accepted["id"]))

    def test_deleted_chat_cannot_be_recreated_by_a_stale_follow_up(self):
        self.app.change("delete", dict(kind="chat", id=self.chat))
        self.rejected(self.request)

    def test_newer_turn_requires_a_refresh_before_sending(self):
        other = self.add_turn("Question from phone")
        self.rejected(self.request)
        self.app.submit(dict(self.request, expected_last_turn=other, request_id=uid()))
        self.assertEqual(len(self.app.active), 1)

    def test_receipt_lookup_precedes_the_turn_check(self):
        accepted = self.app.submit(self.request)
        self.app.control(accepted["id"], "stop")
        self.add_turn("Question from phone")
        self.assertEqual(self.app.submit(self.request), accepted)
        self.assertFalse(self.app.active)

    def test_resume_after_clock_correction_keeps_the_real_parent_and_history(self):
        store = self.app.store
        # A suspended guest wakes with a corrected clock. Two timestamps also tie.
        with store.batch():
            for number, now in enumerate((400, 400, 200, 300, 301)):
                with patch("system.store.time.time", return_value=now):
                    latest = self.add_turn(f"Resume {number}")
        self.rejected(self.request)
        self.assertEqual([t["question"] for t in store.messages(self.chat)],
                         ["First question"] + [f"Resume {i}" for i in range(5)])
        self.assertEqual([t["content"] for t in store.history(self.chat) if t["role"] == "user"],
                         [f"Resume {i}" for i in range(1, 5)])
        self.assertEqual(store.state()["chats"][0]["title"], "First question")
        self.assertEqual(store.state()["jobs"][0]["id"], latest)
        self.assertEqual(store.search("Resume 4")["matches"][0]["title"], "First question")
        accepted = self.app.submit(dict(self.request, expected_last_turn=latest))
        self.assertEqual(self.app.messages(self.chat)[-1]["id"], accepted["id"])
        self.app.control(accepted["id"], "stop")

    def test_latest_chat_turn_ignores_unrelated_downloads(self):
        self.app.store.new_job(self.chat, "Install", "local", kind="download")
        self.assertEqual(self.app.submit(self.request)["chat"], self.chat)

    def test_rejects_malformed_or_unrelated_ids(self):
        for turn in ("", 123, "not an id", uid()):
            with self.subTest(turn=turn):
                self.rejected(dict(self.request, expected_last_turn=turn))
