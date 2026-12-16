"""Regressions for review details: file search hits, partial text, upload and search."""

from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from system import providers
from system.engine import Engine
from system.router import excerpts
from system.store import Store, uid

WEB = Path(__file__).resolve().parent.parent / "web"


class ExcerptTests(unittest.TestCase):
    TEXT = "Intro line\nThe sapphire window is clear.\nUnrelated closing words"

    def test_search_mode_keeps_only_matching_lines(self):
        self.assertEqual(excerpts("zzzqqq", self.TEXT, 1150, matches_only=True),
                         "No matching lines.")
        self.assertEqual(excerpts("sapphire", self.TEXT, 1150, matches_only=True),
                         "L2  The sapphire window is clear.")

    def test_model_context_still_pads_with_other_lines(self):
        padded = excerpts("sapphire", self.TEXT, 1150)
        self.assertTrue(padded.startswith("L2  The sapphire"))
        self.assertIn("L1  Intro line", padded)
        self.assertIn("L1  Intro line", excerpts("zzzqqq", self.TEXT, 1150))


class EngineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sensor = patch("system.compute.hardware", return_value=dict(
            cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
            thermal="nominal", temp_c=None, source="test"))
        sensor.start()
        self.addCleanup(sensor.stop)
        self.inventory = dict(online=True, models=[], cloud=[])
        for method, result in (("inventory", self.inventory), ("chat", "Completed reply")):
            mock = patch.object(providers, method, return_value=result)
            setattr(self, method, mock.start())
            self.addCleanup(mock.stop)
        self.engine = Engine(tmp.name)
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        hook = patch.object(self.engine.workflows, "completed")
        self.completed = hook.start()
        self.addCleanup(hook.stop)

    def turn(self, ref):
        return next(r for r in self.engine.messages(ref["chat"]) if r["id"] == ref["id"])

    def test_file_search_reports_no_match_and_omits_unrelated_lines(self):
        fid = self.engine.store.upload("lab.txt", "Overview\nThe sapphire window.\nClosing")
        miss = self.turn(self.engine.submit(dict(prompt="zzzqqq", files=[fid], model="search")))
        self.assertEqual(miss["status"], "done")
        self.assertIn("lab.txt\nNo matching lines.", miss["answer"])
        self.assertNotIn("Overview", miss["answer"])
        hit = self.turn(self.engine.submit(dict(prompt="sapphire", files=[fid], model="search")))
        self.assertIn("L2  The sapphire window.", hit["answer"])
        self.assertNotIn("Overview", hit["answer"])
        self.assertNotIn("Closing", hit["answer"])
        self.chat.assert_not_called()

    def use_local(self, behaviour):
        self.inventory.return_value["models"] = [dict(name="local:1b", loaded=True, size=1)]
        self.chat.side_effect = behaviour

    def check_partial(self, ref, status, reason):
        row = self.turn(ref)
        self.assertEqual(row["status"], status)
        self.assertEqual(row["answer"], "Half an answer")
        self.assertEqual(row["reason"], reason)
        self.assertEqual(self.engine.store.history(ref["chat"]), [])
        self.assertNotIn(ref["id"], self.engine.active)
        self.completed.assert_not_called()

    def test_stop_keeps_streamed_text_out_of_history_and_workflows(self):
        def stopped(model, messages, stream, emit, cancel, **kwargs):
            emit("Half an answer")
            cancel.set()
            emit(" more")
            return "never saved"

        self.use_local(stopped)
        ref = self.engine.submit(dict(prompt="Long question"))
        self.check_partial(ref, "stopped", "Stopped by user.")

    def test_failure_keeps_streamed_text_with_reason(self):
        def dropped(model, messages, stream, emit, cancel, **kwargs):
            emit("Half an answer")
            raise providers.ProviderError("Connection dropped.")

        self.use_local(dropped)
        ref = self.engine.submit(dict(prompt="Long question"))
        self.check_partial(ref, "failed", "Connection dropped.")

    def test_failure_without_text_leaves_answer_empty(self):
        def dropped(model, messages, stream, emit, cancel, **kwargs):
            raise providers.ProviderError("Connection dropped.")

        self.use_local(dropped)
        ref = self.engine.submit(dict(prompt="Question"))
        row = self.turn(ref)
        self.assertEqual((row["status"], row["answer"] or ""), ("failed", ""))


class WorkspaceSearchTests(unittest.TestCase):
    def test_repeated_word_matches_single_term(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = Store(folder.name)
        store.upload("notes.md", "Some data here")
        job = store.new_job(uid(), "Question", "test")
        store.update(job, "done", answer="More data")
        found = store.search("data data")["matches"]
        self.assertEqual(sorted(m["kind"] for m in found), ["chat", "file"])
        self.assertEqual(store.search("data  nope")["matches"], [])


class WebSourceTests(unittest.TestCase):
    def test_upload_rejects_nul_not_backslash_zero(self):
        source = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("includes('\\\\0')", source)
        self.assertIn("includes('\\0')", source)

    def test_partial_rendering(self):
        source = (WEB / "workspace.js").read_text(encoding="utf-8")
        # The waiting placeholder must interpolate its id so streaming can patch it.
        self.assertNotIn("'<div class=\"waiting\" id=\"response-${", source)
        self.assertRegex(source, r'`<div class="waiting" id="response-\$\{e\(turn\.id\)\}"')
        block = re.search(r"\['stopped', 'failed'\]\.includes\(turn\.status\)[^:]*", source)
        self.assertIsNotNone(block)
        self.assertIn("Incomplete response.", block.group(0))
        self.assertIn("turn.reason", block.group(0))


if __name__ == "__main__":
    unittest.main()
