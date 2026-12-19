import base64
import dataclasses
import time

import pytest
from fastapi.testclient import TestClient

from app.scraper.fetcher import FetchError, Fetcher
from app.storage import CrawlInProgress

HDR = {"X-Requested-With": "console"}


def make_client(settings, monkeypatch):
    import app.web.main as main

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    return TestClient(main.app)


@pytest.fixture
def client(settings, populated_store, monkeypatch):
    with make_client(settings, monkeypatch) as c:
        yield c


def wait_for_run(client, run_id, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get("/api/admin/crawl", params={"run_id": run_id}).json()["run"]
        if run["status"] != "running":
            return run
        time.sleep(0.1)
    raise AssertionError("crawl did not finish")


def test_sources_seeded_from_yaml(client):
    sources = client.get("/api/admin/sources").json()["sources"]
    assert [s["path"] for s in sources] == [
        "sample_pages/python-basics.html",
        "sample_pages/docker-deployment.html",
        "sample_pages/web-scraping-ethics.html",
    ]
    page = client.get("/pages").text
    assert "Sources console" in page and "console.js" in page and "not password protected" in page


def test_edit_sources_and_recrawl_prunes_removed_pages(client):
    keep = {"name": "Only one", "path": "sample_pages/python-basics.html", "exclude_selectors": ".x, .y"}
    resp = client.put("/api/admin/sources", json={"sources": [keep]}, headers=HDR)
    assert resp.status_code == 200, resp.text
    assert resp.json()["sources"][0]["exclude_selectors"] == [".x", ".y"]

    run = client.post("/api/admin/crawl", headers=HDR).json()
    assert run["status"] == "running"
    run = wait_for_run(client, run["id"])
    assert run["status"] == "finished"
    assert (run["total"], run["processed"], run["unchanged"], run["removed"]) == (1, 1, 1, 2)
    assert [p["url"] for p in client.get("/api/pages").json()] == ["sample_pages/python-basics.html"]
    assert client.get("/api/search", params={"q": "docker"}).json()["total"] == 0


@pytest.mark.parametrize(
    "entry, message",
    [
        ({"path": "/etc/passwd"}, "relative path"),
        ({"path": "../secrets.html"}, "relative path"),
        ({"path": "C:\\Windows\\win.ini"}, "relative path"),
        ({"url": "ftp://example.com/x"}, "http(s) URL"),
        ({"url": "https://example.com", "path": "sample_pages/a.html"}, "exactly one"),
        ({"url": "https://example.com", "content_selector": "div[["}, "invalid CSS selector"),
    ],
)
def test_invalid_sources_rejected(client, entry, message):
    resp = client.put("/api/admin/sources", json={"sources": [entry]}, headers=HDR)
    assert resp.status_code == 422
    assert message in resp.json()["detail"]


def test_duplicate_sources_rejected(client):
    entry = {"url": "https://example.com/a"}
    resp = client.put("/api/admin/sources", json={"sources": [entry, entry]}, headers=HDR)
    assert resp.status_code == 422 and "duplicate" in resp.json()["detail"]


def test_mutations_require_csrf_header(client):
    assert client.put("/api/admin/sources", json={"sources": []}).status_code == 403
    assert client.post("/api/admin/crawl").status_code == 403


def test_concurrent_crawl_rejected(client, populated_store):
    populated_store.start_run("test")
    assert client.post("/api/admin/crawl", headers=HDR).status_code == 409
    with pytest.raises(CrawlInProgress):
        populated_store.start_run("again")


def test_password_protection(settings, populated_store, monkeypatch):
    protected = dataclasses.replace(settings, admin_user="admin", admin_password="s3cret")
    good = "Basic " + base64.b64encode(b"admin:s3cret").decode()
    bad = "Basic " + base64.b64encode(b"admin:nope").decode()
    with make_client(protected, monkeypatch) as c:
        assert c.get("/api/admin/sources").status_code == 401
        assert c.get("/api/admin/sources", headers={"Authorization": bad}).status_code == 401
        assert c.get("/api/admin/sources", headers={"Authorization": good}).status_code == 200
        assert "Sign in to edit" in c.get("/pages").text
        assert "console.js" in c.get("/pages", headers={"Authorization": good}).text
        login = c.get("/login", headers={"Authorization": good}, follow_redirects=False)
        assert login.status_code == 303
        assert c.get("/", params={"q": "docker"}).status_code == 200  # search stays public


def test_fetcher_refuses_files_outside_local_dir(settings):
    with Fetcher(settings) as fetcher:
        with pytest.raises(FetchError, match="must be inside"):
            fetcher.fetch("config/sources.yaml")
        assert fetcher.fetch("sample_pages/python-basics.html").startswith(b"<!DOCTYPE")
