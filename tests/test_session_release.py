"""A previous server must not update a successor's encrypted workspace."""
from contextlib import ExitStack, redirect_stdout
import io
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from system import workflows
from system.engine import Engine
from system.store import Store
from system.vault import VaultError
import system.__main__ as main


class SessionReleaseTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.home = root / 'data'
        stack.enter_context(patch.dict(os.environ, AIOS_KEY_DIR=str(root / 'keys')))
        self.engine = Engine(self.home)
        self.old = self.engine.store
        self.hooks = self.engine.workflows

    def test_old_workflow_cannot_change_recovered_activity(self):
        entered, gate = threading.Event(), threading.Event()
        def delayed(*args, report, **kwargs):
            entered.set()
            if not gate.wait(15):
                raise RuntimeError('test gate timeout')
            report('tool', 'late metric')
            return 'late answer'

        hardware = dict(cpu_count=4, ram_total=8 << 30, ram_available=6 << 30,
                        thermal='nominal', source='test', temp_c=None)
        inventory = dict(models=[dict(name='tiny:1b', size=100 << 20, loaded=True)],
                         online=True, cloud=[])
        with patch.object(workflows.compute, 'hardware', return_value=hardware), \
                patch.object(workflows.providers, 'inventory', return_value=inventory), \
                patch.object(workflows.providers, 'chat', side_effect=delayed) as model:
            rule = dict(name='Example', trigger='manual', enabled=False, steps=[
                dict(action='summarize'), dict(action='save',name='never.md')])
            saved = self.hooks.change('save', dict(workflow=rule))['workflow']
            self.hooks.change('run', dict(id=saved['id'], input='sample'))
            worker = self.hooks.worker
            try:
                self.assertTrue(entered.wait(5))
                self.engine.closing.set()
                self.hooks.close()
                self.assertTrue(self.engine.shutdown(1))
                self.old.retire()
                successor = Store(self.home)
                before = successor.db.read_bytes()
            finally:
                gate.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(model.call_count, 1)
            with successor.connect() as db:
                self.assertEqual(db.execute("SELECT status FROM jobs").fetchone()[0], 'interrupted')
                self.assertEqual(db.execute("SELECT count(*) FROM files").fetchone()[0], 0)
                self.assertEqual(db.execute("SELECT count(*) FROM events WHERE label='late metric'").fetchone()[0], 0)
            self.assertEqual(successor.db.read_bytes(), before)

    def test_retire_inside_batch_rolls_back(self):
        before = self.old.db.read_bytes()
        with self.assertRaises(VaultError):
            with self.old.batch():
                self.old.upload('a.txt', 'first')
                self.old.retire()
        self.assertEqual(self.old.db.read_bytes(), before)
        self.old.retire()
        with self.assertRaises(VaultError):
            self.old.upload('b.txt', 'second')
        successor = Store(self.home)
        self.assertTrue(successor.upload('c.txt', 'successor'))

    def test_late_transaction_waiting_for_lock_is_refused(self):
        entered = threading.Event()
        result = []
        def old_session_write():
            try:
                with self.old.connect() as db:
                    result.append('entered')
                    db.execute("DELETE FROM prefs")
            except VaultError:
                result.append('retired')

        # Signal after the initial check, before the vault lock is acquired.
        check = self.old._check_session
        def signal_check():
            check()
            entered.set()

        self.old.set_prefs(False, 'off')
        with self.assertRaises(VaultError), self.old.batch():
            with patch.object(self.old, '_check_session', side_effect=signal_check):
                worker = threading.Thread(target=old_session_write, daemon=True)
                worker.start()
                self.assertTrue(entered.wait(5))
                self.old.retire()
        worker.join(5)
        self.assertEqual(result, ['retired'])
        self.assertFalse(Store(self.home).prefs()['stream'])

    def test_service_retires_store_before_lease_release(self):
        order = []
        class Lease:
            identity = 'ab' * 16
            def close(self):
                order.append('release')

        class Server(main.WorkspaceServer):
            def serve_forever(inner):
                return

        helper = Mock()
        with patch.object(main.instance, 'Lease', return_value=Lease()), \
                patch.object(main, 'WorkspaceServer', Server), \
                patch.object(main, 'Engine', return_value=self.engine), \
                patch.object(main, 'LocalAgent', return_value=helper), \
                patch.object(main.helper_setup, 'start', return_value=helper), \
                patch.object(self.hooks, 'start'), \
                patch.object(self.old, 'retire', side_effect=lambda: order.append('retire')):
            with redirect_stdout(io.StringIO()):
                main.serve(0, self.home)
        self.assertEqual(order, ['retire', 'release'])
