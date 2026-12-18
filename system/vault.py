"""Authenticated snapshots of the small, single-user SQLite workspace.

SQLite runs in memory. The durable commit point is the atomic replacement of
the sealed snapshot. Serializing values separately from the schema also works
on macOS Python 3.9, where sqlite3.Connection.serialize is unavailable.
"""
import hmac
import json
import os
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

from . import pqcrypto as pq

try:
    import fcntl
except ImportError:  # Native Windows. Keep CLI help available before starting the vault.
    fcntl = None

MAGIC = b"AIOS-PQ\x01"
SQLITE = b"SQLite format 3\0"
HEADER = len(MAGIC) + 16 + 1088 + 12
TABLES = ("files", "prefs", "chat_prefs", "jobs", "submissions", "events", "local_runs",
          "workspace_context", "workflows", "workflow_runs", "upload_receipts", "installed_skills")
# Added after release. Left out of a snapshot while empty, so a workspace that
# never stored an upload receipt or a skill still opens in the previous version.
OPTIONAL = ("upload_receipts", "installed_skills")


class VaultError(RuntimeError):
    """Stop without overwriting an unavailable or damaged workspace."""


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


UNSYNCED = ("Saved, but the storage device did not confirm the change. "
            "Check free space and the disk before relying on it.")


def _matches(path, data):
    try:
        with open(path, "rb") as f:
            return hmac.compare_digest(f.read(len(data) + 1), data)
    except OSError:
        return False


def _stage(path, ident):
    # Private to this destination and workspace. The vault lock serializes writers.
    return path.with_name(f".saving-{path.name}-{ident.hex()}")


def _discard_interrupted(path, ident):
    """Only discard a private, unpublished snapshot after restoring its live peer."""
    stage = _stage(path, ident)
    try:
        info = stage.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            return
        fd = os.open(stage, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            if (os.path.samestat(info, os.fstat(fd))
                    and f.read(len(MAGIC) + 16) == MAGIC + ident
                    and os.path.samestat(info, stage.lstat())):
                stage.unlink()
    except OSError:
        # Cleanup cannot block reopening the committed snapshot.
        pass


def _staging_file(path, data, new):
    if not new and data.startswith(MAGIC):
        name = _stage(path, data[len(MAGIC):len(MAGIC)+16])
        try:
            return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), str(name)
        except FileExistsError:
            # Never overwrite an unexpected file, recovery copy, or link.
            pass
    return tempfile.mkstemp(dir=path.parent, prefix=".saving-")


def _write(path, data, *, new=False):
    """Publish data atomically.

    Raise only if nothing was published. Return False if the rename took effect
    but the directory sync failed: the data is committed and is never written
    again as if it had failed, but its durability across power loss is unconfirmed.
    """
    # Only ciphertext goes to the data directory. Key staging stays in the
    # private key directory. A new key may never overwrite an existing key.
    fd, name = _staging_file(path, data, new)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            if new:
                os.link(name, path)
            else:
                os.replace(name, path)
        except OSError:
            # Some file systems report an error for a rename that took effect.
            if not _matches(path, data):
                raise
    finally:
        try:
            os.unlink(name)
        except OSError:
            pass
    try:
        _sync_dir(path.parent)
    except OSError:
        return False
    return True


def _keyfile(path, ident, create):
    directory = Path(os.environ.get("AIOS_KEY_DIR", Path.home() / ".config/ai-os/keys")).expanduser()
    if not directory.is_absolute() or path.parent.resolve() in (directory.resolve(), *directory.resolve().parents):
        raise VaultError("Set AIOS_KEY_DIR to a separate absolute private directory.")
    if create:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise VaultError("Use a private key directory owned by this account with mode 0700.")
        key = directory / (ident.hex() + ".key")
        if create and not _write(key, pq.generate() + os.urandom(32), new=True):
            # No snapshot depends on this key yet. Never seal data with a key
            # that could vanish after a power loss.
            raise VaultError("Could not confirm the new workspace key was saved. Check the disk and retry.")
        fd = os.open(key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            meta = os.fstat(fd)
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid()
                    or meta.st_mode & 0o077 or meta.st_size != 96 or meta.st_nlink != 1):
                raise VaultError("Invalid workspace key. Check permissions and restore the original key.")
            raw = handle.read(97)
            if len(raw) != 96:
                raise VaultError("Incomplete workspace key.")
            return raw
    except OSError as e:
        raise VaultError("Workspace key unavailable. Restore its private directory and matching key.") from e


def _derive(secret, private, header):
    # HKDF-SHA256 extract and one expand block (32 bytes). Independent local
    # secret binds the writer, even if the KEM public key later becomes public.
    prk = hmac.digest(private[64:], secret, "sha256")
    return hmac.digest(prk, b"AIOS workspace snapshot v1\0" + header + b"\x01", "sha256")


def _seal(ident, private, plain):
    capsule, secret = pq.encapsulate(private[:64])
    nonce = os.urandom(12)
    header = MAGIC + ident + capsule + nonce
    return header + pq.encrypt(_derive(secret, private, header), nonce, plain, header)


def _open(private, data):
    header = data[:HEADER]
    secret = pq.decapsulate(private[:64], header[-1100:-12])
    return pq.decrypt(_derive(secret, private, header), header[-12:], data[HEADER:], header)


