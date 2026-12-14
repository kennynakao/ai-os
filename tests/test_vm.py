"""Disk-free checks of the boot overlay, its ownership and repeat setup."""

import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


path = Path(__file__).resolve().parents[1] / "vm/kernel.py"
spec = importlib.util.spec_from_file_location("aios_kernel", path)
kernel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kernel)


def read_overlay(blob):
    offset = 0
    files = {}
    while True:
        assert blob[offset : offset + 6] == b"070701"
        fields = [int(blob[i : i + 8], 16) for i in range(offset + 6, offset + 110, 8)]
        offset += 110
        name = blob[offset : offset + fields[11] - 1].decode()
        assert blob[offset + fields[11] - 1] == 0
        offset = (offset + fields[11] + 3) & ~3
        if name == "TRAILER!!!":
            return files
        assert name not in files
        assert fields[2:4] == [0, 0]
        files[name] = (fields[1], blob[offset : offset + fields[6]])
        offset = (offset + fields[6] + 3) & ~3


class DesktopTest(unittest.TestCase):
    def test_existing_disk_untouched(self):
        with TemporaryDirectory() as tmp, patch.object(kernel, "VM", Path(tmp)):
            disk = Path(tmp) / "workspace.raw"
            disk.write_bytes(b"user data")
            kernel.disk()
            self.assertEqual(disk.read_bytes(), b"user data")

    def test_overlay_contains_only_project_files(self):
        with TemporaryDirectory() as tmp, patch.object(kernel, "BOOT", Path(tmp)):
            (Path(tmp) / "initramfs-virt").write_bytes(b"")
            kernel.build(False)
            blob = (Path(tmp) / "ai-initramfs").read_bytes()
        self.assertEqual(len(blob) % 512, 0)
        files = read_overlay(blob)
        for name in [
            "aios-init",
            "aios/usr/local/sbin/ai-boot",
            "aios/usr/local/bin/ai-start",
            "aios/usr/local/bin/aios-open",
        ]:
            self.assertEqual(files[name][0], 0o100755)
        self.assertIn("aios/opt/ai-os/system/harnesses.py", files)
        self.assertIn("aios/opt/ai-os/web/app.js", files)
        self.assertIn("aios/opt/ai-os/web/ring.webp", files)
        self.assertIn("aios/usr/share/ai-os/icons/mark.svg", files)
        self.assertIn("aios/usr/share/fonts/truetype/ai-os/Manrope-OFL.txt", files)
        self.assertEqual(files["aios/usr/share/fonts/truetype/ai-os/Manrope.ttf"],
                         files["aios/opt/ai-os/web/Manrope.ttf"])
        self.assertFalse(
            any(
                ".runtime" in name or ".venv" in name or name.startswith("media/") for name in files
            )
        )
