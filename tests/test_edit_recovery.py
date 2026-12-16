"""Edit, undo and restore stay recoverable when cleanup or directory sync fails after a commit."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from system import agent_files
from system.agent_files import Files, TRASH

_real_fsync = os.fsync
_real_unlink = os.unlink


def _failing_fsync(folder):
    """Fail os.fsync only for the given directory, as a disk error would."""
    def fsync(fd):
        if os.path.samestat(os.fstat(fd), os.stat(folder)):
            raise OSError(5, "Input/output error")
        return _real_fsync(fd)
    return patch("system.agent_files.os.fsync", side_effect=fsync)


def _failing_unlink(predicate, folder=None):
    """Fail os.unlink for matching names, optionally only inside one directory."""
    def unlink(path, *, dir_fd=None):
        if (isinstance(path, str) and predicate(path)
                and (folder is None or (dir_fd is not None
                                        and os.path.samestat(os.fstat(dir_fd), os.stat(folder))))):
            raise PermissionError(1, "Operation not permitted")
        return _real_unlink(path, dir_fd=dir_fd)
    return patch("system.agent_files.os.unlink", side_effect=unlink)


def _tickets(root):
    trash = root / TRASH
    return sorted(p.name for p in trash.iterdir() if agent_files._TICKET.fullmatch(p.name)) if trash.exists() else []


@unittest.skipUnless(sys.platform in ("darwin", "linux"), "Needs POSIX directory descriptors")
class PublishRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "agent"
        self.files = Files(self.root)
        self.addCleanup(self.files.close)
        # An existing private Trash, so only the folder under test fails to sync.
        (self.root / TRASH).mkdir(mode=0o700)

    def call(self, tool, **args):
        result = self.files.call("file_" + tool, args)
        self.assertEqual(result, json.loads(json.dumps(result)))
        return result

    def test_sync_failure_after_replace_keeps_backup_and_reports_saved(self):
        rev = self.call("write", path="note.txt", text="alpha beta")["revision"]
        with _failing_fsync(self.root):
            edited = self.call("replace", path="note.txt", old="alpha", new="gamma", revision=rev)
        self.assertEqual((self.root / "note.txt").read_text(), "gamma beta")
        self.assertIn("flushed", edited["warning"])
        self.assertIn(edited["backup"], _tickets(self.root))
        undone = self.files.revert(edited["backup"], edited["revision"])
        self.assertEqual((self.root / "note.txt").read_text(), "alpha beta")
        self.assertEqual(undone["revision"], rev)
        self.assertNotIn("warning", undone)

    def test_sync_failure_after_overwrite_keeps_backup(self):
        rev = self.call("write", path="note.txt", text="one\ntwo\n")["revision"]
        with _failing_fsync(self.root):
            edited = self.call("write", path="note.txt", text="short", revision=rev)
        self.assertIn("warning", edited)
        self.files.revert(edited["backup"], edited["revision"])
        self.assertEqual((self.root / "note.txt").read_text(), "one\ntwo\n")

    def test_failure_before_replace_still_discards_backup_and_staging(self):
        rev = self.call("write", path="note.txt", text="first")["revision"]
        with patch("system.agent_files.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(ValueError):
                self.call("write", path="note.txt", text="second", revision=rev)
        self.assertEqual((self.root / "note.txt").read_text(), "first")
        self.assertEqual(_tickets(self.root), [])
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [TRASH, "note.txt"])

    def test_staging_cleanup_error_does_not_mask_the_real_failure(self):
        rev = self.call("write", path="note.txt", text="first")["revision"]
        with patch("system.agent_files._check", side_effect=ValueError("File changed. Read it again.")), \
                _failing_unlink(lambda name: name.startswith(".staging-"), self.root):
            with self.assertRaisesRegex(ValueError, "File changed"):
                self.call("write", path="note.txt", text="second", revision=rev)
        self.assertEqual((self.root / "note.txt").read_text(), "first")
        self.assertEqual(_tickets(self.root), [])

    def test_backup_that_cannot_be_made_durable_blocks_the_edit(self):
        rev = self.call("write", path="note.txt", text="keep me")["revision"]
        for failure in (_failing_fsync(self.root / TRASH),
                        _failing_unlink(lambda name: name.startswith(".staging-"))):
            with self.subTest(failure=failure), failure:
                with self.assertRaisesRegex(ValueError, "backup checkpoint"):
                    self.call("replace", path="note.txt", old="keep", new="lose", revision=rev)
            self.assertEqual((self.root / "note.txt").read_text(), "keep me")
            self.assertEqual(_tickets(self.root), [])

    def test_new_trash_folder_must_sync_before_the_edit(self):
        (self.root / TRASH).rmdir()
        rev = self.call("write", path="note.txt", text="keep me")["revision"]
        with _failing_fsync(self.root):
            with self.assertRaises(ValueError):
                self.call("replace", path="note.txt", old="keep", new="lose", revision=rev)
        self.assertEqual((self.root / "note.txt").read_text(), "keep me")
        self.assertFalse((self.root / TRASH).exists())

    def test_create_reports_stray_staging_instead_of_failing(self):
        with _failing_unlink(lambda name: name.startswith(".staging-")):
            made = self.call("write", path="new.txt", text="hello")
        self.assertIn(".staging", made["warning"])
        self.assertEqual((self.root / "new.txt").read_text(), "hello")
        # Not replayable: a second create refuses to overwrite.
        with self.assertRaises(ValueError):
            self.call("write", path="new.txt", text="hello")

    def test_mkdir_and_create_report_sync_failure_after_success(self):
        with _failing_fsync(self.root):
            folder = self.call("mkdir", path="docs")
            made = self.call("write", path="a.txt", text="x")
        self.assertIn("warning", folder)
        self.assertIn("warning", made)
        self.assertTrue((self.root / "docs").is_dir())
        self.assertEqual((self.root / "a.txt").read_text(), "x")

    def test_undo_reports_sync_failure_and_keeps_redo_checkpoint(self):
        rev = self.call("write", path="note.txt", text="alpha")["revision"]
        edited = self.call("replace", path="note.txt", old="alpha", new="beta", revision=rev)
        with _failing_fsync(self.root):
            undone = self.files.revert(edited["backup"], edited["revision"])
        self.assertEqual((self.root / "note.txt").read_text(), "alpha")
        self.assertIn("Both versions", undone["warning"])
        self.assertCountEqual(_tickets(self.root), [edited["backup"], undone["backup"]])
        # Redo checkpoint still works, and the used one cannot be replayed.
        with self.assertRaises(ValueError):
            self.files.revert(edited["backup"], edited["revision"])
        self.files.revert(undone["backup"], undone["revision"])
        self.assertEqual((self.root / "note.txt").read_text(), "beta")

    def test_undo_reports_leftover_checkpoint_without_failing_or_replaying(self):
        rev = self.call("write", path="note.txt", text="alpha")["revision"]
        edited = self.call("replace", path="note.txt", old="alpha", new="beta", revision=rev)
        with _failing_unlink(lambda name: name == edited["backup"]):
            undone = self.files.revert(edited["backup"], edited["revision"])
        self.assertEqual((self.root / "note.txt").read_text(), "alpha")
        self.assertIn("still in Trash", undone["warning"])
        with self.assertRaisesRegex(ValueError, "changed after this edit"):
            self.files.revert(edited["backup"], edited["revision"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.call("restore", ticket=edited["backup"])
        self.assertEqual((self.root / "note.txt").read_text(), "alpha")

    def test_trash_and_restore_report_post_commit_failures(self):
        rev = self.call("write", path="note.txt", text="keep")["revision"]
        with _failing_fsync(self.root):
            trashed = self.call("trash", path="note.txt", revision=rev)
        self.assertIn("warning", trashed)
        self.assertFalse((self.root / "note.txt").exists())
        with _failing_unlink(lambda name: name == trashed["ticket"]):
            restored = self.call("restore", ticket=trashed["ticket"])
        self.assertIn("refused", restored["warning"])
        self.assertEqual((self.root / "note.txt").read_text(), "keep")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.call("restore", ticket=trashed["ticket"])
        self.assertEqual((self.root / "note.txt").read_text(), "keep")

    def test_move_that_cannot_remove_original_says_both_paths_exist(self):
        rev = self.call("write", path="a.txt", text="data")["revision"]
        with _failing_unlink(lambda name: name == "a.txt"):
            with self.assertRaisesRegex(ValueError, "Both paths exist"):
                self.call("move", path="a.txt", destination="b.txt", revision=rev)
        self.assertEqual((self.root / "a.txt").read_text(), "data")
        self.assertEqual((self.root / "b.txt").read_text(), "data")

    def test_overlapping_matches_are_not_unique(self):
        for text, old, once in [("aaa", "aa", False), ("abab", "ab", False), ("aXa", "a", False),
                                ("aba", "ab", True), ("aaa", "aaa", True), ("abc", "d", False)]:
            with self.subTest(text=text, old=old):
                self.assertIs(agent_files._once(text, old), once)


class AgentUndoTests(unittest.TestCase):
    def setUp(self):
        from system.engine import Engine
        from system.local_agent import LocalAgent
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.file = base / "Agent" / "hello.txt"
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(base / "keys"))
        env.start()
        self.addCleanup(env.stop)
        engine = Engine(base / "workspace")
        self.addCleanup(engine.workflows.close)
        engine.inventory = Mock(return_value={"models": [{"name": "test:small"}]})
        self.infer = engine.workflows._infer = Mock()
        self.agent = LocalAgent(engine, Mock(status=lambda: {"state": "ready"}), self.file.parent)
        self.agent._browser = lambda: False
        self.addCleanup(self.agent.close)
        self.change = self.agent.change
        self.file.parent.mkdir()

    def plan(self, *outputs):
        self.infer.side_effect = [json.dumps(v) for v in outputs]
        return self.change("plan", {"model": "test:small", "goal": "Edit hello.txt"})["turn"]

    def step(self, action, turn):
        return self.change(action, {"id": turn["id"]})["turn"]

    def edit(self, *extra):
        self.file.write_text("alpha beta")
        read = self.plan({"tool": "file_read"}, {"path": "hello.txt"},
                         {"tool": "file_replace"}, {"path": "hello.txt", "old": "alpha", "new": "gamma"}, *extra)
        return self.step("approve", self.step("next", self.step("approve", read)))

    def test_undo_survives_the_final_summary_and_task_close(self):
        edited = self.edit({"tool": "finish"}, {"answer": "Replaced alpha."})
        undo = edited["undo"]
        done = self.step("next", edited)
        self.assertEqual((done["phase"], done["answer"]), ("done", "Replaced alpha."))
        self.assertEqual(done["undo"], undo)
        state = self.change("cancel", {"id": done["id"]})
        self.assertIsNone(state["turn"])
        self.assertEqual(state["last"]["undo"], undo)
        state = self.change("undo", {"ticket": undo["ticket"], "revision": undo["revision"]})
        self.assertEqual(self.file.read_text(), "alpha beta")
        self.assertIsNone(state["last"]["undo"])

    def test_undo_from_summarized_turn_clears_it(self):
        edited = self.edit({"tool": "finish"}, {"answer": "Done."})
        done = self.step("next", edited)
        state = self.change("undo", {"ticket": done["undo"]["ticket"], "revision": done["undo"]["revision"]})
        self.assertEqual(self.file.read_text(), "alpha beta")
        self.assertIsNone(state["turn"]["undo"])

    def test_failed_next_step_keeps_previous_undo(self):
        edited = self.edit({"tool": "file_write"}, {"path": "other.txt", "text": "x"})
        proposal = self.step("next", edited)
        self.assertEqual(proposal["undo"], edited["undo"])
        (self.file.parent / "other.txt").write_text("exists")
        failed = self.step("approve", proposal)
        self.assertEqual(failed["outcome"], "failed")
        self.assertEqual(failed["undo"], edited["undo"])

    def test_preview_rejects_overlapping_passage_like_the_tool(self):
        self.file.write_text("aaa")
        read = self.plan({"tool": "file_read"}, {"path": "hello.txt"},
                         {"tool": "file_replace"}, {"path": "hello.txt", "old": "aa", "new": "b"})
        result = self.step("approve", read)
        with self.assertRaisesRegex(ValueError, "exactly once"):
            self.step("next", result)
        self.assertEqual(self.agent.turn["phase"], "result")
        self.assertEqual(self.file.read_text(), "aaa")

    def test_post_commit_sync_failure_reports_saved_with_undo(self):
        (self.file.parent / TRASH).mkdir(mode=0o700)
        with _failing_fsync(self.file.parent):
            edited = self.edit()
        self.assertEqual(edited["phase"], "result")
        self.assertEqual(self.file.read_text(), "gamma beta")
        self.assertIn("flushed", edited["result"]["warning"])
        self.assertTrue(any("flushed" in fact for fact in self.agent.facts))
        undo = edited["undo"]
        state = self.change("undo", {"ticket": undo["ticket"], "revision": undo["revision"]})
        self.assertEqual(self.file.read_text(), "alpha beta")
        self.assertIn("Undid", state["notice"])


if __name__ == "__main__":
    unittest.main()
