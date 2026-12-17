"""Real subprocess pipes and synthetic CLI programs. No model or account required."""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from system import cli_cloud as cli, providers
from system.engine import Engine
from system.router import decide


STUB = r'''
import json, os, sys, time
from pathlib import Path
base = Path(__file__).parent
provider = Path(__file__).name
mode = (base / "mode").read_text()
args = sys.argv[1:]
assert "ANTHROPIC_API_KEY" not in os.environ and "OPENAI_API_KEY" not in os.environ
assert "CODEX_API_KEY" not in os.environ and "ANTHROPIC_AUTH_TOKEN" not in os.environ
assert "AIOS_KEY_DIR" not in os.environ and "PRIVATE_TEST_DATA" not in os.environ
assert os.environ["DISABLE_TELEMETRY"] == "1"
assert not list(Path.cwd().iterdir())
if "status" in args:
    if provider == "claude":
        assert args == ["--safe-mode","auth","status","--json"]
        print(json.dumps(dict(loggedIn=True, authMethod="api_key" if mode == "key" else "claude.ai")))
    else:
        assert args == ["login","status"]
        print("Logged in using " + ("an API key" if mode == "key" else "ChatGPT"), file=sys.stderr)
    sys.exit(0)
(base / "started").write_text(str(os.getpid()))
if mode == "stall":
    time.sleep(20)
body = sys.stdin.buffer.read().decode()
with (base / "calls").open("a") as target:
    print(json.dumps(dict(args=args, text=body, directory=os.getcwd())), file=target)
if mode == "error":
    print("do-not-display",file=sys.stderr)
    print("do-not-display")
    sys.exit(1)
if mode == "garbage":
    print("do-not-display")
    sys.exit()
if mode == "huge":
    print("x"*20000)
    sys.exit()
if provider == "claude":
    print(json.dumps(dict(type="result", subtype="success", result="Reply 🌿", is_error=mode=="partial")))
else:
    for text in ("interim","Reply 🌿"):
        print(json.dumps(dict(type="item.completed", item=dict(type="agent_message", text=text))))
    if mode != "partial":
        print(json.dumps(dict(type="turn.completed")))
'''


class CliCloudTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, dict(HOME=tmp.name, PATH=tmp.name, PRIVATE_TEST_DATA="keep",
            AIOS_KEY_DIR=str(self.home / "keys"), OPENAI_API_KEY="key", ANTHROPIC_API_KEY="key",
            ANTHROPIC_AUTH_TOKEN="key", CODEX_API_KEY="key"), clear=True)
        env.start()
        self.addCleanup(env.stop)
        for name in cli.COMMANDS.values():
            command = self.home / name
            command.write_text("#!" + sys.executable + "\n" + STUB)
            command.chmod(0o700)
        self.mode = self.home / "mode"
        self.mode.write_text("ok")
        self.calls = self.home / "calls"
        self.stop = threading.Event()

    def test_discovery_does_not_start_any_process_or_treat_cli_as_local(self):
        with patch.object(providers, "_tags", side_effect=providers.ProviderError()), \
                patch.object(cli.subprocess, "Popen") as launch:
            inventory = providers.inventory()
            self.assertEqual(inventory["cloud"], ["claude-cli", "codex-cli", "openai", "anthropic"])
            for name in cli.COMMANDS:
                self.assertFalse(providers._local_name(name))
                with self.assertRaises(ValueError):
                    decide(name, inventory, {"cloud":"off"}, 10, False)
                with self.assertRaises(providers.ProviderError):
                    providers.chat(name, [{"role":"user","content":"x"}], True, None,
                                   self.stop, plan={})
            self.assertEqual(decide("auto", inventory, {"cloud":"ask"}, 10, False).model, "claude-cli")
            launch.assert_not_called()

    def test_explicit_path_override_and_invalid_relative_path(self):
        target = self.home / "alternate cli"
        (self.home / "claude").rename(target)
        with patch.dict(os.environ, AIOS_CLAUDE_CLI=str(target), AIOS_CODEX_CLI="./codex"):
            self.assertEqual(cli.executable("claude-cli"), str(target))
            self.assertIsNone(cli.executable("codex-cli"))

    def test_cli_receives_large_exact_payload_via_stdin_only(self):
        message = "--help\n$HOME\n" + "Δ雲"*68000
        for provider in cli.COMMANDS:
            with self.subTest(provider=provider):
                self.assertEqual(cli.generate(provider, message, self.stop, "test-model"), "Reply 🌿")
                call = json.loads(self.calls.read_text().splitlines()[-1])
                self.assertEqual(call["text"], message)
                self.assertNotIn("$HOME", repr(call["args"]))
                self.assertFalse(Path(call["directory"]).exists())
                args = call["args"]
                self.assertEqual(args[args.index("--model")+1], "test-model")
                if provider == "claude-cli":
                    self.assertEqual(args[args.index("--tools")+1], "")
                    for flag in ("--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
                        self.assertIn(flag, args)
                else:
                    self.assertEqual(args[-1], "-")
                    for flag in ("--ignore-user-config", "--ephemeral", "read-only",
                                 "features.shell_tool=false", "features.apps=false"):
                        self.assertIn(flag, args)

    def test_api_key_only_sign_in_never_sends_request(self):
        self.mode.write_text("key")
        for provider in cli.COMMANDS:
            with self.assertRaisesRegex(cli.CliError, "Sign in"):
                cli.generate(provider, "test", self.stop, cli.DEFAULT_MODEL)
        self.assertFalse((self.home / "started").exists())

    def test_refuse_unfinished_and_oversize_answers_without_logging_output(self):
        with patch.object(cli, "MAX_OUTPUT", 4096):
            for provider in cli.COMMANDS:
                for mode in ("error", "partial", "garbage", "huge"):
                    with self.subTest(provider=provider, mode=mode):
                        self.mode.write_text(mode)
                        with self.assertRaises(cli.CliError) as caught:
                            cli.generate(provider, "secret", self.stop, cli.DEFAULT_MODEL)
                        self.assertNotIn("do-not-display", str(caught.exception))
                        self.assertNotIn("secret", str(caught.exception))

    def test_cancellation_during_blocked_stdin_reaps_child(self):
        self.mode.write_text("stall")
        errors = []
        def send():
            try:
                cli.generate("codex-cli", "x"*700000, self.stop, cli.DEFAULT_MODEL)
            except Exception as err:
                errors.append(err)
        thread = threading.Thread(target=send, daemon=True)
        thread.start()
        pidfile = self.home / "started"
        deadline = time.monotonic() + 4
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        self.stop.set()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(pidfile.exists(), errors)
        self.assertIsInstance(errors[0], InterruptedError)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pidfile.read_text()), 0)

    def test_deadline_and_precancel_do_not_leave_process(self):
        with self.assertRaisesRegex(cli.CliError, "timed out"):
            cli._run([sys.executable, "-c", "import time; time.sleep(10)"],
                     str(self.home), {}, self.stop, timeout=.15)
        self.stop.set()
        with patch.object(cli.subprocess, "Popen") as start, self.assertRaises(InterruptedError):
            cli.generate("codex-cli", "private", self.stop, cli.DEFAULT_MODEL)
        start.assert_not_called()

    def engine(self):
        engine = Engine(self.home / "store")
        self.addCleanup(engine.workflows.close)
        engine.inventory = lambda force=False: dict(online=False, models=[],
            cloud=["claude-cli", "codex-cli", "openai", "anthropic"])
        engine._start = lambda job: engine._run(job, engine.active[job])
        engine.change("settings", {"cloud": "ask"})
        return engine

    def test_only_exact_preview_sent_once_and_no_api_fallback(self):
        engine = self.engine()
        with patch.object(providers, "chat") as api:
            for i, provider in enumerate(cli.COMMANDS):
                ref = engine.change("submit", {"prompt":"Cloud question Δ", "model":provider})
                preview = engine.change("review", ref)
                self.assertEqual(preview["provider_model"], cli.DEFAULT_MODEL)
                self.assertEqual(preview["message"], "Cloud question Δ")
                self.assertEqual(len(self.calls.read_text().splitlines()) if self.calls.exists() else 0, i)
                request = dict(id=ref["id"], digest=preview["digest"])
                engine.change("approve", request)
                with self.assertRaises(ValueError):
                    engine.change("approve", request)
                answer, = engine.store.messages(ref["chat"])
                self.assertEqual(answer["answer"], "Reply 🌿", answer)
                self.assertEqual(answer["status"], "done")
                self.assertEqual(json.loads(self.calls.read_text().splitlines()[-1])["text"], preview["message"])
            api.assert_not_called()
            self.assertEqual(len(self.calls.read_text().splitlines()), 2)

    def test_changed_model_revocation_and_missing_binary_fail_closed(self):
        engine = self.engine()
        ref = engine.change("submit", {"prompt":"question", "model":"codex-cli"})
        review = engine.change("review", ref)
        with patch.dict(os.environ, AIOS_CODEX_CLI_MODEL="other"), self.assertRaises(ValueError):
            engine.change("approve", dict(id=ref["id"], digest=review["digest"]))
        review = engine.change("review", ref)
        engine.change("settings", {"cloud":"off"})
        with self.assertRaises(ValueError):
            engine.change("approve", dict(id=ref["id"], digest=review["digest"]))
        engine.change("settings", {"cloud":"ask"})
        ref = engine.change("submit", {"prompt":"question", "model":"codex-cli"})
        review = engine.change("review", ref)
        (self.home / "codex").unlink()
        with patch.object(providers, "chat") as api:
            with self.assertRaisesRegex(ValueError, "Review again"):
                engine.change("approve", dict(id=ref["id"], digest=review["digest"]))
            answer, = engine.store.messages(ref["chat"])
            self.assertEqual(answer["status"], "approval")
            self.assertFalse(self.calls.exists())
            api.assert_not_called()


    def test_replaced_command_after_approval_cannot_run(self):
        engine = self.engine()
        engine._start = lambda job: None
        ref = engine.change("submit", {"prompt": "question", "model": "claude-cli"})
        review = engine.change("review", ref)
        engine.change("approve", dict(id=ref["id"], digest=review["digest"]))
        (self.home / "codex").replace(self.home / "claude")
        with patch.object(cli.subprocess, "Popen") as launch:
            engine._run(ref["id"], engine.active[ref["id"]])
            launch.assert_not_called()
        answer, = engine.store.messages(ref["chat"])
        self.assertEqual(answer["status"], "failed")
        self.assertIn("CLI unavailable", answer["reason"])

    def test_current_attachment_only_after_review_with_no_prior_context(self):
        engine = self.engine()
        engine.change("memory/save", dict(version=0, text="Private long-term note", enabled=True))
        first = engine.change("submit", dict(model="claude-cli", prompt="Previous private question"))
        first_review = engine.change("review", first)
        engine.change("approve", dict(id=first["id"], digest=first_review["digest"]))
        fid = engine.change("upload", dict(name="readme.txt", content="Uploaded text: 春"))["id"]
        body = dict(model="codex-cli", prompt="Read the current file", chat=first["chat"],
                    files=[fid], request_id="b"*32)
        ref = engine.change("submit", body)
        review = engine.change("review", ref)
        self.assertNotIn("Private long-term note", review["message"])
        self.assertNotIn("Previous private question", review["message"])
        self.assertNotIn("Reply 🌿", review["message"])
        self.assertIn("Uploaded text: 春", review["message"])
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)
        engine.change("approve", dict(id=ref["id"], digest=review["digest"]))
        self.assertEqual(engine.change("submit", body), ref)
        calls = [json.loads(s) for s in self.calls.read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["text"], review["message"])

    def test_two_clients_approving_together_start_only_one_cli(self):
        engine = self.engine()
        ref = engine.change("submit", dict(model="codex-cli", prompt="Shared request"))
        review = engine.change("review", ref)
        gate = threading.Barrier(2, timeout=3)
        outcomes = []
        def approve():
            gate.wait()
            try:
                engine.change("approve", dict(id=ref["id"], digest=review["digest"]))
                outcomes.append("sent")
            except ValueError:
                outcomes.append("declined")
        clients = [threading.Thread(target=approve) for _ in range(2)]
        for client in clients:
            client.start()
        for client in clients:
            client.join(5)
        self.assertCountEqual(outcomes, ["sent", "declined"])
        self.assertEqual(len(self.calls.read_text().splitlines()), 1)

    def test_cli_sign_in_failure_never_switches_to_an_available_api(self):
        engine = self.engine()
        self.mode.write_text("key")
        with patch.object(providers, "chat") as api:
            ref = engine.change("submit", dict(model="claude-cli", prompt="My message"))
            review = engine.change("review", ref)
            engine.change("approve", dict(id=ref["id"], digest=review["digest"]))
            row, = engine.store.messages(ref["chat"])
            self.assertEqual(row["status"], "failed")
            self.assertIn("claude auth login", row["reason"])
            api.assert_not_called()
        self.assertFalse(self.calls.exists())
