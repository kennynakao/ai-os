"""One opt-in context note per workspace, isolated from sync, prefs and search."""

import sqlite3

LIMIT = 1200


class Memory:
    def __init__(self, store):
        self.store = store
        with store.connect() as db:
            db.executescript("""
                INSERT OR IGNORE INTO workspace_context VALUES(1, '', 0, 0);
            """)

    @staticmethod
    def _read(db):
        row = db.execute("SELECT * FROM workspace_context WHERE id=1").fetchone()
        return dict(text=row["note"], enabled=bool(row["enabled"]),
                    version=row["version"], limit=LIMIT)

    def background(self):
        """Called only by the local model path. A paused note stays out of prompts."""
        with self.store.connect() as db:
            row = db.execute("SELECT note FROM workspace_context WHERE id=1 AND enabled=1").fetchone()
            return row["note"] if row else ""

    def change(self, action, body):
        if action == "get":
            with self.store.connect() as db:
                return self._read(db)
        if action != "save":
            raise ValueError("Unknown context action.")
        text, enabled, version = body.get("text"), body.get("enabled"), body.get("version")
        if type(version) is not int or not 0 <= version < 2**63 or type(enabled) is not bool:
            raise ValueError("Reopen Context and try again.")
        if not isinstance(text, str) or len(text) > LIMIT or "\0" in text:
            raise ValueError(f"Use plain text up to {LIMIT} characters.")
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Enter valid Unicode text.") from None
        text = text.strip()
        if enabled and not text:
            raise ValueError("Add a note before turning on local context.")

        try:
            with self.store.connect() as db:
                # The read and the write share one locked vault transaction.
                current = self._read(db)
                if current["text"] == text and current["enabled"] == enabled:
                    # Already saved, e.g. a retry after a lost acknowledgement.
                    # Nothing changes, so no newer revision can be overwritten,
                    # and other open editors are not forced into a false conflict.
                    return current
                # Retain the version after erasure. An older device must not be
                # able to restore the previous note by saving a stale editor.
                updated = db.execute(
                    """UPDATE workspace_context SET note=?, enabled=?, version=version+1
                       WHERE id=1 AND version=?""", (text, enabled, version)
                )
                if not updated.rowcount:
                    raise ValueError("This note changed elsewhere. Your edits are still in the "
                                     "editor. Choose Check saved version to compare them.")
                return self._read(db)
        except (OSError, sqlite3.Error):
            # The vault publishes a snapshot only after a complete transaction.
            raise ValueError("Could not save the note on this device. The saved note was left "
                             "unchanged. Check free space and try again.") from None
