"""Offline tests with the real local store, governor, approval loop and worker."""

import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import workflows
from system.engine import Engine
from system.store import uid


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        guest = patch.dict(os.environ, AIOS_GUEST="0")
        guest.start()
        self.addCleanup(guest.stop)
        self.real_chat = workflows.providers.chat
        self.inventory = {"models": [dict(name="tiny:1b", size=100 << 20, loaded=True)],
                          "online": True, "cloud": ["openai"]}
        self.hw = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                       thermal="nominal", source="test", temp_c=None)
        for name, value in (("compute.hardware", self.hw), ("providers.inventory", self.inventory),
                            ("providers.chat", "Summary"), ("desktop_actions.available", False),
                            ("desktop_actions.execute", "Opened.")):
            fake = patch("system.workflows." + name, return_value=value)
            setattr(self, name.split(".")[-1], fake.start())
            self.addCleanup(fake.stop)
        self.engine = Engine(self.home)
        self.w = self.engine.workflows
        self.addCleanup(self.w.close)

    def save(self, index=2, **fields):
        rule = dict(self.w.state()["templates"][index], **fields)
        return self.w.change("save", {"workflow": rule})["workflow"]

    def runs(self):
        worker = self.w.worker
        if worker:
            worker.join(3)
            self.assertFalse(worker.is_alive())
        return self.w.state()["runs"]

    def test_engine_upload_and_batch_dispatch_exactly_once_per_file(self):
        rule = dict(self.w.state()["templates"][1], enabled=True)
        self.engine.change("workflow/save", {"workflow": rule})
        items = [dict(name=name, content="input") for name in ("a.txt", "b.txt", "c.txt")]
        self.engine.change("upload", items[0])
        self.engine.change("upload-many", {"items": items[1:]})
        with self.assertRaises(ValueError):
            self.engine.change("upload-many", {"items": [items[0], dict(name="bad", content="")]})
        rows = self.runs()
        self.assertEqual(sorted(row["source"] for row in rows), ["a.txt", "b.txt", "c.txt"])
        self.assertTrue(all(row["status"] == "done" for row in rows), rows)
        self.assertEqual(self.chat.call_count, 3)
        self.assertEqual(self.engine.state()["workflows"]["runs"], rows)

    def test_engine_dispatches_only_successful_chat_after_model_release(self):
        rule = dict(self.w.state()["templates"][1], enabled=True, trigger="chat_completed")
        self.engine.change("workflow/save", {"workflow": rule})

        def synchronous(job):
            self.engine._run(job, self.engine.active[job])

        with patch.object(self.engine, "_start", side_effect=synchronous):
            self.chat.side_effect = workflows.providers.ProviderError("test failure")
            first = self.engine.change("submit", {"prompt": "first question"})
            self.assertEqual(self.engine.messages(first["chat"])[0]["status"], "failed")
            self.assertEqual(self.runs(), [])
            self.chat.side_effect = ["chat response", "summary of response"]
            second = self.engine.change("submit", {"prompt": "second question"})
            self.assertEqual(self.engine.messages(second["chat"])[0]["status"], "done")
        row, = self.runs()
        self.assertEqual(row["status"], "done", row)
        self.assertIn("chat response", self.chat.call_args.args[1][0]["content"])
        self.assertEqual(self.engine.store.file(row["file_id"])["content"], "summary of response")

    def test_invalid_fields_blocked_before_save(self):
        for patch_rule in [
            dict(trigger="on_boot"), dict(match="../*"), dict(enabled=1),
            dict(model="openai"), dict(model="qwen:cloud"), dict(steps=[]),
            dict(steps=[dict(action="summarize")] * 9), dict(steps=[dict(action="shell")]),
            dict(steps=[dict(action="open_url", url="file:///tmp/test")]),
            dict(steps=[dict(action="save", name="../outside")]),
            dict(steps=[dict(action="open_app", app="editor", approved=True)]),
            dict(steps=[dict(action="prompt", prompt=" ")]), dict(id=uid()), dict(extra="test")
        ]:
            with self.subTest(patch_rule=patch_rule), self.assertRaises(ValueError):
                self.save(**patch_rule)
        self.assertEqual(self.w.state()["items"], [])

    def test_ollama_json_mode_only_for_workflow_drafts(self):
        def wire(content):
            chunk = dict(message=dict(content=content), done=True)
            return io.BytesIO(json.dumps(chunk).encode())

        proposal = json.dumps(dict(name="Review", trigger="manual", steps=[dict(action="review")]))
        provider = workflows.providers
        with patch.object(provider, "chat", self.real_chat), patch.object(provider, "_check_local", return_value={}), \
                patch.object(provider, "_open", side_effect=[wire(proposal), wire("Review text")]) as api:
            draft = self.w.change("draft", {"prompt": "Review my code"})
            schema = api.call_args.args[1]["format"]
            self.assertFalse(schema["additionalProperties"])
            self.assertIn("steps", schema["required"])
            self.assertEqual(schema["properties"]["steps"]["maxItems"], 8)
            self.assertEqual(api.call_args.args[1]["options"]["temperature"], 0)
            key = self.w.change("save", draft)["workflow"]["id"]
            self.w.change("run", dict(id=key, input="sample"))
            self.assertEqual(self.runs()[0]["output"], "Review text")
            self.assertNotIn("format", api.call_args.args[1])

    def test_draft_only_proposes_disabled_validated_json(self):
        self.chat.return_value = "```json\n" + json.dumps(dict(
            id=uid(), enabled=True, name="Read", trigger="manual",
            steps=[dict(action="open_app", app="browser")])) + "\n```"
        proposal = self.w.change("draft", {"prompt": "Open browser"})["workflow"]
        self.assertFalse(proposal["enabled"])
        self.assertNotIn("id", proposal)
        self.assertEqual(self.w.state()["items"], [])
        self.assertEqual(self.chat.call_args.args[0], "tiny:1b")
        self.assertIn("plan", self.chat.call_args.kwargs)
        self.execute.assert_not_called()
        for response in ("a plain sentence", '[]', '{"name":"bad","trigger":"manual","steps":[{"action":"shell"}]}'):
            self.chat.return_value = response
            with self.assertRaises(ValueError):
                self.w.change("draft", {"prompt": "bad"})
        self.assertFalse(self.engine.active)

    def test_cloud_never_substituted_no_model_or_when_busy_or_hot(self):
        self.engine.store.set_prefs(True, "ask")
        self.engine.active["chat"] = dict(plan={"test": True})
        with self.assertRaisesRegex(ValueError, "busy"):
            self.w.change("draft", {"prompt": "Review"})
        self.engine.active.clear()
        self.hw["thermal"] = "critical"
        with self.assertRaisesRegex(ValueError, "Cooling"):
            self.w.change("draft", {"prompt": "Review"})
        self.engine.inventory()["models"] = []
        with self.assertRaisesRegex(ValueError, "Install"):
            self.w.change("draft", {"prompt": "Review"})
        self.chat.assert_not_called()

    def test_thermal_pressure_during_generation_stops_following_actions(self):
        def warm_up(model, messages, stream, emit, stop, **kwargs):
            self.assertTrue(stream)
            self.hw["thermal"] = "critical"
            with patch("system.workflows.time.monotonic", return_value=10 ** 12):
                emit("partial")
            return "should never be saved"

        self.chat.side_effect = warm_up
        self.w.change("run", {"id": self.save(1)["id"], "input": "sample"})
        row, = self.runs()
        self.assertEqual(row["status"], "failed")
        self.assertIn("cool", row["message"])
        self.assertIsNone(row["file_id"])
        self.assertFalse(self.engine.active)

    def test_manual_chain_from_file_and_local_save(self):
        rule = self.save(steps=[dict(action="review"), dict(action="prompt", prompt="Condense"),
                                dict(action="save", name="result.txt")])
        self.chat.side_effect = ["Result one", "Result two"]
        fid = self.engine.store.upload("test.py", "print(42)")
        run = self.w.change("run", {"id": rule["id"], "file_id": fid})
        row, = self.runs()
        self.assertEqual(row["id"], run["id"])
        self.assertEqual(row["status"], "done", row)
        self.assertIn("print(42)", self.chat.call_args_list[0].args[1][0]["content"])
        self.assertIn("Result one", self.chat.call_args_list[1].args[1][0]["content"])
        self.assertEqual(self.engine.store.file(row["file_id"])["content"], "Result two")
        self.assertNotIn("output", row)

    def test_import_and_completed_events_and_restart(self):
        rule = self.save(1, enabled=True, match="*.md")
        self.save(2, enabled=True)
        for name in ["yes.md", "no.txt"]:
            self.w.imported(self.engine.store.upload(name, "Body"))
        self.w.completed(uid(), "Done")
        rows = self.runs()
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.chat.call_count, 1)
        self.assertEqual({self.engine.store.file(r["file_id"])["content"] for r in rows},
                         {"Summary", "Done"})
        self.w.imported(uid())
        self.assertTrue(self.w.warning)
        self.w.close()
        restored = workflows.Workflows(self.engine)
        self.addCleanup(restored.close)
        self.assertIn(rule, restored.state()["items"])
        self.assertEqual(len(restored.state()["runs"]), 2)
        restored.change("delete", dict(id=rule["id"]))
        self.assertEqual(len(restored.state()["runs"]), 1)

    def test_watch_waits_for_stable_file_skips_links_and_existing_files(self):
        self.w.folder.mkdir(parents=True)
        target = self.w.folder / "old.py"
        target.write_text("old")
        self.save(0, enabled=True)
        (self.w.folder / "link.py").symlink_to(target)
        (self.w.folder / "ignore.txt").write_text("other")
        path = self.w.folder / "new.py"
        path.write_text("tmp")
        self.w.scan()
        path.write_text("final version")
        self.w.scan()
        self.assertFalse(self.runs())
        self.w.scan()
        self.w.scan()
        row, = self.runs()
        self.assertEqual(row["status"], "done", row)
        self.assertEqual(row["source"], "new.py")
        self.assertIn("final version", self.chat.call_args.args[1][0]["content"])

    def test_guest_approval_tokens_apply_to_a_single_step(self):
        self.available.return_value = True
        rule = self.save(4)
        run = self.w.change("run", dict(id=rule["id"]))
        row, = self.runs()
        self.assertEqual(row["status"], "approval")
        self.assertEqual(row["review"]["app"], "browser")
        self.execute.assert_not_called()
        approve = dict(run, token=row["token"])
        self.w.change("approve", approve)
        row, = self.runs()
        self.execute.assert_called_once_with(rule["steps"][0], approved=True)
        self.assertEqual(row["review"]["app"], "editor")
        with self.assertRaisesRegex(ValueError, "expired"):
            self.w.change("approve", approve)
        self.w.change("approve", dict(run, token=row["token"]))
        self.assertEqual(self.runs()[0]["status"], "done")
        self.assertEqual(self.execute.call_count, 2)

    def test_guest_only_and_edit_invalidates_approval(self):
        rule = self.save(3)
        self.w.change("run", dict(id=rule["id"]))
        self.assertEqual(self.runs()[0]["status"], "failed")
        self.available.return_value = True
        run = self.w.change("run", dict(id=rule["id"]))
        token = self.runs()[0]["token"]
        self.w.change("save", {"workflow": dict(rule, name="Changed")})
        with self.assertRaises(ValueError):
            self.w.change("approve", dict(run, token=token))
        self.assertEqual(self.runs()[0]["status"], "stopped")
        self.execute.assert_not_called()

    def test_stop_running_helper_prevents_following_steps(self):
        launched = threading.Event()

        def wait_for_stop(model, messages, stream, emit, stop, **kwargs):
            launched.set()
            stop.wait(2)
            return "do not save"

        self.chat.side_effect = wait_for_stop
        run = self.w.change("run", {"id": self.save(1)["id"], "input": "summarize this"})
        self.assertTrue(launched.wait(2))
        self.w.change("stop", run)
        row, = self.runs()
        self.assertEqual(row["status"], "stopped")
        self.assertIsNone(row["file_id"])
        self.assertEqual(self.engine.active, {})


if __name__ == "__main__":
    unittest.main()
