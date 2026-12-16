"""Verify file outcomes against actual actions using an offline planner stub."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from system.local_agent import LocalAgent


class FileActionOutcomes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "Agent"
        self.root.mkdir(mode=0o700)
        self.file = self.root / "draft.txt"
        self.file.write_text("original")
        engine = Mock()
        engine.store.home = base / "workspace"
        engine.inventory.return_value = {"models":[{"name":"test:small"}]}
        self.infer = engine.workflows._infer
        self.agent = LocalAgent(engine, Mock(status=lambda: {"state":"ready"}), self.root)
        self.agent._browser = lambda: False
        self.addCleanup(self.agent.close)

    def plan(self, goal, *outputs):
        self.infer.side_effect = [json.dumps(obj) for obj in outputs]
        return self.agent.change("plan", {"model":"test:small","goal":goal})["turn"]

    def step(self, action, turn):
        return self.agent.change(action, {"id":turn["id"]})["turn"]

    def test_unperformed_edit_is_not_a_success(self):
        read = self.plan("Edit draft.txt and change original to updated.",
                         {"tool":"file_read"}, {"path":"draft.txt"},
                         {"tool":"finish"}, {"answer":"Changed original to updated."})
        result = self.step("next", self.step("approve", read))
        self.assertEqual(self.file.read_text(), "original")
        self.assertEqual(result["outcome"], "partial")
        self.assertNotIn("Changed original to updated.", result["answer"])

    def test_unperformed_creation_never_claims_success(self):
        proposed = self.plan("Create a file called report.txt containing exactly Hello there",
                             {"tool":"file_list"}, {},
                             {"tool":"finish"}, {"answer":"I created report.txt."})
        result = self.step("next", self.step("approve", proposed))
        self.assertFalse((self.root / "report.txt").exists())
        self.assertEqual(result["outcome"], "partial")
        self.assertNotIn("I created report.txt.", result["answer"])

    def test_missed_copy_does_not_repeat_model_false_claim(self):
        made = self.plan("Put a copy of draft.txt in a new archive folder",
                         {"tool":"file_mkdir"}, {"path":"archive"},
                         {"tool":"finish"}, {"answer":"Copied draft.txt into archive."})
        done = self.step("next", self.step("approve", made))
        self.assertEqual(done["outcome"], "partial")
        self.assertFalse((self.root / "archive" / "draft.txt").exists())
        self.assertNotIn("Copied draft.txt into archive.", done["answer"])

    def test_verify_move_requires_actual_absence_not_failed_read(self):
        read = self.plan("Rename draft.txt to final.txt")
        move = self.step("next", self.step("approve", read))
        real = self.agent.tools.call
        def change_and_conflict(name, args):
            if name != "file_move":
                return real(name, args)
            value = real(name, args)
            self.file.mkdir()
            return value
        self.agent.tools.call = change_and_conflict
        result = self.step("approve", move)
        self.assertTrue(self.file.exists())
        self.assertNotEqual(result["outcome"], "complete")
        self.assertNotIn("original name is gone", result["answer"])