def _dump(db):
    # No SQL from a saved file is ever executed. Preserve rowids, including
    # order on equal timestamps. Values are typed SQLite primitives.
    actual = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if actual - set(TABLES):
        raise VaultError("Unrecognized workspace tables. Keep the original data and update the app.")
    state = {}
    for table in TABLES:
        if table not in actual:
            continue
        cur = db.execute(f'SELECT rowid,* FROM "{table}" ORDER BY rowid')
        names, rows = [c[0] for c in cur.description[1:]], [tuple(row) for row in cur]
        if table in OPTIONAL and not rows:
            continue
        state[table] = [names, rows]
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _restore(db, data):
    state = json.loads(data)
    if not isinstance(state, dict) or set(state) - set(TABLES):
        raise VaultError("Unsupported workspace version.")
    for table in TABLES:
        if table not in state:
            continue
        names, rows = state[table]
        expected = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]
        if names != expected:
            raise VaultError("Unknown workspace schema. The saved workspace was left unchanged.")
        # INTEGER PRIMARY KEY columns alias rowid. Data supplied by _dump
        # has the same value in both positions.
        marks = ",".join("?" for _ in range(len(names)+1))
        db.executemany(f'INSERT INTO "{table}" (rowid,{",".join(expected)}) VALUES ({marks})', rows)
    db.commit()


@contextmanager
def _legacy(path):
    # Recover committed WAL entries before taking an exclusive lock. An older
    # running app that still holds a reader prevents migration instead of racing it.
    with closing(sqlite3.connect(path, timeout=3)) as old:
        old.execute("PRAGMA trusted_schema=OFF")
        old.execute("PRAGMA temp_store=MEMORY")
        if old.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
            raise VaultError("Stop the older workspace before migrating.")
        old.execute("BEGIN EXCLUSIVE")
        if old.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise VaultError("Legacy database failed its integrity check.")
        found = {r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if old.execute("SELECT 1 FROM sqlite_master WHERE type IN ('view','trigger') LIMIT 1").fetchone():
            raise VaultError("Unsupported legacy schema. The original workspace was kept.")
        if not found.intersection({"jobs", "workspace_context", "files"}):
            raise VaultError("Unrecognized legacy database.")
        yield _dump(old)


@contextmanager
def transaction(path, schema, report=None):
    """Hold the advisory lock through read, mutation and atomic publication.

    Every transaction reads the snapshot afresh, so a retry after any failure
    starts from what is actually on disk. A disk error before the atomic rename
    raises and leaves the previous snapshot. After the rename the change is
    committed and never raises. report(message) receives UNSYNCED if durability
    is unconfirmed and None after a confirmed write.
    """
    def note(durable):
        if report is not None:
            report(None if durable else UNSYNCED)

    if fcntl is None or os.name != "posix":
        raise VaultError("The vault requires POSIX file locks and private keys. "
                         "On Windows run the workspace in WSL2 under the Linux home directory.")
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock, closing(sqlite3.connect(":memory:")) as db:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise VaultError("Expected a regular workspace file.")
        db.row_factory = sqlite3.Row
        db.executescript("PRAGMA trusted_schema=OFF; PRAGMA temp_store=MEMORY;"
                         "PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON;" + schema)
        mark = lock.read(len(MAGIC) + 17)
        old = path.exists()
        prefix = b""
        if old:
            with path.open("rb") as source:
                prefix = source.read(16)
        legacy = prefix == SQLITE
        if not old or legacy:
            if mark:
                raise VaultError("Encrypted workspace is missing or was replaced. Restore the original file.")
            if legacy:
                with _legacy(path) as plain:
                    _restore(db, plain)
                    ident = os.urandom(16)
                    private = _keyfile(path, ident, True)
                    encoded = _dump(db)
                    snapshot = _seal(ident, private, encoded)
                    if not hmac.compare_digest(_open(private, snapshot), encoded):
                        raise VaultError("Workspace migration verification failed.")
                    note(_write(path, snapshot))
                old = True
            else:
                ident = os.urandom(16)
                private = _keyfile(path, ident, True)
        else:
            data = path.read_bytes()
            if len(data) < HEADER+16 or not data.startswith(MAGIC):
                raise VaultError("Damaged or unsupported workspace. No data was replaced.")
            ident = data[len(MAGIC):len(MAGIC)+16]
            if mark and mark != MAGIC + ident:
                raise VaultError("This file belongs to another workspace. Check the matching backup.")
            private = _keyfile(path, ident, False)
            _restore(db, _open(private, data))
            _discard_interrupted(path, ident)
        changes = db.total_changes
        schema_id = db.execute("PRAGMA schema_version").fetchone()[0]
        with db:
            yield db
        if not old or db.total_changes != changes or db.execute("PRAGMA schema_version").fetchone()[0] != schema_id:
            note(_write(path, _seal(ident, private, _dump(db))))
        if not mark:
            # The snapshot is already committed. A failure here only defers the
            # binding mark to the next transaction.
            # Write unbuffered so a failed write cannot be retried on close, and
            # never leave a partial mark that would later look like another workspace.
            try:
                if os.pwrite(fd, MAGIC + ident, 0) != len(MAGIC) + 16:
                    raise OSError("Short write")
                os.fsync(fd)
            except OSError:
                try:
                    os.ftruncate(fd, 0)
                except OSError:
                    pass
                note(False)
