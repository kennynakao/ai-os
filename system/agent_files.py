"""File tools for a dedicated agent folder. The caller owns approval and root selection."""

from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time
import unicodedata

LIMIT = 250_000
DEPTH = 20
TRASH = ".agent-trash"
_TICKET = re.compile("[0-9a-f]{32}")
_TRASH_LIMIT = 200


def _string(description, maximum, minimum=1):
    return {"type": "string", "description": description, "minLength": minimum,
            "maxLength": maximum}


def _tool(name, description, required=(), **fields):
    return {"name": "file_" + name, "description": description,
            "inputSchema": {"type": "object", "properties": fields,
                            "required": list(required), "additionalProperties": False}}


_PATH = _string("Relative path in the agent folder, using / between names.", 1024)
_FOLDER = dict(_PATH, default=".")
_REV = dict(_string("SHA-256 revision returned by file_read.", 64, 64), pattern="^[0-9a-f]{64}$")
_TEXT = _string("UTF-8 text up to 250,000 bytes.", LIMIT, 0)
TOOLS = [
    _tool("list", "List visible entries in one agent folder.", path=_FOLDER),
    _tool("find", "Find agent files or folders recursively by a literal name fragment.",
          ("query",), query=_string("Case-insensitive name fragment.", 160), path=_FOLDER),
    _tool("read", "Read a UTF-8 text file and its revision.", ("path",), path=_PATH),
    _tool("write", "Create a text file. To overwrite, supply its current revision.",
          ("path", "text"), path=_PATH, text=_TEXT, revision=_REV),
    _tool("replace", "Replace exactly one matching text passage in an existing file.",
          ("path", "old", "new", "revision"), path=_PATH, old=dict(_TEXT, minLength=1),
          new=_TEXT, revision=_REV),
    _tool("mkdir", "Create one folder inside an existing folder.", ("path",), path=_PATH),
    _tool("move", "Move or rename a text file to a new path.",
          ("path", "destination", "revision"), path=_PATH, destination=_PATH, revision=_REV),
    _tool("copy", "Copy text to a new file without overwriting.",
          ("path", "destination"), path=_PATH, destination=_PATH),
    _tool("trash", "Move a text file to private trash. Save the returned recovery ticket.",
          ("path", "revision"), path=_PATH, revision=_REV),
    _tool("restore", "Restore a trashed file to its original path without overwriting.",
          ("ticket",), ticket=dict(_string("Ticket from file_trash.", 32, 32),
                                   pattern="^[0-9a-f]{32}$")),
]
_SCHEMAS = {tool["name"]: tool["inputSchema"] for tool in TOOLS}


def _validate(name, args):
    schema = _SCHEMAS.get(name) if isinstance(name, str) else None
    if not schema or not isinstance(args, dict) or not set(schema["required"]) <= args.keys():
        raise ValueError("Unknown file tool or missing required arguments.")
    for key, value in args.items():
        field = schema["properties"].get(key)
        if (not field or not isinstance(value, str)
                or not field["minLength"] <= len(value) <= field["maxLength"]
                or ("pattern" in field and not re.fullmatch(field["pattern"], value))):
            raise ValueError("Invalid file tool arguments. Check the tool schema.")


def _parts(path, folder=False):
    if folder and path == ".":
        return ()
    parts = tuple(path.split("/"))
    if len(parts) > DEPTH or len(path.encode()) > 1024:
        raise ValueError("Use a shorter relative path.")
    for part in parts:
        key = unicodedata.normalize("NFKC", part).casefold()
        if (not key or not key.isprintable() or key != key.strip() or key.startswith(".")
                or any(c in key for c in "/\\:\0") or len(part.encode()) > 255
                or key.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx", ".sqlite", ".sqlite3",
                                 ".db", ".env", ".desktop", ".app", ".command", ".tokens"))
                or key in {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "credentials",
                           "credentials.json", "secrets.json", "authorized_keys", "workspace.sqlite3.lock"}):
            raise ValueError("Use visible relative names without private files or special components.")
    return parts


def _encode(text):
    data = text.encode("utf-8")
    if b"\0" in data or len(data) > LIMIT:
        raise ValueError("Use UTF-8 text up to 250,000 bytes without NUL characters.")
    return data


def _id(info):
    return info.st_dev, info.st_ino


