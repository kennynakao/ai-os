"""Workflow visibility under load and after an interrupted encrypted write."""

from contextlib import suppress
import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from system import desktop_actions, vault
from system.engine import Engine


class WorkflowActivityRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for stub in (
            patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=tmp.name + "/keys"),
            patch.object(desktop_actions, "available", return_value=True),
            patch.object(desktop_actions, "execute", return_value="Opened."),
        ):
            stub.start()
            self.addCleanup(stub.stop)
        self.engine = Engine(Path(tmp.name) / "workspace")
        self.hooks = self.engine.workflows
        self.addCleanup(self.hooks.close)

    def rule(self, trigger="manual", save=False):
        steps = [dict(action="save", name="result.md")] if save else [dict(action="open_app", app="editor")]
        rule = dict(name="Sample", trigger=trigger, steps=steps, enabled=(trigger != "manual"))
        return self.hooks.change("save", {"workflow": rule})["workflow"]

    def runs(self):
        worker = self.hooks.worker
        if worker:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        return self.hooks.state()["runs"]

    def test_all_pending_decisions_remain_accessible_beyond_recent_history(self):
        self.rule("file_saved")
        for i in range(43):
            (self.hooks.folder / f"test-{i}.md").write_text("input")
        self.hooks.scan()
        self.hooks.scan()
        pending = {r["id"] for r in self.runs() if r["status"] == "approval" and r.get("token")}
        self.assertTrue(pending)
        self.assertEqual(set(self.hooks.live), pending)

    def test_stop_after_disk_full_leaves_no_orphaned_approval(self):
        rule = self.rule()
        ref = self.hooks.change("run", {"id": rule["id"], "revision": rule["revision"]})
        self.assertEqual(self.runs()[0]["status"], "approval")
        with patch.object(vault.os, "replace", side_effect=OSError(errno.ENOSPC, "Full")) as save:
            with suppress(RuntimeError, ValueError, OSError):
                self.hooks.change("stop", ref)
            save.assert_called()
        self.assertFalse(self.hooks.live)
        row, = self.runs()
        self.assertEqual(row["status"], "stopped")
        self.assertNotIn("token", row)

    def test_workflow_cannot_leave_a_permanently_running_activity_after_write_failure(self):
        rule = self.rule(save=True)
        finish = self.engine.store.finish

        def fail_when_finishing(*args, **kwargs):
            with patch.object(vault.os, "replace", side_effect=OSError(errno.ENOSPC, "Full")):
                return finish(*args, **kwargs)

        with patch.object(self.engine.store, "finish", side_effect=fail_when_finishing) as save:
            self.hooks.change("run", {"id": rule["id"], "revision": rule["revision"], "input":"work"})
            self.runs()
            save.assert_called()
        self.runs()
        items = self.engine.store.state()["jobs"]
        self.assertFalse(any(j["status"] == "running" for j in items))
