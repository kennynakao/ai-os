"""Desktop MCP backend checks that do not send input to a real desktop."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from system import agent_desktop as agent


EXAMPLES = {
    "desktop_screenshot": {},
    "desktop_move": {"x": 10, "y": 11},
    "desktop_click": {"x": 21, "y": 90, "count": 2, "button": "left"},
    "desktop_scroll": {"steps": -3},
    "desktop_key": {"key": "ctrl+a"},
    "desktop_type": {"text": "Hello, 世界!"},
    "desktop_open": {"app": "editor"},
    "desktop_focus": {"app": "files"},
}


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.client = agent.Desktop()
        self.addCleanup(self.client.close)

    def test_discovery_is_passive(self):
        self.assertEqual(len(agent.TOOLS), len(EXAMPLES))
        for tool in json.loads(json.dumps(agent.TOOLS)):
            self.assertIn(tool["name"], EXAMPLES)
            schema = tool["inputSchema"]
            self.assertEqual(schema["type"], "object")
            self.assertFalse(schema["additionalProperties"])
            self.assertLessEqual(set(schema["required"]), set(EXAMPLES[tool["name"]]))

    @patch.object(agent.actions, "execute")
    @patch.object(agent.subprocess, "run")
    @patch.object(agent.actions, "available", return_value=False)
    def test_all_operations_require_guest_even_on_repeated_calls(self, available, run, execute):
        for name, args in EXAMPLES.items():
            with self.subTest(tool=name), self.assertRaisesRegex(RuntimeError, "guest"):
                self.client.call(name, args)
        self.assertEqual(available.call_count, len(EXAMPLES))
        execute.assert_not_called()
        run.assert_not_called()

    @patch.object(agent.actions, "available")
    def test_invalid_arguments_are_never_dispatched(self, available):
        examples = [
            ("desktop_move", dict(x=-1, y=0)),
            ("desktop_move", dict(x=True, y=0)),
            ("desktop_move", dict(x=0.0, y=0)),
            ("desktop_click", dict(x=0, y=0, count=3)),
            ("desktop_click", dict(x=0, y=0, button="unknown")),
            ("desktop_click", dict(y=0)),
            ("desktop_scroll", dict(steps=0)),
            ("desktop_scroll", dict(steps=16)),
            ("desktop_key", dict(key="alt+f2")),
            ("desktop_type", dict(text="line\nnext")),
            ("desktop_type", dict(text="")),
            ("desktop_type", dict(text="x" * 1025)),
            ("desktop_type", dict(text="\x00")),
            ("desktop_type", dict(text="abc\ud800")),
            ("desktop_open", dict(app="terminal")),
            ("desktop_focus", dict(app="editor", display=":1")),
            ("desktop_screenshot", dict(destination="/tmp/copied.png")),
            ("desktop_screenshot", None),
            (None, {}), ("desktop_exec", dict(command="unused")),
        ]
        for name, args in examples:
            with self.subTest(name=name, args=args), self.assertRaises(ValueError):
                self.client.call(name, args)
        available.assert_not_called()

    @patch.object(agent.actions, "available", return_value=True)
    @patch.object(agent.actions, "execute", return_value="Requested.")
    def test_typed_app_actions(self, execute, available):
        for name in ("open", "focus"):
            value = self.client.call("desktop_" + name, dict(app="editor"))
            self.assertEqual(value, dict(message="Requested."))
            execute.assert_called_with(dict(action=name + "_app", app="editor"), approved=True)

    @patch.object(agent.actions, "available", return_value=True)
    @patch.object(agent.subprocess, "run")
    def test_data_is_passed_to_a_fixed_isolated_process(self, run, available):
        with patch.dict(os.environ, {"UNRELATED_SECRET": "private", "DISPLAY": "host:1"}):
            for name, args in EXAMPLES.items():
                if name in {"desktop_focus", "desktop_open"}:
                    continue
                response = {"png": "YWJj"} if name == "desktop_screenshot" else {"sent": name}
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(response).encode())
                self.assertEqual(self.client.call(name, args), response)
                argv, options = run.call_args.args[0], run.call_args.kwargs
                self.assertEqual(argv, [sys.executable, "-I", "-B", str(Path(agent.__file__).resolve()), "--guest"])
                self.assertEqual(json.loads(options["input"]), [name, args])
                self.assertEqual(options["env"]["DISPLAY"], ":0")
                self.assertEqual(options["env"]["AIOS_GUEST"], "1")
                self.assertNotIn("UNRELATED_SECRET", options["env"])
                self.assertIs(options["shell"], False)
                self.assertLessEqual(options["timeout"], 10)

    @patch.object(agent.actions, "available", return_value=True)
    @patch.object(agent.subprocess, "run")
    def test_errors_are_bounded(self, run, available):
        for code, data in [(1, b""), (0, b""), (0, b'{"error":"No active guest screen."}')]:
            run.return_value = subprocess.CompletedProcess([], code, data)
            with self.assertRaises(RuntimeError):
                self.client.call("desktop_screenshot", {})
        run.side_effect = subprocess.TimeoutExpired("child", 8)
        with self.assertRaises(RuntimeError):
            self.client.call("desktop_click", dict(x=80, y=88))

    def test_child_requires_real_guest(self):
        result = subprocess.run([sys.executable, "-I", "-B", agent.__file__, "--guest"],
                                input=b'["desktop_screenshot",{}]', stdout=subprocess.PIPE,
                                env={"AIOS_GUEST": "0"}, timeout=4)
        self.assertEqual((result.returncode, result.stdout), (2, b""))


if __name__ == "__main__":
    unittest.main()
