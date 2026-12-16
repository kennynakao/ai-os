"""Run all file tools in disposable directories. No host files, browser or model."""

import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from system.agent_files import Files, LIMIT, TOOLS, _system_root


@unittest.skipUnless(sys.platform in ("darwin", "linux"), "Needs POSIX directory descriptors")
class AgentFilesTests(unittest.TestCase):
    def test_dynamic_user_alias_only_accepts_exact_private_parent(self):
        path = Path("/var/lib/ai-os-agent/files")
        private = Path("/var/lib/private/ai-os-agent")
        with patch("sys.platform", "linux"), patch.object(Path, "is_symlink", return_value=True):
            with patch.object(Path, "resolve", return_value=private):
                self.assertEqual(_system_root(path), private / "files")
                self.assertEqual(_system_root(path / "x"), path / "x")
            with patch.object(Path, "resolve", return_value=Path("/tmp/untrusted")):
                self.assertEqual(_system_root(path), path)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.outside = Path(tmp.name)
        self.root = self.outside / "agent"
        self.files = Files(self.root)
        self.addCleanup(self.files.close)

    def call(self, tool, **args):
        result = self.files.call("file_" + tool, args)
        self.assertEqual(result, json.loads(json.dumps(result)))
        return result

    def test_edit_and_search(self):
        self.assertEqual(len({t["name"] for t in TOOLS}), 10)
        self.call("mkdir", path="Checkout")
        path = "Checkout/日本語.md"
        original = "café\r\n支払い\n"
        made = self.call("write", path=path, text=original)
        self.assertEqual(made["revision"], hashlib.sha256(original.encode()).hexdigest())
        self.assertEqual(self.call("read", path=path)["text"], original)
        self.assertEqual(self.call("list"), self.call("list", path="."))
        self.assertEqual(self.call("find", query=".MD")["entries"][0]["path"], path)
        self.assertEqual(self.call("list", path="Checkout")["entries"][0]["size"], len(original.encode()))
        self.assertEqual(stat.S_IMODE((self.root / path).stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        changed = self.call("replace", path=path, old="café", new="Tea", revision=made["revision"])
        self.assertEqual((self.root / path).read_bytes(), "Tea\r\n支払い\n".encode())
        for tool, updates in [("write", {"text": "old"}), ("replace", {"old": "Tea", "new": "new"}),
                              ("move", {"destination": "stale"}), ("trash", {})]:
            with self.subTest(tool=tool), self.assertRaisesRegex(ValueError, "Revision"):
                self.call(tool, path=path, revision=made["revision"], **updates)
        self.assertEqual(self.call("read", path=path)["revision"], changed["revision"])
        self.call("write", path=path, text="", revision=changed["revision"])
        self.assertEqual(self.call("read", path=path)["text"], "")

    def test_copy_move_and_recover_after_restart(self):
        self.call("mkdir", path="folder")
        rev = self.call("write", path="first", text="a\nb")["revision"]
        self.call("copy", path="first", destination="folder/copy")
        self.call("move", path="first", destination="next", revision=rev)
        self.assertFalse((self.root / "first").exists())
        self.assertEqual(self.call("read", path="folder/copy")["revision"], rev)
        receipt = self.call("trash", path="next", revision=rev)
        self.assertFalse((self.root / "next").exists())
        self.assertEqual([e["path"] for e in self.call("list")["entries"]], ["folder"])
        self.files.close()
        self.files = Files(self.root)
        self.addCleanup(self.files.close)
        self.call("restore", ticket=receipt["ticket"])
        self.assertEqual(self.call("read", path="next")["text"], "a\nb")
        with self.assertRaises(ValueError):
            self.call("restore", ticket=receipt["ticket"])

    def test_edit_checkpoint_undo_restores_exact_bytes_and_rejects_stale(self):
        original = "# Heading\r\n" + "body line\n" * 400 + "END-MARKER\n"
        rev = self.call("write", path="long.md", text=original)["revision"]
        edited = self.call("replace", path="long.md", old="# Heading", new="# Title", revision=rev)
        self.assertRegex(edited["backup"], "^[0-9a-f]{32}$")
        after = (self.root / "long.md").read_bytes()
        self.assertTrue(after.startswith(b"# Title\r\n") and after.endswith(b"END-MARKER\n"))
        for ticket, revision in [(edited["backup"], rev), ("0" * 32, edited["revision"]), ("x", "y")]:
            with self.subTest(ticket=ticket), self.assertRaises(ValueError):
                self.files.revert(ticket, revision)
        self.assertEqual((self.root / "long.md").read_bytes(), after)
        undone = self.files.revert(edited["backup"], edited["revision"])
        self.assertEqual((self.root / "long.md").read_bytes(), original.encode())
        self.assertEqual(undone["revision"], rev)
        with self.assertRaises(ValueError):
            self.files.revert(edited["backup"], rev)
        overwrite = self.call("write", path="long.md", text="short", revision=rev)
        self.files.revert(overwrite["backup"], overwrite["revision"])
        self.assertEqual((self.root / "long.md").read_bytes(), original.encode())

    def test_trash_list_shows_origin_time_and_never_overwrites(self):
        self.assertEqual(self.files.trash(), {"entries": [], "truncated": False})
        rev = self.call("write", path="notes.txt", text="keep")["revision"]
        ticket = self.call("trash", path="notes.txt", revision=rev)["ticket"]
        entry, = self.files.trash()["entries"]
        self.assertEqual((entry["ticket"], entry["path"], entry["restore_to"], entry["size"], entry["conflict"]),
                         (ticket, "notes.txt", "notes.txt", 4, False))
        self.assertRegex(entry["deleted"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.call("write", path="notes.txt", text="replacement")
        self.assertTrue(self.files.trash()["entries"][0]["conflict"])
        with self.assertRaisesRegex(ValueError, "Rename"):
            self.call("restore", ticket=ticket)
        self.assertEqual((self.root / "notes.txt").read_text(), "replacement")
        (self.root / "notes.txt").unlink()
        self.call("restore", ticket=ticket)
        self.assertEqual((self.root / "notes.txt").read_text(), "keep")
        self.assertEqual(self.files.trash()["entries"], [])

    def test_never_clobber_an_existing_target(self):
        rev = self.call("write", path="source", text="before")["revision"]
        self.call("write", path="dest", text="other")
        for tool, args in [("copy", dict(destination="dest")),
                           ("move", dict(destination="dest", revision=rev)),
                           ("write", dict(text="surprise"))]:
            with self.assertRaises(ValueError):
                self.call(tool, path="source", **args)
        self.assertEqual(self.call("read", path="dest")["text"], "other")
        receipt = self.call("trash", path="source", revision=rev)
        self.call("write", path="source", text="new")
        with self.assertRaises(ValueError):
            self.call("restore", ticket=receipt["ticket"])
        self.assertEqual(self.call("read", path="source")["text"], "new")

    def test_no_parent_absolute_private_or_ambiguous_names(self):
        for p in ["", ".", "..", "../b", "/a", "a/b/../z", "a/./z", "a//z", "a/",
                  ".env", "token.key", "a/secret.PEm", "SECRET.env", ".agent-trash", "id_ed25519",
                  ".ssh/config", "x\\b", "X:stream", "x\u202eb", "x\x00y", "y ", " job",
                  "z" * 256, "a/" * 21 + "b", "\ud800", "．hidden", "a／b", "a\nb"]:
            with self.subTest(path=repr(p)), self.assertRaises(ValueError):
                self.call("write", path=p, text="content")
        self.assertEqual(list(self.root.iterdir()), [])
        for name, args in [("shell", {}), ("read", {}), ("read", dict(path=1)),
                           ("write", dict(path="x", text="", overwrite=True)),
                           ("read", dict(path=["x"])), ("find", dict(query=" ")),
                           ("restore", dict(ticket="../escape")), ("trash", dict(path="x", revision="bad"))]:
            with self.assertRaises(ValueError):
                self.call(name, **args)

    def test_no_link_traversal_hard_links_fifos_or_world_writable_dirs(self):
        outside = self.outside / "secret"
        outside.write_text("do not disclose")
        (self.root / "escape").symlink_to(self.outside, target_is_directory=True)
        (self.root / "alias").symlink_to(outside)
        os.link(outside, self.root / "linked")
        os.mkfifo(self.root / "pipe")
        (self.root / "foreign").mkdir()
        (self.root / "foreign").chmod(0o777)
        for path in ["alias", "escape/secret", "linked", "pipe", "foreign/a"]:
            for action, args in [("read", {}), ("write", {"text": "bad"})]:
                with self.subTest(path=path, action=action), self.assertRaises(ValueError):
                    self.call(action, path=path, **args)
        self.assertFalse(self.call("list")["entries"])
        self.assertFalse(self.call("find", query="secret")["entries"])
        self.assertEqual(outside.read_text(), "do not disclose")
        rev = self.call("write", path="note", text="save")["revision"]
        (self.root / ".agent-trash").symlink_to(self.outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.call("trash", path="note", revision=rev)
        self.assertTrue((self.root / "note").is_file())

    def test_byte_and_matching_bounds(self):
        for content in ["a\x00b", "a" * (LIMIT + 1), "あ" * (LIMIT // 3 + 1)]:
            with self.assertRaises(ValueError):
                self.call("write", path="file", text=content)
        for raw in [b"\xff\xfd", b"a\0b", b"x" * (LIMIT + 1)]:
            (self.root / "bad").write_bytes(raw)
            with self.assertRaises(ValueError):
                self.call("read", path="bad")
        rev = self.call("write", path="file", text="aaa")["revision"]
        for old in ["", "none", "aa", "a"]:
            with self.assertRaises(ValueError):
                self.call("replace", path="file", old=old, new="b", revision=rev)
        self.assertEqual(self.call("read", path="file")["text"], "aaa")
        for i in range(110):
            (self.root / str(i)).touch(mode=0o600)
        self.assertTrue(self.call("list")["truncated"])
        self.assertEqual(len(self.call("list")["entries"]), 100)

    def test_failed_publish_keeps_original_and_drops_staging(self):
        rev = self.call("write", path="file", text="first")["revision"]
        with patch("system.agent_files.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(ValueError):
                self.call("write", path="file", text="second", revision=rev)
        self.assertEqual(self.call("read", path="file")["text"], "first")
        self.assertEqual([p.name for p in self.root.iterdir()], ["file"])

    def test_root_restriction_and_close(self):
        symlink = self.outside / "alias"
        symlink.symlink_to(self.root, target_is_directory=True)
        for root in [Path.home(), Path("/"), symlink, symlink / "agent", self.root / ".." / "other"]:
            with self.assertRaises(ValueError):
                Files(root)
        self.assertFalse((self.root / "agent").exists())
        self.files.close()
        self.files.close()
        with self.assertRaises(RuntimeError):
            self.call("list")
