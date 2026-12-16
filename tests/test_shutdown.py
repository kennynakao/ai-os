"""Service stop paths: SIGTERM (systemd stop), Ctrl+C and partial startup.

Everything external is faked: no engine, helper, Ollama, vault or real lease.
Only a loopback server on an ephemeral port is bound.
"""

from contextlib import ExitStack, redirect_stderr, redirect_stdout
from http.client import HTTPConnection
import io
import json
import os
import signal
import socket
import threading
import time
import unittest
from unittest.mock import patch

import system.__main__ as main


class Fakes:
    """Records every start and close in order."""

    def __init__(self):
        self.log = []
        self.servers = []
        self.agent_error = None
        self.on_start = None
        self.on_helper = None
        self.on_expire = None
        self.helper_error = None
        fakes = self

        class Lease:
            identity = "ab" * 16

            def __init__(self, home, port):
                fakes.log.append("lease")

            def close(self):
                fakes.log.append("lease.close")

        class Workflows:
            def start(self):
                fakes.log.append("workflows.start")
                if fakes.on_start:
                    fakes.on_start()

            def close(self):
                fakes.log.append("workflows.close")

        class Engine:
            def __init__(self, home):
                fakes.log.append("engine")
                self.workflows = Workflows()

            def pull(self, model):
                pass

        class Helper:
            def close(self):
                fakes.log.append("helper.close")
                if fakes.helper_error:
                    raise fakes.helper_error

        def start():
            fakes.log.append("helper")
            if fakes.on_helper:
                fakes.on_helper()
            return Helper()

        class Agent:
            calls = 0

            def __init__(self, engine, helper):
                if fakes.agent_error:
                    raise fakes.agent_error
                fakes.log.append("agent")

            def expire(self):
                Agent.calls += 1
                if fakes.on_expire:
                    fakes.on_expire(Agent.calls)

            def close(self):
                fakes.log.append("agent.close")

        class Downloads:
            def listen(self, callback):
                fakes.log.append("listen")

            def unlisten(self, callback):
                fakes.log.append("unlisten")

        class Server(main.WorkspaceServer):
            def __init__(self, port):
                super().__init__(0)
                fakes.servers.append(self)

            def server_close(self):
                fakes.log.append("server.close")
                super().server_close()

        self.patches = [
            patch.object(main.instance, "Lease", Lease),
            patch.object(main, "Engine", Engine),
            patch.object(main, "LocalAgent", Agent),
            patch.object(main, "WorkspaceServer", Server),
            patch.object(main.helper_setup, "start", start),
            patch.object(main.helper_setup, "DOWNLOADS", Downloads()),
        ]

    def serve(self, test):
        """Run serve() on this (main) thread, with a watchdog against hangs."""
        self.stderr = io.StringIO()
        fired = []

        def watchdog():
            fired.append(True)
            for server in self.servers:
                server.request_stop()

        timer = threading.Timer(15, watchdog)
        timer.daemon = True
        with ExitStack() as stack:
            for item in self.patches:
                stack.enter_context(item)
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(redirect_stderr(self.stderr))
            timer.start()
            try:
                main.serve(0, "unused-home")
            finally:
                timer.cancel()
        test.assertFalse(fired, "serve() did not stop by itself")


CLEANUP = ["helper.close", "agent.close", "workflows.close", "unlisten", "server.close", "lease.close"]


def handlers():
    names = ("SIGTERM", "SIGINT")
    return {n: signal.getsignal(getattr(signal, n)) for n in names if hasattr(signal, n)}


