"""Command line entry point.

    python -m app.cli scrape                        crawl the stored sources once
    python -m app.cli import-sources [--file FILE]  replace stored sources with a YAML file
    python -m app.cli export-sources                print stored sources as YAML
    python -m app.cli serve                         start the web UI (optionally scrape first)
    python -m app.cli stats                         print store statistics
    python -m app.cli init-db                       create the database schema

Sources are kept in the database and edited from the console on the /pages screen.
config/sources.yaml is imported automatically the first time only.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import yaml

from app.config import get_settings
from app.logging_config import configure_logging
from app.scraper.pipeline import run_scrape
from app.scraper.sources import SourceConfigError, load_sources
from app.storage import CrawlInProgress, Store

logger = logging.getLogger("app.cli")


def cmd_scrape(args: argparse.Namespace) -> int:
    settings = get_settings()
    try:
        report = run_scrape(settings, trigger="cli")
    except (SourceConfigError, CrawlInProgress) as exc:
        logger.error("%s", exc)
        return 2
    print(report.summary())
    for error in report.errors:
        print(f"  ! {error}", file=sys.stderr)
    return 1 if report.failed and not (report.created or report.updated or report.unchanged) else 0


def cmd_serve(_: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    Store(settings.database_path).init()
    if settings.scrape_on_startup:
        try:
            run_scrape(settings, trigger="startup")
        except (SourceConfigError, CrawlInProgress) as exc:
            logger.error("Startup scrape skipped: %s", exc)
    uvicorn.run(
        "app.web.main:app",
        host=settings.host,
        port=settings.port,
        workers=settings.workers,
        log_level=settings.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
    return 0


def cmd_import_sources(args: argparse.Namespace) -> int:
    settings = get_settings()
    path = Path(args.file) if args.file else settings.sources_file
    try:
        sources = load_sources(path)
    except SourceConfigError as exc:
        logger.error("%s", exc)
        return 2
    store = Store(settings.database_path)
    store.init()
    store.replace_sources(sources)
    print(f"Imported {len(sources)} source(s) from {path}")
    return 0


def cmd_export_sources(_: argparse.Namespace) -> int:
    store = Store(get_settings().database_path)
    store.init()
    sources = [{k: v for k, v in s.to_dict().items() if v} for s in store.get_sources()]
    print(yaml.safe_dump({"sources": sources}, sort_keys=False, allow_unicode=True), end="")
    return 0


def cmd_stats(_: argparse.Namespace) -> int:
    store = Store(get_settings().database_path)
    store.init()
    stats = store.stats()
    print(f"pages: {stats['pages']}  sections: {stats['sections']}")
    return 0


def cmd_init_db(_: argparse.Namespace) -> int:
    settings = get_settings()
    Store(settings.database_path).init()
    print(f"Database ready at {settings.database_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    configure_logging(get_settings().log_level)
    parser = argparse.ArgumentParser(prog="webscrapper", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("scrape", help="Crawl all stored sources").set_defaults(func=cmd_scrape)

    imp = sub.add_parser("import-sources", help="Replace stored sources with a YAML file")
    imp.add_argument("--file", help="Path to sources YAML (default: $SOURCES_FILE)")
    imp.set_defaults(func=cmd_import_sources)
    sub.add_parser("export-sources", help="Print stored sources as YAML").set_defaults(func=cmd_export_sources)

    sub.add_parser("serve", help="Run the web UI").set_defaults(func=cmd_serve)
    sub.add_parser("stats", help="Show store statistics").set_defaults(func=cmd_stats)
    sub.add_parser("init-db", help="Create database schema").set_defaults(func=cmd_init_db)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
