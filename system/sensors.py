"""Read-only, best-effort host measurements. All memory counts are bytes."""

import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time


_STATES = ("nominal", "fair", "serious", "critical")
_lock = threading.Lock()
_cached = None
_expires = 0.0


def _run(*args):
    try:
        return subprocess.check_output(
            args, timeout=1, stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace"
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _process_info():
    """Read public NSProcessInfo properties without launching a scripting host."""
    import ctypes as c

    # objc_msgSend must be cast to the exact result and argument types for
    # each method. Retain a thread-local autorelease pool on server workers.
    try:
        c.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")
        objc = c.CDLL("/usr/lib/libobjc.A.dylib")
        symbol = c.CFUNCTYPE(c.c_void_p, c.c_char_p)
        get_class = symbol(("objc_getClass", objc))
        selector = symbol(("sel_registerName", objc))
        args = (c.c_void_p, c.c_void_p)
        msg = ("objc_msgSend", objc)
        send = c.CFUNCTYPE(c.c_void_p, *args)(msg)
        read = c.CFUNCTYPE(c.c_ulong, *args)(msg)
        drain = c.CFUNCTYPE(None, *args)(msg)
        method = c.CFUNCTYPE(c.c_void_p, *args)(("class_getInstanceMethod", objc))
        cls = get_class(b"NSProcessInfo")
        if not cls:
            return None
        pool = send(get_class(b"NSAutoreleasePool"), selector(b"new"))
        try:
            info = send(cls, selector(b"processInfo"))
            if info:
                return tuple(
                    read(info, sel) if method(cls, sel) else None
                    for sel in map(selector, (b"thermalState", b"activeProcessorCount", b"physicalMemory"))
                )
        finally:
            drain(pool, selector(b"drain"))
    except (OSError, ImportError, AttributeError, ValueError):
        return None


def _mac(result):
    info = _process_info()
    if info:
        state, count, total = info
        if state in range(len(_STATES)):
            result.update(thermal=_STATES[state], source="macOS thermal state")
        if count:
            result["cpu_count"] = count
        if total:
            result["ram_total"] = total

    # Approximate reclaimable RAM conservatively. Exclude swap, compressed
    # pages and any inactive pages beyond the file-backed page count.
    raw = _run("/usr/bin/vm_stat")
    size = re.search(r"page size of (\d+) bytes", raw)
    pages = dict(re.findall(r"^([\w -]+):\s+(\d+)", raw, re.M))
    if size and "Pages free" in pages:
        reclaimable = min(int(pages.get(k, 0)) for k in ("Pages inactive", "File-backed pages"))
        result["ram_available"] = int(size[1]) * (int(pages["Pages free"]) + reclaimable)


def _read(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def _number(path):
    value = _read(path)
    return int(value) if value.isdecimal() and len(value) < 22 else None


def _limits(result, proc, root):
    # Respect the current cgroup and its parents where cgroup v2 is mounted.
    membership = re.search(r"^0::/([^\n]*)", _read(proc / "self/cgroup"), re.M)
    group = root
    if membership:
        relative = Path(membership[1])
        if not relative.is_absolute() and ".." not in relative.parts:
            group /= relative
    while True:
        cpu = _read(group / "cpu.max").split()
        if len(cpu) == 2 and all(v.isdecimal() for v in cpu) and int(cpu[1]):
            result["cpu_count"] = min(result["cpu_count"], max(1, int(cpu[0]) // int(cpu[1])))
        limit = _number(group / "memory.max")
        if limit is not None:
            result["ram_total"] = min(result["ram_total"] or limit, limit)
            used = _number(group / "memory.current")
            if used is not None and result["ram_available"] is not None:
                result["ram_available"] = min(result["ram_available"], max(0, limit - used))
        if group == root:
            break
        group = group.parent


def _linux_heat(result, root):
    # Early, application-specific bands. Kernel cooling remains authoritative.
    highest = -1
    hottest = None
    for zone in root.glob("thermal_zone[0-9]*"):
        name = _read(zone / "type").lower()
        if not name.startswith(("cpu", "soc", "x86_pkg_temp", "bcm2835", "bcm2711", "bcm2712")):
            continue
        temp = _number(zone / "temp")
        if temp is None or not 1000 <= temp <= 150000:
            continue
        hottest = max(hottest or 0, temp)
        critical = 80000
        serious = 76000
        for path in zone.glob("trip_point_*_temp"):
            threshold = _number(path)
            if threshold is None or not 10000 <= threshold <= 150000:
                continue
            kind = _read(path.with_name(path.name[:-4] + "type"))
            if kind == "critical":
                critical = min(critical, threshold)
            elif kind in ("hot", "passive"):
                serious = min(serious, threshold)
        serious = min(serious, critical - 4000)
        fair = min(70000, serious - 6000)
        highest = max(highest, sum(temp >= t for t in (fair, serious, critical)))
    if hottest is not None:
        result.update(temp_c=hottest / 1000, thermal=_STATES[highest], source="Linux CPU/SoC zones")


def _linux(result, proc=Path("/proc"), sysfs=Path("/sys")):
    try:
        result["cpu_count"] = max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        pass
    memory = _read(proc / "meminfo")
    for name, key in (("MemTotal", "ram_total"), ("MemAvailable", "ram_available")):
        match = re.search(r"^" + name + r":\s+(\d+) kB", memory, re.M)
        if match:
            result[key] = int(match[1]) * 1024
    _limits(result, proc, sysfs / "fs/cgroup")
    _linux_heat(result, sysfs / "class/thermal")


def _probe():
    result = dict(
        ram_total=None, ram_available=None, cpu_count=os.cpu_count() or 1,
        temp_c=None, thermal="unknown", source="No thermal sensor available",
    )
    if sys.platform == "darwin":
        _mac(result)
    elif sys.platform.startswith("linux"):
        _linux(result)
    if result["ram_total"] is not None and result["ram_available"] is not None:
        result["ram_available"] = min(result["ram_available"], result["ram_total"])
    return result


def sample():
    """Return an independent snapshot. Concurrent readers share one probe."""
    global _cached, _expires
    with _lock:
        if _cached is None or time.monotonic() >= _expires:
            _cached = _probe()
            _expires = time.monotonic() + 3
        return dict(_cached)
