"""Regressions for input budgets, chat capability, incomplete output and buffered checks."""

import io
import itertools
import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from system import compute, harnesses, providers as p
from system.engine import Engine
from system.router import decide
from system.store import Store

MODEL = "qwen2.5:0.5b"
EMBED = "tiny-vectors:latest"


def wire(obj):
    return io.BytesIO(json.dumps(obj).encode())


def ndjson(*items):
    return io.BytesIO(b"".join(json.dumps(item).encode() + b"\n" for item in items))


def device(thermal="nominal"):
    return dict(cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
                thermal=thermal, temp_c=None, source="test")


class InputBudgetTests(unittest.TestCase):
    files = [dict(name="a.md", content="The ruby is red."),
             dict(name="b.md", content="A ruby is a gemstone.")]

    def test_compare_refuses_instead_of_negative_allocation(self):
        prompt = "Compare the ruby descriptions. " + "x" * 3209
        self.assertEqual(len(prompt), 3240)
        with self.assertRaises(ValueError) as info:
            harnesses.prepare("compare", prompt, self.files, limit=3000)
        text = str(info.exception)
        self.assertIn("fewer files", text)
        self.assertNotRegex(text, r"-\d")

    def test_every_source_has_evidence_at_the_boundary(self):
        docs = [dict(name=f"{i}.txt", content=f"ruby{i} " + "w" * 900 + f" end{i}\nruby{i} short")
                for i in range(3)]
        for key in ("compare", "research"):
            with self.subTest(key=key):
                low, high = 0, 8000
                while low < high:  # Smallest limit that fits.
                    mid = (low + high) // 2
                    try:
                        harnesses.prepare(key, "ruby", docs, limit=mid)
                        high = mid
                    except ValueError:
                        low = mid + 1
                message, skills = harnesses.prepare(key, "ruby", docs, limit=low)
                self.assertLessEqual(len(message), low)
                for i in range(3):
                    section = message.split(f"Source {i + 1} · {i}.txt\n", 1)[1]
                    self.assertRegex(section, rf"^L\d+  \S*ruby{i}")
                self.assertIn("3 of 3 sources", skills[0])
                with self.assertRaises(ValueError):
                    harnesses.prepare(key, "ruby", docs, limit=low - 1)

    def test_long_first_line_still_yields_a_clipped_passage(self):
        docs = [dict(name="one.txt", content="ruby " + "z" * 2000), self.files[1]]
        message, _ = harnesses.prepare("compare", "ruby", docs, limit=600)
        self.assertLessEqual(len(message), 600)
        self.assertIn("one.txt\nL1  ruby zzz", message)
        self.assertIn("…", message)
        self.assertIn("b.md\nL1  A ruby is a gemstone.", message)

    def test_editor_uses_the_plan_budget(self):
        draft = dict(name="draft.md", content="Sentence. " * 480)
        with self.assertRaisesRegex(ValueError, "complete draft"):
            harnesses.prepare("editor", "Tighten this.", [draft], limit=3000)
        message, _ = harnesses.prepare("editor", "Tighten this.", [draft], limit=8000)
        self.assertIn(draft["content"].strip(), message)
        harnesses.prepare("editor", "Tighten this.", [draft], remote=True, limit=3000)

    def test_direct_context_fits_and_keeps_every_file(self):
        big = dict(name="big.txt", content="filler\n" * 2000 + "ruby facts")
        message = harnesses.direct("ruby", [big, self.files[0]], limit=3000)
        self.assertLessEqual(len(message), 3000)
        self.assertIn("ruby facts", message)
        self.assertIn("Source a.md\nThe ruby is red.", message)
        self.assertTrue(message.endswith("Question\nruby"))
        with self.assertRaisesRegex(ValueError, "Shorten the instructions"):
            harnesses.direct("q" * 2900, [big, self.files[0]], limit=3000)
        self.assertEqual(harnesses.direct("only", []), "only")
        remote = harnesses.direct("ruby", [big], remote=True, limit=3000)
        self.assertIn(big["content"], remote)


class EngineBudgetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hw = patch("system.compute.hardware", return_value=device())
        hw.start()
        self.addCleanup(hw.stop)
        chat = patch.object(p, "chat", return_value="Reply")
        self.chat = chat.start()
        self.addCleanup(chat.stop)
        self.engine = Engine(tmp.name)
        self.engine.inventory = lambda force=False: dict(
            online=True, cloud=[], models=[dict(name=MODEL, size=1, loaded=True)])
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        self.engine.store.set_prefs(True, "off", "eco")

    def test_economy_compare_and_editor_fail_before_a_job(self):
        a = self.engine.store.upload("a.md", "The ruby is red.")
        b = self.engine.store.upload("b.md", "A ruby is a gemstone.")
        with self.assertRaisesRegex(ValueError, "labelled passage"):
            self.engine.submit(dict(prompt="p" * 3240, harness="compare", files=[a, b]))
        draft = self.engine.store.upload("draft.md", "Sentence. " * 480)
        with self.assertRaisesRegex(ValueError, "3,000-character"):
            self.engine.submit(dict(prompt="Tighten.", harness="editor", files=[draft]))
        self.assertEqual(self.engine.store.state()["jobs"], [])
        self.chat.assert_not_called()

    def test_continue_sees_the_end_of_a_long_answer(self):
        answer = "Intro. " + "body " * 600 + "END-CODE-7731"
        self.chat.return_value = answer
        first = self.engine.submit(dict(prompt="Write a long answer"))
        self.chat.return_value = "Continued"
        self.engine.submit(dict(prompt="Continue", chat=first["chat"]))
        messages = self.chat.call_args.args[1]
        self.assertEqual(messages[-1], {"role": "user", "content": "Continue"})
        self.assertTrue(messages[-2]["content"].endswith("END-CODE-7731"))
        self.assertIn("omitted", messages[-2]["content"])
        self.assertLessEqual(sum(len(m["content"]) for m in messages), 3000)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)

    def turn(self, chat, question, answer):
        job = self.store.new_job(chat, question, MODEL)
        self.store.update(job, "done", answer=answer)

    def test_tail_kept_notice_removed_and_empty_answers_skipped(self):
        chat = "c" * 32
        self.turn(chat, "Empty", "\n\n[Reached the 128-token output limit. Ask me to continue.]")
        time.sleep(0.01)
        self.turn(chat, "Long", "a" * 2216 + "TAIL-MARK"
                  + "\n\n[Reached the 384-token output limit. Ask me to continue.]")
        history = self.store.history(chat)
        self.assertEqual([m["role"] for m in history], ["user", "assistant"])
        self.assertTrue(history[1]["content"].endswith("TAIL-MARK"))
        self.assertNotIn("output limit", history[1]["content"])
        time.sleep(0.01)
        self.turn(chat, "Newer", "b" * 5000 + "LAST")
        history = self.store.history(chat)
        older, latest = history[1]["content"], history[3]["content"]
        self.assertLessEqual(len(older), 1200)
        self.assertTrue(older.endswith("TAIL-MARK"))
        self.assertIn("characters omitted", older)
        self.assertLessEqual(len(latest), 4000)
        self.assertTrue(latest.endswith("LAST"))


def tags(*entries):
    return wire({"models": list(entries)})


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        mock = patch.object(p._http, "open")
        self.http = mock.start()
        self.addCleanup(mock.stop)
        p._CAPS.clear()
        self.addCleanup(p._CAPS.clear)
        self.entries = [dict(name=EMBED, size=10, digest="sha-embed"),
                        dict(name=MODEL, size=400, digest="sha-chat")]

    def urls(self):
        return [call.args[0].full_url.rsplit("/", 1)[1] for call in self.http.call_args_list]

    def test_inventory_filters_non_chat_models_and_caches_by_digest(self):
        self.http.side_effect = [
            tags(*self.entries), wire({"capabilities": ["embedding"]}),
            wire({"capabilities": ["completion"]}), wire({"models": []}),
        ]
        result = p.inventory()
        self.assertEqual([m["name"] for m in result["models"]], [MODEL])
        self.assertEqual(result["other"], [dict(name=EMBED, size=10, capabilities=["embedding"])])
        self.http.reset_mock()
        self.http.side_effect = [tags(*self.entries), wire({"models": []})]
        self.assertEqual([m["name"] for m in p.inventory()["models"]], [MODEL])
        self.assertEqual(self.urls(), ["tags", "ps"])  # No repeated /show polling.

    def test_failed_chat_check_is_remembered(self):
        self.http.side_effect = [tags(*self.entries), wire({"capabilities": ["embedding"]})]
        with self.assertRaisesRegex(p.ProviderError, "does not support chat"):
            p.chat(EMBED, [{"role": "user", "content": "hi"}], False, None, threading.Event())
        self.assertFalse(p._CAPS["sha-embed"][1][0])

    def test_name_fallback_without_digest(self):
        self.http.side_effect = [
            tags(dict(name="nomic-embed-text"), dict(name=MODEL)), wire({"models": []})]
        result = p.inventory()
        self.assertEqual([m["name"] for m in result["models"]], [MODEL])
        self.assertEqual(self.urls(), ["tags", "ps"])

    def test_auto_and_router_ignore_annotated_non_chat_models(self):
        embed = dict(name=EMBED, size=1, loaded=True, capabilities=["embedding"], chat=False)
        chat = dict(name=MODEL, size=400_000_000, loaded=False)
        with patch.object(compute, "hardware", return_value=device()):
            plan = compute.Governor().snapshot({"models": [embed, chat]}, "auto")
        self.assertEqual(plan["recommended"], MODEL)
        self.assertNotIn(EMBED, plan["fits"])
        with self.assertRaisesRegex(ValueError, "cannot chat"):
            compute.Governor().admit(plan, EMBED, EMBED)
        prefs = {"cloud": "off"}
        inventory = {"models": [embed, chat], "cloud": []}
        self.assertEqual(decide("auto", inventory, prefs, 10, False).model, MODEL)
        with self.assertRaises(ValueError):
            decide(EMBED, inventory, prefs, 10, False)


