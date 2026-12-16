# Boot a Linux desktop on your Mac

Use **Desktop.command** to launch the ARM64 virtual machine on an Apple silicon Mac running macOS 26 with the Apple command line tools and Python 3.9+. From Terminal you can also use the following command in the project folder.

```sh
./Desktop.command
```

On first launch the installer downloads and verifies a QEMU runtime, the noVNC client, disk utilities, an Alpine Linux 3.23 kernel and signed packages. Allow several minutes on a fast connection and keep at least 4 GB free for setup. The first install uses 2.5 GiB of guest RAM. An 8 GiB virtual disk grows on demand in the project. The installer does not repartition the Mac. Later boots reuse the installed system.

The launcher opens [the local Linux display](http://127.0.0.1:8790/). It connects the browser's canvas, keyboard and mouse to the VM. Linux runs Xorg, the Xfce desktop, the browser and the other applications. **Start.command** separately opens a faster Mac-only chat on [port 8765](http://127.0.0.1:8765/).

## Performance and display

Use **Window.command** for a direct QEMU window on macOS. This runs the same Linux installation without needing a browser to draw each frame. **Desktop.command** opens the browser viewer with its shortcut and scaling controls. Only one VM can use the disk at a time. To change modes, save your work and press Control+C in the launcher terminal, then wait for shutdown. On a host that cannot show a Cocoa window, use [the browser display](http://127.0.0.1:8790/).

| Start from the project folder | What changes |
| --- | --- |
| `./Window.command` | Direct Mac window, 1.5 GiB after installation |
| `./Desktop.command` | Browser, 2 GiB, 1024 × 768 |
| `./Desktop.command --lean --display fast` | 1.5 GiB, 960 × 600 for a busy laptop |
| `./Desktop.command --roomy --display wide` | 2.5 GiB, 1280 × 800, three hardware vCPUs for larger apps |
| `./Desktop.command --usb` | Compatibility input and a software cursor |

Both modes use two hardware vCPUs by default. More guest memory gives Chromium room for more tabs, but can increase pressure on a busy Mac. The RAM settings are guest limits. They do not cap a separate model process running on the host. The sidebar controls show whether hardware acceleration or software emulation is active. The launcher prints elapsed times from QEMU start. A first setup includes downloads and installation, which take longer.

The viewer releases its display stream after ten seconds in a hidden tab and reconnects on return. Linux applications keep running. Close the tab to avoid encoding a second view when using the direct Mac window. The guest uses virtio pointer and keyboard input. After login the standard VM session keeps Files and app search ready. These two background processes trade a little memory for quicker repeat launches. Disable **Keep Files ready** or **Keep app search ready** in Xfce's **Session and Startup → Application Autostart** to reclaim that memory at the next login. The startup screen reports boot milestones and package counts.

## Bring files into Linux

Drop files from Finder on the browser desktop. The viewer shows when Linux has saved each copy in **Downloads → From Mac**. Use **File transfer → Share a folder** to enable read-only search from **Mac Files** in Linux. [Details, permissions and command-line use](mac-files.md)

## Using the desktop

- Use the dock to open Chat, Google Chrome (or Chromium), Files, Terminal, the text editor, Settings and the application finder. Open the small control handle on the right edge to search apps, launch Chat, Browser, Files or Terminal, switch windows, resize the display or reconnect. Open **Applications → System → AI OS Device Monitor** to watch local model runs. Other launchers include Models, Activity, Data map and AI OS Settings.
- Inside Linux, open a terminal and run `cd /opt/ai-os && . .venv/bin/activate` to access the guest Python environment. The shipped service and interpreter are read-only to the desktop user. Put your own files under your Linux home directory.
- The Mac and VM have separate conversations and files. A relay inside QEMU lets the guest use the Mac's local Ollama API. Model downloads from the guest consume space on the Mac. Run `./scripts/local-ollama.sh setup` on the Mac to install a small Qwen model, or run a local Ollama server of your own. Use `./Desktop.command --no-host-model` to omit the relay. The guest still has outbound network access.
- Save your work before stopping. Keep the launching Terminal open while working. Press Control+C there to request shutdown. Closing a browser tab disconnects the display and leaves the VM running.
- On this preview, use a trusted single-user Mac. The desktop viewer on port 8790 and its display backend on port 5905 listen on loopback. When 5905 is busy, the launcher checks ports 5906–5915 and prints its selection. Local processes can access the display without a password. Avoid sharing those ports or running untrusted software in the guest.

## Keyboard shortcuts inside Xfce

| Action | Shortcut |
| --- | --- |
| Search apps | Super+Space or Alt+F3 |
| AI OS Chat | Super+Return |
| Files | Super+E |
| Browser | Super+B |
| Terminal | Control+Alt+T |
| Switch windows | Alt+Tab |

Use the viewer menu if macOS or a browser takes a shortcut first. Existing custom shortcuts are preserved. Inside Chat, Control+K opens workspace search. [Local performance](efficiency.md) uses the Mac measurements supplied by the viewer when a QEMU guest connects to Mac Ollama.

## Boot details and diagnostics

`./Desktop.command --prepare` stages the disk and boot files without starting Linux. Use `--no-browser` to start with a printed URL. The first installation uses a signed package cache. The kernel and module image come from the same hash-pinned Alpine ARM64 virtual release. The guest writes its root filesystem to the virtual disk. [Portable builds](portable.md) use a QCOW2 disk. At boot the project overlay refreshes the shipped service and desktop resources. Linux user data is stored in `.runtime/alpine/workspace.raw` on an ordinary local installation or `.runtime/alpine/workspace.qcow2` on the portable build. Back it up while stopped.

Inspect `.runtime/alpine/console.log` on the Mac for boot errors. If a download fails, retry the launcher. For stale Alpine package URLs refresh the indexes with `python3 vm/packages.py --refresh` before retrying. See [QEMU runtime](qemu.md) for details.

Software emulation can be slow, especially for Chromium. The [experimental native launcher](../vm/native/README.md) can use Apple Virtualization on supported hosts. Both launchers share a disk and prevent concurrent access. The [Raspberry Pi image](raspberry-pi.md) uses the board vendor's Linux kernel, firmware and desktop and is built separately.
