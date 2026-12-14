"""Select a tested QEMU CPU backend before opening the persistent disk."""

import hashlib
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
from typing import NamedTuple

DISPLAYS = {"compact": (1024, 768), "wide": (1280, 800), "fast": (960, 600)}
ENTITLEMENTS = Path(__file__).with_name("hypervisor.entitlements")


class Machine(NamedTuple):
    binary: Path
    accel: str
    cpu: str
    cores: int

    def args(self):
        return [
            str(self.binary), "-L", str(self.binary.parent.parent / "share/qemu"),
            "-M", "virt", "-accel", self.accel, "-cpu", self.cpu, "-smp", str(self.cores),
        ]


def codesign(*args):
    subprocess.run(["/usr/bin/codesign", *args], check=True, capture_output=True, timeout=30)


def signed_copy(exe):
    # The pinned, relocated bottle was originally signed without Hypervisor.framework.
    # Keep its portable binary unchanged. Only sign a private sibling so @loader_path
    # still resolves, and invalidate the cache on either binary or entitlement changes.
    target = exe.with_name("aios-qemu-hvf")
    stamp = target.with_suffix(".sha256")
    fingerprint = hashlib.sha256(exe.read_bytes() + ENTITLEMENTS.read_bytes()).hexdigest()
    if target.is_file() and not target.is_symlink() and stamp.is_file():
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        if stamp.read_text() == fingerprint + " " + digest:
            codesign("--verify", "--strict", str(target))
            return target
    codesign("--verify", "--strict", str(exe))
    with tempfile.TemporaryDirectory(dir=exe.parent) as temp:
        candidate = Path(temp) / target.name
        shutil.copyfile(exe, candidate)
        candidate.chmod(0o700)
        codesign("--force", "--sign", "-", "--entitlements", str(ENTITLEMENTS), str(candidate))
        codesign("--verify", "--strict", str(candidate))
        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        marker = Path(temp) / stamp.name
        marker.write_text(fingerprint + " " + digest)
        candidate.replace(target)
        marker.replace(stamp)
    return target


def select(exe, mode="auto", cores=2):
    software = Machine(exe, "tcg,thread=single,tb-size=256", "cortex-a72", 1)
    if mode == "tcg":
        return software
    try:
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise OSError("This accelerator requires Apple silicon.")
        hardware = Machine(signed_copy(exe), "hvf,kernel-irqchip=off", "host", cores)
        # Probe the actual machine and CPU count. A listed backend can still be
        # unusable on this host. Never attach the workspace or network to a probe.
        subprocess.run(
            hardware.args() + ["-nodefaults", "-no-user-config", "-nic", "none", "-m",
                               "128", "-S", "-display", "none", "-monitor", "stdio"],
            check=True, input=b"quit\n", capture_output=True, timeout=25,
        )
        return hardware
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        reason = (getattr(error, "stderr", None) or b"").decode(errors="replace").strip()
        message = f"Hardware acceleration unavailable. {reason[:260] or error}"
        if mode == "hvf":
            raise SystemExit(message) from error
        print(message, "Using software emulation.")
        return software
