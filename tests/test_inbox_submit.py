"""Send file to Inbox: in-memory submissions to enabled file_saved rules."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system import workflows
from system.engine import Engine


class InboxSubmitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        guest = patch.dict(os.environ, AIOS_GUEST="0")
        guest.start()
        self.addCleanup(guest.stop)
        inventory = {"models": [dict(name="tiny:1b", size=100 << 20, loaded=True)],
                     "online": True, "cloud": []}
        hw = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                  thermal="nominal", source="test", temp_c=None)
        for name, value in (("compute.hardware", hw), ("providers.inventory", inventory),
                            ("providers.chat", "Review"), ("desktop_actions.available", False),
                            ("desktop_actions.execute", "Opened.")):
            fake = patch("system.workflows." + name, return_value=value)
            setattr(self, name.split(".")[-1], fake.start())
            self.addCleanup(fake.stop)
        self.engine = Engine(self.home)
        self.w = self.engine.workflows
        self.addCleanup(self.w.close)

    def save(self, index=0, **fields):
        rule = dict(self.w.state()["templates"][index], **fields)
        return self.w.change("save", {"workflow": rule})["workflow"]

    def send(self, name="a.py", content="print('hi')\n"):
        return self.engine.change("workflow/inbox", {"name": name, "content": content})

    def runs(self):
        if self.w.worker:
            self.w.worker.join(3)
        return self.w.state()["runs"]

    def file_names(self):
        with self.engine.store.connect() as db:
            return sorted(r["name"] for r in db.execute("SELECT name FROM files"))

    def test_matching_rule_runs_from_memory_only(self):
        self.save(enabled=True)
        result = self.send()
        self.assertEqual(result["matched"], 1)
        self.assertRegex(result["submission"], "^[0-9a-f]{32}$")
        self.assertIn("1 matching workflow", result["message"])
        row, = self.runs()
        self.assertEqual(row["id"], result["runs"][0])
        self.assertEqual((row["status"], row["source"]), ("done", "a.py"), row)
        self.assertIn("print('hi')", self.chat.call_args.args[1][0]["content"])
        # Nothing is written to the Inbox and the source never enters Data map.
        self.assertEqual(os.listdir(self.w.folder), [])
        self.assertNotIn("a.py", self.file_names())
        self.assertIn("review.md", self.file_names())

    def test_each_submission_is_a_separate_event(self):
        self.save(enabled=True)
        first, second = self.send(), self.send()
        self.assertNotEqual(first["submission"], second["submission"])
        self.assertEqual(len(self.runs()), 2)

    def test_not_enough_room_for_all_matching_rules_runs_none(self):
        self.save(enabled=True)
        self.save(enabled=True, name="Second")
        with patch.object(workflows, "MAX_LIVE", 1), self.assertRaisesRegex(ValueError, "Nothing ran"):
            self.send()
        self.assertEqual(self.runs(), [])
        self.chat.assert_not_called()

    def test_no_match_runs_nothing(self):
        self.save(enabled=False)
        self.save(enabled=True, match="*.md")
        self.save(1, enabled=True)  # file_imported must not fire
        result = self.send()
        self.assertEqual((result["matched"], result["runs"], result["submission"]), (0, [], None))
        self.assertIn("Nothing ran", result["message"])
        self.assertEqual(self.runs(), [])
        self.chat.assert_not_called()

    def test_only_file_saved_rules_fire(self):
        self.save(enabled=True)
        self.save(1, enabled=True)
        self.assertEqual(self.send()["matched"], 1)
        row, = self.runs()
        self.assertEqual(row["name"], "Review on save")

    def test_invalid_submissions_rejected(self):
        self.save(enabled=True)
        for name, content in [("a.py", ""), ("a.py", "   "), ("a.py", "x\0y"), ("a.py", "\ud800"),
                              ("a.py", "x" * 250001), ("a.py", "é" * 125001), ("../a.py", "x"),
                              ("dir/a.py", "x"), (".hidden.py", "x"), ("", "x"), (" a.py", "x"),
                              ("a" * 126 + ".py", "x"), ("a\n.py", "x"), (None, "x"), ("a.py", b"x")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.send(name, content)
        self.assertEqual(self.runs(), [])

    def test_desktop_steps_are_never_auto_approved(self):
        self.available.return_value = True
        self.save(4, enabled=True, trigger="file_saved", match="*.txt")
        self.assertEqual(self.send("a.txt", "x")["matched"], 1)
        row, = self.runs()
        self.assertEqual(row["status"], "approval", row)
        self.assertTrue(row.get("token"))
        self.execute.assert_not_called()

    def test_client_offers_button(self):
        js = (Path(__file__).resolve().parent.parent / "web" / "workflows.js").read_text()
        self.assertIn("Send file to Inbox", js)
        self.assertIn("'workflow/inbox'", js)
        self.assertIn("fatal:true", js)


if __name__ == "__main__":
    unittest.main()
