"""Offline checks of the Pi image patch commands.

No disk image, debugfs, e2fsck or network: a small in-memory stand-in for
debugfs enforces the same failure modes real debugfs has (mkdir on an existing
folder, writing into a missing folder, overwriting a file) and reports them on
stderr like debugfs does, so patch() exercises its real generation and
verification logic.
"""

import hashlib
import os
from pathlib import Path, PurePosixPath
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from appliance import image as builder

BANNER = "debugfs 1.47.2 (1-Jan-2025)\n"
# Folders a stock Raspberry Pi OS Desktop root filesystem already has.
STOCK = {
    "etc",
    "etc/systemd",
    "etc/systemd/system",
    "etc/systemd/system/multi-user.target.wants",
    "opt",
    "usr",
    "usr/local",
    "usr/local/bin",
    "usr/share",
    "usr/share/applications",
    "usr/share/fonts",
    "usr/share/fonts/truetype",
    "usr/share/fonts/truetype/dejavu",
}


class FakeExt4:
    """Just enough of debugfs's behaviour to catch ordering and integrity bugs."""

    def __init__(self, folders, files=()):
        self.folders = set(folders)
        self.files = {path: (b"", 0o644) for path in files}
        self.links = {}
        self.mkdirs = []
        self.writes = []
        self.probes = []
        self.corrupt = None

    def kind(self, path):
        if path in self.folders:
            return "directory"
        if path in self.files:
            return "regular"
        if path in self.links:
            return "symlink"
        return None

    def parent_ok(self, path):
        parent = str(PurePosixPath(path).parent)
        return parent == "." or parent in self.folders

    def stat(self, path):
        kind = self.kind(path)
        if kind is None:
            return "", f"/{path}: File not found by ext2_lookup \n"
        mode = self.files[path][1] if kind == "regular" else 0o755
        out = f"Inode: 12   Type: {kind}    Mode:  {mode:04o}   Flags: 0x80000\n"
        if kind == "symlink":
            out += f'Fast link dest: "{self.links[path]}"\n'
        return out, ""

    def run(self, line, writable):
        op, *args = line.split()
        paths = [arg.lstrip("/") for arg in args]
        if op == "stat":
            return self.stat(paths[0])
        if op == "dump":
            if self.kind(paths[0]) != "regular":
                return "", f"dump: File not found by ext2_lookup while {args[0]}\n"
            data = self.files[paths[0]][0]
            if paths[0] == self.corrupt:
                data += b"!"
            Path(args[1]).write_bytes(data)
            return "", ""
        if not writable:
            return "", f"{op}: Filesystem opened read/only\n"
        if op == "mkdir":
            self.mkdirs.append(paths[0])
            if self.kind(paths[0]):
                return "", "mkdir: Ext2 directory already exists\n"
            if not self.parent_ok(paths[0]):
                return "", f"mkdir: File not found by ext2_lookup while {args[0]}\n"
            self.folders.add(paths[0])
            return "", ""
        if op == "write":
            source, dest = args[0], paths[1]
            self.writes.append(dest)
            if self.kind(dest):
                return "", f"write: The file '{dest}' already exists\n"
            if not self.parent_ok(dest):
                return "", f"write: File not found by ext2_lookup while {args[1]}\n"
            host = Path(source)
            self.files[dest] = (host.read_bytes(), host.stat().st_mode & 0o7777)
            return f"Allocated inode: {len(self.files) + 20}\n", ""
        if op == "symlink":
            if self.kind(paths[0]) or not self.parent_ok(paths[0]):
                return "", f"symlink: cannot create {args[0]}\n"
            self.links[paths[0]] = args[1]
            return "", ""
        return "", f"{op}: Unknown request\n"

    def subprocess_run(self, args, **kwargs):
        tool = args[0]
        if tool == "e2fsck":
            return subprocess.CompletedProcess(args, 0, "", "")
        if tool != "debugfs" or args[-1] != "root.ext4":
            raise AssertionError(f"Unexpected command {args}")
        if "-R" in args:
            request = args[args.index("-R") + 1]
            self.probes.append(request.split()[1].lstrip("/"))
            out, err = self.run(request, writable=False)
            return subprocess.CompletedProcess(args, 0, out, BANNER + err)
        lines = Path(args[args.index("-f") + 1]).read_text().splitlines()
        stdout, stderr = [], [BANNER]
        for line in lines:
            out, err = self.run(line, writable="-w" in args)
            stdout.append(f"debugfs: {line}\n{out}")
            stderr.append(err)
        return subprocess.CompletedProcess(args, 0, "".join(stdout), "".join(stderr))


class PatchCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        cache = root / "debs"
        cache.mkdir()
        packages = {}
        for name in builder.PACKAGES:
            data = f"stand-in {name} package".encode()
            (cache / (name + ".deb")).write_bytes(data)
            url = "https://example.invalid/" + name
            packages[name] = (url, hashlib.sha256(data).hexdigest())
        self.cache = cache
        self.work = root / "work"
        self.work.mkdir()
        original = Path.cwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, original)
        for context in (
            patch.object(builder, "PACKAGES", packages),
            patch.object(builder, "fetch", side_effect=AssertionError("no network")),
        ):
            context.start()
            self.addCleanup(context.stop)

    def build(self, fs):
        with patch.object(builder.subprocess, "run", side_effect=fs.subprocess_run):
            builder.patch(self.cache)

    def test_font_folder_is_created_before_fonts_are_written(self):
        fs = FakeExt4(STOCK)
        self.build(fs)
        fonts = "usr/share/fonts/truetype/ai-os"
        self.assertIn(fonts, fs.folders)
        for name in ("Manrope.ttf", "Manrope-OFL.txt"):
            data = (builder.ROOT / "web" / name).read_bytes()
            self.assertEqual(fs.files[f"{fonts}/{name}"], (data, 0o644))
        # Never mkdir something the stock image already has.
        self.assertFalse(set(fs.mkdirs) & STOCK)
        self.assertEqual(len(fs.mkdirs), len(set(fs.mkdirs)))
        for owned in builder.OWNED:
            self.assertIn(str(owned), fs.mkdirs)
        self.assertIn("opt/ai-os/browser/chromium.deb", fs.files)
        self.assertEqual(
            fs.files["usr/local/bin/aios-open"][1], 0o755
        )
        for name in builder.STARTUP:
            self.assertEqual(
                fs.links[f"{builder.WANTED}/{name}"], f"/{builder.UNITS}/{name}"
            )
        self.assertFalse(Path("payload").exists())
        self.assertEqual(sorted(p.name for p in Path(".").glob("check-*")), [])

    def test_missing_shared_ancestors_are_created_parents_first(self):
        base = {p for p in STOCK if not p.startswith(("usr/share/fonts", "opt"))}
        fs = FakeExt4(base)
        self.build(fs)
        for folder in ("opt", "usr/share/fonts", "usr/share/fonts/truetype"):
            self.assertIn(folder, fs.mkdirs)
        order = {path: index for index, path in enumerate(fs.mkdirs)}
        for folder in fs.mkdirs:
            parent = str(PurePosixPath(folder).parent)
            if parent in order:
                self.assertLess(order[parent], order[folder])
        # Children of folders known to be missing are not probed.
        self.assertNotIn("usr/share/fonts/truetype/ai-os", fs.probes)
        self.assertNotIn("opt/ai-os/web", fs.probes)

    def test_every_write_has_a_parent_created_earlier(self):
        entries = {
            Path("usr/share/fonts/truetype/ai-os/Manrope.ttf"): None,
            Path("opt/ai-os/web/index.html"): None,
            Path("usr/local/bin/aios-open"): None,
        }
        commands, _, launchers = builder.operations(entries, lambda rel: str(rel) in STOCK)
        made = set(STOCK)
        for command in commands:
            op, *args = command.split()
            target = args[-1].lstrip("/") if op != "symlink" else args[0].lstrip("/")
            self.assertIn(str(PurePosixPath(target).parent), made, command)
            if op == "mkdir":
                self.assertNotIn(target, made)
                made.add(target)
        self.assertEqual(launchers, [Path("usr/local/bin/aios-open")])

    def test_owned_folder_already_in_base_fails_before_writing(self):
        fs = FakeExt4(STOCK | {"usr/share/fonts/truetype/ai-os"})
        with self.assertRaisesRegex(ValueError, "already exists in the base"):
            self.build(fs)
        self.assertEqual(fs.writes, [])

    def test_file_where_a_folder_is_needed_fails_gracefully(self):
        base = {p for p in STOCK if not p.startswith("usr/share/fonts")}
        fs = FakeExt4(base, files=["usr/share/fonts"])
        with self.assertRaisesRegex(ValueError, "not a directory"):
            self.build(fs)
        self.assertEqual(fs.writes, [])

    def test_unreadable_base_is_reported(self):
        def broken(args, **kwargs):
            return subprocess.CompletedProcess(
                args, 0, "", BANNER + "root.ext4: Bad magic number in super-block\n"
            )

        with patch.object(builder.subprocess, "run", side_effect=broken):
            with self.assertRaisesRegex(ValueError, "Cannot inspect"):
                builder.patch(self.cache)

    def test_corrupted_readback_is_still_detected(self):
        fs = FakeExt4(STOCK)
        fs.corrupt = "usr/share/fonts/truetype/ai-os/Manrope.ttf"
        with self.assertRaisesRegex(ValueError, "Readback failed"):
            self.build(fs)


if __name__ == "__main__":
    unittest.main()
