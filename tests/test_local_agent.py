"""Exercise model planning and approval with the real MCP dispatcher and temporary files."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from system.engine import Engine
from system.local_agent import LocalAgent


class LocalAgentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.file = base / "Agent" / "hello.txt"
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(base / "keys"))
        env.start()
        self.addCleanup(env.stop)
        engine = Engine(base / "workspace")
        self.addCleanup(engine.workflows.close)
        engine.inventory = Mock(return_value={"models": [{"name": "test:small"}, {"name": "qwen:cloud"}]})
        self.infer = engine.workflows._infer = Mock()
        self.agent = LocalAgent(engine, Mock(status=lambda: {"state": "ready"}), self.file.parent)
        self.agent._browser = lambda: False
        self.addCleanup(self.agent.close)
        self.change = self.agent.change

    def plan(self, *outputs):
        self.infer.side_effect = [json.dumps(v) for v in outputs]
        return self.change("plan", {"model": "test:small", "goal": "Use hello.txt"})["turn"]

    def step(self, action, proposal):
        return self.change(action, {"id": proposal["id"]})["turn"]

    def test_bad_agent_folder_does_not_prevent_workspace_startup(self):
        other = LocalAgent(self.agent.engine, self.agent.helper, self.agent.engine.store.home)
        self.addCleanup(other.close)
        for action in ("status", "plan"):
            with self.assertRaisesRegex(ValueError, "AIOS_AGENT_ROOT"):
                other.change(action, {})
        self.assertIsNone(other.tools)

    def test_only_reviewed_arguments_once(self):
        turn = self.plan({"tool": "file_write"}, {"path": self.file.name, "text": "こんにちは"},
                         {"tool": "finish"}, {"answer": "Saved."})
        self.assertFalse(self.file.exists())
        self.assertEqual(turn["phase"], "review")
        turn["arguments"]["text"] = "altered"
        for data in ({"id": "stale"}, {"id": turn["id"], "arguments": turn["arguments"]}):
            with self.assertRaises(ValueError):
                self.change("approve", data)
        self.assertFalse(self.file.exists())
        result = self.step("approve", turn)
        self.assertEqual(self.file.read_text(encoding="utf8"), "こんにちは")
        self.assertEqual(result["phase"], "result")
        with self.assertRaises(ValueError):
            self.step("approve", turn)
        with self.assertRaises(ValueError):
            self.step("approve", result)
        self.assertEqual(self.infer.call_count, 2)
        answer = self.step("next", result)
        self.assertEqual(answer["answer"], "Saved.")
        self.assertEqual(answer["phase"], "done")
        self.assertIsNone(self.step("cancel", answer))

    def test_read_then_revision_guarded_replace(self):
        self.file.parent.mkdir()
        self.file.write_text("old")
        read = self.plan({"tool": "file_read"}, {"path": self.file.name}, {"tool": "file_replace"},
                         {"path": self.file.name, "old": "old", "new": "new"})
        result = self.step("approve", read)
        proposal = self.step("next", result)
        self.assertEqual(proposal["arguments"]["revision"], result["result"]["revision"])
        self.assertEqual(self.file.read_text(), "old")
        self.file.write_text("changed by the user")
        failed = self.step("approve", proposal)
        self.assertEqual(failed["phase"], "done")
        self.assertEqual(self.file.read_text(), "changed by the user")
        with self.assertRaises(ValueError):
            self.step("approve", proposal)

    def test_task_expiry_and_cancellation(self):
        for cancel in (True, False):
            turn = self.plan({"tool": "file_write"}, {"path": self.file.name, "text": "no"})
            if cancel:
                self.step("cancel", turn)
            else:
                self.agent.deadline = 0
                self.agent.expire()
            self.assertIsNone(self.agent.tools)
            with self.assertRaises(ValueError):
                self.step("approve", turn)
            self.assertFalse(self.file.exists())

    def test_model_boundaries(self):
        self.assertEqual(self.change("status", {})["models"], ["test:small"])
        for name in ("qwen:cloud", "unknown", None):
            with self.assertRaises(ValueError):
                self.change("plan", {"model": name, "goal": "test"})
        self.infer.assert_not_called()
        for output in ([{"tool": "desktop_click"}], [{"tool": "shell"}], [{"tool": "file_move"}],
                       [{"tool": "file_read"}, {"path": "../keys/key"}],
                       [{"tool": "file_write"}, {"text": "x", "path": "/x"}],
                       [{"tool": "file_copy"}, {"path": "x", "destination": "../../out"}],
                       [{"tool": "file_write"}, {"text": "x", "path": "x", "revision": "0"*64}],
                       [{"tool": "file_read"}, {"path": "x", "extra": 2}], [{}], [None]):
            with self.subTest(output=output), self.assertRaises(ValueError):
                self.plan(*output)
            self.assertIsNone(self.agent.tools)

    def test_repeated_step_stops_and_retains_observation(self):
        turn = self.plan({"tool": "file_list"}, {}, {"tool": "file_list"}, {})
        result = self.step("approve", turn)
        stopped = self.step("next", result)
        self.assertEqual(stopped["phase"], "done")
        self.assertEqual(stopped["result"], result["result"])

    def test_browser_launch_requires_approval(self):
        self.agent._browser = lambda: True
        with patch("system.agent_browser.Browser.call", return_value={"title": "Example"}) as call:
            turn = self.plan({"tool": "browser_open"}, {"url": "https://example.org"})
            call.assert_not_called()
            self.step("approve", turn)
            call.assert_called_once_with("browser_open", {"url": "https://example.org"})

    def test_control_preview_comes_from_browser_and_rejects_unknown_ref(self):
        self.agent._browser = lambda: True
        page = {"url": "https://example.org/", "controls": [{"ref": "09ab-0", "kind": "button", "label": "More"}]}
        with patch("system.agent_browser.Browser.call", return_value=page) as call:
            opened = self.plan({"tool": "browser_open"}, {"url": page["url"]},
                               {"tool": "browser_click"}, {"ref": "invented"},
                               {"tool": "browser_click"}, {"ref": "09ab-0"})
            result = self.step("approve", opened)
            with self.assertRaisesRegex(ValueError, "current page"):
                self.step("next", result)
            click = self.step("next", result)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(click["target"], {"page": page["url"], "control": page["controls"][0]})
            self.step("approve", click)
            call.assert_called_with("browser_click", {"ref": "09ab-0"})

    def test_no_side_effect_on_malformed_model_output(self):
        self.infer.return_value = "not JSON"
        with self.assertRaisesRegex(ValueError, "proposal"):
            self.change("plan", {"model": "test:small", "goal": "create hello.txt"})
        self.assertIsNone(self.agent.turn)
        self.assertFalse(self.file.exists())
