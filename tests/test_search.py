"""Language, privacy, retrieval and atomic upload checks with disposable data."""

import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from system.store import Store, uid, validate_upload


class SearchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)

    def turn(self, question, answer, chat=None, kind="chat"):
        job = self.store.new_job(chat or uid(), question, "test", kind)
        self.store.update(job, "done", answer=answer)
        return job

    def find(self, query):
        return self.store.search(query)["matches"]

    def test_matches_existing_contents_and_changed_titles_without_writes(self):
        chat = uid()
        self.turn("Opening title", "Welcome", chat)
        job = self.turn("Details?", "Use a copper thermal pad.", chat)
        fid = self.store.upload("case.md", "Mounts\r\nFasteners\rCopper frame\nThermal pad")
        self.store = Store(self.store.home)
        self.assertEqual(self.find("thermal")[0]["line"], 4)
        self.assertEqual(self.find("details"), [
            dict(kind="chat", id=chat, job=job, title="Opening title", field="question",
                 snippet="Details?")
        ])
        self.store.edit_chat(chat, dict(title="Revised"))
        initial = self.store.revision
        file, answer = self.find("  COPPER  ")
        self.assertEqual(file, dict(kind="file", id=fid, job="", title="case.md", field="file",
                                   line=3, snippet="Mounts Fasteners Copper frame Thermal pad"))
        self.assertEqual(answer, dict(kind="chat", id=chat, job=job, title="Revised",
                                      field="answer", snippet="Use a copper thermal pad."))
        self.assertEqual(self.store.revision, initial)
        self.store.delete("file", fid)
        self.assertEqual(self.find("copper"), [answer])
        self.store.delete("chat", chat)
        self.assertEqual(self.find("copper"), [])

    def test_matching_is_literal_unicode_aware_and_bounded(self):
        pattern = "12%_ [x]*' ?"
        text = "ß" * 700 + "\n" + "more " * 300 + pattern + " " + "tail " * 200
        self.store.upload("draft.txt", text)
        result, = self.find(pattern)
        self.assertEqual(result["line"], 2)
        self.assertIn(pattern, result["snippet"])
        self.assertLessEqual(len(result["snippet"]), 180)
        self.assertNotIn("ß", result["snippet"])
        self.assertNotIn("content", result)
        self.assertEqual(self.find("%_?"), [])
        self.assertEqual(self.find("' or 1=1 --"), [])
        self.assertEqual(len(self.find("ss")), 1)
        self.assertIn("ß" * 160, self.find("ß" * 160)[0]["snippet"])
        self.store.upload("調査.md", "東京の大学で研究しています")
        self.assertEqual(self.find("研究")[0]["title"], "調査.md")
        self.store.upload("max.txt", "k" * 1500 + "q" * 160 + "w" * 1500)
        self.assertIn("q" * 160, self.find("q" * 160)[0]["snippet"])

    def test_phrase_first_then_clustered_terms_in_one_field(self):
        best = self.turn("Should I keep a fan for cooling?", "Try fan cooling first.")
        near = self.turn("Check this", "cooling with a fan")
        far = self.turn("fan " + "xyz " * 100 + "cooling", "")
        self.turn("fan", "cooling")
        self.turn("fan cooling", "fan cooling", kind="download")
        result = self.find("fan cooling")
        self.assertEqual([r["job"] for r in result], [best, near, far])
        self.assertEqual([r["field"] for r in result], ["answer", "answer", "question"])

    def test_balanced_recent_rows_and_old_history(self):
        first = self.turn("obscure detail", "a secret")
        turns = [self.turn("board " + str(i), "") for i in range(205)]
        self.assertEqual(self.find("obscure")[0]["job"], first)
        self.assertEqual([r["job"] for r in self.find("board")], turns[:-13:-1])
        files = [self.store.upload("notes.txt", "board " + str(i)) for i in range(20)]
        results = self.find("board")
        self.assertEqual(len(results), 12)
        self.assertEqual([r["id"] for r in results if r["kind"] == "file"], files[:-7:-1])
        self.assertEqual([r["job"] for r in results if r["kind"] == "chat"], turns[:-7:-1])

    def test_only_intentional_text_queries(self):
        self.turn("a", "a")
        for query in ("", " ", "a ", "\n"):
            self.assertEqual(self.find(query), [])
        for query in (None, 5, False, [], {}, "x" * 161, "x\0y"):
            with self.assertRaises(ValueError):
                self.find(query)

    def test_batch_validates_first_and_rolls_back_as_a_unit(self):
        one = dict(name="first.md", content="é")
        two = dict(name="second.md", content="漢")
        self.assertEqual(validate_upload(**one), 2)
        before = self.store.revision
        for invalid in (None, [], {}, [one] * 5, [one, 2], [one, {}],
                        [one, dict(two, name="../bad")], [one, dict(two, content="é" * 125001)]):
            with self.assertRaises(ValueError):
                self.store.upload_many(invalid)
        self.assertEqual(self.store.revision, before)
        with patch("system.store.uid", return_value=uid()), self.assertRaises(sqlite3.IntegrityError):
            self.store.upload_many([one, two])
        self.assertEqual(self.store.revision, before)
        self.assertFalse(self.store.state()["files"])
        batch = [one, two, one, two]
        ids = self.store.upload_many(batch)
        self.assertEqual(len(set(ids)), 4)
        self.assertNotEqual(self.store.revision, before)
        for file_id, original in zip(ids, batch):
            record = self.store.file(file_id)
            self.assertEqual(record["name"], original["name"])
            self.assertEqual(record["content"], original["content"])
            self.assertEqual(record["size"], len(original["content"].encode()))
