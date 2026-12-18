"""Private, on-device workspace. The activity log never duplicates file contents."""

import contextlib
import hashlib
import hmac
import json
import re
import threading
import time
import unicodedata
import uuid
from pathlib import Path

from . import vault
from .search import find_matches


SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
  id TEXT PRIMARY KEY, name TEXT, size INTEGER, content TEXT, created REAL);
CREATE TABLE IF NOT EXISTS prefs(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS chat_prefs(
  chat TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
  pinned INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, chat TEXT, question TEXT, answer TEXT, model TEXT,
  status TEXT, reason TEXT, created REAL, updated REAL, kind TEXT);
CREATE TABLE IF NOT EXISTS submissions(
  request_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
  job TEXT UNIQUE NOT NULL REFERENCES jobs(id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, job TEXT REFERENCES jobs(id) ON DELETE CASCADE,
  action TEXT, label TEXT, asset TEXT, created REAL);
CREATE TABLE IF NOT EXISTS local_runs(
  job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  prompt INTEGER, tokens INTEGER, tps REAL, load_s REAL, ttft_s REAL);
CREATE INDEX IF NOT EXISTS event_job ON events(job);
CREATE INDEX IF NOT EXISTS event_file ON events(asset);
CREATE INDEX IF NOT EXISTS recent_jobs ON jobs(created);
CREATE INDEX IF NOT EXISTS by_chat ON jobs(chat,created);
CREATE INDEX IF NOT EXISTS chat_updates ON jobs(chat,updated) WHERE kind='chat';
CREATE TABLE IF NOT EXISTS workspace_context(
    id INTEGER PRIMARY KEY CHECK(id=1),
    note TEXT NOT NULL,
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS installed_skills(
    id TEXT PRIMARY KEY, name TEXT NOT NULL, source TEXT NOT NULL, content TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY, rule TEXT);
CREATE TABLE IF NOT EXISTS workflow_runs(
    id TEXT PRIMARY KEY, workflow_id TEXT, name TEXT, status TEXT,
    step INTEGER, created REAL, source TEXT, message TEXT, file_id TEXT);
CREATE TABLE IF NOT EXISTS upload_receipts(
    request_id TEXT PRIMARY KEY, digest TEXT NOT NULL, ids TEXT NOT NULL,
    created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS upload_receipt_age ON upload_receipts(created);
"""

# Keep one week of receipts. An older retry must only look up its receipt,
# never create a file when the receipt is missing.
RECEIPT_TTL = 7 * 24 * 3600
UPLOAD_KINDS = ("upload", "upload-many")


def uid():
    return uuid.uuid4().hex


def validate_upload(name, content):
    """Apply the same bounds to desktop handoffs and browser uploads."""
    if (
        not isinstance(name, str)
        or len(name) > 128 or name.strip() in ("", ".", "..")
        or any(k in "/\\" or unicodedata.category(k) in ("Cs", "Cc", "Zl", "Zp")
               or unicodedata.bidirectional(k) in ("RLO", "LRO", "RLE", "LRE", "PDF", "RLI", "LRI", "FSI", "PDI")
               for k in name)
    ):
        raise ValueError("Use a simple file name.")
    if not isinstance(content, str) or "\0" in content:
        raise ValueError("Only plain text files are supported.")
    size = len(content.encode())
    if size > 250000 or not content.strip():
        raise ValueError("Choose a non-empty UTF-8 file of at most 250 KB.")
    return size


class Store:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = self.home / "workspace.sqlite3"
        # Opaque per-process cursor. A new server invalidates all old views.
        self.revision = uid()
        # Set when a committed snapshot could not be confirmed durable.
        self.warning = ""
        self._batch = threading.local()
        self._retired = threading.Event()
        # Callables (kind, key) that may raise ValueError to refuse a deletion,
        # e.g. while a paused workflow run will still read the file.
        self.delete_guards = []
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='interrupted' WHERE status IN ('running','approval','queued','stopping')")

    def retire(self):
        """Fence off this service's store before releasing the workspace lease.

        A worker can outlive the shutdown deadline. Its late callbacks must
        never update a new service's recovered activity or settings.
        """
        self._retired.set()

    def _check_session(self):
        if self._retired.is_set():
            raise vault.VaultError("This workspace session has ended.")

    def _report(self, message):
        self.warning = message or ""

    @contextlib.contextmanager
    def connect(self):
        """One vault transaction: a single sealed snapshot write, all or nothing.

        A nested call on the same thread joins the outer transaction, so a group
        of store calls costs one write. Any exception that leaves a nested call
        aborts the whole batch, even if the caller catches it. Do not start an
        explicit BEGIN inside a batch, and never wait on another thread's store
        access while holding one.
        """
        self._check_session()
        outer = getattr(self._batch, "db", None)
        if outer is not None:
            try:
                yield outer
            except BaseException:
                self._batch.failed = True
                raise
            return
        with vault.transaction(self.db, SCHEMA, report=self._report) as con:
            # Retirement may have happened while waiting for the vault lock.
            self._check_session()
            changes = con.total_changes
            self._batch.db, self._batch.failed = con, False
            try:
                yield con
            finally:
                self._batch.db = None
            if self._batch.failed:
                raise vault.VaultError("A grouped change failed. Nothing from it was saved.")
            # Raising inside the transaction discards the in-memory changes.
            # A publication already past this check still holds the file lock
            # until it finishes, before the successor can open its snapshot.
            self._check_session()
            changed = con.total_changes != changes
        if changed:
            self.revision = uid()

    batch = connect

    @staticmethod
    def _prefs(db):
        return {
            "stream": True,
            "cloud": "off",
            **{r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM prefs")},
        }

    def prefs(self):
        with self.connect() as db:
            return self._prefs(db)

    def set_prefs(self, stream, cloud, compute=None):
        if type(stream) is not bool or cloud not in ("off", "ask"):
            raise ValueError("Invalid preferences.")
        changes = {"stream": stream, "cloud": cloud}
        if compute is not None:
            if compute not in ("auto", "eco", "experts"):
                raise ValueError("Choose a valid local inference preference.")
            changes["compute"] = compute
        with self.connect() as db:
            db.executemany("REPLACE INTO prefs VALUES (?,?)",
                           [(k, json.dumps(v)) for k, v in changes.items()])

    def upload(self, name, content):
        return self.upload_many([{"name": name, "content": content}])[0]

    @staticmethod
    def _upload_rows(items):
        """Validate a whole selection. Return new file rows, nothing saved yet."""
        if not isinstance(items, list) or not 1 <= len(items) <= 4:
            raise ValueError("Choose one to four text files.")
        rows = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Expected a file name and text.")
            name, content = item.get("name"), item.get("content")
            size = validate_upload(name, content)
            rows.append((uid(), name, size, content, time.time()))
        return rows

    def upload_many(self, items):
        """Validate a whole selection before publishing any saved copies."""
        return self.receipted_upload("upload-many", items)[0]

    @staticmethod
    def upload_digest(kind, request_id, rows):
        """Ordered binding of endpoint, request ID, names and contents.

        Only this one-way digest is kept in a receipt, never names or text.
        The request ID is a per-request salt, so equal uploads under different
        IDs do not produce comparable receipts.
        """
        h = hashlib.sha256()
        h.update(json.dumps(["aios-upload-receipt-v1", kind, request_id, len(rows)]).encode())
        for row in rows:
            for part in (row[1], row[3]):
                data = part.encode()
                # Length-prefix each field so boundaries cannot shift between them.
                h.update(len(data).to_bytes(8, "big"))
                h.update(data)
        return h.hexdigest()

    def receipted_upload(self, kind, items, request_id=None, *, replay_only=False):
        """Import files, optionally bound to a retry receipt.

        Return (ids, replayed). With a request_id, an exact retry returns the
        original ids without writing anything. A different selection or endpoint
        under the same ID is refused, as is a retry whose earlier files have
        since been deleted: deleted files are never recreated.
        """
        if type(replay_only) is not bool or (replay_only and request_id is None):
            raise ValueError("Invalid upload retry.")
        if kind not in UPLOAD_KINDS:
            raise ValueError("Unknown request.")
        rows = self._upload_rows(items)
        if request_id is None:
            with self.connect() as db:
                db.executemany("INSERT INTO files VALUES(?,?,?,?,?)", rows)
            return [row[0] for row in rows], False
        if not isinstance(request_id, str) or not re.fullmatch("[0-9a-f]{32}", request_id):
            raise ValueError("Invalid identifier.")
        digest = self.upload_digest(kind, request_id, rows)
        # One vault transaction holds the workspace lock from lookup to publication,
        # so concurrent retries in this or another process see each other's receipt.
        with self.connect() as db:
            saved = db.execute(
                "SELECT digest, ids FROM upload_receipts WHERE request_id=?", (request_id,)
            ).fetchone()
            if saved is not None:
                if not hmac.compare_digest(saved["digest"], digest):
                    raise ValueError("This request ID belongs to a different upload.")
                ids = json.loads(saved["ids"])
                marks = ",".join("?" for _ in ids)
                found = {r[0] for r in db.execute(
                    f"SELECT id FROM files WHERE id IN ({marks})", ids)}
                if found != set(ids):
                    raise ValueError(
                        "A file from this upload was deleted. Upload it again as a new request."
                    )
                return ids, True
            if replay_only:
                raise ValueError("No upload receipt found. Check Data map before saving a new copy.")
            now = time.time()
            db.execute("DELETE FROM upload_receipts WHERE created < ?", (now - RECEIPT_TTL,))
            db.executemany("INSERT INTO files VALUES(?,?,?,?,?)", rows)
            ids = [row[0] for row in rows]
            db.execute("INSERT INTO upload_receipts VALUES(?,?,?,?)",
                       (request_id, digest, json.dumps(ids), now))
        return ids, False

    def search(self, query):
        with self.connect() as db:
            self._read_begin(db)
            return {"matches": find_matches(db, query)}

    def file(self, fid):
        with self.connect() as db:
            result = db.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
            if not result:
                raise ValueError("File no longer available.")
            return dict(result)

    def receipt(self, request_id):
        with self.connect() as db:
            row = db.execute(
                "SELECT j.id, j.chat FROM submissions s JOIN jobs j ON s.job=j.id WHERE s.request_id=?",
                (request_id,),
            ).fetchone()
            return dict(row) if row else None

    def submission(self, request_id, digest):
        """A lost acknowledgement must not enqueue a second local or paid call."""
        with self.connect() as db:
            saved = db.execute(
                """SELECT s.digest, j.id, j.chat FROM submissions s
                   JOIN jobs j ON s.job=j.id WHERE s.request_id=?""", (request_id,)
            ).fetchone()
            if saved is None:
                return None
            if saved["digest"] != digest:
                raise ValueError("This request ID belongs to a different message.")
            return {"id": saved["id"], "chat": saved["chat"]}

    def new_job(self, chat, question, model, kind="chat", *, receipt=None):
        now, job = time.time(), uid()
        with self.connect() as db:
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                (job, chat, question, "", model, "queued", "", now, now, kind),
            )
            if receipt:
                db.execute("INSERT INTO submissions VALUES(?,?,?)", (*receipt, job))
        return job

    def event(self, job, action, label, file=None, created=None):
        with self.connect() as db:
            db.execute(
                "INSERT INTO events(job,action,label,asset,created) VALUES (?,?,?,?,?)",
                (job, action, label, file, time.time() if created is None else created),
            )

    def record_outcome(self, job, events=(), status=None, *, usage=None, **changes):
        """Commit buffered (action, label, asset, created) events and an optional
        status change in one transaction. Return False if the job was deleted."""
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM jobs WHERE id=?", (job,)).fetchone():
                return False
            db.executemany(
                "INSERT INTO events(job,action,label,asset,created) VALUES (?,?,?,?,?)",
                [(job, *event) for event in events],
            )
            if status is not None:
                self.update(job, status, usage=usage, **changes)
        return True

    def update(self, job, status, *, usage=None, **changes):
        changes.update(status=status, updated=time.time())
        assert not set(changes) - {"answer", "reason", "status", "updated", "model"}
        fields = ",".join(k + "=?" for k in changes)
        with self.connect() as db:
            db.execute("UPDATE jobs SET " + fields + " WHERE id=?", (*changes.values(), job))
            if usage is not None:
                # Commit counters and the completed answer in the same transaction.
                assert status == "done"
                db.execute(
                    """INSERT INTO local_runs(job,prompt,tokens,tps,load_s,ttft_s)
                       VALUES(?,?,?,?,?,?)""",
                    (job, usage.get("prompt"), usage.get("tokens"), usage.get("tps"),
                     usage.get("load_s"), usage.get("ttft_s")),
                )

    def record(self, chat, title, model, events, *, kind="workflow"):
        """Store one metadata-only task and its events in one transaction.

        events: iterable of (action, label, asset_id_or_None). Never pass content.
        """
        now, job = time.time(), uid()
        with self.connect() as db:
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                (job, chat, title, "", model, "running", "", now, now, kind),
            )
            db.executemany(
                "INSERT INTO events(job,action,label,asset,created) VALUES (?,?,?,?,?)",
                [(job, action, label, asset, now) for action, label, asset in events],
            )
        return job

    def finish(self, job, status, reason, events=(), usage=None):
        """Record an outcome, its events and, for a completed local call, its counters."""
        now = time.time()
        with self.connect() as db:
            db.executemany(
                "INSERT INTO events(job,action,label,asset,created) VALUES (?,?,?,?,?)",
                [(job, action, label, asset, now) for action, label, asset in events],
            )
            db.execute("UPDATE jobs SET status=?, reason=?, updated=? WHERE id=?",
                       (status, reason, now, job))
            if usage is not None and status == "done":
                db.execute(
                    """INSERT INTO local_runs(job,prompt,tokens,tps,load_s,ttft_s)
                       VALUES(?,?,?,?,?,?)""",
                    (job, usage.get("prompt"), usage.get("tokens"), usage.get("tps"),
                     usage.get("load_s"), usage.get("ttft_s")),
                )

    def local_usage(self):
        """Read only counters and model names, across retained local generations."""
        with self.connect() as db:
            self._read_begin(db)
            total = db.execute("""
                SELECT count(*) AS runs, coalesce(sum(prompt),0) AS prompt,
                       coalesce(sum(tokens),0) AS tokens FROM local_runs
            """).fetchone()
            recent = db.execute("""
                SELECT j.model, j.updated AS finished, r.prompt, r.tokens, r.tps,
                       r.load_s, r.ttft_s FROM local_runs r JOIN jobs j ON j.id=r.job
                ORDER BY r.rowid DESC LIMIT 20
            """)
            return dict(total=dict(total), recent=[dict(row) for row in recent])

    def history(self, chat):
        import re

        # A guest clock can move backwards on resume. Order turns by their
        # insertion sequence, which is preserved in each encrypted snapshot.
        # Status lines added after a capped answer are for the reader, not the model.
        notice = re.compile(r"\s*\[Reached the \d+-token output limit\. Ask me to continue\.\]\s*\Z")

        def clip(text, size):
            # Keep the start and, most importantly for Continue, the end.
            if len(text) <= size:
                return text
            marker = "\n[… {:,} characters omitted …]\n".format(len(text) - size)
            head = size // 3
            tail = size - head - len(marker)
            return text[:head] + marker + text[len(text) - tail:]

        with self.connect() as db:
            pairs = db.execute(
                """SELECT question, answer FROM jobs WHERE chat=?
              AND kind='chat' AND status='done' ORDER BY rowid DESC LIMIT 4""",
                (chat,),
            ).fetchall()
        turns = []
        for row in reversed(pairs):
            answer = notice.sub("", row["answer"] or "")
            if not answer.strip():
                continue  # An empty visible answer is never a completed turn.
            turns.append([row["question"] or "", answer])
        # An older attachment is never silently reopened for a follow-up.
        return [
            {"role": role, "content": clip(text, 4000 if n == len(turns) - 1 and role ==
                                           "assistant" else 1200)}
            for n, pair in enumerate(turns)
            for role, text in zip(("user", "assistant"), pair)
        ]

    def edit_chat(self, chat, changes):
        if not changes or set(changes) - {"title", "pinned"}:
            raise ValueError("Change the chat title or pinned status.")
        title, pinned = changes.get("title"), changes.get("pinned")
        if "title" in changes:
            if (
                not isinstance(title, str)
                or len(title) > 100
                or any(ord(c) < 32 or 127 <= ord(c) < 160 or c in "\u2028\u2029" for c in title)
            ):
                raise ValueError("Use one line of up to 100 characters for the chat title.")
            title = title.strip()
        if "pinned" in changes and type(pinned) is not bool:
            raise ValueError("Pinned must be true or false.")
        with self.connect() as db:
            # Keep the existence check and update atomic with respect to chat deletion.
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM jobs WHERE chat=? AND kind='chat' LIMIT 1", (chat,)
            ).fetchone():
                raise ValueError("Chat no longer available.")
            db.execute("INSERT OR IGNORE INTO chat_prefs(chat) VALUES (?)", (chat,))
            db.execute(
                """UPDATE chat_prefs SET title=coalesce(?,title),
                   pinned=coalesce(?,pinned) WHERE chat=?""",
                (title, pinned, chat),
            )

    @staticmethod
    def _read_begin(db):
        # A batch holds the workspace lock on an in-memory copy, so reads in it are
        # already consistent. A second BEGIN there would fail and abort the batch.
        if not db.in_transaction:
            db.execute("BEGIN")

    def state(self):
        with self.connect() as db:
            self._read_begin(db)
            prefs = self._prefs(db)
            # The activity feed is bounded. History includes every conversation,
            # even when later messages have pushed its first turn out of that feed.
            # The newest turn sets both the position and display timestamp.
            # Using max(updated) would keep a pre-resume clock reading forever.
            saved_skills = [dict(row) for row in db.execute(
                "SELECT id,name,source,length(content) AS chars FROM installed_skills ORDER BY rowid DESC")]
            chats = [
                dict(row, pinned=bool(row["pinned"]))
                for row in db.execute("""
                    WITH threads AS (
                        SELECT chat AS id, max(rowid) AS latest, count(*) AS count
                        FROM jobs WHERE kind='chat' GROUP BY chat
                    )
                    SELECT t.id, coalesce(nullif(p.title, ''), (
                        SELECT substr(question,1,100) FROM jobs
                        WHERE chat=t.id AND kind='chat' ORDER BY rowid LIMIT 1
                    )) AS title, j.updated, coalesce(p.pinned,0) AS pinned, t.count
                    FROM threads t JOIN jobs j ON j.rowid=t.latest
                    LEFT JOIN chat_prefs p ON p.chat=t.id
                    ORDER BY pinned DESC, t.latest DESC
                """)
            ]
            # size is UTF-8 bytes. chars counts code points, as the router's
            # LOCAL_LIMIT does, so the composer can predict Auto routing.
            files = [
                dict(row)
                for row in db.execute("""SELECT id,name,size,length(content) AS chars,
                       created FROM files ORDER BY rowid DESC""")
            ]
            # Keep Stop and progress available for older work even after a
            # burst of new jobs. Cloud approvals have a separate review list.
            visible = """SELECT id FROM (SELECT id FROM jobs ORDER BY rowid DESC LIMIT 200)
                         UNION SELECT id FROM jobs WHERE status IN ('running','queued','stopping')"""
            jobs = [
                dict(row)
                for row in db.execute(f"""SELECT id,chat,model,status,kind,reason,created,
                       updated,substr(question,1,100) AS title FROM jobs
                       WHERE id IN ({visible}) ORDER BY rowid DESC""")
            ]
            events = [
                dict(row)
                for row in db.execute(f"SELECT * FROM events WHERE job IN ({visible}) ORDER BY id")
            ]
        return dict(
            chats=chats,
            saved_skills=saved_skills,
            files=files,
            jobs=jobs,
            events=events,
            prefs=prefs,
            db_size=self.db.stat().st_size,
            storage_warning=self.warning,
        )

    def messages(self, chat):
        with self.connect() as db:
            self._read_begin(db)
            turns = {
                row["id"]: dict(row, events=[])
                for row in db.execute(
                    "SELECT * FROM jobs WHERE chat=? AND kind='chat' ORDER BY rowid",
                    (chat,),
                )
            }
            for event in db.execute(
                """SELECT e.* FROM events e JOIN jobs j ON j.id=e.job
                   WHERE j.chat=? AND j.kind='chat' ORDER BY e.id""",
                (chat,),
            ):
                turns[event["job"]]["events"].append(dict(event))
            return list(turns.values())

    def file_events(self, fid):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT events.*, jobs.kind, jobs.model, jobs.status,
                jobs.chat, substr(jobs.question,1,100) AS title FROM events JOIN jobs ON events.job=jobs.id
                WHERE asset=? ORDER BY events.id DESC""",
                    (fid,),
                )
            ]

    def delete(self, key, value):
        for guard in list(self.delete_guards):
            guard(key, value)
        with self.connect() as db:
            if key == "file":
                db.execute("DELETE FROM files WHERE id=?", (value,))
            elif key == "chat":
                db.execute("DELETE FROM chat_prefs WHERE chat=?", (value,))
                db.execute("DELETE FROM jobs WHERE chat=? AND kind='chat'", (value,))
            else:
                raise ValueError("Unknown record.")
