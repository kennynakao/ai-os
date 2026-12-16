#!/usr/bin/env python3
"""Build from a verified stock Pi OS Desktop image without root, mounts or ARM emulation."""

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
    "https://downloads.raspberrypi.com/raspios_arm64/images/"
    "raspios_arm64-2026-12-12/2026-12-12-raspios-trixie-arm64.img.xz"
)
SHA256 = "9fa0e8f8408cc94905b17b168e25cb6809805e3d77c5acf9e88f7598278ed803"
UNITS = Path("etc/systemd/system")
WANTED = UNITS / "multi-user.target.wants"
STARTUP = ("ai-os.service", "ai-os-browser.service")
# Folders only AI OS writes into. The stock base must not already have them.
OWNED = {
    Path("opt/ai-os"),
    Path("usr/share/ai-os"),
    Path("usr/share/fonts/truetype/ai-os"),
}
# Pi OS Desktop defers browser selection to first boot. Bundle the Pi archive's
# ARM64 packages and their one missing Debian dependency so this works offline.
CHROMIUM = "https://archive.raspberrypi.com/debian/pool/main/c/chromium/"
VERSION = "156.0.8078.149-1~deb13u1+rpt1_arm64.deb"
PACKAGES = {
    "chromium": (
        CHROMIUM + "chromium_" + VERSION,
        "244775364b78cd441716ac9e4d29be651521ddc92f78105fc68d34b64c5c7d8e",
    ),
    "chromium-common": (
        CHROMIUM + "chromium-common_" + VERSION,
        "396e940f7178a28194ff42ada926c5b29f6d751a952790295be3a6b571626244",
    ),
    "chromium-sandbox": (
        CHROMIUM + "chromium-sandbox_" + VERSION,
        "10f580dabe8737c434201182b78ddaca53b2cd243ca708171e26a68ce01a867f",
    ),
    "libminizip1t64": (
        "https://deb.debian.org/debian/pool/main/z/zlib/"
        "libminizip1t64_1.3.dfsg+really1.3.1-1+deb13u1_arm64.deb",
        "6e599767b8bae6fa858195c474c6eeab8230dd71c0a6a22dbec2586ff9362fbe",
    ),
}


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch(url, path):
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
            url,
            "-o",
            str(path),
        ],
        check=True,
    )


