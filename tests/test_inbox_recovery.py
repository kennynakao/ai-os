"""Inbox and worker failures with disposable files and no real desktop calls."""

from contextlib import suppress
import errno
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import desktop_actions, vault
from system.engine import Engine


class InboxRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "workspace"
        for stub in (
            patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=tmp.name + "/keys"),
            patch.object(desktop_actions, "available", return_value=True),
            patch.object(desktop_actions, "execute", return_value="Opened."),
        ):
            stub.start()
            self.addCleanup(stub.stop)
        self.open_service()

    def open_service(self):
        self.engine = Engine(self.home)
        self.hooks = self.engine.workflows
        self.addCleanup(self.hooks.close)

    def save_rule(self, trigger="file_saved", first=None):
        steps = [dict(action="save", name="copy.md")]
        if first:
            steps.insert(0, first)
        rule = dict(name="Copy", trigger=trigger, steps=steps, enabled=(trigger != "manual"))
        return self.hooks.change("save", {"workflow": rule})["workflow"]

    def runs(self):
        worker = self.hooks.worker
        if worker is not None and worker.ident is not None:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        return self.hooks.state()["runs"]

    def rescan(self):
        for _ in range(3):
            self.hooks.scan()
            self.runs()
        return self.runs()

    def test_restored_watcher_takes_baseline_before_reporting_ready(self):
        self.save_rule()
        self.hooks.close()
        (self.hooks.folder / "offline.md").write_text("Preexisting")
        self.open_service()
        # Delay the first background poll. A save directly after start() must
        # be distinguishable from a file that was there when the server started.
        with patch.object(self.hooks, "_watch", return_value=None):
            self.hooks.start()
            (self.hooks.folder / "online.md").write_text("New while running")
            rows = self.rescan()
        self.assertEqual([r["source"] for r in rows], ["online.md"])
        self.assertEqual(rows[0]["status"], "done")

    def test_failed_thread_start_does_not_strand_later_runs(self):
        rule = self.save_rule("manual")
        request = {"id": rule["id"], "input": "Try"}
        with patch.object(threading.Thread, "start", side_effect=RuntimeError("No worker")) as start:
            with suppress(RuntimeError, ValueError, OSError):
                self.hooks.change("run", request)
            start.assert_called()
        second = self.hooks.change("run", dict(request, input="Second"))
        rows = self.runs()
        self.assertFalse(self.hooks.live)
        self.assertFalse(any(r["status"] in ("queued", "running") for r in rows))
        row = next(r for r in rows if r["id"] == second["id"])
        self.assertEqual(row["status"], "done")
        self.assertEqual(self.engine.store.file(row["file_id"])["content"], "Second")

    def test_save_racing_an_open_waits_for_stability_and_runs_once(self):
        self.save_rule()
        path = self.hooks.folder / "changing.txt"
        path.write_text("Draft")
        self.hooks.scan()
        real_open = os.open
        changed = False

        def edit_before_open(name, *args, **kwargs):
            nonlocal changed
            if name == path.name and not changed:
                changed = True
                path.write_text("Newer version")
            return real_open(name, *args, **kwargs)

        with patch.object(os, "open", side_effect=edit_before_open):
            self.hooks.scan()
        self.assertTrue(changed)
        self.assertEqual(self.runs(), [])
        row, = self.rescan()
        self.assertEqual(self.engine.store.file(row["file_id"])["content"], "Newer version")

    def test_inbox_recovers_a_file_if_enqueuing_fails_on_disk_full(self):
        self.save_rule()
        (self.hooks.folder / "note.md").write_text("Recover me")
        self.hooks.scan()
        with patch.object(vault.os, "replace", side_effect=OSError(errno.ENOSPC, "Full")) as save:
            with suppress(OSError, RuntimeError, ValueError):
                self.hooks.scan()
            save.assert_called()
        row, = self.rescan()
        self.assertEqual(row["status"], "done")
        self.assertEqual(self.engine.store.file(row["file_id"])["content"], "Recover me")

    def test_deleting_an_input_cannot_recreate_it_after_later_approval(self):
        self.save_rule("file_imported", dict(action="open_app", app="editor"))
        source = self.engine.change("upload", {"name": "note.md", "content": "Personal"})
        pending, = self.runs()
        self.assertEqual(pending["status"], "approval")
        try:
            self.engine.change("delete", dict(source, kind="file"))
        except ValueError:
            # The source can remain locked for the lifetime of the run.
            self.assertEqual(self.engine.store.file(source["id"])["content"], "Personal")
            self.hooks.change("stop", {"id": pending["id"]})
            self.engine.change("delete", dict(source, kind="file"))
        else:
            # If deletion succeeded, the outstanding grant must be unusable.
            with self.assertRaises(ValueError):
                self.hooks.change("approve", {"id": pending["id"], "token": pending["token"]})
        self.runs()
        self.assertFalse(self.engine.store.state()["files"])
