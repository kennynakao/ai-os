"""Stress local input budgets, prior turns, provider endings and local metering offline."""

import io
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import harnesses, providers as p
from system.engine import Engine

MODEL = "qwen2.5:0.5b"


def wire(obj):
    return io.BytesIO(json.dumps(obj).encode())


def ndjson(*items):
    return io.BytesIO(b"".join(json.dumps(item).encode() + b"\n" for item in items))


def sse(*events):
    return io.BytesIO(b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events))


def tags(*entries):
    return wire({"models": list(entries)})


def device():
    return dict(cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
                thermal="nominal", temp_c=None, source="test")


def question(n):
    """A prompt of exactly n characters whose end is recognisable."""
    return "q" * (n - 4) + "TAIL"


FILES = [dict(name="a.txt", content="alpha line\n" * 400),
         dict(name="b.txt", content="beta " * 2000)]


class HarnessBudgetStressTests(unittest.TestCase):
    def test_direct_without_files_refuses_over_budget_locally(self):
        prompt = question(3240)
        with self.assertRaises(ValueError) as info:
            harnesses.direct(prompt, [], limit=3000)
        text = str(info.exception)
        self.assertIn("3,240", text)
        self.assertIn("3,000-character", text)
        self.assertNotRegex(text, r"-\d")
        # Exactly at the budget, under the default and for cloud: unchanged.
        self.assertEqual(harnesses.direct(question(3000), [], limit=3000), question(3000))
        self.assertEqual(harnesses.direct(question(6000), []), question(6000))
        self.assertEqual(harnesses.direct(prompt, [], remote=True, limit=3000), prompt)

    def test_every_harness_fits_or_refuses_with_long_prefixes(self):
        lengths = (10, 500, 2000, 2900, 2999, 3000, 3001, 3240, 6000)
        cases = {
            "direct": [[], FILES[:1], FILES],
            "research": [FILES[:1], FILES],
            "compare": [FILES],
            "brief": [FILES[:1], FILES],
            "editor": [[], FILES[:1]],
        }
        for limit in (3000, 8000):
            for key, file_sets in cases.items():
                for files in file_sets:
                    for n in lengths:
                        prompt = question(n)
                        with self.subTest(limit=limit, key=key, files=len(files), n=n):
                            try:
                                if key == "direct":
                                    message = harnesses.direct(prompt, files, limit=limit)
                                else:
                                    message, _ = harnesses.prepare(key, prompt, files, limit=limit)
                            except ValueError as error:
                                self.assertNotRegex(str(error), r"-\d")
                                self.assertGreater(n, 10 if key != "editor" else 0)
                                continue
                            self.assertLessEqual(len(message), limit)
                            # The question is never truncated to make room.
                            self.assertTrue(message.endswith(prompt))
                            for f in files:
                                self.assertIn(f["name"], message)


class EngineStressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for stub in (patch.dict(os.environ, AIOS_KEY_DIR=tmp.name + "/keys", AIOS_GUEST="0"),
                     patch("system.compute.hardware", return_value=device())):
            stub.start()
            self.addCleanup(stub.stop)
        self.engine = Engine(tmp.name + "/workspace")
        self.addCleanup(self.engine.workflows.close)
        self.engine.inventory = lambda force=False: dict(
            online=True, cloud=[], models=[dict(name=MODEL, size=1, loaded=True)])
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        self.engine.store.set_prefs(False, "off", "eco")

    def mock_chat(self, reply="Reply"):
        chat = patch.object(p, "chat", return_value=reply)
        self.addCleanup(chat.stop)
        return chat.start()

    def test_economy_direct_without_files_refuses_before_a_job(self):
        chat = self.mock_chat()
        with patch.object(self.engine, "_start") as launch:
            with self.assertRaisesRegex(ValueError, "3,000-character local input budget"):
                self.engine.submit(dict(prompt=question(3240), request_id="a" * 32))
            launch.assert_not_called()
        chat.assert_not_called()
        self.assertFalse(self.engine.active)
        self.assertEqual(self.engine.store.state()["jobs"], [])
        self.assertIsNone(self.engine.store.receipt("a" * 32))

    def test_budget_boundary_and_non_economy_plan(self):
        chat = self.mock_chat()
        self.engine.submit(dict(prompt=question(3000)))
        self.assertEqual(chat.call_args.args[1], [{"role": "user", "content": question(3000)}])
        # The standard plan allows the maximum question length.
        self.engine.store.set_prefs(False, "off", "auto")
        self.engine.submit(dict(prompt=question(6000)))
        self.assertEqual(chat.call_args.args[1][-1]["content"], question(6000))

    def test_long_past_turns_and_note_never_push_the_request_over_budget(self):
        chat = self.mock_chat("Intro. " + "body " * 900 + "END-7731")
        first = self.engine.submit(dict(prompt="Write a long answer " + "x" * 1500))
        chat.return_value = "Second " * 700
        self.engine.submit(dict(prompt="More " * 300, chat=first["chat"]))
        with patch.object(self.engine.memory, "background", return_value="NOTE " * 200):
            for n in (10, 1500, 2400, 2790, 2999, 3000):
                chat.reset_mock()
                with self.subTest(n=n):
                    turn = self.engine.submit(dict(prompt=question(n), chat=first["chat"]))
                    messages = chat.call_args.args[1]
                    self.assertLessEqual(sum(len(m["content"]) for m in messages), 3000)
                    self.assertTrue(messages[-1]["content"].endswith(question(n)))
                    self.assertEqual([m["role"] for m in messages][-1], "user")
                    self.assertEqual(len(messages) % 2, 1)
                    row = next(r for r in self.engine.messages(turn["chat"])
                               if r["id"] == turn["id"])
                    self.assertEqual(row["status"], "done")

    def test_send_time_backstop_never_sends_an_oversized_message(self):
        chat = self.mock_chat()
        with patch.object(self.engine, "_payload", return_value="x" * 3001):
            ref = self.engine.submit(dict(prompt="Hello"))
        chat.assert_not_called()
        turn, = self.engine.messages(ref["chat"])
        self.assertEqual(turn["status"], "failed")
        self.assertIn("No request was sent", turn["reason"])
        self.assertFalse(self.engine.active)

    def test_only_completed_local_runs_are_metered(self):
        with patch.object(p._http, "open") as http:
            p._CAPS.clear()
            self.addCleanup(p._CAPS.clear)
            http.side_effect = [
                tags(dict(name=MODEL)), wire({}), ndjson(
                    {"message": {"content": "Hi"}},
                    {"message": {"content": " there"}, "done": True, "done_reason": "stop",
                     "eval_count": 10, "eval_duration": 2_000_000_000,
                     "prompt_eval_count": 50, "load_duration": 500_000_000}),
                tags(dict(name=MODEL)), wire({}), ndjson({"message": {"content": "cut"}}),
                tags(dict(name=MODEL)), wire({}), ndjson(
                    {"message": {"content": " \n"}, "done": True, "eval_count": 3}),
            ]
            done = self.engine.submit(dict(prompt="Hello"))
            cut = self.engine.submit(dict(prompt="Hello again"))
            empty = self.engine.submit(dict(prompt="Third"))
        self.assertEqual(self.engine.messages(done["chat"])[0]["answer"], "Hi there")
        cut_turn, = self.engine.messages(cut["chat"])
        self.assertEqual(cut_turn["status"], "failed")
        self.assertIn("ended before", cut_turn["reason"])
        empty_turn, = self.engine.messages(empty["chat"])
        self.assertEqual(empty_turn["status"], "failed")
        self.assertIn("no text", empty_turn["reason"])
        usage = self.engine.store.local_usage()
        self.assertEqual(usage["total"], dict(runs=1, prompt=50, tokens=10))
        row, = usage["recent"]
        self.assertEqual(row["tps"], 5.0)
        self.assertEqual(row["load_s"], 0.5)


