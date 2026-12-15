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
            '<div class="video-thumbnail"><a href="/video/rainy-harbor/"><img alt="Rainy Harbor"></a></div>'
            '<div class="video-thumbnail"><a href="/video/paper-lanterns/"><img alt="Paper Lanterns"></a></div>'
            '</body></html>')
    listing = PageResult(url=VT_URL, success=True, status_code=200, html=html,
                         raw_html=html, markdown="")
    cards = read_cards(listing, analyze_site(listing, cfg()), 1)
    assert [c.text for c in cards] == ["Rainy Harbor", "Paper Lanterns"]


# --- Final review fixes -------------------------------------------------------

def _html_page(html: str, url: str) -> PageResult:
    return PageResult(url=url, success=True, status_code=200, html=html,
                      raw_html=html, markdown="")


def _watch_model(card_selector: str = "") -> "SiteModel":
    from engine.reader import SiteModel
    return SiteModel(confident=True, link_patterns=["/watch/"], card_selector=card_selector)


def test_combined_badge_link_never_beats_a_short_title():
    tile = ('<div class="tile"><a class="thumb" href="/watch/{s}"><img src="/t/{s}.jpg" alt="">'
            '<span>HD</span> <span>{d}</span></a><h3><a href="/watch/{s}">{t}</a></h3></div>')
    html = ("<html><body>" + tile.format(s="fog", d="12:34", t="Fog")
            + tile.format(s="cat", d="9:59", t="Cat")
            + tile.format(s="sea", d="1080p 1.2K views", t="Sea") + "</body></html>")
    cards = read_cards(_html_page(html, GRID_URL), _watch_model(), 1)
    assert [c.text for c in cards] == ["Fog", "Cat", "Sea"]


def test_title_that_contains_a_badge_word_is_kept_whole():
    html = ('<html><body><a href="/watch/nature"><span>4K</span></a>'
            '<h3><a href="/watch/nature">4K Nature Walk</a></h3></body></html>')
    cards = read_cards(_html_page(html, GRID_URL), _watch_model(), 1)
    assert [c.text for c in cards] == ["4K Nature Walk"]


def test_card_selector_that_matches_nothing_gives_no_cards():
    html = '<html><body><aside><a href="/watch/popular">Popular One</a></aside></body></html>'
    cards = read_cards(_html_page(html, GRID_URL), _watch_model(".tile a.thumb"), 1)
    assert cards == []


DETAIL_URL = "http://127.0.0.1:8000/watch/blue-hour"


def test_blob_video_source_is_not_a_direct_link():
    html = '<html><body><h1>Blue</h1><video src="blob:http://127.0.0.1:8000/ab-12"></video></body></html>'
    assert read_video_page(_html_page(html, DETAIL_URL)).media_url == ""


def test_og_video_embed_page_loses_to_real_video_file():
    html = ('<html><head><meta property="og:video" content="https://player.example-grid.test/embed/77">'
            '</head><body><video><source src="/m/main.mp4"></video></body></html>')
    assert read_video_page(_html_page(html, DETAIL_URL)).media_url == \
        "http://127.0.0.1:8000/m/main.mp4"


def test_og_video_with_video_type_is_kept():
    html = ('<html><head><meta property="og:video" content="https://cdn.example-grid.test/stream?id=9">'
            '<meta property="og:video:type" content="video/mp4"></head><body></body></html>')
    assert read_video_page(_html_page(html, DETAIL_URL)).media_url == \
        "https://cdn.example-grid.test/stream?id=9"


def test_player_video_beats_earlier_preview_next_to_a_link():
    html = ('<html><body><aside><div class="related"><video src="/p/other_preview.mp4"></video>'
            '<a href="/watch/other">Other</a></div></aside>'
            '<main><div id="player"><video src="/m/main.mp4"></video></div></main></body></html>')
    assert read_video_page(_html_page(html, DETAIL_URL)).media_url == \
        "http://127.0.0.1:8000/m/main.mp4"
