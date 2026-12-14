"""Read aggregate Mac measurements only from an AI OS guest using host Ollama."""

from contextlib import closing
import http.client
import json
import math
from pathlib import Path
import re
import sys
import threading
import time


_UNAVAILABLE = {
    "cpu_count": 2,
    "ram_total": None,
    "ram_available": None,
    "thermal": "unknown",
    "temp_c": None,
    "source": "Mac relay · unavailable",
}
_lock = threading.Lock()
_cached = None


def _read(token):
    # QEMU user networking maps 10.0.2.2 to host loopback. A direct connection
    # avoids proxy settings and redirects. Keep the viewer's Host check intact.
    with closing(http.client.HTTPConnection("10.0.2.2", 8790, timeout=0.75)) as conn:
        conn.request(
            "GET", "/host-sensors", headers={"Host": "127.0.0.1:8790", "X-AIOS-Relay": token}
        )
        response = conn.getresponse()
        if response.status != 200:
            return _UNAVAILABLE
        body = response.read(2049)
        if len(body) > 2048:
            return _UNAVAILABLE
    data = json.loads(body)
    if not isinstance(data, dict):
        return _UNAVAILABLE
    result = {key: data[key] for key in _UNAVAILABLE}
    if type(result["cpu_count"]) is not int or result["cpu_count"] < 1:
        return _UNAVAILABLE
    for key in ("ram_total", "ram_available"):
        size = result[key]
        if size is not None and (type(size) is not int or size < 0):
            return _UNAVAILABLE
    temp = result["temp_c"]
    if temp is not None and (type(temp) not in (int, float) or not math.isfinite(temp)):
        return _UNAVAILABLE
    if result["thermal"] not in ("unknown", "nominal", "fair", "serious", "critical"):
        return _UNAVAILABLE
    if not isinstance(result["source"], str) or not result["source"]:
        return _UNAVAILABLE
    result["source"] = "Mac relay · " + result["source"]
    return result


def host_sample():
    """Return None for native installs. Never use guest RAM as a Mac estimate."""
    global _cached
    if sys.platform != "linux":
        return None
    try:
        flags = Path("/proc/cmdline").read_text().split()
    except (OSError, UnicodeError):
        return None
    if "aios.hostmodel=1" not in flags:
        return None
    tokens = [
        flag.split("=", 1)[1] for flag in flags if re.fullmatch(r"aios\.sensors=[0-9a-f]{32}", flag)
    ]
    if len(tokens) != 1:
        return _UNAVAILABLE.copy()
    token = tokens[0]
    with _lock:
        if _cached and _cached[0] == token and time.monotonic() < _cached[1]:
            return _cached[2].copy()
        try:
            result = _read(token)
        except (OSError, http.client.HTTPException, KeyError, ValueError, OverflowError, RecursionError):
            result = _UNAVAILABLE
        _cached = (token, time.monotonic() + 3, result)
        return result.copy()
