"""Local-only decisions. No hosted classifier. A cloud suggestion is never a grant."""

import re
from dataclasses import dataclass

CLOUD = ("openai", "anthropic")
LOCAL_LIMIT = 8000  # Conservative soft budget in characters, not an advertised token count.


@dataclass
class Route:
    model: str
    reason: str


def decide(preference, inventory, prefs, size, has_file):
    # providers.inventory lists only chat models. Also drop any annotated
    # non-chat entry so a pinned or Auto route never names one.
    installed = sorted(
        (m for m in inventory["models"] if m.get("chat", True) is not False),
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


def excerpts(question, content, budget, matches_only=False):
    """Rank paragraphs by query term overlap and include the original line numbers.

    Model context keeps unrelated lines as padding. File search passes
    matches_only so a result never presents an unrelated line as a hit.
    """

    def words(s):
        return set(re.findall(r"[^\W_]{2,}", s.lower()))

    query = words(question) - {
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
    parts = [
        (i, line[j : j + 450])
        for i, line in enumerate(content.splitlines(), 1)
        if line.strip()
        for j in range(0, len(line), 450)
        if line[j : j + 450].strip()
    ]
    parts.sort(key=lambda item: -len(words(item[1]) & query))
    if matches_only:
        parts = [item for item in parts if words(item[1]) & query]
        if not parts:
            return "No matching lines."
    lines, used = [], 0
    for n, line in parts:
        entry = "L%d  %s" % (n, line.strip())
        if len(entry) + used + 1 > budget:
            break
        lines.append(entry)
        used += len(entry) + 1
    return "\n".join(lines)
