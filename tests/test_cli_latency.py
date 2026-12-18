"""Interactive CLI delivery with no actual provider or user account."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import cli_cloud as cli, providers
from system.engine import Engine


class PreviewTests(unittest.TestCase):
    def test_codex_never_concatenates_messages_or_displays_internal_items(self):
        visible = []
        preview = cli._Preview("codex-cli", lambda *event: visible.append(event))
        for kind, phase in (("reasoning", "final_answer"), ("agent_message", "commentary"),
                            ("agent_message", None)):
            preview(json.dumps(dict(type="item.completed", item=dict(type=kind, phase=phase, text="ignore"))))
        self.assertEqual(visible, [])
        preview(b'{"type":"item.completed","item":{"type":"agent_message","phase":"final_answer","text":"final"}}')
        self.assertEqual(visible, [("finishing", "final", True)])
        preview(b'{"type":"turn.completed"}')
        preview(b'{"type":"item.completed","item":{"type":"agent_message","text":"ignore"}}')
        self.assertTrue(all(event[1] == "final" for event in visible))

    def test_claude_stream_only_accepts_top_level_text(self):
        seen = []
        preview = cli._Preview("claude-cli", lambda *event: seen.append(event))

        def block(kind, parent=None, **kw):
            preview(json.dumps(dict(type="stream_event", parent_tool_use_id=parent,
                                    event=dict(type=kind, index=0, **kw))))

        block("content_block_start", content_block={"type": "thinking"})
        block("content_block_delta", delta=dict(type="text_delta", text="hidden"))
        block("content_block_start", content_block={"type": "text"})
        block("content_block_delta", parent="tool", delta=dict(type="text_delta", text="tool text"))
        block("content_block_delta", delta=dict(type="thinking_delta", text="hidden"))
        block("content_block_delta", delta=dict(type="text_delta", text="visible"))
        block("content_block_stop")
        block("content_block_delta", delta=dict(type="text_delta", text="too late"))
        with self.assertRaisesRegex(cli.CliError, "usage limit"):
            preview(json.dumps(dict(type="result", is_error=True, result="You've hit your weekly limit")))
        self.assertEqual(seen, [("writing", "visible")])

    def test_jsonl_handles_split_utf8_and_multiple_lines(self):
        script = ("import os,time\n"
                  "os.write(1, b'a\\n\\xe6'); time.sleep(.04); os.write(1,b'\\x97\\xa5\\nb\\n')")
        lines = []
        with tempfile.TemporaryDirectory() as folder:
            code, raw, _ = cli._run([sys.executable, "-B", "-c", script], folder, {},
                                     threading.Event(), on_line=lines.append)
        self.assertEqual(code, 0)
        self.assertEqual(lines, [b"a", "日".encode(), b"b"])
        self.assertEqual(raw, "a\n日\nb\n".encode())


class FastChatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for ctx in (patch.dict(os.environ, dict(HOME=tmp.name, AIOS_KEY_DIR=tmp.name + "/keys"), clear=True),
                    patch.object(cli, "identity", return_value=("/stub",)),
                    patch("system.compute.hardware", return_value=dict(cpu_count=4, thermal="nominal"))):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.engine = Engine(tmp.name + "/data")
        self.addCleanup(self.engine.workflows.close)
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        self.engine.change("settings", {"cloud": "ask"})
        self.engine.catalog = dict(online=False, models=[], cloud=list(cli.COMMANDS))
        self.engine.last_check = 0

    def ask(self, text="hello", provider="codex-cli", **kw):
        request = self.engine.submit(dict(prompt=text, model=provider, **kw))
        return request, self.engine.review(request["id"])

    def test_quick_mode_is_bound_to_one_approval_no_ollama_probe(self):
        with patch.object(providers, "inventory", side_effect=AssertionError("local probe")), \
             patch.object(cli, "generate", return_value="Done") as call:
            req, old = self.ask()
            self.engine.sync({"chat": req["chat"]})
            self.assertNotEqual(old["digest"], old["quick_digest"])
            self.engine.review(req["id"])
            with self.assertRaises(ValueError):
                self.engine.control(req["id"], "approve", old["quick_digest"])
            current = self.engine.review(req["id"])
            self.engine.control(req["id"], "approve", current["quick_digest"])
            with self.assertRaises(ValueError):
                self.engine.control(req["id"], "approve", current["digest"])
            call.assert_called_once()
            self.assertTrue(call.call_args.kwargs["quick"])
            self.assertEqual(call.call_args.args[1], "hello")
            self.assertEqual(self.engine.sync(dict(chat=req["chat"], brief=True))["turns"][0]["answer"], "Done")

    def test_normal_approval_is_unchanged_and_complex_prompts_skip_quick(self):
        with patch.object(cli, "generate", return_value="Done") as call:
            req, review = self.ask()
            self.engine.control(req["id"], "approve", review["digest"])
            self.assertFalse(call.call_args.kwargs["quick"])
        file = self.engine.store.upload("source.txt", "document")
        for kwargs in (dict(files=[file]), dict(provider="claude-cli"), dict(text="a" * 513), dict(harness="editor")):
            request, review = self.ask(**kwargs)
            self.assertNotIn("quick_digest", review)
            self.engine.control(request["id"], "stop")
        with patch.dict(os.environ, AIOS_CODEX_CLI_MODEL="custom"):
            self.assertNotIn("quick_digest", self.ask()[1])

    def test_quick_uses_private_fixed_guide_and_preserves_restrictions(self):
        answers = b'{"type":"item.completed","item":{"type":"agent_message","text":"Hi"}}\n{"type":"turn.completed"}\n'
        paths = []

        def launch(args, folder, env, cancel, data, **kw):
            guide = Path(json.loads(next(x.split("=", 1)[1] for x in args if x.startswith("model_instructions_file="))))
            paths.append(guide)
            self.assertEqual(guide.parent, Path(folder))
            self.assertEqual(guide.read_text().strip(), cli.CHAT_GUIDE)
            self.assertEqual(data, b"synthetic question")
            self.assertNotIn("synthetic question", str(args))
            for flag in ('model_reasoning_effort="low"', "features.shell_tool=false",
                         "--ignore-user-config", "read-only", "--ephemeral"):
                self.assertIn(flag, args)
            self.assertFalse(any("service_tier" in x for x in args))
            return 0, answers, b""

        with patch.object(cli, "_account"), patch.object(cli, "_run", side_effect=launch):
            self.assertEqual(cli.generate("codex-cli", "synthetic question", threading.Event(),
                                          cli.DEFAULT_MODEL, quick=True), "Hi")
        self.assertFalse(paths[0].exists())

    def test_preview_is_scoped_to_chat_and_never_committed_on_failure(self):
        for enabled in (True, False):
            self.engine.change("settings", {"stream": enabled})
            req, review = self.ask(provider="claude-cli")
            observed = []
            def generate(*args, update, **kwargs):
                update("connecting")
                update("writing", "provis")
                update("writing", "ional")
                state = self.engine.sync(dict(chat=req["chat"]))
                observed.append(state["turns"][0])
                observed.append(self.engine.sync(dict(chat=req["chat"], since=state["revision"],
                                                      brief=True))["updates"][req["id"]])
                other = self.engine.sync(dict(chat="a"*32))
                observed.append(other["turns"])
                raise cli.CliError("rejected")

            with patch.object(cli, "generate", side_effect=generate):
                self.engine.control(req["id"], "approve", review["digest"])
            self.assertEqual(len(observed), 3)
            for item in observed[:2]:
                self.assertEqual(item["answer"] or "", "provisional" if enabled else "")
                self.assertEqual(item["cli_stage"], "writing")
                self.assertIn("cli_seconds", item)
            self.assertEqual(observed[-1], [])
            saved, = self.engine.messages(req["chat"])
            self.assertEqual(saved["status"], "failed")
            self.assertNotIn("provisional", json.dumps(saved))
