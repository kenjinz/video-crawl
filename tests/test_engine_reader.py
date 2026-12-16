"""engine.reader: understand listing and video pages from their own structure.

Fixtures are invented sites under tests/fixtures/sites; PageResults are built
directly from the files, so nothing launches a browser.
"""

import copy
from pathlib import Path
from urllib.parse import urljoin

import pytest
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


@pytest.mark.parametrize("wrapper", [
    'class="pcVideoListItem"', 'class="videoBox"', 'data-video-vkey="fog"',
])
@pytest.mark.parametrize("badge", ["watchedVideoText", "watchedVideo"])
def test_provider_watched_badge_stays_with_its_card(wrapper, badge):
    url = "https://video.example.test/videos"
    html = f"""
        <ul>
          <li {wrapper}>
            <a href="/watch/fog"><img alt=""><span class="{badge}">Watched</span></a>
            <h3><a href="/watch/fog">Fog</a></h3>
          </li>
          <li class="videoBox"><a href="/watch/sea">Watched the Sea</a></li>
        </ul>
    """
    cards = read_cards(_html_page(html, url), _watch_model(), 1)
    assert [(card.detail_url, card.text, card.position, card.watched) for card in cards] == [
        (urljoin(url, "/watch/fog"), "Fog", 1, True),
        (urljoin(url, "/watch/sea"), "Watched the Sea", 2, False),
    ]


@pytest.mark.parametrize("second_video", [False, True], ids=["single-video", "ambiguous"])
def test_model_listing_badge_counts_video_links_but_ignores_creator_link(second_video):
    url = "https://video.example.test/model/test-creator/videos"
    first = "/view_video.php?viewkey=abc"
    second = "/view_video.php?viewkey=def"
    extra_link = f'<a href="{second}">Sea</a>' if second_video else ""
    html = f"""
        <ul id="mostRecentVideosSection">
          <li class="videoBox">
            <a href="{first}">Fog</a>
            <a href="/model/test-creator">Test Creator</a>
            {extra_link}
            <span class="watchedVideoText">Watched</span>
          </li>
        </ul>
    """
    listing = _html_page(html, url)
    model = analyze_site(listing, cfg())
    assert model.confident
    cards = read_cards(listing, model, 1)
    expected = [(urljoin(url, first), not second_video)]
    if second_video:
        expected.append((urljoin(url, second), False))
    assert [(card.detail_url, card.watched) for card in cards] == expected


def test_model_video_path_with_another_layout_uses_normal_discovery():
    url = "https://library.example.test/model/test-creator/videos"
    html = """
        <ul>
          <li class="tile"><a href="/watch/fog">Fog</a></li>
          <li class="tile"><a href="/watch/sea">Sea</a></li>
        </ul>
    """
    listing = _html_page(html, url)
    model = analyze_site(listing, cfg())
    assert [card.text for card in read_cards(listing, model, 1)] == ["Fog", "Sea"]


def test_model_listing_creator_heading_does_not_replace_short_video_title():
    url = "https://video.example.test/model/test-creator/videos"
    html = """
        <ul id="mostRecentVideosSection">
          <li class="videoBox">
            <h3><a href="/model/test-creator">Test Creator Profile</a></h3>
            <h3><a href="/view_video.php?viewkey=abc">Fog</a></h3>
            <span class="watchedVideoText">Watched</span>
          </li>
        </ul>
    """
    listing = _html_page(html, url)
    card, = read_cards(listing, analyze_site(listing, cfg()), 1)
    assert card.text == "Fog"


@pytest.mark.parametrize("other_origin,expected", [
    ("http://video.example.test", [("Fog", True)]),
    ("https://video.example.test:443", [("Fog", False), ("Sea", False)]),
], ids=["different-scheme", "explicit-default-port"])
def test_model_listing_badge_uses_normalized_video_origins(other_origin, expected):
    url = "https://video.example.test/model/test-creator/videos"
    html = f"""
        <ul id="mostRecentVideosSection">
          <li class="videoBox">
            <a href="/view_video.php?viewkey=abc">Fog</a>
            <a href="{other_origin}/view_video.php?viewkey=def">Sea</a>
            <span class="watchedVideoText">Watched</span>
          </li>
        </ul>
    """
    listing = _html_page(html, url)
    cards = read_cards(listing, analyze_site(listing, cfg()), 1)
    assert [(card.text, card.watched) for card in cards] == expected


