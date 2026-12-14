# AI OS Desktop for Raspberry Pi

The desktop image targets a Raspberry Pi 4 or 5, a display, keyboard and mouse. It uses the native 64-bit Raspberry Pi OS desktop with a file manager, terminal, Mousepad and Geany. The **AI OS Chat** launcher opens a Chromium app window. Use Chromium normally for browsing. The laptop companion is optional. The earlier Lite image is a separate headless build.

## Flash and boot

1. Download `ai-os-desktop-arm64.img.xz` and `ai-os-desktop-arm64.img.xz.sha256`. If you downloaded an Actions artifact, unzip the outer ZIP. In that folder run `shasum -a 256 -c ai-os-desktop-arm64.img.xz.sha256` on macOS or `sha256sum -c ai-os-desktop-arm64.img.xz.sha256` on Linux. Stop if verification fails.
2. In [Raspberry Pi Imager](https://www.raspberrypi.com/software/) select the correct board, **Use custom**, the compressed image and a spare microSD card. Use 16 GB or larger to leave headroom for browser updates, data and local models. Confirm the destination carefully. Writing erases the entire selected device. Let verification complete.
3. If Imager offers customization, set a username, unique password and hostname. For remote access enable SSH with your laptop’s **public** key. Connect Ethernet or set up Wi-Fi. Otherwise, complete the local setup wizard on the Pi. If asked to choose a browser, choose Chromium.
4. Attach the display, mouse and keyboard before booting. Allow time for the stock first-boot resize, any reboot and installation of the bundled Chromium packages. AI OS uses an offline, one-time systemd service to install them from the image before the display manager starts. No Google account is required. Complete available system and browser updates before browsing.
5. On the desktop, open **AI OS Chat** from the application menu. Alternatively run `aios-open` from a terminal or visit [the local workspace](http://127.0.0.1:8765/). Use `aios-open browser` for a normal Chromium window.

The image includes no model weights, provider credentials, SSH keys or AI OS account. For local generative inference install [Ollama for Linux ARM64](https://docs.ollama.com/linux) on the Pi. Leave its API on `127.0.0.1:11434`. Check `ollama list` and choose a small model in the AI OS library. Size and speed depend on RAM and context. Installing a laptop model does not install it on the Pi.

### Optional Google Chrome

Chromium is the included browser. For Google Chrome, use the Pi's browser to visit [Google's Chrome download page](https://www.google.com/chrome/) and select Debian ARM64. Review the terms and install only if you accept them. Google also hosts the [ARM64 Debian package](https://dl.google.com/linux/direct/google-chrome-stable_current_arm64.deb). In a terminal in the download directory check that the first command prints `arm64`, then install it.

```sh
dpkg-deb -f ./google-chrome-stable_current_arm64.deb Architecture
sudo apt install ./google-chrome-stable_current_arm64.deb
```

Launch Chrome from the desktop menu. AI OS Chat continues to prefer Chromium. The image build does not redistribute Chrome. Installation and hardware acceleration on your board are unverified.

## Connect a laptop

If necessary, enable SSH in `sudo raspi-config` under Interface Options. Replace `user@host` with your login and the Pi's hostname or IP address. Verify the SSH host fingerprint on the first connection.

From the root of the laptop checkout, run `python3 companion/aios.py connect user@host`. The companion opens [the workspace](http://127.0.0.1:8766). Leave that terminal running. Press Ctrl+C to disconnect.

For a manual tunnel without the companion, run this command and visit the same address.

```sh
ssh -N -o ForwardAgent=no -o ExitOnForwardFailure=yes -L 127.0.0.1:8766:127.0.0.1:8765 user@host
```

The service listens on loopback. Use a trusted single-user Pi. Local users or processes on either side of the tunnel can access the API. Never expose this unauthenticated API to the network.

### Access the Python environment

Run `python3 companion/aios.py shell --pi user@host` on the laptop. The companion opens an SSH session in the same virtual environment as the service. Use `exit` when finished. To activate it manually, open a Pi terminal and run the following.

```sh
cd /opt/ai-os
. .venv/bin/activate
python -c 'import sys, system; print(sys.executable, system.__version__)'
deactivate
```

The service creates this read-only environment for ordinary users at startup. It uses Python's standard library without pip. For your own experiments create a separate user-owned environment using `python3 -m venv ~/ai-lab`. The service uses a dynamic non-root account and a private state directory at `/var/lib/ai-os`.

## Install on an existing Raspberry Pi OS desktop

Copy or clone this project to the Pi. Run the installer from its root. Inspect the code before granting administrative access. This route uses the system package manager for Chromium.

```sh
sudo apt update
sudo apt install python3 python3-venv chromium chromium-sandbox
sudo bash appliance/install.sh
```

The installer replaces the application in `/opt/ai-os`, copies the desktop launchers and enables the application service. It preserves the service's state directory. It expects an existing graphical installation. A Lite system needs a desktop environment first.

## Check services

```sh
systemctl status ai-os.service ai-os-venv.service --no-pager
curl -fsS http://127.0.0.1:8765/api/health
chromium --version
sudo journalctl -u ai-os -u ai-os-venv -u ai-os-browser -b --no-pager
```

On the flashable image, `ai-os-browser.service` removes its package files after success and skips later boots. If first-boot installation failed, inspect the journal. Once the package manager is idle, retry with `sudo systemctl start ai-os-browser.service`. If necessary, use the online apt instructions above.

## Build from source

The optional [workflow template](workflows/pi-image.yml) is inactive. To enable it in a repository with workflow write access, copy it into `.github/workflows/` and commit it. Under GitHub Actions select **Raspberry Pi image** and **Run workflow**. The workflow uses a standard Linux runner and uploads a build artifact for seven days.

To build on Linux put Python 3.9+, curl, xz, debugfs and e2fsck in your PATH. Debian packages are `python3 curl xz-utils e2fsprogs`. Reserve 9 GB free. Run as a normal user without mounting any disks.

```sh
export PATH="/usr/sbin:$PATH"
python3 appliance/image.py
(cd dist && sha256sum -c ai-os-desktop-arm64.img.xz.sha256)
```

The builder checks the pinned [Raspberry Pi OS Desktop ARM64 image](https://downloads.raspberrypi.com/raspios_arm64/images/raspios_arm64-2026-12-12/) and browser packages against SHA256 hashes. [Pi OS Desktop normally installs the chosen browser on first boot](https://www.raspberrypi.com/documentation/computers/getting-started.html). This build includes the [Raspberry Pi Chromium packages](https://archive.raspberrypi.com/debian/pool/main/c/chromium/) and [Debian libminizip](https://packages.debian.org/trixie/arm64/libminizip1t64/download) so installing Chromium can work offline.

For a cached build supply `--base /path/to/stock.img.xz` and `--packages /path/to/debs`. Store each pinned package as `chromium.deb`, `chromium-common.deb`, `chromium-sandbox.deb` or `libminizip1t64.deb`. If a vendor retires a package, update its URL, checksum and dependency checks together.

The builder copies the runtime, launcher files and services into the ext4 partition. It verifies files by reading them back, checks the startup links and launcher permissions, checks the filesystem and tests the XZ archive. The partition table, boot filesystem, resize flag and upstream [cloud-init setup](https://www.raspberrypi.com/news/cloud-init-on-raspberry-pi-os/) are preserved. These checks do not test boot, package installation, graphics drivers or applications on a physical Pi.
