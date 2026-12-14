"""Contract tests for the model transports. No model, credentials or network required."""

import io
import json
import os
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from system import providers as p


def wire(obj):
    return io.BytesIO(json.dumps(obj).encode())


def ndjson(*items):
    return io.BytesIO(b"".join(json.dumps(item).encode() + b"\n" for item in items))


def sse(*events):
    return io.BytesIO(
        b"".join(b"event: event\ndata: " + json.dumps(item).encode() + b"\n\n" for item in events)
    )


MODEL = "qwen2.5:0.5b"
PLAN = {
    "options": {"num_ctx": 2048, "num_batch": 64, "num_thread": 3, "num_predict": 128},
    "keep_alive": "2m",
    "economy": True,
}


def tags():
    return wire(
        {
            "models": [
                {"name": MODEL, "size": 134},
                {"name": "big:cloud"},
                {"name": "big:7b-cloud"},
                {"name": "alias", "remote_model": "other"},
            ]
        }
    )


class ProviderTests(unittest.TestCase):
    def setUp(self):
        mock = patch.object(p._http, "open")
        self.http = mock.start()
        self.addCleanup(mock.stop)
        env = patch.dict(
            os.environ, {"OPENAI_API_KEY": "secret", "ANTHROPIC_API_KEY": "secret"}, clear=True
        )
        env.start()
        self.addCleanup(env.stop)
        self.cancel = threading.Event()
        self.parts = []
        self.events = []
        self.messages = [{"role": "user", "content": "Hello", "private_note": "omit"}]

    def chat(self, model=MODEL, stream=True, **kwargs):
        return p.chat(model, self.messages, stream, self.parts.append, self.cancel, **kwargs)

    def report(self, action, label):
        self.events.append((action, label))

    @property
    def body(self):
        return json.loads(self.http.call_args.args[0].data)

    def test_inventory_no_external_calls(self):
        self.http.side_effect = [tags(), wire({"models": [{"name": MODEL}]})]
        self.assertEqual(
            p.inventory(),
            {
                "cloud": ["openai", "anthropic"],
                "online": True,
                "models": [{"name": MODEL, "size": 134, "loaded": True}],
            },
        )
        self.assertTrue(
            all(
                call.args[0].full_url.startswith("http://127.0.0.1:11434/")
                for call in self.http.call_args_list
            )
        )

    def test_unavailable_ollama(self):
        self.http.side_effect = OSError()
        self.assertEqual(
            p.inventory(), {"online": False, "models": [], "cloud": ["openai", "anthropic"]}
        )

    def test_model_details_and_resident_size(self):
        details = {"family": "qwen2", "parameter_size": "0.5B", "quantization_level": "Q4_K_M"}
        self.http.side_effect = [
            wire({"models": [{"name": MODEL, "size": 134, "details": details}]}),
            wire({"models": [{"name": MODEL, "size": 300, "size_vram": 100}]}),
        ]
        self.assertEqual(p.inventory()["models"], [{
            "name": MODEL, "size": 134, "loaded": True, "resident": 300,
            "family": "qwen2", "params": "0.5B", "quant": "Q4_K_M",
        }])

    def test_reject_remote_alias_before_sending_prompt(self):
        self.http.side_effect = [tags(), wire({"remote_host": "https://ollama.com"})]
        with self.assertRaisesRegex(p.ProviderError, "Remote"):
            self.chat()
        self.assertEqual(self.body, {"model": MODEL})
        self.assertEqual(self.http.call_count, 2)

    def test_reject_cloud_tags_and_untrusted_registries(self):
        for model in [
            "qwen3:cloud",
            "qwen:7b-cloud",
            "example.org/a",
            "a:b/c",
            "../a",
            "https://x/a",
        ]:
            with self.subTest(model=model):
                with self.assertRaises(p.ProviderError):
                    self.chat(model)
                with self.assertRaises(p.ProviderError):
                    p.pull(model, self.parts.append, self.cancel)
        self.http.assert_not_called()

    def test_local_stream(self):
        self.http.side_effect = [
            tags(),
            wire({"capabilities": ["completion"]}),
            ndjson(
                {"message": {"thinking": "private"}},
                {"message": {"content": "Hel"}},
                {"message": {"content": "lo"}, "done": True},
            ),
        ]
        self.assertEqual(self.chat(), "Hello")
        self.assertEqual(self.parts, ["Hel", "lo"])
        self.assertEqual(
            self.body,
            {
                "stream": True,
                "model": MODEL,
                "options": {"num_ctx": 4096},
                "messages": [{"role": "user", "content": "Hello"}],
            },
        )

    def test_local_stream_off(self):
        self.http.side_effect = [
            tags(),
            wire({}),
            wire({"message": {"content": "Hi"}, "done": True}),
        ]
        self.assertEqual(self.chat(stream=False), "Hi")
        self.assertFalse(self.body["stream"])
        self.assertEqual(self.parts, [])

    def test_local_plan_and_observed_metrics(self):
        model = "qwen3:30b"
        info = {
            "general.architecture": "qwen3moe",
            "qwen3moe.expert_count": 128,
            "qwen3moe.expert_used_count": 8,
            "qwen3moe.expert_shared_count": 2,
        }
        self.http.side_effect = [
            wire({"models": [{"name": model}]}),
            wire({"model_info": info, "capabilities": ["completion", "thinking"]}),
            ndjson({"message": {"content": "Hi"}}, {
                "done": True, "eval_count": 30, "eval_duration": 2_000_000_000,
                "total_duration": 4_500_000_000, "load_duration": 250_000_000, "prompt_eval_count": 24,
            }),
        ]
        self.assertEqual(self.chat(model, plan=PLAN, report=self.report), "Hi")
        self.assertEqual(self.body["options"], PLAN["options"])
        self.assertEqual(self.body["keep_alive"], PLAN["keep_alive"])
        self.assertIs(self.body["truncate"], False)
        self.assertIs(self.body["think"], False)
        self.assertEqual(self.events, [
            ("experts", "8 of 128 routed experts per token · 2 shared"),
            ("metrics", "30 generated tokens · 15.0 tokens/s · 4.50s total · 0.25s load · 24 prompt tokens"),
        ])

    def test_thinking_unchanged_and_incomplete_metadata_ignored(self):
        for model, economy in [
            ("qwen3.6:35b", True), ("qwen3:30b-thinking", True), ("qwen3:8b", False), (MODEL, True)
        ]:
            with self.subTest(model=model):
                self.http.side_effect = [
                    wire({"models": [{"name": model}]}),
                    wire({"model_info": {"moe.expert_count": 8}}),
                    wire({"done": True, "message": {"content": "Hi"}, "eval_duration": 0}),
                ]
                self.chat(model, False, plan={**PLAN, "economy": economy}, report=self.report)
                self.assertNotIn("think", self.body)
                self.assertEqual(self.events, [])

    def test_output_limit_keeps_partial_text(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                response = {"done": True, "eval_count": 128, "message": {"content": "Partial"}}
                if stream:
                    response["done_reason"] = "length"
                self.http.side_effect = [tags(), wire({}), wire(response)]
                text = self.chat(stream=stream, plan=PLAN, report=self.report)
                self.assertTrue(text.startswith("Partial"))
                self.assertIn("128-token output limit", text)
                self.assertEqual(self.events[-1][0], "limit")
                self.assertIn(self.events[-1][1], text)
                self.assertEqual("".join(self.parts), text if stream else "")

    def test_local_plan_never_sent_to_cloud_or_aliases(self):
        self.http.side_effect = [
            tags(), wire({"remote_model": "cloud"}),
            wire({"content": [{"type": "text", "text": "Hi"}]}),
        ]
        with self.assertRaisesRegex(p.ProviderError, "Remote"):
            self.chat(plan=PLAN, report=self.report)
        self.assertEqual(self.body, {"model": MODEL})
        self.chat("anthropic", False, plan=PLAN, report=self.report)
        self.assertFalse(set(self.body) & {"options", "think", "keep_alive", "truncate"})
        self.assertEqual(self.events, [])

    def test_pull_and_failure(self):
        self.http.side_effect = [
            ndjson({"status": "pulling", "completed": 3, "total": 10}, {"status": "success"}),
            ndjson({"status": "pulling"}),
            ndjson({"error": "secret"}),
        ]
        p.pull(MODEL, self.parts.append, self.cancel)
        self.assertEqual(self.parts[0], {"status": "pulling", "completed": 3, "total": 10})
        self.assertEqual(self.parts[1]["status"], "success")
        for _ in range(2):
            with self.assertRaises(p.ProviderError) as info:
                p.pull(MODEL, self.parts.append, self.cancel)
            self.assertNotIn("secret", str(info.exception))

    def test_nonstream_openai(self):
        os.environ["AIOS_OPENAI_MODEL"] = "custom"
        self.http.return_value = wire(
            {
                "status": "completed",
                "output": [
                    {"type": "reasoning"},
                    {"type": "message", "content": [{"type": "output_text", "text": "OK"}]},
                ],
            }
        )
        self.assertEqual(self.chat("openai", False), "OK")
        self.assertEqual(self.parts, [])
        self.assertEqual(self.body["model"], "custom")
        self.assertFalse(self.body["store"])
        self.assertFalse(self.body["stream"])
        self.assertEqual(self.body["input"], [{"role": "user", "content": "Hello"}])
        self.assertEqual(
            self.http.call_args.args[0].full_url, "https://api.openai.com/v1/responses"
        )

    def test_nonstream_anthropic(self):
        self.http.return_value = wire(
            {"content": [{"type": "thinking"}, {"type": "text", "text": "Hi!"}]}
        )
        self.assertEqual(self.chat("anthropic", False), "Hi!")
        self.assertEqual(self.parts, [])
        self.assertFalse(self.body["stream"])
        self.assertEqual(
            self.http.call_args.args[0].full_url, "https://api.anthropic.com/v1/messages"
        )

    def test_cloud_streams(self):
        self.http.side_effect = [
            sse(
                {"type": "response.output_text.delta", "delta": "A"}, {"type": "response.completed"}
            ),
            sse(
                {
                    "type": "content_block_delta",
                    "delta": {"type": "thinking_delta", "thinking": "omit"},
                },
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "B"}},
                {"type": "message_stop"},
            ),
        ]
        self.assertEqual(self.chat("openai"), "A")
        self.assertEqual(self.chat("anthropic"), "B")
        self.assertEqual(self.parts, ["A", "B"])

    def test_early_eof_and_http_error_are_not_retried(self):
        self.http.side_effect = [
            sse({"type": "response.output_text.delta", "delta": "partial"}),
            HTTPError("https://invalid", 401, "secret", {}, io.BytesIO(b"secret")),
        ]
        for _ in range(2):
            with self.assertRaises(p.ProviderError) as info:
                self.chat("openai")
            self.assertNotIn("secret", str(info.exception))
        self.assertEqual(self.http.call_count, 2)

    def test_cancel_between_tokens(self):
        self.http.return_value = sse(
            {"type": "response.output_text.delta", "delta": "x"},
            {"type": "response.output_text.delta", "delta": "y"},
            {"type": "response.completed"},
        )

        def stop(text):
            self.parts.append(text)
            self.cancel.set()

        with self.assertRaises(InterruptedError):
            p.chat("openai", self.messages, True, stop, self.cancel)
        self.assertEqual(self.parts, ["x"])
        with self.assertRaises(InterruptedError):
            self.chat("openai")
        self.assertEqual(self.http.call_count, 1)

    def test_missing_api_key_and_bad_role(self):
        del os.environ["ANTHROPIC_API_KEY"]
        with self.assertRaises(p.ProviderError):
            self.chat("anthropic")
        self.messages[0]["role"] = "system"
        with self.assertRaises(p.ProviderError):
            self.chat("openai")
        self.http.assert_not_called()


if __name__ == "__main__":
    unittest.main()