def _stamp(info):
    return _id(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _file_info(path, data):
    return {"path": path, "size": len(data), "revision": hashlib.sha256(data).hexdigest()}


def _safe(info, device):
    return (info.st_dev == device and info.st_uid == os.geteuid()
            and not (info.st_mode & 0o022)
            and not (getattr(info, "st_flags", 0) & getattr(stat, "UF_HIDDEN", 0))
            and (stat.S_ISDIR(info.st_mode) or
                 (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o6000)))


def _directory(path, parent=None):
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)


def _system_root(root):
    """Translate only OS-managed aliases, never resolve links supplied by the model."""
    if sys.platform == "darwin" and root.parts[1:2] in (("var",), ("tmp",)):
        return Path("/private").joinpath(*root.parts[1:])
    if sys.platform == "linux" and root == Path("/var/lib/ai-os-agent/files"):
        # DynamicUser may expose this StateDirectory as a link. Only accept
        # its fixed private destination, still using no-follow traversal there.
        private = Path("/var/lib/private/ai-os-agent")
        if root.parent.is_symlink() and root.parent.resolve() == private:
            return private / "files"
    return root


def _open_root(root):
    """Pin each component before using it."""
    root = _system_root(Path(root).expanduser().absolute())
    if (root.anchor != "/" or ".." in root.parts
            or root in (Path.home().resolve(), *Path.home().resolve().parents)):
        raise ValueError("Choose a dedicated agent folder.")
    fd = _directory("/")
    try:
        for part in root.parts[1:]:
            try:
                child = _directory(part, fd)
            except FileNotFoundError:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = _directory(part, fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if not _safe(info, info.st_dev):
            raise ValueError("Use an agent folder owned by this account without public write access.")
        return os.dup(fd)
    except OSError:
        raise ValueError("Choose a writable agent folder without symbolic links.") from None
    finally:
        os.close(fd)


@contextmanager
def _folder(base, parts, device):
    fd = os.dup(base)
    try:
        for part in parts:
            child = _directory(part, fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if not _safe(info, device) or (part == TRASH and info.st_mode & 0o077):
                raise ValueError("The folder is outside the permitted filesystem or permissions.")
        yield fd
    finally:
        os.close(fd)


def _stat(fd, name):
    return os.stat(name, dir_fd=fd, follow_symlinks=False)


def _read(fd, name, limit=LIMIT):
    before = _stat(fd, name)
    if (not stat.S_ISREG(before.st_mode) or not _safe(before, os.fstat(fd).st_dev)
            or before.st_size > limit):
        raise ValueError("Select a small regular text file owned by this account without links.")
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY,
                          dir_fd=fd), "rb") as source:
        if _stamp(before) != _stamp(os.fstat(source.fileno())):
            raise ValueError("File changed. Read it again.")
        data = source.read(limit + 1)
        if _stamp(before) != _stamp(os.fstat(source.fileno())) or len(data) != before.st_size:
            raise ValueError("File changed. Read it again.")
    if b"\0" in data:
        raise ValueError("Choose a UTF-8 text file.")
    return data.decode("utf-8"), _stamp(before)


def _check(fd, name, stamp):
    if _stamp(_stat(fd, name)) != stamp:
        raise ValueError("File changed. Read it again.")


UNSYNCED = ("The change took effect, but the folder could not be flushed to disk. "
            "It may not survive a power loss.")
STRAY = ("The change took effect, but a temporary .staging file could not be removed. "
         "The new file may be unreadable here until that stray file is deleted.")


def _once(text, old):
    """True only if old occurs exactly once, counting overlapping matches."""
    first = text.find(old)
    return first >= 0 and text.find(old, first + 1) < 0


def _sync(fd):
    """Flush a folder after a change has already taken effect. Returns warnings, never raises OSError."""
    try:
        os.fsync(fd)
        return []
    except OSError:
        return [UNSYNCED]


def _report(result, warnings):
    if warnings:
        result["warning"] = " ".join(dict.fromkeys(warnings))
    return result


def _publish(fd, name, data, stamp=None):
    """Stage in the destination folder and publish complete contents only.

    Raises only when nothing was published. After the commit point, cleanup and
    directory-sync failures are returned as warnings so a caller never rolls back
    bookkeeping (such as an undo checkpoint) for a change that already took effect.
    A non-OSError escaping after the commit carries committed=True.
    """
    tmp = ".staging-" + secrets.token_hex(16)
    handle = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    committed = False
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if stamp is None:
            # Atomic exclusive creation, including on a case-insensitive volume.
            os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        else:
            _check(fd, name, stamp)
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        committed = True
        warnings = []
        if stamp is None:
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass
            except OSError:
                warnings.append(STRAY)
        return warnings + _sync(fd)
    except BaseException as exc:
        if committed:
            exc.committed = True
        else:
            try:
                os.unlink(tmp, dir_fd=fd)
            except OSError:
                pass  # Never mask the real failure with a cleanup error.
        raise


