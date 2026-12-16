"""Send explicitly selected input to a one-use draft. Also installed on Linux."""

import http.client
import json
import os
from pathlib import Path
import re
import stat

LOOPBACK = "127.0.0.1"
MAX_BYTES = 250_000
MAX_CHARS = 6_000


def identify(number):
    """Health body of our loopback service, or None. Never follows redirects or proxies."""
    connection = http.client.HTTPConnection(LOOPBACK, number, timeout=0.6)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        if response.status == 200:
            body = json.loads(response.read(4096))
            if isinstance(body, dict) and body.get("app") == "ai-os":
                return body
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        pass
    finally:
        connection.close()
    return None


def health(number):
    """Only recognize our loopback service. Never follow redirects or use a proxy."""
    return identify(number) is not None


def _file(path):
    path = Path(path)
    name = path.name
    if (not name.isprintable() or name.strip() in ("", ".", "..")
            or len(name) > 128 or "\\" in name):
        raise ValueError("Use a simple file name of up to 128 characters.")
    # Never block on a named pipe or dereference a dropped symlink.
    flags = getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("Choose regular files, skipping folders and links.")
        with open(path, "rb", opener=lambda p, mode: os.open(p, mode | flags)) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("Choose regular files.")
            data = stream.read(MAX_BYTES + 1)
    except OSError:
        raise ValueError("Could not open a selected file. Check access and try again.") from None
    if len(data) > MAX_BYTES:
        raise ValueError("Each file must be 250 KB or smaller.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Choose UTF-8 plain text files.") from None
    if not text.strip() or "\0" in text:
        raise ValueError("Choose non-empty plain text files.")
    return {"name": name, "text": text}


def handoff(paths=(), text="", port=8765, *, start_service=None, verify=None):
    """Return a local review URL. No model, chat or file import is invoked here.

    verify(body) receives the service's health body and returns None to accept
    or a reason to refuse. It runs before anything is sent, including after a
    start_service() call, so a different or outdated service gets no selection.
    """
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("Choose a valid local port.")
    if len(paths) > 4:
        raise ValueError("Choose up to four text files.")
    if not isinstance(text, str) or len(text) > MAX_CHARS or "\0" in text:
        raise ValueError("Select up to 6,000 characters of plain text.")
    if not paths and not text.strip():
        raise ValueError("Choose a file or select some text first.")
    draft = {"text": text, "files": [_file(path) for path in paths]}
    data = json.dumps(draft, ensure_ascii=False).encode("utf-8")
    body = identify(port)
    if body is None:
        if start_service is None:
            raise RuntimeError("Start AI OS on this device and try again.")
        start_service(port)
        # Recheck: whatever answers now must pass the same checks.
        body = identify(port)
        if body is None:
            raise RuntimeError("AI OS stopped responding after it started. Nothing was sent. Try again.")
    if verify is not None:
        problem = verify(body)
        if problem:
            raise RuntimeError(f"{problem} Nothing was sent.")
    connection = http.client.HTTPConnection(LOOPBACK, port, timeout=5)
    try:
        connection.request("POST", "/api/handoff", data, {
            "X-AIOS": "workspace", "Content-Type": "application/json",
        })
        response = connection.getresponse()
        body = json.loads(response.read(4096))
        if response.status == 400:
            raise RuntimeError("AI OS declined the selection. Check for pending drafts or restart with the latest version.")
        key = body.get("id") if isinstance(body, dict) else None
        if response.status != 200 or not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise RuntimeError("AI OS did not return a valid draft. Check the workspace version.")
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise RuntimeError("Could not reach AI OS to prepare the draft.") from None
    finally:
        connection.close()
    return f"http://{LOOPBACK}:{port}/#handoff/{key}"
