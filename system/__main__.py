"""Serve a workspace only on loopback. Remote clients use SSH, never a public bind."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from . import __version__, helper_setup, instance
from .pqcrypto import CryptoError
from .vault import VaultError
from .engine import Engine, StaleTurn, checked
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
            if not 0 < size <= limit or self.headers.get_content_type() != "application/json":
                raise ValueError("Expected a small JSON request.")
            body = json.loads(self.rfile.read(size).decode("utf-8"))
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


class WorkspaceServer(ThreadingHTTPServer):
    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.handoffs = Handoffs()

    def service_actions(self):
        # Drop abandoned selections on the server poll even if no tab opens.
        self.handoffs.expire()
        if hasattr(self, "agent"):
            self.agent.expire()


def _show_in_library(engine):
    """List a first launch helper transfer as the Library row for its model."""
    def listener(entry):
        if entry.source != "engine":
            try:
                engine.pull(entry.model)
            except ValueError:
                pass  # Another model is downloading. The helper status still shows progress.
    return listener


def serve(port, home):
    # Take the lifetime lock before Store marks unfinished jobs interrupted, so
    # a second service on another port leaves the live one's jobs intact.
    lease = instance.Lease(home, port)
    try:
        server = WorkspaceServer(port)
    except BaseException:
        lease.close()
        raise
    server.workspace = lease.identity
    listener = None
    try:
        server.engine = Engine(home)
        listener = _show_in_library(server.engine)
        helper_setup.DOWNLOADS.listen(listener)
        server.helper = helper_setup.start()
        server.agent = LocalAgent(server.engine, server.helper)
        print("AI OS running at http://127.0.0.1:%s" % port, flush=True)
        try:
            server.engine.workflows.start()
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.helper.close()
            server.agent.close()
            server.engine.workflows.close()
    finally:
        if listener is not None:
            helper_setup.DOWNLOADS.unlisten(listener)
        server.server_close()
        lease.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        serve(args.port, os.getenv("AIOS_HOME", str(WEB.parent / ".runtime" / "data")))
    except (VaultError, CryptoError, instance.WorkspaceBusy) as error:
        raise SystemExit(str(error)) from None
