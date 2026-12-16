#!/usr/bin/env python3
"""Loopback-only noVNC viewer for QEMU. The backend is a local QEMU display port."""

import argparse
import base64
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import struct
import threading

import filebridge

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parent / ".runtime" / "remote"
HOST = "127.0.0.1"
SENSOR_FIELDS = ("ram_total", "ram_available", "cpu_count", "temp_c", "thermal", "source")
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
FILES = {
    "/": (HERE / "viewer.html", "text/html"),
    "/icon.svg": (HERE.parent / "web/icon.svg", "image/svg+xml"),
    "/Manrope.ttf": (HERE.parent / "web/Manrope.ttf", "font/ttf"),
    "/wallpaper.jpg": (
        HERE.parent / "desktop/overlay/usr/share/ai-os/backgrounds/sundown.jpg", "image/jpeg"
    ),
    "/viewer.css": (HERE / "viewer.css", "text/css"),
    "/transfers.js": (HERE / "transfers.js", "text/javascript"),
    "/viewer.js": (HERE / "viewer.js", "text/javascript"),
    "/novnc.js": (RUNTIME / "novnc.js", "text/javascript"),
    "/novnc-LICENSE.txt": (RUNTIME / "novnc-LICENSE.txt", "text/plain"),
    "/novnc-AUTHORS": (RUNTIME / "novnc-AUTHORS", "text/plain"),
}


def display_frame(buffer, size):
    """Prefix a binary frame in the four bytes reserved before the received data."""
    if size < 126:
        struct.pack_into("!BB", buffer, 2, 0x82, size)
        return buffer[2 : 4 + size]
    struct.pack_into("!BBH", buffer, 0, 0x82, 126, size)
    return buffer[: 4 + size]