def _listing(base, prefix, query):
    device = os.fstat(base).st_dev
    found, pending, scans = [], [prefix], 0
    term = unicodedata.normalize("NFC", query).casefold() if query is not None else ""
    if query is not None and not term.strip():
        raise ValueError("Use a nonempty name fragment.")
    truncated = False
    while pending and not truncated:
        parts = pending.pop()
        try:
            with _folder(base, parts, device) as folder, os.scandir(folder) as entries:
                for entry in entries:
                    scans += 1
                    if scans > 4000 or len(found) >= 100:
                        truncated = True
                        break
                    path = "/".join((*parts, entry.name))
                    try:
                        names = _parts(path)
                        info = _stat(folder, entry.name)
                    except (OSError, ValueError):
                        continue
                    if not _safe(info, device):
                        continue
                    is_dir = stat.S_ISDIR(info.st_mode)
                    if is_dir and term and len(names) < DEPTH:
                        pending.append(names)
                    if term in unicodedata.normalize("NFC", entry.name).casefold():
                        found.append({"path": path, "type": "directory" if is_dir else "file",
                                      **({} if is_dir else {"size": info.st_size})})
        except (OSError, ValueError):
            if parts == prefix:
                raise
    found.sort(key=lambda e: e["path"].casefold())
    return {"entries": found, "truncated": truncated}


