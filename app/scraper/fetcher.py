"""HTTP / local-file fetching with retries, politeness delay and robots.txt support."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.config import Settings

logger = logging.getLogger(__name__)

HTML_CONTENT_TYPES = ("text/html", "application/xhtml+xml")


class FetchError(RuntimeError):
    pass


def is_remote(location: str) -> bool:
    return urlparse(location).scheme in {"http", "https"}


class Fetcher:
    def __init__(self, settings: Settings, session: requests.Session | None = None) -> None:
        self.settings = settings
        self.session = session or self._build_session()
        self._robots: dict[str, robotparser.RobotFileParser | None] = {}
        self._last_request_at: dict[str, float] = {}

    def _build_session(self) -> requests.Session:
        retry = Retry(
            total=self.settings.request_retries,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD"}),
            respect_retry_after_header=True,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session = requests.Session()
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        session.headers.update(
            {
                "User-Agent": self.settings.user_agent,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
            }
        )
        return session

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "Fetcher":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ------------------------------------------------------------------ public

    def fetch(self, location: str) -> bytes:
        """Return raw HTML bytes for a URL or a local file path."""
        if is_remote(location):
            return self._fetch_remote(location)
        return self._fetch_local(location)

    # ----------------------------------------------------------------- helpers

    def _fetch_local(self, location: str) -> bytes:
        path = Path(location)
        base = self.settings.local_pages_dir.resolve()
        if not path.resolve().is_relative_to(base):
            raise FetchError(f"Local files must be inside {self.settings.local_pages_dir}: {location}")
        if not path.is_file():
            raise FetchError(f"Local file not found: {location}")
        if path.stat().st_size > self.settings.max_page_bytes:
            raise FetchError(f"File exceeds {self.settings.max_page_bytes} bytes: {location}")
        return path.read_bytes()

    def _fetch_remote(self, url: str) -> bytes:
        if self.settings.respect_robots_txt and not self._allowed_by_robots(url):
            raise FetchError(f"Blocked by robots.txt: {url}")

        self._throttle(url)
        try:
            with self.session.get(url, timeout=self.settings.request_timeout, stream=True) as resp:
                resp.raise_for_status()
                content_type = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if content_type and content_type not in HTML_CONTENT_TYPES:
                    raise FetchError(f"Unsupported content type {content_type!r} for {url}")

                chunks: list[bytes] = []
                size = 0
                for chunk in resp.iter_content(chunk_size=64 * 1024):
                    size += len(chunk)
                    if size > self.settings.max_page_bytes:
                        raise FetchError(f"Response exceeds {self.settings.max_page_bytes} bytes: {url}")
                    chunks.append(chunk)
                return b"".join(chunks)
        except requests.RequestException as exc:
            raise FetchError(f"Request failed for {url}: {exc}") from exc

    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        last = self._last_request_at.get(host)
        if last is not None:
            wait = self.settings.request_delay - (time.monotonic() - last)
            if wait > 0:
                time.sleep(wait)
        self._last_request_at[host] = time.monotonic()

    def _allowed_by_robots(self, url: str) -> bool:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._robots:
            self._robots[origin] = self._load_robots(origin)
        parser = self._robots[origin]
        return True if parser is None else parser.can_fetch(self.settings.user_agent, url)

    def _load_robots(self, origin: str) -> robotparser.RobotFileParser | None:
        robots_url = urljoin(origin, "/robots.txt")
        try:
            resp = self.session.get(robots_url, timeout=self.settings.request_timeout)
        except requests.RequestException as exc:
            logger.warning("Could not fetch %s (%s); assuming allowed", robots_url, exc)
            return None
        parser = robotparser.RobotFileParser()
        if resp.status_code in (401, 403):
            parser.disallow_all = True
        elif resp.ok:
            parser.parse(resp.text.splitlines())
        else:
            return None
        return parser
