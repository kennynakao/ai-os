"""Local literal search over one read-only snapshot of the saved workspace.

The workspace consists of short turns and bounded text files. Stream newest
rows first, keeping only enough excerpts to fill each rank. No second copy
or token index survives a query, even on SQLite builds without FTS5.
"""

import re

# Same line boundaries as str.splitlines() and the source viewer.
LINE_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
LIMIT = 12
WIDTH = 180


def source_offset(text, folded, start):
    """Map a casefolded match back to its original character position."""
    if len(folded) == len(text):
        return start
    offset = 0
    for index, char in enumerate(text):
        offset += len(char.casefold())
        if offset > start:
            return index
    return len(text)


def _match(text, phrase, terms):
    folded = text.casefold()
    start = folded.find(phrase)
    rank = 2
    if start < 0:
        if len(terms) == 1 and terms[0] == phrase:
            return None
        first, last = len(folded), 0
        for term in terms:
            pos = folded.find(term)
            if pos < 0:
                return None
            first, last = min(first, pos), max(last, pos + len(term))
        start, rank = first, int(last - first <= WIDTH - 48)
    return rank, source_offset(text, folded, start)


def _snippet(text, start, length):
    # Keep a long hit visible even in a file with no line breaks.
    lead = min(44, max(0, WIDTH - length - 2))
    left = max(0, start - lead)
    right = left + WIDTH - 2
    fragment = " ".join(text[left:right].split())
    return ("…" if left else "") + fragment + ("…" if right < len(text) else "")


def _candidates(rows, fields, phrase, terms):
    buckets = [[], [], []]
    for row in rows:
        best = None
        for field in fields:
            hit = _match(row[field] or "", phrase, terms)
            if hit and (not best or hit[0] > best[0]):
                best = (*hit, field)
                if hit[0] == 2:
                    break
        if not best:
            continue
        rank, start, field = best
        if len(buckets[rank]) == LIMIT:
            continue
        text = row[field]
        result = dict(kind=row["kind"], id=row["id"], job=row["job"], field=field,
                      snippet=_snippet(text, start, len(phrase)))
        if rank < 2:
            # The line points to the first term, not necessarily the entire query.
            result["partial"] = True
        if field == "file":
            result["title"] = row["name"]
            result["line"] = 1 + sum(1 for _ in LINE_BREAK.finditer(text, 0, start))
        buckets[rank].append((rank, row["created"], result))
        if len(buckets[2]) == LIMIT:
            break
    return buckets[2] + buckets[1] + buckets[0]


def find_matches(db, query):
    if not isinstance(query, str) or len(query) > 160 or "\x00" in query:
        raise ValueError("Search with up to 160 characters of plain text.")
    query = query.strip()
    if len(query) < 2:
        return []
    phrase = query.casefold()
    terms = sorted(set(phrase.split()), key=len, reverse=True)
    files = _candidates(db.execute("""
        SELECT 'file' AS kind, id, '' AS job, name, content AS file, created
        FROM files ORDER BY rowid DESC
    """), ("file",), phrase, terms)
    chats = _candidates(db.execute("""
        SELECT 'chat' AS kind, chat AS id, id AS job, question, answer, created
        FROM jobs WHERE kind='chat' ORDER BY rowid DESC
    """), ("question", "answer"), phrase, terms)
    # Reserve half the palette for each source when possible. An empty or
    # short category frees the remaining slots for the other.
    half = LIMIT // 2
    # Keep insertion order within each source and rank, even when the guest
    # clock moves backwards. Only compare timestamps across the two lists.
    file_count = max(half, LIMIT - len(chats))
    chat_count = max(half, LIMIT - len(files))
    files, chats = files[:file_count], chats[:chat_count]
    chosen = []
    while files and chats:
        newer = files if files[0][:2] >= chats[0][:2] else chats
        chosen.append(newer.pop(0))
    chosen.extend(files or chats)
    matches = []
    for _, _, result in chosen:
        if result["kind"] == "chat":
            result["title"] = db.execute("""
                SELECT coalesce(nullif(p.title, ''), substr(j.question,1,100))
                FROM jobs j LEFT JOIN chat_prefs p ON p.chat=j.chat
                WHERE j.chat=? AND j.kind='chat' ORDER BY j.rowid LIMIT 1
            """, (result["id"],)).fetchone()[0]
        matches.append(result)
    return matches
