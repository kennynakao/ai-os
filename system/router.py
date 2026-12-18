"""Local-only decisions. No hosted classifier. A cloud suggestion is never a grant."""

import re
from dataclasses import dataclass

from .cli_cloud import COMMANDS
from .search import source_offset

CLOUD = (*COMMANDS, "openai", "anthropic")
LOCAL_LIMIT = 8000  # Conservative soft budget in characters, not an advertised token count.


@dataclass
class Route:
    model: str
    reason: str


def decide(preference, inventory, prefs, size, has_file):
    # providers.inventory lists only chat models. Also drop any annotated
    # non-chat entry so a pinned or Auto route never names one.
    installed = sorted(
        (m for m in inventory["models"] if m.get("chat", True) is not False and m["name"] not in CLOUD),
        key=lambda m: (not m.get("loaded"), m.get("size", 0)),
    )
    allowed = [k for k in inventory["cloud"] if prefs["cloud"] == "ask" and k in CLOUD]
    if preference == "search":
        if not has_file:
            raise ValueError("Attach a text file to search it.")
        return Route("search", "File search reads the selected text on this device.")
    if preference in CLOUD:
        if preference not in allowed:
            raise ValueError("Check cloud permission and provider configuration in Settings.")
        return Route(preference, "You selected a cloud provider. This request needs your approval.")
    if preference != "auto":
        if preference not in [m["name"] for m in installed]:
            raise ValueError("That model is unavailable. Choose another installed model or Auto.")
        return Route(preference, "You selected this installed model.")
    if installed and (size <= LOCAL_LIMIT or not allowed):
        detail = (
            "The input exceeds the local text budget. Use relevant passages."
            if size > LOCAL_LIMIT
            else "An installed model can handle this request locally."
        )
        return Route(installed[0]["name"], detail)
    if allowed:
        return Route(
            allowed[0],
            "The input exceeds the local text budget."
            if installed
            else "No local chat model is available.",
        )
    if has_file:
        return Route("search", "No chat model is available. Searching the attached text locally.")
    return Route(
        "offline",
        "No local model is ready. Download one in Library or attach text for file search.",
    )


def _literal_lines(phrase, content, budget):
    """Find literal hits before chunking, including hits across a chunk boundary."""
    lines, used = [], 0
    for number, raw in enumerate(content.splitlines(), 1):
        text = raw.strip()
        folded = text.casefold()
        start = folded.find(phrase)
        if start < 0:
            continue
        label = f"L{number}  "
        room = budget - used - len(label) - bool(lines)
        # Keep multiple matching lines visible even when the first is long.
        room = min(room, max(450, len(phrase) + 2))
        if len(text) > room and (room < 3 or (lines and room < len(phrase) + 2)):
            break
        if len(text) > room:
            start = source_offset(text, folded, start)
            # Reserve space for the match before adding left context. The
            # folded length bounds the original number of matched characters.
            left = max(0, start - min(80, max(0, room - len(phrase) - 2)))
            right = left + room - bool(left)
            if right < len(text):
                text = text[left:right-1] + "…"
            else:
                text = text[left:]
            if left:
                text = "…" + text
        lines.append(label + text)
        used += len(label) + len(text) + (len(lines) > 1)
        if used >= budget:
            break
    return "\n".join(lines)


def excerpts(question, content, budget, matches_only=False):
    """Rank paragraphs by query term overlap and include the original line numbers.

    Model context keeps unrelated lines as padding. File search passes
    matches_only so a result never presents an unrelated line as a hit.
    """

    if matches_only:
        phrase = question.strip().casefold()
        if phrase:
            literal = _literal_lines(phrase, content, budget)
            if literal:
                return literal

    word = re.compile(r"[^\W_]{2,}")
    query = {m[0].lower() for m in word.finditer(question)} - {
        "the",
        "from",
        "are",
        "this",
        "for",
        "file",
        "what",
        "and",
        "that",
        "with",
    }
    # Split at word boundaries so terms straddling character 450 remain
    # searchable. Long unbroken tokens are still bounded by the chunk size.
    parts = []
    for number, line in enumerate(content.splitlines(), 1):
        start = 0
        for token in word.finditer(line):
            if token.end() > start + 450 and token.start() > start and len(token[0]) <= 450:
                # Emit completed chunks, keeping the full current word together.
                while start < token.start():
                    edge = min(start + 450, token.start())
                    piece = line[start:edge].strip()
                    if piece:
                        parts.append((number, piece))
                    start = edge
        for offset in range(start, len(line), 450):
            piece = line[offset : offset + 450].strip()
            if piece:
                parts.append((number, piece))
    ranked = []
    for number, text in parts:
        matches = [m for m in word.finditer(text) if m[0].lower() in query]
        if matches_only and not matches:
            continue
        ranked.append((len({m[0].lower() for m in matches}), number, text,
                       matches[0].span() if matches else None))
    if matches_only and not ranked:
        return "No matching lines."[:max(0, budget)]
    ranked.sort(key=lambda item: -item[0])
    lines, used = [], 0
    for _, number, text, hit in ranked:
        label = ("Partial match · " if matches_only else "") + f"L{number}  "
        room = budget - used - len(label) - bool(lines)
        if len(text) > room:
            if lines or room < 3:
                break
            # Keep the first ranked hit in view even when the first passage
            # alone is too large. Mark the omitted prefix and/or suffix.
            start = 0
            if hit and hit[1] > room - 1:
                start = min(len(text) - room + 1, hit[0],
                            max(hit[1] - room + 2, (hit[0] + hit[1] - room) // 2))
            text = ("…" if start else "") + text[start:]
            if len(text) > room:
                text = text[:room-1] + "…"
        lines.append(label + text)
        used += len(label) + len(text) + (len(lines) > 1)
    return "\n".join(lines)
