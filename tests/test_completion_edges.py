"""Incomplete transports and Direct-mode sampling, all tested with synthetic inputs."""
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import providers
from system.engine import Engine


class DirectEdgeTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        hw = dict(thermal="nominal", ram_available=6 << 30, ram_total=8 << 30, cpu_count=4,
                  temp_c=None, source="test")
        for stub in (patch.dict(os.environ, AIOS_KEY_DIR=td.name + "/keys", AIOS_GUEST="0"),
                     patch("system.compute.hardware", return_value=hw)):
            stub.start()
            self.addCleanup(stub.stop)
        self.app = Engine(Path(td.name) / "workspace")
        self.app.inventory = lambda *args, **kwargs: dict(online=True, cloud=[], models=[
            dict(name="tiny:1b", size=100 << 20, loaded=True)])
        self.app.store.set_prefs(True, "off", "eco")
        self.addCleanup(self.app.workflows.close)
        self.app._start = lambda j: self.app._run(j, self.app.active[j])

    def test_aborted_generation_cannot_trigger_workflows_or_count_as_success(self):
        for reason in ("error", "cancelled", "unknown"):
            response = dict(message={"content": "partial only"}, done=True, done_reason=reason, eval_count=99)
            with self.subTest(reason=reason), patch.object(providers, "_check_local", return_value={}), \
                 patch.object(providers, "_open", return_value=io.BytesIO(json.dumps(response).encode())), \
                 patch.object(self.app.workflows, "completed") as hook:
                ref = self.app.submit({"prompt": "Write your answer"})
                hook.assert_not_called()
                turn, = self.app.messages(ref["chat"])
                self.assertEqual(turn["status"], "failed")
                self.assertEqual(turn["answer"], "partial only")
                self.assertEqual(self.app.store.local_usage()["total"]["runs"], 0)

    def test_activity_identifies_actual_sampling_including_source_labels(self):
        for n, sampled in [(585, True), (25, False)]:
            # The question and 585 lines total 2,942 chars. With the headings
            # they exceed 3,000, even though the bare inputs would fit.
            with self.subTest(n=n), patch.object(providers, "chat", return_value="reply") as chat:
                source = self.app.store.upload("a.txt", "line\n" * n)
                ref = self.app.submit({"prompt": "extract all lines", "files": [source]})
                payload = chat.call_args.args[1][-1]["content"]
                self.assertEqual(payload.count("line\n") < n, sampled)
                turn, = self.app.messages(ref["chat"])
                self.assertEqual(any(e["action"] == "tool" and "passage" in e["label"]
                                     for e in turn["events"]), sampled)


class TransportEdgeTests(unittest.TestCase):
    def test_paused_claude_responses_are_incomplete_in_both_modes(self):
        for reason in ("pause_turn", "model_context_window_exceeded", "tool_use"):
            with self.subTest(reason=reason):
                delta = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}}
                ending = {"type": "message_delta", "delta": {"stop_reason": reason}}
                raw = "".join("data: " + json.dumps(event) + "\n\n" for event in
                              (delta, ending, {"type": "message_stop"}))
                with self.assertRaises(providers.ProviderError):
                    list(providers._chunks("anthropic", io.BytesIO(raw.encode()), True, threading.Event()))
                with self.assertRaises(providers.ProviderError):
                    list(providers._final("anthropic", {"content": [{"type": "text", "text": "Hi"}],
                                                        "stop_reason": reason}))

    def test_explicitly_incomplete_openai_terminal_metadata_is_respected(self):
        events = [{"type": "response.output_text.delta", "delta": "Hi"},
                  {"type": "response.completed", "response": {"status": "incomplete"}}]
        raw = "".join("data: " + json.dumps(event) + "\n\n" for event in events)
        with self.assertRaises(providers.ProviderError):
            list(providers._chunks("openai", io.BytesIO(raw.encode()), True, threading.Event()))
