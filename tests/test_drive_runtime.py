"""Exercise portable launches with temporary fixtures, never a live VM or its disk."""

from contextlib import ExitStack
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "vm")] + sys.path):
    import kernel
    import run


class DriveRuntimeTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory())) / "SSD, test"
        vm = self.root / ".runtime/alpine"
        self.raw = vm / "workspace.raw"
        self.qcow = vm / "workspace.qcow2"
        self.portable = self.root / "PORTABLE.json"
        self.ready = vm / "guest-ready"
        self.chrome = vm / "chrome.raw"
        qemu = self.root / ".runtime/qemu"
        exe = qemu / "bin/qemu-system-aarch64"
        remote = self.root / ".runtime/remote"
        for folder in (vm / "boot", exe.parent, remote, qemu / "share", qemu / "lib",
                       self.root / "system", self.root / "web", self.root / "vm/guest"):
            folder.mkdir(parents=True)
        for file in (exe, exe.with_name("qemu-img"), remote / "novnc.js",
                     self.root / "web/Manrope.ttf", self.root / "web/Manrope-OFL.txt",
                     self.root / "vm/init.sh", *(vm / "boot" / name for name in run.BOOT_FILES)):
            file.touch()
        for module in (kernel, run):
            stack.enter_context(patch.multiple(module, VM=vm, ROOT=self.root))
        stack.enter_context(patch.object(kernel, "BOOT", vm / "boot"))
        stack.enter_context(patch.multiple(run, QEMU=qemu, EXE=exe))
        stack.enter_context(patch.object(run.viewer, "RUNTIME", remote))
        stack.enter_context(patch("builtins.print"))

    def test_ambiguous_and_incomplete_bundles_never_get_formatted(self):
        self.portable.write_text("{}")
        for path in (None, self.qcow, self.raw):
            if path:
                path.touch()
            if path == self.raw:
                self.ready.touch()
            with self.assertRaises(SystemExit), patch("subprocess.run") as call:
                kernel.disk()
            call.assert_not_called()
            self.assertEqual(self.raw.exists(), path == self.raw)

    def test_selected_disk_and_optional_chrome(self):
        self.raw.write_bytes(b"raw")
        self.assertEqual(kernel.workspace(), self.raw)
        self.assertIn("if=none,id=root,format=raw,file=workspace.raw,discard=unmap",
                      run.command(False))
        self.assertEqual(run.command(False).count("-drive"), 2)
        self.raw.rename(self.qcow)
        self.portable.touch()
        self.ready.touch()
        self.chrome.touch()
        self.assertEqual(kernel.workspace(), self.qcow)
        kernel.disk()
        self.assertFalse(self.raw.exists())
        args = run.command(False, power="/private/scratch,1/shutdown")
        self.assertIn("if=none,id=root,format=qcow2,file=workspace.qcow2,discard=unmap", args)
        self.assertEqual(args.count("-drive"), 3)
        self.assertIn("if=none,id=chrome,format=raw,file=chrome.raw,readonly=on", args)
        self.assertGreater(args.index("virtio-blk-pci,drive=chrome,serial=AIOS-chrome"),
                           args.index("virtio-blk-pci,drive=modules,serial=AIOS-modules"))
        self.assertIn("pipe,path=/private/scratch,,1/shutdown,id=power", args)

    def test_disposable_cli_never_starts_models_or_writes_to_source(self):
        (self.root / ".runtime/ollama").mkdir()
        (self.root / ".runtime/ollama/ollama").touch()
        self.ready.touch()
        self.chrome.touch()
        self.qcow.write_bytes(b"persistent")
        self.portable.touch()
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}

        def inspect(args, disk, exe, scratch):
            self.assertTrue(args.test and args.no_browser)
            self.assertEqual(disk, scratch / "workspace.qcow2")
            self.assertEqual(exe.parent, scratch / "qemu/bin")
            self.assertEqual((scratch / "chrome.raw").resolve(), self.chrome.resolve())
            self.assertTrue((scratch / "boot/ai-initramfs").is_file())
            self.assertTrue((scratch / "machine.lock").is_file())
            disk.write_bytes(b"disposable")

        with patch.object(sys, "argv", ["run.py", "--test", "--no-browser"]), \
             patch.object(os, "umask"), patch("subprocess.run") as call, \
             patch.object(run, "launch", side_effect=inspect) as launch:
            run.main()
        launch.assert_called_once()
        scratch = launch.call_args.args[-1]
        call.assert_called_once_with(
            [str(run.EXE.with_name("qemu-img")), "create", "-q", "-f", "qcow2", "-F", "qcow2",
             "-b", str(self.qcow), str(scratch / "workspace.qcow2")],
            cwd=scratch, check=True,
        )
        self.assertFalse(scratch.exists())
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob("*")})
        self.assertEqual(self.qcow.read_bytes(), b"persistent")

    def test_metadata_and_guest_permissions_independent_of_host(self):
        bin_dir = self.root / "vm/guest/usr/local/bin"
        bin_dir.mkdir(parents=True)
        program = bin_dir / "ai-start"
        program.touch(mode=0o600)
        source = self.root / "system/engine.py"
        source.touch(mode=0o700)
        (bin_dir / ".DS_Store").touch()
        (self.root / "system/._engine.py").touch()
        with patch.object(kernel, "entry", wraps=kernel.entry) as entries:
            kernel.build(False)
        modes = {call.args[1]: call.args[2] for call in entries.call_args_list}
        self.assertEqual(modes["aios/usr/local/bin/ai-start"], 0o100755)
        self.assertEqual(modes["aios/opt/ai-os/system/engine.py"], 0o100644)
        for asset in ("Manrope.ttf", "Manrope-OFL.txt"):
            self.assertEqual(modes["aios/usr/share/fonts/truetype/ai-os/" + asset], 0o100644)
        self.assertFalse(any("._" in path or ".DS_Store" in path for path in modes))
