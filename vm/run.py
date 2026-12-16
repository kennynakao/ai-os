#!/usr/bin/env python3
"""Boot the AI OS Linux desktop and expose its display on this Mac only."""

import argparse
import contextlib
import fcntl
import os
import re
import secrets
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

if __name__ == "__main__":
    # Also support direct invocation on a read-only drive without python -B.
    sys.dont_write_bytecode = True

import filebridge
import kernel
import machine
import viewer

ROOT = kernel.ROOT
VM = kernel.VM
QEMU = ROOT / ".runtime/qemu"
EXE = QEMU / "bin/qemu-system-aarch64"
URL = "http://127.0.0.1:8790/"
BOOT_FILES = ("vmlinuz-virt", "modloop-virt", "initramfs-virt")


def command(host_model, relay_token=None, profile=None, display="compact", usb=False, ram=2048,
            window=False, *, disk=None, power="shutdown", rfb_port=5905, files_token=None):
    disk = disk or kernel.workspace()
    disk_format = disk.suffix[1:]
    chrome = []
    if (disk.parent / "chrome.raw").is_file():
        chrome = [
            "-drive", "if=none,id=chrome,format=raw,file=chrome.raw,readonly=on",
            "-device", "virtio-blk-pci,drive=chrome,serial=AIOS-chrome",
        ]
    profile = profile or machine.select(EXE, "tcg")
    width, height = machine.DISPLAYS[display]
    devices = ["qemu-xhci", "usb-kbd", "usb-tablet"] if usb else [
        "virtio-keyboard-pci", "virtio-tablet-pci"
    ]
    append = "console=tty0 console=ttyAMA0 rdinit=/aios-init loglevel=4 panic=1"
    if usb:
        append += " aios.swcursor=1"
    if files_token:
        append += f" aios.files={files_token}"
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
        f"if=none,id=root,format={disk_format},file={disk.name},discard=unmap",
        "-device",
        "virtio-blk-pci,drive=root,serial=AIOS-system",
        "-drive",
        "if=none,id=modules,format=raw,file=boot/modloop-virt,readonly=on",
        "-device",
        "virtio-blk-pci,drive=modules,serial=AIOS-modules",
        *chrome,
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
        "pipe,path=" + str(power).replace(",", ",,") + ",id=power",
        "-device",
        "virtio-serial-pci",
        "-device",
        "virtserialport,chardev=power,name=aios.shutdown",
        "-name",
        "AI OS",
        "-display",
        "cocoa" if window else "none",
        "-vnc",
        f"127.0.0.1:{rfb_port - 5900}",
        "-serial",
        "file:console.log",
        "-monitor",
        "stdio",
    ]


def setup():
    disk = kernel.workspace()
    first = not (VM / "guest-ready").is_file() or not disk.is_file()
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
    if first or not all((kernel.BOOT / name).is_file() for name in BOOT_FILES):
        kernel.fetch()
    kernel.disk()
    kernel.build(first)
    return disk, EXE


def prepare_test(scratch, base=None):
    """Use an installed base read-only. Only the private scratch tree is writable."""
    base = base or kernel.workspace()
    image_tool = EXE.with_name("qemu-img")
    needed = [
        base, base.parent / "guest-ready", EXE, image_tool, viewer.RUNTIME / "novnc.js",
        *(kernel.BOOT / name for name in BOOT_FILES),
    ]
    for path in needed:
        if not path.is_file():
            raise SystemExit(f"Test mode needs an installed VM. Missing {path}")

    # The HVF helper may sign a sibling executable. Keep that cache local even
    # when the source drive is writable and has no existing signature cache.
    binary = scratch / "qemu/bin" / EXE.name
    binary.parent.mkdir(parents=True)
    shutil.copyfile(EXE, binary)
    binary.chmod(0o700)
    for name in ("lib", "share"):
        (scratch / "qemu" / name).symlink_to(QEMU / name, target_is_directory=True)

    boot = scratch / "boot"
    boot.mkdir()
    for name in ("vmlinuz-virt", "modloop-virt"):
        (boot / name).symlink_to(kernel.BOOT / name)
    if (base.parent / "chrome.raw").is_file():
        (scratch / "chrome.raw").symlink_to(base.parent / "chrome.raw")
    kernel.build(False, output_dir=boot)
    overlay = scratch / "workspace.qcow2"
    subprocess.run(
        [str(image_tool), "create", "-q", "-f", "qcow2", "-F", base.suffix[1:],
         "-b", str(base), str(overlay)],
        check=True, cwd=scratch,
    )
    print(f"Test session using {base}. Guest changes will be discarded on exit.")
    return overlay, binary


