# Web Scrapper

A web scraper built on **Beautiful Soup**. It splits each page into heading-based sections, stores them in a
**SQLite + FTS5** full-text index, and serves a **web UI** where you can search the content and read the matching section.

```
config/sources.yaml ──► fetch (requests / local file) ──► parse (BeautifulSoup) ──► SQLite (FTS5)
                                                                                     │
                                       browser ◄── FastAPI + Jinja2 UI / JSON API ◄──┘
```

## Features

- **Scraper**: retries with backoff (429/5xx), per-host rate limiting, robots.txt support, response size limits,
  and a content-type check. A page that fails to scrape is logged and the run goes on to the next one.
- **Parsing**: removes noise (scripts, nav, footer, aside, ARIA banners and so on) and breaks content into sections
  by `h1`–`h6`, keeping the heading path (`Page › Chapter › Subsection`). It handles paragraphs, lists, tables,
  code blocks and quotes. You can set a content selector and exclude selectors for each source.
- **Storage**: one SQLite file. Re-scraping is safe to repeat: pages whose content hasn't changed are skipped, and
  changed pages are re-indexed in a single transaction.
- **Search UI**: ranked results (BM25) with highlighted snippets, a detail view for each section with prev/next
  navigation, a full-page view with a table of contents, and a list of pages. Supports `"exact phrases"` and
  prefix matching. Works in light and dark mode.
- **Sources console**: on the Pages screen you can add, edit, reorder and remove pages to scrape (or paste many
  at once), then press **Recrawl now**. The crawl runs in the background with a live progress bar. Pages you
  removed from the list are deleted from the store. You can protect the console with a password.
- **JSON API**: `/api/search`, `/api/sections/{id}`, `/api/pages`, `/healthz`, plus OpenAPI docs at `/docs`.
- **Production setup**: multi-stage Docker image that runs as a non-root user, a health check, a persistent volume,
  configuration through environment variables, and security headers (CSP and others).

## Adding your pages

**From the UI:** open http://localhost:8000/pages. In the **Sources console**, add a row for each page: either
a URL, or a local file inside `sample_pages/`. Press **Save**, then **Recrawl now**. The progress bar shows the
crawl as it runs, and the stored pages table refreshes when it finishes.

The list is stored in the database. [`config/sources.yaml`](config/sources.yaml) is only the starting list,
imported the first time the app runs. To load the YAML file again (this replaces the stored list):
`python -m app.cli import-sources`. To print the current list as YAML: `python -m app.cli export-sources`.

YAML format:

```yaml
sources:
  - name: My docs
    url: https://docs.example.com/guide        # live page
    content_selector: "div.article-body"       # optional
    exclude_selectors: [".ads", ".comments"]   # optional

  - name: Saved pages
    path: sample_pages/**/*.html               # local file(s), glob allowed
```

The three files in `sample_pages/` are dummy pages. Replace them with your own pages or add more next to them.
For safety, local paths must be relative and stay inside `LOCAL_PAGES_DIR` (default `sample_pages/`).

### Protecting the console

Set `ADMIN_PASSWORD` (and optionally `ADMIN_USER`, default `admin`), for example in `.env`. Searching stays
public. Editing sources and starting crawls then require signing in through the browser's login prompt,
which you get by clicking **Sign in** on the Pages screen. Without a password the console is open to anyone who can
reach the app, which is fine on your own machine but not on a public server. Serve the app over HTTPS when it
is public, because the browser sends the password with every request.

## Run locally

```powershell
python -m venv .venv
```
```powershell
.venv\Scripts\pip install -r requirements-dev.txt
```
```powershell
.venv\Scripts\python -m app.cli scrape
```
```powershell
.venv\Scripts\python -m app.cli serve
```

Open http://localhost:8000. Other commands: `python -m app.cli stats`, `python -m app.cli init-db`.

## Run with Docker

```powershell
docker compose up -d --build
```

The `web` service scrapes on startup (`SCRAPE_ON_STARTUP=true`) and serves the UI on port 8000. The database
(including the sources list) lives in the `scraper-data` volume. `sample_pages/` is mounted read-only, so you can
drop new HTML files there on the host and add them in the console without rebuilding. Use **Recrawl now** in the
UI, or from the command line:

```powershell
docker compose run --rm scraper
```

New results appear right away; the server does not need a restart.

To use the image without compose:

```powershell
docker run -d -p 8000:8000 -v scraper-data:/data -e SCRAPE_ON_STARTUP=true webscrapper:latest
```

## Configuration

All settings come from environment variables; see [`.env.example`](.env.example). The main ones are:

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_PATH` | `data/scraper.db` (`/data/scraper.db` in Docker) | SQLite file |
| `SOURCES_FILE` | `config/sources.yaml` | Scrape targets |
| `REQUEST_DELAY` | `1.0` | Seconds between requests to the same host |
| `RESPECT_ROBOTS_TXT` | `true` | Obey robots.txt |
| `USER_AGENT` | `WebScrapperBot/1.0 …` | Set it to something that identifies you |
| `SCRAPE_ON_STARTUP` | `false` (`true` in compose) | Scrape before the server starts |
| `WEB_WORKERS` | `2` | Number of uvicorn worker processes |
| `ADMIN_USER` / `ADMIN_PASSWORD` | `admin` / empty | Sign-in for the sources console (empty = open) |
| `LOCAL_PAGES_DIR` | `sample_pages` | The only folder local-file sources may read from |
| `PRUNE_REMOVED_PAGES` | `true` | Delete stored pages that were removed from the sources list |

## Tests

```powershell
.venv\Scripts\python -m pytest
```

## Project layout

```
app/
  cli.py              scrape / serve / import-sources / export-sources / stats / init-db
  config.py           settings from env vars
  scraper/            sources.py, fetcher.py, parser.py (BeautifulSoup), pipeline.py
  storage/db.py       SQLite schema, FTS5 search, upserts
  web/                FastAPI app, templates, static CSS + console.js
config/sources.yaml   what to scrape
sample_pages/         dummy HTML pages
tests/                parser, storage and web tests
```

## Scaling notes

SQLite in WAL mode works well for a single host with many concurrent readers. If you outgrow it (several
writers, or several app replicas), the `Store` class is the only code to replace. It could move to
Postgres full-text search or to OpenSearch. To scrape on a schedule, run `docker compose run --rm scraper`
from cron or a CI job.
