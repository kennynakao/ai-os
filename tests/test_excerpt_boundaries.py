"""Boundary cases for File search and local document retrieval."""
import unittest

from system.harnesses import prepare
from system.router import excerpts


class ExcerptWindows(unittest.TestCase):
    def test_file_search_spanning_split(self):
        source = "first\n" + " " * 447 + "quartz 937"
        self.assertIn("L2  quartz 937", excerpts("quartz", source, 1150, matches_only=True))

    def test_research_clips_around_the_match(self):
        doc = {"name": "one", "content": "noise " * 64 + "quartz coefficient 15"}
        message, _ = prepare("research", "quartz", [doc], limit=430)
        evidence = message.split("Question\n")[0]
        self.assertLessEqual(len(message), 430)
        self.assertIn("L1  …", evidence)
        self.assertIn("quartz coefficient 15", evidence)

    def test_long_line_preserves_citation_and_hit_at_each_boundary(self):
        for offset in (445, 449, 450, 451, 896, 1798):
            with self.subTest(offset=offset):
                before = ("a " * 900)[:offset].rstrip() + " "
                source = "intro\n" + before + "quartz " + "b " * 750
                result = excerpts("quartz", source, 120, matches_only=True)
                self.assertLessEqual(len(result), 120)
                self.assertTrue(result.startswith("L2  "))
                self.assertIn("quartz", result)
