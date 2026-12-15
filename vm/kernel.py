#!/usr/bin/env python3
"""Fetch Alpine's signed-release image by pinned digest and create a boot overlay."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import struct
import zlib
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / ".runtime/alpine"
BOOT = VM / "boot"
ISO = "https://dl-cdn.alpinelinux.org/alpine/v3.23/releases/aarch64/alpine-virt-3.23.8-aarch64.iso"
HASH = "a7a629b626a7bb9e72590b5ff37261aea99cf3fa5ddd395ca4681f15465a6f94"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(2**20), b""):
            h.update(b)
    return h.hexdigest()


def fetch():
    VM.mkdir(parents=True, exist_ok=True)
    iso = VM / "virt-verified.iso"
    if not iso.exists() or digest(iso) != HASH:
        partial = VM / "virt-verified.iso.partial"
        subprocess.run(
            [
                "curl",
                "-fLsS",
                "--retry",
                "3",
                "--proto",
                "=https",
                "--continue-at",
                "-",
                "-o",
                str(partial),
                ISO,
            ],
            check=True,
        )
        if digest(partial) != HASH:
            raise SystemExit(
                "Unexpected Alpine image checksum. Check the download before retrying."
            )
        partial.replace(iso)
    tar = shutil.which("bsdtar")
    if tar is None:
        raise SystemExit("Install libarchive-tools for bsdtar.")
    with tempfile.TemporaryDirectory(dir=VM) as tmp:
        subprocess.run(
            [tar, "-xf", str(iso), "boot/vmlinuz-virt", "boot/initramfs-virt", "boot/modloop-virt"],
            cwd=tmp,
            check=True,
        )
        extracted = Path(tmp) / "boot"
        kernel = extracted / "vmlinuz-virt"
        data = kernel.read_bytes()
        # Both QEMU direct boot and Apple Virtualization need a raw ARM64 Image.
        if data[4:8] == b"zimg" and data[24:28] == b"gzip":
            offset, length = struct.unpack_from("<II", data, 8)
            data = zlib.decompress(data[offset : offset + length], 31)
        elif data[:2] == b"\x1f\x8b":
            data = zlib.decompress(data, 31)
        if data[56:60] != b"ARMd":
            raise ValueError("Expected a raw ARM64 Linux kernel.")
        kernel.chmod(0o600)
        kernel.write_bytes(data)
        BOOT.mkdir(exist_ok=True)
        for path in extracted.iterdir():
            if path.name in ("vmlinuz-virt", "initramfs-virt", "modloop-virt"):
                path.replace(BOOT / path.name)
    print("Verified Alpine 3.23.8 boot files.")


def entry(dest, name, mode, n, src=None):
    """Write a Linux initramfs newc entry. All content is owned by root."""
    name = name.encode() + b"\x00"
    size = src.stat().st_size if src else 0
    nums = [n, mode, 0, 0, 1, 0, size, 0, 0, 0, 0, len(name), 0]
    dest.write(b"070701" + "".join("%08x" % v for v in nums).encode() + name)
    dest.write(b"\0" * (-dest.tell() % 4))
    if src:
        with src.open("rb") as source:
            shutil.copyfileobj(source, dest, 1024 * 1024)
    dest.write(b"\0" * (-dest.tell() % 4))


def build(bootstrap, output_dir=None):
    sections = {
        "aios-init": ROOT / "vm/init.sh",
        "aios/usr/share/ai-os/ask.py": ROOT / "companion/ask.py",
    }
    sections.update(
        {
            "aios/" + str(src.relative_to(ROOT / "vm/guest")): src
            for src in (ROOT / "vm/guest").rglob("*")
            if src.is_file()
        }
    )
    overlay = ROOT / "desktop/overlay"
    for src in overlay.rglob("*"):
        if src.is_file():
            sections["aios/" + str(src.relative_to(overlay))] = src
    for asset in ("Manrope.ttf", "Manrope-OFL.txt"):
        sections["aios/usr/share/fonts/truetype/ai-os/" + asset] = ROOT / "web" / asset
    for name in ["system", "web"]:
        for src in (ROOT / name).iterdir():
            if src.suffix in (".py", ".js", ".html", ".css", ".svg", ".webp", ".ttf"):
                sections["aios/opt/ai-os/" + name + "/" + src.name] = src
    if bootstrap:
        cache = VM / "pkgs"
        if not (cache / "packages.txt").is_file():
            raise SystemExit("Prepare Alpine packages before building the initial VM.")
        for src in cache.rglob("*"):
            if src.suffix in (".apk", ".pub") or src.name in ("APKINDEX.tar.gz", "packages.txt"):
                sections["media/pkgs/" + str(src.relative_to(cache))] = src
    # Finder can create AppleDouble companions for every file on exFAT.
    sections = {
        name: src for name, src in sections.items()
        if not any(part in (".DS_Store", "__pycache__") or part.startswith("._")
                   for part in Path(name).parts)
    }
    output_dir = output_dir or BOOT
    dest = output_dir / "boot.tmp"
    seen = set()
    with dest.open("wb") as out:
        with (BOOT / "initramfs-virt").open("rb") as base:
            shutil.copyfileobj(base, out)
        out.write(b"\0" * (-out.tell() % 4))
        for name, source in sorted(sections.items()):
            for parent in reversed(Path(name).parents):
                if str(parent) != "." and str(parent) not in seen:
                    seen.add(str(parent))
                    entry(out, str(parent), stat.S_IFDIR | 0o755, len(seen))
            assert not source.is_symlink()
            seen.add(name)
            # exFAT can present every file as executable. Preserve Linux modes by
            # destination, independent of the filesystem hosting this checkout.
            executable = name == "aios-init" or name.startswith(
                ("aios/usr/local/bin/", "aios/usr/local/sbin/")
            )
            mode = 0o755 if executable else 0o644
            entry(out, name, stat.S_IFREG | mode, len(seen), source)
        entry(out, "TRAILER!!!", 0, len(seen) + 1)
        out.write(b"\0" * (-out.tell() % 512))
    dest.replace(output_dir / "ai-initramfs")
    print("Boot image ready.", len(sections), "files")


def workspace(directory=None):
    """Resolve the installed disk or a new local RAW path. Never guess between disks."""
    directory = directory or VM
    raw = directory / "workspace.raw"
    qcow = directory / "workspace.qcow2"
    if os.path.lexists(directory.parent.parent / "PORTABLE.json") or os.path.lexists(qcow):
        if not qcow.is_file() or not (directory / "guest-ready").is_file():
            raise SystemExit("Incomplete portable VM. Restore workspace.qcow2 and guest-ready.")
        if os.path.lexists(raw):
            raise SystemExit("Both workspace.raw and workspace.qcow2 exist. No disk selected.")
        return qcow
    return raw


def disk():
    fn = workspace()
    if fn.exists():
        return
    exe = VM / "mke2fs"
    program = str(exe) if exe.exists() else shutil.which("mke2fs")
    if not program:
        raise SystemExit("Missing mke2fs. Run vm/setup-disk.sh first.")
    env = os.environ.copy()
    if (VM / "mke2fs.conf").is_file():
        env.update(MKE2FS_CONFIG=str(VM / "mke2fs.conf"))
    with tempfile.TemporaryDirectory(dir=VM) as t:
        new = Path(t) / "workspace.raw"
        with new.open("xb") as f:
            f.truncate(8 * 1024**3)
        subprocess.run(
            [program, "-F", "-q", "-t", "ext4", "-m", "1", "-L", "AIOS_ROOT", str(new)],
            env=env,
            check=True,
        )
        # Never format an existing user volume or a device.
        os.link(new, fn)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--bootstrap", action="store_true", help="Include the offline signed package cache"
    )
    parser.add_argument("--skip-download", action="store_true")
    args = parser.parse_args()
    if not args.skip_download:
        fetch()
    disk()
    build(args.bootstrap)