class ProviderEndingTests(unittest.TestCase):
    plan = {"options": {"num_predict": 128}, "keep_alive": "0s", "economy": True}

    def setUp(self):
        mock = patch.object(p._http, "open")
        self.http = mock.start()
        self.addCleanup(mock.stop)
        p._CAPS.clear()
        self.addCleanup(p._CAPS.clear)
        keys = patch.dict(os.environ, OPENAI_API_KEY="k", ANTHROPIC_API_KEY="k")
        keys.start()
        self.addCleanup(keys.stop)
        self.cancel = threading.Event()
        self.parts = []

    def local(self, stream, *items, **kwargs):
        self.http.side_effect = [tags(dict(name=MODEL)), wire({}), ndjson(*items)]
        return p.chat(MODEL, [{"role": "user", "content": "hi"}], stream, self.parts.append,
                      self.cancel, **kwargs)

    def cloud(self, model, stream, body):
        self.http.side_effect = [body]
        return p.chat(model, [{"role": "user", "content": "hi"}], stream, self.parts.append,
                      self.cancel)

    def test_ollama_incomplete_and_empty_endings(self):
        for stream in (True, False):
            with self.subTest(stream=stream):
                with self.assertRaisesRegex(p.ProviderError, "ended before"):
                    self.local(stream, {"message": {"content": "partial"}})
                with self.assertRaisesRegex(p.ProviderError, "output limit"):
                    self.local(stream, {"message": {"content": "x"}, "done": True,
                                        "done_reason": "length"})
                with self.assertRaisesRegex(p.ProviderError, "no text"):
                    self.local(stream, {"message": {"content": "\n "}, "done": True})
                with self.assertRaisesRegex(p.ProviderError, "Invalid Ollama"):
                    self.local(stream, {"message": "oops", "done": True})
        # A mid-stream error never becomes an answer, even after visible text.
        with self.assertRaisesRegex(p.ProviderError, "returned an error"):
            self.local(True, {"message": {"content": "a"}}, {"error": "boom"})

    def test_capped_answer_is_marked_incomplete_and_metered(self):
        usage = {}
        text = self.local(False, {"message": {"content": "Some words"}, "done": True,
                                  "done_reason": "length", "eval_count": 128,
                                  "eval_duration": 1_000_000_000},
                          plan=self.plan, usage=usage)
        self.assertTrue(text.startswith("Some words"))
        self.assertIn("128-token output limit", text)
        self.assertTrue(usage["incomplete"])
        self.assertEqual(usage["tokens"], 128)
        self.assertEqual(usage["tps"], 128.0)

    def test_malformed_counters_are_not_metered(self):
        usage = {}
        self.local(False, {"message": {"content": "ok"}, "done": True, "eval_count": -5,
                           "prompt_eval_count": "9", "eval_duration": 2 ** 70,
                           "load_duration": True}, usage=usage)
        self.assertEqual(usage, dict(prompt=None, tokens=None, tps=None, load_s=None))

    def test_cloud_incomplete_and_empty_endings(self):
        with self.assertRaisesRegex(p.ProviderError, "did not complete"):
            self.cloud("openai", False, wire({"status": "incomplete", "output": []}))
        with self.assertRaisesRegex(p.ProviderError, "Invalid Cloud"):
            self.cloud("openai", False, wire({"status": "completed"}))
        with self.assertRaisesRegex(p.ProviderError, "no text"):
            self.cloud("openai", True, sse(
                {"type": "response.output_text.delta", "delta": "  "},
                {"type": "response.completed"}))
        with self.assertRaisesRegex(p.ProviderError, "did not complete"):
            self.cloud("openai", True, sse(
                {"type": "response.output_text.delta", "delta": "Hi"},
                {"type": "response.incomplete"}))
        with self.assertRaisesRegex(p.ProviderError, "output limit"):
            self.cloud("anthropic", True, sse(
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}},
                {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}}))
        with self.assertRaisesRegex(p.ProviderError, "ended before"):
            self.cloud("anthropic", True, sse(
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}}))
        with self.assertRaisesRegex(p.ProviderError, "output limit"):
            self.cloud("anthropic", False, wire(
                {"stop_reason": "max_tokens", "content": [{"type": "text", "text": "Hi"}]}))


if __name__ == "__main__":
    unittest.main()
