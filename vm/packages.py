#!/usr/bin/env python3
"""Cache signed Alpine ARM64 package archives for an offline guest.

Only the guest's apk can install packages. The host verifies index signatures,
archive signatures and data digests without executing target programs.
The dependency walk is a cache planner for one Alpine branch. The guest apk
solver remains responsible for version constraints and install transactions.

Use --plan to inspect the world closure, --check to validate the complete
local cache without a network, or --refresh to replace stale signed indexes.
"""
import argparse
import base64
import concurrent.futures
import hashlib
import io
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1] / ".runtime/alpine/pkgs"
BASE = "https://dl-cdn.alpinelinux.org/alpine/v3.23"
# Secondary mirror is listed at https://mirrors.alpinelinux.org/mirrors.txt.
ASIA = "https://mirror.techlabs.co.kr/alpine/v3.23"
ARCH = "aarch64"
KEY = "alpine-devel@lists.alpinelinux.org-616ae350.rsa.pub"
KEY_SHA256 = "d11f6b21c61b4274e182eb888883a8ba8acdbf820dcc7a6d82a7d9fc2fd2836d"
PACKAGES = """alpine-base dbus dbus-x11 dbus-openrc eudev eudev-openrc
udev-init-scripts-openrc xorg-server xf86-input-libinput xinit xauth xrandr xset
xfce4-panel xfdesktop xfwm4 xfce4-session xfce4-terminal xfce4-settings
xfce4-appfinder thunar mousepad font-dejavu adwaita-icon-theme adwaita-xfce-icon-theme
ca-certificates python3 openssh doas librsvg xkeyboard-config mesa-dri-gallium
xf86-video-fbdev xdg-utils bash xterm e2fsprogs apk-tools-static""".split()


def fetch(url, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".partial")
    try:
        subprocess.run(["curl", "-q", "-fsSL", "--proto", "=https", "--retry", "1",
                        "--connect-timeout", "20", "--max-time", "900", "-o", str(tmp), url],
                       check=True)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)


def member(data):
    stream = zlib.decompressobj(31)
    raw = stream.decompress(data)
    if not stream.eof:
        raise ValueError("Truncated gzip member")
    return raw, stream.unused_data


def tar_item(data, name):
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
        return tar.extractfile(name).read()


def verify_signature(sig, payload):
    key = ROOT / "keys" / KEY
    with tempfile.NamedTemporaryFile() as signature:
        signature.write(tar_item(sig, ".SIGN.RSA." + KEY))
        signature.flush()
        subprocess.run(["openssl", "dgst", "-sha1", "-verify", str(key), "-signature", signature.name],
                       input=payload, check=True, stdout=subprocess.DEVNULL)


def index(repo, check=False, refresh=False):
    key = ROOT / "keys" / KEY
    if not key.exists() and not check:
        fetch("https://alpinelinux.org/keys/" + KEY, key)
    if hashlib.sha256(key.read_bytes()).hexdigest() != KEY_SHA256:
        raise ValueError("Unexpected Alpine signing key")
    path = ROOT / repo / ARCH / "APKINDEX.tar.gz"
    if not check and (refresh or not path.exists()):
        fetch(f"{BASE}/{repo}/{ARCH}/APKINDEX.tar.gz", path)
    sig, payload = member(path.read_bytes())
    verify_signature(sig, payload)
    raw, _ = member(payload)
    for line in tar_item(raw, "APKINDEX").decode().strip().split("\n\n"):
        record = dict(pair.split(":", 1) for pair in line.splitlines())
        record["repo"] = repo
        yield record


def name(dep):
    return re.split("[<>=~]", dep, maxsplit=1)[0]


