"""SQLite data store with an FTS5 full-text index over scraped sections."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from app.scraper.sources import Source

if TYPE_CHECKING:
    from app.scraper.parser import ParsedPage

SCHEMA_VERSION = 2
PATH_SEPARATOR = " › "
HIGHLIGHT_START = "\x02"
HIGHLIGHT_END = "\x03"

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    id               INTEGER PRIMARY KEY,
    url              TEXT NOT NULL UNIQUE,
    source_name      TEXT NOT NULL,
    title            TEXT NOT NULL,
    description      TEXT NOT NULL DEFAULT '',
    content_hash     TEXT NOT NULL,
    section_count    INTEGER NOT NULL DEFAULT 0,
    first_scraped_at TEXT NOT NULL,
    last_scraped_at  TEXT NOT NULL,
    last_changed_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sections (
    id           INTEGER PRIMARY KEY,
    page_id      INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,
    heading      TEXT NOT NULL,
    heading_path TEXT NOT NULL,
    level        INTEGER NOT NULL,
    anchor       TEXT NOT NULL,
    content      TEXT NOT NULL,
    UNIQUE (page_id, position)
);

CREATE INDEX IF NOT EXISTS idx_sections_page ON sections (page_id, position);

-- rowid of each FTS row equals sections.id
CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5 (
    heading, content, page_title,
    tokenize = 'porter unicode61 remove_diacritics 2'
);

-- Scrape targets, edited from the UI console (seeded once from sources.yaml)
CREATE TABLE IF NOT EXISTS sources (
    id                INTEGER PRIMARY KEY,
    position          INTEGER NOT NULL,
    name              TEXT NOT NULL,
    url               TEXT,
    path              TEXT,
    content_selector  TEXT,
    exclude_selectors TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS crawl_runs (
    id          INTEGER PRIMARY KEY,
    trigger     TEXT NOT NULL,
    status      TEXT NOT NULL,          -- running | finished | failed
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    total       INTEGER NOT NULL DEFAULT 0,
    processed   INTEGER NOT NULL DEFAULT 0,
    created     INTEGER NOT NULL DEFAULT 0,
    updated     INTEGER NOT NULL DEFAULT 0,
    unchanged   INTEGER NOT NULL DEFAULT 0,
    failed      INTEGER NOT NULL DEFAULT 0,
    removed     INTEGER NOT NULL DEFAULT 0,
    errors      TEXT NOT NULL DEFAULT '[]'
);
"""

STALE_RUN_MINUTES = 60

SaveStatus = Literal["created", "updated", "unchanged"]


@dataclass(frozen=True)
class PageRecord:
    id: int
    url: str
    source_name: str
    title: str
    description: str
    section_count: int
    last_scraped_at: str
    last_changed_at: str


@dataclass(frozen=True)
class SectionRecord:
    id: int
    page_id: int
    position: int
    heading: str
    heading_path: list[str]
    level: int
    anchor: str
    content: str
    page_title: str
    page_url: str


@dataclass(frozen=True)
class CrawlRun:
    id: int
    trigger: str
    status: str
    started_at: str
    finished_at: str | None
    total: int
    processed: int
    created: int
    updated: int
    unchanged: int
    failed: int
    removed: int
    errors: list[str]


class CrawlInProgress(RuntimeError):
    pass


@dataclass(frozen=True)
class SearchHit:
    section_id: int
    heading: str
    heading_path: list[str]
    snippet: str  # contains HIGHLIGHT_START / HIGHLIGHT_END markers
    page_id: int
    page_title: str
    page_url: str
    score: float


_PHRASE_RE = re.compile(r'"([^"]+)"')
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def build_fts_query(user_query: str) -> str | None:
    """Turn free text into a safe FTS5 query.

    Quoted text becomes an exact phrase; other words are AND-ed prefix terms.
    All user input is quoted, so FTS5 operators/syntax cannot be injected.
    """
    parts: list[str] = []
    for phrase in _PHRASE_RE.findall(user_query):
        tokens = _TOKEN_RE.findall(phrase)
        if tokens:
            parts.append('"' + " ".join(tokens) + '"')
    remainder = _PHRASE_RE.sub(" ", user_query)
    for token in _TOKEN_RE.findall(remainder):
        parts.append(f'"{token}"*')
    return " ".join(parts) if parts else None


