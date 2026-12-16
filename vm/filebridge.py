"""Ephemeral, one-way Mac → QEMU transfers. The VM never supplies a host path."""
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from urllib.parse import parse_qs, quote, unquote, urlsplit


LIMIT = 1024**3
CHUNK = 256 * 1024
DIR_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
PICKER = '''try
    set chosen to choose folder with prompt "Allow the Linux VM to search and copy files in this folder and subfolders until you stop sharing or quit the VM."
    return POSIX path of chosen
on error number -128
    return ""
end try'''


class Problem(Exception):
    def __init__(self, message, status=400):
        self.status = status
        super().__init__(message)


def filename(value):
    if (not isinstance(value, str) or not value or value in (".", "..")
            or any(c in "/\\" or unicodedata.category(c) in ("Cc", "Cs", "Cf") for c in value)
            or len(value.encode()) > 255):
        raise Problem("Choose a regular file with a valid name.")
    return value


def identity(info):
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


def walk(fd, device, prefix=()):
    """Never follow links or descend into another filesystem. Yield progress for scan limits."""
    with os.scandir(fd) as items:
        for item in items:
            yield None
            if item.name.startswith("."):
                continue
            try:
                path = prefix + (filename(item.name),)
                info = os.stat(item.name, dir_fd=fd, follow_symlinks=False)
                if info.st_dev != device or getattr(info, "st_flags", 0) & getattr(stat, "UF_HIDDEN", 0):
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= LIMIT:
                    yield path, info
                elif stat.S_ISDIR(info.st_mode) and len(path) < 40:
                    child = os.open(item.name, DIR_FLAGS, dir_fd=fd)
                    try:
                        if os.fstat(child).st_dev == device:
                            yield from walk(child, device, path)
                    finally:
                        os.close(child)
            except (OSError, Problem):
                continue


