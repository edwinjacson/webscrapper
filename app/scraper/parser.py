"""BeautifulSoup-based extraction of a page into heading-delimited sections."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Tag

try:  # lxml is faster and more lenient; fall back to the stdlib parser.
    import lxml  # noqa: F401

    HTML_PARSER = "lxml"
except ImportError:  # pragma: no cover
    HTML_PARSER = "html.parser"

HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")
BLOCK_TAGS = ("p", "li", "pre", "blockquote", "dt", "dd", "figcaption", "tr", "caption")
NOISE_TAGS = ("script", "style", "noscript", "template", "svg", "iframe", "form", "nav", "aside", "footer", "button")
NOISE_ROLES = ("navigation", "banner", "contentinfo", "search", "complementary")

_WS_RE = re.compile(r"\s+")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


@dataclass
class ParsedSection:
    heading: str
    level: int
    heading_path: list[str]
    anchor: str
    blocks: list[str] = field(default_factory=list)

    @property
    def content(self) -> str:
        return "\n\n".join(self.blocks)


@dataclass
class ParsedPage:
    title: str
    description: str
    sections: list[ParsedSection]


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def slugify(text: str) -> str:
    return _SLUG_RE.sub("-", text.lower()).strip("-") or "section"


def _remove_noise(root: Tag, extra_selectors: tuple[str, ...]) -> None:
    for tag in root.find_all(NOISE_TAGS):
        tag.decompose()
    for tag in root.find_all(attrs={"role": True}):
        if not tag.decomposed and tag.get("role") in NOISE_ROLES:
            tag.decompose()
    for tag in root.find_all(attrs={"aria-hidden": "true"}):
        if not tag.decomposed:
            tag.decompose()
    for selector in extra_selectors:
        for tag in root.select(selector):
            if not tag.decomposed:
                tag.decompose()


def _has_block_ancestor(el: Tag, root: Tag) -> bool:
    parent = el.parent
    while parent is not None and parent is not root:
        if parent.name in BLOCK_TAGS:
            return True
        parent = parent.parent
    return False


def _block_text(el: Tag) -> str:
    if el.name == "pre":
        return el.get_text().strip("\n")
    if el.name == "tr":
        cells = [_clean(c.get_text(" ")) for c in el.find_all(("td", "th"))]
        return " | ".join(c for c in cells if c)
    text = _clean(el.get_text(" "))
    if text and el.name == "li":
        return f"• {text}"
    if text and el.name == "blockquote":
        return f"“{text}”"
    return text


def _find_root(soup: BeautifulSoup, selector: str | None) -> Tag:
    if selector:
        root = soup.select_one(selector)
        if root is not None:
            return root
    return soup.find("main") or soup.find("article") or soup.body or soup


def parse_html(
    html: bytes | str,
    *,
    content_selector: str | None = None,
    exclude_selectors: tuple[str, ...] = (),
    min_section_chars: int = 20,
    fallback_title: str = "Untitled",
) -> ParsedPage:
    soup = BeautifulSoup(html, HTML_PARSER)

    title = ""
    if soup.title and soup.title.string:
        title = _clean(soup.title.string)
    meta = soup.find("meta", attrs={"name": "description"})
    description = _clean(meta.get("content", "")) if isinstance(meta, Tag) else ""

    root = _find_root(soup, content_selector)
    _remove_noise(root, exclude_selectors)

    if not title:
        h1 = root.find("h1")
        title = _clean(h1.get_text(" ")) if h1 else fallback_title

    sections: list[ParsedSection] = []
    stack: list[tuple[int, str]] = []
    used_anchors: set[str] = set()

    def unique_anchor(base: str) -> str:
        anchor, n = base, 2
        while anchor in used_anchors:
            anchor, n = f"{base}-{n}", n + 1
        used_anchors.add(anchor)
        return anchor

    current = ParsedSection(heading=title, level=0, heading_path=[title], anchor=unique_anchor("top"))

    for el in root.find_all((*HEADING_TAGS, *BLOCK_TAGS)):
        if el.name in HEADING_TAGS:
            heading = _clean(el.get_text(" "))
            if not heading:
                continue
            sections.append(current)
            level = int(el.name[1])
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading))
            anchor = unique_anchor(el.get("id") or slugify(heading))
            current = ParsedSection(
                heading=heading, level=level, heading_path=[h for _, h in stack], anchor=anchor
            )
        elif not _has_block_ancestor(el, root):
            text = _block_text(el)
            if text:
                current.blocks.append(text)
    sections.append(current)

    sections = [s for s in sections if len(s.content) >= min_section_chars]

    # Pages without semantic blocks (e.g. plain <div> text): keep the raw text.
    if not sections:
        text = _clean(root.get_text(" "))
        if text:
            sections = [ParsedSection(heading=title, level=0, heading_path=[title], anchor="top", blocks=[text])]

    return ParsedPage(title=title, description=description, sections=sections)
