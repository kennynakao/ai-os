#!/usr/bin/env python3
"""Build a private ARM64 Chrome disk, without executing Debian package scripts.

The package list is pinned to SHA256 digests from signed Google and Debian
indexes. No proprietary files are redistributed. Refresh pins against verified
InRelease files before releasing a new version. Chrome is not auto-updated on a
read-only disk. Rebuild this disk while Linux is stopped to apply an update.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VM = ROOT / ".runtime/alpine"
PINS = Path(__file__).with_name("chrome-pins.sha256")
GOOGLE = "https://dl.google.com/linux/chrome/deb/"
DEBIAN = "https://deb.debian.org/debian/"
CHROME = "opt/google/chrome"
LIB = "usr/lib/aarch64-linux-gnu"
SIZE = 1024 ** 3


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(data)
    return h.hexdigest()


def pins(file=PINS):
    entries = []
    for line in file.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        sha, name = line.split()
        if (not re.fullmatch("[0-9a-f]{64}", sha)
                or not re.fullmatch(r"pool/main/[\w+./~-]+_(arm64|all)\.deb", name)
                or ".." in PurePosixPath(name).parts):
            raise ValueError("Malformed Chrome package pin")
        base = GOOGLE if name.startswith("pool/main/g/google-chrome-stable/") else DEBIAN
        entries.append((sha, base + name))
    if len({PurePosixPath(url).name for _, url in entries}) != len(entries):
        raise ValueError("Duplicate Chrome package name")
    if sum(url.startswith(GOOGLE) for _, url in entries) != 1:
        raise ValueError("Expected one stable Google Chrome package")
    return entries


def download(cache, entry):
    expected, url = entry
    target = cache / PurePosixPath(url).name
    if target.is_file() and not target.is_symlink() and digest(target) == expected:
        return target
    with tempfile.TemporaryDirectory(dir=cache) as scratch:
        partial = Path(scratch) / "download.deb"
        subprocess.run(["curl", "-q", "-fsSL", "--retry", "2", "--proto", "=https",
                        "--connect-timeout", "20", "--max-time", "900", "-o", str(partial), url],
                       check=True)
        if digest(partial) != expected:
            raise ValueError(f"Unexpected checksum for {target.name}")
        partial.replace(target)
    return target


def payload(stream):
    """Seek the verified Debian ar member containing data, skipping control scripts."""
    if stream.read(8) != b"!<arch>\n":
        raise ValueError("Missing Debian archive header")
    while True:
        header = stream.read(60)
        if len(header) != 60 or header[58:] != b"\x60\n":
            raise ValueError("Expected data.tar.xz in Debian package")
        size = int(header[48:58])
        if size < 0:
            raise ValueError("Invalid ar member length")
        if header[:16].strip().rstrip(b"/") == b"data.tar.xz":
            return tarfile.open(fileobj=stream, mode="r|xz", bufsize=1024 * 256)
        stream.seek(size + size % 2, os.SEEK_CUR)


def extract(package, root):
    # Use only the Chrome distribution, its private libraries and data files.
    # Never extract a maintainer script, system service, or setuid executable.
    with package.open("rb") as stream, payload(stream) as files:
        for member in files:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError("Unsafe archive member")
            if not str(name).startswith((CHROME + "/", LIB + "/", "usr/share/fonts/",
                                         "usr/share/alsa/", "usr/share/libthai/",
                                         "usr/share/doc/", "usr/share/X11/")):
                continue
            dest = root / name
            if member.isdir():
                continue
            if dest.parent.resolve() != dest.parent:
                raise ValueError("Unexpected link in parent directory")
            dest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            if member.issym():
                link = PurePosixPath(member.linkname)
                if link.is_absolute() or not (dest.parent / link).resolve().is_relative_to(root):
                    raise ValueError("External library symlink")
                dest.symlink_to(member.linkname)
            elif member.isfile():
                with files.extractfile(member) as source, dest.open("xb") as out:
                    shutil.copyfileobj(source, out, length=1024 * 1024)
                dest.chmod(0o755 if member.mode & 0o111 else 0o644)


def populate(files, staging):
    for package in files:
        extract(package, staging)
    for directory, _, _ in os.walk(staging):
        Path(directory).chmod(0o755)
    for path in [f"{CHROME}/chrome", f"{LIB}/ld-linux-aarch64.so.1", f"{LIB}/libc.so.6"]:
        with (staging / path).open("rb") as binary:
            header = binary.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\x00":
            raise ValueError("Expected a 64-bit ARM Linux binary")


def build(vm, cache):
    vm.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    program = vm / "mke2fs"
    if not program.is_file():
        raise SystemExit("Run vm/setup-disk.sh before staging Chrome.")
    with ThreadPoolExecutor(max_workers=8) as workers:
        packages = list(workers.map(lambda pin: download(cache, pin), pins()))
    print(f"Verified {len(packages)} Chrome and Debian packages.", flush=True)
    # macOS temporary storage supports real symlinks even on an exFAT project drive.
    with tempfile.TemporaryDirectory() as staging, tempfile.TemporaryDirectory(dir=vm) as dest:
        root = Path(staging).resolve()
        populate(packages, root)
        disk = Path(dest) / "chrome.raw"
        with disk.open("xb") as fp:
            fp.truncate(SIZE)
        env = os.environ.copy()
        if (vm / "mke2fs.conf").is_file():
            env["MKE2FS_CONFIG"] = str(vm / "mke2fs.conf")
        subprocess.run([str(program), "-t", "ext4", "-q", "-F", "-m", "0",
                        "-L", "AIOS_CHROME", "-d", str(root), str(disk)],
                       env=env, check=True)
        disk.replace(vm / "chrome.raw")
    print("Google Chrome disk ready.", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--vm", type=Path, default=VM)
    cli.add_argument("--cache", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    build(args.vm.resolve(), args.cache or args.vm / "chrome-packages")
