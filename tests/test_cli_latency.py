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
    def test_codex_conflicting_login_blocks_request_on_either_pipe(self):
        signed_in = b" \tLogged in using ChatGPT \r\n"
        with patch.object(cli, "identity", return_value=("/stub",)), patch.object(cli, "_run") as run:
            for other in (b"Logged in using an API key - secret", b"Not logged in",
                          b"Signed in with API_KEY", b"Logged out", b"API-key: secret"):
                for out, err in ((signed_in, other), (other, signed_in), (signed_in + other, b"")):
                    with self.subTest(out=out, err=err):
                        run.reset_mock()
                        run.return_value = (0, out, err)
                        with self.assertRaisesRegex(cli.CliError, "codex login") as failure:
                            cli.generate("codex-cli", "private", threading.Event(), cli.DEFAULT_MODEL)
                        self.assertNotIn("secret", str(failure.exception))
                        run.assert_called_once()
                        self.assertEqual(run.call_args.args[0], ["/stub", "login", "status"])
            run.return_value = (0, b"Warning: unrelated\n", signed_in)
            cli._account("codex-cli", "/stub", ".", {}, threading.Event())
            run.return_value = (0, signed_in, signed_in)
            cli._account("codex-cli", "/stub", ".", {}, threading.Event())

    def test_large_claude_tail_is_only_decoded_at_record_boundary(self):
        preview = cli._Preview("claude-cli", self.fail)
        raw = b'{"type":"system","text":"' + b"x" * 65536 + b'"}'
        with patch.object(cli.json, "loads", wraps=json.loads) as loads:
            preview.check_tail(raw, 0, 65536)
            loads.assert_not_called()
            preview(raw)
            loads.assert_called_once()

    def test_claude_stream_error_rejects_later_success_but_child_errors_do_not(self):
        top = b'{"type":"result","subtype":"success","result":"ok"}'
        error = dict(type="stream_event", event=dict(type="error", error=dict(message="secret")))
        for parent in (None, "child"):
            raw = json.dumps(dict(error, parent_tool_use_id=parent)).encode()
            seen = []
            preview = cli._Preview("claude-cli", lambda *event: seen.append(event))
            if parent is None:
                with self.assertRaisesRegex(cli.CliError, "unexpected event"):
                    preview(raw)
                with self.assertRaisesRegex(cli.CliError, "unexpected event"):
                    cli._claude_result(raw + b"\n" + top)
                self.assertEqual(seen, [])
            else:
                for line in (raw, top, raw):
                    preview(line)
                self.assertEqual(seen, [("finishing", "ok", True)])
                self.assertEqual(cli._claude_result(b"\n".join((raw, top, raw))), top)

    def test_second_start_cannot_complete_an_abandoned_message(self):
        start = b'{"type":"turn.started"}'
        answered = b'{"type":"item.completed","item":{"type":"agent_message","text":"abandoned"}}'
        done = b'{"type":"turn.completed"}'
        for records in ([start, answered, start, done], [answered, start, done], [start, start, answered, done]):
            preview = cli._Preview("codex-cli", lambda *event: None)
            with self.subTest(records=records):
                with self.assertRaisesRegex(cli.CliError, "second turn"):
                    for line in records:
                        preview(line)
                with self.assertRaisesRegex(cli.CliError, "second turn"):
                    cli._answer("codex-cli", b"\n".join(records))

    def test_invalid_record_fails_without_waiting_for_exit_or_exposing_output(self):
        for provider in cli.COMMANDS:
            for record in (b'bad secret', b'[{"type":"secret"}]', b'null'):
                preview = cli._Preview(provider, lambda *event: self.fail(event))
                with self.subTest(provider=provider, record=record):
                    with self.assertRaisesRegex(cli.CliError, "unreadable") as caught:
                        preview(record)
                    self.assertNotIn("secret", str(caught.exception))

    def test_commentary_never_becomes_a_codex_answer(self):
        def message(phase, text):
            return json.dumps(dict(type="item.completed",
                                   item=dict(type="agent_message", phase=phase, text=text))).encode()
        draft = message("commentary", "private draft")
        done = b'{"type":"turn.completed"}'
        for records, expected in (
            ([draft, done], None),
            ([message("final_answer", "final"), draft, done], "final"),
            ([message("final_answer", "final"), message(None, "unphased"), done], "final"),
            ([message(None, "first"), message(None, "last"), done], "last"),
        ):
            with self.subTest(records=records):
                visible = []
                preview = cli._Preview("codex-cli", lambda *event: visible.append(event[1]))
                raw = b"\n".join(records)
                if expected is None:
                    with self.assertRaises(cli.CliError):
                        for line in records:
                            preview(line)
                    with self.assertRaises(cli.CliError):
                        cli._answer("codex-cli", raw)
                    self.assertEqual(visible, [])
                else:
                    for line in records:
                        preview(line)
                    self.assertEqual(set(visible), {expected})
                    self.assertEqual(cli._answer("codex-cli", raw), expected)

    def test_nested_claude_result_cannot_replace_or_preempt_parent(self):
        nested = b'{"type":"result","subtype":"success","parent_tool_use_id":"x","result":"child"}'
        top = b'{"type":"result","subtype":"success","result":"answer"}'
        with self.assertRaises(cli.CliError):
            cli._claude_result(nested)
        with self.assertRaises(cli.CliError):
            cli._answer("claude-cli", nested)
        raw = b"\n".join([nested, top, nested])
        seen = []
        preview = cli._Preview("claude-cli", lambda *event: seen.append(event))
        for line in raw.splitlines():
            preview(line)
        self.assertEqual(seen, [("finishing", "answer", True)])
        self.assertEqual(cli._answer("claude-cli", cli._claude_result(raw)), "answer")
        with self.assertRaises(cli.CliError):
            cli._claude_result(raw + b"\n" + top)

    def test_terminal_failures_do_not_wait_for_a_lingering_process(self):
        for provider, raw in (
            ("codex-cli", b'{"type":"error","message":"secret"}\n{"type":"turn.failed"}\n'),
            ("claude-cli", b'{"type":"result","is_error":true,"result":"secret"}\n'),
            ("claude-cli", b'{"type":"result","is_error":true,"result":"secret"}'),
        ):
            with self.subTest(provider=provider, raw=raw), tempfile.TemporaryDirectory() as folder:
                script = f"import os,time; os.write(1,{raw!r}); os.close(1); time.sleep(5)"
                preview = cli._Preview(provider, lambda *event: self.fail(event))
                with self.assertRaisesRegex(cli.CliError, "could not complete") as caught:
                    cli._run([sys.executable, "-B", "-I", "-c", script], folder, {},
                             threading.Event(), timeout=1.5, on_line=preview)
                self.assertNotIn("secret", str(caught.exception))

    def test_cancel_stops_callbacks_in_same_read(self):
        cancel = threading.Event()
        seen = []

        def stop(line):
            seen.append(line)
            cancel.set()

        with tempfile.TemporaryDirectory() as folder, self.assertRaises(InterruptedError):
            cli._run([sys.executable, "-B", "-I", "-c", "print('first'); print('second')"],
                     folder, {}, cancel, timeout=2, on_line=stop)
        self.assertEqual(seen, [b"first"])

    def test_trailing_error_after_success_stops_a_lingering_cli(self):
        for provider, success in (
            ("codex-cli", b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n'
                          b'{"type":"turn.completed"}'),
            ("claude-cli", b'{"type":"result","subtype":"success","result":"ok"}'),
        ):
            for ending in (b"\n", b" \t"):
                with self.subTest(provider=provider, ending=ending), tempfile.TemporaryDirectory() as folder:
                    raw = success + b'\n\n{"type":"error","message":"secret"}' + ending
                    child = f"import os,time; os.write(1,{raw!r}); time.sleep(5)"
                    seen = []
                    preview = cli._Preview(provider, lambda *event: seen.append(event))
                    with self.assertRaisesRegex(cli.CliError, "unexpected event") as failure:
                        cli._run([sys.executable, "-B", "-I", "-c", child], folder, {},
                                 threading.Event(), timeout=1.5, on_line=preview)
                    self.assertNotIn("secret", str(failure.exception))
                    self.assertEqual(seen, [("finishing", "ok", True)])

    def test_unterminated_tail_accepts_whitespace_and_split_claude_child(self):
        for provider, success, tail in (
            ("codex-cli", b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\n'
                          b'{"type":"turn.completed"}', b" \t"),
            ("claude-cli", b'{"type":"result","subtype":"success","result":"ok"}',
             b'{"type":"stream_event","event":{"type":"error"},"parent_tool_use_id":"child"}'),
        ):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                split = tail.find(b"}") + 1
                first = success + b"\n" + tail[:split]
                child = (f"import os,time; os.write(1,{first!r}); time.sleep(.05);"
                         f"os.write(1,{tail[split:]!r})")
                seen = []
                preview = cli._Preview(provider, lambda *event: seen.append(event))
                code, raw, _ = cli._run([sys.executable, "-B", "-I", "-c", child], folder, {},
                                        threading.Event(), timeout=2, on_line=preview)
                self.assertEqual(code, 0)
                self.assertEqual(raw, success + b"\n" + tail)
                self.assertEqual(seen, [("finishing", "ok", True)])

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
        with self.assertRaisesRegex(cli.CliError, "unexpected event"):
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
        block("content_block_start", content_block={"type": "text"})
        block("message_stop")
        block("content_block_delta", delta=dict(type="text_delta", text="after message"))
        with self.assertRaisesRegex(cli.CliError, "usage limit"):
            preview(json.dumps(dict(type="result", is_error=True, result="You've hit your weekly limit")))
        self.assertEqual(seen, [("writing", "visible")])

    def test_claude_restarted_message_replaces_previous_partial(self):
        seen = []

        def display(stage, text, replace=False):
            seen.append(text if replace or not seen else seen[-1] + text)

        preview = cli._Preview("claude-cli", display)
        for chunks in (["draft"], ["", "new", " reply"]):
            preview(b'{"type":"stream_event","event":{"type":"message_start"}}')
            preview(b'{"type":"stream_event","event":{"type":"content_block_start",'
                    b'"index":0,"content_block":{"type":"text"}}}')
            for text in chunks:
                block = dict(type="content_block_delta", index=0, delta=dict(type="text_delta", text=text))
                preview(json.dumps(dict(type="stream_event", event=block)))
        self.assertEqual(seen, ["draft", "new", "new reply"])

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

    def test_cli_review_after_local_catalog_invalidation_stays_responsive(self):
        request, review = self.ask()
        self.engine._invalidate_inventory()
        with patch.object(providers, "inventory", side_effect=AssertionError("unexpected model probe")), \
             patch.object(cli, "executable", return_value="/stub"):
            view = self.engine.sync(dict(chat=request["chat"]))
            self.assertEqual(view["state"]["reviews"][0]["id"], request["id"])
            self.assertIn("codex-cli", view["state"]["inventory"]["cloud"])
            self.assertIsNone(self.engine.catalog)
            self.engine.control(request["id"], "stop")
        with patch.object(providers, "inventory", return_value=dict(cloud=[], models=[], online=True)):
            self.assertTrue(self.engine.sync(dict(chat=request["chat"]))["state"]["inventory"]["online"])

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
