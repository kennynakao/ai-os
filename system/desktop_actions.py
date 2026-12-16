"""Typed, one-shot actions on the local Xfce guest. No arbitrary command interpreter."""

import ipaddress
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
from urllib.parse import urlsplit, urlunsplit


_BROWSER = (
    "/usr/bin/chromium", "--no-first-run", "--no-default-browser-check",
    "--disable-background-networking", "--disable-extensions",
    "--user-data-dir=/home/ai/.config/aios-workflows", "--incognito",
)
_OPEN = {
    "files": ("/usr/bin/thunar", "/home/ai"),
    "editor": ("/usr/bin/mousepad",),
    "browser": (*_BROWSER, "--new-window", "about:blank"),
    "chat": ("/usr/local/bin/aios-open", "chat"),
    "monitor": ("/usr/local/bin/aios-open", "monitor"),
}
_LABEL = {"files": "Files", "editor": "Text editor", "browser": "Browser",
          "chat": "Chat", "monitor": "Device Monitor"}
_DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_PRIVATE_SUFFIXES = (".localhost", ".local", ".home", ".lan", ".internal", ".onion",
                     ".arpa", ".invalid", ".test", ".example", ".corp", ".localdomain")


def _normalize_url(value):
    if (not isinstance(value, str) or len(value) > 2048 or not value.isascii()
            or not value.isprintable() or " " in value or "\\" in value):
        raise ValueError("Use an HTTP or HTTPS URL with a public domain.")
    parsed = urlsplit(value)
    host = parsed.netloc.lower()
    # Validate the entire authority, not just hostname. This also excludes userinfo,
    # escape sequences, ports, IPv6, and alternate encodings of IPv4 numbers.
    if (parsed.scheme not in ("https", "http") or len(host) > 253
            or not _DOMAIN.fullmatch(host) or host.endswith(_PRIVATE_SUFFIXES)
            or any(part.startswith("xn--") for part in host.split("."))):
        raise ValueError("Choose a public domain without credentials, a port or a local IP.")
    canonical = urlunsplit((parsed.scheme, host, parsed.path or "/", parsed.query, parsed.fragment))
    if len(canonical) > 2048:
        raise ValueError("Use a shorter public URL.")
    return canonical


def normalize(step):
    """Prepare a canonical preview without any network or display access."""
    if not isinstance(step, dict):
        raise ValueError("Expected a desktop action.")
    action = step.get("action")
    if action == "open_url" and set(step) == {"action", "url"}:
        return {"action": action, "url": _normalize_url(step["url"])}
    if action in ("open_app", "focus_app") and set(step) == {"action", "app"}:
        if isinstance(step["app"], str) and step["app"] in _OPEN:
            return {"action": action, "app": step["app"]}
    raise ValueError("Unsupported desktop action, application or extra arguments.")


def available():
    """Require the installed guest, a local X server, and the guest user's session."""
    try:
        return (sys.platform == "linux" and os.environ.get("AIOS_GUEST") == "1"
                and os.geteuid() != 0 and os.environ.get("DISPLAY") == ":0"
                and Path("/etc/aios-installed").is_file()
                and Path("/tmp/.X11-unix/X0").is_socket()
                and Path("/home/ai/.Xauthority").owner() == "ai"
                and Path("/home/ai/.Xauthority").stat().st_uid == os.geteuid()
                and any(p.read_bytes().strip() == b"AIOS-system"
                        for p in Path("/sys/block").glob("vd*/serial")))
    except (KeyError, OSError, RuntimeError):
        return False


