#!/usr/bin/env python3
"""AI OS laptop companion. No dependencies outside Python and OpenSSH."""

import argparse
import os
import platform
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import time
import venv
import webbrowser

if __package__:
    from .ask import LOOPBACK, MAX_CHARS, handoff, health
else:
    from ask import LOOPBACK, MAX_CHARS, handoff, health

ROOT = Path(__file__).resolve().parents[1]
LOCAL_PORT = 8765
TUNNEL_PORT = 8766


def port(value):
    try:
        number = int(value)
        if 1 <= number <= 65535:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("Choose a port between 1 and 65535.")


def destination(value):
    # SSH aliases, regular hostnames and IPv4 addresses. Never accept flags.
    if not re.fullmatch(r"(?:[A-Za-z0-9_][\w.-]*@)?[A-Za-z0-9_][\w.-]*", value, re.ASCII):
        raise argparse.ArgumentTypeError("Use a hostname, SSH alias or user@hostname.")
    return value


def environment():
    os.environ.setdefault("AIOS_HOME", str(ROOT / ".runtime" / "data"))
    portable = (ROOT / "PORTABLE.json").is_file()
    directory = ROOT / ".venv"
    # Xcode's python requires symlinks. A Homebrew interpreter can create
    # a copied environment on exFAT, including for a launcher started by Finder.
    if portable and not directory.exists() and sysconfig.get_config_var("TRAIN_STYLE") == "DT":
        for candidate in (Path("/opt/homebrew/bin/python3"), Path("/opt/homebrew/bin/python3.14"),
                          Path("/usr/local/bin/python3")):
            if candidate.is_file() and not candidate.samefile(sys.executable):
                subprocess.run(
                    [str(candidate), "-B", "-m", "venv", "--copies", "--without-pip",
                     "--prompt", "AI OS", str(directory)], check=True,
                )
                break
        else:
            # Keep only a machine-specific interpreter shim in the local cache.
            directory = Path.home() / "Library/Caches/AI OS/portable-venv"
            directory.parent.mkdir(parents=True, exist_ok=True)
            portable = False
    if not directory.exists():
        print("Preparing the project environment in .venv …", flush=True)
        # exFAT does not support links. The workspace uses only the stdlib.
        venv.EnvBuilder(with_pip=not portable, prompt="AI OS",
                        symlinks=not portable and os.name != "nt").create(directory)
    scripts = directory / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    if not python.is_file() or not (directory / "pyvenv.cfg").is_file():
        raise RuntimeError(
            "Incomplete .venv. Move it aside and restart to create a fresh environment."
        )
    return python


def require_free(number):
    with socket.socket() as check:
        # Match the HTTP server's bind behavior after a quick stop and restart.
        # On Windows SO_REUSEADDR could allow binding to an active listener.
        if os.name == "posix":
            check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            check.bind((LOOPBACK, number))
        except OSError as exc:
            raise RuntimeError(
                f"Cannot open {LOOPBACK}:{number}. Choose a different --port."
            ) from exc


def start_for_finder(number):
    """Keep the new service visible and stoppable in its own Terminal window."""
    if sys.platform != "darwin" or number != LOCAL_PORT:
        raise RuntimeError("Start AI OS before using this shortcut.")
    require_free(number)
    subprocess.run(["/usr/bin/open", "-a", "Terminal",
                    str(ROOT / "companion" / "Start Service.command")], check=True)
    deadline = time.monotonic() + 75
    while not health(number):
        if time.monotonic() >= deadline:
            raise RuntimeError("AI OS did not start. Check the launcher in Terminal.")
        time.sleep(0.25)


def ask(args):
    text = ""
    if args.stdin:
        try:
            # Allow four bytes per character and a UTF-8 BOM, then detect overflow.
            text = sys.stdin.buffer.read(4 * MAX_CHARS + 4).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise RuntimeError("Provide up to 6,000 characters of UTF-8 text.") from None
    try:
        url = handoff(args.files, text, args.port,
                      start_service=start_for_finder if args.finder else None)
    except ValueError as error:
        raise RuntimeError(str(error)) from None
    if args.no_browser:
        print(url)
    elif sys.platform == "darwin":
        subprocess.run(["/usr/bin/open", url], check=True)
    elif not webbrowser.open_new_tab(url):
        print("Open this one-time draft in a browser:", url)
    return 0


