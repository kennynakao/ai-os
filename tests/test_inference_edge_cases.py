"""Exercise evidence boundaries, older Ollama metadata and preflight failures offline."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system import harnesses, providers
from system.engine import Engine


class EvidenceBoundaryTests(unittest.TestCase):
    def test_empty_chunks_cannot_use_up_a_sources_evidence_budget(self):
        files = [dict(name="tests.txt", content=" " * 22500 + "ACCEPTED"),
                 dict(name="hi.txt", content="hello")]
        for key in ("compare", "research", "direct"):
            with self.subTest(key=key):
                if key == "direct":
                    payload = harnesses.direct("?" * 2700, files, limit=3000)
                else:
                    payload, _ = harnesses.prepare(key, "?" * 2500, files, limit=3000)
                self.assertLessEqual(len(payload), 3000)
                self.assertIn("ACCEPTED", payload)
                self.assertIn("hello", payload)

    def test_direct_invalid_budget_rejected_before_saving_or_starting(self):
        with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, AIOS_KEY_DIR=td + "/keys"):
            app = Engine(Path(td) / "workspace")
            try:
                app.inventory = lambda: dict(online=True, cloud=[], models=[
                    dict(name="qwen3:0.6b", loaded=False, size=523000000)])
                app.store.set_prefs(False, "off", "eco")
                fid = app.store.upload("source.txt", "important")
                hardware = dict(cpu_count=4, thermal="nominal", ram_available=7 << 30,
                                ram_total=8 << 30, temp_c=None, source="test")
                with patch("system.compute.hardware", return_value=hardware), \
                        patch.object(app, "_start") as launch, patch.object(providers, "chat") as chat:
                    with self.assertRaises(ValueError):
                        app.submit(dict(prompt="x" * 3240, files=[fid], harness="direct"))
                    launch.assert_not_called()
                    chat.assert_not_called()
                    self.assertFalse(app.active)
                    self.assertEqual(app.store.state()["jobs"], [])
            finally:
                app.workflows.close()


class LegacyCapabilityTests(unittest.TestCase):
    def local_inventory(self, entry, metadata):
        def local(path, body=None, **kwargs):
            if path == "tags":
                return {"models": [entry]}
            if path == "show":
                self.assertEqual(body["model"], entry["name"])
                return metadata
            if path == "ps":
                return {"models": []}
            raise AssertionError(path)

        stub = patch.object(providers, "_local", side_effect=local)
        stub.start()
        self.addCleanup(stub.stop)
        # Keep tests independent of an actual Ollama instance or persistent caches.
        if hasattr(providers, "_CAPS"):
            cache = patch.dict(providers._CAPS, clear=True)
            cache.start()
            self.addCleanup(cache.stop)

    def test_older_show_without_capabilities_preserves_known_embedding_family(self):
        self.local_inventory(dict(name="nomic-embed-text:latest", size=123, digest="legacy-test",
                                  details={"family": "nomic-bert"}), {})
        self.assertEqual(providers.inventory()["models"], [])

    def test_explicit_embedding_capability_without_digest_excluded(self):
        self.local_inventory(dict(name="vectors-only:latest", size=123, capabilities=["embedding"]),
                             {"capabilities": ["embedding"]})
        self.assertEqual(providers.inventory()["models"], [])

    def test_verified_negative_without_digest_is_not_recommended_again(self):
        entry = dict(name="tiny-vectors-v1:latest", size=123, modified_at="2026-01-01")
        self.local_inventory(entry, {"capabilities": ["embedding"]})
        with self.assertRaises(providers.ProviderError):
            providers._check_local(entry["name"])
        self.assertEqual(providers.inventory()["models"], [])

    def test_many_slow_metadata_probes_share_one_inventory_budget(self):
        models = [dict(name=f"model-{n}", digest=f"d{n}") for n in range(20)]
        models[-1]["capabilities"] = ["embedding"]
        clock = [100.0]
        probes = []

        def slow(path, body=None, **kwargs):
            if path == "tags":
                return {"models": models}
            if path == "ps":
                return {}
            self.assertEqual(path, "show")
            probes.append(body["model"])
            clock[0] += kwargs["timeout"]
            raise providers.ProviderError("slow")

        with patch.dict(providers._CAPS, clear=True), patch.object(providers, "_local", side_effect=slow), \
             patch.object(providers.time, "monotonic", side_effect=lambda: clock[0]):
            result = providers.inventory()
        self.assertEqual(probes, ["model-0"])
        self.assertLessEqual(clock[0] - 100, 2)
        self.assertEqual(len(result["models"]), 19)
        self.assertEqual(result["other"][0]["name"], "model-19")
