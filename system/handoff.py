"""One-use desktop selections. No path access, database writes or model calls."""

import secrets
import threading
import time

from .store import validate_upload


# Four 250 KB files plus names and selection, even with six-byte JSON escapes.
MAX_WIRE_BYTES = 6_100_000
LIFETIME = 120
MAX_PENDING = 4


def _selection(body):
    if set(body) - {"text", "files"}:
        raise ValueError("Provide only selected text and files.")
    text, files = body.get("text", ""), body.get("files", [])
    if not isinstance(text, str) or len(text) > 6000 or "\0" in text:
        raise ValueError("Select up to 6,000 characters of plain text.")
    if not isinstance(files, list) or len(files) > 4:
        raise ValueError("Choose up to four files.")
    if not text.strip() and not files:
        raise ValueError("Select text or choose a file first.")
    # Escaped lone surrogates can survive JSON parsing but cannot be sent as UTF-8.
    text.encode()
    for item in files:
        if not isinstance(item, dict) or set(item) != {"name", "text"}:
            raise ValueError("Each file needs a name and text.")
        name = item["name"]
        validate_upload(name, item["text"])
        if len(name) > 128 or name.strip() in (".", "..") or not name.isprintable():
            raise ValueError("Use a simple file name.")
    return {"text": text, "files": [item.copy() for item in files]}


class Handoffs:
    """A bounded inbox scoped to one running workspace server."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = {}

    def _purge(self, now):
        for key, (deadline, _) in list(self._pending.items()):
            if deadline <= now:
                del self._pending[key]

    def expire(self):
        with self._lock:
            self._purge(time.monotonic())

    def put(self, body):
        selection = _selection(body)
        with self._lock:
            now = time.monotonic()
            self._purge(now)
            if len(self._pending) >= MAX_PENDING:
                raise ValueError("Open a pending desktop selection or try again in two minutes.")
            key = secrets.token_hex(16)
            self._pending[key] = (now + LIFETIME, selection)
            return key

    def take(self, key):
        with self._lock:
            self._purge(time.monotonic())
            entry = self._pending.pop(key, None)
            if entry is None:
                raise ValueError("Selection expired or already opened. Select it again on the desktop.")
            return entry[1]