def open_workspace(number, browser, *, monitor=False):
    address = f"http://{LOOPBACK}:{number}/"
    if monitor:
        address += "monitor"
    print(f"AI OS  ·  {address}", flush=True)
    if browser == "chrome" and sys.platform == "darwin":
        # Send a single fixed loopback app URL to Chrome. Do not change the
        # user's default browser, install extensions or turn off sandboxing.
        binary = Path("Google Chrome.app/Contents/MacOS/Google Chrome")
        for folder in (Path("/Applications"), Path.home() / "Applications"):
            exe = folder / binary
            if exe.is_file():
                try:
                    subprocess.Popen(
                        [str(exe), "--app=" + address], cwd=ROOT, start_new_session=True,
                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    )
                    return
                except OSError:
                    continue
    if browser:
        try:
            if webbrowser.open(address):
                return
        except (webbrowser.Error, OSError):
            pass
        print("Open the URL above in your browser.")


def supervise(command, number, browser, remote=False, *, monitor=False):
    """Keep the service or SSH session attached to the current terminal."""
    timeout = 120 if remote else 25
    try:
        child = subprocess.Popen(command, cwd=ROOT)
    except FileNotFoundError as exc:
        raise RuntimeError(f"Missing executable: {command[0]}") from exc
    try:
        deadline = time.monotonic() + timeout
        while child.poll() is None:
            if health(number) and child.poll() is None:
                print(
                    "Keep this window open. Press Ctrl+C to "
                    + ("close the tunnel." if remote else "stop AI OS.")
                )
                open_workspace(number, browser, monitor=monitor)
                return child.wait()
            if time.monotonic() >= deadline:
                hint = (
                    "Check SSH, the Pi service and the remote port."
                    if remote
                    else "Check the server messages above."
                )
                raise RuntimeError(f"No response from AI OS. {hint}")
            time.sleep(0.08 if not remote else 0.25)
        raise RuntimeError(
            f"Startup stopped early (exit {child.returncode}). Check the messages above."
        )
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def _runtime_installer(script, install):
    # Finder waits up to 75s for a workspace. Bound the separate installer
    # process group so an interrupted transfer does not leave curl writing.
    with subprocess.Popen([str(script), "runtime"], cwd=install,
                          start_new_session=True) as child:
        try:
            code = child.wait(timeout=55)
        except BaseException:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            raise
        if code:
            raise subprocess.CalledProcessError(code, child.args)


def prepare_runtime(install):
    """Start an installed runtime or bootstrap only this checkout on Apple Silicon."""
    script = install / "scripts" / "local-ollama.sh"
    try:
        if os.access(install / ".runtime" / "ollama" / "ollama", os.X_OK):
            # The installed script already reuses an active loopback service.
            subprocess.run([str(script), "start"], cwd=install, check=True, timeout=45)
            return
        if (install != ROOT or sys.platform != "darwin" or platform.machine() != "arm64"
                or os.getenv("AIOS_HELPER_AUTO", "1") != "1"
                or os.getenv("AIOS_METERED") == "1" or os.getenv("AIOS_OFFLINE") == "1"):
            return
        try:
            with socket.create_connection((LOOPBACK, 11434), timeout=0.6):
                return
        except ConnectionRefusedError:
            pass
        if shutil.disk_usage(install).free < 2 * (1 << 30):
            print("Local helper setup deferred. Free 2 GiB and restart.", flush=True)
            return
        print("First launch will download the signed Ollama runtime into this checkout "
              "and a local helper model (about 523 MB). Set AIOS_HELPER_AUTO=0 to skip.",
              flush=True)
        _runtime_installer(script, install)
    except (subprocess.SubprocessError, OSError) as error:
        print(f"Could not start local Ollama ({error}). Continuing with AI OS. "
              "Retry with ./scripts/local-ollama.sh setup.", flush=True)


