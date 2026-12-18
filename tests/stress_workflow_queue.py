"""Run python3 -B tests/stress_workflow_queue.py to stress the actual inbox limit offline."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from system import workflows
from system.engine import Engine


class InboxBurst(unittest.TestCase):
    def test_multirule_saturation_and_reopen(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        env = patch.dict(os.environ, HOME=str(home), AIOS_GUEST="0", AIOS_OFFLINE="1",
                         AIOS_KEY_DIR=str(home / "keys"))
        env.start()
        self.addCleanup(env.stop)
        engine = Engine(home / "workspace")
        queue = engine.workflows
        self.addCleanup(queue.close)
        names = ["one.md", "two.md", "three.md"]
        for name in names:
            rule = dict(workflows.templates()[0], name=name, enabled=True,
                        steps=[dict(action="save", name=name)])
            queue.change("save", {"workflow": rule})

        count = 24
        barrier = threading.Barrier(count, timeout=10)
        marker = "synthetic-private-inbox-"

        def submit(index):
            content = marker + str(index)
            barrier.wait()
            try:
                result = queue.change("inbox", dict(name="input.py", content=content))
            except ValueError as error:
                self.assertIn("queue is full", str(error))
                return None
            self.assertEqual(len(result["runs"]), len(names))
            return content, result["runs"]

        # Hold only the consumer. Contenders still race for the real engine lock.
        release = threading.Event()
        drain = queue._drain_queue

        def gated():
            release.wait(30)
            drain()

        start = time.monotonic()
        with patch.object(queue, "_drain_queue", gated):
            try:
                with ThreadPoolExecutor(max_workers=count) as pool:
                    accepted = [item for item in pool.map(submit, range(count)) if item]
                self.assertEqual(len(accepted), workflows.MAX_LIVE // len(names))
                expected_ids = {rid for _, ids in accepted for rid in ids}
                self.assertEqual(len(expected_ids), len(accepted) * len(names))
                self.assertEqual(set(queue.live), expected_ids)
                self.assertEqual({r["id"] for r in queue.state()["runs"]}, expected_ids)
                worker = queue.worker
            finally:
                release.set()
        admitted = time.monotonic()
        worker.join(60)
        self.assertFalse(worker.is_alive())
        self.assertFalse(queue.live)
        self.assertTrue(all(r["status"] == "done" for r in queue.state()["runs"]))
        drained = time.monotonic()
        queue.close()
        self.assertNotIn(marker.encode(), engine.store.db.read_bytes())
        reopened = Engine(home / "workspace")
        self.addCleanup(reopened.workflows.close)
        with reopened.store.connect() as db:
            outputs = Counter(tuple(row) for row in db.execute("SELECT name, content FROM files"))
        self.assertEqual(outputs, Counter((name, content) for content, _ in accepted for name in names))
        print(f"{len(accepted)}/{count} accepted, {sum(outputs.values())} outputs verified, "
              f"admission {admitted - start:.3f}s, drain {drained - admitted:.3f}s")


if __name__ == "__main__":
    unittest.main()