def _public_domain(url):
    # Preflight the approved initial destination only. Browser redirects and
    # subsequent lookups are subject to the guest's usual network policy.
    try:
        answers = socket.getaddrinfo(urlsplit(url).hostname, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise RuntimeError("Could not resolve this domain in the guest.") from exc
    addresses = [ipaddress.ip_address(row[4][0]) for row in answers]
    if not addresses or any(not a.is_global or a.is_multicast or a.is_reserved for a in addresses):
        raise RuntimeError("This destination does not resolve to a public address.")


def _session():
    # The workspace is started just before dbus-run-session. Let GTK autolaunch
    # if no session bus is set. Never forward provider secrets to desktop apps.
    return {"HOME": "/home/ai", "USER": "ai", "LOGNAME": "ai", "LANG": "C.UTF-8",
            "PATH": "/usr/local/bin:/usr/bin:/bin", "DISPLAY": ":0",
            "XAUTHORITY": "/home/ai/.Xauthority", "GDK_BACKEND": "x11",
            "XDG_RUNTIME_DIR": "/run/user/" + str(os.geteuid()),
            "XDG_CURRENT_DESKTOP": "XFCE", "XDG_SESSION_TYPE": "x11",
            "CHROMIUM_USER_FLAGS": "--disable-gpu --disable-background-networking --disable-default-apps"}


class Cancelled(RuntimeError):
    """The caller withdrew the action before dispatch. Nothing was launched."""


def _dispatch(commit):
    # The last point at which a stop can still prevent the launch. Once the
    # gate returns True the caller must treat the action as committed.
    if commit is not None and commit() is not True:
        raise Cancelled("Stopped before dispatch. Nothing was launched.")


def execute(step, *, approved=False, commit=None):
    """Dispatch a step only after the caller has approved this exact preview.

    commit, if given, is called after any slow lookup and immediately before the
    launch. Return True to proceed; anything else raises Cancelled.
    """
    if approved is not True:
        raise RuntimeError("Review and approve this desktop action first.")
    step = normalize(step)
    if not available():
        raise RuntimeError("Open the Linux virtual desktop to use this action.")
    options = dict(cwd="/home/ai", stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, env=_session(), shell=False)
    try:
        if step["action"] == "focus_app":
            # Wnck must run on a main thread. A bounded child isolates X11 errors
            # from the HTTP server and never receives a keystroke or a window ID.
            cmd = ["/usr/bin/python3", "-I", "-B", str(Path(__file__).resolve()),
                   "--focus", step["app"]]
            options["env"]["AIOS_GUEST"] = "1"
            _dispatch(commit)
            if subprocess.run(cmd, timeout=4, **options).returncode:
                raise RuntimeError("Open the target app in the guest before switching to it.")
            return "Requested focus for " + _LABEL[step["app"]] + "."
        if step["action"] == "open_url":
            _public_domain(step["url"])
            cmd = [*_BROWSER, "--new-tab", step["url"]]
            label = "a browser tab"
        else:
            cmd = list(_OPEN[step["app"]])
            label = _LABEL[step["app"]]
        _dispatch(commit)
        child = subprocess.Popen(cmd, start_new_session=True, **options)
        threading.Thread(target=child.wait, daemon=True).start()
        return "Requested " + label + " in the Linux desktop."
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("The guest could not start this desktop action.") from exc


def _matches(app, wm_class, title):
    if app in ("files", "editor"):
        return wm_class == {"files": "thunar", "editor": "mousepad"}[app]
    if wm_class not in ("chromium", "chromium-browser", "google-chrome"):
        return False
    if title.startswith("Device Monitor · AI OS"):
        return app == "monitor"
    if title == "AI OS · Workspace" or title.endswith(" · AI OS"):
        return app == "chat"
    return app == "browser"


def _focus(app):
    """Ask Xfce to activate a matching visible application, without sending input."""
    import ctypes as c

    class List(c.Structure):
        pass
    ptr = c.c_void_p
    List._fields_ = [("window", ptr), ("next", c.POINTER(List)), ("prev", c.POINTER(List))]
    gtk = c.CDLL("libgtk-3.so.0")
    wnck = c.CDLL("libwnck-3.so.0")
    if not gtk.gtk_init_check(None, None):
        return False
    wnck.wnck_screen_get_default.restype = ptr
    screen = ptr(wnck.wnck_screen_get_default())
    if not screen:
        return False
    wnck.wnck_screen_force_update(screen)
    wnck.wnck_screen_get_windows_stacked.restype = c.POINTER(List)
    wnck.wnck_window_get_class_group_name.restype = c.c_char_p
    wnck.wnck_window_get_name.restype = c.c_char_p
    items = wnck.wnck_screen_get_windows_stacked(screen)
    match = None
    while items:
        window = ptr(items.contents.window)
        group = (wnck.wnck_window_get_class_group_name(window) or b"").decode(errors="replace")
        title = (wnck.wnck_window_get_name(window) or b"").decode(errors="replace")
        if _matches(app, group.lower(), title):
            match = window
        items = items.contents.next
    if not match:
        return False
    gtk.gdk_get_default_root_window.restype = ptr
    root = ptr(gtk.gdk_get_default_root_window())
    gtk.gdk_window_set_events(root, gtk.gdk_window_get_events(root) | (1 << 16))
    stamp = gtk.gdk_x11_get_server_time(root)
    wnck.wnck_window_activate(match, c.c_uint32(stamp))
    gtk.gdk_flush()
    return True


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--focus" or sys.argv[2] not in _OPEN or not available():
        sys.exit(2)
    sys.exit(0 if _focus(sys.argv[2]) else 1)