def shutdown(vm, power):
    print("Closing the virtual machine. Waiting for Linux to sync the disk…")
    try:
        try:
            fd = os.open(power.with_suffix(".in"), os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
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


def display_port():
    """Pick a loopback display without attaching to an older guest."""
    import errno

    for port in range(5905, 5916):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((viewer.HOST, port))
                sock.listen()
            except OSError as error:
                if error.errno == errno.EADDRINUSE:
                    continue
                raise
            return port
    raise SystemExit("No free AI OS display port in 5905–5915.")


def launch(args, disk, exe, scratch):
    host_model = not args.no_host_model and not args.test
    log = disk.parent / "console.log"
    ready = args.disk_directory / "guest-ready"
    profile = machine.select(exe, args.accel, 3 if args.roomy else 2)
    ram = 2560 if args.roomy or not ready.exists() else (1536 if args.lean or args.window else 2048)
    width, height = machine.DISPLAYS[args.display]
    backend = "Hardware acceleration" if profile.accel.startswith("hvf") else "Software emulation"
    print(f"Linux · {backend} · {profile.cores} vCPU · {ram} MiB · {width}×{height}")
    rfb_port = display_port()
    if rfb_port != 5905:
        print(f"Using local display port {rfb_port}. The usual port is busy.")
    with contextlib.ExitStack() as stack:
        server = stack.enter_context(viewer.ThreadingHTTPServer((viewer.HOST, 8790), viewer.Viewer))
        server.transfers = None
        if not args.test and not args.no_file_transfer:
            try:
                server.transfers = stack.enter_context(contextlib.closing(
                    filebridge.Transfers(scratch, args.share_mac)))
            except (OSError, filebridge.Problem) as exc:
                raise SystemExit(f"Cannot share the selected folder: {exc}")
            if server.transfers.folder:
                print(f"Linux can search and copy files under {server.transfers.folder} until revoked.")
        server.rfb_port = rfb_port
        server.display_info = f"{backend} | {width}x{height}"
        server.stage = "Starting the Linux kernel…"
        server.relay_token = None
        if host_model and sys.platform == "darwin":
            sys.path.insert(0, str(ROOT))
            from system import sensors

            server.host_sample = sensors.sample
            server.relay_token = secrets.token_hex(16)
        # exFAT has no FIFOs. A new private directory holds them on the Mac.
        power = scratch / "shutdown"
        for suffix in (".in", ".out"):
            os.mkfifo(power.with_suffix(suffix), 0o600)
        print(f"Shutdown pipe: {power.with_suffix('.in')}")
        log.write_text("")
        started = time.monotonic()
        with subprocess.Popen(
            command(host_model, server.relay_token, profile, args.display, args.usb, ram,
                    args.window, disk=disk, power=power, rfb_port=rfb_port,
                    files_token=server.transfers.token if server.transfers else None),
            cwd=disk.parent,
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
        ) as vm:
            try:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                print(f"Linux is booting. Desktop at {URL}   Press Ctrl+C here to stop.")
                if args.window:
                    print("Direct Mac window. Press Ctrl+C in this terminal for a clean shutdown.")
                elif not args.no_browser:
                    webbrowser.open(URL)
                with log.open(errors="replace") as stream:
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
                            if "[AI OS] Xorg ready" in line and not args.test:
                                ready.touch()
                        time.sleep(0.5)
                if vm.returncode or not ready.exists():
                    if args.test:
                        raise SystemExit("Test VM stopped unexpectedly. Check the launcher output.")
                    raise SystemExit(f"Linux stopped. Check {log}")
            finally:
                if vm.poll() is None:
                    shutdown(vm, power)
                server.shutdown()


def installed_runtime(folder):
    """Use the chosen installation for binaries and persistence, keeping this checkout's code."""
    global VM, QEMU, EXE
    folder = folder.expanduser().resolve(strict=True)
    runtime = folder / ".runtime"
    disk = kernel.workspace(runtime / "alpine")
    required = [folder / "Desktop.command", disk, disk.parent / "guest-ready",
                disk.parent / "machine.lock", runtime / "qemu/bin/qemu-system-aarch64",
                runtime / "remote/novnc.js", *(disk.parent / "boot" / item for item in BOOT_FILES)]
    for item in required:
        if not item.is_file():
            raise SystemExit(f"Choose an installed AI OS desktop. Missing {item}")
    VM = kernel.VM = disk.parent
    kernel.BOOT = VM / "boot"
    QEMU = runtime / "qemu"
    EXE = QEMU / "bin/qemu-system-aarch64"
    viewer.RUNTIME = runtime / "remote"
    for route, (path, mime) in list(viewer.FILES.items()):
        if route.startswith("/novnc"):
            viewer.FILES[route] = viewer.RUNTIME / path.name, mime
    return folder


@contextlib.contextmanager
def host_helper(args, install):
    """Only the host performs installation. Never touch models during disposable tests."""
    if args.test or args.no_host_model:
        yield
        return
    sys.path.insert(0, str(ROOT))
    try:
        from companion import aios
        from system import helper_setup
    finally:
        sys.path.pop(0)
    aios.prepare_runtime(install)
    helper = helper_setup.start(install)
    try:
        yield
    finally:
        helper.close()


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--test", action="store_true",
                     help="Boot a disposable copy of the installed VM without starting host models")
    cli.add_argument("--installed", type=Path, metavar="AI_OS_FOLDER",
                     help="Use an existing trusted AI OS runtime and disk with this desktop build")
    cli.add_argument("--test-drive", type=Path, metavar="AI_OS_FOLDER",
                     help="Test this checkout against an installed portable AI OS disk, read-only")
    cli.add_argument("--window", action="store_true", help="Use a direct Mac display window")
    cli.add_argument("--no-browser", action="store_true", help="Print the display URL only")
    cli.add_argument(
        "--prepare", action="store_true", help="Prepare boot files without starting the VM"
    )
    files = cli.add_mutually_exclusive_group()
    files.add_argument("--share-mac", type=Path, metavar="FOLDER",
                       help="Allow the guest to search and read a specific folder for this boot")
    files.add_argument("--no-file-transfer", action="store_true",
                       help="Disable Mac file drops, search and imports for this boot")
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
    if args.installed and args.test_drive:
        cli.error("Choose one installation.")
    install = installed_runtime(args.installed) if args.installed else ROOT
    args.disk_directory = VM
    if args.test_drive is not None:
        folder = args.test_drive.expanduser().resolve()
        args.test = True
        args.disk_directory = folder / ".runtime/alpine"
        if not (folder / "PORTABLE.json").is_file():
            cli.error("Select the portable AI OS folder containing PORTABLE.json.")
        if not (args.disk_directory / "machine.lock").is_file():
            cli.error("The portable installation has no machine.lock. Open its desktop once first.")
    if args.test and args.share_mac:
        cli.error("Disposable test desktops do not accept shared Mac folders.")
    base = kernel.workspace(args.disk_directory)  # Validate before creating anything.
    if not args.test:
        VM.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ai-os-") as directory:
        scratch = Path(directory)
        lock_path = args.disk_directory / "machine.lock"
        # Respect an existing installation lock without touching its timestamps.
        if args.test and args.test_drive is None and not lock_path.exists():
            lock_path = scratch / "machine.lock"
        mode = "rb" if args.test and lock_path.parent == args.disk_directory else "a+"
        with lock_path.open(mode) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if args.test:
                    raise SystemExit("Stop the persistent VM before starting a test session.")
                print(f"AI OS is already running. Check its native window or {URL}")
                if not args.no_browser and not args.prepare and not args.window:
                    webbrowser.open(URL)
                return
            if args.test:
                disk, exe = prepare_test(scratch, base)
            elif args.installed:
                kernel.build(False)
                disk, exe = base, EXE
            else:
                disk, exe = setup()
            if args.prepare:
                return
            with host_helper(args, install):
                launch(args, disk, exe, scratch)


if __name__ == "__main__":

    def interrupt(*_):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        pass