def start(number, browser, *, monitor=False):
    if health(number):
        print("AI OS is already running on this port. Reusing the connection.")
        open_workspace(number, browser, monitor=monitor)
        return 0
    require_free(number)
    python = environment()
    prepare_runtime(ROOT)
    print("Starting AI OS on this computer …", flush=True)
    return supervise([str(python), "-E", "-B", "-m", "system", "--port", str(number)],
                     number, browser, monitor=monitor)


def ssh_command(host):
    # Retain normal SSH host-key verification. No shared SSH master or agent forwarding.
    return [
        "ssh",
        "-S",
        "none",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ServerAliveInterval=15",
        "-o",
        "ServerAliveCountMax=3",
        "--",
        destination(host),
    ]


def tunnel(host, number, remote_port, browser):
    require_free(number)
    print(f"Connecting to {host}. Complete any SSH prompts in this window.", flush=True)
    mapping = f"{LOOPBACK}:{number}:{LOOPBACK}:{remote_port}"
    command = ssh_command(host)
    command[1:1] = ["-N", "-T", "-o", "ExitOnForwardFailure=yes", "-L", mapping]
    return supervise(command, number, browser, remote=True)


def shell(pi):
    print("AI OS environment  ·  Type exit to leave the shell.", flush=True)
    if pi:
        command = ssh_command(pi)
        command.insert(1, "-t")
        command.append(
            "cd /opt/ai-os && exec /bin/bash --noprofile --rcfile /opt/ai-os/.venv/bin/activate -i"
        )
    else:
        python = environment()
        if os.name == "nt":
            command = ["cmd.exe", "/D", "/K", "call .venv\\Scripts\\activate.bat"]
        else:
            bash = shutil.which("bash")
            if not bash:
                raise RuntimeError("Use your shell to run: . .venv/bin/activate")
            os.environ["BASH_SILENCE_DEPRECATION_WARNING"] = "1"
            command = [bash, "--noprofile", "--rcfile", str(python.parent / "activate"), "-i"]
    return subprocess.call(command, cwd=ROOT)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run AI OS here or connect to a Raspberry Pi.")
    sub = parser.add_subparsers(dest="action")
    local = sub.add_parser("start", help="Start the laptop workspace (default)")
    local.add_argument("--monitor", action="store_true", help="Open Device Monitor beside chat")
    local.add_argument("--chrome", action="store_true", help="Use a Mac Chrome app window when available")
    draft = sub.add_parser("ask", help="Review selected text or files in AI OS before sending")
    draft.add_argument("files", nargs="*", help="Up to four UTF-8 text files")
    draft.add_argument("--stdin", action="store_true", help="Read selected text from standard input")
    draft.add_argument("--finder", action="store_true", help=argparse.SUPPRESS)
    remote = sub.add_parser("connect", help="Open a Raspberry Pi workspace over SSH")
    remote.add_argument("host", type=destination, help="user@hostname or SSH alias")
    remote.add_argument("--remote-port", type=port, default=LOCAL_PORT, help="Pi service port")
    for cmd, default in ((local, LOCAL_PORT), (remote, TUNNEL_PORT), (draft, LOCAL_PORT)):
        cmd.add_argument(
            "--port", type=port, default=default, help=f"Laptop port (default {default})"
        )
        cmd.add_argument(
            "--no-browser", action="store_true", help="Print the URL without opening it"
        )
    console = sub.add_parser("shell", help="Open a terminal inside the Python environment")
    console.add_argument("--pi", type=destination, help="Open the Pi's environment over SSH")
    args = parser.parse_args(argv)
    if args.action == "ask":
        return ask(args)
    if args.action == "shell":
        return shell(args.pi)
    if args.action == "connect":
        return tunnel(args.host, args.port, args.remote_port, not args.no_browser)
    if args.action is None:
        return start(LOCAL_PORT, True)
    return start(args.port, False if args.no_browser else ("chrome" if args.chrome else True),
                 monitor=args.monitor)


def interrupted(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    if sys.version_info < (3, 9):
        sys.exit("AI OS requires Python 3.9 or newer.")
    signal.signal(signal.SIGTERM, interrupted)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, interrupted)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nAI OS companion closed.")
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"AI OS: {error}")