def query_terms(user_query: str) -> list[str]:
    """Plain words of a query, used for highlighting in the UI."""
    return [t for t in _TOKEN_RE.findall(user_query) if len(t) > 1]


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _content_hash(page: "ParsedPage") -> str:
    digest = hashlib.sha256()
    digest.update(page.title.encode())
    for section in page.sections:
        digest.update(b"\x00" + PATH_SEPARATOR.join(section.heading_path).encode())
        digest.update(b"\x01" + section.content.encode())
    return digest.hexdigest()


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        try:
            with conn:  # commit on success, rollback on error
                yield conn
        finally:
            conn.close()

    def init(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # ------------------------------------------------------------------ writes

    def save_page(self, url: str, source_name: str, page: "ParsedPage") -> SaveStatus:
        content_hash = _content_hash(page)
        now = _now()
        with self.connect() as conn:
            row = conn.execute("SELECT id, content_hash FROM pages WHERE url = ?", (url,)).fetchone()

            if row and row["content_hash"] == content_hash:
                conn.execute("UPDATE pages SET last_scraped_at = ? WHERE id = ?", (now, row["id"]))
                return "unchanged"

            if row:
                page_id = row["id"]
                conn.execute(
                    "DELETE FROM sections_fts WHERE rowid IN (SELECT id FROM sections WHERE page_id = ?)",
                    (page_id,),
                )
                conn.execute("DELETE FROM sections WHERE page_id = ?", (page_id,))
                conn.execute(
                    """UPDATE pages SET source_name = ?, title = ?, description = ?, content_hash = ?,
                       section_count = ?, last_scraped_at = ?, last_changed_at = ? WHERE id = ?""",
                    (source_name, page.title, page.description, content_hash,
                     len(page.sections), now, now, page_id),
                )
                status: SaveStatus = "updated"
            else:
                cur = conn.execute(
                    """INSERT INTO pages (url, source_name, title, description, content_hash, section_count,
                       first_scraped_at, last_scraped_at, last_changed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (url, source_name, page.title, page.description, content_hash,
                     len(page.sections), now, now, now),
                )
                page_id = cur.lastrowid
                status = "created"

            for position, section in enumerate(page.sections):
                cur = conn.execute(
                    """INSERT INTO sections (page_id, position, heading, heading_path, level, anchor, content)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (page_id, position, section.heading, PATH_SEPARATOR.join(section.heading_path),
                     section.level, section.anchor, section.content),
                )
                conn.execute(
                    "INSERT INTO sections_fts (rowid, heading, content, page_title) VALUES (?, ?, ?, ?)",
                    (cur.lastrowid, section.heading, section.content, page.title),
                )
            return status

    def delete_page(self, page_id: int) -> bool:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM sections_fts WHERE rowid IN (SELECT id FROM sections WHERE page_id = ?)",
                (page_id,),
            )
            return conn.execute("DELETE FROM pages WHERE id = ?", (page_id,)).rowcount > 0

    # ------------------------------------------------------------------- reads

    def search(self, user_query: str, limit: int = 10, offset: int = 0) -> tuple[int, list[SearchHit]]:
        fts_query = build_fts_query(user_query)
        if not fts_query:
            return 0, []
        with self.connect() as conn:
            total = conn.execute(
                "SELECT count(*) FROM sections_fts WHERE sections_fts MATCH ?", (fts_query,)
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT s.id, s.heading, s.heading_path, p.id AS page_id, p.title AS page_title, p.url AS page_url,
                       snippet(sections_fts, 1, '{HIGHLIGHT_START}', '{HIGHLIGHT_END}', ' … ', 32) AS snippet,
                       bm25(sections_fts, 4.0, 1.0, 2.0) AS score
                FROM sections_fts
                JOIN sections s ON s.id = sections_fts.rowid
                JOIN pages p ON p.id = s.page_id
                WHERE sections_fts MATCH ?
                ORDER BY score
                LIMIT ? OFFSET ?
                """,
                (fts_query, limit, offset),
            ).fetchall()
        hits = [
            SearchHit(
                section_id=r["id"],
                heading=r["heading"],
                heading_path=r["heading_path"].split(PATH_SEPARATOR),
                snippet=r["snippet"],
                page_id=r["page_id"],
                page_title=r["page_title"],
                page_url=r["page_url"],
                score=r["score"],
            )
            for r in rows
        ]
        return total, hits

    _SECTION_SELECT = """
        SELECT s.*, p.title AS page_title, p.url AS page_url
        FROM sections s JOIN pages p ON p.id = s.page_id
    """

    @staticmethod
    def _section(row: sqlite3.Row) -> SectionRecord:
        return SectionRecord(
            id=row["id"],
            page_id=row["page_id"],
            position=row["position"],
            heading=row["heading"],
            heading_path=row["heading_path"].split(PATH_SEPARATOR),
            level=row["level"],
            anchor=row["anchor"],
            content=row["content"],
            page_title=row["page_title"],
            page_url=row["page_url"],
        )

    def get_section(self, section_id: int) -> SectionRecord | None:
        with self.connect() as conn:
            row = conn.execute(self._SECTION_SELECT + " WHERE s.id = ?", (section_id,)).fetchone()
        return self._section(row) if row else None

    def get_page_sections(self, page_id: int) -> list[SectionRecord]:
        with self.connect() as conn:
            rows = conn.execute(
                self._SECTION_SELECT + " WHERE s.page_id = ? ORDER BY s.position", (page_id,)
            ).fetchall()
        return [self._section(r) for r in rows]

    def get_page(self, page_id: int) -> PageRecord | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
        return self._page(row) if row else None

    def list_pages(self) -> list[PageRecord]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM pages ORDER BY title COLLATE NOCASE").fetchall()
        return [self._page(r) for r in rows]

    @staticmethod
    def _page(row: sqlite3.Row) -> PageRecord:
        return PageRecord(
            id=row["id"],
            url=row["url"],
            source_name=row["source_name"],
            title=row["title"],
            description=row["description"],
            section_count=row["section_count"],
            last_scraped_at=row["last_scraped_at"],
            last_changed_at=row["last_changed_at"],
        )

    def stats(self) -> dict[str, int]:
        with self.connect() as conn:
            pages = conn.execute("SELECT count(*) FROM pages").fetchone()[0]
            sections = conn.execute("SELECT count(*) FROM sections").fetchone()[0]
        return {"pages": pages, "sections": sections}

    # ----------------------------------------------------------------- sources

    def get_sources(self) -> list[Source]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM sources ORDER BY position, id").fetchall()
        return [
            Source(
                name=r["name"],
                url=r["url"],
                path=r["path"],
                content_selector=r["content_selector"],
                exclude_selectors=tuple(json.loads(r["exclude_selectors"])),
            )
            for r in rows
        ]

    def replace_sources(self, sources: list[Source]) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM sources")
            conn.executemany(
                """INSERT INTO sources (position, name, url, path, content_selector, exclude_selectors)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    (i, s.name, s.url, s.path, s.content_selector, json.dumps(list(s.exclude_selectors)))
                    for i, s in enumerate(sources)
                ],
            )
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('sources_seeded', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_now(),),
            )

    def sources_seeded(self) -> bool:
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM meta WHERE key = 'sources_seeded'").fetchone() is not None

    def prune_pages(self, keep_urls: set[str]) -> int:
        """Delete pages (and their sections) whose URL is not in ``keep_urls``."""
        with self.connect() as conn:
            rows = conn.execute("SELECT id, url FROM pages").fetchall()
            stale = [r["id"] for r in rows if r["url"] not in keep_urls]
            for page_id in stale:
                conn.execute(
                    "DELETE FROM sections_fts WHERE rowid IN (SELECT id FROM sections WHERE page_id = ?)",
                    (page_id,),
                )
                conn.execute("DELETE FROM pages WHERE id = ?", (page_id,))
        return len(stale)

    # -------------------------------------------------------------- crawl runs

    def start_run(self, trigger: str) -> int:
        """Atomically register a new crawl; raise CrawlInProgress if one is running."""
        now = datetime.now(timezone.utc)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            for row in conn.execute("SELECT id, started_at FROM crawl_runs WHERE status = 'running'").fetchall():
                age = (now - datetime.fromisoformat(row["started_at"])).total_seconds() / 60
                if age < STALE_RUN_MINUTES:
                    raise CrawlInProgress(f"Crawl #{row['id']} is already running")
                conn.execute(
                    "UPDATE crawl_runs SET status = 'failed', finished_at = ?, errors = ? WHERE id = ?",
                    (_now(), json.dumps(["Interrupted (process stopped)"]), row["id"]),
                )
            cur = conn.execute(
                "INSERT INTO crawl_runs (trigger, status, started_at) VALUES (?, 'running', ?)", (trigger, _now())
            )
            return cur.lastrowid

    def update_run(self, run_id: int, **fields: object) -> None:
        if "errors" in fields:
            fields["errors"] = json.dumps(fields["errors"])
        allowed = {"status", "finished_at", "total", "processed", "created", "updated",
                   "unchanged", "failed", "removed", "errors"}
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"Unknown crawl run fields: {unknown}")
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self.connect() as conn:
            conn.execute(f"UPDATE crawl_runs SET {assignments} WHERE id = ?", (*fields.values(), run_id))

    def get_run(self, run_id: int | None = None) -> CrawlRun | None:
        """A specific run, or the most recent one."""
        with self.connect() as conn:
            if run_id is None:
                row = conn.execute("SELECT * FROM crawl_runs ORDER BY id DESC LIMIT 1").fetchone()
            else:
                row = conn.execute("SELECT * FROM crawl_runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["errors"] = json.loads(data["errors"])
        return CrawlRun(**data)
