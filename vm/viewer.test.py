"""Run with python3 vm/viewer.test.py. No live guest or browser is required."""

import base64
from email.message import Message
import http.client
import io
import json
import shutil
import socket
import struct
import subprocess
import threading
import unittest
from unittest.mock import Mock

import run
import viewer


class FrameTest(unittest.TestCase):
    def test_reused_output_buffer_handles_short_and_extended_lengths(self):
        buffer = memoryview(bytearray(4 + 65535))
        for size in [65535, 1, 125, 126, 1300, 3]:
            with self.subTest(size=size):
                data = b"W" * size
                buffer[4 : 4 + size] = data
                packet = viewer.display_frame(buffer, size)
                header = bytes((0x82, size)) if size < 126 else b"\x82\x7e" + struct.pack("!H", size)
                self.assertIs(packet.obj, buffer.obj)
                self.assertEqual(packet, header + data)

    def test_unmask_preserves_input_including_zero_bytes(self):
        for size in [0, 1, 6, 8, 125, 126, 65535, 65536]:
            with self.subTest(size=size):
                data = (b"\x00\x01\xff\x00" * ((size + 3) // 4))[:size]
                mask = b"abcd"
                masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                if size < 126:
                    header = bytes((0x82, 0x80 | size))
                elif size <= 65535:
                    header = b"\x82\xfe" + struct.pack("!H", size)
                else:
                    header = b"\x82\xff" + struct.pack("!Q", size)
                self.assertEqual(viewer.receive(io.BytesIO(header + mask + masked)), (2, True, data))

    def test_reject_invalid_and_truncated_input(self):
        for packet in [b"\x82\x01", b"\x09\x80", b"\x82\xff" + struct.pack("!Q", 1024**2 + 1)]:
            with self.assertRaises(ValueError):
                viewer.receive(io.BytesIO(packet))
        with self.assertRaises(EOFError):
            viewer.receive(io.BytesIO(b"\x82\x82abcdx"))


class RelayTest(unittest.TestCase):
    token = "ab" * 16

    def test_relay_boot_arguments(self):
        for enabled, token in [(False, self.token), (True, None), (True, self.token)]:
            args = run.command(enabled, token)
            flags = args[args.index("-append") + 1].split()
            self.assertEqual("aios.hostmodel=1" in flags, enabled)
            self.assertEqual(f"aios.sensors={self.token}" in flags, enabled and bool(token))

    def test_sensor_route_is_guest_only(self):
        request = Mock()
        request.server.server_port = 8790
        request.path = "/host-sensors"
        request.headers = Message()
        request.headers["Host"] = "127.0.0.1:8790"
        request.server.relay_token = None
        viewer.Viewer.do_GET(request)
        request.send_error.assert_called_once_with(404)
        request.server.relay_token = self.token
        for tokens, origin in [
            ([], False),
            (["bad"], False),
            ([self.token] * 2, False),
            ([self.token], True),
        ]:
            del request.headers["X-AIOS-Relay"]
            for token in tokens:
                request.headers["X-AIOS-Relay"] = token
            if origin:
                request.headers["Origin"] = "http://127.0.0.1:8790"
            request.send_error.reset_mock()
            viewer.Viewer.do_GET(request)
            request.send_error.assert_called_once_with(403)
        request.server.host_sample.assert_not_called()
        request.wfile.write.assert_not_called()

        del request.headers["Origin"]
        data = dict(
            cpu_count=8,
            ram_available=123,
            ram_total=456,
            temp_c=None,
            thermal="nominal",
            source="macOS thermal state",
        )
        request.server.host_sample.return_value = {**data, "private": self.token}
        viewer.Viewer.do_GET(request)
        request.send_response.assert_called_once_with(200)
        request.send_header.assert_any_call("Cache-Control", "no-store")
        self.assertEqual(json.loads(request.wfile.write.call_args.args[0]), data)


class ViewerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.backend = socket.socket()
        cls.backend.bind((viewer.HOST, 0))
        cls.backend.listen(1)
        cls.backend.settimeout(3)
        cls.server = viewer.ThreadingHTTPServer((viewer.HOST, 0), viewer.Viewer)
        cls.server.rfb_port = cls.backend.getsockname()[1]
        cls.host = f"127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.backend.close()

    def test_page_and_origin(self):
        for host, path, origin, status in [
            (self.host, "/", None, 200),
            (self.host, "/viewer.js", None, 200),
            (self.host, "/wallpaper.jpg", None, 200),
            (self.host, "/viewer.css", None, 200),
            (self.host, "/Manrope.ttf", None, 200),
            (self.host, "/boot", None, 200),
            (self.host, "/icon.svg", None, 200),
            ("example.com", "/boot", None, 403),
            (self.host, "/../system/store.py", None, 404),
            ("example.com", "/", None, 403),
            (self.host, "/rfb", None, 403),
            (self.host, "/rfb", "https://example.com", 403),
            (self.host, "/rfb", "http://" + self.host, 400),
        ]:
            with self.subTest(path=path, origin=origin):
                c = http.client.HTTPConnection(self.host, timeout=3)
                headers = {"Host": host}
                if origin:
                    headers["Origin"] = origin
                c.request("GET", path, headers=headers)
                with c.getresponse() as response:
                    self.assertEqual(response.status, status)
                    body = response.read()
                    if path == "/Manrope.ttf":
                        self.assertEqual(response.getheader("Content-Type"), "font/ttf")
                        self.assertTrue(body.startswith(b"\x00\x01\x00\x00"))
                    if path == "/wallpaper.jpg":
                        self.assertEqual(response.getheader("Content-Type"), "image/jpeg")
                        self.assertTrue(body.startswith(b"\xff\xd8"))
                c.close()

    def test_boot_progress_is_never_cached(self):
        self.server.display_info = "Hardware acceleration | 1024x768"
        for stage in ("Installing Linux packages · 8 of 50", "ready"):
            self.server.stage = stage
            with self.subTest(stage=stage):
                c = http.client.HTTPConnection(self.host, timeout=3)
                c.request("GET", "/boot")
                response = c.getresponse()
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertEqual(response.getheader("X-Desktop"), self.server.display_info)
                self.assertEqual(response.read().decode(), stage)
                c.close()

    @unittest.skipUnless(shutil.which("node"), "Node required for client checks")
    def test_viewer_controls(self):
        """Simulate the noVNC interface with controlled boot, retry and key events."""
        subprocess.run(
            ["node", "-e", VIEWER_CHECKS],
            check=True,
            cwd=viewer.HERE,
            timeout=30,
        )

    def test_rfb(self):
        with socket.create_connection(self.server.server_address, timeout=3) as browser:
            key = base64.b64encode(b"0123456789abcdef").decode("ascii")
            browser.sendall(
                (
                    f"GET /rfb HTTP/1.1\r\nHost: {self.host}\r\n"
                    f"Origin: http://{self.host}\r\nConnection: Upgrade\r\n"
                    f"Upgrade: websocket\r\nSec-WebSocket-Key: {key}\r\n"
                    "Sec-WebSocket-Protocol: binary\r\nSec-WebSocket-Version: 13\r\n\r\n"
                ).encode()
            )
            with self.backend.accept()[0] as server, browser.makefile("rb") as stream:
                server.settimeout(3)
                self.assertIn(b"101 Switching Protocols", stream.readline())
                while stream.readline().strip():
                    pass
                hello = b"RFB 003.008\n"
                server.sendall(hello)
                self.assertEqual(stream.read(14), b"\x82\x0c" + hello)
                mask = b"abcd"
                browser.sendall(
                    b"\x82\x8c" + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(hello))
                )
                with server.makefile("rb") as guest:
                    self.assertEqual(guest.read(12), hello)
                browser.sendall(b"\x89\x84" + mask + b"\x00" * 4)
                self.assertEqual(stream.read(6), b"\x8a\x04abcd")
                browser.sendall(b"\x88\x80" + mask)
                self.assertEqual(stream.read(2), b"\x88\x00")


VIEWER_CHECKS = r"""
const assert = require('node:assert/strict');
const elements = {};
for (const [, id] of require('node:fs').readFileSync('viewer.html', 'utf8').matchAll(/id="([^"]+)"/g)) {
  elements[id] = {
    setAttribute(name, val) { this[name] = val; },
    classList: {toggle() {}}, focus() {}, replaceChildren() {},
  };
}
const listeners = {};
global.document = {
  hidden: false, getElementById: name => elements[name],
  addEventListener(type, cb) { listeners[type] = cb; },
};
function background(hidden) {
  document.hidden = hidden;
  listeners.visibilitychange();
}
global.location = {host: '127.0.0.1:8790'};
const timers = new Set();
global.setTimeout = cb => (timers.add(cb), cb);
global.clearTimeout = cb => timers.delete(cb);
const clients = [];
class RFB {
  constructor() { clients.push(this); this.keys = []; }
  addEventListener(name, cb) { this[name + 'Event'] = cb; }
  disconnect() { this.disconnectEvent(); }
  focus() {}
  sendKey(sym, code, down) { this.keys.push([code, down]); }
}
global.window = {RFBReady: Promise.resolve(RFB)};
const boot = [];
global.fetch = () => new Promise(resolve =>
  boot.push(stage => resolve({ok: true, headers: {get: () => 'Hardware acceleration | 1024x768'},
                              text: async () => stage})));
const tick = () => new Promise(resolve => setImmediate(resolve));
require('./viewer.js');
(async () => {
  await tick();
  const first = clients[0];
  assert.equal(first.showDotCursor, true);
  assert.equal(first.qualityLevel, 9);
  assert.equal(first.compressionLevel, 0);
  first.connectEvent();
  elements.actual.onclick();
  assert.equal(first.scaleViewport, false);
  first.disconnectEvent();
  assert.equal(elements.reconnect.hidden, false);
  assert.equal(elements.reveal.hidden, true);
  assert.equal(timers.size, 1);
  elements.reconnect.onclick();
  const second = clients[1];
  assert.equal(second.scaleViewport, false);
  second.connectEvent();
  first.disconnectEvent();
  boot.shift()('ready'); // A late first response cannot reveal the new display.
  await tick();
  assert.equal(elements.waiting.hidden, false);
  assert.equal(elements.chat.disabled, true);
  boot.shift()('Installing Linux packages · 8 of 50');
  await tick();
  assert.equal(elements.machine.textContent, "Hardware acceleration · 1024 × 768");
  assert.equal(elements.progress.value, 8);
  assert.equal(elements.progress.max, 50);
  assert.equal(timers.size, 1);
  const poll = [...timers][0];
  timers.delete(poll);
  poll();
  boot.shift()('Installing Linux packages · 9 of 50');
  await tick();
  assert.equal(elements.progress.value, 9);
  background(true);
  assert.equal(timers.size, 0);
  assert.equal(boot.length, 0);
  background(false);
  assert.equal(boot.length, 1);
  boot.shift()('ready');
  await tick();
  assert.equal(elements.waiting.hidden, true);
  assert.equal(timers.size, 0);
  elements.fit.onclick();
  assert.equal(second.scaleViewport, true);
  for (const [name, codes] of Object.entries({
    search: ['MetaLeft', 'Space'], chat: ['MetaLeft', 'Enter'],
    browser: ['MetaLeft', 'KeyB'], files: ['MetaLeft', 'KeyE'],
    terminal: ['ControlLeft', 'AltLeft', 'KeyT'], switch: ['AltLeft', 'Tab'],
  })) {
    const sent = [...codes.map(k => [k, true]), ...[...codes].reverse().map(k => [k, false])];
    for (let i = 0; i < 2; i++) {
      elements[name].onclick();
      assert.deepEqual(second.keys.splice(0), sent);
    }
  }
  background(true);
  assert.equal(timers.size, 1);
  background(false);
  assert.equal(timers.size, 0);
  assert.equal(clients.length, 2);
  background(true);
  const suspend = [...timers][0];
  timers.delete(suspend);
  suspend();
  second.disconnectEvent(); // Stale disconnect mustn't schedule another retry.
  assert.equal(elements.chat.disabled, true);
  assert.equal(elements.waiting.hidden, false);
  assert.equal(timers.size, 0);
  assert.equal(clients.length, 2);
  background(false);
  assert.equal(clients.length, 3);
  assert.equal(timers.size, 1);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""


if __name__ == "__main__":
    unittest.main()
