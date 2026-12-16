"""Exercise actual preparation and storage while replacing the remote transports."""

import tempfile
import unittest
from unittest.mock import patch

from system import providers
from system.engine import Engine
from system.harnesses import prepare
from system.router import LOCAL_LIMIT


class HarnessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sensor = patch("system.compute.hardware", return_value=dict(
            cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
            thermal="nominal", temp_c=None, source="test"))
        sensor.start()
        self.addCleanup(sensor.stop)
        self.inventory = dict(
            online=True, models=[dict(name="local", loaded=True, size=1)], cloud=["openai"]
        )
        for method, result in (("inventory", self.inventory), ("chat", "Completed reply")):
            mock = patch.object(providers, method, return_value=result)
            setattr(self, method, mock.start())
            self.addCleanup(mock.stop)
        self.engine = Engine(tmp.name)
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        self.a = self.engine.store.upload("a.md", "Preface\nThe ruby is red.\n" + "filler\n" * 1900)
        self.b = self.engine.store.upload("b.md", "A ruby is a gemstone.")

    def request(self, mode, files=(), **kwargs):
        return self.engine.submit(
            dict(prompt="Describe the ruby", harness=mode, files=list(files), **kwargs)
        )

    def test_catalog_and_requirements(self):
        self.assertEqual(
            [(h["id"], h["min_files"]) for h in self.engine.state()["harnesses"]],
            [("direct", 0), ("research", 1), ("compare", 2), ("editor", 0), ("brief", 1)],
        )
        for mode, ids in [
            ("research", []),
            ("brief", []),
            ("compare", [self.a, self.a]),
            ("invalid", []),
            ([], []),
        ]:
            with self.assertRaises(ValueError):
                self.request(mode, ids)
        with self.assertRaises(ValueError):
            self.request("editor", [self.b], model="search")
        self.inventory.return_value["models"].clear()
        with self.assertRaises(ValueError):
            self.request("research", [self.b])
        self.chat.assert_not_called()

    def test_research(self):
        self.request("research", [self.a])
        message = self.chat.call_args.args[1][0]["content"]
        self.assertLessEqual(len(message), LOCAL_LIMIT)
        self.assertIn("a.md\nL2  The ruby is red.", message)
        self.assertIn("only the supplied excerpts", message)
        self.assertNotIn("The ruby is red.", str(self.engine.state()["events"]))
        self.assertEqual(self.engine.state()["jobs"][0]["harness"], "research")

    def test_compare(self):
        self.request("compare", [self.a, self.b])
        message = self.chat.call_args.args[1][0]["content"]
        self.assertIn("Compare each source separately", message)
        self.assertIn("a.md\nL2  The ruby is red.", message)
        self.assertIn("b.md\nL1  A ruby is a gemstone.", message)
        self.assertLessEqual(len(message), LOCAL_LIMIT)
        events = self.engine.state()["events"]
        self.assertIn("Compare", [e["label"] for e in events if e["action"] == "harness"])
        self.assertEqual(len([e for e in events if e["action"] == "skill"]), 3)

    def test_brief_labels_lines_reports_gaps_and_keeps_source_text_out_of_activity(self):
        short = self.engine.store.upload("todo.md", "Plan\r\n\r\nBuy milk.\n")
        job = self.request("brief", [self.a, short])
        self.chat.assert_called_once()
        message = self.chat.call_args.args[1][0]["content"]
        self.assertLessEqual(len(message), LOCAL_LIMIT)
        self.assertIn("L1  Preface", message)
        self.assertIn("L1902  filler", message)
        self.assertIn("todo.md\nL1  Plan\nL3  Buy milk.", message)
        self.assertIn("Cite the file and original line", message)
        turn = self.engine.messages(job["chat"])[0]
        self.assertEqual(turn["harness"], "brief")
        self.assertNotIn("Buy milk", str(turn["events"]))
        notes = [e["label"] for e in turn["events"] if e["action"] == "skill"]
        self.assertIn("a.md", notes[0])
        self.assertNotIn("Omitted 0.", notes[0])
        self.assertIn("Included 13 of 13", notes[1])
        self.assertIn("Omitted 0.", notes[1])

    def test_brief_balances_four_single_line_files_including_their_ends(self):
        docs = [
            dict(name=f"{i}.log", content=f"start{i}" + "あ" * 10000 + f"middle{i}" +
                 "い" * 10000 + f"end{i}")
            for i in range(4)
        ]
        for remote, limit in ((False, 3000), (True, 32000)):
            message, notes = prepare("brief", "Priorities?", docs, remote=remote, limit=3000)
            self.assertLessEqual(len(message), limit)
            self.assertGreater(len(message), limit * .9)
            self.assertEqual(len(notes), 4)
            for i in range(4):
                for marker in ("start", "middle", "end"):
                    self.assertIn(f"{marker}{i}", message)
            self.assertTrue(message.endswith("Priorities?"))

    def test_brief_keeps_prompt_intact_or_fails_before_creating_a_job(self):
        with self.assertRaisesRegex(ValueError, "Shorten the prompt"):
            self.engine.store.set_prefs(True, "off", "eco")
            self.engine.submit(dict(prompt="a" * 2800, harness="brief", files=[self.a]))
        self.assertEqual(self.engine.state()["jobs"], [])
        self.chat.assert_not_called()
        source = [dict(name="tiny", content="ok")]
        message, _ = prepare("brief", "Focus", source)
        self.assertEqual(prepare("brief", "Focus", source, limit=len(message))[0], message)
        with self.assertRaisesRegex(ValueError, "Shorten the prompt"):
            prepare("brief", "Focus", source, limit=len(message) - 1)

    def test_editor(self):
        self.request("editor")
        self.assertIn("summary of the edits", self.chat.call_args.args[1][0]["content"])
        self.request("editor", [self.b])
        self.assertIn("Editing instructions", self.chat.call_args.args[1][0]["content"])
        with self.assertRaisesRegex(ValueError, "complete draft"):
            self.request("editor", [self.a])
        self.assertEqual(self.chat.call_count, 2)

    def test_cloud_preview_is_exact_and_omits_prior_turns(self):
        earlier = self.engine.submit({"prompt": "Private turn"})
        self.engine.store.set_prefs(True, "ask")
        for mode in ["research", "compare", "editor", "brief"]:
            self.chat.reset_mock()
            job = self.request(mode, [self.a, self.b], model="openai", chat=earlier["chat"])
            self.chat.assert_not_called()
            self.assertNotIn("review", self.engine.state()["jobs"][0])
            opened = self.engine.change("review", {"id": job["id"]})
            preview = opened["message"]
            self.assertNotIn("Private turn", preview)
            self.assertIn("b.md", preview)
            self.engine.control(job["id"], "approve", opened["digest"])
            self.assertEqual(self.chat.call_args.args[1], [{"role": "user", "content": preview}])


if __name__ == "__main__":
    unittest.main()
