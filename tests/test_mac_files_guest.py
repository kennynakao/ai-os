"""Guest-side Mac file transfers, with an isolated home and simulated QEMU gateway."""

from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from urllib.parse import quote

GUEST = Path(__file__).resolve().parents[1] / "vm/guest"
PROGRAM = GUEST / "usr/local/bin/ai-mac-files"
client = runpy.run_path(str(PROGRAM))
TOKEN = "8a" * 32
ID = "9b" * 16
PAYLOAD = b"\x00\xff" * 150000
HASH = sha256(PAYLOAD).hexdigest()


def response(body, name="report.bin", digest=None, status=200):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    result = io.BytesIO(raw)
    result.status = status
    result.headers = {"Content-Length": str(len(raw)), "X-AIOS-Name": quote(name)}
    if digest:
        result.headers["X-AIOS-SHA256"] = digest
    return result


class MacFilesGuest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.folder = self.home / "Downloads/From Mac"
        self.conn = Mock()
        self.http = Mock(return_value=self.conn)
        for substitute in (
            patch.object(Path, "home", return_value=self.home),
            patch.dict(client["request"].__wrapped__.__globals__, HTTPConnection=self.http),
            patch("time.sleep"),
        ):
            substitute.start()
            self.addCleanup(substitute.stop)

    def test_token_is_session_specific_and_startup_is_independent(self):
        boot_token = client["boot_token"]
        self.assertEqual(boot_token(f"root=/dev/sda aios.files={TOKEN} quiet"), TOKEN)
        for flags in ["", f"aios.sensors={TOKEN}", f"aios.files={TOKEN}a",
                      "aios.files=123", f"otheraios.files={TOKEN}"]:
            self.assertIsNone(boot_token(flags))
        script = (PROGRAM.parent / "ai-start").read_text()
        self.assertIn("ai-mac-files --receive", script)
        self.assertIn('kill "$receiver"', script)
        self.assertIn("ai-mac-files browse",
                      (GUEST / "usr/share/applications/aios-mac-files.desktop").read_text())

    def test_search_and_copy(self):
        name = "図 10%+α.txt"
        item = {"name": name, "path": "Notes/" + name, "id": ID, "size": len(PAYLOAD)}
        self.conn.getresponse.side_effect = [
            response({"files": [item], "folder": "Work", "truncated": False}),
            response(PAYLOAD, name),
        ]
        with patch("builtins.input", side_effect=["10%+", "1", "", ""]), patch("sys.stdout", new=io.StringIO()):
            client["browse"](TOKEN)
        self.assertEqual((self.folder / name).read_bytes(), PAYLOAD)
        self.assertEqual((self.folder / name).stat().st_mode & 0o777, 0o600)
        self.http.assert_called_with("10.0.2.2", 8790, timeout=45)
        calls = self.conn.request.call_args_list
        self.assertEqual(calls[0].args, ("GET", "/transfer/search?q=10%25%2B"))
        self.assertEqual(calls[1].args, ("GET", "/transfer/data/" + ID))
        for call in calls:
            self.assertEqual(call.kwargs["headers"], {"Host": "127.0.0.1:8790", "X-AIOS-Files": TOKEN})

    def test_inbox_lost_ack_does_not_duplicate_a_saved_file(self):
        item = {"id": ID, "name": "file.bin", "size": len(PAYLOAD), "sha256": HASH}
        self.conn.getresponse.side_effect = [
            response({"file": None}), response({"file": item}), response(PAYLOAD, digest=HASH),
            OSError("ack lost"), response({"file": item}), response({}), KeyboardInterrupt(),
        ]
        with self.assertRaises(KeyboardInterrupt):
            client["receive"](TOKEN)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["file.bin"])
        self.assertEqual((self.folder / "file.bin").read_bytes(), PAYLOAD)
        posts = [json.loads(c.args[2]) for c in self.conn.request.call_args_list if c.args[0] == "POST"]
        self.assertEqual(posts, [{"ok": True, "id": ID, "name": "file.bin"}] * 2)

    def test_queued_changed_content_fails_before_publication(self):
        item = {"id": ID, "name": "file.bin", "size": len(PAYLOAD), "sha256": HASH}
        self.conn.getresponse.side_effect = [
            response({"file": item}), response(b"x" * len(PAYLOAD), digest=HASH),
            response({}), KeyboardInterrupt(),
        ]
        with self.assertRaises(KeyboardInterrupt):
            client["receive"](TOKEN)
        ack = json.loads(self.conn.request.call_args_list[2].args[2])
        self.assertFalse(ack["ok"])
        self.assertIn("checksum", ack["error"])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_rejects_unsafe_paths_size_short_body_and_revoked_ids(self):
        save = client["save"]
        for name in (".", "..", "../escape", "x/y", "/x", "\x1b[0m", "x\x00y", "あ" * 86):
            with self.subTest(name=name), self.assertRaises(ValueError):
                save(io.BytesIO(), name, 0, None)
        for size in (-1, 1024**3 + 1, 10):
            with self.assertRaises(ValueError):
                save(io.BytesIO(b"oops"), "test", size, None)
        self.assertEqual(list(self.folder.iterdir()), [])
        with self.assertRaises(ValueError):
            client["get"](TOKEN, "../other")
        self.http.assert_not_called()
        self.conn.getresponse.return_value = response({"error": "revoked"}, status=404)
        with self.assertRaisesRegex(ValueError, "revoked"):
            client["get"](TOKEN, ID)

    def test_preserve_room_for_guest(self):
        with patch("os.fstatvfs", return_value=Mock(f_bavail=1, f_frsize=4096)):
            with self.assertRaisesRegex(ValueError, "space"):
                client["save"](io.BytesIO(b"x"), "file", 1, None)
        self.assertFalse(list(self.folder.iterdir()))

    def test_no_overwrite_and_no_follow(self):
        save = client["save"]
        self.assertEqual(save(io.BytesIO(b"x"), "a.txt", 1, None), "a.txt")
        original = self.folder / "a.txt"
        (self.folder / "a (2).txt").symlink_to(original)
        self.assertEqual(save(io.BytesIO(), "a.txt", 0, None), "a (3).txt")
        self.assertEqual(original.read_bytes(), b"x")
        self.folder.rename(self.home / "old")
        self.folder.symlink_to(self.home / "old", target_is_directory=True)
        with self.assertRaises(OSError):
            save(io.BytesIO(), "escape", 0, None)
        self.assertFalse((self.home / "old/escape").exists())


if __name__ == "__main__":
    unittest.main()
