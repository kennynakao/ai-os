# AI OS laptop companion

Run a local workspace in a Python virtual environment or open a Raspberry Pi workspace through SSH. The browser is the interface. The laptop and the Pi keep separate data, models and Python installations. A Python environment isolates packages, not operating-system permissions.

## On macOS

Use a checkout of the project with Python 3.9 or later. In Terminal, from the project root, run `./companion/build-mac.sh` once. Double-click **AI OS.app** in the companion folder and choose the Linux desktop, chat on this Mac, Device Monitor or the local Python environment. The Pi option opens a Terminal prompt for the destination and a choice of browser or shell. Keep the app inside its folder. To put a shortcut on your desktop, make a Finder alias.

You can also launch each action directly without building the menu.

| Double-click | What opens |
| --- | --- |
| `Desktop.command` | The [Linux virtual desktop](desktop.md) on an Apple silicon Mac |
| `Start.command` | A local workspace at http://127.0.0.1:8765/ |
| `Monitor.command` | The [Device Monitor](panel.md) for the Mac workspace |
| `Environment.command` | A terminal at the project root with the local virtual environment active |
| `companion/Connect.command` | A connection to your Pi's workspace or virtual environment |

Leave the server or tunnel window open. Press **Ctrl+C** there to stop the process you started. Closing a tunnel leaves the Pi service running. Type `exit` to leave an environment shell. If you start the same local workspace twice, the second launcher opens the existing workspace.

## On any laptop

Run these commands from the project root. On Windows use `py -3` in place of `python3`. On Debian-based laptops, install the matching `python3-venv` package if your Python installation lacks venv support.

```sh
python3 companion/aios.py start
python3 companion/aios.py shell
```

Run the second command in a separate terminal. To confirm which Python you are using, run `python -c "import sys; print(sys.executable)"` in that shell.

The companion creates a local `.venv` on first use. Its normal data directory is `.runtime/data`. Set `AIOS_HOME` before launch to choose a different directory. If the optional project Ollama executable is installed, the launcher asks the helper to start it before starting the workspace. A failed model runtime does not prevent the workspace from opening. If a local port is in use, choose another one with `python3 companion/aios.py start --port 8787 --no-browser` and open the printed URL.

## Connect to a Pi

First [set up the Raspberry Pi](raspberry-pi.md) and enable SSH. Replace `dev@raspberrypi.local` with the account and hostname you configured, an IP address with a username, or an SSH alias. Check the SSH host fingerprint on first connection. The companion uses your normal SSH client.

```sh
python3 companion/aios.py connect dev@raspberrypi.local
python3 companion/aios.py shell --pi dev@raspberrypi.local
```

The first command forwards http://127.0.0.1:8766/ on your laptop to the Pi's loopback port 8765. The second opens the Pi's Python environment at `/opt/ai-os/.venv` as your SSH user. Run it in another terminal to leave the tunnel open. The service account owns the Pi data directory. Opening its interpreter grants no additional service privileges.

For a different laptop port use `connect dev@raspberrypi.local --port 8788`. Change `--remote-port` only when the Pi service itself uses a different port. If the page fails to open, check `ssh dev@raspberrypi.local` first, then verify the Pi service with `curl http://127.0.0.1:8765/api/health` on the Pi. You can keep the local and Pi workspaces open side by side.
