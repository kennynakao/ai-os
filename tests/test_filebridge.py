"""Test real HTTP bytes and the guest client over local socket pairs, without a listening port."""
import contextlib
import http.client
import io
import json
from pathlib import Path
import runpy
import socket
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import quote

VM = Path(__file__).resolve().parents[1] / "vm"
with patch.object(sys, "path", [str(VM), *sys.path]):
    import filebridge
    import run
    import viewer

guest = runpy.run_path(str(VM / "guest/usr/local/bin/ai-mac-files"))
HOST = "127.0.0.1:8790"
VIEWER = {"X-AIOS-Viewer": "1", "Origin": "http://" + HOST, "Content-Type": "application/json"}


class TransferTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.mac = self.base / "Shared"
        self.mac.mkdir()
        self.home = self.base / "Linux"
        self.home.mkdir()
        self.files = filebridge.Transfers(self.base)
        self.addCleanup(self.files.close)
        self.server = SimpleNamespace(server_port=8790, transfers=self.files)
        self.workers = []

    def connect(self, *_args, **_kwargs):
        # Keep the real client, request parser, viewer routes and response streaming.
        sock, peer = socket.socketpair()
        sock.settimeout(5)

        def serve():
            with peer:
                viewer.Viewer(peer, ("127.0.0.1", 42), self.server)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        self.workers.append(worker)
        conn = http.client.HTTPConnection(HOST, timeout=5)
        conn.sock = sock
        return conn

    def tearDown(self):
        self.files.close()
        for worker in self.workers:
            worker.join(3)
            self.assertFalse(worker.is_alive())

    def api(self, action, data=None, headers=None, status=200, method="POST"):
        body = data if isinstance(data, bytes) else json.dumps(data or {}).encode()
        if status == 403 or (status == 404 and action == "ack") or self.server.transfers is None:
            body = None  # The server can reject these before receiving a body.
        with contextlib.closing(self.connect()) as client:
            client.request(method, "/transfer/" + action, (body or None) if method == "POST" else None,
                           VIEWER if headers is None else headers)
            with client.getresponse() as response:
                result = json.load(response)
                self.assertEqual(response.status, status, result)
                return result

    def drop(self, name, data, status=200):
        return self.api("drop", data, {**VIEWER, "X-AIOS-Name": quote(name),
                        "Content-Type": "application/octet-stream"}, status)

    @contextlib.contextmanager
    def linux(self):
        with patch.dict(guest["get"].__globals__, HTTPConnection=self.connect), \
                patch.object(Path, "home", return_value=self.home):
            yield

    def pull(self):
        with self.linux():
            with guest["request"](self.files.token, "inbox") as response:
                item = json.load(response)["file"]
            name = guest["get"](self.files.token, item["id"], item)
            with guest["request"](self.files.token, "ack",
                                  {"id": item["id"], "ok": True, "name": name}) as response:
                self.assertTrue(json.load(response)["ok"])
            return self.home / guest["DEST"] / name

    def test_drop_guest_ack_and_no_overwrite(self):
        original = bytes(range(256)) * 4097
        self.assertIsNone(self.api("status")["folder"])
        name = "データ + 100%.bin"
        job = self.drop(name, original)
        self.assertEqual(job["state"], "queued")
        first = self.pull()
        self.assertEqual(first.read_bytes(), original)
        self.drop(name, b"")
        second = self.pull()
        self.assertNotEqual(first, second)
        self.assertEqual(second.read_bytes(), b"")
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(self.api("status")["jobs"][0]["name"], second.name)
        self.assertEqual(self.api("status")["jobs"][0]["state"], "saved")
        self.assertEqual(list(self.files.directory.iterdir()), [])
        self.assertEqual(self.files.reserved, 0)

    def test_both_search_clients_and_revoke(self):
        nested = self.mac / "Docs"
        nested.mkdir()
        item = nested / "résumé.TXT"
        item.write_bytes(b"local")
        (nested / ".private.txt").write_text("private")
        (self.mac / "elsewhere.txt").symlink_to(item)
        (self.mac / "other").symlink_to(nested)
        self.assertFalse(self.api("find", {"q":"txt"})["files"])
        self.files.share(self.mac)
        with self.linux(), contextlib.redirect_stdout(io.StringIO()):
            results = guest["find"](self.files.token, "TXT")
            self.assertEqual(len(results), 1)
            key = results[0]["id"]
            name = guest["get"](self.files.token, key)
            self.assertEqual((self.home / guest["DEST"] / name).read_bytes(), b"local")
        match = self.api("find", {"q":"résumé"})["files"][0]
        self.assertNotIn(str(self.base), match["path"])
        self.api("copy", {"id":match["id"]})
        self.assertEqual(self.pull().read_bytes(), b"local")
        self.api("revoke")
        self.api("copy", {"id":key}, status=404)
        self.api("data/"+key, headers={"X-AIOS-Files":self.files.token}, method="GET", status=404)
        self.assertEqual(item.read_bytes(), b"local")

    def test_search_handles_cannot_escape_or_follow_changes(self):
        parent = self.mac / "sub"
        parent.mkdir()
        entry = parent / "file.txt"
        entry.write_text("hello")
        self.files.share(self.mac)
        def search_id():
            return self.api("find", {"q":"file"})["files"][0]["id"]
        key = search_id()
        entry.write_text("changed data")
        self.api("copy", {"id":key}, status=409)
        key = search_id()
        parent.rename(self.base / "outside")
        parent.symlink_to(self.base / "outside")
        self.api("copy", {"id":key}, status=409)
        self.api("copy", {"id":"/etc/passwd"}, status=404)
        self.assertFalse(self.files.jobs)

    def test_controls_and_separate_credentials(self):
        for extra in [{"Host":"outside"}, {"Origin":"https://invalid"}, {"Origin":"null"},
                      {"X-AIOS-Viewer":"wrong"}, {"X-AIOS-Files":self.files.token}]:
            self.api("status", headers={**VIEWER, **extra}, status=403)
        self.api("choose", headers={"X-AIOS-Files": self.files.token}, status=403)
        self.api("ack", {"id":"wrong","ok":True}, status=404)
        self.api("inbox", method="GET", headers={"X-AIOS-Files":"bad"}, status=403)
        self.api("find", {"q":""}, status=400)
        self.drop("../test", b"", 400)
        self.drop("file\x00", b"", 400)
        self.server.transfers = None
        self.assertFalse(self.api("status")["enabled"])
        self.drop("abc", b"", 403)
        self.assertNotIn("aios.files=", " ".join(run.command(False)))
        args = run.command(False, files_token=self.files.token)
        self.assertIn("aios.files="+self.files.token, args[args.index("-append")+1])

    def test_queue_errors_cleanup_chooser_and_failed_receipt(self):
        for size in (5, filebridge.LIMIT + 1):
            with self.assertRaises(filebridge.Problem):
                self.files.stage(io.BytesIO(b"x"), "test.dat", size)
        self.assertEqual(self.files.reserved, 0)
        self.assertFalse(list(self.files.directory.iterdir()))
        chosen = SimpleNamespace(returncode=0, stdout=str(self.mac)+"\n")
        with patch.object(sys, "platform", "darwin"), \
                patch.object(filebridge.subprocess, "run", return_value=chosen):
            self.assertEqual(self.api("choose", {"path": "/ignored"})["folder"], "Shared")
        job = self.drop("test.dat", b"x")
        self.files.ack(dict(id=job["id"], ok=False, error="Out of space"))
        self.assertEqual(self.files.status()["jobs"][0]["state"], "failed")
        self.assertFalse(list(self.files.directory.iterdir()))
        self.assertEqual(self.files.reserved, 0)