class Files:
    """Root is supplied by the local operator, never by tool arguments."""

    def __init__(self, root):
        if sys.platform != "darwin" and not sys.platform.startswith("linux"):
            raise RuntimeError("File tools require macOS or Linux with directory descriptor support.")
        self._root = _open_root(root)
        self._device = os.fstat(self._root).st_dev
        self._lock = threading.Lock()

    def close(self):
        with self._lock:
            if self._root is not None:
                os.close(self._root)
                self._root = None

    @contextmanager
    def _session(self):
        import fcntl
        with self._lock:
            if self._root is None:
                raise RuntimeError("The file session is closed.")
            try:
                # Cooperating processes serialize mutations and revision checks.
                fcntl.flock(self._root, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    yield
                finally:
                    fcntl.flock(self._root, fcntl.LOCK_UN)
            except UnicodeError:
                raise ValueError("Use valid UTF-8 text and paths.") from None
            except FileNotFoundError:
                raise ValueError("Path missing. List the folder or create its parent first.") from None
            except FileExistsError:
                raise ValueError("Destination exists. Read its revision before editing.") from None
            except BlockingIOError:
                raise RuntimeError("Agent folder busy. Retry this action.") from None
            except OSError:
                raise ValueError("File unavailable. Check names, permissions and links.") from None

    def call(self, name, arguments):
        _validate(name, arguments)
        with self._session():
            return self._run(name, arguments)

    def trash(self):
        """Operator-only listing of recovery records. Never exposed as a model tool."""
        with self._session():
            try:
                _stat(self._root, TRASH)
            except FileNotFoundError:
                return {"entries": [], "truncated": False}
            found = []
            with _folder(self._root, (TRASH,), self._device) as trash:
                # Order by deletion time before truncating, so a full Trash still shows
                # the newest records rather than whichever tickets sort first by name.
                dated = []
                for name in os.listdir(trash):
                    if not _TICKET.fullmatch(name):
                        continue
                    try:
                        dated.append((_stat(trash, name).st_mtime_ns, name))
                    except OSError:
                        continue
                dated.sort(reverse=True)
                for _, ticket in dated[:_TRASH_LIMIT]:
                    try:
                        found.append(self._trash_entry(trash, ticket))
                    except (OSError, ValueError, UnicodeError):
                        continue
            return {"entries": found, "truncated": len(dated) > _TRASH_LIMIT}

    def absent(self, path):
        """Verified absence: True only if the parent folder opens and holds nothing at that name.

        Returns False if any entry (file, folder, link) occupies the name. Raises
        ValueError when absence cannot be confirmed, e.g. the parent is unreadable.
        A failed read is never treated as absence.
        """
        if not isinstance(path, str):
            raise ValueError("Invalid path.")
        parts = _parts(path)
        with self._session():
            with _folder(self._root, parts[:-1], self._device) as parent:
                try:
                    _stat(parent, parts[-1])
                except FileNotFoundError:
                    return True
                return False

    def _trash_entry(self, trash, ticket):
        info = _stat(trash, ticket)
        if not stat.S_ISREG(info.st_mode) or not _safe(info, self._device):
            raise ValueError("Skip unsafe record.")
        handle = os.open(ticket, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY, dir_fd=trash)
        with os.fdopen(handle, "rb") as source:
            if _id(os.fstat(source.fileno())) != _id(info):
                raise ValueError("Record changed.")
            head = source.read(1026)
        path, sep, _ = head.partition(b"\n")
        if not sep:
            raise ValueError("Invalid recovery record.")
        path = path.decode("utf-8")
        parts = _parts(path)
        state = "ready"
        try:
            with _folder(self._root, parts[:-1], self._device) as parent:
                try:
                    _stat(parent, parts[-1])
                    state = "conflict"
                except FileNotFoundError:
                    pass
        except (OSError, ValueError):
            state = "folder_missing"
        return {"ticket": ticket, "path": path, "restore_to": path, "size": info.st_size - len(path.encode()) - 1,
                "deleted": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(info.st_mtime)),
                "conflict": state == "conflict", "folder_missing": state == "folder_missing"}

    def revert(self, ticket, revision):
        """Operator-only undo: put a checkpoint's exact bytes back if the edit is still current."""
        if (not isinstance(ticket, str) or not _TICKET.fullmatch(ticket)
                or not isinstance(revision, str) or not re.fullmatch(_REV["pattern"], revision)):
            raise ValueError("Invalid undo checkpoint.")
        with self._session():
            with _folder(self._root, (TRASH,), self._device) as trash:
                payload, record = _read(trash, ticket, LIMIT + 1025)
                path, sep, text = payload.partition("\n")
                if not sep:
                    raise ValueError("Invalid recovery record.")
                parts, data = _parts(path), _encode(text)
                with _folder(self._root, parts[:-1], self._device) as parent:
                    current, stamp = _read(parent, parts[-1])
                    edited = current.encode()
                    if hashlib.sha256(edited).hexdigest() != revision:
                        raise ValueError("The file changed after this edit. Undo refused; nothing was changed.")
                    redo, created = self._record(path, edited)
                    try:
                        warnings = _publish(parent, parts[-1], data, stamp)
                    except BaseException as exc:
                        if not getattr(exc, "committed", False):
                            self._discard(redo, created)
                        raise
                # The file is already reverted. Keep both versions until the
                # replacement is known to be durable across a power loss.
                if warnings:
                    warnings.append("Both versions are still in Trash.")
                    return _report(dict(_file_info(path, data), backup=redo), warnings)
                try:
                    _check(trash, ticket, record)
                    os.unlink(ticket, dir_fd=trash)
                except (OSError, ValueError):
                    warnings.append("The used undo checkpoint is still in Trash. Restoring it is refused "
                                    "while the file exists.")
                else:
                    warnings += _sync(trash)
            return _report(dict(_file_info(path, data), backup=redo), warnings)

    def _record(self, path, data):
        """Save a durable, readable recovery record in private trash before any change.

        Returns its ticket. Raises, leaving nothing behind where possible, if the
        record cannot be confirmed: callers must not proceed without it.
        """
        created = False
        try:
            os.mkdir(TRASH, 0o700, dir_fd=self._root)
            created = True
        except FileExistsError:
            pass
        ticket = secrets.token_hex(16)
        published = False
        try:
            if created:
                os.fsync(self._root)
            with _folder(self._root, (TRASH,), self._device) as trash:
                try:
                    warnings = _publish(trash, ticket, path.encode() + b"\n" + data)
                except BaseException as exc:
                    published = getattr(exc, "committed", False)
                    raise
                published = True
                if warnings:
                    raise ValueError("Could not save a durable backup checkpoint in private Trash. "
                                     "Nothing was changed.")
        except BaseException:
            if published:
                self._discard(ticket, created)
            elif created:
                try:
                    os.rmdir(TRASH, dir_fd=self._root)
                except OSError:
                    pass
            raise
        return ticket, created

    def _discard(self, ticket, created):
        try:
            with _folder(self._root, (TRASH,), self._device) as trash:
                os.unlink(ticket, dir_fd=trash)
                os.fsync(trash)
            if created:
                os.rmdir(TRASH, dir_fd=self._root)
        except (OSError, ValueError):
            pass

    def _run(self, name, args):
        path = args.get("path", ".")
        if name in ("file_list", "file_find"):
            return _listing(self._root, _parts(path, folder=True), args.get("query"))
        if name == "file_restore":
            with _folder(self._root, (TRASH,), self._device) as trash:
                payload, stamp = _read(trash, args["ticket"], LIMIT + 1025)
                path, sep, text = payload.partition("\n")
                if not sep:
                    raise ValueError("Invalid recovery record.")
                parts, data = _parts(path), _encode(text)
                with _folder(self._root, parts[:-1], self._device) as dest:
                    try:
                        warnings = _publish(dest, parts[-1], data)
                    except FileExistsError:
                        raise ValueError("A file already exists at " + path + ". Rename that replacement "
                                         "before restoring. Nothing was overwritten.") from None
                # Restored. A leftover record cannot be replayed: restore never overwrites.
                if warnings:
                    # The restored file is not confirmed durable. Keep the record as the
                    # only sure copy rather than dropping it on a possibly lost restore.
                    warnings.append("The Trash record was kept because the restored file could not be "
                                    "confirmed on disk. Restoring it again is refused while the file exists.")
                    return _report(_file_info(path, data), warnings)
                try:
                    _check(trash, args["ticket"], stamp)
                    os.unlink(args["ticket"], dir_fd=trash)
                except (OSError, ValueError):
                    warnings.append("The Trash record could not be removed. Restoring it again is "
                                    "refused while the file exists.")
                else:
                    warnings += _sync(trash)
                return _report(_file_info(path, data), warnings)
        parts = _parts(path)
        leaf = parts[-1]
        with _folder(self._root, parts[:-1], self._device) as parent:
            if name == "file_mkdir":
                os.mkdir(leaf, 0o700, dir_fd=parent)
                return _report({"path": path, "type": "directory"}, _sync(parent))
            if name == "file_write" and "revision" not in args:
                data = _encode(args["text"])
                return _report(_file_info(path, data), _publish(parent, leaf, data))
            text, stamp = _read(parent, leaf)
            data = text.encode()
            result = _file_info(path, data)
            if name == "file_read":
                return dict(result, text=text)
            if name != "file_copy" and result["revision"] != args["revision"]:
                raise ValueError("Revision changed. Read the file again before editing.")
            if name in ("file_write", "file_replace"):
                if name == "file_replace":
                    old = args["old"]
                    if not _once(text, old):
                        raise ValueError("Provide a passage that occurs exactly once.")
                    new_text = text.replace(old, args["new"], 1)
                else:
                    new_text = args["text"]
                new_data = _encode(new_text)
                # Checkpoint the exact prior bytes before replacing them.
                backup, created = self._record(path, data)
                try:
                    warnings = _publish(parent, leaf, new_data, stamp)
                except BaseException as exc:
                    # Keep the checkpoint once the file was replaced: it is the only undo.
                    if not getattr(exc, "committed", False):
                        self._discard(backup, created)
                    raise
                return _report(dict(_file_info(path, new_data), backup=backup), warnings)
            warnings = []
            if name == "file_trash":
                result["ticket"] = self._record(path, data)[0]
            elif name in ("file_move", "file_copy"):
                target = _parts(args["destination"])
                with _folder(self._root, target[:-1], self._device) as dest:
                    warnings = _publish(dest, target[-1], data)
                result["path"] = args["destination"]
                if name == "file_copy":
                    return _report(result, warnings)
                if warnings:
                    # Destination folder not flushed, or a stray staging link leaves the
                    # new file unreadable. Never retire the last confirmed readable copy.
                    raise ValueError("Copied to " + args["destination"] + ", but that copy could not be "
                                     "confirmed on disk, so the original " + path + " was kept. "
                                     "Both paths may exist now. Check them before retrying.")
                try:
                    _check(parent, leaf, stamp)
                    os.unlink(leaf, dir_fd=parent)
                except (OSError, ValueError):
                    raise ValueError("Copied to " + args["destination"] + ", but the original " + path
                                     + " changed or could not be removed, so it was kept. "
                                     "Both paths exist now. Check them before retrying.") from None
                return _report(result, warnings + _sync(parent))
            else:
                raise ValueError("Unknown file action.")
            _check(parent, leaf, stamp)
            os.unlink(leaf, dir_fd=parent)
            return _report(result, warnings + _sync(parent))