class Transfers:
    def __init__(self, scratch, folder=None):
        self.directory = scratch / "transfers"
        self.directory.mkdir(mode=0o700)
        self.token = secrets.token_hex(32)
        self.lock = threading.Condition()
        self.choosing = threading.Lock()
        self.root = self.folder = None
        self.generation = 0
        self.matches = OrderedDict()
        self.jobs = OrderedDict()
        self.reserved = self.uploading = 0
        self.seen = float("-inf")
        self.closed = False
        if folder:
            self.share(folder)

    def close(self):
        with self.lock:
            self.closed = True
            self.share(None)
            self.lock.notify_all()

    def share(self, folder):
        fd = name = None
        if folder is not None:
            folder = Path(folder).expanduser().resolve(strict=True)
            if folder == Path.home() or folder in Path.home().parents or not folder.name:
                raise Problem("Choose a specific folder instead of an entire home or drive.")
            name = filename(folder.name)
            fd = os.open(folder, DIR_FLAGS)
        with self.lock:
            if fd is not None and self.closed:
                os.close(fd)
                raise Problem("The VM session ended.", 410)
            if self.root is not None:
                os.close(self.root)
            self.root, self.folder = fd, name
            self.generation += 1
            self.matches.clear()
            return {"folder": name}

    def choose(self):
        if sys.platform != "darwin":
            raise Problem("Start Desktop.command with --share-mac and a folder path.")
        if not self.choosing.acquire(blocking=False):
            raise Problem("A folder picker is already open.", 409)
        try:
            generation = self.generation
            result = subprocess.run(["/usr/bin/osascript", "-e", PICKER],
                                    capture_output=True, timeout=180, text=True)
            if result.returncode:
                raise Problem("Could not open the Mac folder picker. Try --share-mac.", 503)
            selected = result.stdout.removesuffix("\n")
            with self.lock:
                if not selected or generation != self.generation:
                    return {"folder": self.folder}
                return self.share(selected)
        finally:
            self.choosing.release()

    def search(self, query):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 128:
            raise Problem("Enter 1–128 characters to search filenames.")
        term = unicodedata.normalize("NFC", query.strip()).casefold()
        with self.lock:
            result = {"folder": self.folder, "files": [], "truncated": False}
            if self.root is None:
                return result
            generation, fd = self.generation, os.dup(self.root)
        matches = {}
        try:
            start = time.monotonic()
            for index, match in enumerate(walk(fd, os.fstat(fd).st_dev)):
                if self.generation != generation:
                    raise Problem("The shared folder changed.", 409)
                if index >= 50000 or time.monotonic()-start > 5:
                    result["truncated"] = True
                    break
                if match is None:
                    continue
                path, info = match
                if term not in unicodedata.normalize("NFC", path[-1]).casefold():
                    continue
                if len(matches) == 100:
                    result["truncated"] = True
                    break
                key = secrets.token_hex(16)
                matches[key] = path, identity(info)
                result["files"].append({"id": key, "name": path[-1], "size": info.st_size,
                                        "path": "/".join(path)})
        finally:
            os.close(fd)
        with self.lock:
            if self.generation != generation:
                raise Problem("The shared folder changed.", 409)
            self.matches.update(matches)
            while len(self.matches) > 2000:
                self.matches.popitem(last=False)
        result["files"].sort(key=lambda item: item["path"].casefold())
        return result

    @contextmanager
    def selected(self, key):
        with self.lock:
            if not isinstance(key, str) or key not in self.matches or self.root is None:
                raise Problem("File is no longer shared. Search again.", 404)
            parts, snapshot = self.matches[key]
            folder, generation = os.dup(self.root), self.generation
        try:
            # Reopen every component relative to the pinned folder. A path may
            # have changed between displaying search results and the click.
            for component in parts[:-1]:
                child = os.open(component, DIR_FLAGS, dir_fd=folder)
                os.close(folder)
                folder = child
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        finally:
            os.close(folder)
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if (identity(info) != snapshot or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1 or generation != self.generation):
                raise Problem("The file changed. Search again.", 409)
            yield source, parts[-1], info.st_size, generation

    def stage(self, source, name, size, generation=None):
        filename(name)
        if size > LIMIT:
            raise Problem("Files may be up to 1 GiB each.", 413)
        key = secrets.token_hex(16)
        path = self.directory / key
        with self.lock:
            outstanding = sum(j["state"] == "queued" for j in self.jobs.values())
            if outstanding + self.uploading >= 64 or self.reserved + size > 2 * LIMIT:
                raise Problem("Let the current transfers finish, then try again.", 429)
            if shutil.disk_usage(self.directory).free < size + 64*1024**2:
                raise Problem("Insufficient temporary space on the Mac.", 507)
            self.reserved += size
            self.uploading += 1
        try:
            digest = hashlib.sha256()
            with path.open("xb") as out:
                remaining = size
                while remaining:
                    if self.closed or (generation is not None and generation != self.generation):
                        raise Problem("Sharing ended during the transfer.", 409)
                    chunk = source.read(min(CHUNK, remaining))
                    if not chunk:
                        raise Problem("Incomplete transfer. Try again.")
                    out.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
            with self.lock:
                if self.closed or (generation is not None and generation != self.generation):
                    raise Problem("Sharing ended during the transfer.", 409)
                job = dict(id=key, name=name, size=size, state="queued", sha256=digest.hexdigest())
                self.jobs[key] = job
                if len(self.jobs) > 100:
                    oldest = next(k for k, j in self.jobs.items() if j["state"] != "queued")
                    del self.jobs[oldest]
                self.lock.notify_all()
                return job.copy()
        finally:
            with self.lock:
                self.uploading -= 1
                if key not in self.jobs:
                    self.reserved -= size
                    path.unlink(missing_ok=True)

    def inbox(self):
        with self.lock:
            self.seen = time.monotonic()
            def pending():
                return next((j for j in self.jobs.values() if j["state"] == "queued"), None)
            self.lock.wait_for(lambda: self.closed or pending(), timeout=12)
            job = pending()
            self.seen = time.monotonic()
            return {"file": job.copy() if job and not self.closed else None}

    def ack(self, fields):
        key = fields.get("id")
        if not isinstance(key, str) or type(fields.get("ok")) is not bool:
            raise Problem("Invalid acknowledgment.")
        with self.lock:
            job = self.jobs.get(key)
            if not job:
                raise Problem("Unknown transfer.", 404)
            if job["state"] == "queued":
                if fields["ok"]:
                    job["name"] = filename(fields["name"]) if "name" in fields else job["name"]
                    job["state"] = "saved"
                else:
                    job["state"] = "failed"
                    job["error"] = str(fields.get("error") or "Linux could not save the file.")[:240]
                self.reserved -= job["size"]
                (self.directory / key).unlink(missing_ok=True)
            self.seen = time.monotonic()
            return {"ok": True}

    def status(self):
        with self.lock:
            return dict(enabled=True, picker=sys.platform == "darwin", folder=self.folder,
                        online=time.monotonic()-self.seen < 35,
                        jobs=[{k: v for k, v in j.items() if k != "sha256"}
                              for j in reversed(self.jobs.values())])

    @contextmanager
    def download(self, key):
        with self.lock:
            job = self.jobs.get(key)
            if job is not None and job["state"] == "queued":
                stream = (self.directory / key).open("rb")
            else:
                stream = None
        if stream is not None:
            with stream:
                yield stream, job["name"], job["size"], None, job["sha256"]
        else:
            with self.selected(key) as match:
                yield (*match, None)


