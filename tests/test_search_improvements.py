"""Casefolded literal hits and explicitly marked term-only fallbacks."""
import sqlite3
import unittest

from system.router import excerpts
from system.search import find_matches


class SearchImprovements(unittest.TestCase):
    def test_literal_matches_preserve_original_text(self):
        for query, text in [
            ("金曜日", "検証は金曜日の午後です。"),
            ("星期五", "交付时间是星期五。"),
            ("🔵", "Blue 🔵 selected."),
            ("150", "Peak is 150GB/s."),
            ("the", "Label The."),
            ("water", "waterfront"),
            ("GARTENSTRASSE", "Gartenstraße"),
            ("v2.3", "v2.3 release"),
        ]:
            with self.subTest(query=query):
                self.assertEqual(excerpts(query, "Intro\r\n" + text, 1150, True), "L2  " + text)

    def test_literal_beats_scattered_terms_and_survives_chunk_boundaries(self):
        text = "Battery 24 Wh.\nMemory 32 GB.\n" + "ß" * 448 + "24 GB" + "x" * 500
        hit = excerpts("24 GB", text, 80, True)
        self.assertLessEqual(len(hit), 80)
        self.assertTrue(hit.startswith("L3  …"))
        self.assertIn("24 GB", hit)
        self.assertNotIn("Battery", hit)

    def test_partial_label_and_ranking_do_not_change_model_context(self):
        text = "Battery 24 Wh.\nMemory 32 GB.\nStorage 512 GB."
        result = excerpts("24 GB", text, 1150, True)
        self.assertEqual(result.splitlines(), [
            "Partial match · L1  Battery 24 Wh.",
            "Partial match · L2  Memory 32 GB.",
            "Partial match · L3  Storage 512 GB.",
        ])
        query = "What is the memory in GB?"
        self.assertTrue(excerpts(query, text, 1150, True).startswith("Partial match · L2  "))
        self.assertTrue(excerpts(query, text, 1150).startswith("L2  Memory 32 GB."))
        self.assertEqual(excerpts("Quartz", text, 1150, True), "No matching lines.")

    def test_workspace_preserves_literal_shape_and_marks_scattered_terms(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE files(id, name, content, created);
            CREATE TABLE jobs(chat, id, question, answer, created, kind);
            CREATE TABLE chat_prefs(chat, title);
            INSERT INTO files VALUES ('a', 'first.txt', '24 GB', 1);
            INSERT INTO files VALUES ('b', 'second.txt', 'Battery 24 Wh.
Memory 32 GB.', 2);
            INSERT INTO jobs VALUES ('c','j','Disk size','GB limit is 24',3,'chat');
        """)
        first, chat, file = find_matches(db, "24 GB")
        self.assertEqual(first["id"], "a")
        self.assertNotIn("partial", first)
        self.assertTrue(chat["partial"])
        self.assertEqual(chat["field"], "answer")
        self.assertTrue(file["partial"])
        self.assertEqual(file["line"], 1)
        self.assertTrue(all(m["partial"] for m in find_matches(db, "GB GB")))
