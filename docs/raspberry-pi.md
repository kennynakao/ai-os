# AI OS on Raspberry Pi

The image targets Raspberry Pi 4 and 5. It boots a headless 64-bit Raspberry Pi OS Lite system with AI OS installed as a service. Use your laptop as its display. The image includes no model weights, provider credentials, SSH keys or preset login for AI OS.

## Flash and connect

1. Obtain `ai-os-arm64.img.xz` and `ai-os-arm64.img.xz.sha256` together. If you downloaded a GitHub Actions artifact, unzip the outer ZIP. In that folder run `shasum -a 256 -c ai-os-arm64.img.xz.sha256` on macOS or `sha256sum -c ai-os-arm64.img.xz.sha256` on Linux. Stop if verification fails.
2. Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/) to select the correct board, **Use custom**, the compressed image and a spare microSD card. Confirm the destination carefully. Writing erases the entire selected device. Allow verification to complete.
3. If Imager offers customization, set your own username, unique password and hostname. Use the laptop's SSH **public** key for remote access and configure Wi-Fi or use Ethernet. If customization is unavailable, attach a keyboard and monitor, finish Raspberry Pi OS setup locally and enable SSH in `sudo raspi-config` under Interface Options. For a headless-only setup without customization, use the stock installation route below.
4. Boot and allow the stock first-boot setup to finish, including any automatic reboot. Replace `user@host` below with your configured username and the Pi's hostname or IP address. Verify the SSH host fingerprint on first connection.
5. From the root of your laptop checkout, run `python3 companion/aios.py connect user@host`. The companion opens [the workspace](http://127.0.0.1:8766). Leave the terminal running. Press Ctrl+C to disconnect.

For a manual tunnel without the companion, run the command below and visit [the same address](http://127.0.0.1:8766).

```sh
ssh -N -o ForwardAgent=no -o ExitOnForwardFailure=yes -L 127.0.0.1:8766:127.0.0.1:8765 user@host
```

The service listens on the Pi's loopback interface. Use a trusted single-user Pi. Local users or processes on either side of the tunnel can access the API. Never expose this unauthenticated API to the network or forward your agent credentials.

## Access the Python environment

Run `python3 companion/aios.py shell --pi user@host` on the laptop. The companion opens an SSH session in the same virtual environment as the service. Use `exit` when finished.

To activate it manually, connect with `ssh user@host` and run the following commands on the Pi.

```sh
cd /opt/ai-os
. .venv/bin/activate
python -c 'import sys, system; print(sys.executable, system.__version__)'
deactivate
```

The service creates this read-only environment for ordinary users at startup. It uses Python's standard library without pip. For your own experiments, create a separate user-owned environment using `python3 -m venv ~/ai-lab`. The service uses a dynamic non-root account and a private state directory at `/var/lib/ai-os`.

To use generative models locally, install the [Linux ARM64 Ollama runtime](https://docs.ollama.com/linux) on the Pi. Keep its API on `127.0.0.1:11434`. Verify `ollama list` and choose a small model in the AI OS library. Storage and RAM needs vary with model and context. Installing a model on the laptop does not install it on the Pi.

## Use an existing Raspberry Pi OS installation

Prefer this option on an existing system or for a headless board if Imager cannot customize the local image. For a fresh installation select Raspberry Pi OS Lite (64-bit) from the official Imager catalog and set up your user, network and SSH public key. Copy or clone this project to the Pi and run the installer from its root. Inspect the code before granting administrative access.

```sh
sudo apt update
sudo apt install python3 python3-venv
sudo bash appliance/install.sh
```

The installer replaces the application in `/opt/ai-os` and enables the same systemd units. It preserves the service's state directory. Verify the server using these commands on the Pi.

```sh
systemctl status ai-os.service ai-os-venv.service --no-pager
curl -fsS http://127.0.0.1:8765/api/health
sudo journalctl -u ai-os -u ai-os-venv -b --no-pager
```

## Build from source

The optional [workflow template](workflows/pi-image.yml) is inactive. To enable it in a repository with workflow write access, copy it into `.github/workflows/` and commit it. In GitHub Actions select **Raspberry Pi image** and **Run workflow**. It uses a standard Linux runner and uploads a build artifact for seven days.

To build on Linux, put Python 3.9+, curl, xz, debugfs and e2fsck in your PATH. Debian packages are `python3 curl xz-utils e2fsprogs`. Reserve at least 5 GB free. Run as a normal user without mounting any disks.

```sh
export PATH="/usr/sbin:$PATH"
python3 appliance/image.py
(cd dist && sha256sum -c ai-os-arm64.img.xz.sha256)
```

The builder checks the pinned [Raspberry Pi OS Lite ARM64 image](https://downloads.raspberrypi.com/raspios_lite_arm64/images/raspios_lite_arm64-2026-12-11/) against its SHA256. Use `--base /path/to/stock.img.xz` to reuse the same file. It copies the runtime and web assets into the ext4 partition and adds systemd units. It reads back each installed file, checks the startup link, runs a read-only full filesystem check, and tests the resulting XZ archive. The partition table, boot partition, resize flag and upstream [cloud-init setup](https://www.raspberrypi.com/news/cloud-init-on-raspberry-pi-os/) are preserved. Image-level checks cannot establish that a particular board, network, power supply or model works.
