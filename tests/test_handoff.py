"""Exercise desktop selections on a private loopback workspace."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
import json
import tempfile
import threading
import unittest
from unittest.mock import patch

from system.__main__ import WorkspaceServer
from system.engine import Engine
from system.handoff import Handoffs, LIFETIME, MAX_PENDING, MAX_WIRE_BYTES


class DesktopHandoffTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.server = WorkspaceServer(0)
        self.addCleanup(self.server.server_close)
        self.server.engine = Engine(home.name)
        worker = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body, status=200, workspace=True, **headers):
        if workspace:
            headers["X-AIOS"] = "workspace"
        headers.setdefault("Content-Type", "application/json")
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        with closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)) as client:
            client.request("GET" if body is None else "POST", "/api/" + path,
                           body=body, headers=headers)
            response = client.getresponse()
            self.assertEqual(response.status, status)
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            data = json.loads(response.read())
            if status >= 400:
                self.assertEqual(set(data), {"error"})
            return data

    def test_text_and_files_are_private_single_use_and_preserve_whitespace(self):
        selection = {"text": "  雨🌸\n", "files": [{"name": "fall.md", "text": "\nPrivate\t"}]}
        engine = self.server.engine
        before = engine.store.revision
        with patch.object(engine, "change", side_effect=AssertionError), \
                patch.object(engine.store, "connect", side_effect=AssertionError):
            token = self.request("handoff", selection)
            self.assertEqual(set(token), {"id"})
            self.assertRegex(token["id"], "^[0-9a-f]{32}$")
            self.assertEqual(self.request("handoff/take", token), selection)
            replay = self.request("handoff/take", token, 400)
            self.assertNotIn("Private", replay["error"])
            self.assertNotIn(token["id"], replay["error"])
            for key in ("text", "files"):
                token = self.request("handoff", {key: selection[key]})
                expected = dict(text="", files=[])
                expected[key] = selection[key]
                self.assertEqual(self.request("handoff/take", token), expected)
        self.assertEqual(engine.store.revision, before)

    def test_guard_rejects_foreign_requests_before_reading_or_consuming_data(self):
        payload = {"text": "local"}
        token = self.request("handoff", payload)
        for endpoint, request in (("handoff", payload), ("handoff/take", token),
                                  ("search", {"query": "local"})):
            self.request(endpoint, None, 404)
            self.request(endpoint, request, 403, workspace=False)
            self.request(endpoint, request, 403, Host="external.invalid")
            self.request(endpoint, request, 403, Origin="https://external.invalid")
            self.request(endpoint, request, 400, **{"Content-Type": "text/plain"})
        self.assertEqual(self.request("handoff/take", token), {"text": "local", "files": []})

    def test_invalid_data_does_not_reserve_space_or_read_supplied_paths(self):
        for body in (
            {}, [], {"text": "  "}, {"text": False}, {"text": "a\0b"}, {"text": "\ud800"},
            {"text": "A" * 6001}, {"text": "ok", "submit": True}, {"files": {}},
            {"files": [None]}, {"files": [{"name": "x", "text": "f"}] * 5},
            b'{"text":"\xff"}', b"[" * 2000 + b"]" * 2000,
        ):
            self.request("handoff", body, 400)
        for item in (
            {"path": "/tmp/file"}, {"name": "a", "text": "ok", "path": "/tmp/file"},
            {"name": "a", "text": ""}, {"name": "a", "text": 2},
            {"name": "a", "text": "a\0b"}, {"name": "a", "text": "é" * 125001},
        ):
            self.request("handoff", {"files": [item]}, 400)
        for name in ("", ".", "..", "../a", "a\\b", "\nfile", "a" * 129, "\udfff"):
            self.request("handoff", {"files": [{"name": name, "text": "sample"}]}, 400)
        for key in (None, [], "bad", "0" * 32):
            self.request("handoff/take", {"id": key}, 400)
        self.assertFalse(self.server.handoffs._pending)

    def test_maximum_selection_even_when_escaped_json_exceeds_normal_wire_limit(self):
        selection = {"text": "🙂" * 6000, "files": [
            {"name": str(i) + ".txt", "text": "é" * 125000} for i in range(4)
        ]}
        token = self.request("handoff", selection)
        self.assertEqual(self.request("handoff/take", token), selection)
        items = [{"name": f["name"], "content": f["text"]} for f in selection["files"]]
        self.assertEqual(len(self.request("upload-many", {"items": items})["ids"]), 4)
        for path, size in (("handoff", MAX_WIRE_BYTES), ("handoff/take", 1_600_000)):
            self.request(path, {}, 400, **{"Content-Length": str(size + 1)})

    def test_capacity_restart_and_expiry_including_abandoned_requests(self):
        with patch("system.handoff.time") as clock:
            clock.monotonic.return_value = 0
            tokens = [self.request("handoff", {"text": str(i)}) for i in range(MAX_PENDING)]
            self.request("handoff", {"text": "over limit"}, 400)
            with self.assertRaises(ValueError):
                Handoffs().take(tokens[0]["id"])
            self.assertEqual(self.request("handoff/take", tokens[0])["text"], "0")
            clock.monotonic.return_value = LIFETIME
            self.server.service_actions()
            self.assertFalse(self.server.handoffs._pending)
            self.request("handoff/take", tokens[1], 400)
            self.request("handoff", {"text": "fresh"})

    def test_simultaneous_tabs_can_only_take_once(self):
        inbox = self.server.handoffs
        key = inbox.put({"text": "selected"})
        barrier = threading.Barrier(4)

        def take():
            barrier.wait(timeout=5)
            try:
                return inbox.take(key)["text"]
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(take) for _ in range(4)]
            self.assertCountEqual([future.result() for future in futures],
                                  ["selected", None, None, None])

    def test_workspace_search_only_finds_explicitly_imported_selections(self):
        selection = {"files": [{"name": "notes.txt", "text": "Today\nAnemone"}]}
        query = {"query": "anemone"}
        token = self.request("handoff", selection)
        self.assertEqual(self.request("search", query), {"matches": []})
        item = self.request("handoff/take", token)["files"][0]
        self.assertEqual(self.request("search", query), {"matches": []})
        items = [{"name": item["name"], "content": item["text"]}]
        fid, = self.request("upload-many", {"items": items})["ids"]
        match, = self.request("search", query)["matches"]
        self.assertEqual((match["id"], match["line"]), (fid, 2))
        self.request("delete", {"kind": "file", "id": fid})
        self.assertEqual(self.request("search", query), {"matches": []})
