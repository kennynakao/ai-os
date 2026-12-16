"""Loopback integration of the Agent dialog, planner and a disposable file tool."""

from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from system.__main__ import WorkspaceServer
from system.engine import Engine
from system.helper_setup import HelperSetup, MODEL
from system.local_agent import LocalAgent


class AgentHTTPTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "agent"
        keys = patch.dict(os.environ, AIOS_KEY_DIR=str(self.home / "keys"))
        keys.start()
        self.addCleanup(keys.stop)
        server = self.server = WorkspaceServer(0)
        self.addCleanup(server.server_close)
        server.engine = Engine(self.home / "workspace")
        server.engine.inventory = lambda force=False: {
            "online": True, "models": [{"name": MODEL, "size": 523000000}], "cloud": []}
        server.agent = LocalAgent(server.engine, HelperSetup(self.home), self.root)
        self.addCleanup(server.agent.close)
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.shutdown)

    def request(self, path, data=None, status=200, workspace=True):
        headers = {"Content-Type": "application/json"}
        if workspace:
            headers["X-AIOS"] = "workspace"
        with closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)) as client:
            body = None if data is None else json.dumps(data)
            client.request("GET" if data is None else "POST", path, body, headers)
            response = client.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, raw[:300])
            return raw.decode() if data is None else json.loads(raw)

    def test_review_write_once_and_finish(self):
        index = self.request("/")
        for asset in ("/agent.js", "/agent.css"):
            self.assertIn(asset, index)
            self.assertIn("agent-open", self.request(asset))
        self.request("/api/agent/status", {}, 403, workspace=False)
        state = self.request("/api/agent/status", {})
        self.assertEqual(state["models"], [MODEL])
        self.assertEqual(state["root"], str(self.root))
        args = {"path": "example.txt", "text": "Simple test <b>✓</b>"}
        target = self.root / args["path"]
        replies = [{"tool": "file_write"}, args, {"tool": "finish"}, {"answer": "Saved."}]
        with patch.object(self.server.agent, "_infer", side_effect=replies):
            turn = self.request("/api/agent/plan", {"model": MODEL, "goal": "Save example.txt"})["turn"]
            self.assertEqual(turn["phase"], "review")
            self.assertEqual(turn["arguments"], args)
            token = {"id": turn["id"]}
            self.request("/api/agent/next", token, 400)
            self.assertFalse(target.exists())
            result = self.request("/api/agent/approve", token)["turn"]
            self.assertEqual(result["phase"], "result")
            self.assertEqual(result["result"]["path"], args["path"])
            self.assertEqual(target.read_text(encoding="utf-8"), args["text"])
            self.request("/api/agent/approve", token, 400)
            done = self.request("/api/agent/next", {"id": result["id"]})["turn"]
            self.assertEqual((done["phase"], done["answer"]), ("done", "Saved."))
            self.assertIsNone(self.request("/api/agent/cancel", {"id": done["id"]})["turn"])
