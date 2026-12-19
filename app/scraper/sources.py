"""Loading of the scrape target list (config/sources.yaml)."""

from __future__ import annotations

import glob
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlparse

import yaml


class SourceConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    """One entry of the sources file.

    Exactly one of ``url`` (http/https page) or ``path`` (local HTML file or glob,
    relative to the working directory) must be set.
    """

    name: str
    url: str | None = None
    path: str | None = None
    content_selector: str | None = None
    exclude_selectors: tuple[str, ...] = field(default_factory=tuple)

    def targets(self) -> list[str]:
        """Concrete locations to fetch: the URL, or every file matching ``path``."""
        if self.url:
            return [self.url]
        assert self.path is not None
        matches = sorted(glob.glob(self.path, recursive=True))
        if not matches and not glob.has_magic(self.path):
            matches = [self.path]  # surface a clear "file not found" at fetch time
        return [Path(m).as_posix() for m in matches]

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "url": self.url,
            "path": self.path,
            "content_selector": self.content_selector,
            "exclude_selectors": list(self.exclude_selectors),
        }


def _opt_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _check_path(path: str, label: str) -> None:
    for flavour in (PurePosixPath(path), PureWindowsPath(path)):
        if flavour.is_absolute() or flavour.drive or ".." in flavour.parts:
            raise SourceConfigError(f"{label}.path must be a relative path without '..': {path!r}")


def parse_source(entry: object, label: str = "source") -> Source:
    """Validate one source definition (from YAML or the UI) and build a Source."""
    if not isinstance(entry, dict):
        raise SourceConfigError(f"{label} must be a mapping, got {type(entry).__name__}")

    url = _opt_str(entry.get("url"))
    path = _opt_str(entry.get("path"))
    if bool(url) == bool(path):
        raise SourceConfigError(f"{label} must define exactly one of 'url' or 'path'")
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise SourceConfigError(f"{label}.url must be an http(s) URL: {url!r}")
    if path:
        path = path.replace("\\", "/")
        _check_path(path, label)

    excludes = entry.get("exclude_selectors") or []
    if isinstance(excludes, str):
        excludes = excludes.split(",")
    excludes = tuple(e.strip() for e in excludes if str(e).strip())

    return Source(
        name=_opt_str(entry.get("name")) or url or path or "",
        url=url,
        path=path,
        content_selector=_opt_str(entry.get("content_selector")),
        exclude_selectors=excludes,
    )


def load_sources(sources_file: Path) -> list[Source]:
    if not sources_file.exists():
        raise SourceConfigError(f"Sources file not found: {sources_file}")
    data = yaml.safe_load(sources_file.read_text(encoding="utf-8")) or {}
    entries = data.get("sources") or []
    if not isinstance(entries, list):
        raise SourceConfigError("'sources' must be a list")
    return [parse_source(entry, f"sources[{i}]") for i, entry in enumerate(entries)]
