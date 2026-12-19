"""FastAPI application: HTML search UI + JSON API."""

from __future__ import annotations

import base64
import logging
import math
import secrets
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlparse

import soupsieve
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import __version__
from app.config import get_settings
from app.logging_config import configure_logging
from app.scraper.pipeline import ensure_sources_seeded, start_background_crawl
from app.scraper.sources import SourceConfigError, parse_source
from app.storage import CrawlInProgress, Store
from app.storage.db import query_terms
from app.web.highlight import highlight_html, snippet_html

BASE_DIR = Path(__file__).parent
MAX_QUERY_LENGTH = 200
logger = logging.getLogger(__name__)


def get_store(request: Request) -> Store:
    return request.app.state.store


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    store = Store(settings.database_path)
    store.init()
    try:
        ensure_sources_seeded(store, settings)
    except SourceConfigError as exc:
        logger.error("Could not seed sources: %s", exc)
    if not settings.admin_password:
        logger.warning("ADMIN_PASSWORD is not set: the sources console is open to anyone who can reach the app")
    app.state.store = store
    app.state.settings = settings
    yield


app = FastAPI(title="Web Scrapper Search", version=__version__, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

templates = Jinja2Templates(directory=BASE_DIR / "templates")
templates.env.filters["snippet_html"] = snippet_html
templates.env.filters["highlight"] = highlight_html
templates.env.globals["is_link"] = lambda url: urlparse(url).scheme in {"http", "https"}
templates.env.globals["version"] = __version__


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if not request.url.path.startswith(("/docs", "/redoc")):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
        )
    return response


# ------------------------------------------------------------------ admin auth


def is_admin(request: Request) -> bool:
    settings = request.app.state.settings
    if not settings.admin_password:
        return True
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("basic "):
        return False
    try:
        user, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    user_ok = secrets.compare_digest(user.encode(), settings.admin_user.encode())
    password_ok = secrets.compare_digest(password.encode(), settings.admin_password.encode())
    return user_ok and password_ok


def require_admin(request: Request) -> None:
    if not is_admin(request):
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": 'Basic realm="webscrapper-admin", charset="UTF-8"'},
        )
    # CSRF guard: browsers cannot send a custom header cross-site without a CORS preflight we never allow.
    if request.method not in ("GET", "HEAD") and request.headers.get("X-Requested-With") != "console":
        raise HTTPException(status_code=403, detail="Missing X-Requested-With: console header")


def _display_path(path: Path) -> str:
    """Path as users should type it in the console: relative to the working directory."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _local_files(settings) -> list[str]:
    base = settings.local_pages_dir
    if not base.is_dir():
        return []
    files = [p for p in base.rglob("*") if p.suffix.lower() in {".html", ".htm"} and p.is_file()]
    return sorted(_display_path(p) for p in files)[:500]


def _clean_query(q: str | None) -> str:
    return (q or "").strip()[:MAX_QUERY_LENGTH]


# --------------------------------------------------------------------- HTML UI


@app.get("/", response_class=HTMLResponse)
def search_page(request: Request, q: str | None = None, page: int = Query(1, ge=1, le=1000)):
    store = get_store(request)
    query = _clean_query(q)
    page_size = request.app.state.settings.page_size
    total, hits = store.search(query, limit=page_size, offset=(page - 1) * page_size) if query else (0, [])
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "q": query,
            "hits": hits,
            "total": total,
            "page": page,
            "pages": max(1, math.ceil(total / page_size)),
            "stats": store.stats(),
        },
    )


@app.get("/sections/{section_id}", response_class=HTMLResponse)
def section_page(request: Request, section_id: int, q: str | None = None):
    store = get_store(request)
    section = store.get_section(section_id)
    if section is None:
        raise HTTPException(status_code=404, detail="Section not found")
    siblings = store.get_page_sections(section.page_id)
    idx = next(i for i, s in enumerate(siblings) if s.id == section.id)
    query = _clean_query(q)
    return templates.TemplateResponse(
        request,
        "section.html",
        {
            "section": section,
            "blocks": section.content.split("\n\n"),
            "terms": query_terms(query),
            "q": query,
            "prev": siblings[idx - 1] if idx > 0 else None,
            "next": siblings[idx + 1] if idx + 1 < len(siblings) else None,
            "position": idx + 1,
            "count": len(siblings),
        },
    )


@app.get("/pages", response_class=HTMLResponse)
def pages_list(request: Request):
    store = get_store(request)
    settings = request.app.state.settings
    admin = is_admin(request)
    run = store.get_run()
    return templates.TemplateResponse(
        request,
        "pages.html",
        {
            "pages": store.list_pages(),
            "q": "",
            "admin": admin,
            "protected": bool(settings.admin_password),
            "console_data": {
                "sources": [s.to_dict() for s in store.get_sources()] if admin else [],
                "localFiles": _local_files(settings) if admin else [],
                "localDir": _display_path(settings.local_pages_dir),
                "run": asdict(run) if run and admin else None,
            },
        },
    )


@app.get("/login", dependencies=[Depends(require_admin)])
def login():
    """Triggers the browser's sign-in prompt, then returns to the console."""
    return RedirectResponse("/pages#console", status_code=303)


