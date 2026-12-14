# Private QEMU runtime on an Apple Silicon Mac

From the repository root, install the emulator with the following command.

```sh
./vm/setup-qemu.sh
```

This helper targets macOS 26 on Apple Silicon and requires Python 3 and the Apple Command Line Tools. It downloads the [official Homebrew QEMU bottle](https://formulae.brew.sh/formula/qemu) and its runtime dependencies from GitHub Container Registry, verifies the pinned SHA-256 digests, and stages the ARM64 system emulator, image utility, libraries and US keyboard map inside `.runtime/qemu`. Homebrew itself is optional. No administrator access, global package installation or disk flashing is involved. The pinned QEMU 11.1.4 release has both executables at the beginning of its archive. The script fetches the first 8.75 MiB and verifies a SHA-256 digest of exactly that range before extracting those two complete files. Dependency bottles use their full Homebrew digests. The separately pinned keyboard map comes from the matching QEMU source release. Interrupted dependency downloads can resume.

The helper rewrites only the local copy's library references to resolve relative to the executable. It then signs those modified binaries locally with an ad hoc signature and verifies them. It never alters the system copies. The cache is specific to the architecture and is excluded from Git.

## Check the emulator

```sh
runtime="$PWD/.runtime/qemu"
"$runtime/bin/qemu-system-aarch64" --version
"$runtime/bin/qemu-system-aarch64" -accel help
```

On Apple silicon the desktop launcher verifies the project-local emulator and signs a private copy with only the `com.apple.security.hypervisor` entitlement. It checks both the source and signed copy against cached hashes, then tests the requested CPU count with a diskless, network-free machine. The guest boots with Apple's Hypervisor.framework (HVF), the host CPU and a userspace interrupt controller when this succeeds. No system applications are modified.

`./Desktop.command --accel hvf` requires acceleration and reports a probe failure. The default `--accel auto` falls back to one software CPU using TCG. `--accel tcg` skips the signing and hardware test. Software emulation can be slow, especially with Chromium. The Linux guest needs an ARM64 kernel and matching initramfs with the necessary virtio and USB drivers. The Pi disk image is a separate hardware target.

## Test a display without booting Linux

```sh
runtime="$PWD/.runtime/qemu"
"$runtime/bin/qemu-system-aarch64" \
  -L "$runtime/share/qemu" \
  -M virt -accel tcg -cpu cortex-a72 -m 1536 \
  -device virtio-gpu-pci -device qemu-xhci \
  -device usb-kbd -device usb-tablet \
  -nic none -display none -vnc 127.0.0.1:5 \
  -S -monitor stdio
```

This opens a paused machine and a local VNC listener on TCP port 5905. A blank display is expected. Type `info status` at the monitor, then `quit` to close it. Keep VNC on loopback. This test has no VNC password and any local user can reach the display.
