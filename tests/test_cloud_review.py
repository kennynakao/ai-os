"""Cloud review is loaded on demand, bound to one preview and absent from ordinary sync."""

import json
import tempfile
import unittest
from unittest.mock import patch

from system import providers
from system.engine import Engine, prefs_revision
from system.store import uid


class CloudReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = Engine(tmp.name)
        self.addCleanup(self.engine.workflows.close)
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        self.engine.inventory = lambda force=False: dict(online=True, models=[], cloud=["openai"])
        sensors = patch("system.compute.hardware", return_value=dict(
            ram_total=16 << 30, ram_available=8 << 30, cpu_count=8,
            thermal="nominal", temp_c=None, source="test"))
        sensors.start()
        self.addCleanup(sensors.stop)
        provider = patch("system.providers.chat", return_value="Reply")
        self.chat = provider.start()
        self.addCleanup(provider.stop)
        self.change = self.engine.change
        self.change("settings", {"cloud": "ask"})

    def pending(self, prompt="Send exactly this", files=()):
        return self.change("submit", dict(prompt=prompt, model="openai", files=list(files)))

    def newer(self, count):
        store = self.engine.store
        with store.batch():
            for _ in range(count):
                store.update(store.new_job(uid(), "Newer local work", "test"), "done")

    def test_review_survives_any_number_of_newer_jobs(self):
        for count in (0, 199, 200, 201):
            with self.subTest(newer=count):
                ref = self.pending("Exact bytes é\n<b>")
                self.newer(count)
                state = self.engine.state()
                self.assertIn(ref["id"], [r["id"] for r in state["reviews"]])
                listed = [j["id"] for j in state["jobs"]]
                self.assertEqual(ref["id"] in listed, count < 200)
                for summary in state["reviews"]:
                    self.assertEqual(set(summary), {"id", "chat", "model", "title"})
                self.assertFalse(any("review" in j for j in state["jobs"]))
                opened = self.change("review", {"id": ref["id"]})
                self.assertEqual(opened["message"], "Exact bytes é\n<b>")
                self.assertEqual(opened["model"], "openai")
                self.assertEqual(opened["provider_model"], providers.cloud_model("openai"))
                self.chat.reset_mock()
                self.change("approve", {"id": ref["id"], "digest": opened["digest"]})
                self.assertEqual(self.chat.call_args.args[:2],
                                 ("openai", [{"role": "user", "content": opened["message"]}]))
                self.assertEqual(self.engine.state()["reviews"], [])

    def test_approval_is_one_use_and_bound_to_the_latest_preview(self):
        ref = self.pending()
        for body in ({"id": ref["id"]}, {"id": ref["id"], "digest": "0" * 64},
                     {"id": ref["id"], "digest": None}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.change("approve", body)
        first = self.change("review", ref)
        second = self.change("review", ref)
        self.assertNotEqual(first["digest"], second["digest"])
        with self.assertRaises(ValueError):
            self.change("approve", {"id": ref["id"], "digest": first["digest"]})
        # A rejected attempt consumes the consent; the newer preview must be reopened.
        with self.assertRaises(ValueError):
            self.change("approve", {"id": ref["id"], "digest": second["digest"]})
        # A changed request or provider model invalidates prior consent.
        opened = self.change("review", ref)
        self.engine.active[ref["id"]]["payload"] = "Something else"
        with self.assertRaises(ValueError):
            self.change("approve", {"id": ref["id"], "digest": opened["digest"]})
        self.engine.active[ref["id"]]["payload"] = "Send exactly this"
        opened = self.change("review", ref)
        with patch.object(providers, "cloud_model", return_value="different-model"):
            with self.assertRaises(ValueError):
                self.change("approve", {"id": ref["id"], "digest": opened["digest"]})
        self.chat.assert_not_called()
        self.assertEqual(self.engine.state()["reviews"][0]["id"], ref["id"])
        opened = self.change("review", ref)
        self.change("approve", {"id": ref["id"], "digest": opened["digest"]})
        self.chat.assert_called_once()
        with self.assertRaises(ValueError):
            self.change("approve", {"id": ref["id"], "digest": opened["digest"]})
        with self.assertRaises(ValueError):
            self.change("review", ref)
        self.chat.assert_called_once()

    def test_review_fails_closed_when_cloud_is_off_or_request_ended(self):
        ref = self.pending()
        opened = self.change("review", ref)
        self.change("settings", {"cloud": "off"})
        for action, body in (("review", ref), ("approve", dict(ref, digest=opened["digest"]))):
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.change(action, body)
        for bad in (None, "invalid", uid()):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.change("review", {"id": bad})
        self.chat.assert_not_called()

    def test_unrelated_sync_never_contains_review_bodies(self):
        marker = "attached-private-marker"
        files = [self.change("upload", dict(name=f"{i}.txt", content=marker + "x" * 249000))["id"]
                 for i in range(4)]
        ref = self.pending("Summarize", files)
        other = uid()
        for body in ({"chat": other}, {"chat": ""}, {"chat": ref["chat"]}):
            with self.subTest(body=body):
                text = json.dumps(self.change("sync", body))
                self.assertNotIn(marker, text)
                self.assertLess(len(text), 100000)
        self.assertIn(marker, self.change("review", ref)["message"])


class SettingsPatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.engine = Engine(tmp.name)
        self.addCleanup(self.engine.workflows.close)
        self.engine.inventory = lambda force=False: dict(online=True, models=[], cloud=["openai"])
        sensors = patch("system.compute.hardware", return_value=dict(
            ram_total=16 << 30, ram_available=8 << 30, cpu_count=8,
            thermal="nominal", temp_c=None, source="test"))
        sensors.start()
        self.addCleanup(sensors.stop)

    def test_stale_tab_toggling_streaming_keeps_local_only(self):
        change = self.engine.change
        change("settings", {"cloud": "ask", "stream": True})
        stale = self.engine.state()["prefs_revision"]
        receipt = change("settings", {"cloud": "off", "revision": stale})
        self.assertTrue(receipt["cloud_changed"])
        self.assertEqual(receipt["prefs"], {"cloud": "off", "stream": True})
        # Device B still shows the older screen: its revision is rejected.
        with self.assertRaisesRegex(ValueError, "another window"):
            change("settings", {"stream": False, "revision": stale})
        self.assertEqual(self.engine.store.prefs(), {"cloud": "off", "stream": True})
        # Even a patch without a revision only touches the field it names.
        result = change("settings", {"stream": False})
        self.assertFalse(result["cloud_changed"])
        self.assertEqual(self.engine.store.prefs(), {"cloud": "off", "stream": False})
        self.assertEqual(result["revision"], prefs_revision(result["prefs"]))
        self.assertEqual(self.engine.state()["prefs_revision"], result["revision"])
        change("settings", {"compute": "eco", "revision": result["revision"]})
        self.assertEqual(self.engine.store.prefs(),
                         {"cloud": "off", "stream": False, "compute": "eco"})

    def test_invalid_patches_write_nothing(self):
        change = self.engine.change
        before = self.engine.store.prefs()
        for body in ({}, {"revision": "x"}, {"cloud": "always"}, {"stream": "yes"},
                     {"compute": "fast"}, {"other": 1}, {"stream": True, "extra": 1},
                     {"stream": False, "revision": 5}, {"stream": False, "revision": "0" * 32}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                change("settings", body)
        self.assertEqual(self.engine.store.prefs(), before)


if __name__ == "__main__":
    unittest.main()
