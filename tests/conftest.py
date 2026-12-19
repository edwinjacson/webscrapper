from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from app.config import Settings
from app.scraper.pipeline import run_scrape
from app.storage import Store

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.chdir(ROOT)  # sources.yaml paths are relative to the project root
    return dataclasses.replace(
        Settings(),
        database_path=tmp_path / "test.db",
        sources_file=ROOT / "config" / "sources.yaml",
        request_delay=0,
    )


@pytest.fixture
def populated_store(settings: Settings) -> Store:
    store = Store(settings.database_path)
    report = run_scrape(settings, store=store)
    assert report.failed == 0, report.errors
    return store
