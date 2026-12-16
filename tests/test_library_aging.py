"""Current downloads and model choices must survive delayed refreshes and busy workspaces."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import helper_setup as setup, providers
from system.engine import Engine
from system.store import uid


class LibraryAging(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        env = patch.dict(os.environ, AIOS_GUEST="0", HOME=str(home), AIOS_KEY_DIR=str(home / "keys"))
        env.start()
        self.addCleanup(env.stop)
        for guard in (
            patch.object(providers._http, "open", side_effect=AssertionError),
            patch.object(setup, "DOWNLOADS", setup.Downloads()),
            patch("system.compute.hardware", return_value=dict(cpu_count=4, ram_total=8 << 30,
                  ram_available=6 << 30, thermal="nominal", temp_c=None, source="test")),
        ):
            guard.start()
            self.addCleanup(guard.stop)
        self.engine = Engine(home / "data")
        self.addCleanup(self.engine.workflows.close)
        self.empty = dict(models=[], online=True, cloud=[])
        self.fresh = dict(models=[dict(name=setup.MODEL, size=523000000, loaded=False)],
                          online=True, cloud=[])

    def test_late_inventory_response_does_not_replace_newer_snapshot(self):
        started, release = threading.Event(), threading.Event()

        def delayed():
            if started.is_set():
                return self.fresh
            started.set()
            release.wait(5)
            return self.empty

        with patch.object(providers, "inventory", side_effect=delayed), ThreadPoolExecutor(2) as pool:
            early = pool.submit(self.engine.inventory, True)
            self.assertTrue(started.wait(2))
            try:
                late = pool.submit(self.engine.inventory, True)
                self.assertEqual(late.result(timeout=2), self.fresh)
            finally:
                release.set()
            self.assertEqual(early.result(timeout=2), self.fresh)
            self.assertEqual(self.engine.inventory(), self.fresh)

    def test_refresh_in_flight_at_install_does_not_hide_installed_model(self):
        started, release = threading.Event(), threading.Event()

        def delayed():
            if started.is_set():
                return self.fresh
            started.set()
            release.wait(5)
            return self.empty

        def inline(job):
            self.engine._run(job, self.engine.active[job])

        with patch.object(providers, "inventory", side_effect=delayed), ThreadPoolExecutor(1) as pool, \
                patch.object(self.engine, "_start", side_effect=inline), \
                patch.object(providers, "pull"), patch.object(providers, "_check_local"), \
                patch.object(setup, "_free", return_value=setup.MIN_FREE):
            early = pool.submit(self.engine.inventory, True)
            self.assertTrue(started.wait(2))
            try:
                self.engine.pull(setup.MODEL)
            finally:
                release.set()
                early.result(timeout=2)
            self.assertEqual(self.engine.inventory(), self.fresh)

    def test_older_chat_and_download_still_offer_stop_after_201_jobs(self):
        with patch.object(self.engine, "_start"), patch.object(self.engine, "inventory", return_value=self.fresh):
            download = self.engine.pull("small:1b")["id"]
            chat = self.engine.submit({"model": setup.MODEL, "prompt": "Hello"})["id"]
            store = self.engine.store
            with store.batch():
                for _ in range(201):
                    store.update(store.new_job(uid(), "Review", "workflow", "workflow"), "done")
            state = self.engine.state()
            current = {row["id"] for row in state["jobs"] if row["status"] == "running"}
            self.assertEqual({download, chat}, current)
            self.assertIn(chat, [event["job"] for event in state["events"]])
            for job in current:
                self.engine.control(job, "stop")
                self.assertTrue(self.engine.active[job]["stop"].is_set())
            self.assertEqual({row["id"] for row in self.engine.state()["jobs"]
                              if row["status"] == "stopping"}, current)
