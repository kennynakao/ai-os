"""Local agent behavior with disposable files, no external model or desktop."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from system import agent_files
from system.local_agent import LocalAgent


class LocalAgentContinuity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root = base / "Agent"
        self.root.mkdir(mode=0o700)
        self.file = self.root / "draft.txt"
        self.file.write_bytes(b"old")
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

    def edit(self):
        read = self.plan("Change draft.txt",
                         {"tool":"file_read"}, {"path":"draft.txt"},
                         {"tool":"file_replace"}, {"path":"draft.txt","old":"old","new":"new"},
                         {"tool":"finish"}, {"answer":"The file was edited."})
        edit = self.step("next", self.step("approve", read))
        changed = self.step("approve", edit)
        self.assertEqual(self.file.read_bytes(), b"new")
        return changed

    def test_finished_edit_retains_undo_after_summary_and_close(self):
        changed = self.edit()
        done = self.step("next", changed)
        self.assertEqual(done["phase"], "done")
        self.assertEqual(done.get("undo"), changed["undo"])
        state = self.agent.change("cancel", {"id":done["id"]})
        self.assertEqual(state["last"].get("undo"), changed["undo"])
        self.agent.change("undo", {k:changed["undo"][k] for k in ("ticket","revision")})
        self.assertEqual(self.file.read_bytes(), b"old")

    def test_undo_invalidates_obsolete_result_and_finish(self):
        changed = self.edit()
        state = self.agent.change("undo", {k:changed["undo"][k] for k in ("ticket","revision")})
        self.assertEqual(self.file.read_bytes(), b"old")
        with self.assertRaises(ValueError):
            self.step("next", changed)
        self.assertNotEqual(state["turn"].get("outcome"), "complete")

    def test_overlapping_matches_do_not_offer_an_impossible_approval(self):
        self.file.write_text("aaa")
        read = self.plan("Edit draft.txt", {"tool":"file_read"}, {"path":"draft.txt"},
                         {"tool":"file_replace"}, {"path":"draft.txt","old":"aa","new":"replacement"})
        result = self.step("approve", read)
        with self.assertRaisesRegex(ValueError, "exactly once"):
            self.step("next", result)

    def test_filename_is_not_a_copy_instruction(self):
        (self.root / "copy.txt").write_text("The launch is Friday.")
        read = self.plan("Summarize copy.txt", {"answer":"Launch is Friday."})
        result = self.step("next", self.step("approve", read))
        self.assertEqual(result["outcome"], "complete", result["answer"])

    def test_long_summary_must_report_incomplete_coverage_without_relying_on_model(self):
        self.file.write_text("first. " * 500 + "Unseen conclusion.")
        read = self.plan("Summarize draft.txt", {"answer":"All done."})
        result = self.step("next", self.step("approve", read))
        self.assertNotIn("Unseen conclusion.", self.infer.call_args.args[1])
        self.assertIn("partial", result["answer"].lower())

    def test_after_directory_sync_error_new_file_keeps_existing_checkpoint(self):
        tools = agent_files.Files(self.root)
        self.addCleanup(tools.close)
        rev = tools.call("file_read", {"path":"draft.txt"})["revision"]
        real = os.fsync
        target = self.root.stat().st_ino
        def fail_parent_only(fd):
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode) and info.st_ino == target:
                raise OSError("simulated directory synchronization error")
            return real(fd)
        with patch.object(agent_files.os, "fsync", side_effect=fail_parent_only):
            try:
                tools.call("file_write", {"path":"draft.txt","text":"new","revision":rev})
            except (ValueError, OSError, RuntimeError):
                pass
        if self.file.read_bytes() != b"old":
            records = tools.trash()["entries"]
            self.assertTrue(records, "Previous bytes were discarded even though the new file was published.")
            tools.revert(records[0]["ticket"], tools.call("file_read", {"path":"draft.txt"})["revision"])
            self.assertEqual(self.file.read_bytes(), b"old")

    def test_newest_recovery_record_is_visible_when_trash_full(self):
        tools = agent_files.Files(self.root)
        self.addCleanup(tools.close)
        trash = self.root / agent_files.TRASH
        trash.mkdir(mode=0o700)
        for index, name in enumerate(("a.txt","b.txt","c.txt")):
            record = trash / ("%032x" % index)
            record.write_bytes(name.encode() + b"\nfixture")
            os.utime(record, (100+index, 100+index))
        with patch.object(agent_files, "_TRASH_LIMIT", 2):
            page = tools.trash()
        self.assertEqual([entry["path"] for entry in page["entries"]], ["c.txt","b.txt"])

    def test_undo_from_another_tab_during_a_summary_invalidates_stale_read(self):
        changed = self.edit()
        undo = changed["undo"]
        self.step("cancel", changed)
        read = self.plan("Summarize draft.txt in one sentence.", {"answer":"The text is new."})
        pending = self.step("approve", read)
        self.agent.change("undo", {k:undo[k] for k in ("ticket","revision")})
        self.assertEqual(self.file.read_bytes(), b"old")
        with self.assertRaises(ValueError):
            self.step("next", pending)
