"""Exercise the real HTTP handler, router, workers, and SQLite storage offline."""

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
import queue
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import providers
from system.__main__ import Handler
from system.engine import Engine
from system.router import LOCAL_LIMIT
from system.store import uid


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        sensor = patch("system.compute.hardware", return_value=dict(
            cpu_count=8, ram_total=16 << 30, ram_available=8 << 30,
            thermal="nominal", temp_c=None, source="test"))
        sensor.start()
        self.addCleanup(sensor.stop)
        self.catalog = {"online": True, "models": [], "cloud": ["openai", "anthropic"]}
        for name, result in (
            ("inventory", self.catalog),
            ("chat", "Successful reply"),
            ("pull", None),
        ):
            stub = patch.object(providers, name, return_value=result)
            setattr(self, name, stub.start())
            self.addCleanup(stub.stop)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(self.server.server_close)
        self.port = self.server.server_port
        self.host = "127.0.0.1:%s" % self.port
        self.restart()
        self.listener = threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        )
        self.listener.start()
        self.addCleanup(self.listener.join, 5)
        self.addCleanup(self.server.shutdown)

    def restart(self):
        self.engine = self.server.engine = Engine(self.home)
        # Synchronize on actual worker completion, never a guessed sleep interval.
        completed = self.completed = queue.Queue()
        run = self.engine._run

        def observe(job, work):
            run(job, work)
            completed.put(job)

        self.engine._run = observe

    def request(self, endpoint, body=None, status=200, workspace=True, **headers):
        headers.setdefault("Host", self.host)
        if workspace:
            headers["X-AIOS"] = "workspace"
        if body is not None:
            headers.setdefault("Content-Type", "application/json")
        data = json.dumps(body).encode() if body is not None else None
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            client.request(
                "POST" if data else "GET", "/api/" + endpoint, body=data, headers=headers
            )
            response = client.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, status, (endpoint, result))
            return result
        finally:
            client.close()

    def use_local(self):
        self.catalog["models"] = [
            {"name": "small:1b", "size": 10, "loaded": False},
            {"name": "ready:2b", "size": 20, "loaded": True},
        ]

    def upload(self, name, content):
        return self.request("upload", {"name": name, "content": content})["id"]

    def job(self, ref):
        return next(j for j in self.request("state")["jobs"] if j["id"] == ref["id"])

    def wait(self, ref, status="done"):
        self.assertEqual(self.completed.get(timeout=5), ref["id"])
        self.assertEqual(self.job(ref)["status"], status)

    def test_stale_turn_error_is_actionable_over_http(self):
        fid = self.upload("test.txt", "a sapphire")
        first = self.request("submit", {"prompt": "sapphire", "files": [fid]})
        self.wait(first)
        payload = dict(prompt="sapphire", files=[fid], expected_last_turn=first["id"], chat=first["chat"])
        self.wait(self.request("submit", payload))
        err = self.request("submit", payload, status=400)
        self.assertEqual(err["code"], "stale_turn")
        self.assertEqual(len(self.request("messages/" + first["chat"])), 2)

    def test_offline_search_trace_restart_and_deletion(self):
        self.catalog["online"] = False
        fid = self.upload("lab.txt", "Overview\nThe instrument uses a sapphire window.")
        job = self.request("submit", {"prompt": "sapphire", "files": [fid, fid]})
        self.wait(job)
        self.assertEqual(self.job(job)["model"], "search")
        state = self.request("state")
        self.assertNotIn("sapphire window", json.dumps(state))
        self.assertNotIn("content", state["files"][0])
        record = self.request("file/" + fid)
        self.assertEqual([e["action"] for e in record["events"]], ["read"])
        self.assertEqual(record["events"][0]["job"], job["id"])
        self.assertEqual([e["action"] for e in state["events"]], ["route", "read", "tool", "write"])
        self.restart()
        answer = self.request("messages/" + job["chat"])[0]["answer"]
        self.assertIn("L2  The instrument uses a sapphire window.", answer)
        self.request("delete", {"kind": "chat", "id": job["chat"]})
        self.assertEqual(self.request("file/" + fid)["events"], [])
        self.request("delete", {"kind": "file", "id": fid})
        self.request("file/" + fid, status=400)
        self.assertEqual(self.request("state")["files"], [])
        self.chat.assert_not_called()

    def test_server_boundary_for_local_and_tunnel_origins(self):
        self.assertEqual(self.request("health", workspace=False)["app"], "ai-os")
        self.request("state", workspace=False, status=403)
        self.request("state", Host="not-local.invalid", status=403)
        self.request("state", Origin="https://not-local.invalid", status=403)
        settings = {"cloud": "ask", "stream": False}
        self.request("settings", settings, Origin="null", status=403)
        self.request("settings", settings, Origin="http://localhost:4321", status=403)
        self.request("settings", settings, workspace=False, status=403)
        self.request("settings", settings, status=400, **{"Content-Type": "text/plain"})
        self.assertEqual(self.request("state")["prefs"], {"cloud": "off", "stream": True})
        self.request("settings", settings, Host="127.0.0.1:8766", Origin="http://127.0.0.1:8766")
        self.assertEqual(self.request("state")["prefs"], settings)

    def test_explicit_cloud_is_one_shot_and_only_sees_reviewed_material(self):
        self.use_local()
        old = self.upload("private.txt", "Unrelated contents")
        selected = self.upload("selected.txt", "Share just this")
        first = self.request("submit", {"prompt": "Private question", "files": [old]})
        self.wait(first)
        self.assertEqual(self.chat.call_args.args[0], "ready:2b")
        self.chat.reset_mock()
        body = {
            "prompt": "Summarize",
            "model": "anthropic",
            "chat": first["chat"],
            "files": [selected],
        }
        self.request("submit", body, status=400)
        self.request("settings", {"cloud": "ask", "stream": False})
        pending = self.request("submit", body)
        self.assertEqual(self.job(pending)["status"], "approval")
        self.assertNotIn("review", self.job(pending))
        self.assertNotIn("Share just this", json.dumps(self.request("state")))
        opened = self.request("review", {"id": pending["id"]})
        review = {"review": opened["message"]}
        self.assertEqual((opened["model"], opened["provider_model"]),
                         ("anthropic", providers.cloud_model("anthropic")))
        self.assertIn("Share just this", review["review"])
        self.assertNotIn("Private question", review["review"])
        self.assertNotIn("Unrelated contents", review["review"])
        self.assertNotIn("Successful reply", review["review"])
        self.request("delete", {"kind": "file", "id": selected}, status=400)
        self.request("submit", body, status=400)
        self.request("approve", pending, status=400)  # No digest: fails closed.
        self.chat.assert_not_called()
        opened = self.request("review", {"id": pending["id"]})
        self.request("approve", {"id": pending["id"], "files": [old], "prompt": "Replacement",
                                 "digest": opened["digest"]})
        self.wait(pending)
        self.request("approve", dict(pending, digest=opened["digest"]), status=400)
        self.chat.assert_called_once()
        self.assertEqual(
            self.chat.call_args.args[:3],
            ("anthropic", [{"role": "user", "content": review["review"]}], False),
        )
        self.assertEqual(
            [e["action"] for e in self.request("file/" + selected)["events"]], ["outbound", "read"]
        )
        self.assertEqual([e["action"] for e in self.request("file/" + old)["events"]], ["read"])

    def test_cancel_approval_and_disable_cloud(self):
        self.request("settings", {"cloud": "ask", "stream": True})
        declined = self.request("submit", {"prompt": "Decline me"})
        self.request("stop", declined)
        self.assertEqual(self.job(declined)["status"], "stopped")
        self.request("approve", declined, status=400)
        revoked = self.request("submit", {"prompt": "Revoke me"})
        self.request("settings", {"cloud": "off", "stream": True})
        self.request("approve", revoked, status=400)
        self.assertEqual(self.job(revoked)["status"], "stopped")
        self.chat.assert_not_called()

    def test_restart_never_replays_or_approves_orphaned_work(self):
        settings = {"cloud": "ask", "stream": False}
        self.request("settings", settings)
        pending = self.request("submit", {"prompt": "Wait"})
        store = self.engine.store
        for status in ("queued", "running", "stopping"):
            store.update(store.new_job(uid(), "Work", "test"), status)
        self.restart()
        state = self.request("state")
        self.assertEqual(state["prefs"], settings)
        self.assertEqual([job["status"] for job in state["jobs"]], ["interrupted"] * 4)
        self.request("approve", pending, status=400)
        self.chat.assert_not_called()

    def test_auto_long_text_prompts_but_local_pin_stays_local(self):
        self.use_local()
        self.request("settings", {"cloud": "ask", "stream": True})
        fid = self.upload("notes.txt", "filler\n" * (LOCAL_LIMIT // 7 + 1) + "sapphire result")
        body = {"prompt": "sapphire", "files": [fid]}
        pending = self.request("submit", body)
        self.assertEqual(self.job(pending)["status"], "approval")
        self.chat.assert_not_called()
        self.request("stop", pending)
        local = self.request("submit", dict(body, model="small:1b"))
        self.wait(local)
        self.assertEqual(self.chat.call_args.args[0], "small:1b")
        text = self.chat.call_args.args[1][0]["content"]
        self.assertIn("sapphire result", text)
        self.assertLess(text.count("filler"), LOCAL_LIMIT // 7)
        self.chat.assert_called_once()

    def test_stop_while_streaming_keeps_partial_text_out_of_history(self):
        self.use_local()
        entered, release = threading.Event(), threading.Event()

        def blocked(model, messages, stream, emit, cancel, **kwargs):
            emit("partial")
            entered.set()
            if not release.wait(5):
                raise AssertionError("Test harness did not release worker")
            return "late completion"

        self.chat.side_effect = blocked
        ref = self.request("submit", {"prompt": "Start a long job"})
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(self.request("messages/" + ref["chat"])[0]["answer"], "partial")
            self.request("stop", ref)
            self.assertEqual(self.job(ref)["status"], "stopping")
        finally:
            release.set()
        self.wait(ref, "stopped")
        self.assertEqual(self.request("messages/" + ref["chat"])[0]["answer"], "partial")
        self.assertEqual(self.engine.store.history(ref["chat"]), [])

    def test_local_follow_up_keeps_history_without_reopening_old_files(self):
        self.use_local()
        fid = self.upload("private.txt", "specific document contents")
        ref = self.request("submit", {"prompt": "First question", "files": [fid]})
        self.wait(ref)
        initial_payload = self.chat.call_args.args[1][0]["content"]
        self.assertIn("specific document contents", initial_payload)
        follow_up = self.request("submit", {"prompt": "Continue", "chat": ref["chat"]})
        self.wait(follow_up)
        self.assertEqual(
            self.chat.call_args.args[1],
            [
                {"role": "user", "content": "First question"},
                {"role": "assistant", "content": "Successful reply"},
                {"role": "user", "content": "Continue"},
            ],
        )
        self.assertEqual(len(self.request("file/" + fid)["events"]), 1)

    def test_uncertain_cloud_delivery_does_not_retry_or_leak_errors(self):
        self.request("settings", {"cloud": "ask", "stream": True})
        self.chat.side_effect = RuntimeError("sensitive backend details")
        ref = self.request("submit", {"prompt": "One attempt", "model": "openai"})
        digest = self.request("review", ref)["digest"]
        self.request("approve", dict(ref, digest=digest))
        self.wait(ref, "failed")
        state = self.request("state")
        self.assertNotIn("sensitive backend details", json.dumps(state))
        events = [item["action"] for item in state["events"]]
        self.assertIn("attempt", events)
        self.assertIn("error", events)
        self.assertNotIn("received", events)
        self.request("approve", ref, status=400)
        self.chat.assert_called_once()

    def test_offline_and_malformed_requests(self):
        job = self.request("submit", {"prompt": "No local model"})
        self.wait(job, "failed")
        for payload in (
            {"prompt": ""},
            {"prompt": "x", "files": ["unknown"]},
            {"prompt": "question", "model": "missing"},
            {"prompt": "question", "model": "search"},
        ):
            self.request("submit", payload, status=400)
        for name, content in (("../secret", "abc"), ("bad.txt", "\0"), ("empty", " ")):
            self.request("upload", {"name": name, "content": content}, status=400)
        self.chat.assert_not_called()

    def test_download_and_refresh_use_local_backend(self):
        ref = self.request("pull", {"model": "small:1b"})
        self.wait(ref)
        self.assertEqual(self.pull.call_args.args[0], "small:1b")
        self.assertEqual(self.job(ref)["kind"], "download")
        self.request("refresh", {})
        self.inventory.assert_called()
        self.chat.assert_not_called()

    def test_chat_edits_order_restart_and_deletion(self):
        self.use_local()
        first = self.request("submit", {"prompt": "First question"})
        self.wait(first)
        other = self.request("submit", {"prompt": "Another conversation"})
        self.wait(other)
        cid = first["chat"]
        self.assertEqual(self.request("state")["chats"][0]["id"], other["chat"])
        self.assertEqual(self.request("chat", {"id": cid, "title": "  My notes  "}), {})
        self.request("chat", {"id": cid, "pinned": True})
        self.restart()
        saved, recent = self.request("state")["chats"]
        self.assertEqual(saved["id"], cid)
        self.assertEqual(saved["title"], "My notes")
        self.assertIs(saved["pinned"], True)
        self.assertIs(recent["pinned"], False)
        self.assertEqual(self.request("messages/" + cid)[0]["question"], "First question")
        self.request("chat", {"id": cid, "pinned": False})
        self.assertEqual(self.request("state")["chats"][1], dict(saved, pinned=False))
        self.request("chat", {"id": cid, "title": ""})
        follow = self.request("submit", {"chat": cid, "prompt": "Continue"})
        self.wait(follow)
        latest = self.request("state")["chats"][0]
        self.assertEqual(latest["title"], "First question")
        self.assertEqual(latest["count"], 2)
        self.assertEqual(latest["updated"], self.job(follow)["updated"])
        self.request("chat", {"id": cid, "title": "Private label", "pinned": True})
        self.request("delete", {"kind": "chat", "id": cid})
        self.request("chat", {"id": cid, "pinned": True}, status=400)
        self.assertEqual(self.request("messages/" + cid), [])
        self.assertEqual(self.request("state")["chats"], [recent])
        self.wait(self.request("submit", {"chat": cid, "prompt": "Fresh conversation"}))
        fresh = self.request("state")["chats"][0]
        self.assertEqual(fresh["title"], "Fresh conversation")
        self.assertIs(fresh["pinned"], False)

    def test_chat_metadata_validation_and_download_exclusion(self):
        store = self.engine.store
        chat, download = uid(), uid()
        store.new_job(chat, "hi", "test")
        store.new_job(download, "Install test", "test", "download")
        self.assertEqual([c["id"] for c in self.request("state")["chats"]], [chat])
        self.request("chat", {"id": chat, "title": "a" * 100})
        for body in (
            {}, {"title": "Need an id"}, {"id": chat}, {"id": uid(), "pinned": True},
            {"id": download, "title": "Not a chat"}, {"id": "invalid", "title": "Test"},
            {"id": chat, "pinned": 1}, {"id": chat, "pinned": "true"},
            {"id": chat, "pinned": None}, {"id": chat, "title": "two\nlines"},
            {"id": chat, "title": "bad\0name"}, {"id": chat, "title": "a" * 101},
            {"id": chat, "title": []}, {"id": chat, "title": None},
            {"id": chat, "title": "Rejected", "pinned": 0},
            {"id": chat, "title": "Rejected", "status": "done"},
        ):
            with self.subTest(body=body):
                self.request("chat", body, status=400)
        self.request("chat", {"id": chat, "pinned": True}, workspace=False, status=403)
        row = self.request("state")["chats"][0]
        self.assertEqual(row["title"], "a" * 100)
        self.assertIs(row["pinned"], False)

    def test_old_chats_retain_per_turn_harness_and_complete_event_history(self):
        self.use_local()
        fid = self.upload("notes.md", "These are my source notes.")
        initial = self.request(
            "submit", {"prompt": "x" * 110 + "hidden tail", "files": [fid], "harness": "research"}
        )
        self.wait(initial)
        cid = initial["chat"]
        follow = self.request("submit", {"chat": cid, "prompt": "Separate turn", "harness": "editor"})
        self.wait(follow)
        with self.engine.store.connect() as db:
            # Simulate opening a workspace predating chat metadata, with a full job feed.
            db.execute("DROP TABLE chat_prefs")
            db.executemany(
                """INSERT INTO jobs VALUES(?,?,?,'','test','done','',?,?,'chat')""",
                [(uid(), uid(), "Recent", 2e10 + i, 2e10 + i) for i in range(201)],
            )
        self.restart()
        state = self.request("state")
        self.assertEqual(len(state["jobs"]), 200)
        self.assertEqual(state["events"], [])
        self.assertEqual(len(state["chats"]), 202)
        summary = state["chats"][-1]
        self.assertEqual(set(summary), {"id", "title", "updated", "count", "pinned"})
        self.assertEqual((summary["id"], summary["title"], summary["count"]), (cid, "x" * 100, 2))
        for value in ["hidden tail", "Successful reply", "Separate turn", "my source notes"]:
            self.assertNotIn(value, json.dumps(state))
        turns = self.request("messages/" + cid)
        self.assertEqual([t["harness"] for t in turns], ["research", "editor"])
        for turn in turns:
            events = turn["events"]
            self.assertTrue(events)
            self.assertTrue(all(event["job"] == turn["id"] for event in events))
            self.assertEqual(events, sorted(events, key=lambda event: event["id"]))
        self.assertEqual([e["asset"] for e in turns[0]["events"] if e["action"] == "read"], [fid])
        self.assertNotIn(fid, json.dumps(turns[1]))
        self.request("chat", {"id": cid, "pinned": True})
        self.assertEqual(self.request("state")["chats"][0]["id"], cid)
