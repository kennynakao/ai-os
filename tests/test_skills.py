"""Public skill previews and use in chat, with no GitHub, model, or account access."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

from system import cli_cloud, compute, providers, skills
from system.engine import Engine


TEXT = "---\r\nname: 'Summarize'\r\nallowed-tools: shell\r\n---\r\nprivate-guidance 日本語\r\n"
RAW = "raw.githubusercontent.com"
LINK = "https://github.com/team/tools/blob/main/write/SKILL.md"


def blob(path, mode="100644"):
    return {"type": "blob", "mode": mode, "path": path}


class GitHubTests(unittest.TestCase):
    @patch.object(skills, "download")
    def test_public_link_forms_do_not_forward_query_or_fragment(self, download):
        download.return_value = TEXT
        for link in (LINK, "github.com/team/tools/tree/main/write/",
                     "https://raw.githubusercontent.com/team/tools/refs/heads/main/write/SKILL.md",
                     "raw.githubusercontent.com/team/tools/main/write/SKILL.md"):
            with self.subTest(link=link):
                download.reset_mock()
                result = skills.github(link + "?token=private#anchor")
                download.assert_called_once_with(RAW, "/team/tools/main/write/SKILL.md", skills.MAX_BYTES)
                self.assertEqual(result["source"], "https://" + RAW + "/team/tools/main/write/SKILL.md")
                self.assertEqual(result["content"], TEXT)

    @patch.object(skills, "download")
    def test_reject_invalid_links_before_fetch(self, download):
        for link in (None, [], "", "http://github.com/org/repo", "https://localhost/test/repo",
                     "https://github.com.example.org/a/b", "https://user@github.com/a/b",
                     "https://github.com:8443/a/b", "github.com/org/repo/issues/1",
                     LINK.replace("write", "%2e%2e"), LINK.replace("write", "a%0db"),
                     LINK.replace("SKILL.md", "script.sh"), "github.com/a/b\n", LINK + "a"*2048):
            with self.subTest(link=link), self.assertRaises(ValueError):
                skills.github(link)
        download.assert_not_called()

    @patch.object(skills, "download")
    def test_folder_falls_back_to_scoped_regular_files(self, download):
        tree = [blob("outside/SKILL.md"), blob("docs-other/SKILL.md"), blob("docs/setup.py"),
                blob("docs/link/SKILL.md", "120000"), blob("docs/../SKILL.md"),
                blob("docs/a b/SKILL.md", "100755")]
        download.side_effect = [skills.Missing(), json.dumps({"tree": tree}), TEXT]
        result = skills.github("github.com/team/tools/tree/v2/docs")
        self.assertEqual(result["content"], TEXT)
        self.assertEqual(download.call_args_list, [
            call(RAW, "/team/tools/v2/docs/SKILL.md", skills.MAX_BYTES),
            call("api.github.com", "/repos/team/tools/git/trees/v2?recursive=1", 4_000_000),
            call(RAW, "/team/tools/v2/docs/a%20b/SKILL.md", skills.MAX_BYTES),
        ])

    @patch.object(skills, "download")
    def test_bound_results_and_fail_closed_on_partial_tree(self, download):
        rows = [blob(f"group/{i}/SKILL.md") for i in range(205)]
        download.return_value = json.dumps({"tree": rows})
        result = skills.github("github.com/team/tools.git")
        self.assertEqual((result["total"], len(result["choices"])), (205, 200))
        download.assert_called_once_with("api.github.com", "/repos/team/tools/git/trees/HEAD?recursive=1",
                                         4_000_000)
        for response in ("broken", "[]", "{}", '{"tree":[]}', json.dumps({"tree": rows, "truncated": True})):
            download.return_value = response
            with self.assertRaises(ValueError):
                skills.github("github.com/team/tools")

    @patch("system.skills.http.client.HTTPSConnection")
    def test_download_limits_no_credentials_or_redirects(self, connection):
        client = connection.return_value
        response = client.getresponse.return_value
        for status, data in ((301, b""), (403, b""), (404, b""), (429, b""), (500, b""),
                             (200, b"123456"), (200, b"\xff")):
            connection.reset_mock()
            response.status, response.read.return_value = status, data
            with self.subTest(status=status), self.assertRaises(ValueError):
                skills.download(RAW, "/file", 5)
            connection.assert_called_once_with(RAW, timeout=25)
            client.request.assert_called_once_with("GET", "/file", headers={"User-Agent": "AI-OS-Skill-Preview", "Accept-Encoding": "gzip"})
            client.close.assert_called_once()
            if status == 200:
                response.read.assert_called_once_with(6)
            else:
                response.read.assert_not_called()

    @patch("system.skills.http.client.HTTPSConnection")
    def test_compressed_directory_and_unpacked_limit(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 200
        response.getheader.return_value = "gzip"
        response.read.return_value = gzip.compress(TEXT.encode())
        self.assertEqual(skills.download(RAW, "/file", 200), TEXT)
        for raw in (gzip.compress(b"x" * 5000), b"bad", gzip.compress(b"ok")[:-2]):
            response.read.return_value = raw
            with self.assertRaises(ValueError):
                skills.download(RAW, "/file", 200)

    def test_text_limits_front_matter_and_identity(self):
        result = skills.parse(TEXT)
        self.assertEqual(result["name"], "Summarize")
        self.assertEqual(result["id"], "skill-" + hashlib.sha256(TEXT.encode()).hexdigest())
        self.assertEqual(result["content"], TEXT)
        self.assertEqual(skills.parse("# Title\nBody")["name"], "Title")
        self.assertEqual(len(skills.parse("é"*32768)["content"]), 32768)
        for value in (None, {}, "", "  \n", "é"*32769, "a\0b", "a\u202eb", "---\nname: a\n---",
                      "---\nname: no closing line"):
            with self.subTest(value=repr(value)[:30]), self.assertRaises(ValueError):
                skills.parse(value)


class SkillLifecycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "workspace"
        inventory = dict(online=True, models=[dict(name="local", loaded=True, size=1)],
                         cloud=["openai", "codex-cli"])
        for mock in (patch.dict(os.environ, {"HOME": tmp.name, "AIOS_KEY_DIR": tmp.name + "/keys"}, clear=True),
                     patch.object(providers, "inventory", return_value=inventory),
                     patch.object(compute, "hardware", return_value=dict(cpu_count=8, ram_total=16 << 30,
                                  ram_available=8 << 30, thermal="nominal", temp_c=None, source="test")),
                     patch.object(cli_cloud, "identity", return_value=("synthetic",))):
            mock.start()
            self.addCleanup(mock.stop)
        for module, name, value in ((providers, "chat", "Reply"), (cli_cloud, "generate", "CLI reply"),
                                    (skills, "download", TEXT)):
            mock = patch.object(module, name, return_value=value)
            setattr(self, name, mock.start())
            self.addCleanup(mock.stop)
        self.open_engine()
        self.addCleanup(self.close_engine)

    def open_engine(self):
        engine = self.engine = Engine(self.path)
        engine._start = lambda job: engine._run(job, engine.active[job])

    def close_engine(self):
        self.engine.workflows.close()
        self.engine.shutdown(3)
        self.engine.store.retire()

    def skill(self, operation, **body):
        return self.engine.change("skills/" + operation, body)

    def install(self, text=TEXT):
        preview = self.skill("preview", content=text)
        return self.skill("install", ticket=preview["ticket"])["id"]

    def cards(self):
        return [h for h in self.engine.state()["harnesses"] if h.get("imported")]

    def test_collection_choice_preview_installs_only_snapshot(self):
        tree = [blob("z/SKILL.md"), blob("a/SKILL.md"), blob("a/tool.py")]
        self.download.side_effect = [json.dumps({"tree": tree}), TEXT]
        choices = self.skill("preview", link="github.com/team/tools")
        self.assertEqual([item["path"] for item in choices["choices"]], ["a/SKILL.md", "z/SKILL.md"])
        self.assertNotIn("ticket", choices)
        preview = self.skill("preview", link=choices["choices"][0]["link"])
        self.assertEqual(preview["content"], TEXT)
        self.assertEqual(self.cards(), [])
        self.assertNotIn("private-guidance", json.dumps(self.engine.sync({})))
        card = self.skill("install", ticket=preview["ticket"], content="replacement", link=LINK)
        self.assertEqual(card, self.skill("install", ticket=preview["ticket"]))
        self.assertEqual(self.cards(), [card])
        self.assertEqual(self.skill("inspect", id=card["id"])["content"], TEXT)
        self.assertEqual(self.download.call_count, 2)
        self.chat.assert_not_called()
        self.generate.assert_not_called()

    def test_paste_persists_in_vault_only_remove_and_restart(self):
        key = self.install()
        self.assertEqual(self.install(), key)
        self.assertEqual(len(self.cards()), 1)
        self.assertNotIn("private-guidance", json.dumps(self.engine.sync({})))
        self.assertNotIn(b"private-guidance", self.engine.store.db.read_bytes())
        self.close_engine()
        self.open_engine()
        self.assertEqual(self.skill("inspect", id=key)["content"], TEXT)
        self.assertEqual(self.skill("remove", id=key), {"id": key})
        self.close_engine()
        self.open_engine()
        self.assertEqual(self.cards(), [])
        with self.assertRaises(ValueError):
            self.skill("inspect", id=key)
        with self.assertRaises(ValueError):
            self.engine.submit(dict(prompt="Q", model="local", harness=key))
        self.download.assert_not_called()
        self.chat.assert_not_called()
        self.generate.assert_not_called()

    def test_invalid_expired_and_evicted_tickets(self):
        with patch.object(skills, "time") as clock:
            clock.monotonic.return_value = 100
            first = self.skill("preview", content=TEXT)["ticket"]
            for i in range(12):
                last = self.skill("preview", content="# Title " + str(i))["ticket"]
            for ticket in (first, None, [], "invalid"):
                with self.assertRaises(ValueError):
                    self.skill("install", ticket=ticket)
            clock.monotonic.return_value += 900
            with self.assertRaises(ValueError):
                self.skill("install", ticket=last)
        self.assertEqual(self.cards(), [])

    def test_local_use_keeps_instructions_out_of_history_followups_and_sync(self):
        key = self.install()
        fid = self.engine.store.upload("input.txt", "current-source")
        self.engine.submit(dict(prompt="plain request", model="local"))
        self.assertEqual(self.chat.call_args.args[1], [{"role": "user", "content": "plain request"}])
        body = dict(model="local", prompt="current question", files=[fid], harness=key, request_id="b"*32)
        ref = self.engine.submit(body)
        self.assertEqual(self.engine.submit(body), ref)
        self.assertEqual(self.chat.call_count, 2)
        message, = self.chat.call_args.args[1]
        for item in (TEXT, "current-source", body["prompt"]):
            self.assertIn(item, message["content"])
        row, = self.engine.messages(ref["chat"])
        self.assertEqual((row["status"], row["question"], row["harness"]), ("done", body["prompt"], key))
        self.assertNotIn("private-guidance", json.dumps(self.engine.sync({"chat": ref["chat"]})))
        self.engine.submit(dict(chat=ref["chat"], prompt="next question", model="local"))
        self.assertNotIn("private-guidance", str(self.chat.call_args.args[1]))
        self.skill("remove", id=key)
        self.assertEqual(self.engine.submit(body), ref)
        self.assertEqual(self.engine.messages(ref["chat"])[0]["harness"], key)
        with self.assertRaises(ValueError):
            self.engine.submit(dict(body, harness="direct"))
        self.assertEqual(self.chat.call_count, 3)
        self.download.assert_not_called()
        self.generate.assert_not_called()

    def test_cloud_requires_fresh_review_of_exact_selected_instructions(self):
        key = self.install()
        self.install("# Irrelevant\nnever-selected")
        self.engine.change("memory/save", dict(text="local-note", version=0, enabled=True))
        for model in ("openai", "codex-cli"):
            with self.assertRaises(ValueError):
                self.engine.submit(dict(model=model, prompt="Q", harness=key))
        self.engine.change("settings", {"cloud": "ask"})
        for model in ("openai", "codex-cli"):
            self.chat.reset_mock()
            self.generate.reset_mock()
            ref = self.engine.submit(dict(model=model, prompt="Q", harness=key))
            first = self.engine.change("review", ref)
            self.engine.change("review", ref)
            with self.assertRaises(ValueError):
                self.engine.change("approve", dict(ref, digest=first["digest"]))
            self.chat.assert_not_called()
            self.generate.assert_not_called()
            review = self.engine.change("review", ref)
            self.assertIn(TEXT, review["message"])
            self.assertNotIn("local-note", review["message"])
            self.assertNotIn("never-selected", review["message"])
            self.assertNotIn("private-guidance", json.dumps(self.engine.sync({"chat": ref["chat"]})))
            approval = dict(ref, digest=review["digest"])
            self.engine.change("approve", approval)
            with self.assertRaises(ValueError):
                self.engine.change("approve", approval)
            if model == "openai":
                self.chat.assert_called_once()
                self.assertEqual(self.chat.call_args.args[1], [{"role": "user", "content": review["message"]}])
                self.generate.assert_not_called()
            else:
                self.generate.assert_called_once()
                self.assertEqual(self.generate.call_args.args[1], review["message"])
                self.chat.assert_not_called()
        self.download.assert_not_called()

    def test_skill_cannot_bypass_local_budget_or_file_search(self):
        key = self.install("# Huge\n" + "x"*60000)
        fid = self.engine.store.upload("a.txt", "A source")
        for model in ("search", "local"):
            with self.assertRaises(ValueError):
                self.engine.submit(dict(model=model, prompt="Q", files=[fid], harness=key))
        self.assertFalse(self.engine.active)
        self.assertFalse(self.engine.state()["jobs"])
        self.chat.assert_not_called()
        self.generate.assert_not_called()

    def test_untitled_text_never_becomes_public_metadata(self):
        secret = "private-draft-rule"
        key = self.install(secret + " must stay in the chosen prompt")
        ref = self.engine.submit(dict(model="local", harness=key, prompt="Question"))
        self.assertIn(secret, self.chat.call_args.args[1][-1]["content"])
        self.assertNotIn(secret, json.dumps(self.engine.sync({"chat": ref["chat"]})))
        self.skill("remove", id=key)
        self.assertNotIn(secret, json.dumps(self.engine.messages(ref["chat"])))

    def test_remove_invalidates_all_old_install_tickets_for_same_bytes(self):
        first = self.skill("preview", content=TEXT)["ticket"]
        second = self.skill("preview", link=LINK)["ticket"]
        other = self.skill("preview", content="# Other\nAnother instruction")["ticket"]
        key = self.skill("install", ticket=first)["id"]
        self.skill("remove", id=key)
        for ticket in (first, second):
            with self.assertRaises(ValueError):
                self.skill("install", ticket=ticket)
        self.assertEqual(self.cards(), [])
        self.assertEqual(self.skill("install", ticket=other)["name"], "Other")

    def test_auto_counts_full_skill_and_declining_never_calls_a_model(self):
        text = "# Large\n" + "文"*8000
        self.engine.change("settings", {"cloud": "ask"})
        key = self.install(text)
        ref = self.engine.submit(dict(prompt="question", model="auto", harness=key))
        review = self.engine.change("review", ref)
        self.assertEqual(review["model"], "openai")
        self.assertIn(text, review["message"])
        self.assertEqual(self.cards()[0]["chars"] + len("question"), len(review["message"]))
        self.engine.change("stop", ref)
        with self.assertRaises(ValueError):
            self.engine.change("approve", dict(ref, digest=review["digest"]))
        self.chat.assert_not_called()
        self.generate.assert_not_called()

    def test_installing_a_skill_does_not_change_direct_cloud_messages(self):
        self.install()
        self.engine.change("settings", {"cloud": "ask"})
        ref = self.engine.submit(dict(model="openai", prompt="Original question"))
        review = self.engine.change("review", ref)
        self.assertEqual(review["message"], "Original question")
        self.chat.assert_not_called()
        self.engine.change("approve", dict(ref, digest=review["digest"]))
        self.assertEqual(self.chat.call_args.args[1], [{"role": "user", "content": "Original question"}])
        self.generate.assert_not_called()
