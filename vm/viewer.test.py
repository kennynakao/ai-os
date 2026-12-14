"""Run with python3 vm/viewer.test.py. No live guest or browser is required."""

import base64
import http.client
import socket
import threading
import unittest

import viewer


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
                self.assertEqual(c.getresponse().status, status)
                c.close()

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
                self.assertEqual(stream.read(14), viewer.frame(hello))
                mask = b"abcd"
                browser.sendall(
                    b"\x82\x8c" + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(hello))
                )
                with server.makefile("rb") as guest:
                    self.assertEqual(guest.read(12), hello)
                browser.sendall(b"\x89\x80" + mask)
                self.assertEqual(stream.read(2), b"\x8a\x00")
                browser.sendall(b"\x88\x80" + mask)
                self.assertEqual(stream.read(2), b"\x88\x00")


if __name__ == "__main__":
    unittest.main()