def stage(folder, *, image=False, cache=None):
    """Copy only program files. No local environment, data, SSH keys or Git metadata."""
    entries = {}
    for area, extensions in [
        ("system", {".py"}),
        (
            "web",
            {".html", ".css", ".js", ".svg", ".png", ".ico", ".webp", ".woff2", ".ttf", ".mjs"},
        ),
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
        "web/workflows.js",
        "web/workflows.css",
        "web/memory.js",
        "web/memory.css",
        "system/desktop_actions.py",
        "system/memory.py",
        "system/vault.py",
        "system/mcp_server.py",
        "system/agent_desktop.py",
        "system/agent_browser.py",
        "system/agent_files.py",
        "system/local_agent.py",
        "system/helper_setup.py",
        "web/agent.js",
        "web/agent.css",
        "system/pqcrypto.py",
        "system/workflows.py",
        "system/compute.py",
        "system/handoff.py",
        "system/search.py",
        "system/relay.py",
        "system/sensors.py",
        "web/workspace.js",
        "web/actions.js",
        "web/actions.css",
        "web/inspector.js",
        "web/inspector.css",
        "web/app.js",
        "web/style.css",
        "web/icon.svg",
    ):
        if Path("opt/ai-os") / required not in entries:
            raise ValueError(f"Missing {required}")
    for asset in ("Manrope.ttf", "Manrope-OFL.txt"):
        entries[Path("usr/share/fonts/truetype/ai-os") / asset] = ROOT / "web" / asset
    entries[Path("usr/share/ai-os/ask.py")] = ROOT / "companion/ask.py"
    for name in ["ai-os.service", "ai-os-venv.service"]:
        entries[UNITS / name] = ROOT / "appliance" / name
    overlay = ROOT / "desktop/overlay"
    if overlay.is_symlink() or not (overlay / "usr/local/bin/aios-open").is_file():
        raise ValueError("Missing desktop overlay")
    for item in sorted(overlay.rglob("*")):
        rel = item.relative_to(overlay)
        if item.is_symlink():
            raise ValueError(f"Symlinks are not allowed in the overlay: {rel}")
        if not item.is_file() or any(
            part.startswith(".") or part == "__pycache__" for part in rel.parts
        ):
            continue
        if not str(rel).startswith(
            ("usr/local/bin/aios-", "usr/share/ai-os/", "usr/share/applications/aios-")
        ):
            raise ValueError(f"Unexpected desktop path: {rel}")
        entries[rel] = item
    if image:
        entries[UNITS / "ai-os-browser.service"] = (
            ROOT / "appliance/ai-os-browser.service"
        )
    for rel, source in entries.items():
        if source.is_symlink() or not re.fullmatch("[A-Za-z0-9_./-]+", str(rel)):
            raise ValueError(f"Unsafe staging name: {rel}")
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        executable = (
            rel.parent == Path("usr/local/bin") or source.stat().st_mode & 0o111
        )
        target.chmod(0o755 if executable else 0o644)
    if image:
        browser = Path("opt/ai-os/browser")
        (folder / browser).mkdir()
        for package, (url, expected) in PACKAGES.items():
            rel = browser / (package + ".deb")
            dest = folder / rel
            if cache:
                shutil.copyfile(cache / rel.name, dest)
            else:
                fetch(url, dest)
            if checksum(dest) != expected:
                raise ValueError(f"{package} SHA256 mismatch")
            dest.chmod(0o644)
            entries[rel] = dest
    for item in folder.rglob("*"):
        if item.is_dir():
            item.chmod(0o755)
    return entries


def extract(image):
    # Keep the MBR, boot partition, partition lengths and trailing bytes intact.
    # In particular, don't replace upstream first-boot and resizing machinery.
    with subprocess.Popen(
        ["xz", "-T3", "-dc", str(image)], stdout=subprocess.PIPE
    ) as proc:
        stream = proc.stdout
        mbr = stream.read(512)
        if mbr[510:] != b"\x55\xaa" or mbr[466] != 0x83:
            raise ValueError("Expected the second MBR partition to be Linux")
        sector, count = struct.unpack_from("<II", mbr, 470)
        for name, length in [
            ("header", sector * 512 - 512),
            ("root.ext4", count * 512),
        ]:
            with open(name, "wb") as dest:
                if name == "header":
                    dest.write(mbr)
                while length:
                    chunk = stream.read(min(length, 1024 * 1024))
                    if not chunk:
                        raise ValueError("Image ended before root partition")
                    # Keep the stock image's empty ext4 space sparse on disk.
                    for pos in range(0, len(chunk), 65536):
                        block = chunk[pos : pos + 65536]
                        if block.count(0) == len(block):
                            dest.seek(len(block), os.SEEK_CUR)
                        else:
                            dest.write(block)
                    length -= len(chunk)
                dest.truncate()
        with open("trailer", "wb") as dest:
            shutil.copyfileobj(stream, dest)
        if proc.wait():
            raise ValueError("Cannot decompress image")


def debugfs_errors(stderr):
    """debugfs always prints a version banner; anything else is an error."""
    return [line for line in stderr.splitlines() if not line.startswith("debugfs ")]


def probe(rel, filesystem="root.ext4"):
    """Read-only: True if /rel is a directory in the base, False if absent."""
    result = subprocess.run(
        ["debugfs", "-R", f"stat /{rel}", filesystem],
        capture_output=True,
        text=True,
        env={**os.environ, "LC_ALL": "C"},
    )
    errors = debugfs_errors(result.stderr)
    if result.returncode == 0 and not errors:
        if re.search(r"Type: directory\b", result.stdout):
            return True
        raise ValueError(f"/{rel} exists in the base image but is not a directory")
    if (
        result.returncode == 0
        and errors
        and all("File not found by ext2_lookup" in line for line in errors)
    ):
        return False
    raise ValueError(f"Cannot inspect /{rel} in the base image: {result.stderr}")


