#!/usr/bin/env python3
"""Build from a verified stock Pi OS Lite image without root, mounts or ARM emulation."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
URL = (
    "https://downloads.raspberrypi.com/raspios_lite_arm64/images/"
    "raspios_lite_arm64-2026-12-11/2026-12-11-raspios-trixie-arm64-lite.img.xz"
)
SHA256 = "90ecad90745ae6eaaed5d3ae1641496ad076d77a9117a752ed98afbbd6ad92d4"
UNITS = Path("etc/systemd/system")
WANTED = UNITS / "multi-user.target.wants/ai-os.service"


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stage(folder):
    """Copy only program files. No local environment, data, SSH keys or Git metadata."""
    entries = {}
    for area, extensions in [
        ("system", {".py"}),
        ("web", {".html", ".css", ".js", ".svg", ".png", ".ico", ".webp", ".woff2", ".mjs"}),
    ]:
        source = ROOT / area
        if source.is_symlink():
            raise ValueError(f"Unexpected symlink at {source}")
        for item in sorted(source.rglob("*")):
            rel = item.relative_to(ROOT)
            if item.is_symlink():
                raise ValueError(f"Unexpected symlink at {rel}")
            if (
                item.is_file()
                and item.suffix in extensions
                and not any(
                    part.startswith(".") or part in ("node_modules", "__pycache__")
                    for part in rel.parts
                )
            ):
                entries[Path("opt/ai-os") / rel] = item
    for required in (
        "system/__main__.py",
        "web/index.html",
        "web/app.js",
        "web/style.css",
        "web/icon.svg",
    ):
        if Path("opt/ai-os") / required not in entries:
            raise ValueError(f"Missing {required}")
    for name in ["ai-os.service", "ai-os-venv.service"]:
        entries[UNITS / name] = ROOT / "appliance" / name
    for rel, source in entries.items():
        if source.is_symlink() or not re.fullmatch("[A-Za-z0-9_./-]+", str(rel)):
            raise ValueError(f"Unsafe staging name: {rel}")
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o644)
    for item in folder.rglob("*"):
        if item.is_dir():
            item.chmod(0o755)
    return entries


def extract(image):
    # Keep the MBR, boot partition, partition lengths and trailing bytes intact.
    # In particular, don't replace upstream first-boot and resizing machinery.
    with subprocess.Popen(["xz", "-T3", "-dc", str(image)], stdout=subprocess.PIPE) as proc:
        stream = proc.stdout
        mbr = stream.read(512)
        if mbr[510:] != b"\x55\xaa" or mbr[466] != 0x83:
            raise ValueError("Expected the second MBR partition to be Linux")
        sector, count = struct.unpack_from("<II", mbr, 470)
        for name, length in [("header", sector * 512 - 512), ("root.ext4", count * 512)]:
            with open(name, "wb") as dest:
                if name == "header":
                    dest.write(mbr)
                while length:
                    chunk = stream.read(min(length, 1024 * 1024))
                    if not chunk:
                        raise ValueError("Image ended before root partition")
                    dest.write(chunk)
                    length -= len(chunk)
        with open("trailer", "wb") as dest:
            shutil.copyfileobj(stream, dest)
        if proc.wait():
            raise ValueError("Cannot decompress image")


def patch():
    entries = stage(Path("payload"))
    commands = []
    checks = []
    # debugfs can return 0 even when individual operations fail. Read back every file.
    dest = Path("payload/opt/ai-os")
    for obj in [dest] + sorted(dest.rglob("*")):
        if obj.is_dir():
            commands.append("mkdir /" + str(obj.relative_to("payload")))
    for i, rel in enumerate(entries):
        commands.append(f"write payload/{rel} /{rel}")
        checks.append(f"dump /{rel} check-{i}")
    commands.append(f"symlink /{WANTED} /{UNITS}/ai-os.service")
    checks.append(f"stat /{WANTED}")
    for index, lines in enumerate([commands, checks]):
        path = Path("operations")
        path.write_text("\n".join(lines) + "\n")
        result = subprocess.run(
            ["debugfs"] + ([] if index else ["-w"]) + ["-f", str(path), "root.ext4"],
            check=True,
            capture_output=True,
            text=True,
            env={**os.environ, "LC_ALL": "C"},
        )
        if any(line for line in result.stderr.splitlines() if not line.startswith("debugfs ")):
            raise ValueError(result.stderr)
    if f'Fast link dest: "/{UNITS}/ai-os.service"' not in result.stdout:
        raise ValueError("Missing startup link")
    for i, rel in enumerate(entries):
        if checksum(Path("payload") / rel) != checksum(Path(f"check-{i}")):
            raise ValueError(f"Readback failed for {rel}")
    print(f"Checked {len(entries)} files and startup link.", flush=True)
    subprocess.run(["e2fsck", "-fn", "root.ext4"], check=True)


def build(base, output):
    for name in ("xz", "debugfs", "e2fsck"):
        if not shutil.which(name):
            raise SystemExit(f"{name} not found. Install xz and e2fsprogs and check PATH.")
    output.mkdir(parents=True, exist_ok=True)
    out = output / "ai-os-arm64.img.xz"
    original = Path.cwd()
    with tempfile.TemporaryDirectory(dir=output, prefix="pi-build-") as work:
        os.chdir(work)
        try:
            if not base:
                base = Path("base.img.xz")
                subprocess.run(
                    [
                        "curl",
                        "--fail",
                        "--show-error",
                        "--location",
                        "--retry",
                        "3",
                        "--proto",
                        "=https",
                        URL,
                        "-o",
                        str(base),
                    ],
                    check=True,
                )
            if checksum(base) != SHA256:
                raise ValueError("Pi image SHA256 mismatch")
            print("Checked Raspberry Pi OS Lite base. Extracting partitions.", flush=True)
            extract(base)
            patch()
            print("Reassembling image.", flush=True)
            with open("built.xz", "wb") as dst:
                with subprocess.Popen(
                    ["xz", "-T4", "-2", "-c"], stdin=subprocess.PIPE, stdout=dst
                ) as proc:
                    with proc.stdin:
                        for part in ["header", "root.ext4", "trailer"]:
                            with open(part, "rb") as src:
                                shutil.copyfileobj(src, proc.stdin, length=1024 * 1024)
                    if proc.wait():
                        raise ValueError("Compression failed")
            subprocess.run(["xz", "-T3", "-t", "built.xz"], check=True)
            Path("built.xz").replace(out)
            stamp = checksum(out) + "  " + out.name + "\n"
            (output / (out.name + ".sha256")).write_text(stamp)
            print(stamp.strip())
        finally:
            os.chdir(original)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, help="cached, pinned .img.xz")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--stage", type=Path, help="only stage into an empty directory")
    args = parser.parse_args()
    if args.stage:
        if any(args.stage.iterdir()):
            parser.error("Use an empty directory for --stage")
        stage(args.stage)
    else:
        build(args.base.resolve() if args.base else None, args.output.resolve())
