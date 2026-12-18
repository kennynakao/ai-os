"""An incomplete request must never change a saved workspace."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from system.__main__ import Handler, WorkspaceServer
from system.engine import Engine


class DeferredRequestTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        keys = patch.dict(os.environ, AIOS_KEY_DIR=str(root / 'keys'))
        keys.start()
        self.addCleanup(keys.stop)
        self.home = root / 'data'
        self.server = WorkspaceServer(0)
        self.addCleanup(self.server.server_close)
        self.engine = self.server.engine = Engine(self.home)
        self.addCleanup(self.engine.workflows.close)
        self.reading = threading.Event()
        entered = self.reading

        class SignalRead(Handler):
            def handle_request(self):
                read = self.rfile.read

                def read_body(length):
                    entered.set()
                    return read(length)

                self.rfile.read = read_body
                super().handle_request()

        self.server.RequestHandlerClass = SignalRead
        self.client = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        self.addCleanup(self.client.close)
        self.body = json.dumps(dict(text='Synthetic note', version=0, enabled=True)).encode()

    def begin(self, size):
        self.client.connect()
        thread = threading.Thread(target=self.server.handle_request, daemon=True)
        thread.start()
        self.client.putrequest('POST', '/api/memory/save')
        self.client.putheader('Content-Type', 'application/json')
        self.client.putheader('Content-Length', str(size))
        self.client.putheader('X-AIOS', 'workspace')
        self.client.endheaders()
        self.assertTrue(self.reading.wait(5))
        thread.join(5)
        self.assertFalse(thread.is_alive())

    def finish(self, status, note=''):
        response = self.client.getresponse()
        response.read()
        self.assertTrue(self.server.drain(5))
        self.assertEqual(self.engine.memory.change('get', {})['text'], note)
        self.assertEqual(response.status, status)

    def test_normal_body_arriving_in_fragments_is_saved(self):
        self.begin(len(self.body))
        self.client.send(self.body[:-1])
        self.client.send(self.body[-1:])
        self.finish(200, 'Synthetic note')

    def test_truncated_body_even_if_valid_json_is_refused(self):
        self.begin(len(self.body) + 1)
        self.client.send(self.body)
        self.client.sock.shutdown(socket.SHUT_WR)
        self.finish(400)

    def test_engine_closing_during_request(self):
        self.begin(len(self.body))
        self.engine.closing.set()
        self.client.send(self.body)
        self.finish(503)

    def test_stop_signal_during_request(self):
        self.begin(len(self.body))
        self.server.request_stop()
        self.client.send(self.body)
        self.finish(503)

    def check_draining_health(self, stop):
        # The launcher connects while the lease is held. The old server
        # starts draining before the worker receives the health request.
        self.server.workspace = 'old-workspace'
        self.client.connect()
        self.server.timeout = 5
        self.server.handle_request()
        self.assertEqual(self.server.in_flight, 1)
        stop()
        self.client.request('GET', '/api/health')
        response = self.client.getresponse()
        info = json.loads(response.read())
        self.assertTrue(self.server.drain(5))
        self.assertEqual(response.status, 503)
        self.assertNotIn('workspace', info)

    def test_launcher_cannot_reuse_a_server_after_its_stop_signal(self):
        self.check_draining_health(self.server.request_stop)

    def test_launcher_cannot_reuse_a_closing_engine(self):
        self.check_draining_health(self.engine.closing.set)

    def test_last_byte_after_shutdown_cannot_change_context(self):
        self.begin(len(self.body))
        self.client.send(self.body[:-1])
        self.server.request_stop()
        self.engine.workflows.close()
        self.assertTrue(self.engine.shutdown(1))
        self.assertFalse(self.server.drain(0))
        self.client.send(self.body[-1:])
        self.finish(503)