@app.get("/pages/{page_id}", response_class=HTMLResponse)
def page_detail(request: Request, page_id: int, q: str | None = None):
    store = get_store(request)
    page = store.get_page(page_id)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found")
    query = _clean_query(q)
    return templates.TemplateResponse(
        request,
        "page.html",
        {"page": page, "sections": store.get_page_sections(page_id), "terms": query_terms(query), "q": query},
    )


# -------------------------------------------------------------------- JSON API


@app.get("/api/search")
def api_search(
    request: Request,
    q: str = Query(..., min_length=1, max_length=MAX_QUERY_LENGTH),
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    total, hits = get_store(request).search(q, limit=limit, offset=offset)
    results = []
    for hit in hits:
        item = asdict(hit)
        item["snippet"] = str(snippet_html(hit.snippet))
        results.append(item)
    return {"query": q, "total": total, "limit": limit, "offset": offset, "results": results}


@app.get("/api/sections/{section_id}")
def api_section(request: Request, section_id: int):
    section = get_store(request).get_section(section_id)
    if section is None:
        raise HTTPException(status_code=404, detail="Section not found")
    return asdict(section)


@app.get("/api/pages")
def api_pages(request: Request):
    return [asdict(p) for p in get_store(request).list_pages()]


# ------------------------------------------------------------ admin JSON API


class SourceIn(BaseModel):
    name: str | None = Field(None, max_length=200)
    url: str | None = Field(None, max_length=2000)
    path: str | None = Field(None, max_length=500)
    content_selector: str | None = Field(None, max_length=500)
    exclude_selectors: list[str] | str | None = None


class SourcesIn(BaseModel):
    sources: list[SourceIn]


@app.get("/api/admin/sources", dependencies=[Depends(require_admin)])
def api_get_sources(request: Request):
    settings = request.app.state.settings
    return {
        "sources": [s.to_dict() for s in get_store(request).get_sources()],
        "localFiles": _local_files(settings),
        "localDir": _display_path(settings.local_pages_dir),
    }


@app.put("/api/admin/sources", dependencies=[Depends(require_admin)])
def api_put_sources(request: Request, body: SourcesIn):
    settings = request.app.state.settings
    if len(body.sources) > settings.max_sources:
        raise HTTPException(status_code=422, detail=f"At most {settings.max_sources} sources are allowed")
    sources, seen = [], set()
    for i, item in enumerate(body.sources, start=1):
        try:
            source = parse_source(item.model_dump(), f"Row {i}")
            for selector in filter(None, (source.content_selector, *source.exclude_selectors)):
                try:
                    soupsieve.compile(selector)
                except Exception as exc:
                    raise SourceConfigError(f"Row {i}: invalid CSS selector {selector!r}") from exc
        except SourceConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        location = source.url or source.path
        if location in seen:
            raise HTTPException(status_code=422, detail=f"Row {i}: duplicate entry {location!r}")
        seen.add(location)
        sources.append(source)
    get_store(request).replace_sources(sources)
    return {"saved": len(sources), "sources": [s.to_dict() for s in sources]}


@app.post("/api/admin/crawl", status_code=202, dependencies=[Depends(require_admin)])
def api_start_crawl(request: Request):
    try:
        run_id = start_background_crawl(request.app.state.settings, get_store(request), trigger="ui")
    except CrawlInProgress as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return asdict(get_store(request).get_run(run_id))


@app.get("/api/admin/crawl", dependencies=[Depends(require_admin)])
def api_crawl_status(request: Request, run_id: int | None = None):
    run = get_store(request).get_run(run_id)
    if run is None:
        return JSONResponse({"run": None})
    return {"run": asdict(run), "stats": get_store(request).stats()}


@app.get("/healthz")
def healthz(request: Request):
    try:
        stats = get_store(request).stats()
    except Exception as exc:  # pragma: no cover
        return JSONResponse({"status": "error", "detail": str(exc)}, status_code=503)
    return {"status": "ok", "version": __version__, **stats}


@app.exception_handler(404)
async def not_found(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": exc.detail}, status_code=404)
    return templates.TemplateResponse(
        request, "error.html", {"message": exc.detail, "q": ""}, status_code=404
    )
