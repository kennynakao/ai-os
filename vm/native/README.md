# Native Linux window for Apple silicon

This optional macOS 13+ launcher runs the existing ARM64 Alpine guest through Apple's Virtualization framework. It uses AppKit to display the Linux desktop directly in a Mac window. The browser-based QEMU viewer remains a separate launch option.

## Run

Use a local Terminal with the macOS SDK, Swift compiler and Apple silicon. Run from the repository root.

1. Build the Alpine runtime using the main VM setup. Shut down the QEMU guest completely. Only one backend may access the persistent disk at a time.
2. Run `./vm/native/start.sh --check` to compile and check hardware availability. It does not boot a guest. A restricted Terminal or nested guest can report that virtualization is unavailable.
3. Run `./vm/native/start.sh --validate` to check the prepared boot assets and native device configuration without starting Linux.
4. Run `./vm/native/start.sh`. To allocate a different amount of memory use, for example, `AIOS_RAM_MB=4096 ./vm/native/start.sh`. The default is 3072 MiB.
5. Save your work and shut down through Linux. Closing the Mac window requests a guest shutdown. If Linux is still running, use the Linux logout menu to power it off. Leave the launching Terminal open until shutdown completes.

The build script uses the installed SDK and signs a local binary with the virtualization entitlement. `./vm/native/start.sh --build` compiles and verifies the executable without creating a VM. No installation outside the project is required.

## Runtime contract

All files below are relative to `.runtime/alpine/`.

| File | Purpose |
| --- | --- |
| `boot/vmlinuz-virt` | Unpacked ARM64 Linux image prepared by the Alpine kernel setup |
| `boot/ai-initramfs` | AI OS initial RAM filesystem with `/aios-init` |
| `workspace.raw` | Writable persistent virtio disk, serial `AIOS-system` |
| `boot/modloop-virt` | Read-only virtio disk, serial `AIOS-modules` |
| `machine.lock` | Advisory lock while this launcher owns the guest |
| `native.log` | Append-only guest console output. Treat this as private. |

The virtual machine uses a 1440 × 900 virtio display, a USB keyboard, an absolute pointing device and NAT networking. The guest must load its virtual GPU, network, USB HID and XHCI drivers. Native mode does not supply QEMU's host port forwards, shared folders or browser viewer. Use the guest desktop to access its local apps.

The launcher is experimental. Confirm that the end-to-end boot and shutdown work on your Mac before relying on the workspace for important data. If native mode is unsupported, use the QEMU path.