@pytest.mark.parametrize("wrapper,expected", [("videoBox", True), ("listingGroup", False)])
def test_watched_badge_requires_an_unambiguous_selected_video_card(wrapper, expected):
    html = f"""
        <ul class="listing">
          <li class="{wrapper}"><a href="/watch/fog">Fog</a>
            <span class="watchedVideoText">Watched</span></li>
          <li class="videoBox"><a href="/watch/sea">Sea</a></li>
          <li class="videoBox"><a href="/watch/cat">Cat</a>
            <a href="/watch/owl">Owl</a><span class="watchedVideo">Watched</span></li>
          <li class="videoBox"><a href="/watch/bay">Bay</a>
            <span hidden class="watchedVideoText">Watched</span>
            <template><span class="watchedVideo">Watched</span></template></li>
        </ul>
        <aside><li class="videoBox" data-watched="true"><a href="/watch/sea">Sea</a>
          <span class="watchedVideo">Watched</span></li></aside>
    """
    listing = _html_page(html, "https://library.example.test/videos")
    cards = read_cards(listing, _watch_model(".listing a"), 1)
    assert [card.watched for card in cards] == [expected, False, False, False, False]


def test_generic_watched_status_requires_explicit_local_metadata():
    html = """
        <section data-watched="true">
          <article><a href="/watch/fog" data-watched=" TrUe ">Fog</a></article>
          <article data-is-watched=" 1 ">
            <a href="/watch/sea"><img alt=""></a><h3><a href="/watch/sea">Sea</a></h3>
          </article>
          <article data-is-watched="false"><a href="/watch/cat">Cat</a></article>
          <li data-watched="0"><a href="/watch/owl">Owl</a></li>
          <article data-watched="true">
            <a href="/watch/bay" data-is-watched="false">Bay</a>
          </article>
          <article data-is-watched="true">
            <a href="/watch/lake">Lake</a><a href="/watch/river">River</a>
          </article>
          <article class="watched-video">
            <a href="/watch/watched-the-sky">Watched the Sky</a><button>Watched</button>
          </article>
        </section>
    """
    cards = read_cards(_html_page(html, GRID_URL), _watch_model(), 1)
    assert [(card.text, card.watched) for card in cards] == [
        ("Fog", True), ("Sea", True), ("Cat", False), ("Owl", False),
        ("Bay", False), ("Lake", False), ("River", False), ("Watched the Sky", False),
    ]


@pytest.mark.parametrize("listing_value,card_attribute,expected", [
    ("true", "", False),
    ("false", 'data-is-watched="true"', True),
], ids=["cannot-set", "cannot-veto"])
def test_generic_listing_div_does_not_supply_card_metadata(
    listing_value, card_attribute, expected,
):
    html = f"""
        <div class="listing" data-watched="{listing_value}">
          <article {card_attribute}><a href="/watch/fog">Fog</a></article>
        </div>
    """
    card, = read_cards(_html_page(html, GRID_URL), _watch_model(), 1)
    assert card.watched is expected


@pytest.mark.parametrize("container_attribute", [
    'class="video-card-list"',
    'id="card-feed"',
], ids=["video-card-list-class", "card-feed-id"])
def test_single_video_feed_does_not_supply_watched_metadata(container_attribute):
    html = f"""
        <div {container_attribute} data-watched="true">
          <a href="/watch/fog">Fog</a>
        </div>
    """
    card, = read_cards(_html_page(html, GRID_URL), _watch_model(), 1)
    assert card.watched is False


def test_nested_provider_card_cannot_mark_its_parent_watched():
    html = """
        <li class="videoBox">
          <a class="listing-link" href="/watch/fog">Fog</a>
          <ul>
            <li class="pcVideoListItem">
              <a href="/watch/fog">Fog</a>
              <span class="watchedVideoText">Watched</span>
            </li>
          </ul>
        </li>
    """
    listing = _html_page(html, "https://video.example.test/videos")
    card, = read_cards(listing, _watch_model(".listing-link"), 1)
    assert card.watched is False


@pytest.mark.parametrize("hidden_attribute", ["hidden", 'style="display: none"'])
def test_provider_badge_under_a_hidden_card_ancestor_is_ignored(hidden_attribute):
    html = f"""
        <ul {hidden_attribute}>
          <li class="videoBox">
            <a href="/watch/fog">Fog</a>
            <span class="watchedVideoText">Watched</span>
          </li>
        </ul>
    """
    listing = _html_page(html, "https://video.example.test/videos")
    card, = read_cards(listing, _watch_model(), 1)
    assert card.watched is False


def test_provider_badge_anchor_title_does_not_replace_short_card_title():
    html = """
        <li class="videoBox">
          <a class="watchedVideo" href="/watch/fog" title="Already watched">Watched</a>
          <h3><a href="/watch/fog">Fog</a></h3>
        </li>
    """
    listing = _html_page(html, "https://video.example.test/videos")
    card, = read_cards(listing, _watch_model(), 1)
    assert card.watched is True
    assert card.text == "Fog"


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