def folders(entries):
    """Every ancestor folder of staged files and startup links, parents first."""
    needed = {WANTED}
    for rel in entries:
        needed.update(parent for parent in rel.parents if parent != Path("."))
    return sorted(needed, key=lambda rel: (len(rel.parts), str(rel)))


def operations(entries, exists):
    """debugfs write commands and read-back checks for staged entries.

    exists(rel) reports whether a folder is already in the stock base. Only
    missing folders are created, always before anything is written into them,
    because debugfs mkdir fails on existing folders and write fails without a
    parent.
    """
    commands = []
    checks = []
    missing = set()
    for rel in folders(entries):
        if any(parent in missing for parent in rel.parents) or not exists(rel):
            missing.add(rel)
            commands.append(f"mkdir /{rel}")
        elif rel in OWNED:
            raise ValueError(f"/{rel} already exists in the base image")
    for i, rel in enumerate(entries):
        commands.append(f"write payload/{rel} /{rel}")
        checks.append(f"dump /{rel} check-{i}")
    for name in STARTUP:
        commands.append(f"symlink /{WANTED}/{name} /{UNITS}/{name}")
        checks.append(f"stat /{WANTED}/{name}")
    launchers = [path for path in entries if path.parent == Path("usr/local/bin")]
    checks.extend(f"stat /{launcher}" for launcher in launchers)
    return commands, checks, launchers


def patch(cache):
    entries = stage(Path("payload"), image=True, cache=cache)
    # debugfs can return 0 even when individual operations fail. Read back every file.
    commands, checks, launchers = operations(entries, probe)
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
        if debugfs_errors(result.stderr):
            raise ValueError(result.stderr)
    for name in STARTUP:
        if f'Fast link dest: "/{UNITS}/{name}"' not in result.stdout:
            raise ValueError(f"Missing startup link for {name}")
    if len(re.findall(r"Type: regular\s+Mode:\s+0755", result.stdout)) != len(
        launchers
    ):
        raise ValueError("Missing or non-executable desktop launcher")
    for i, rel in enumerate(entries):
        if checksum(Path("payload") / rel) != checksum(Path(f"check-{i}")):
            raise ValueError(f"Readback failed for {rel}")
        Path(f"check-{i}").unlink()
    shutil.rmtree("payload")
    print(
        f"Checked {len(entries)} files, service links and desktop launcher.", flush=True
    )
    subprocess.run(["e2fsck", "-fn", "root.ext4"], check=True)


def build(base, output, cache=None):
    for name in ("xz", "debugfs", "e2fsck"):
        if not shutil.which(name):
            raise SystemExit(
                f"{name} not found. Install xz and e2fsprogs and check PATH."
            )
    output.mkdir(parents=True, exist_ok=True)
    out = output / "ai-os-desktop-arm64.img.xz"
    original = Path.cwd()
    with tempfile.TemporaryDirectory(dir=output, prefix="pi-build-") as work:
        os.chdir(work)
        try:
            temporary_base = base is None
            if temporary_base:
                base = Path("base.img.xz")
                fetch(URL, base)
            if checksum(base) != SHA256:
                raise ValueError("Pi image SHA256 mismatch")
            print(
                "Checked Raspberry Pi OS Desktop base. Extracting partitions.",
                flush=True,
            )
            extract(base)
            if temporary_base:
                base.unlink()
            patch(cache)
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
    parser.add_argument(
        "--packages", type=Path, help="folder of pinned ARM64 .deb files"
    )
    args = parser.parse_args()
    if args.stage:
        if any(args.stage.iterdir()):
            parser.error("Use an empty directory for --stage")
        stage(args.stage)
    else:
        build(
            args.base.resolve() if args.base else None,
            args.output.resolve(),
            args.packages.resolve() if args.packages else None,
        )
