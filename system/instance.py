"""One live service per workspace. The lock is held for the whole server lifetime.

Files in the workspace folder:
  service.lock  locked while a service owns the workspace (never deleted)
  service.json  {"port": N, "pid": P} of the current owner, for reconnect hints
  workspace.id  opaque random identity reported by /api/health
"""

import json
import os
from pathlib import Path
import re
import secrets

LOCK = "service.lock"
INFO = "service.json"
IDENT = "workspace.id"
_ID = re.compile(r"[0-9a-f]{32}")


class WorkspaceBusy(RuntimeError):
    """Another live process owns the workspace. Its jobs must be left untouched."""

    def __init__(self, port=None):
        self.port = port
        where = f" on port {port}" if port else ""
        super().__init__(
            f"This workspace is already open in another AI OS service{where}. "
            "Reconnect to that service, or start with a different AIOS_HOME. "
            "Nothing was stopped or marked interrupted."
        )


def _open(path, create):
    flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    if create:
        flags |= os.O_CREAT
    return os.open(path, flags, 0o600)


def _try_lock(fd):
    if os.name == "posix":
        import fcntl
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            return False
        return True
    import msvcrt
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        return False
    return True


def read_identity(home):
    """Return the opaque id or None. Never creates anything."""
    try:
        value = (Path(home) / IDENT).read_text("ascii").strip()
    except (OSError, UnicodeError):
        return None
    return value if _ID.fullmatch(value) else None


def _identity(home):
    current = read_identity(home)
    if current:
        return current
    value = secrets.token_hex(16)
    path = Path(home) / IDENT
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        current = read_identity(home)
        if current:
            return current
        raise RuntimeError(f"Unreadable {IDENT} in the workspace. Move it aside and restart.") from None
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write(value + "\n")
    return value


def owner(home):
    """Port of the live owner, 0 if it is live but unknown, None if nobody holds the workspace."""
    path = Path(home) / LOCK
    try:
        fd = _open(path, False)
    except OSError:
        return None
    try:
        if _try_lock(fd):
            return None
    finally:
        os.close(fd)  # Closing also drops a probe lock we just took.
    try:
        info = json.loads((Path(home) / INFO).read_text("utf-8"))
        port = info.get("port") if isinstance(info, dict) else None
        return port if type(port) is int and 1 <= port <= 65535 else 0
    except (OSError, ValueError):
        return 0


class Lease:
    """Hold before startup recovery so a second service never touches live jobs."""

    def __init__(self, home, port):
        self.home = Path(home)
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.fd = _open(self.home / LOCK, True)
        if not _try_lock(self.fd):
            os.close(self.fd)
            self.fd = None
            raise WorkspaceBusy(owner(self.home) or None)
        try:
            self.identity = _identity(self.home)
            info = self.home / INFO
            tmp = self.home / (INFO + ".tmp")
            tmp.write_text(json.dumps({"port": port, "pid": os.getpid()}), "utf-8")
            os.replace(tmp, info)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
