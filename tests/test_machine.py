"""Exercise VM selection and fallback without executing any system binaries."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "vm")] + sys.path):
    import machine
    import run


class MachineTest(unittest.TestCase):
    def test_diskless_probe_and_matching_guest(self):
        binary = run.EXE.with_name("aios-qemu-hvf")
        with patch.object(machine.platform, "system", return_value="Darwin"), \
             patch.object(machine.platform, "machine", return_value="arm64"), \
             patch.object(machine, "signed_copy", return_value=binary), \
             patch.object(subprocess, "run") as probe:
            profile = machine.select(run.EXE)
            args = probe.call_args[0][0]
            self.assertEqual(args[0], str(binary))
            self.assertNotIn("-drive", args)
            self.assertNotIn("-netdev", args)
            self.assertIn("-S", args)
            self.assertTrue(probe.call_args.kwargs["check"])
            self.assertEqual(profile.cores, 2)
            self.assertEqual(profile.cpu, "host")
            guest = run.command(True, profile=profile)
            self.assertEqual(guest[:len(profile.args())], profile.args())
            self.assertIn("hvf,kernel-irqchip=off", guest)
            self.assertIn("virtio-gpu-pci,xres=1024,yres=768", guest)
            self.assertIn("virtio-keyboard-pci", guest)
            self.assertIn("virtio-tablet-pci", guest)
            self.assertNotIn("qemu-xhci", guest)
            self.assertIn("127.0.0.1:5", guest)
            self.assertEqual(guest[guest.index("-m")+1], "2048")

    def test_authorized_copy_is_local_and_cache_changes_rebuild_it(self):
        with TemporaryDirectory() as tmp, patch.object(machine, "codesign") as sign:
            exe = Path(tmp) / "qemu"
            exe.write_bytes(b"first")
            cached = machine.signed_copy(exe)
            self.assertNotEqual(cached, exe)
            self.assertEqual(cached.read_bytes(), b"first")
            sign.reset_mock()
            self.assertEqual(machine.signed_copy(exe), cached)
            sign.assert_called_once_with("--verify", "--strict", str(cached))
            cached.write_bytes(b"changed")
            self.assertEqual(machine.signed_copy(exe).read_bytes(), b"first")
            exe.write_bytes(b"update")
            self.assertEqual(machine.signed_copy(exe).read_bytes(), b"update")

    def test_probe_failure_falls_back_unless_explicit(self):
        with patch.object(machine.platform, "system", return_value="Darwin"), \
             patch.object(machine.platform, "machine", return_value="arm64"), \
             patch.object(machine, "signed_copy", return_value=run.EXE) as copy, \
             patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("probe", 25)), \
             patch("builtins.print"):
            forced = machine.select(run.EXE, "tcg")
            copy.assert_not_called()
            self.assertEqual(machine.select(run.EXE), forced)
            self.assertEqual(forced.cores, 1)
            self.assertTrue(forced.accel.startswith("tcg"))
            with self.assertRaises(SystemExit):
                machine.select(run.EXE, "hvf")

    def test_compatibility_input_and_displays(self):
        for display, size in (("fast", "960,yres=600"), ("wide", "1280,yres=800")):
            args = run.command(False, display=display, usb=True, ram=2560)
            self.assertIn("virtio-gpu-pci,xres=" + size, args)
            self.assertIn("usb-kbd", args)
            self.assertIn("usb-tablet", args)
            self.assertNotIn("virtio-tablet-pci", args)
            self.assertIn("aios.swcursor=1", args[args.index("-append")+1])
            self.assertEqual(args[args.index("-m")+1], "2560")

    def test_mac_display_is_opt_in_and_preserves_local_viewer(self):
        for window in (False, True):
            args = run.command(False, window=window)
            self.assertEqual(args[args.index("-display")+1], "cocoa" if window else "none")
            self.assertEqual(args[args.index("-vnc")+1], "127.0.0.1:5")
