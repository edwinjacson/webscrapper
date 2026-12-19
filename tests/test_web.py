import pytest
from fastapi.testclient import TestClient

from app.config import get_settings


@pytest.fixture
def client(settings, populated_store, monkeypatch):
    import app.web.main as main

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    with TestClient(main.app) as c:
        yield c
    get_settings.cache_clear()


def test_home_and_health(client):
    assert "sections indexed" in client.get("/").text
    health = client.get("/healthz").json()
    assert health["status"] == "ok" and health["pages"] == 3


def test_search_results_page(client):
    resp = client.get("/", params={"q": "robots"})
    assert resp.status_code == 200
    assert "Respect robots.txt" in resp.text
    assert "<mark>" in resp.text
    assert "Content-Security-Policy" in resp.headers


def test_search_escapes_html(client):
    resp = client.get("/", params={"q": "<script>alert(1)</script>"})
    assert "<script>alert(1)</script>" not in resp.text


def test_section_detail_and_navigation(client):
    hit = client.get("/api/search", params={"q": "volumes"}).json()["results"][0]
    resp = client.get(f"/sections/{hit['section_id']}", params={"q": "volumes"})
    assert resp.status_code == 200
    assert "<mark>volume" in resp.text.lower()
    assert "← Results" in resp.text


def test_api_and_404s(client):
    data = client.get("/api/search", params={"q": "beautiful soup"}).json()
    assert data["total"] >= 1
    section = client.get(f"/api/sections/{data['results'][0]['section_id']}").json()
    assert "Beautiful Soup" in section["content"]
    assert client.get("/api/sections/999999").status_code == 404
    assert client.get("/sections/999999").status_code == 404
    assert len(client.get("/api/pages").json()) == 3
    assert client.get("/pages").status_code == 200
