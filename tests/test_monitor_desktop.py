"""Check the monitor's Pi and Linux VM packages without booting either system."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from appliance import image
from tests.test_vm import read_overlay
from vm import kernel


class MonitorDesktop(unittest.TestCase):
    def test_same_monitor_in_pi_stage_and_existing_guest_overlay(self):
        with TemporaryDirectory() as tmp:
            pi = Path(tmp) / "pi"
            image.stage(pi)
            boot = Path(tmp) / "boot"
            boot.mkdir()
            (boot / "initramfs-virt").touch()
            with patch.object(kernel, "BOOT", boot):
                kernel.build(False)
            guest = read_overlay((boot / "ai-initramfs").read_bytes())
            for path in (
                "usr/local/bin/aios-open",
                "usr/share/applications/aios-monitor.desktop",
                "usr/share/ai-os/icons/monitor.svg",
                "opt/ai-os/web/monitor.html",
                "opt/ai-os/web/monitor.css",
                "opt/ai-os/web/monitor.js",
                "opt/ai-os/web/Manrope.ttf",
                "opt/ai-os/web/icon.svg",
            ):
                with self.subTest(path=path):
                    mode, content = guest["aios/" + path]
                    self.assertEqual((pi / path).read_bytes(), content)
                    if path.endswith("aios-open"):
                        self.assertEqual(mode, 0o100755)
                        self.assertEqual((pi / path).stat().st_mode & 0o777, 0o755)

    def test_browser_fallback_keeps_monitor_local(self):
        with TemporaryDirectory() as tmp:
            fallback = Path(tmp) / "xdg-open"
            fallback.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            fallback.chmod(0o755)
            opener = image.ROOT / "desktop/overlay/usr/local/bin/aios-open"
            result = subprocess.check_output(
                [str(opener), "monitor"], env={"PATH": tmp}, text=True
            )
            self.assertEqual(result.strip(), "http://127.0.0.1:8765/monitor")