def receive(source):
    """Read a masked browser frame, including fragmented binary data."""

    def read(size):
        buf = source.read(size)
        if len(buf) != size:
            raise EOFError
        return buf

    first, second = read(2)
    opcode = first & 0x0F
    size = second & 127
    final = bool(first & 128)
    if (first & 0x70) or not second & 128 or opcode not in (0, 2, 8, 9, 10):
        raise ValueError("Invalid frame")
    if opcode >= 8 and (not final or size > 125):
        raise ValueError("Invalid control frame")
    if size in (126, 127):
        size = int.from_bytes(read(2 if size == 126 else 8), "big")
    if size > 1024 * 1024:
        raise ValueError("Oversized input")
    mask = read(4)
    # Whole-buffer XOR avoids iterating in Python for every keystroke, mouse
    # update and clipboard byte. Preserve the original length, including zeros.
    data = int.from_bytes(read(size), "little")
    key = int.from_bytes((mask * ((size + 3) // 4))[:size], "little")
    return opcode, final, (data ^ key).to_bytes(size, "little")


def bridge(source, client, backend):
    """Forward the RFB byte stream in order. A closed side always unblocks its peer."""
    writer = threading.Lock()

    def send(packet):
        with writer:
            client.sendall(packet)

    def output():
        # Reuse one buffer for every display update. recv_into returns as soon
        # as any bytes arrive, without waiting for a full frame.
        buffer = memoryview(bytearray(4 + 65535))
        payload = buffer[4:]
        try:
            while True:
                size = backend.recv_into(payload)
                if not size:
                    break
                send(display_frame(buffer, size))
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                client.shutdown(socket.SHUT_RDWR)

    worker = threading.Thread(target=output, daemon=True)
    worker.start()
    continuation = False
    try:
        while True:
            opcode, final, data = receive(source)
            if opcode == 8:
                send(b"\x88\x00")
                break
            if opcode == 9:
                send(bytes((0x8A, len(data))) + data)
            elif opcode in (0, 2):
                if continuation != (opcode == 0):
                    raise ValueError("Unexpected continuation")
                continuation = not final
                backend.sendall(data)
    except (OSError, EOFError, ValueError):
        pass
    finally:
        for stream in (backend, client):
            with contextlib.suppress(OSError):
                stream.shutdown(socket.SHUT_RDWR)
        worker.join(timeout=1)


class Viewer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path.startswith("/transfer/"):
            return filebridge.handle(self)
        self.close_connection = True
        self.send_error(404)

    def do_GET(self):
        if self.path.startswith("/transfer/"):
            return filebridge.handle(self)
        self.close_connection = True
        port = self.server.server_port
        host = self.headers.get("Host")
        if self.headers.get_all("Host") != [host] or host not in (
            f"127.0.0.1:{port}",
            f"localhost:{port}",
        ):
            return self.send_error(403)
        if self.path == "/rfb":
            return self.upgrade(host)
        if self.path == "/boot":
            mime = "text/plain"
            body = getattr(self.server, "stage", "ready").encode()
        elif self.path == "/host-sensors" and getattr(self.server, "relay_token", None):
            # The per-boot capability goes only to Linux, never to the viewer page.
            token = self.headers.get("X-AIOS-Relay", "")
            if (
                "Origin" in self.headers
                or self.headers.get_all("X-AIOS-Relay") != [token]
                or not token.isascii()
                or not secrets.compare_digest(token, self.server.relay_token)
            ):
                return self.send_error(403)
            mime = "application/json"
            try:
                sample = self.server.host_sample()
                body = json.dumps({k: sample[k] for k in SENSOR_FIELDS}, allow_nan=False).encode()
            except (KeyError, OSError, TypeError, ValueError):
                return self.send_error(503)
        elif self.path in FILES:
            path, mime = FILES[self.path]
            body = path.read_bytes()
        else:
            return self.send_error(404)
        self.send_response(200)
        if self.path == "/boot" and hasattr(self.server, "display_info"):
            self.send_header("X-Desktop", self.server.display_info)
        charset = "" if mime.startswith(("image/", "font/")) else "; charset=utf-8"
        self.send_header("Content-Type", mime + charset)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; "
            "style-src 'self' 'unsafe-inline'; object-src 'none'; "
            f"frame-ancestors 'none'; base-uri 'none'; connect-src 'self' ws://{host}",
        )
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def upgrade(self, host):
        # Raw VNC is never web-exposed without validating the page's exact origin.
        if self.headers.get_all("Origin") != ["http://" + host]:
            return self.send_error(403)
        key = self.headers.get("Sec-WebSocket-Key", "")
        try:
            if len(base64.b64decode(key, validate=True)) != 16:
                raise ValueError
        except ValueError:
            return self.send_error(400)
        if (
            self.headers.get("Upgrade", "").lower() != "websocket"
            or "upgrade"
            not in [v.strip().lower() for v in self.headers.get("Connection", "").split(",")]
            or self.headers.get("Sec-WebSocket-Version") != "13"
            or self.headers.get("Sec-WebSocket-Protocol") != "binary"
        ):
            return self.send_error(400)
        try:
            backend = socket.create_connection((HOST, self.server.rfb_port), timeout=3)
        except OSError:
            return self.send_error(503, "Waiting for QEMU")
        with backend:
            backend.settimeout(None)
            for stream in (self.connection, backend):
                stream.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest())
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", accept.decode("ascii"))
            self.send_header("Sec-WebSocket-Protocol", "binary")
            self.end_headers()
            bridge(self.rfile, self.connection, backend)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8790, help="Local browser port")
    cli.add_argument("--vnc-port", type=int, default=5905, help="Local QEMU RFB port")
    args = cli.parse_args()
    if not (RUNTIME / "novnc.js").is_file():
        cli.error("Run ./vm/setup-viewer.sh to prepare the local noVNC client.")
    with ThreadingHTTPServer((HOST, args.port), Viewer) as server:
        server.rfb_port = args.vnc_port
        print(f"AI OS desktop at http://{HOST}:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