def respond(handler, obj, status=200):
    body = json.dumps(obj, ensure_ascii=False).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Cross-Origin-Resource-Policy", "same-origin")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(body)


def length(handler):
    values = handler.headers.get_all("Content-Length", [])
    if ("Transfer-Encoding" in handler.headers or len(values) != 1
            or not re.fullmatch("[0-9]{1,12}", values[0])):
        raise Problem("A single file length is required.", 411)
    return int(values[0])


def fields(handler):
    size = length(handler)
    if size > 4096 or handler.headers.get_content_type() != "application/json":
        raise Problem("A small JSON object is required.")
    payload = handler.rfile.read(size)
    if len(payload) != size:
        raise Problem("Incomplete request.")
    data = json.loads(payload)
    if not isinstance(data, dict):
        raise Problem("Expected a JSON object.")
    return data


def stream(handler, files, key):
    with files.download(key) as (src, name, size, generation, digest):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Length", str(size))
        handler.send_header("X-AIOS-Name", quote(name, safe=""))
        if digest:
            handler.send_header("X-AIOS-SHA256", digest)
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Connection", "close")
        handler.end_headers()
        try:
            left = size
            while left and not files.closed:
                if generation is not None and files.generation != generation:
                    break
                chunk = src.read(min(CHUNK, left))
                if not chunk:
                    break
                handler.wfile.write(chunk)
                left -= len(chunk)
        except OSError:
            # Headers have already been sent. A short response fails the guest's length check.
            return


def route(handler):
    headers = handler.headers
    host = headers.get("Host")
    port = handler.server.server_port
    if (headers.get_all("Host") != [host]
            or host not in (f"127.0.0.1:{port}", f"localhost:{port}")):
        raise Problem("Invalid desktop address.", 403)
    files = getattr(handler.server, "transfers", None)
    url = urlsplit(handler.path)
    action = url.path.removeprefix("/transfer/")
    browser = (handler.command == "POST" and headers.get_all("Origin") == ["http://" + host]
               and headers.get_all("X-AIOS-Viewer") == ["1"] and "X-AIOS-Files" not in headers)
    token = headers.get("X-AIOS-Files", "")
    guest = (files is not None and "Origin" not in headers and "X-AIOS-Viewer" not in headers
             and headers.get_all("X-AIOS-Files") == [token] and token.isascii()
             and secrets.compare_digest(token, files.token))
    if not (browser or guest):
        raise Problem("Open the transfer panel in your local desktop viewer.", 403)
    if files is None:
        if action == "status" and browser:
            return {"enabled": False, "jobs": [], "online": False, "folder": None}
        raise Problem("File transfers are disabled in this session.", 403)
    if guest:
        if handler.command == "GET":
            if action == "inbox":
                return files.inbox()
            if action == "search":
                query = parse_qs(url.query, max_num_fields=1).get("q", [""])[0]
                return files.search(query)
            if re.fullmatch(r"data/[a-f0-9]{32}", action):
                return stream(handler, files, action[5:])
        elif handler.command == "POST" and action == "ack":
            return files.ack(fields(handler))
        raise Problem("Unavailable from the guest.", 403)
    if action == "drop":
        names = headers.get_all("X-AIOS-Name", [])
        if len(names) != 1 or not names[0].isascii():
            raise Problem("A filename is required.")
        return files.stage(handler.rfile, unquote(names[0], errors="strict"), length(handler))
    if action not in ("status", "choose", "revoke", "find", "copy"):
        raise Problem("Unknown transfer action.", 404)
    body = fields(handler)
    if action == "status":
        return files.status()
    if action == "choose":
        return files.choose()
    if action == "revoke":
        return files.share(None)
    if action == "find":
        return files.search(body.get("q"))
    if action == "copy":
        with files.selected(body.get("id")) as match:
            return files.stage(*match)
    raise Problem("Unknown transfer action.", 404)


def handle(handler):
    handler.close_connection = True
    handler.connection.settimeout(90)
    try:
        result = route(handler)
        if result is not None:
            respond(handler, result)
    except Problem as error:
        respond(handler, {"error": str(error)}, error.status)
    except (UnicodeError, ValueError, RecursionError):
        respond(handler, {"error": "Invalid transfer data."}, 400)
    except (BrokenPipeError, ConnectionResetError):
        pass
    except (OSError, subprocess.SubprocessError):
        respond(handler, {"error": "Cannot access that file or folder. Check permissions and try again."}, 409)
