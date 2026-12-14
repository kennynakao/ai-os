#!/usr/bin/env python3
"""Boot the AI OS Linux desktop and expose its display on this Mac only."""

import argparse
import fcntl
import os
import re
import secrets
import signal
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import webbrowser

import kernel
import machine
import viewer

ROOT = kernel.ROOT
VM = kernel.VM
QEMU = ROOT / ".runtime/qemu"
EXE = QEMU / "bin/qemu-system-aarch64"
URL = "http://127.0.0.1:8790/"
LOG = VM / "console.log"
READY = VM / "guest-ready"


def command(host_model, relay_token=None, profile=None, display="compact", usb=False, ram=2048, window=False):
    profile = profile or machine.select(EXE, "tcg")
    width, height = machine.DISPLAYS[display]
    devices = ["qemu-xhci", "usb-kbd", "usb-tablet"] if usb else [
        "virtio-keyboard-pci", "virtio-tablet-pci"
    ]
    append = "console=tty0 console=ttyAMA0 rdinit=/aios-init loglevel=4 panic=1"
    if usb:
        append += " aios.swcursor=1"
    if host_model:
        append += " aios.hostmodel=1"
        if relay_token:
            append += f" aios.sensors={relay_token}"
    # Relative paths avoid escaping a checkout name containing a comma in -drive.
    return [
        *profile.args(),
        "-m",
        str(ram),
        "-no-reboot",
        "-kernel",
        "boot/vmlinuz-virt",
        "-initrd",
        "boot/ai-initramfs",
        "-append",
        append,
        "-drive",
        "if=none,id=root,format=raw,file=workspace.raw,discard=unmap",
        "-device",
        "virtio-blk-pci,drive=root,serial=AIOS-system",
        "-drive",
        "if=none,id=modules,format=raw,file=boot/modloop-virt,readonly=on",
        "-device",
        "virtio-blk-pci,drive=modules,serial=AIOS-modules",
        "-device",
        f"virtio-gpu-pci,xres={width},yres={height}",
        *(arg for device in devices for arg in ("-device", device)),
        "-device",
        "virtio-rng-pci",
        "-netdev",
        "user,id=lan",
        "-device",
        "virtio-net-pci,netdev=lan,romfile=",
        "-chardev",
        "pipe,path=shutdown,id=power",
        "-device",
        "virtio-serial-pci",
        "-device",
        "virtserialport,chardev=power,name=aios.shutdown",
        "-name",
        "AI OS",
        "-display",
        "cocoa" if window else "none",
        "-vnc",
        "127.0.0.1:5",
        "-serial",
        "file:console.log",
        "-monitor",
        "stdio",
    ]


def setup():
    first = not READY.is_file() or not (VM / "workspace.raw").is_file()
    if first and shutil.disk_usage(VM).free < 3 * 1024**3:
        raise SystemExit("Leave at least 3 GiB free for the initial Linux installation.")
    for path, script in [
        (EXE, "setup-qemu.sh"),
        (viewer.RUNTIME / "novnc.js", "setup-viewer.sh"),
        (VM / "mke2fs", "setup-disk.sh"),
    ]:
        if not path.is_file():
            subprocess.run([str(ROOT / "vm" / script)], check=True)
    if first:
        args = [sys.executable, "-B", str(ROOT / "vm/packages.py")]
        subprocess.run(args, check=True)
    if first or not all(
        (kernel.BOOT / name).exists() for name in ["vmlinuz-virt", "modloop-virt", "initramfs-virt"]
    ):
        kernel.fetch()
    kernel.disk()
    kernel.build(first)