def resolve(world, check=False, refresh=False):
    packages, providers = {}, {}
    for repo in ("main", "community"):
        for item in index(repo, check=check, refresh=refresh):
            packages[item["P"]] = item
            for alt in item.get("p", "").split():
                providers.setdefault(name(alt), []).append(item)
    selected = {}
    need = list(world)
    satisfied = set()
    while True:
        while need:
            token = name(need.pop())
            if token.startswith("!") or token in satisfied:
                continue
            item = packages.get(token)
            if item is None:
                choices = providers.get(token, [])
                if not choices:
                    raise ValueError(f"No provider for {token}")
                item = max(choices, key=lambda p: int(p.get("k", 0)))
            selected[item["P"]] = item
            satisfied.add(item["P"])
            satisfied.update(name(d) for d in item.get("p", "").split())
            need.extend(item.get("D", "").split())
        for item in packages.values():
            if "i" not in item or item["P"] in satisfied:
                continue
            deps = item["i"].split()
            if deps and all((name(d.lstrip("!")) in satisfied) != d.startswith("!") for d in deps):
                need.append(item["P"])
        if not need:
            return list(selected.values())


def valid(path, item):
    if not path.is_file() or path.stat().st_size != int(item["S"]):
        return False
    # APK v2 uses a signed-index SHA-1 of the gzip control stream. The
    # .PKGINFO in that stream authenticates the data stream via SHA-256.
    try:
        sig, body = member(path.read_bytes())
        meta, payload = member(body)
        control = body[:-len(payload)]
        verify_signature(sig, control)
    except (subprocess.CalledProcessError, zlib.error, tarfile.TarError, KeyError, ValueError):
        return False
    check = "Q1" + base64.b64encode(hashlib.sha1(control).digest()).decode()
    if check != item["C"]:
        return False
    info = tar_item(meta, ".PKGINFO").decode().splitlines()
    return ("datahash = " + hashlib.sha256(payload).hexdigest()) in info


def download(item, mirrors):
    filename = f"{item['P']}-{item['V']}.apk"
    relative = f"{item['repo']}/{ARCH}/{filename}"
    path = ROOT / relative
    if valid(path, item):
        return
    if not mirrors:
        raise ValueError("Missing or invalid package: " + filename)
    for base in mirrors:
        try:
            fetch(f"{base}/{relative}", path)
            if valid(path, item):
                return
            path.unlink(missing_ok=True)
        except subprocess.CalledProcessError:
            continue
    raise ValueError("Could not fetch a verified copy of " + filename)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--without-chromium", action="store_true", help="Omit the optional browser")
    parser.add_argument("--plan", action="store_true", help="Only resolve the package set")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Verify the existing offline cache")
    mode.add_argument("--refresh", action="store_true", help="Get new indexes for the same branch")
    parser.add_argument("--mirror", choices=("cdn", "asia"), default="cdn")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    world = PACKAGES + ([] if args.without_chromium else ["chromium"])
    mirrors = (ASIA, BASE) if args.mirror == "asia" else (BASE, ASIA)
    if args.check:
        mirrors = ()
    targets = sorted(resolve(world, check=args.check, refresh=args.refresh), key=lambda p: -int(p["S"]))
    print(f"{len(targets)} packages, {sum(int(p['S']) for p in targets) / 1e6:.1f} MB compressed, "
          f"{sum(int(p['I']) for p in targets) / 1e6:.1f} MB installed", flush=True)
    if args.plan:
        print(" ".join(p["P"] for p in targets))
        return
    failed = []
    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(download, item, mirrors): item for item in targets}
        for n, future in enumerate(concurrent.futures.as_completed(futures), 1):
            if future.exception():
                failed.append(futures[future]["P"])
                print(future.exception(), flush=True)
            if n % 25 == 0:
                print(n, "/", len(targets), "checked", flush=True)
    if failed:
        raise SystemExit("Failed packages: " + ", ".join(failed))
    manifest = ROOT / "packages.txt"
    if args.check:
        if manifest.read_text().split() != world:
            raise SystemExit("Wrong offline manifest. Rebuild the requested package set.")
    else:
        manifest.write_text("\n".join(world) + "\n")
    print("Verified packages in", ROOT)


if __name__ == "__main__":
    main()
