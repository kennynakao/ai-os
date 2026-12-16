"""Exercise the guest action boundary without launching a host application."""
import os
import socket
import subprocess
import unittest
from unittest.mock import patch

from system import desktop_actions as actions


WEB = {"action": "open_url", "url": "HTTPS://Example.ORG?q=10%20km#map"}


def answer(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))


class DesktopActions(unittest.TestCase):
    @patch.object(actions.socket, "getaddrinfo")
    def test_normalize_is_offline_and_idempotent(self, resolve):
        result = actions.normalize(WEB)
        self.assertEqual(result, {"action": "open_url", "url": "https://example.org/?q=10%20km#map"})
        self.assertEqual(actions.normalize(result), result)
        self.assertEqual(actions.normalize(dict(WEB, url="http://Example.org"))["url"], "http://example.org/")
        resolve.assert_not_called()

    def test_disallow_unsafe_targets(self):
        for url in (None, 123, [], "", "--disable-sandbox", "file:///home/ai", "data:text/plain,a",
                    "ftp://example.org", "javascript:alert(1)", "https://localhost",
                    "https://metadata.google.internal", "http://print.local", "https://foo.localhost",
                    "https://[::1]/", "https://127.1", "http://0x7f.0x0.0x0.0x1", "https://2130706433",
                    "https://127.0.0.1/", "https://user@example.org", "https://a:b@example.org",
                    "https://x%40foo.org", "https://example.org:8443", "https://.example.org",
                    "https://example.org\\@bad.org", "https://x.org/\nflag", " https://x.org",
                    "https://δοκιμή.org", "https://xn--pple-43d.org", "https://x.org/" + "a" * 2048):
            with self.subTest(url=url), self.assertRaises(ValueError):
                actions.normalize(dict(WEB, url=url))

    def test_allow_only_typed_actions(self):
        for step in (None, [], {}, {"action": "run", "command": "id"},
                     {"action": "focus_app", "app": []}, {"action": "open_app", "app": "terminal"},
                     {"action": "open_app", "app": "files", "path": "/etc/"},
                     dict(WEB, approved=True), dict(WEB, key="Ctrl+W"), {"action": "open_url"}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                actions.normalize(step)

    @patch.object(actions.subprocess, "Popen")
    @patch.object(actions.socket, "getaddrinfo")
    def test_requires_actual_boolean_approval_and_guest(self, resolve, start):
        with patch.object(actions, "available", return_value=True):
            for approved in (False, None, 1, "yes", {}):
                with self.assertRaises(RuntimeError):
                    actions.execute(WEB, approved=approved)
        with patch.dict(os.environ, {"AIOS_GUEST": "1", "DISPLAY": "host:0"}):
            self.assertFalse(actions.available())
            with self.assertRaises(RuntimeError):
                actions.execute(WEB, approved=True)
        resolve.assert_not_called()
        start.assert_not_called()

    @patch.object(actions, "available", return_value=True)
    @patch.object(actions.subprocess, "Popen")
    @patch.object(actions.socket, "getaddrinfo")
    def test_unresolved_private_and_mixed_dns_are_denied(self, resolve, start, guest):
        for result in ([], [answer("127.0.0.1")], [answer("10.0.2.2")], [answer("::1")],
                       [answer("169.254.169.254")], [answer("224.0.0.1")],
                       [answer("1.1.1.1"), answer("192.168.0.1")]):
            resolve.return_value = result
            with self.assertRaises(RuntimeError):
                actions.execute(WEB, approved=True)
        resolve.side_effect = socket.gaierror()
        with self.assertRaises(RuntimeError):
            actions.execute(WEB, approved=True)
        start.assert_not_called()

    @patch.object(actions, "available", return_value=True)
    @patch.object(actions.subprocess, "Popen")
    @patch.object(actions.socket, "getaddrinfo", return_value=[answer("1.1.1.1")])
    def test_browser_receives_a_single_url_in_a_separate_profile(self, resolve, start, guest):
        with patch.dict(os.environ, {"PROVIDER_SECRET": "test"}):
            actions.execute(WEB, approved=True)
        resolve.assert_called_once_with("example.org", None, type=socket.SOCK_STREAM)
        args, options = start.call_args
        self.assertEqual(args[0][0], "/usr/bin/chromium")
        self.assertIn("--incognito", args[0])
        self.assertIn("--user-data-dir=/home/ai/.config/aios-workflows", args[0])
        self.assertNotIn("--no-sandbox", args[0])
        self.assertEqual(args[0][-2:], ["--new-tab", "https://example.org/?q=10%20km#map"])
        self.assertNotIn("PROVIDER_SECRET", options["env"])
        self.assertEqual(options["env"]["DISPLAY"], ":0")
        self.assertIs(options["shell"], False)

    @patch.object(actions, "available", return_value=True)
    @patch.object(actions.subprocess, "Popen")
    def test_app_launchers_are_fixed(self, start, guest):
        for app, argv in (("editor", ["/usr/bin/mousepad"]), ("files", ["/usr/bin/thunar", "/home/ai"]),
                          ("chat", ["/usr/local/bin/aios-open", "chat"]),
                          ("monitor", ["/usr/local/bin/aios-open", "monitor"])):
            actions.execute({"action": "open_app", "app": app}, approved=True)
            self.assertEqual(start.call_args[0][0], argv)
        actions.execute({"action": "open_app", "app": "browser"}, approved=True)
        self.assertEqual(start.call_args[0][0][-2:], ["--new-window", "about:blank"])

    @patch.object(actions, "available", return_value=True)
    @patch.object(actions.subprocess, "run")
    def test_focus_helper_gets_guest_guard_and_times_out(self, run, guest):
        run.return_value.returncode = 0
        step = {"action": "focus_app", "app": "chat"}
        actions.execute(step, approved=True)
        args, options = run.call_args
        self.assertEqual(args[0][-2:], ["--focus", "chat"])
        self.assertEqual(options["env"]["AIOS_GUEST"], "1")
        self.assertIs(options["shell"], False)
        run.return_value.returncode = 1
        with self.assertRaises(RuntimeError):
            actions.execute(step, approved=True)
        run.side_effect = subprocess.TimeoutExpired("helper", 4)
        with self.assertRaises(RuntimeError):
            actions.execute(step, approved=True)

    @patch.object(actions, "available", return_value=True)
    @patch.object(actions.subprocess, "Popen")
    @patch.object(actions.socket, "getaddrinfo", return_value=[answer("1.1.1.1")])
    def test_stop_after_slow_lookup_cancels_dispatch(self, resolve, start, guest):
        order = []
        resolve.side_effect = lambda *a, **k: order.append("lookup") or [answer("1.1.1.1")]

        def stopped():
            order.append("gate")
            return False

        with self.assertRaises(actions.Cancelled):
            actions.execute(WEB, approved=True, commit=stopped)
        self.assertEqual(order, ["lookup", "gate"])
        start.assert_not_called()
        for refused in (None, 1, "yes"):
            with self.assertRaises(actions.Cancelled):
                actions.execute({"action": "open_app", "app": "editor"}, approved=True,
                                commit=lambda: refused)
        start.assert_not_called()
        self.assertIn("Requested", actions.execute(WEB, approved=True, commit=lambda: True))
        start.assert_called_once()

    @patch.object(actions, "available", return_value=True)
    @patch.object(actions.subprocess, "run")
    def test_focus_checks_the_gate_before_the_helper(self, run, guest):
        with self.assertRaises(actions.Cancelled):
            actions.execute({"action": "focus_app", "app": "chat"}, approved=True, commit=lambda: False)
        run.assert_not_called()

    def test_window_matching_uses_actual_xfce_titles(self):
        for app, group, title in (("files", "thunar", "ai - Thunar"), ("chat", "chromium", "New chat · AI OS"),
                                  ("monitor", "chromium", "Device Monitor · AI OS"),
                                  ("browser", "chromium", "about:blank - Chromium"),
                                  ("editor", "mousepad", "Untitled 1 - Mousepad")):
            matches = [key for key in actions._OPEN if actions._matches(key, group, title)]
            self.assertEqual(matches, [app])
        self.assertFalse(actions._matches("chat", "terminal", "New chat · AI OS"))


if __name__ == "__main__":
    unittest.main()
