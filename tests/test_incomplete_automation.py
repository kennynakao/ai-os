"""Truncated user-facing generations must never be taken for complete by automation."""

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system.engine import Engine
from system import providers


class IncompleteAutomationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hw = dict(thermal="nominal", ram_available=6 << 30, ram_total=8 << 30, cpu_count=4,
                  temp_c=None, source="test")
        response = dict(message={"content": "unfinished sentence"}, done=True,
                        done_reason="length", eval_count=384)
        for stub in (patch.dict(os.environ, AIOS_KEY_DIR=tmp.name + "/keys", AIOS_GUEST="0"),
                     patch("system.compute.hardware", return_value=hw),
                     patch.object(providers, "_check_local", return_value={}),
                     patch.object(providers, "_open", return_value=io.BytesIO(json.dumps(response).encode()))):
            stub.start()
            self.addCleanup(stub.stop)
        self.app = Engine(Path(tmp.name) / "workspace")
        self.app.inventory = lambda *args, **kwargs: dict(online=True, cloud=[], models=[
            dict(name="tiny:1b", size=100 << 20, loaded=True)])
        self.app.store.set_prefs(True, "off", "eco")
        self.w = self.app.workflows
        self.addCleanup(self.w.close)

    def test_incomplete_workflow_stops_before_save(self):
        proposal = dict(self.w.state()["templates"][2], steps=[
            dict(action="summarize"), dict(action="save", name="result.txt")])
        rule = self.w.change("save", {"workflow": proposal})["workflow"]
        body = dict(id=rule["id"], input="Summarize this source.")
        if "revision" in rule:
            body["revision"] = rule["revision"]
        self.w.change("run", body)
        if self.w.worker:
            self.w.worker.join(3)
        row, = self.w.state()["runs"]
        self.assertEqual(row["status"], "failed")
        self.assertIsNone(row["file_id"])
        self.assertEqual(self.app.store.state()["files"], [])
        self.assertFalse(self.app.active)

    def test_incomplete_chat_is_visible_without_firing_completion_hook(self):
        self.app._start = lambda j: self.app._run(j, self.app.active[j])
        with patch.object(self.w, "completed") as hook:
            job = self.app.submit({"prompt": "Write a short story."})
            turn, = self.app.messages(job["chat"])
            self.assertIn("unfinished sentence", turn["answer"])
            self.assertIn("output limit", turn["answer"])
            hook.assert_not_called()
