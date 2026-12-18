"""Serve a workspace only on loopback. Remote clients use SSH, never a public bind."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
import time
from urllib.parse import urlsplit

from . import __version__, cli_image, helper_setup, instance
from .pqcrypto import CryptoError
from .vault import VaultError
from .engine import CLOSING, Engine, StaleTurn, checked
from .local_agent import LocalAgent
from .handoff import Handoffs, MAX_WIRE_BYTES

WEB = Path(__file__).resolve().parents[1] / "web"
STATIC = {
    "/": "index.html",
    "/monitor": "monitor.html",
    "/monitor.js": "monitor.js",
    "/monitor.css": "monitor.css",
    "/agent.js": "agent.js",
    "/agent.css": "agent.css",
    "/app.js": "app.js",
    "/setup.js": "setup.js",
    "/skills.js": "skills.js",
    "/skills.css": "skills.css",
    "/local-media.js": "local-media.js",
    "/workflows.js": "workflows.js",
    "/workflows.css": "workflows.css",
    "/memory.js": "memory.js",
    "/memory.css": "memory.css",
    "/style.css": "style.css",
    "/workspace.js": "workspace.js",
    "/actions.js": "actions.js",
    "/actions.css": "actions.css",
    "/inspector.js": "inspector.js",
    "/inspector.css": "inspector.css",
    "/icon.svg": "icon.svg",
    "/ring.webp": "ring.webp",
    "/Manrope.ttf": "Manrope.ttf",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200, content_type="application/json"):
        raw = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        charset = "" if content_type in ("image/webp", "font/ttf") else "; charset=utf-8"
        self.send_header("Content-Type", content_type + charset)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(raw)

    def _stopping(self):
        closing = getattr(getattr(self.server, "engine", None), "closing", None)
        return getattr(self.server, "stop_requested", False) or (
            closing is not None and closing.is_set())

    def handle_request(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host) or (
            origin and origin != "http://" + host
        ):
            return self.send({"error": "Only direct local requests are allowed."}, 403)
        path = urlsplit(self.path).path
        if self.command == "GET":
            if path == "/api/health":
                # Launchers compare version and opaque workspace identity before reuse.
                # A request accepted just before shutdown can reach this worker
                # while the service still holds the lease but refuses all work.
                if self._stopping():
                    return self.send({"error": CLOSING}, 503)
                health = {"app": "ai-os", "version": __version__}
                if getattr(self.server, "workspace", None):
                    health["workspace"] = self.server.workspace
                return self.send(health)
            if path in STATIC:
                f = WEB / STATIC[path]
                return self.send(
                    f.read_bytes(),
                    200,
                    {
                        ".html": "text/html",
                        ".js": "text/javascript",
                        ".css": "text/css",
                        ".svg": "image/svg+xml",
                        ".webp": "image/webp",
                        ".ttf": "font/ttf",
                    }[f.suffix],
                )
        if self.headers.get("X-AIOS") != "workspace":
            return self.send({"error": "Use the local AI OS interface."}, 403)
        if self._stopping():
            return self.send({"error": CLOSING}, 503)
        app = self.server.engine
        if self.command == "GET":
            if path == "/api/monitor":
                return self.send(app.monitor())
            if path == "/api/state":
                return self.send(app.state())
            if path.startswith("/api/messages/"):
                return self.send(app.messages(path.rsplit("/", 1)[1]))
            if path.startswith("/api/file/"):
                fid = checked(path.rsplit("/", 1)[1])
                return self.send(
                    {"file": app.store.file(fid), "events": app.store.file_events(fid)}
                )
        elif path.startswith("/api/"):
            size = int(self.headers.get("Content-Length", "0"))
            limit = MAX_WIRE_BYTES if path in ("/api/handoff", "/api/upload-many") else 1_600_000
            if path == "/api/submit":
                limit = cli_image.MAX_BASE64 + 65536
            if not 0 < size <= limit or self.headers.get_content_type() != "application/json":
                raise ValueError("Expected a small JSON request.")
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("The request was incomplete. Try again.")
            body = json.loads(raw.decode("utf-8"))
            # Reading the body can outlast the service's drain deadline.
            # Recheck admission before dispatching to any workspace tool.
            if self._stopping():
                return self.send({"error": CLOSING}, 503)
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object.")
            if path.startswith("/api/agent/"):
                return self.send(self.server.agent.change(path[11:], body))
            if path == "/api/handoff":
                return self.send({"id": self.server.handoffs.put(body)})
            if path == "/api/handoff/take":
                return self.send(self.server.handoffs.take(checked(body.get("id"))))
            if path == "/api/search":
                return self.send(app.store.search(body.get("query")))
            return self.send(app.change(path[5:], body))
        return self.send({"error": "Not found."}, 404)

    def do_GET(self):
        try:
            self.handle_request()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            self.send({"error": "Invalid UTF-8 or JSON."}, 400)
        except StaleTurn as error:
            self.send({"error": str(error), "code": "stale_turn"}, 400)
        except ValueError as error:
            self.send({"error": str(error)}, 400)
        except Exception:
            self.send({"error": "Unable to complete the request."}, 500)

    do_POST = do_GET


class _Stop(Exception):
    """Leaves serve_forever from its own loop, between requests."""


# Bounded wait for request threads at shutdown. An idle client that never sends
# its request must not hold a systemd stop until the kill timeout.
DRAIN_SECONDS = 3
# Bounded wait for engine workers to record how they ended. A stalled model
# call is abandoned, not awaited, and writes nothing afterwards.
WORKER_SECONDS = 5


def _quiesce(shutdown):
    if not shutdown(WORKER_SECONDS):
        print("AI OS shutdown: a task was still ending. It will show as interrupted.",
              file=sys.stderr, flush=True)


class WorkspaceServer(ThreadingHTTPServer):
    stop_requested = False

    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.handoffs = Handoffs()
        self.in_flight = 0
        self._idle = threading.Condition()

    def request_stop(self):
        """Signal safe: one attribute store, never blocks or takes a lock.

        server.shutdown() would deadlock here, since a handler runs on the
        thread that is inside serve_forever.
        """
        self.stop_requested = True

    def service_actions(self):
        # Called by serve_forever after each poll, outside any request, so a
        # stop never interrupts a handler write or the expiry below.
        if self.stop_requested:
            raise _Stop
        # Drop abandoned selections on the server poll even if no tab opens.
        self.handoffs.expire()
        if hasattr(self, "agent"):
            self.agent.expire()

    # Request threads are daemons, so server_close() does not wait for them.
    # Count them, so shutdown can let in-flight writes finish before the lease
    # is released to a successor.
    def process_request(self, request, client_address):
        with self._idle:
            self.in_flight += 1
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._done()  # The thread never started.
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._done()

    def _done(self):
        with self._idle:
            self.in_flight -= 1
            self._idle.notify_all()

    def drain(self, timeout):
        """Wait up to timeout seconds for request threads. True if none remain."""
        deadline = time.monotonic() + timeout
        with self._idle:
            while self.in_flight > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._idle.wait(left)
        return True


def _install_stop_signals(server):
    """Route SIGTERM and Ctrl+C to a non-blocking stop request.

    Returns the previous handlers for _restore_signals. Only the main thread
    may set handlers, so elsewhere (tests, embedding) this is a no-op. A signal
    the parent set to be ignored stays ignored. A second Ctrl+C raises
    KeyboardInterrupt, so a stuck shutdown can still be forced.
    """
    if threading.current_thread() is not threading.main_thread():
        return {}

    def on_signal(signum, frame):
        if signum == signal.SIGINT and server.stop_requested:
            raise KeyboardInterrupt
        server.request_stop()

    previous = {}
    for name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            if signal.getsignal(sig) == signal.SIG_IGN:
                continue
            previous[sig] = signal.signal(sig, on_signal)
        except (OSError, RuntimeError, ValueError):
            pass
    return previous


def _restore_signals(previous):
    for sig, handler in previous.items():
        try:
            signal.signal(sig, signal.SIG_DFL if handler is None else handler)
        except (OSError, RuntimeError, ValueError):
            pass


def _close(label, close):
    """Run one shutdown step. A failure is reported and never skips the rest."""
    try:
        close()
    except Exception as error:
        print("AI OS shutdown: could not close %s (%s)" % (label, type(error).__name__),
              file=sys.stderr, flush=True)


def _show_in_library(engine):
    """List a first launch helper transfer as the Library row for its model."""
    def listener(entry):
        if entry.source != "engine":
            try:
                engine.pull(entry.model)
            except ValueError:
                pass  # Another model is downloading. The helper status still shows progress.
    return listener


def serve(port, home, *, server_type=None):
    # Take the lifetime lock before Store marks unfinished jobs interrupted, so
    # a second service on another port leaves the live one's jobs intact.
    lease = instance.Lease(home, port)
    try:
        server = (server_type or WorkspaceServer)(port)
    except BaseException:
        lease.close()
        raise
    server.workspace = lease.identity
    # From here a SIGTERM (systemd stop) or Ctrl+C only requests a stop, so
    # startup recovery and every cleanup step below run to completion.
    previous = _install_stop_signals(server)
    listener = None
    try:
        try:
            server.engine = Engine(home)
            listener = _show_in_library(server.engine)
            helper_setup.DOWNLOADS.listen(listener)
            server.helper = helper_setup.start()
            server.agent = LocalAgent(server.engine, server.helper)
            print("AI OS running at http://127.0.0.1:%s" % port, flush=True)
            if not server.stop_requested:
                server.engine.workflows.start()
                server.serve_forever()
        except (KeyboardInterrupt, _Stop):
            pass
        finally:
            # Also after a partial startup: whatever started is stopped.
            # Close admission before helper cleanup. Existing request threads
            # can still be parsing a submission or cloud approval at this point.
            closing = getattr(getattr(server, "engine", None), "closing", None)
            if closing is not None:
                closing.set()
            for label in ("helper", "agent"):
                if hasattr(server, label):
                    _close(label, getattr(server, label).close)
            if hasattr(server, "engine"):
                _close("workflows", server.engine.workflows.close)
                # Engine workers are daemon threads. Stop them and let their
                # outcomes (a visible partial too) save before the lease goes.
                quiesce = getattr(server.engine, "shutdown", None)
                if quiesce is not None:
                    _close("workers", lambda: _quiesce(quiesce))
            if not server.drain(DRAIN_SECONDS):
                print("AI OS shutdown: a request was still open.", file=sys.stderr, flush=True)
    finally:
        try:
            if listener is not None:
                _close("download listener", lambda: helper_setup.DOWNLOADS.unlisten(listener))
            store = getattr(getattr(server, "engine", None), "store", None)
            if store is not None:
                _close("workspace", store.retire)
            _close("server", server.server_close)
        finally:
            try:
                lease.close()
            finally:
                _restore_signals(previous)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        serve(args.port, os.getenv("AIOS_HOME", str(WEB.parent / ".runtime" / "data")))
    except (VaultError, CryptoError, instance.WorkspaceBusy) as error:
        raise SystemExit(str(error)) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None  # A forced second Ctrl+C. No traceback.
