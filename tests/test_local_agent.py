"""Exercise model planning and approval with the real MCP dispatcher and temporary files."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from system.engine import Engine
from system.local_agent import LocalAgent


class LocalAgentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.file = base / "Agent" / "hello.txt"
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(base / "keys"))
        env.start()
        self.addCleanup(env.stop)
        engine = Engine(base / "workspace")
        self.addCleanup(engine.workflows.close)
        engine.inventory = Mock(return_value={"models": [{"name": "test:small"}, {"name": "qwen:cloud"}]})
        self.infer = engine.workflows._infer = Mock()
        self.agent = LocalAgent(engine, Mock(status=lambda: {"state": "ready"}), self.file.parent)
        self.agent._browser = lambda: False
        self.addCleanup(self.agent.close)
        self.change = self.agent.change

    def plan(self, *outputs):
        self.infer.side_effect = [json.dumps(v) for v in outputs]
        return self.change("plan", {"model": "test:small", "goal": "Use hello.txt"})["turn"]

    def step(self, action, proposal):
        return self.change(action, {"id": proposal["id"]})["turn"]

    def test_bad_agent_folder_does_not_prevent_workspace_startup(self):
        other = LocalAgent(self.agent.engine, self.agent.helper, self.agent.engine.store.home)
        self.addCleanup(other.close)
        for action in ("status", "plan"):
            with self.assertRaisesRegex(ValueError, "AIOS_AGENT_ROOT"):
                other.change(action, {})
        self.assertIsNone(other.tools)

    def test_only_reviewed_arguments_once(self):
        turn = self.plan({"tool": "file_write"}, {"path": self.file.name, "text": "こんにちは"},
                         {"tool": "finish"}, {"answer": "Saved."})
        self.assertFalse(self.file.exists())
        self.assertEqual(turn["phase"], "review")
        turn["arguments"]["text"] = "altered"
        for data in ({"id": "stale"}, {"id": turn["id"], "arguments": turn["arguments"]}):
            with self.assertRaises(ValueError):
                self.change("approve", data)
        self.assertFalse(self.file.exists())
        result = self.step("approve", turn)
        self.assertEqual(self.file.read_text(encoding="utf8"), "こんにちは")
        self.assertEqual(result["phase"], "result")
        with self.assertRaises(ValueError):
            self.step("approve", turn)
        with self.assertRaises(ValueError):
            self.step("approve", result)
        self.assertEqual(self.infer.call_count, 2)
        answer = self.step("next", result)
        self.assertEqual(answer["answer"], "Saved.")
        self.assertEqual(answer["phase"], "done")
        self.assertIsNone(self.step("cancel", answer))

    def test_read_then_revision_guarded_replace(self):
        self.file.parent.mkdir()
        self.file.write_text("old")
        read = self.plan({"tool": "file_read"}, {"path": self.file.name}, {"tool": "file_replace"},
                         {"path": self.file.name, "old": "old", "new": "new"})
        result = self.step("approve", read)
        proposal = self.step("next", result)
        self.assertEqual(proposal["arguments"]["revision"], result["result"]["revision"])
        self.assertEqual(self.file.read_text(), "old")
        self.file.write_text("changed by the user")
        failed = self.step("approve", proposal)
        self.assertEqual(failed["phase"], "done")
        self.assertEqual(failed["outcome"], "failed")
        self.assertEqual(self.file.read_text(), "changed by the user")
        with self.assertRaises(ValueError):
            self.step("approve", proposal)

    def test_task_expiry_and_cancellation(self):
        for cancel in (True, False):
            turn = self.plan({"tool": "file_write"}, {"path": self.file.name, "text": "no"})
            if cancel:
                self.step("cancel", turn)
            else:
                self.agent.deadline = 0
                self.agent.expire()
            self.assertIsNone(self.agent.tools)
            with self.assertRaises(ValueError):
                self.step("approve", turn)
            self.assertFalse(self.file.exists())

    def test_model_boundaries(self):
        self.assertEqual(self.change("status", {})["models"], ["test:small"])
        for name in ("qwen:cloud", "unknown", None):
            with self.assertRaises(ValueError):
                self.change("plan", {"model": name, "goal": "test"})
        self.infer.assert_not_called()
        for output in ([{"tool": "desktop_click"}], [{"tool": "shell"}], [{"tool": "file_move"}],
                       [{"tool": "file_read"}, {"path": "../keys/key"}],
                       [{"tool": "file_write"}, {"text": "x", "path": "/x"}],
                       [{"tool": "file_copy"}, {"path": "x", "destination": "../../out"}],
                       [{"tool": "file_write"}, {"text": "x", "path": "x", "revision": "0"*64}],
                       [{"tool": "file_read"}, {"path": "x", "extra": 2}], [{}], [None]):
            with self.subTest(output=output), self.assertRaises(ValueError):
                self.plan(*output)
            self.assertIsNone(self.agent.tools)

    def test_repeated_step_stops_and_retains_observation(self):
        turn = self.plan({"tool": "file_list"}, {}, {"tool": "file_list"}, {})
        result = self.step("approve", turn)
        stopped = self.step("next", result)
        self.assertEqual(stopped["phase"], "done")
        self.assertEqual(stopped["result"], result["result"])

    def test_repeated_scroll_requires_fresh_approval(self):
        self.agent._browser = lambda: True
        page = {"url": "https://example.org/", "controls": []}
        with patch("system.agent_browser.Browser.call", return_value=page) as call:
            turn = self.plan({"tool": "browser_open"}, {"url": page["url"]},
                             {"tool": "browser_scroll"}, {"pixels": 800},
                             {"tool": "browser_scroll"}, {"pixels": 800})
            for n in (1, 2):
                result = self.step("approve", turn)
                turn = self.step("next", result)
                self.assertEqual((turn["phase"], turn["tool"]), ("review", "browser_scroll"))
                self.assertEqual(call.call_count, n)
            self.step("approve", turn)
            self.assertEqual(call.call_count, 3)

    def test_browser_launch_requires_approval(self):
        self.agent._browser = lambda: True
        with patch("system.agent_browser.Browser.call", return_value={"title": "Example"}) as call:
            turn = self.plan({"tool": "browser_open"}, {"url": "https://example.org"})
            call.assert_not_called()
            self.step("approve", turn)
            call.assert_called_once_with("browser_open", {"url": "https://example.org"})

    def test_control_preview_comes_from_browser_and_rejects_unknown_ref(self):
        self.agent._browser = lambda: True
        page = {"url": "https://example.org/", "controls": [{"ref": "09ab-0", "kind": "button", "label": "More"}]}
        with patch("system.agent_browser.Browser.call", return_value=page) as call:
            opened = self.plan({"tool": "browser_open"}, {"url": page["url"]},
                               {"tool": "browser_click"}, {"ref": "invented"},
                               {"tool": "browser_click"}, {"ref": "09ab-0"})
            result = self.step("approve", opened)
            with self.assertRaisesRegex(ValueError, "current page"):
                self.step("next", result)
            click = self.step("next", result)
            self.assertEqual(call.call_count, 1)
            self.assertEqual(click["target"], {"page": page["url"], "control": page["controls"][0]})
            self.step("approve", click)
            call.assert_called_with("browser_click", {"ref": "09ab-0"})

    # -- coverage, previews and undo --------------------------------------

    def goal(self, goal, *outputs):
        self.infer.side_effect = [json.dumps(v) for v in outputs]
        return self.change("plan", {"model": "test:small", "goal": goal})["turn"]

    def prompt(self, index=-1):
        return self.infer.call_args_list[index][0][1]

    def visible(self):
        return sorted(p.relative_to(self.file.parent).as_posix() for p in self.file.parent.rglob("*")
                      if ".agent-trash" not in p.parts)

    def test_partial_read_allows_only_targeted_edit_with_diff_and_undo(self):
        self.file.parent.mkdir()
        original = ("# Heading\n" + "".join("line %04d of a long body\n" % i for i in range(150))
                    + "END-MARKER\n").encode()
        self.assertGreater(len(original), 3500)
        self.file.write_bytes(original)
        read = self.plan({"tool": "file_read"}, {"path": "hello.txt"},
                         {"tool": "file_write"}, {"path": "hello.txt", "text": "# Title"},
                         {"tool": "file_replace"}, {"path": "hello.txt", "old": "# Heading", "new": "# Title"})
        result = self.step("approve", read)
        with self.assertRaisesRegex(ValueError, "Only part"):
            self.step("next", result)
        self.assertIn("partial", self.prompt())
        self.assertNotIn("END-MARKER", self.prompt())
        proposal = self.step("next", result)
        preview = proposal["preview"]
        self.assertEqual((preview["deleted_lines"], preview["added_lines"], preview["coverage"]), (1, 1, "partial"))
        self.assertIn("-# Heading\n", preview["diff"])
        self.assertIn("+# Title\n", preview["diff"])
        self.assertIn("backup", preview["backup"])
        self.assertEqual(self.file.read_bytes(), original)
        edited = self.step("approve", proposal)
        self.assertEqual(edited["phase"], "result")
        after = self.file.read_bytes()
        self.assertTrue(after.startswith(b"# Title\n") and after.endswith(b"END-MARKER\n"))
        undo = edited["undo"]
        with self.assertRaisesRegex(ValueError, "changed"):
            self.change("undo", {"ticket": undo["ticket"], "revision": result["result"]["revision"]})
        self.assertEqual(self.file.read_bytes(), after)
        state = self.change("undo", {"ticket": undo["ticket"], "revision": undo["revision"]})
        self.assertEqual(self.file.read_bytes(), original)
        self.assertIsNone(state["turn"]["undo"])
        self.assertIn("Undid", state["notice"])
        with self.assertRaises(ValueError):
            self.change("undo", {"ticket": undo["ticket"], "revision": undo["revision"]})

    def test_stale_revision_blocks_undo_after_outside_edit(self):
        self.file.parent.mkdir()
        self.file.write_text("alpha beta")
        read = self.plan({"tool": "file_read"}, {"path": "hello.txt"},
                         {"tool": "file_replace"}, {"path": "hello.txt", "old": "alpha", "new": "gamma"})
        edited = self.step("approve", self.step("next", self.step("approve", read)))
        self.file.write_text("user edit")
        undo = edited["undo"]
        with self.assertRaisesRegex(ValueError, "changed"):
            self.change("undo", {"ticket": undo["ticket"], "revision": undo["revision"]})
        self.assertEqual(self.file.read_text(), "user edit")

    def test_full_overwrite_after_complete_read_shows_deleted_lines(self):
        self.file.parent.mkdir()
        self.file.write_text("one\ntwo\nthree\n")
        read = self.plan({"tool": "file_read"}, {"path": "hello.txt"},
                         {"tool": "file_write"}, {"path": "hello.txt", "text": "tiny"})
        proposal = self.step("next", self.step("approve", read))
        self.assertEqual(proposal["preview"]["deleted_lines"], 3)
        self.assertEqual(proposal["preview"]["coverage"], "complete")

    # -- deterministic routes and truthful outcomes -------------------------

    def test_routes_only_unambiguous_requests(self):
        from system.local_agent import _route
        for goal in ("Copy notes.txt to archive", "Read notes.txt and delete it", "Show desktop",
                     "Rename a/b.txt to c/d.txt", "Read ../x.txt", "Use hello.txt", "Save example.txt",
                     "Rename notes.txt to notes.txt"):
            with self.subTest(goal=goal):
                self.assertIsNone(_route(goal))
        self.assertEqual(_route('Rename "q3 plan.md" to "q3 final.md".')["steps"][1],
                         ("file_move", {"path": "q3 plan.md", "destination": "q3 final.md"}))
        self.assertEqual(_route("Copy docs/a.txt into archive")["steps"],
                         [("file_copy", {"path": "docs/a.txt", "destination": "archive/a.txt"})])

    def test_routed_read_needs_no_model(self):
        self.file.parent.mkdir()
        (self.file.parent / "notes.txt").write_bytes(b"alpha\nbeta\n")
        turn = self.goal("Read notes.txt")
        self.infer.assert_not_called()
        self.assertEqual((turn["tool"], turn["arguments"], turn["routed"]), ("file_read", {"path": "notes.txt"}, "read"))
        done = self.step("approve", turn)
        self.assertEqual((done["phase"], done["outcome"]), ("done", "complete"))
        self.assertEqual(done["result"]["text"], "alpha\nbeta\n")
        self.assertIn("notes.txt", done["answer"])

    def test_routed_rename_moves_and_verifies_bytes(self):
        self.file.parent.mkdir()
        cases = [("notes.txt", "done.txt", b"plain\n"), ("q3 plan.md", "q3 final.md", "café\r\nzwei".encode())]
        for source, dest, data in cases:
            with self.subTest(source=source):
                (self.file.parent / source).write_bytes(data)
                read = self.goal('Rename "%s" to "%s".' % (source, dest))
                moved = self.step("next", self.step("approve", read))
                self.assertEqual(moved["arguments"]["destination"], dest)
                done = self.step("approve", moved)
                self.assertEqual((done["phase"], done["outcome"]), ("done", "complete"))
                self.assertFalse((self.file.parent / source).exists())
                self.assertEqual((self.file.parent / dest).read_bytes(), data)
                self.assertIn("Verified %d identical bytes" % len(data), done["answer"])
                self.step("cancel", done)
        self.assertEqual(self.visible(), ["done.txt", "q3 final.md"])
        self.infer.assert_not_called()

    def test_routed_folder_and_copy(self):
        self.file.parent.mkdir()
        cases = [("Create a folder called archive and copy notes.txt into it", "archive", "notes.txt", b"n1\n"),
                 ("Make a new folder named backup2, and copy report.md into it.", "backup2", "report.md", b"r\x41\n")]
        for goal, folder, source, data in cases:
            with self.subTest(goal=goal):
                (self.file.parent / source).write_bytes(data)
                made = self.goal(goal)
                self.assertEqual((made["tool"], made["arguments"]), ("file_mkdir", {"path": folder}))
                copy = self.step("next", self.step("approve", made))
                self.assertEqual(copy["arguments"], {"path": source, "destination": folder + "/" + source})
                done = self.step("approve", copy)
                self.assertEqual((done["phase"], done["outcome"]), ("done", "complete"))
                self.assertEqual((self.file.parent / folder / source).read_bytes(), data)
                self.assertEqual((self.file.parent / source).read_bytes(), data)
                self.assertEqual([p.name for p in (self.file.parent / folder).iterdir()], [source])
                self.assertIn("Copied", done["answer"])
                self.step("cancel", done)
        self.infer.assert_not_called()

    def test_failed_copy_is_reported_failed_and_never_overwrites(self):
        self.file.parent.mkdir()
        (self.file.parent / "notes.txt").write_text("source")
        (self.file.parent / "done.txt").write_text("other")
        for goal in ("Copy notes.txt to done.txt", "Copy missing.txt to fresh.txt"):
            with self.subTest(goal=goal):
                done = self.step("approve", self.goal(goal))
                self.assertEqual((done["phase"], done["outcome"]), ("done", "failed"))
                self.assertNotIn("Copied", done["answer"])
                self.step("cancel", done)
        self.assertEqual((self.file.parent / "done.txt").read_text(), "other")
        self.assertEqual(self.visible(), ["done.txt", "notes.txt"])

    def test_copy_claim_is_checked_against_actual_destination(self):
        self.file.parent.mkdir()
        (self.file.parent / "notes.txt").write_text("source")
        turn = self.goal("Copy notes.txt to kept.txt")
        real = self.agent.tools.call
        self.agent.tools.call = lambda name, args: (
            {"path": args["destination"], "size": 6, "revision": "0" * 64} if name == "file_copy" else real(name, args))
        done = self.step("approve", turn)
        self.assertEqual((done["phase"], done["outcome"]), ("done", "failed"))
        self.assertIn("kept.txt is missing", done["answer"])

    def test_free_form_finish_without_copy_is_partial(self):
        self.file.parent.mkdir()
        (self.file.parent / "notes.txt").write_text("source")
        made = self.goal("Put a copy of notes.txt in a new archive folder",
                         {"tool": "file_mkdir"}, {"path": "archive"},
                         {"tool": "finish"}, {"answer": "Copied notes.txt into archive."})
        done = self.step("next", self.step("approve", made))
        self.assertEqual((done["phase"], done["outcome"]), ("done", "partial"))
        self.assertTrue(done["answer"].startswith("Not complete: no file was copied."))
        self.assertEqual(list((self.file.parent / "archive").iterdir()), [])

    def test_cancel_is_reported_as_canceled(self):
        turn = self.plan({"tool": "file_write"}, {"path": self.file.name, "text": "no"})
        state = self.change("cancel", {"id": turn["id"]})
        self.assertEqual(state["last"]["outcome"], "canceled")

    # -- working set ---------------------------------------------------------

    def test_two_source_summary_keeps_both_markers(self):
        self.file.parent.mkdir()
        (self.file.parent / "a.txt").write_text("MARKER-ALPHA " + "a" * 900)
        (self.file.parent / "b.txt").write_text("MARKER-BETA " + "b" * 900)
        turn = self.goal("Compare a.txt and b.txt",
                         {"tool": "file_read"}, {"path": "a.txt"}, {"tool": "file_read"}, {"path": "b.txt"},
                         {"tool": "finish"}, {"answer": "They differ."})
        second = self.step("next", self.step("approve", turn))
        done = self.step("next", self.step("approve", second))
        self.assertEqual((done["answer"], done["outcome"]), ("They differ.", "complete"))
        self.assertIn("MARKER-ALPHA", self.prompt())
        self.assertIn("MARKER-BETA", self.prompt())
        self.assertIn('[source "a.txt" complete]', self.prompt())

    def test_one_sentence_request_keeps_quoted_filename_and_uses_approved_source(self):
        self.file.parent.mkdir()
        (self.file.parent / "weekly  notes.txt").write_text("Meeting moved. It is on Monday.")
        read = self.goal('Summarize "weekly  notes.txt" in one sentence.', {"answer": "We meet Monday."})
        self.assertEqual(read["arguments"]["path"], "weekly  notes.txt")
        self.infer.assert_not_called()
        done = self.step("next", self.step("approve", read))
        self.assertEqual(done["answer"], "We meet Monday.")
        self.assertIn("one short sentence", self.prompt())
        self.assertIn("Meeting moved.", self.prompt())

    def test_retry_and_cancel_are_bound_to_setup_state(self):
        helper = self.agent.helper = Mock()
        helper.status.return_value = {"state": "failed"}
        self.change("setup-retry", {})
        helper.retry.assert_called_once_with()
        with self.assertRaises(ValueError):
            self.change("setup-cancel", {})
        helper.status.return_value = {"state": "downloading"}
        self.change("setup-cancel", {})
        helper.cancel.assert_called_once_with()
        with self.assertRaises(ValueError):
            self.change("setup-retry", {})

    def test_routed_summary_uses_file_text(self):
        self.file.parent.mkdir()
        (self.file.parent / "notes.txt").write_text("MARKER-NOTES meeting moved to Friday")
        read = self.goal("Summarize notes.txt", {"answer": "The meeting moved to Friday."})
        done = self.step("next", self.step("approve", read))
        self.assertEqual((done["phase"], done["outcome"], done["answer"]),
                         ("done", "complete", "The meeting moved to Friday."))
        self.assertIn("MARKER-NOTES", self.prompt())
        self.assertEqual(self.infer.call_count, 1)

    def test_page_text_survives_many_controls(self):
        self.agent._browser = lambda: True
        controls = [{"ref": "09ab-%d" % i, "kind": "button", "label": "Control label %d with padding" % i}
                    for i in range(30)]
        page = {"url": "https://example.org/", "title": "Example", "controls": controls,
                "text": "BODY-MARKER visible body text"}
        with patch("system.agent_browser.Browser.call", return_value=page):
            opened = self.plan({"tool": "browser_open"}, {"url": page["url"]}, {"tool": "finish"}, {"answer": "ok"})
            self.step("next", self.step("approve", opened))
        prompt = self.prompt(2)
        self.assertIn("BODY-MARKER", prompt)
        self.assertIn("09ab-0", prompt)

    def test_read_backup_edit_without_rereading(self):
        self.file.parent.mkdir()
        self.file.write_text("v1 text")
        read = self.goal("Back up hello.txt, then change v1 to v2",
                         {"tool": "file_read"}, {"path": "hello.txt"},
                         {"tool": "file_copy"}, {"path": "hello.txt", "destination": "hello.bak.txt"},
                         {"tool": "file_replace"}, {"path": "hello.txt", "old": "v1", "new": "v2"})
        copied = self.step("approve", self.step("next", self.step("approve", read)))
        self.assertEqual(copied["phase"], "result")
        edited = self.step("approve", self.step("next", copied))
        self.assertEqual(edited["phase"], "result")
        self.assertEqual(self.file.read_text(), "v2 text")
        self.assertEqual((self.file.parent / "hello.bak.txt").read_text(), "v1 text")

    # -- trash ---------------------------------------------------------------

    def test_trash_restore_after_task_closes_and_never_overwrites(self):
        self.file.parent.mkdir()
        self.file.write_text("keep me")
        for _ in range(2):
            read = self.plan({"tool": "file_read"}, {"path": "hello.txt"}, {"tool": "file_trash"},
                             {"path": "hello.txt"}, {"tool": "finish"}, {"answer": "Trashed."})
            trash = self.step("next", self.step("approve", read))
            self.assertEqual(trash["preview"]["deleted_lines"], 1)
            done = self.step("next", self.step("approve", trash))
            self.step("cancel", done)
            self.assertFalse(self.file.exists())
            self.assertIsNone(self.agent.tools)
            entry, = self.change("trash", {})["trash"]["entries"]
            self.assertEqual((entry["path"], entry["restore_to"], entry["conflict"]), ("hello.txt", "hello.txt", False))
            if not _:
                state = self.change("restore", {"ticket": entry["ticket"]})
                self.assertEqual(self.file.read_text(), "keep me")
                self.assertEqual(state["trash"]["entries"], [])
        self.file.write_text("replacement")
        self.assertTrue(self.change("trash", {})["trash"]["entries"][0]["conflict"])
        with self.assertRaisesRegex(ValueError, "Rename"):
            self.change("restore", {"ticket": entry["ticket"]})
        self.assertEqual(self.file.read_text(), "replacement")

    def test_no_side_effect_on_malformed_model_output(self):
        self.infer.return_value = "not JSON"
        with self.assertRaisesRegex(ValueError, "proposal"):
            self.change("plan", {"model": "test:small", "goal": "create hello.txt"})
        self.assertIsNone(self.agent.turn)
        self.assertFalse(self.file.exists())