class OutputTests(unittest.TestCase):
    plan = {"options": {"num_predict": 128}, "keep_alive": "0s", "economy": True}

    def setUp(self):
        mock = patch.object(p._http, "open")
        self.http = mock.start()
        self.addCleanup(mock.stop)
        self.cancel = threading.Event()
        self.parts, self.ticks = [], []

    def run_chat(self, stream, *response, **kwargs):
        self.http.side_effect = [tags(dict(name=MODEL)), wire({}), ndjson(*response)]
        return p.chat(MODEL, [{"role": "user", "content": "hi"}], stream, self.parts.append,
                      self.cancel, **kwargs)

    def test_thought_only_answer_at_cap_is_not_completed(self):
        usage = {}
        for stream in (True, False):
            with self.assertRaisesRegex(p.ProviderError, "before writing a visible answer"):
                self.run_chat(stream, {"done": True, "done_reason": "length", "eval_count": 128,
                                       "message": {"content": "", "thinking": "x" * 400}},
                              plan=self.plan, usage=usage)
        self.assertTrue(usage["incomplete"])
        with self.assertRaisesRegex(p.ProviderError, "no text"):
            self.run_chat(False, {"done": True, "message": {"content": "  \n"}})

    def test_buffered_output_still_ticks_and_streams_on_the_wire(self):
        text = self.run_chat(False, {"message": {"thinking": "t"}}, {"message": {"content": "A"}},
                             {"message": {"content": "B"}, "done": True},
                             tick=lambda: self.ticks.append(1))
        self.assertEqual(text, "AB")
        self.assertEqual(self.parts, [])
        self.assertEqual(len(self.ticks), 3)
        self.assertIs(json.loads(self.http.call_args.args[0].data)["stream"], True)

    def test_stop_during_buffered_output(self):
        def tick():
            self.ticks.append(1)
            self.cancel.set()

        with self.assertRaises(InterruptedError):
            self.run_chat(False, {"message": {"content": "A"}}, {"message": {"content": "B"}},
                          {"done": True}, tick=tick)
        self.assertEqual(len(self.ticks), 1)


class Delayed:
    """A synthetic Ollama stream that turns the device critical after the first chunk."""

    def __init__(self, hw):
        self.hw, self.sent = hw, 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        for n in range(20):
            if n == 1:
                self.hw.return_value = device("critical")
            self.sent += 1
            yield json.dumps({"message": {"content": f"w{n} "}}).encode() + b"\n"
        yield json.dumps({"done": True, "message": {"content": ""}}).encode() + b"\n"


class ThermalDisplayTests(unittest.TestCase):
    def test_streaming_on_and_off_both_stop_mid_response(self):
        sent = {}
        for stream in (True, False):
            with self.subTest(stream=stream):
                tmp = tempfile.TemporaryDirectory()
                self.addCleanup(tmp.cleanup)
                with patch("system.compute.hardware", return_value=device()) as hw, \
                        patch.object(p._http, "open") as http:
                    engine = Engine(tmp.name)
                    engine.inventory = lambda force=False: dict(
                        online=True, cloud=[], models=[dict(name=MODEL, size=1, loaded=True)])
                    engine._start = lambda job: engine._run(job, engine.active[job])
                    engine.store.set_prefs(stream, "off", "auto")
                    body = Delayed(hw)
                    http.side_effect = [tags(dict(name=MODEL)), wire({}), body]
                    clock = itertools.count(time.monotonic(), 4)
                    with patch("system.engine.time.monotonic", side_effect=lambda: next(clock)):
                        ref = engine.submit(dict(prompt="Write slowly"))
                    turn = engine.messages(ref["chat"])[0]
                    self.assertEqual(turn["status"], "failed")
                    self.assertIn("thermal pressure", turn["reason"])
                    sent[stream] = body.sent
        self.assertLess(sent[False], 20)
        self.assertLessEqual(abs(sent[True] - sent[False]), 1)


if __name__ == "__main__":
    unittest.main()
