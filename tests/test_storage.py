from app.scraper.parser import parse_html
from app.scraper.pipeline import run_scrape
from app.storage import Store, build_fts_query


def test_build_fts_query_is_safe():
    assert build_fts_query("virtual env") == '"virtual"* "env"*'
    assert build_fts_query('"exact phrase" more') == '"exact phrase" "more"*'
    assert build_fts_query('NEAR( OR AND * ") -') is not None
    assert build_fts_query("  ?!  ") is None


def test_search_finds_section(populated_store: Store):
    total, hits = populated_store.search("virtual environment")
    assert total >= 1
    assert hits[0].heading == "Virtual environments"
    assert "\x02" in hits[0].snippet


def test_search_handles_operator_characters(populated_store: Store):
    populated_store.search('docker" OR NEAR(')  # must not raise an FTS syntax error
    total, hits = populated_store.search('"multi-stage builds"')
    assert total == 1 and hits[0].heading == "Multi-stage builds"


def test_rescrape_is_idempotent(settings, populated_store: Store):
    before = populated_store.stats()
    report = run_scrape(settings, store=populated_store)
    assert report.unchanged == report.total and report.total > 0
    assert populated_store.stats() == before


def test_changed_page_is_reindexed(tmp_path):
    store = Store(tmp_path / "s.db")
    store.init()
    v1 = parse_html("<title>P</title><h2>Alpha</h2><p>original alpha content text</p>")
    v2 = parse_html("<title>P</title><h2>Beta</h2><p>replacement beta content text</p>")
    assert store.save_page("http://x/p", "x", v1) == "created"
    assert store.save_page("http://x/p", "x", v2) == "updated"
    assert store.search("alpha")[0] == 0
    assert store.search("replacement")[0] == 1
    assert store.stats() == {"pages": 1, "sections": 1}
