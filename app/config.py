"""Application settings, read from environment variables (12-factor style)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value not in (None, "") else default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return float(value) if value not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    # Storage
    database_path: Path = field(default_factory=lambda: Path(os.getenv("DATABASE_PATH", "data/scraper.db")))

    # Scraping
    sources_file: Path = field(default_factory=lambda: Path(os.getenv("SOURCES_FILE", "config/sources.yaml")))
    user_agent: str = field(
        default_factory=lambda: os.getenv("USER_AGENT", "WebScrapperBot/1.0 (+https://example.com/bot)")
    )
    request_timeout: float = field(default_factory=lambda: _env_float("REQUEST_TIMEOUT", 15.0))
    request_retries: int = field(default_factory=lambda: _env_int("REQUEST_RETRIES", 3))
    request_delay: float = field(default_factory=lambda: _env_float("REQUEST_DELAY", 1.0))
    max_page_bytes: int = field(default_factory=lambda: _env_int("MAX_PAGE_BYTES", 5 * 1024 * 1024))
    respect_robots_txt: bool = field(default_factory=lambda: _env_bool("RESPECT_ROBOTS_TXT", True))
    min_section_chars: int = field(default_factory=lambda: _env_int("MIN_SECTION_CHARS", 20))
    # Local-file sources may only be read from inside this directory
    local_pages_dir: Path = field(default_factory=lambda: Path(os.getenv("LOCAL_PAGES_DIR", "sample_pages")))
    # Remove stored pages that are no longer listed in the sources after a full crawl
    prune_removed_pages: bool = field(default_factory=lambda: _env_bool("PRUNE_REMOVED_PAGES", True))

    # Sources console. Leave ADMIN_PASSWORD empty to leave the console unprotected (local use only).
    admin_user: str = field(default_factory=lambda: os.getenv("ADMIN_USER", "admin"))
    admin_password: str = field(default_factory=lambda: os.getenv("ADMIN_PASSWORD", ""))
    max_sources: int = field(default_factory=lambda: _env_int("MAX_SOURCES", 500))

    # Web server
    host: str = field(default_factory=lambda: os.getenv("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: _env_int("PORT", 8000))
    workers: int = field(default_factory=lambda: _env_int("WEB_WORKERS", 2))
    scrape_on_startup: bool = field(default_factory=lambda: _env_bool("SCRAPE_ON_STARTUP", False))
    page_size: int = field(default_factory=lambda: _env_int("SEARCH_PAGE_SIZE", 10))

    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
