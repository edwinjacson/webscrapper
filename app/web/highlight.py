"""HTML-safe highlighting helpers for search results."""

from __future__ import annotations

import re

from markupsafe import Markup, escape

from app.storage.db import HIGHLIGHT_END, HIGHLIGHT_START


def snippet_html(snippet: str) -> Markup:
    """Escape an FTS5 snippet and turn its markers into <mark> tags."""
    escaped = str(escape(snippet))
    return Markup(escaped.replace(HIGHLIGHT_START, "<mark>").replace(HIGHLIGHT_END, "</mark>"))


def highlight_html(text: str, terms: list[str]) -> Markup:
    """Escape ``text`` and wrap words starting with any of ``terms`` in <mark>."""
    if not terms:
        return Markup(escape(text))
    pattern = re.compile(r"\b(?:" + "|".join(re.escape(t) for t in terms) + r")\w*", re.IGNORECASE)
    out: list[str] = []
    last = 0
    for match in pattern.finditer(text):
        out.append(str(escape(text[last:match.start()])))
        out.append(f"<mark>{escape(match.group(0))}</mark>")
        last = match.end()
    out.append(str(escape(text[last:])))
    return Markup("".join(out))
