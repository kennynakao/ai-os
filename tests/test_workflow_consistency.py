"""Edge cases discovered in follow-up audit. Every provider and desktop app is fake."""
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from system import vault
from system.engine import Engine


class WorkflowConsistencyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        env = patch.dict(os.environ, AIOS_GUEST="0", AIOS_KEY_DIR=str(self.home/"keys"))
        env.start()
        self.addCleanup(env.stop)
        inventory = {"models": [dict(name="tiny:1b", size=100 << 20, loaded=True)],
                     "online": True, "cloud": []}
        hw = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                  thermal="nominal", source="test", temp_c=None)
        for name, value in (("compute.hardware", hw), ("providers.inventory", inventory),
                            ("providers.chat", "Review"), ("desktop_actions.available", False),
                            ("desktop_actions.execute", "Opened.")):
            fake = patch("system.workflows." + name, return_value=value)
            setattr(self, name.split(".")[-1], fake.start())
            self.addCleanup(fake.stop)
        self.engine = Engine(self.home/"data")
        self.w = self.engine.workflows
        self.addCleanup(self.w.close)

    def save(self, index=0, **fields):
        rule = dict(self.w.state()["templates"][index], **fields)
        return self.w.change("save", {"workflow": rule})["workflow"]

    def runs(self):
        worker = self.w.worker
        if worker:
            worker.join(5)
            self.assertFalse(worker.is_alive())
        return self.w.state()["runs"]

    def test_inbox_failure_does_not_partially_dispatch(self):
        # Inbox is a single UI action. A failed second enqueue must not leave
        # a partial submission that gets duplicated on a retry.
        for n in range(2):
            self.save(enabled=True, name=f"Copy {n}",steps=[dict(action="save",name=f"{n}.md")])
        publish = vault._write
        writes = []
        def flaky(*args):
            writes.append(1)
            if len(writes)==2:
                raise OSError("disk full")
            return publish(*args)
        body = {"name":"file.py","content":"test"}
        with self.w.lock, patch.object(vault, "_write", side_effect=flaky):
            try:
                self.w.change("inbox", body)
            except (ValueError,OSError,RuntimeError):
                failed=True
            else:
                failed=False
        if failed:
            first=self.runs()
            self.w.change("inbox", body)
        else:
            first=[]
        final=self.runs()
        names=[r["name"] for r in final if r["status"]=="done"]
        self.assertEqual(sorted(names),["Copy 0","Copy 1"],(first,final))

    def test_stop_runs_and_delete_during_model_call(self):
        started, unblock = threading.Event(), threading.Event()
        def slow(*args, **kw):
            started.set()
            unblock.wait(5)
            return "late result"
        self.chat.side_effect=slow
        self.save(1, enabled=True)
        fid=self.engine.change("upload", {"name":"private.md","content":"test"})["id"]
        try:
            self.assertTrue(started.wait(3))
            result=self.engine.change("workflow/release",{"file_id":fid})
            self.assertEqual(result["stopped"],1)
            self.engine.change("delete",{"kind":"file","id":fid})
        finally:
            unblock.set()
            runs=self.runs()
        self.assertEqual([r["status"] for r in runs],["stopped"])
        self.assertEqual(self.engine.store.state()["files"],[])

    def test_watch_in_place_update_preserves_mtime(self):
        self.save(enabled=True)
        source=self.w.folder/"file.py"
        source.write_text("old")
        self.w.scan()
        self.w.scan()
        self.assertEqual(len(self.runs()),1)
        previous=source.stat()
        with source.open("r+b") as f:
            f.write(b"new")
        os.utime(source, ns=(previous.st_atime_ns,previous.st_mtime_ns))
        self.w.scan()
        self.w.scan()
        self.w.scan()
        self.assertEqual(len(self.runs()),2)
        self.assertIn("new",self.chat.call_args.args[1][0]["content"])
