"""Explicit account checks are bounded, private and separate from chat."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from system import cli_cloud as cli
from system.engine import Engine


class AccountChecks(unittest.TestCase):
    def test_cancelled_status_does_not_report_a_broken_installation(self):
        cancel = threading.Event()
        cancel.set()
        with patch.object(cli, "executable", return_value="/stub"), patch.object(cli.subprocess, "Popen") as run:
            with self.assertRaisesRegex(ValueError, "cancelled"):
                cli.check_account("codex-cli", cancel)
            run.assert_not_called()

    def test_uses_only_status_commands_and_never_exposes_account(self):
        with patch.object(cli, "executable", return_value="/cli"), patch.object(cli, "_run") as run:
            for provider, args, output in [
                ("claude-cli", ["--safe-mode", "auth", "status", "--json"],
                 b'{"loggedIn":true,"authMethod":"claude.ai","email":"secret"}'),
                ("codex-cli", ["login", "status"], b"Logged in using ChatGPT\n"),
            ]:
                run.return_value = 0, output, b""
                result = cli.check_account(provider, threading.Event())
                self.assertEqual(result, {"signed_in": True})
                self.assertEqual(run.call_args.args[0], ["/cli", *args])
                self.assertFalse(Path(run.call_args.args[1]).exists())
                self.assertEqual(run.call_args.kwargs, {"timeout": 12, "status": True})

    def test_off_and_unknown_providers_cannot_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {"AIOS_KEY_DIR": tmp + "/keys"}):
            engine = Engine(tmp + "/data")
            try:
                with patch.object(cli, "_run") as run:
                    with self.assertRaisesRegex(ValueError, "Ask before cloud"):
                        engine.change("cli-status", {"provider": "codex-cli"})
                    engine.change("settings", {"cloud": "ask"})
                    for name in ("openai", ["codex-cli"], "../bin/codex", None):
                        with self.assertRaises(ValueError):
                            engine.change("cli-status", {"provider": name})
                    run.assert_not_called()
            finally:
                engine.workflows.close()
                engine.shutdown(3)
                engine.store.retire()

    def test_usage_limit_explained_without_echoing_error(self):
        result = {"type": "result", "is_error": True, "result": "You've hit your weekly limit · secret"}
        with self.assertRaisesRegex(cli.CliError, "usage limit") as err:
            cli._answer("claude-cli", json.dumps(result).encode())
        self.assertNotIn("secret", str(err.exception))