def shutdown(vm):
    print("Closing the virtual machine. Waiting for Linux to sync the disk…")
    try:
        try:
            fd = os.open(VM / "shutdown.in", os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, "wb") as channel:
                channel.write(b"poweroff\n")
            vm.wait(timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            vm.stdin.write(b"sendkey ctrl-alt-delete\n")
            vm.stdin.flush()
            vm.wait(timeout=15)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        print("Linux did not shut down. Ending the emulator.")
        vm.stdin.write(b"quit\n")
        vm.stdin.flush()
        vm.wait(timeout=8)
    except BrokenPipeError:
        pass


def stage_from_log(line):
    # Send a fixed label or counts only. Do not forward arbitrary console output.
    progress = re.search(r"\( *(\d+)/(\d+)\) Installing", line)
    if progress:
        return f"Installing Linux packages · {progress[1]} of {progress[2]}"
    if "Executing " in line and ".trigger" in line:
        return "Finishing installation…"
    for token, stage in [
        ("Alpine Linux starting", "Starting Alpine Linux…"),
        ("Preparing first boot", "Preparing first boot…"),
        ("Starting desktop", "Starting desktop services…"),
        ("Linux graphics, input and session services ready", "Starting graphics…"),
        ("Xorg ready", "Opening the Xfce desktop…"),
        ("Shell ready", "ready"),
        ("boot stopped", "Boot stopped. See the launcher window for details."),
    ]:
        if "[AI OS] " + token in line:
            return stage
    return None


def launch(no_browser, host_model, accel, display, usb, roomy, window, lean):
    profile = machine.select(EXE, accel, 3 if roomy else 2)
    ram = 2560 if roomy or not READY.exists() else (1536 if lean or window else 2048)
    width, height = machine.DISPLAYS[display]
    backend = "Hardware acceleration" if profile.accel.startswith("hvf") else "Software emulation"
    print(f"Linux · {backend} · {profile.cores} vCPU · {ram} MiB · {width}×{height}")
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((viewer.HOST, 5905))
    with viewer.ThreadingHTTPServer((viewer.HOST, 8790), viewer.Viewer) as server:
        server.rfb_port = 5905
        server.display_info = f"{backend} | {width}x{height}"
        server.stage = "Starting the Linux kernel…"
        server.relay_token = None
        if host_model and sys.platform == "darwin":
            sys.path.insert(0, str(ROOT))
            from system import sensors

            server.host_sample = sensors.sample
            server.relay_token = secrets.token_hex(16)
        # Private named pipes never listen on a network port.
        for side in ("shutdown.in", "shutdown.out"):
            pipe = VM / side
            if not pipe.exists():
                os.mkfifo(pipe, 0o600)
            if not stat.S_ISFIFO(pipe.lstat().st_mode):
                raise SystemExit(f"Unexpected file at {pipe}")
        LOG.write_text("")
        started = time.monotonic()
        with subprocess.Popen(
            command(host_model, server.relay_token, profile, display, usb, ram, window),
            cwd=VM,
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
        ) as vm:
            try:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                print(f"Linux is booting. Desktop at {URL}   Press Ctrl+C here to stop.")
                if window:
                    print("Direct Mac window. Press Ctrl+C in this terminal for a clean shutdown.")
                elif not no_browser:
                    webbrowser.open(URL)
                with LOG.open(errors="replace") as stream:
                    fragment = ""
                    while vm.poll() is None:
                        # A host read can split a serial message mid-word.
                        lines = (fragment + stream.read()).split("\n")
                        fragment = lines.pop()[-4096:]
                        for line in lines:
                            status = stage_from_log(line)
                            if status:
                                server.stage = status
                            if "[AI OS]" in line:
                                print(f"{time.monotonic() - started:6.1f}s  {line.strip()}")
                            if "[AI OS] Xorg ready" in line:
                                READY.touch()
                        time.sleep(0.5)
                if vm.returncode or not READY.exists():
                    raise SystemExit(f"Linux stopped. Check {LOG}")
            finally:
                if vm.poll() is None:
                    shutdown(vm)
                server.shutdown()


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--window", action="store_true", help="Use a direct Mac display window")
    cli.add_argument("--no-browser", action="store_true", help="Print the display URL only")
    cli.add_argument(
        "--prepare", action="store_true", help="Prepare boot files without starting the VM"
    )
    cli.add_argument("--no-host-model", action="store_true", help="Skip the local Ollama relay")
    cli.add_argument("--accel", choices=["auto", "hvf", "tcg"], default="auto",
                     help="Try Apple hardware acceleration first, require it, or use software")
    cli.add_argument("--display", choices=machine.DISPLAYS, default="compact",
                     help="compact 1024×768, wide 1280×800 or fast 960×600")
    cli.add_argument("--usb", action="store_true", help="Use USB input and a software cursor")
    memory = cli.add_mutually_exclusive_group()
    memory.add_argument("--lean", action="store_true", help="Limit an installed guest to 1.5 GiB")
    memory.add_argument("--roomy", action="store_true",
                     help="Give larger apps 2.5 GiB and three hardware vCPUs")
    args = cli.parse_args()
    VM.mkdir(parents=True, exist_ok=True)
    with (VM / "machine.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"AI OS is already running. Check its native window or {URL}")
            if not args.no_browser and not args.prepare and not args.window:
                webbrowser.open(URL)
            return
        setup()
        if not args.prepare:
            if not args.no_host_model and (ROOT / ".runtime/ollama/ollama").is_file():
                subprocess.run([str(ROOT / "scripts/local-ollama.sh"), "start"], cwd=ROOT)
            launch(args.no_browser, not args.no_host_model, args.accel, args.display, args.usb, args.roomy, args.window, args.lean)


if __name__ == "__main__":

    def interrupt(*_):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        pass
