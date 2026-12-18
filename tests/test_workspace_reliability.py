"""Synthetic document retrieval, private workspace and import regressions."""

import http.client
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system import harnesses, providers, skills, vault
from system.engine import Engine
from system.router import excerpts
from system.store import validate_upload


class SkillDownloads(unittest.TestCase):
    @staticmethod
    def response(data, declared_size):
        class Socket:
            def makefile(self, *args):
                header = f"HTTP/1.1 200 OK\r\nContent-Length: {declared_size}\r\n\r\n"
                return io.BytesIO(header.encode() + data)

        response = http.client.HTTPResponse(Socket())
        response.begin()
        return response

    @patch("system.skills.http.client.HTTPSConnection")
    def test_bounded_read_rejects_truncated_utf8_even_if_preview_looks_valid(self, connection):
        body = b"# Summary\nKeep the source order."
        client = connection.return_value
        client.getresponse.side_effect = [
            self.response(body, len(body) + 50),
            self.response(body, len(body)),
        ]
        link = "github.com/team/repo/blob/main/SKILL.md"
        with self.assertRaisesRegex(ValueError, "incomplete"):
            skills.github(link)
        self.assertEqual(skills.github(link)["content"], body.decode())
        self.assertEqual(client.close.call_count, 2)


class WorkspaceReliability(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, dict(HOME=home.name, AIOS_KEY_DIR=home.name + "/keys",
                                          AIOS_OFFLINE="1", AIOS_GUEST="0"), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.engine = Engine(Path(home.name) / "workspace")
        self.addCleanup(self.engine.workflows.close)
        self.engine.inventory = lambda: dict(
            online=True, cloud=[], models=[dict(name="local", loaded=True, size=1)])
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        self.engine.store.set_prefs(True, "off", "eco")
        hardware = patch("system.compute.hardware", return_value=dict(
            cpu_count=8, ram_total=16 << 30, ram_available=8 << 30, thermal="nominal",
            temp_c=None, source="test"))
        hardware.start()
        self.addCleanup(hardware.stop)

    def install(self, text):
        preview = self.engine.change("skills/preview", dict(content=text))
        return self.engine.change("skills/install", dict(ticket=preview["ticket"]))["id"]

    def test_explicit_file_search_does_not_depend_on_model_discovery(self):
        fid = self.engine.store.upload("source.txt", "Reference 150GB/s.")
        with patch.object(self.engine, "inventory", side_effect=AssertionError("model probe")):
            body = dict(prompt="150", model="search", files=[fid], request_id="a"*32)
            first = self.engine.submit(body)
            self.assertEqual(self.engine.submit(body), first)
            self.assertIn("150GB/s", self.engine.messages(first["chat"])[0]["answer"])

    @patch.object(providers, "chat", return_value="ok")
    def test_skill_does_not_compete_with_user_query_for_file_evidence(self, chat):
        instruction = "# Concise\nUse plain style."
        key = self.install(instruction)
        fid = self.engine.store.upload("source.txt", "Use guidance for this request.\n"*200 + "Quasar 9182.")
        self.engine.submit(dict(prompt="Quasar", model="local", harness=key, files=[fid]))
        message = chat.call_args.args[1][0]["content"]
        self.assertIn("Quasar 9182.", message)
        self.assertTrue(message.endswith(skills.PREFIX + instruction + skills.REQUEST + "Quasar"))
        self.assertLessEqual(len(message), 3000)

    def test_skill_and_files_share_one_read_snapshot_before_job_publication(self):
        key = self.install("# Short\nBe concise.")
        fid = self.engine.store.upload("source.txt", "Quasar 9182.")
        self.engine._start = lambda job: None
        with patch.object(vault, "_open", wraps=vault._open) as decrypt:
            self.engine.submit(dict(prompt="Quasar", model="local", harness=key, files=[fid]))
            self.assertEqual(decrypt.call_count, 2)

    def test_filenames_reject_direction_controls_and_unpaired_surrogates(self):
        for control in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ud800\udfff":
            with self.subTest(control=repr(control)), self.assertRaisesRegex(ValueError, "simple file name"):
                validate_upload("name" + control + ".txt", "ok")
        self.assertEqual(validate_upload("عربي 👩‍💻.txt", "ok"), 2)

    def test_workspace_and_file_search_agree_on_unicode_line_numbers(self):
        breaks = ("\r\n", "\r", "\n", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
        contents = "".join("ß" + separator for separator in breaks) + "Third"
        self.engine.store.upload("lines.txt", contents)
        result, = self.engine.store.search("Third")["matches"]
        number = len(contents.splitlines())
        self.assertEqual(result["line"], number)
        self.assertEqual(excerpts("Third", contents, 500, True), f"L{number}  Third")

    def test_invalid_filename_does_not_commit_any_part_of_selection(self):
        initial = self.engine.store.revision
        for name in [".", " .. ", " " * 128 + "x", "a\u2028b", "a\x7fb"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.engine.store.upload_many([dict(name="ok.txt", content="ok"),
                                               dict(name=name, content="invalid")])
        self.assertEqual(self.engine.store.revision, initial)
        self.assertEqual(validate_upload("旅 👩‍💻.txt", "ok"), 2)


class DocumentEvidence(unittest.TestCase):
    def test_model_context_finds_literal_hits_outside_the_first_window(self):
        for prompt, text in [("金曜日", "検証は金曜日の午後です。"), ("150", "Capacity 150GB"),
                             ("🔵", "Only 🔵"), ("GARTENSTRASSE", "Gartenstraße")]:
            with self.subTest(prompt=prompt):
                docs = [dict(name="a.txt", content="filler\n"*300 + text)]
                direct = harnesses.direct(prompt, docs, limit=500)
                research, _ = harnesses.prepare("research", prompt, docs, limit=500)
                for outgoing in (direct, research):
                    self.assertIn("L301  " + text, outgoing)
                    self.assertLessEqual(len(outgoing), 500)

    def test_long_literal_hits_rank_before_filler_and_clip_within_budget(self):
        for size in (451, 2450):
            query = "Q" * size
            text = "noise\n" * 2000 + query + " end"
            docs = [dict(name="a.txt", content=text)]
            for message in (harnesses.direct(query, docs, limit=3000),
                            harnesses.prepare("research", query, docs, limit=3000)[0]):
                with self.subTest(size=size, header=message[:15]):
                    evidence, question = message.split("Question\n")
                    self.assertEqual(question, query)
                    self.assertLessEqual(len(message), 3000)
                    self.assertIn("L2001  " + "Q" * min(160, size), evidence)
                    if size == 451:
                        self.assertIn(query, evidence)
                    else:
                        self.assertIn("…", evidence)

    def test_chunk_edges_preserve_literal_text_and_original_line_numbers(self):
        for offset in (448, 449, 450, 898, 899, 900):
            with self.subTest(offset=offset):
                text = "Intro\n" + "上" * offset + "金曜日" + "下" * 1100
                outgoing = harnesses.direct("金曜日", [dict(name="a.txt", content=text)], limit=500)
                evidence, question = outgoing.split("Question\n")
                self.assertIn("金曜日", evidence)
                self.assertIn("L2  ", evidence)
                self.assertEqual(question, "金曜日")
                self.assertLessEqual(len(outgoing), 500)
