"""Local inference telemetry with a loopback server and simulated providers."""
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import providers
from system.__main__ import Handler
from system.engine import Engine
from system.store import uid


HARDWARE = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                thermal="nominal", temp_c=None, source="Mac relay · macOS thermal state")
MODEL = "local:1b"
EMPTY = {"runs": 0, "prompt": 0, "tokens": 0}


class MonitorTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.engine = Engine(home.name)
        self.engine.inventory = lambda: dict(
            online=True, models=[dict(name=MODEL, loaded=True, size=400_000_000)], cloud=["openai"]
        )
        self.engine._start = lambda job: self.engine._run(job, self.engine.active[job])
        sensor = patch("system.compute.hardware", return_value=dict(HARDWARE, path="/private"))
        sensor.start()
        self.addCleanup(sensor.stop)

    def local_reply(self, stream, **counts):
        self.engine.store.set_prefs(stream, "off")
        parts = [
            dict(message={"thinking": "private thoughts"}),
            dict(message={"content": "private answer"}),
        ] if stream else []
        parts.append(dict(message={"content": "private final"}, done=True, **counts))
        response = io.BytesIO(b"\n".join(json.dumps(x).encode() for x in parts))
        with patch.object(providers, "_check_local", return_value={}), \
                patch.object(providers, "_open", return_value=response):
            return self.engine.submit(dict(prompt="private question"))

    def test_metrics_stream_and_buffered_replies_restart_and_delete(self):
        first = self.local_reply(True, prompt_eval_count=3, eval_count=7,
                                 eval_duration=2_000_000_000, load_duration=125_000_000)
        self.local_reply(False, prompt_eval_count=11, eval_count=5, eval_duration=1_000_000_000)
        snapshot = self.engine.monitor()
        self.assertEqual(snapshot["hardware"], HARDWARE)
        self.assertEqual(snapshot["state"], "idle")
        for field in ("model", "elapsed_s", "streaming"):
            self.assertIsNone(snapshot[field])
        self.assertEqual(snapshot["total"], dict(runs=2, prompt=14, tokens=12))
        latest, previous = snapshot["recent"]
        self.assertEqual(set(previous), {"model", "finished", "prompt", "tokens", "tps", "load_s", "ttft_s"})
        self.assertGreaterEqual(latest["finished"], previous["finished"])
        self.assertEqual(latest["tps"], 5)
        self.assertIsNone(latest["ttft_s"])
        self.assertIsNone(latest["load_s"])
        self.assertGreaterEqual(previous["ttft_s"], 0)
        self.assertEqual(previous["tps"], 3.5)
        self.assertEqual(previous["load_s"], 0.125)
        self.assertEqual(previous["model"], MODEL)
        self.assertNotIn("private", json.dumps(snapshot))
        self.assertNotIn(first["id"], json.dumps(snapshot))
        restarted = Engine(self.engine.store.home)
        self.assertEqual(restarted.monitor(), snapshot)
        restarted.change("delete", dict(kind="chat", id=first["chat"]))
        self.assertEqual(restarted.monitor()["recent"], [latest])
        self.assertEqual(restarted.monitor()["total"], dict(runs=1, prompt=11, tokens=5))

    def test_idle_running_stopping_and_cancelled(self):
        # Delay dispatch to make both intermediate states deterministic.
        self.engine._start = lambda job: None
        self.assertEqual(self.engine.monitor()["total"], EMPTY)
        mark = self.engine.store.revision
        job = self.engine.submit(dict(prompt="secret question"))["id"]
        active = self.engine.monitor()
        self.assertEqual(active["state"], "running")
        self.assertEqual(active["model"], MODEL)
        self.assertIs(active["streaming"], True)
        self.assertGreaterEqual(active["elapsed_s"], 0)
        self.assertNotIn("secret", json.dumps(active))
        self.assertNotIn(job, json.dumps(active))
        self.assertNotEqual(mark, self.engine.store.revision)
        self.engine.control(job, "stop")
        self.assertEqual(self.engine.monitor()["state"], "stopping")
        self.engine._run(job, self.engine.active[job])
        self.assertEqual(self.engine.monitor()["state"], "idle")
        self.assertEqual(self.engine.monitor()["total"], EMPTY)

    def test_loopback_endpoint_is_guarded_and_contains_only_status(self):
        self.local_reply(True, eval_count=7, eval_duration=1_000_000_000)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        server.engine = self.engine
        worker = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.shutdown)

        def get(status, **headers):
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=5)) as client:
                client.request("GET", "/api/monitor", headers=headers)
                response = client.getresponse()
                self.assertEqual(response.status, status)
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                body = response.read()
                self.assertNotIn(b"private", body)
                return json.loads(body)

        headers = {"X-AIOS": "workspace"}
        get(403)
        get(403, Origin="https://external.invalid", **headers)
        get(403, Host="external.invalid", **headers)
        self.assertEqual(get(200, **headers), self.engine.monitor())

    def test_unchanged_display_polls_skip_storage_and_return_independent_results(self):
        self.local_reply(False, eval_count=7)
        first = self.engine.monitor()
        first["total"]["tokens"] = 51
        first["recent"][0]["tokens"] = 51
        with patch.object(self.engine.store, "local_usage", side_effect=AssertionError):
            second = self.engine.monitor()
        self.assertEqual(second["total"]["tokens"], 7)
        self.assertEqual(second["recent"][0]["tokens"], 7)
        self.local_reply(False, eval_count=3)
        self.assertEqual(self.engine.monitor()["total"]["tokens"], 10)

    def test_excludes_files_downloads_cloud_and_failed_requests(self):
        store = self.engine.store
        fid = store.upload("secret.txt", "secret material")
        self.engine.submit(dict(prompt="secret", files=[fid], model="search"))
        store.set_prefs(True, "ask")
        job = self.engine.submit(dict(prompt="secret", model="openai"))["id"]
        self.assertEqual(self.engine.monitor()["state"], "idle")
        with patch.object(providers, "chat", return_value="secret cloud answer"):
            self.engine.control(job, "approve", self.engine.review(job)["digest"])
        with patch.object(providers, "pull"):
            self.engine.pull("other")
        with patch.object(providers, "chat", side_effect=providers.ProviderError("secret error")):
            self.engine.submit(dict(prompt="secret", model=MODEL))
        with patch.object(providers, "inventory", side_effect=AssertionError), \
                patch.object(store, "state", side_effect=AssertionError):
            snapshot = self.engine.monitor()
        self.assertNotIn("secret", json.dumps(snapshot))
        self.assertEqual(snapshot["recent"], [])
        self.assertEqual(snapshot["total"], EMPTY)

    def test_malformed_or_absent_metrics_do_not_fail_answer(self):
        self.local_reply(False, eval_count=True, eval_duration=0,
                         prompt_eval_count=2**100, load_duration=-1)
        snapshot = self.engine.monitor()
        self.assertEqual(snapshot["total"], dict(runs=1, prompt=0, tokens=0))
        for key in ("prompt", "tokens", "tps", "load_s", "ttft_s"):
            self.assertIsNone(snapshot["recent"][0][key])

    def test_history_limit_and_transaction_rollback(self):
        store = self.engine.store
        for i in range(21):
            job = store.new_job(uid(), "private", MODEL)
            store.update(job, "done", answer="original", usage=dict(tokens=i, prompt=1))
        # Duplicate telemetry would violate the key. The answer must roll back as well.
        with self.assertRaises(sqlite3.IntegrityError):
            store.update(job, "done", answer="replacement", usage={})
        with store.connect() as db:
            self.assertEqual(db.execute("SELECT answer FROM jobs WHERE id=?", (job,)).fetchone()[0],
                             "original")
        revision = store.revision
        snapshot = self.engine.monitor()
        self.assertEqual(store.revision, revision)
        self.assertEqual(snapshot["total"], dict(runs=21, prompt=21, tokens=210))
        self.assertEqual([r["tokens"] for r in snapshot["recent"]], list(range(20, 0, -1)))
