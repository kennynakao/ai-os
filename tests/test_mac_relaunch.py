"""Exercise Service.start against real file leases and controlled loopback servers.

The initial owner's first health request provides the handshake for releasing the
lock. No timing assumption about the native launch is required.
"""
from contextlib import contextmanager, ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

from system.instance import Lease

ROOT = Path(__file__).resolve().parents[1]

DRIVER = r"""
import Foundation
@main @MainActor struct Relaunch {
    static func main() async {
        let service = Service(example: false)
        let start = Task { try await service.start() }
        let timer = Task {
            try await Task.sleep(for: .seconds(5))
            start.cancel()
        }
        do {
            let url = try await start.value
            print("ready", url.port!, service.child?.processIdentifier ?? 0)
        } catch {
            print("failed", error.localizedDescription)
        }
        timer.cancel()
        await service.stop()
    }
}
"""

# The replacement uses the real workspace lease logic, but no models, vault,
# desktop APIs, account data, or GUI. Only this child should write launches.
CHILD = r"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json, os, sys
from pathlib import Path
from .instance import Lease

home = Path(os.environ['AIOS_HOME'])
with (home / 'launches').open('a') as log:
    print(os.getpid(), file=log)
port = int(sys.argv[-1])
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        assert self.path == '/api/health'
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(app='ai-os', version=os.environ['TEST_VERSION'],
                                        workspace=lease.identity)).encode())
    def log_message(self, *args):
        pass
with Lease(home, port) as lease, HTTPServer(('127.0.0.1', port), Handler) as server:
    server.serve_forever()
"""


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc'), 'requires macOS and Swift')
class RelaunchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bundle = tempfile.TemporaryDirectory()
        cls.addClassCleanup(bundle.cleanup)
        root = Path(bundle.name) / 'Test App.app/Contents'
        cls.driver = root / 'MacOS/AIOS'
        cls.driver.parent.mkdir(parents=True)
        plist = ROOT / 'macos/Info.plist'
        shutil.copy(plist, root)
        cls.version = plistlib.loads(plist.read_bytes())['CFBundleShortVersionString']
        resources = root / 'Resources'
        package = resources / 'AIOS/system'
        package.mkdir(parents=True)
        shutil.copy(ROOT / 'system/instance.py', package)
        (package / '__init__.py').touch()
        (package / '__main__.py').write_text(CHILD)
        interpreter = resources / 'Runtime/bin/python3'
        interpreter.parent.mkdir(parents=True)
        interpreter.symlink_to(sys.executable)
        source = root / 'Driver.swift'
        source.write_text(DRIVER)
        subprocess.run(['swiftc', ROOT / 'macos/Service.swift', source, '-o', cls.driver],
                       check=True, timeout=120)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / 'Profile/data'
        self.home.mkdir(parents=True, mode=0o700)
        self.home.parent.chmod(0o700)
        self.launches = self.home / 'launches'
        self.env = dict(HOME=str(self.root), PATH='/usr/bin:/bin', TEST_VERSION=self.version,
                        AIOS_MAC_DATA_ROOT=str(self.home.parent), AIOS_AGENT_ROOT=str(self.root / 'Agent'),
                        AIOS_CLAUDE_CLI=str(self.root / 'absent'), AIOS_CODEX_CLI=str(self.root / 'absent'))

    @contextmanager
    def owner(self, reply):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                identity = reply(lease)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(dict(app='ai-os', version=version, workspace=identity)).encode())

        version = self.version
        with HTTPServer(('127.0.0.1', 0), Handler) as server, Lease(self.home, server.server_port) as lease:
            thread = threading.Thread(target=server.serve_forever, args=(.025,), daemon=True)
            thread.start()
            try:
                yield server.server_port, lease
            finally:
                server.shutdown()
                thread.join(2)

    def launch(self):
        result = subprocess.run([self.driver], cwd=self.root, env=self.env, capture_output=True,
                                text=True, timeout=12, check=True)
        self.assertTrue(result.stdout.startswith('ready '), result.stdout + result.stderr)
        return tuple(map(int, result.stdout.split()[1:]))

    def test_old_owner_releases_during_probe(self):
        def finish(lease):
            lease.close()
            return lease.identity  # Even a valid late reply cannot authorize an unlocked port.

        with self.owner(finish) as (_, old):
            port, pid = self.launch()
            self.assertIsNone(old.fd)
            self.assertGreater(pid, 0)
            self.assertEqual(self.launches.read_text().splitlines(), [str(pid)])
            self.assertEqual(json.loads((self.home / 'service.json').read_text()), dict(port=port, pid=pid))
            self.assertEqual((self.home / 'workspace.id').read_text().strip(), old.identity)

    def test_healthy_external_owner_is_reused_and_left_running(self):
        with self.owner(lambda lease: lease.identity) as (port, owner):
            self.assertEqual(self.launch(), (port, 0))
            self.assertIsNotNone(owner.fd)
            self.assertFalse(self.launches.exists())


    def test_new_external_owner_wins_handoff(self):
        with ExitStack() as stack:
            replacement = []
            def swap(lease):
                lease.close()
                port, _ = stack.enter_context(self.owner(lambda new: new.identity))
                replacement.append(port)
                return lease.identity

            stack.enter_context(self.owner(swap))
            port, pid = self.launch()
            self.assertEqual(replacement, [port])
            self.assertEqual(pid, 0)
            self.assertFalse(self.launches.exists())

    def test_wrong_workspace_response_is_rejected_without_starting_a_writer(self):
        seen = []
        def reply(lease):
            seen.append(lease.identity)
            if len(seen) == 1:
                return '0' * 32 if lease.identity != '0' * 32 else '1' * 32
            return lease.identity

        with self.owner(reply) as (port, _):
            self.assertEqual(self.launch(), (port, 0))
            self.assertEqual(len(seen), 2)
            self.assertFalse(self.launches.exists())
