#!/usr/bin/env python3
"""Mirror local AI OS generation stats on a USB panel, or preview the packets."""

import argparse
from contextlib import closing, contextmanager, nullcontext
import http.client
import json
import os
import re
import select
import sys
import time


HELLO = b"AIOS-PANEL-1"
MAX_RESPONSE = 32768
OFFLINE = {"state": "offline"}


def _number(value, maximum, integer=False):
    if type(value) is int or (not integer and type(value) is float):
        if 0 <= value <= maximum:
            return value if integer else round(value, 1)
    return None


def packet(snapshot):
    """Allowlist only panel fields. Never pass through a monitor response."""
    if not isinstance(snapshot, dict) or snapshot.get("state") not in ("idle", "running", "stopping"):
        raise ValueError("Invalid monitor status")
    state = snapshot["state"]
    recent = snapshot.get("recent")
    total = snapshot.get("total")
    hw = snapshot.get("hardware")
    if not isinstance(recent, list) or not isinstance(total, dict) or not isinstance(hw, dict):
        raise ValueError("Incomplete monitor response")
    last = recent[0] if recent and state == "idle" else {}
    if not isinstance(last, dict):
        raise ValueError("Invalid generation metrics")
    model = last.get("model") if state == "idle" else snapshot.get("model")
    if not isinstance(model, str) or not re.fullmatch(r"[a-zA-Z0-9_./:-]{1,128}", model):
        model = None
    heat = hw.get("thermal")
    return {
        "state": state,
        "model": model,
        "elapsed": _number(snapshot.get("elapsed_s"), 9999999) if state != "idle" else None,
        "tps": _number(last.get("tps"), 9999),
        "prompt": _number(last.get("prompt"), 10**9, True),
        "tokens": _number(last.get("tokens"), 10**9, True),
        "total": _number(total.get("tokens"), 10**15, True),
        "temp": _number(hw.get("temp_c"), 150),
        "thermal": heat if heat in ("nominal", "fair", "serious", "critical") else None,
    }


def read_monitor(port):
    # Direct loopback HTTP only. No proxy, redirect, user cookie or credential.
    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=2)) as conn:
        conn.request("GET", "/api/monitor", headers={"X-AIOS": "workspace"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Monitor unavailable")
        body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise ValueError("Oversized monitor response")
    return packet(json.loads(body))


def _handshake(fd, timeout=8):
    """Wait for the data interface to identify itself before sending anything."""
    deadline = time.monotonic() + timeout
    buf = b""
    while True:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            raise TimeoutError("No panel greeting. Check the data port and firmware.")
        data = os.read(fd, 128)
        if not data:
            raise OSError("USB panel disconnected.")
        buf += data
        lines = buf.split(b"\n")
        if HELLO in lines[:-1]:
            return
        buf = lines[-1] if len(lines[-1]) <= len(HELLO) else b"?"


def _usb_path(path):
    path = os.path.realpath(path)
    if not re.fullmatch(r"/dev/(?:ttyACM[0-9]+|cu\.usbmodem[A-Za-z0-9._-]+)", path):
        raise ValueError("Choose the Feather data port (/dev/ttyACM… or /dev/cu.usbmodem…).")
    return path


@contextmanager
def panel_port(path):
    # POSIX imports remain optional for preview on other systems.
    import fcntl
    import termios
    import tty

    fd = os.open(_usb_path(path), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_NOFOLLOW)
    old = None
    try:
        fcntl.ioctl(fd, termios.TIOCEXCL)
        old = termios.tcgetattr(fd)
        tty.setraw(fd, termios.TCSANOW)
        current = termios.tcgetattr(fd)
        current[4] = current[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, current)
        termios.tcflush(fd, termios.TCIFLUSH)
        _handshake(fd)
        yield fd
    except termios.error as exc:
        raise OSError("Unable to configure the USB data device.") from exc
    finally:
        try:
            if old is not None:
                termios.tcsetattr(fd, termios.TCSANOW, old)
                fcntl.ioctl(fd, termios.TIOCNXCL)
        except (OSError, termios.error):
            pass  # Already unplugged.
        os.close(fd)


def write_status(fd, data):
    line = json.dumps(data, separators=(",", ":"), allow_nan=False)
    if fd is None:
        print(line, flush=True)
        return
    pending = (line + "\n").encode("ascii")
    while pending:
        if not select.select([], [fd], [], 1)[1]:
            raise TimeoutError("USB panel stalled.")
        count = os.write(fd, pending)
        if not count:
            raise OSError("USB panel disconnected.")
        pending = pending[count:]


def run(port, fd, once):
    previous = None
    while True:
        try:
            data = read_monitor(port)
        except (OSError, http.client.HTTPException, ValueError, RecursionError, OverflowError):
            data = OFFLINE
        # Hardware expects a heartbeat. The terminal only needs changes.
        if fd is not None or data != previous:
            write_status(fd, data)
        if once:
            return int(data == OFFLINE)
        previous = data
        time.sleep(2 if data == OFFLINE else 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--preview", action="store_true", help="Print the panel JSON on changes")
    target.add_argument("--serial", help="Explicit USB data port of the Adafruit 5483 panel")
    parser.add_argument("--once", action="store_true", help="Send one update and exit")
    parser.add_argument("--port", type=int, default=8765, help="Local AI OS workspace port")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("Choose a port between 1 and 65535.")
    if args.serial is not None and sys.platform not in ("darwin", "linux"):
        parser.error("USB output requires macOS or Linux.")
    try:
        with (nullcontext() if args.preview else panel_port(args.serial)) as fd:
            return run(args.port, fd, args.once)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print("Panel stopped.", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
