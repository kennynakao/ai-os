"""Offline tests with the real local store, governor, approval loop and worker."""

import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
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
        self.execute.assert_called_once()
        self.assertEqual(self.execute.call_args.args, (rule["steps"][0],))
        self.assertIs(self.execute.call_args.kwargs["approved"], True)
        # The dispatch gate is supplied so a stop can still cancel after a slow lookup.
        self.assertTrue(callable(self.execute.call_args.kwargs["commit"]))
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


class WorkflowRepairTests(unittest.TestCase):
    """Regression tests for stale clients, cancellation, inbox load and usage records."""

    # Share the fixture without rerunning the tests above.
    setUp, save, runs = WorkflowTests.setUp, WorkflowTests.save, WorkflowTests.runs

    def settle(self, timeout=90):
        deadline = time.monotonic() + timeout
        while True:
            worker = self.w.worker
            if not worker:
                return
            worker.join(max(0.01, deadline - time.monotonic()))
            if worker.is_alive() and time.monotonic() >= deadline:
                self.fail("The workflow worker did not finish.")

    def wait_for(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail("Timed out waiting for the workflow state.")
            time.sleep(0.02)

    def all_runs(self):
        with self.engine.store.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM workflow_runs")]

    def file_names(self):
        return [f["name"] for f in self.engine.store.state()["files"]]

    def busy_chat(self):
        self.engine.active["chat"] = dict(plan={"test": True}, stop=threading.Event(), model="tiny:1b",
                                          chat=uid(), files=[], started=time.monotonic(), stream=True,
                                          partial="", progress=None)

    def free_chat(self):
        with self.engine.lock:
            self.engine.active.pop("chat", None)

    # 8. Another device changed the workflow.

    def test_stale_editor_cannot_save_run_or_delete_a_newer_revision(self):
        older = self.save(1)
        self.assertEqual(older["revision"], 1)
        newer = self.w.change("save", {"workflow": dict(older, steps=[
            dict(action="summarize"), dict(action="save", name="new-target.md")])})["workflow"]
        self.assertEqual(newer["revision"], 2)
        legacy = {k: v for k, v in older.items() if k != "revision"}
        for body in ({"workflow": dict(older, name="Renamed")}, {"workflow": dict(legacy, name="Renamed")},
                     {"workflow": dict(older, revision=99)}):
            with self.subTest(body=body), self.assertRaises(workflows.WorkflowConflict):
                self.w.change("save", body)
        for bad in (True, "2", -1, 2.0):
            with self.assertRaises(ValueError):
                self.w.change("save", {"workflow": dict(newer, revision=bad)})
        with self.assertRaisesRegex(ValueError, "changed on another device"):
            self.w.change("run", dict(id=older["id"], revision=1, input="sample"))
        with self.assertRaisesRegex(ValueError, "changed on another device"):
            self.w.change("delete", dict(id=older["id"], revision=1))
        self.assertEqual(self.w.state()["items"], [newer])
        self.assertEqual(self.all_runs(), [])
        self.chat.assert_not_called()
        self.w.change("run", dict(id=older["id"], revision=2, input="sample"))
        self.settle()
        self.assertIn("new-target.md", self.file_names())
        self.assertNotIn("summary.md", self.file_names())
        self.w.change("delete", dict(id=older["id"], revision=2))
        with self.assertRaisesRegex(ValueError, "deleted on another device"):
            self.w.change("save", {"workflow": dict(newer, name="Late rename")})
        self.assertEqual(self.w.state()["items"], [])

    def test_revision_survives_restart_and_legacy_rules_get_one(self):
        rule = self.save(2)
        with self.engine.store.connect() as db:
            legacy = {k: v for k, v in rule.items() if k != "revision"}
            db.execute("UPDATE workflows SET rule=? WHERE id=?", (json.dumps(legacy), rule["id"]))
        self.w.close()
        restored = workflows.Workflows(self.engine)
        self.addCleanup(restored.close)
        self.assertEqual(restored.state()["items"][0]["revision"], 1)
        saved = restored.change("save", {"workflow": dict(rule, name="Next")})["workflow"]
        self.assertEqual(saved["revision"], 2)

    def test_approval_token_is_bound_to_one_run_and_step(self):
        self.available.return_value = True
        rule = self.save(4)
        first = self.w.change("run", dict(id=rule["id"]))
        second = self.w.change("run", dict(id=rule["id"]))
        rows = {r["id"]: r for r in self.runs()}
        token = rows[first["id"]]["token"]
        with self.assertRaisesRegex(ValueError, "expired"):
            self.w.change("approve", dict(second, token=token))
        with self.assertRaisesRegex(ValueError, "expired"):
            self.w.change("approve", dict(first, token=token, step=1))
        self.execute.assert_not_called()
        self.w.change("approve", dict(first, token=token, step=0))
        self.runs()
        self.assertEqual(self.execute.call_count, 1)

    # 9. Stop and Delete must not leave actions running.

    def test_stop_after_slow_lookup_never_dispatches(self):
        self.available.return_value = True
        looked, release, launched = threading.Event(), threading.Event(), []

        def slow_lookup(step, *, approved, commit):
            looked.set()
            release.wait(3)
            if not commit():
                raise workflows.desktop_actions.Cancelled("Stopped before dispatch.")
            launched.append(step)
            return "Opened."

        self.execute.side_effect = slow_lookup
        rule = self.save(4, steps=[dict(action="open_url", url="https://example.org")])
        run = self.w.change("run", dict(id=rule["id"], revision=rule["revision"]))
        token = self.runs()[0]["token"]
        self.w.change("approve", dict(run, token=token))
        self.assertTrue(looked.wait(3))
        self.assertEqual(self.w.change("stop", run), {"committed": False})
        release.set()
        row, = self.runs()
        self.assertEqual(launched, [])
        self.assertEqual(row["status"], "stopped")
        self.assertNotIn("already been sent", row["message"])
        jobs = [j for j in self.engine.store.state()["jobs"] if j["kind"] == "workflow"]
        self.assertEqual([(j["model"], j["status"]) for j in jobs], [("desktop", "stopped")])

    def test_stop_after_dispatch_reports_committed_action(self):
        self.available.return_value = True
        entered, release = threading.Event(), threading.Event()

        def launch(step, *, approved, commit):
            self.assertTrue(commit())
            entered.set()
            release.wait(3)
            return "Opened."

        self.execute.side_effect = launch
        rule = self.save(4)
        run = self.w.change("run", dict(id=rule["id"]))
        self.w.change("approve", dict(run, token=self.runs()[0]["token"]))
        self.assertTrue(entered.wait(3))
        self.assertEqual(self.w.change("stop", run), {"committed": True})
        self.assertIn("already been sent", self.w.state()["runs"][0]["message"])
        release.set()
        row, = self.runs()
        self.assertEqual(row["status"], "stopped")
        self.assertEqual(self.execute.call_count, 1)

    def test_stopped_model_call_never_saves_after_it_returns(self):
        started, release = threading.Event(), threading.Event()

        def slow(model, messages, stream, emit, stop, **kwargs):
            started.set()
            release.wait(3)  # Ignores the stop signal, like a slow provider.
            return "late answer"

        self.chat.side_effect = slow
        rule = self.save(1)
        run = self.w.change("run", dict(id=rule["id"], input="sample"))
        self.assertTrue(started.wait(3))
        self.w.change("delete", dict(id=rule["id"], revision=rule["revision"]))
        release.set()
        self.settle()
        self.assertNotIn("summary.md", self.file_names())
        self.assertNotIn(run["id"], self.w.live)
        self.assertEqual(self.engine.active, {})

    def test_deleting_a_source_file_offers_to_stop_dependent_runs(self):
        self.available.return_value = True
        rule = self.save(4, steps=[dict(action="open_app", app="browser"), dict(action="save", name="copy.md")])
        fid = self.engine.store.upload("data.md", "private source text")
        run = self.w.change("run", dict(id=rule["id"], file_id=fid))
        row, = self.runs()
        self.assertEqual((row["status"], row["sources"]), ("approval", [fid]))
        with self.assertRaisesRegex(ValueError, "workflow run is using this file"):
            self.engine.change("delete", {"kind": "file", "id": fid})
        self.assertEqual(self.w.change("release", {"file_id": fid}), {"stopped": 1, "committed": 0})
        self.assertEqual(self.runs()[0]["status"], "stopped")
        self.engine.change("delete", {"kind": "file", "id": fid})
        with self.assertRaisesRegex(ValueError, "ended"):
            self.w.change("approve", dict(run, token=row["token"]))

        # A deletion that bypasses the guard still stops the run before any later step.
        other = self.engine.store.upload("other.md", "private source text")
        run = self.w.change("run", dict(id=rule["id"], file_id=other))
        token = next(r for r in self.runs() if r["id"] == run["id"])["token"]
        with self.engine.store.connect() as db:
            db.execute("DELETE FROM files WHERE id=?", (other,))
        self.w.change("approve", dict(run, token=token))
        row = next(r for r in self.runs() if r["id"] == run["id"])
        self.assertEqual((row["status"], row["message"]), ("stopped", workflows.SOURCE_GONE))
        self.execute.assert_not_called()
        self.assertNotIn("copy.md", self.file_names())

    # 11. The inbox must not drop work under load.

    def test_import_during_chat_waits_for_the_model_then_runs_once(self):
        self.save(1, enabled=True)
        self.busy_chat()
        fid = self.engine.change("upload", dict(name="doc.md", content="body"))["id"]
        self.wait_for(lambda: [r["status"] for r in self.w.state()["runs"]] == ["retry"])
        self.chat.assert_not_called()
        self.w.imported(fid)  # A repeated event for the same version is ignored.
        self.free_chat()
        self.settle()
        row, = self.all_runs()
        self.assertEqual(row["status"], "done", row)
        self.assertEqual(self.chat.call_count, 1)

    def test_queue_overflow_is_an_explicit_rejection(self):
        self.save(1, enabled=True)
        self.busy_chat()
        with patch.object(workflows, "MAX_LIVE", 3):
            items = [dict(name=f"{i}.md", content="body") for i in range(4)]
            self.engine.change("upload-many", {"items": items})
            self.engine.change("upload", dict(name="4.md", content="body"))
        self.free_chat()
        self.settle()
        rows = self.all_runs()
        self.assertEqual(sorted(r["source"] for r in rows), [f"{i}.md" for i in range(5)])
        self.assertEqual(sorted(r["status"] for r in rows), ["done"] * 3 + ["skipped"] * 2)
        self.assertTrue(all(r["message"] == workflows.FULL for r in rows if r["status"] == "skipped"))
        self.assertEqual(self.chat.call_count, 3)

    def test_burst_of_fifty_imports_during_chat_runs_each_exactly_once(self):
        self.save(1, enabled=True)
        self.busy_chat()
        names = [f"doc{i:02}.md" for i in range(50)]
        for start in range(0, 50, 4):
            batch = [dict(name=n, content="body " + n) for n in names[start:start + 4]]
            self.engine.change("upload-many", {"items": batch})
        self.free_chat()
        self.settle()
        rows = self.all_runs()
        self.assertEqual(sorted(r["source"] for r in rows), names)
        self.assertTrue(all(r["status"] == "done" for r in rows), {r["status"] for r in rows})
        self.assertEqual(self.chat.call_count, 50)
        self.assertEqual(self.file_names().count("summary.md"), 50)

    def test_seventeen_inbox_files_each_run_exactly_once(self):
        self.w.folder.mkdir(parents=True)
        self.save(0, enabled=True, match="*.md")
        for i in range(17):
            (self.w.folder / f"note{i:02}.md").write_text(f"note {i}")
        for _ in range(5):
            self.w.scan()
        self.settle()
        for _ in range(3):
            self.w.scan()
        self.settle()
        rows = self.all_runs()
        self.assertEqual(sorted(r["source"] for r in rows), [f"note{i:02}.md" for i in range(17)])
        self.assertTrue(all(r["status"] == "done" for r in rows))
        self.assertEqual(self.chat.call_count, 17)

    def test_inbox_change_is_kept_until_its_run_is_stored(self):
        self.w.folder.mkdir(parents=True)
        self.save(0, enabled=True, match="*.md")
        (self.w.folder / "a.md").write_text("first")
        self.w.scan()
        with patch.object(self.w, "_launch", side_effect=OSError("disk full")):
            self.w.scan()
        self.assertTrue(self.w.warning)
        self.assertEqual(self.all_runs(), [])
        self.w.scan()
        self.settle()
        self.w.scan()
        self.settle()
        row, = self.all_runs()
        self.assertEqual((row["source"], row["status"]), ("a.md", "done"))

    def test_restart_reports_interrupted_runs_without_replay(self):
        rule = self.save(4)
        # Simulate a crash: rows left active with no worker to finish them.
        rows = [(uid(), "queued", 0), (uid(), "retry", 0), (uid(), "approval", 1), (uid(), "running", 0)]
        with self.engine.store.connect() as db:
            for run, status, step in rows:
                db.execute("INSERT INTO workflow_runs VALUES(?,?,?,?,?,?,?,?,?)",
                           (run, rule["id"], rule["name"], status, step, time.time(), "Manual", "", None))
        restored = workflows.Workflows(self.engine)
        self.addCleanup(restored.close)
        found = {r["id"]: r["status"] for r in restored.state()["runs"]}
        self.assertEqual(found, {rows[0][0]: "skipped", rows[1][0]: "skipped",
                                 rows[2][0]: "stopped", rows[3][0]: "stopped"})
        self.assertFalse(restored.live)
        self.execute.assert_not_called()
        self.chat.assert_not_called()

    def test_failed_save_reports_an_actionable_error(self):
        rule = self.save(1)
        with patch.object(self.engine.store, "upload", side_effect=sqlite3.OperationalError("disk I/O error")):
            self.w.change("run", dict(id=rule["id"], input="sample"))
            self.settle()
        row, = self.runs()
        self.assertEqual(row["status"], "failed")
        self.assertIn("Could not save summary.md", row["message"])
        self.assertNotIn("disk I/O", row["message"])

    # 21. Usage and access history include background work.

    def test_import_hook_records_usage_access_and_deleted_result(self):
        marker = "private-input-marker"
        self.save(1, enabled=True)
        fid = self.engine.change("upload", dict(name="doc.md", content=marker))["id"]
        self.settle()
        row, = self.runs()
        self.assertEqual(row["status"], "done", row)
        self.assertEqual(self.chat.call_count, 1)
        self.assertEqual(self.engine.monitor()["total"]["runs"], 1)
        reads = [e for e in self.engine.store.file_events(fid) if e["action"] == "read"]
        self.assertEqual(len(reads), 1)
        self.assertEqual(reads[0]["model"], "tiny:1b")
        state = self.engine.store.state()
        jobs = [j for j in state["jobs"] if j["kind"] == "workflow"]
        self.assertEqual(sorted((j["model"], j["status"]) for j in jobs),
                         [("local", "done"), ("tiny:1b", "done")])
        labels = {e["action"] for e in state["events"] if e["job"] in {j["id"] for j in jobs}}
        self.assertTrue({"request", "read", "context", "model", "write", "destination"} <= labels, labels)
        self.assertTrue(any(e["action"] == "write" and e["asset"] == row["file_id"] for e in state["events"]))
        self.assertNotIn(marker, json.dumps(state))
        self.assertNotIn(marker, json.dumps(self.w.state()))
        self.assertEqual(row["result_status"], "available")
        self.engine.change("delete", {"kind": "file", "id": row["file_id"]})
        self.assertEqual(self.w.state()["runs"][0]["result_status"], "deleted")

    def test_draft_records_one_model_call(self):
        self.chat.return_value = json.dumps(dict(name="Read", trigger="manual",
                                                 steps=[dict(action="summarize")]))
        self.w.change("draft", {"prompt": "Summarize"})
        jobs = [j for j in self.engine.store.state()["jobs"] if j["kind"] == "workflow"]
        self.assertEqual([(j["model"], j["status"]) for j in jobs], [("tiny:1b", "done")])
        self.assertEqual(self.engine.monitor()["total"]["runs"], 1)

    def test_record_failure_prevents_the_model_call(self):
        rule = self.save(1)
        with patch.object(self.engine.store, "record", side_effect=OSError("disk full")):
            self.w.change("run", dict(id=rule["id"], input="sample"))
            self.settle()
        row, = self.runs()
        self.assertEqual(row["status"], "failed")
        self.assertIn("did not start", row["message"])
        self.chat.assert_not_called()


if __name__ == "__main__":
    unittest.main()
