"""engine.reader: understand listing and video pages from their own structure.

Fixtures are invented sites under tests/fixtures/sites; PageResults are built
directly from the files, so nothing launches a browser.
"""

import copy
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from analyzer.crawl import PageResult
from config import DEFAULT_CONFIG
from engine.reader import (
    analyze_site, next_page_js, page_url, read_cards, read_video_page)

SITES = Path(__file__).parent / "fixtures" / "sites"
VT_URL = "http://127.0.0.1:8000/video-category/demo/"
GRID_URL = "http://127.0.0.1:8000/latest?sort=new"


def page(rel: str, url: str) -> PageResult:
    """A PageResult for a fixture, with crawl4ai-style internal links."""
    html = (SITES / rel).read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    links = [{"href": urljoin(url, a["href"]), "text": a.get_text(strip=True)}
             for a in soup.find_all("a", href=True)]
    return PageResult(url=url, success=True, status_code=200, html=html,
                      raw_html=html, markdown="", internal_links=links)


def cfg() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


def test_viewtube_cards_use_img_alt_text():
    listing = page("viewtube/list1.html", VT_URL)
    model = analyze_site(listing, cfg())
    cards = read_cards(listing, model, page=1)
    assert [c.text for c in cards] == [
        "[Mira Sol] Rainy Harbor", "[Ode Vance] Paper Lanterns",
        "[Mira Sol] Glass Orchard", "[Tem Aro] Quiet Signal"]
    assert [c.position for c in cards] == [1, 2, 3, 4]
    assert cards[0].detail_url == "http://127.0.0.1:8000/video/rainy-harbor/"
    assert {c.page for c in cards} == {1}


def test_grid_cards_take_heading_text():
    listing = page("grid/list.html", GRID_URL)
    cards = read_cards(listing, analyze_site(listing, cfg()), page=2)
    assert [c.text for c in cards] == ["Blue Hour: A Walk", "Tin Roof", "Late Tram"]
    assert cards[0].page == 2


def test_duplicate_links_merge_into_one_card_with_best_text():
    # Each grid card links three times: badge thumbnail, title, "HD".
    listing = page("grid/list.html", GRID_URL)
    cards = read_cards(listing, analyze_site(listing, cfg()), page=1)
    assert len(cards) == 3
    assert all(c.text not in ("12:34", "HD", "") for c in cards)


def test_unknown_site_is_not_confident():
    listing = page("unknown/list.html", "http://127.0.0.1:8000/")
    assert analyze_site(listing, cfg()).confident is False


def test_profile_overrides_template_and_text_source():
    model = analyze_site(page("viewtube/list1.html", VT_URL), cfg())
    assert model.confident is True
    assert model.text_source == "img_alt"
    assert model.pagination == "template"
    assert model.template == "{base}page/{n}/"


def test_generic_site_derives_query_template():
    model = analyze_site(page("grid/list.html", GRID_URL), cfg())
    assert model.confident is True
    assert model.text_source == "auto"
    assert model.pagination == "template"
    assert "?page={n}" in model.template


def test_page_url_templates():
    assert page_url(VT_URL, 1, "{base}page/{n}/") == VT_URL
    assert page_url(VT_URL + "page/4/", 1, "{base}page/{n}/") == VT_URL
    assert page_url(VT_URL, 3, "{base}page/{n}/") == VT_URL + "page/3/"
    assert (page_url("http://h/latest?cat=3&page=1", 2, "{base}?page={n}")
            == "http://h/latest?cat=3&page=2")
    assert page_url("http://h/latest?cat=3", 1, "{base}?page={n}") == "http://h/latest?cat=3"


def test_read_video_page_title_order_and_suffix():
    vt = read_video_page(page("viewtube/video.html", "http://127.0.0.1:8000/video/rainy-harbor/"))
    assert vt.title == "Rainy Harbor"
    assert vt.media_url == "http://127.0.0.1:8000/wp-content/uploads/rainy-harbor.mp4"
    grid = read_video_page(page("grid/video.html", "http://127.0.0.1:8000/watch/blue-hour"))
    assert grid.title == "Blue Hour: A Walk"


def test_video_page_ignores_preview_videos_inside_links():
    grid = read_video_page(page("grid/video.html", "http://127.0.0.1:8000/watch/blue-hour"))
    assert grid.media_url == "https://media.example-grid.test/blue-hour/main_720p.mp4"


def test_clickpager_detected_as_click():
    listing = page("clickpager/list.html", "http://127.0.0.1:8000/clickpager/list.html")
    model = analyze_site(listing, cfg())
    assert model.confident is True
    assert model.pagination == "click"
    assert [c.text for c in read_cards(listing, model, 1)] == ["Amber Field", "Still Water"]


def test_next_page_js_mentions_number():
    js = next_page_js(3)
    assert "'3'" in js
    assert "rel" in js and "next" in js.lower()


def test_bare_index_link_is_not_a_card():
    html = ('<html><body><a href="/video/">Videos</a>'
            '<a href="/video/rainy-harbor/"><img alt="Rainy Harbor"></a>'
            '<a href="/video/paper-lanterns/"><img alt="Paper Lanterns"></a></body></html>')
    listing = PageResult(url=VT_URL, success=True, status_code=200, html=html,
                         raw_html=html, markdown="")
    cards = read_cards(listing, analyze_site(listing, cfg()), 1)
    assert [c.text for c in cards] == ["Rainy Harbor", "Paper Lanterns"]
