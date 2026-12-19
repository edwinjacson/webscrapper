"""Orchestrates fetch -> parse -> store for every configured source."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings
from app.scraper.fetcher import Fetcher, is_remote
from app.scraper.parser import parse_html
from app.scraper.sources import Source, load_sources
from app.storage import Store

logger = logging.getLogger(__name__)


@dataclass
class ScrapeReport:
    run_id: int | None = None
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    removed: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return self.created + self.updated + self.unchanged + self.failed

    def summary(self) -> str:
        text = (
            f"{self.total} page(s): {self.created} new, {self.updated} updated, "
            f"{self.unchanged} unchanged, {self.failed} failed"
        )
        return text + (f", {self.removed} removed" if self.removed else "")

    def counts(self) -> dict[str, object]:
        return {
            "created": self.created,
            "updated": self.updated,
            "unchanged": self.unchanged,
            "failed": self.failed,
            "removed": self.removed,
            "errors": self.errors[-50:],
        }


def ensure_sources_seeded(store: Store, settings: Settings) -> None:
    """On first run, copy config/sources.yaml into the database (the console edits it from then on)."""
    if store.sources_seeded():
        return
    sources = load_sources(settings.sources_file) if settings.sources_file.exists() else []
    store.replace_sources(sources)
    logger.info("Seeded %d source(s) from %s", len(sources), settings.sources_file)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def run_scrape(
    settings: Settings,
    sources: list[Source] | None = None,
    store: Store | None = None,
    fetcher: Fetcher | None = None,
    run_id: int | None = None,
    trigger: str = "cli",
) -> ScrapeReport:
    """Scrape ``sources`` (default: the sources stored in the database).

    When crawling the stored sources, pages that are no longer listed are removed
    (unless PRUNE_REMOVED_PAGES=false). Raises CrawlInProgress if another crawl is running.
    """
    store = store or Store(settings.database_path)
    store.init()
    full_crawl = sources is None
    if full_crawl:
        ensure_sources_seeded(store, settings)
        sources = store.get_sources()
    if run_id is None:
        run_id = store.start_run(trigger)

    owns_fetcher = fetcher is None
    fetcher = fetcher or Fetcher(settings)
    report = ScrapeReport(run_id=run_id)
    targets = [(source, target) for source in sources for target in source.targets()]
    store.update_run(run_id, total=len(targets))

    try:
        for processed, (source, target) in enumerate(targets, start=1):
            try:
                raw = fetcher.fetch(target)
                parsed = parse_html(
                    raw,
                    content_selector=source.content_selector,
                    exclude_selectors=source.exclude_selectors,
                    min_section_chars=settings.min_section_chars,
                    fallback_title=target if is_remote(target) else Path(target).stem,
                )
                status = store.save_page(target, source.name, parsed)
                setattr(report, status, getattr(report, status) + 1)
                logger.info("%-9s %s (%d sections)", status, target, len(parsed.sections))
            except Exception as exc:  # one bad page must not abort the run
                report.failed += 1
                report.errors.append(f"{target}: {exc}")
                logger.error("failed    %s: %s", target, exc)
            store.update_run(run_id, processed=processed, **report.counts())

        if full_crawl and settings.prune_removed_pages:
            report.removed = store.prune_pages({target for _, target in targets})
        store.update_run(run_id, status="finished", finished_at=_now(), **report.counts())
    except BaseException as exc:
        report.errors.append(f"Crawl aborted: {exc}")
        store.update_run(run_id, status="failed", finished_at=_now(), **report.counts())
        raise
    finally:
        if owns_fetcher:
            fetcher.close()

    logger.info("Scrape finished: %s", report.summary())
    return report


def start_background_crawl(settings: Settings, store: Store, trigger: str = "ui") -> int:
    """Register a crawl run and execute it in a daemon thread. Returns the run id."""
    ensure_sources_seeded(store, settings)
    run_id = store.start_run(trigger)  # raises CrawlInProgress

    def worker() -> None:
        try:
            run_scrape(settings, store=store, run_id=run_id)
        except Exception:
            logger.exception("Background crawl #%d failed", run_id)

    threading.Thread(target=worker, name=f"crawl-{run_id}", daemon=True).start()
    return run_id
