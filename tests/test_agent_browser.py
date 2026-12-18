"""Isolated browser tests. The optional integration test serves a synthetic page over the pipe."""
import base64
import os
import threading
from pathlib import Path
import unittest
from unittest.mock import patch

from system import agent_browser as browser


class BrowserTests(unittest.TestCase):
    def test_tool_contract(self):
        b = browser.Browser()
        names = {t["name"] for t in browser.TOOLS}
        self.assertEqual(names, {"browser_" + k for k in
                         ("open", "read", "type", "click", "scroll", "screenshot", "close")})
        for t in browser.TOOLS:
            self.assertFalse(t["inputSchema"]["additionalProperties"])
        with patch.object(browser, "_launch", side_effect=AssertionError):
            for tool, args in [
                ("eval", {"script": "anything"}), ("open", {"url":"https://example.com", "cmd":"any"}),
                ("click", {"ref":3}), ("type", {"ref":"a", "text":"x"*4001}),
                ("scroll", {"pixels":True}), ("scroll", {"pixels":4001}), ("read", {}),
                ("screenshot", {}), ("click", {"ref":"unused"}), ("scroll", {"pixels":5})]:
                with self.assertRaises(ValueError):
                    b.call("browser_"+tool, args)
            self.assertEqual(b.call("browser_close", {}), {"closed":True})

    def test_url_check_precedes_launch_and_applies_to_redirects(self):
        b = browser.Browser()
        with patch.object(browser, "_launch", side_effect=AssertionError), patch.object(b, "_send") as send:
            for url in ("file:///tmp/any", "javascript:void(0)", "data:text/html,a", "about:blank",
                        "http://localhost/", "http://127.0.0.1/", "http://[::1]", "https://u:p@example.com"):
                with self.assertRaises(ValueError):
                    b.call("browser_open", {"url":url})
                b._document({"requestId":"nav","request":{"url":url}})
                send.assert_called_with("Fetch.failRequest", requestId="nav", errorReason="BlockedByClient")
            with patch.object(browser, "_public_domain", side_effect=RuntimeError("Private address")):
                with self.assertRaises(RuntimeError):
                    b.call("browser_open", {"url":"https://example.com/"})

    def test_launch_is_local_and_does_not_forward_credentials(self):
        with patch.dict(os.environ, {"PROVIDER_SECRET":"private"}), patch.object(browser, "_browser", return_value="/test/chrome"), patch.object(browser.subprocess, "Popen") as start:
            _, rx, tx = browser._launch("/synthetic", True)
            os.close(rx)
            os.close(tx)
            cmd = start.call_args.args[0]
            self.assertIn("--remote-debugging-pipe", cmd)
            self.assertEqual("--use-mock-keychain" in cmd, browser.sys.platform == "darwin")
            self.assertIn("--user-data-dir=/synthetic", cmd)
            self.assertNotIn("--no-sandbox", cmd)
            self.assertNotIn("PROVIDER_SECRET", start.call_args.kwargs["env"])
            self.assertFalse(any(arg.startswith("--remote-debugging-port") for arg in cmd))

    @unittest.skipUnless(os.getenv("AIOS_TEST_BROWSER") == "1", "Opt into an isolated headless Chromium")
    def test_real_chromium(self):
        html = """<title>Private demo</title><h2>Checkout</h2>
        <input aria-label="Note"><button onclick="document.querySelector('h2').textContent=document.querySelector('input').value">Show</button>
        <input type="password" value="secret" aria-label="Password"><input type="file">
        <div style="margin-top:1800px">Footer <a href="/more">Next</a></div>"""
        b = browser.Browser(headless=True)
        self.addCleanup(b.close)
        # Hold the second document long enough for an early snapshot to
        # see the old URL. Serve both pages over the pipe, with no network.
        send = b._send
        writing = threading.Lock()

        def serialized(method, **params):
            with writing:
                return send(method, **params)

        def fixture(params):
            if params["request"]["url"].endswith("/more"):
                delayed = threading.Timer(0.35, respond, args=(params,))
                delayed.start()
                self.addCleanup(delayed.join)
            else:
                respond(params)

        def respond(params):
            serialized("Fetch.fulfillRequest", requestId=params["requestId"], responseCode=200,
                    responseHeaders=[{"name":"Content-Type","value":"text/html; charset=utf-8"}],
                    body=base64.b64encode(html.encode()).decode())
        with patch.object(browser, "_public_domain"), patch.object(b, "_document", fixture), \
                patch.object(b, "_send", side_effect=serialized):
            page = b.call("browser_open", {"url":"https://example.com/demo"})
            self.assertEqual(page["title"], "Private demo")
            self.assertEqual([r["label"] for r in page["controls"]], ["Note", "Show"])
            self.assertNotIn("secret", str(page))
            old = page["controls"][1]["ref"]
            value = 'Test “✓” <private>'
            page = b.call("browser_type", {"ref":page["controls"][0]["ref"], "text":value})
            self.assertNotIn(value, str(page))
            with self.assertRaises(ValueError):
                b.call("browser_click", {"ref":old})
            page = b.call("browser_click", {"ref":page["controls"][1]["ref"]})
            self.assertIn(value, page["text"])
            page = b.call("browser_scroll", {"pixels":2200})
            self.assertGreater(page["scrollY"],0)
            self.assertIn("Footer",page["text"])
            self.assertTrue(b.call("browser_screenshot", {})["png"].startswith("iVBOR"))
            page = b.call("browser_click", {"ref":page["controls"][0]["ref"]})
            self.assertEqual(page["url"], "https://example.com/more")
            self.assertIn("Checkout", page["text"])
            profile = Path(b._tmp.name)
            b.close()
            self.assertFalse(profile.exists())
