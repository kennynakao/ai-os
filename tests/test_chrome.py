"""Exercise Chrome staging with artificial Debian packages, never the actual VM."""
import hashlib
import io
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from vm import chrome


HOOK = chrome.ROOT / "vm/guest/usr/local/sbin/ai-chrome"
LAUNCHER = chrome.ROOT / "vm/guest/usr/local/bin/google-chrome-stable"


def package(entries):
    """Build a small ar archive containing an xz-compressed tar payload."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as files:
        for name, value in entries:
            info = tarfile.TarInfo(name)
            if isinstance(value, str):
                info.type = tarfile.SYMTYPE
                info.linkname = value
                files.addfile(info)
            else:
                info.mode = 0o4755
                info.size = len(value)
                files.addfile(info, io.BytesIO(value))
    archive = b"!<arch>\n"
    for name, payload in [("debian-binary", b"2.0\n"), ("control.tar.xz", b"ignored"),
                          ("data.tar.xz", buffer.getvalue())]:
        header = f"{name:<16}{0:<12}{0:<6}{0:<6}{644:<8}{len(payload):<10}`\n"
        archive += header.encode() + payload + b"\n" * (len(payload) % 2)
    return archive


class ChromeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.deb = self.root / "browser.deb"

    def test_pins_limit_sources_and_architectures(self):
        pins = chrome.pins()
        google = [url for digest, url in pins if url.startswith(chrome.GOOGLE)]
        self.assertEqual(len(google), 1)
        self.assertTrue(google[0].endswith("_arm64.deb"))
        self.assertTrue(any("/libc6_" in url for _, url in pins))
        for valid_sha, url in pins:
            self.assertTrue(url.startswith((chrome.GOOGLE, chrome.DEBIAN)))
            self.assertTrue(url.endswith(("_arm64.deb", "_all.deb")))
            self.assertEqual(len(valid_sha), 64)

    def test_verified_cache_and_bad_response(self):
        data = b"expected"
        pin = (hashlib.sha256(data).hexdigest(), chrome.GOOGLE + self.deb.name)
        self.deb.write_bytes(data)
        with patch.object(chrome.subprocess, "run") as fetch:
            self.assertEqual(chrome.download(self.root, pin), self.deb)
            fetch.assert_not_called()
            self.deb.write_bytes(b"old")

            def wrong_content(args, check):
                Path(args[args.index("-o") + 1]).write_bytes(b"wrong")

            fetch.side_effect = wrong_content
            with self.assertRaisesRegex(ValueError, "checksum"):
                chrome.download(self.root, pin)
            self.assertEqual(self.deb.read_bytes(), b"old")

    def test_extract_only_browser_and_private_libraries(self):
        self.deb.write_bytes(package([
            ("./opt/google/chrome/chrome", b"test"),
            ("./usr/lib/aarch64-linux-gnu/libx.so", "libx.so.1"),
            ("./usr/lib/aarch64-linux-gnu/libx.so.1", b"lib"),
            ("./etc/cron.daily/unwanted", b"ignored"),
        ]))
        chrome.extract(self.deb, self.root)
        exe = self.root / chrome.CHROME / "chrome"
        self.assertEqual(exe.read_bytes(), b"test")
        self.assertEqual(exe.stat().st_mode & 0o7777, 0o755)
        self.assertEqual((self.root / chrome.LIB / "libx.so").read_bytes(), b"lib")
        self.assertFalse((self.root / "etc").exists())

    def test_traversal_and_escaping_symlink_rejected(self):
        for name, value in [
            ("../outside", b"bad"),
            ("opt/google/chrome/linked", "/etc"),
            ("usr/lib/aarch64-linux-gnu/linked", "../../../../outside"),
        ]:
            self.deb.write_bytes(package([(name, value)]))
            with self.assertRaises(ValueError):
                chrome.extract(self.deb, self.root)

    def test_guest_scripts_and_browser_isolation(self):
        for script in [HOOK, LAUNCHER]:
            subprocess.run(["sh", "-n", str(script)], check=True)
            self.assertNotIn("--no-sandbox", script.read_text())
        self.assertIn("nosuid,nodev", HOOK.read_text())
        self.assertIn("su - ai", HOOK.read_text())
        self.assertIn("AIOS-chrome", HOOK.read_text())
        self.assertIn("$root/usr/lib/aarch64-linux-gnu", LAUNCHER.read_text())
        self.assertIn("--gtk-version=3", LAUNCHER.read_text())