class ServeShutdownTests(unittest.TestCase):
    def setUp(self):
        self.assertIs(threading.current_thread(), threading.main_thread())
        self.before = handlers()
        self.addCleanup(self.restore)

    def restore(self):
        for name, handler in self.before.items():
            signal.signal(getattr(signal, name), handler)

    @unittest.skipUnless(os.name == "posix" and hasattr(signal, "raise_signal"),
                         "Delivers a real SIGTERM to this process")
    def test_sigterm_while_serving_runs_full_cleanup(self):
        fakes = Fakes()

        def on_expire(calls):
            if calls == 1:
                # Refuse to deliver a fatal signal if serve() did not take it over.
                self.assertNotIn(signal.getsignal(signal.SIGTERM), (signal.SIG_DFL, None))
                signal.raise_signal(signal.SIGTERM)

        fakes.on_expire = on_expire
        fakes.serve(self)
        self.assertIn("workflows.start", fakes.log)
        self.assertEqual(fakes.log[-len(CLEANUP):], CLEANUP)
        self.assertTrue(fakes.servers[0].stop_requested)
        self.assertEqual(handlers(), self.before)

    def test_stop_during_startup_skips_serving_and_cleans_up(self):
        fakes = Fakes()

        def on_helper():
            # As if systemd sent SIGTERM while startup recovery was running.
            handler = signal.getsignal(signal.SIGTERM)
            self.assertTrue(callable(handler))
            handler(signal.SIGTERM, None)

        fakes.on_helper = on_helper
        fakes.serve(self)
        self.assertNotIn("workflows.start", fakes.log)
        self.assertEqual(fakes.log[-len(CLEANUP):], CLEANUP)
        self.assertEqual(handlers(), self.before)

    def test_ctrl_c_still_closes_every_step_when_one_fails(self):
        fakes = Fakes()
        fakes.helper_error = RuntimeError("helper stuck")

        def on_start():
            raise KeyboardInterrupt

        fakes.on_start = on_start
        fakes.serve(self)
        self.assertEqual(fakes.log[-len(CLEANUP):], CLEANUP)
        self.assertIn("could not close helper (RuntimeError)", fakes.stderr.getvalue())
        self.assertNotIn("helper stuck", fakes.stderr.getvalue())
        self.assertEqual(handlers(), self.before)

    def test_partial_startup_failure_stops_started_helper(self):
        fakes = Fakes()
        fakes.agent_error = OSError("no agent")
        with self.assertRaises(OSError):
            fakes.serve(self)
        self.assertNotIn("agent.close", fakes.log)
        self.assertNotIn("workflows.start", fakes.log)
        self.assertEqual(fakes.log[-5:],
                         ["helper.close", "workflows.close", "unlisten", "server.close", "lease.close"])
        self.assertEqual(handlers(), self.before)


class SignalHandlerTests(unittest.TestCase):
    def setUp(self):
        self.before = handlers()
        self.addCleanup(lambda: [signal.signal(getattr(signal, n), h) for n, h in self.before.items()])
        self.server = main.WorkspaceServer(0)
        self.addCleanup(self.server.server_close)

    def test_handler_only_requests_stop_and_second_ctrl_c_forces(self):
        previous = main._install_stop_signals(self.server)
        term = signal.getsignal(signal.SIGTERM)
        started = time.monotonic()
        term(signal.SIGTERM, None)
        term(signal.SIGTERM, None)  # A repeated systemd stop stays a request.
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertTrue(self.server.stop_requested)
        with self.assertRaises(KeyboardInterrupt):
            signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        main._restore_signals(previous)
        self.assertEqual(handlers(), self.before)

    def test_first_ctrl_c_is_a_stop_request(self):
        previous = main._install_stop_signals(self.server)
        signal.getsignal(signal.SIGINT)(signal.SIGINT, None)
        self.assertTrue(self.server.stop_requested)
        main._restore_signals(previous)

    def test_ignored_signal_stays_ignored(self):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        previous = main._install_stop_signals(self.server)
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
        self.assertNotIn(signal.SIGTERM, previous)
        main._restore_signals(previous)

    def test_other_threads_install_nothing(self):
        seen = []
        thread = threading.Thread(target=lambda: seen.append(main._install_stop_signals(self.server)))
        thread.start()
        thread.join(5)
        self.assertEqual(seen, [{}])
        self.assertEqual(handlers(), self.before)


class ServerLoopTests(unittest.TestCase):
    def setUp(self):
        self.server = main.WorkspaceServer(0)
        self.addCleanup(self.server.server_close)
        self.outcome = []

        def run():
            try:
                self.server.serve_forever(0.01)
                self.outcome.append("returned")
            except main._Stop:
                self.outcome.append("stopped")

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.request_stop()
        self.thread.join(5)

    def test_stop_request_ends_the_loop_between_requests(self):
        client = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        client.request("GET", "/api/health")
        self.assertEqual(json.loads(client.getresponse().read())["app"], "ai-os")
        client.close()
        self.server.request_stop()
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
        self.assertEqual(self.outcome, ["stopped"])

    def test_drain_waits_for_an_open_request_with_a_bound(self):
        idle = socket.create_connection(("127.0.0.1", self.server.server_port), timeout=5)
        try:
            deadline = time.monotonic() + 5
            while self.server.in_flight != 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(self.server.in_flight, 1)
            started = time.monotonic()
            self.assertFalse(self.server.drain(0.1))
            self.assertLess(time.monotonic() - started, 2)
        finally:
            idle.close()
        self.assertTrue(self.server.drain(5))
        self.assertEqual(self.server.in_flight, 0)


if __name__ == "__main__":
    unittest.main()
