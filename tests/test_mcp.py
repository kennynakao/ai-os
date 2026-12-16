"""Protocol framing, capability boundaries and the real stdio entry point."""
from contextlib import closing
import io
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch
import unittest

from system import mcp_server as mcp


def request(key, method, **params):
    return dict(id=key, jsonrpc="2.0", method=method, params=params)


def hello():
    return [request(1, "initialize", protocolVersion="2025-11-25", capabilities={},
                    clientInfo=dict(name="qa", version="1")),
            dict(jsonrpc="2.0", method="notifications/initialized")]


class TestMCP(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "tasks"

    def exchange(self, *requests, **opts):
        raw = "".join(json.dumps(r) + "\n" for r in requests).encode()
        out = io.StringIO()
        with closing(mcp.Tools(self.root, **opts)) as tools:
            mcp.serve(tools, io.BytesIO(raw), out)
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_new_discovery_and_legacy_init(self):
        meta = {mcp.NAMESPACE + "protocolVersion": mcp.MODERN,
                mcp.NAMESPACE + "clientInfo": {"name": "qa", "version": "1"},
                mcp.NAMESPACE + "clientCapabilities": {}}
        a, b, c = self.exchange(request(1, "server/discover", _meta=meta),
                                request(2, "tools/list", _meta=meta),
                                request(3, "ping", _meta={mcp.NAMESPACE+"protocolVersion": "future"}))
        self.assertEqual(a["result"]["supportedVersions"][0], mcp.MODERN)
        self.assertEqual(b["result"]["resultType"], "complete")
        self.assertEqual({v["name"] for v in b["result"]["tools"]}, mcp.READ)
        self.assertEqual(c["error"]["code"], -32022)
        a, b, c = self.exchange(request(0, "tools/list"), *hello(), request(2, "tools/list"))
        self.assertIn("error", a)
        self.assertNotIn("resultType", b["result"])
        self.assertEqual(len(c["result"]["tools"]), 3)

    def test_stdio_subprocess_write_and_read(self):
        calls = hello() + [request(2, "tools/call", name="file_write",
                                   arguments={"path":"welcome.txt", "text":"hi\nこんにちは"}),
                           request(3, "tools/call", name="file_read", arguments={"path":"welcome.txt"})]
        raw = b'[:bad]\n' + "".join(json.dumps(i)+"\n" for i in calls).encode()
        child = subprocess.run([sys.executable, "-B", "-m", "system.mcp_server",
                                "--root", str(self.root), "--write"], input=raw, capture_output=True,
                               timeout=10, cwd=Path(__file__).resolve().parents[1], check=True)
        bad, init, wrote, read = map(json.loads, child.stdout.splitlines())
        self.assertEqual(bad["error"]["code"], -32700)
        self.assertEqual(init["result"]["protocolVersion"], "2025-11-25")
        self.assertFalse(wrote["result"]["isError"])
        self.assertEqual(json.loads(read["result"]["content"][0]["text"])["text"], "hi\nこんにちは")
        self.assertNotIn("こんにちは".encode(), child.stderr)

    @unittest.skipUnless(os.name == "posix", "POSIX launcher")
    def test_launcher_from_another_directory_with_clean_stdout(self):
        # Run from an empty environment checkout, never touch the operator's venv.
        repo = Path(__file__).resolve().parents[1]
        clone = self.root.parent / "working copy"
        (clone / "scripts").mkdir(parents=True)
        launcher = clone / "scripts" / "agent-mcp"
        shutil.copy2(repo / "scripts" / "agent-mcp", launcher)
        shutil.copytree(repo / "system", clone / "system", ignore=shutil.ignore_patterns("__pycache__"))
        calls = hello() + [request(2, "tools/list")]
        wire = "".join(json.dumps(v) + "\n" for v in calls).encode()
        for _ in range(2):
            response = subprocess.run([str(launcher), "--root", str(self.root)],
                                      cwd=clone.parent, input=wire, capture_output=True,
                                      timeout=20, check=True)
            init, listing = map(json.loads, response.stdout.splitlines())
            self.assertIn("serverInfo", init["result"])
            self.assertEqual({t["name"] for t in listing["result"]["tools"]}, mcp.READ)
        self.assertTrue((clone / ".venv/pyvenv.cfg").is_file())

    def test_no_privilege_upgrade_or_escape(self):
        req = [request(t, "tools/call", name=t, arguments={"path": "a", "text": "ok"})
               for t in ("file_write","browser_open","desktop_click","shell")]
        replies = self.exchange(*hello(), *req, request(8, "tools/call", name="file_read",
                                                       arguments={"path":"../private.txt"}))
        self.assertTrue(all("error" in r for r in replies[1:5]))
        self.assertTrue(replies[-1]["result"]["isError"])
        self.assertFalse((self.root / "a").exists())

    def test_operator_root_excludes_keys_app_and_data(self):
        with patch.dict(os.environ, AIOS_KEY_DIR=str(self.root / 'keys')):
            for d in (self.root, self.root/'keys', self.root/'keys/child', Path.home(),
                      Path(mcp.__file__).resolve().parent):
                with self.assertRaises(ValueError):
                    mcp.agent_root(d)
        with self.assertRaises(ValueError):
            mcp.agent_root(self.root, self.root/'data')
        with patch.object(mcp.desktop_actions, "available", return_value=False):
            with self.assertRaises(RuntimeError):
                mcp.Tools(self.root, desktop=True)

    def test_image_and_malformed_input(self):
        with patch.object(mcp.agent_browser.Browser, "call", return_value={"png":"abcd"}):
            r = self.exchange(*hello(), request(3, "tools/call", name="browser_screenshot"),
                              request(4, "tools/call", name="file_read", arguments=[]), browser=True)
        self.assertEqual(r[1]["result"]["content"][0], {"type":"image","mimeType":"image/png","data":"abcd"})
        self.assertEqual(r[2]["error"]["code"], -32602)
        with closing(mcp.Tools(self.root)) as tools:
            out = io.StringIO()
            mcp.serve(tools, io.BytesIO(b'0'*(mcp.LIMIT+7)+b'\n[]\n'), out)
            self.assertEqual([json.loads(x)["error"]["code"] for x in out.getvalue().splitlines()],
                             [-32700,-32600])
