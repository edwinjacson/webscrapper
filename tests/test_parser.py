from pathlib import Path

from app.scraper.parser import parse_html

SAMPLES = Path(__file__).resolve().parent.parent / "sample_pages"


def test_splits_page_into_heading_sections():
    page = parse_html((SAMPLES / "python-basics.html").read_bytes())
    headings = [s.heading for s in page.sections]
    assert page.title == "Python Basics Guide"
    assert page.description.startswith("A short introduction")
    assert headings == ["Python Basics Guide", "Installation", "Virtual environments", "Data types", "Functions"]


def test_heading_path_and_anchors():
    page = parse_html((SAMPLES / "python-basics.html").read_bytes())
    venv = next(s for s in page.sections if s.heading == "Virtual environments")
    assert venv.heading_path == ["Python Basics Guide", "Installation", "Virtual environments"]
    assert venv.anchor == "virtual-environments"
    install = next(s for s in page.sections if s.heading == "Installation")
    assert install.anchor == "installation"  # uses the element id


def test_noise_is_removed_and_blocks_extracted():
    page = parse_html((SAMPLES / "python-basics.html").read_bytes())
    everything = "\n".join(s.content for s in page.sections)
    for noise in ("this script must not be indexed", "advertisements", "All rights reserved", "Contact"):
        assert noise not in everything
    assert "• Windows: .venv\\Scripts\\activate" in everything
    assert "list | [1, 2, 3] | yes" in everything
    assert 'return f"Hello, {name}!"' in everything


def test_content_selector_and_exclude_selectors():
    html = (SAMPLES / "web-scraping-ethics.html").read_bytes()
    page = parse_html(html, content_selector="#content")
    assert "cookies" not in " ".join(s.content for s in page.sections)

    html = (SAMPLES / "docker-deployment.html").read_bytes()
    page = parse_html(html, exclude_selectors=(".newsletter-popup",))
    assert "newsletter" not in " ".join(s.content for s in page.sections).lower()


def test_short_sections_dropped_and_plain_div_fallback():
    page = parse_html("<html><body><h2>Empty</h2><h2>Full</h2><p>" + "x" * 30 + "</p></body></html>")
    assert [s.heading for s in page.sections] == ["Full"]

    page = parse_html("<html><head><title>T</title></head><body><div>Only plain div text here.</div></body></html>")
    assert len(page.sections) == 1 and "plain div text" in page.sections[0].content
