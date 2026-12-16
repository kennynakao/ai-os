"""Moving a file requires a durable, readable destination before retiring the source."""
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from system import agent_files


class FileDurabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Agent"
        self.files = agent_files.Files(self.root)
        self.addCleanup(self.files.close)
        self.rev = self.files.call("file_write", {"path":"notes.txt", "text":"valuable"})["revision"]
        self.files.call("file_mkdir", {"path":"to"})

    def unsynced(self, folder):
        fsync = os.fsync
        target = folder.stat().st_ino
        def fail_folder(fd):
            info = os.fstat(fd)
            if stat.S_ISDIR(info.st_mode) and info.st_ino == target:
                raise OSError("simulated directory sync fault")
            return fsync(fd)
        return patch.object(agent_files.os, "fsync", side_effect=fail_folder)

    def test_move_does_not_unlink_source_when_target_folder_is_not_durable(self):
        with self.unsynced(self.root / "to"):
            try:
                self.files.call("file_move", {"path":"notes.txt","destination":"to/notes.txt","revision":self.rev})
            except (OSError, ValueError, RuntimeError):
                pass
        self.assertTrue((self.root / "notes.txt").exists())
        self.assertEqual((self.root / "notes.txt").read_text(), "valuable")

    def test_restore_does_not_drop_ticket_when_published_folder_is_not_durable(self):
        ticket = self.files.call("file_trash", {"path":"notes.txt", "revision": self.rev})["ticket"]
        with self.unsynced(self.root):
            try:
                self.files.call("file_restore", {"ticket":ticket})
            except (OSError, ValueError, RuntimeError):
                pass
        self.assertIn(ticket, [entry["ticket"] for entry in self.files.trash()["entries"]])

    def test_cleanup_failure_must_not_remove_last_readable_copy(self):
        unlink = os.unlink
        def fail_staging(name, **kwargs):
            if name.startswith(".staging-"):
                raise OSError("simulated temporary cleanup failure")
            return unlink(name, **kwargs)
        with patch.object(agent_files.os, "unlink", side_effect=fail_staging):
            try:
                self.files.call("file_move", {"path":"notes.txt","destination":"to/notes.txt","revision":self.rev})
            except (OSError, ValueError, RuntimeError):
                pass
        self.assertTrue((self.root / "notes.txt").exists())
        self.assertEqual(self.files.call("file_read", {"path":"notes.txt"})["text"], "valuable")
