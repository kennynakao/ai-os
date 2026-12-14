"""Private, on-device workspace. The activity log never duplicates file contents."""

import contextlib
import json
import sqlite3
import time
import uuid
from pathlib import Path


def uid():
    return uuid.uuid4().hex


class Store:
    def __init__(self, home):
        self.home = Path(home)
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = self.home / "workspace.sqlite3"
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS files(
                  id TEXT PRIMARY KEY, name TEXT, size INTEGER, content TEXT, created REAL);
                CREATE TABLE IF NOT EXISTS prefs(key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS jobs(
                  id TEXT PRIMARY KEY, chat TEXT, question TEXT, answer TEXT, model TEXT,
                  status TEXT, reason TEXT, created REAL, updated REAL, kind TEXT);
                CREATE TABLE IF NOT EXISTS events(
                  id INTEGER PRIMARY KEY, job TEXT REFERENCES jobs(id) ON DELETE CASCADE,
                  action TEXT, label TEXT, asset TEXT, created REAL);
                CREATE INDEX IF NOT EXISTS event_job ON events(job);
                CREATE INDEX IF NOT EXISTS event_file ON events(asset);
                CREATE INDEX IF NOT EXISTS by_chat ON jobs(chat,created);
                UPDATE jobs SET status='interrupted' WHERE status IN ('running','approval','queued','stopping');
            """)

    @contextlib.contextmanager
    def connect(self):
        con = sqlite3.connect(str(self.db), timeout=6)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA secure_delete=ON")
        try:
            with con:
                yield con
        finally:
            con.close()

    def prefs(self):
        with self.connect() as db:
            return {
                "stream": True,
                "cloud": "off",
                **{r["key"]: json.loads(r["value"]) for r in db.execute("SELECT * FROM prefs")},
            }

    def set_prefs(self, stream, cloud):
        if type(stream) is not bool or cloud not in ("off", "ask"):
            raise ValueError("Invalid preferences.")
        with self.connect() as db:
            db.executemany(
                "REPLACE INTO prefs VALUES (?,?)",
                [("stream", json.dumps(stream)), ("cloud", json.dumps(cloud))],
            )

    def upload(self, name, content):
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 128
            or any(ord(k) < 32 or k in "/\\" for k in name)
        ):
            raise ValueError("Use a simple file name.")
        if not isinstance(content, str) or "\0" in content:
            raise ValueError("Only plain text files are supported.")
        size = len(content.encode())
        if size > 250000 or not content.strip():
            raise ValueError("Choose a non-empty UTF-8 file of at most 250 KB.")
        fid = uid()
        with self.connect() as db:
            db.execute(
                "INSERT INTO files VALUES(?,?,?,?,?)", (fid, name, size, content, time.time())
            )
        return fid

    def file(self, fid):
        with self.connect() as db:
            result = db.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
            if not result:
                raise ValueError("File no longer available.")
            return dict(result)

    def new_job(self, chat, question, model, kind="chat"):
        now, job = time.time(), uid()
        with self.connect() as db:
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?,?)",
                (job, chat, question, "", model, "queued", "", now, now, kind),
            )
        return job

    def event(self, job, action, label, file=None):
        with self.connect() as db:
            db.execute(
                "INSERT INTO events(job,action,label,asset,created) VALUES (?,?,?,?,?)",
                (job, action, label, file, time.time()),
            )

    def update(self, job, status, **changes):
        changes.update(status=status, updated=time.time())
        assert not set(changes) - {"answer", "reason", "status", "updated", "model"}
        fields = ",".join(k + "=?" for k in changes)
        with self.connect() as db:
            db.execute("UPDATE jobs SET " + fields + " WHERE id=?", (*changes.values(), job))

    def history(self, chat):
        with self.connect() as db:
            pairs = db.execute(
                """SELECT question, answer FROM jobs WHERE chat=?
              AND kind='chat' AND status='done' ORDER BY created DESC LIMIT 4""",
                (chat,),
            ).fetchall()
            # An older attachment is never silently reopened for a follow-up.
            return [
                {"role": role, "content": row[key][:1200]}
                for row in reversed(pairs)
                for key, role in [("question", "user"), ("answer", "assistant")]
            ]

    def state(self):
        with self.connect() as db:
            files = [
                dict(row)
                for row in db.execute("""SELECT id,name,size,created FROM files
                       ORDER BY created DESC""")
            ]
            jobs = [
                dict(row)
                for row in db.execute("""SELECT id,chat,model,status,kind,reason,created,
               updated,substr(question,1,100) AS title FROM jobs ORDER BY created DESC LIMIT 200""")
            ]
            events = [
                dict(row)
                for row in db.execute("""SELECT * FROM events
                WHERE job IN (SELECT id FROM jobs ORDER BY created DESC LIMIT 200) ORDER BY id""")
            ]
        return dict(
            files=files,
            jobs=jobs,
            events=events,
            prefs=self.prefs(),
            db_size=self.db.stat().st_size,
        )

    def messages(self, chat):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute("SELECT * FROM jobs WHERE chat=? ORDER BY created", (chat,))
            ]

    def file_events(self, fid):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute(
                    """SELECT events.*, jobs.model, jobs.status,
                jobs.chat, substr(jobs.question,1,100) AS title FROM events JOIN jobs ON events.job=jobs.id
                WHERE asset=? ORDER BY events.id DESC""",
                    (fid,),
                )
            ]

    def delete(self, key, value):
        with self.connect() as db:
            if key == "file":
                db.execute("DELETE FROM files WHERE id=?", (value,))
            elif key == "chat":
                db.execute("DELETE FROM jobs WHERE chat=?", (value,))
            else:
                raise ValueError("Unknown record.")
