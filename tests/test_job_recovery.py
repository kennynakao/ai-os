"""Offline fault injection at job admission, startup, and vault publication."""

import errno
import os
import tempfile
import threading
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

from system import providers, vault
from system.engine import Engine
from system.store import uid


class JobRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        inventory = dict(online=True, cloud=["openai"],
                         models=[dict(name="test:1b", loaded=False, size=10)])
        hardware = dict(cpu_count=8, thermal="nominal", ram_total=16 << 30,
                        ram_available=8 << 30)
        for stub in (
            patch.dict(os.environ, AIOS_KEY_DIR=str(root / "keys"), AIOS_GUEST="0"),
            patch.object(providers, "inventory", return_value=inventory),
            patch("system.compute.hardware", return_value=hardware),
        ):
            stub.start()
            self.addCleanup(stub.stop)
        self.engine = Engine(root / "data")
        self.addCleanup(self.engine.workflows.close)

    def test_failed_cloud_approval_can_be_declined_after_space_returns(self):
        engine = self.engine
        engine.change("settings", {"cloud": "ask", "stream": True})
        ref = engine.submit({"model": "openai", "prompt": "Check draft"})
        ref["digest"] = engine.review(ref["id"])["digest"]
        with patch.object(providers, "chat") as send:
            with patch.object(vault.os, "replace", side_effect=OSError(errno.ENOSPC, "full")) as save:
                with suppress(OSError, ValueError, RuntimeError):
                    engine.change("approve", ref)
                save.assert_called()
            # Recovery may leave an actionable review or fail the job outright.
            if ref["id"] in engine.active:
                engine.change("stop", ref)
            send.assert_not_called()
            self.assertNotIn(ref["id"], engine.active)
            turn, = engine.messages(ref["chat"])
            self.assertIn(turn["status"], ("failed", "stopped", "interrupted"))
            self.assertFalse(any(e["action"] in ("allow", "attempt") for e in turn["events"]))

    def test_worker_start_failure_releases_chat_and_download(self):
        with patch.object(providers, "chat") as chat, patch.object(providers, "pull") as pull:
            for action, body in (("submit", {"prompt": "Local only", "model": "test:1b"}),
                                 ("pull", {"model": "test:2b"})):
                with self.subTest(action=action):
                    with patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")) as start:
                        with suppress(RuntimeError, ValueError, OSError):
                            self.engine.change(action, body)
                        start.assert_called()
                    self.assertFalse(self.engine.active)
                    for job in self.engine.store.state()["jobs"]:
                        self.assertIn(job["status"], ("failed", "stopped", "interrupted"))
            chat.assert_not_called()
            pull.assert_not_called()

    def test_directory_sync_failure_invalidates_cached_turn_after_publish(self):
        store = self.engine.store
        chat = uid()
        job = store.new_job(chat, "Question", "test:1b")
        before = self.engine.sync({"chat": chat})
        with patch.object(vault, "_sync_dir", side_effect=OSError(errno.EIO, "directory sync")) as sync:
            with suppress(OSError, RuntimeError):
                store.update(job, "done", answer="Saved answer", usage={"tokens": 2})
            sync.assert_called()
        # Rename has already published the new snapshot, even if durability is uncertain.
        self.assertEqual(store.messages(chat)[0]["answer"], "Saved answer")
        after = self.engine.sync({"chat": chat, "since": before["revision"]})
        self.assertNotEqual(before["revision"], after["revision"])
        self.assertEqual(after["turns"][0]["answer"], "Saved answer")
        self.assertEqual(store.local_usage()["total"]["runs"], 1)
