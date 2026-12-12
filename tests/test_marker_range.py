"""Unit + integration tests for the marker-range-download feature.

Covers the testing-doc scenarios for:
  * pure helpers in marker_range.py (normalize/split_label/label_matches/
    safe_filename/cover_to_mp4)
  * analyzer.derive.extract_cards
  * MarkerRangeDownloader.scan() loop branches (mocked render_page)
  * run()/download() integration (stubbed YtDlpDownloader)

Pure-logic + mocked I/O only — no live network, no Tkinter.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402
import marker_range  # noqa: E402

from marker_range import (  # noqa: E402
    normalize,
    split_label,
    label_matches,
    safe_filename,
    cover_to_mp4,
)

_BASE = "https://example-site.com/wp-content/uploads/2021/01/"


# --------------------------------------------------------------------------- #
# split_label
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    ('overrides', 'expected'),
    [
        ({}, True),
        ({'total': 0, 'completed': 0}, True),
        ({'failed': 1}, False),
        ({'completed': 1, 'failed': 1}, True),
        ({'completed': 0, 'failed': 2, 'checkpoint_candidate': ''}, False),
        ({'skipped': 1}, False),
        ({'matched': False}, False),
        ({'reason': 'cap_reached'}, False),
        ({'reason': 'stopped'}, False),
        ({'completed': 1, 'total': 2}, False),
        ({'checkpoint_candidate': ''}, False),
    ],
)
def test_marker_run_complete_gate(overrides, expected):
    summary = {
        'matched': True,
        'reason': 'matched',
        'failed': 0,
        'skipped': 0,
        'completed': 2,
        'total': 2,
        'checkpoint_candidate': '[A] Alpha',
    }
    summary.update(overrides)
    assert marker_range.marker_run_is_complete(summary) is expected


def test_split_label_extracts_author_and_title():
    assert split_label("[Crimson Rhythm] Porcelain Smile") == (
        "Crimson Rhythm", "Porcelain Smile")


def test_split_label_no_bracket_returns_empty_author():
    assert split_label("Just A Title") == ("", "Just A Title")


def test_split_label_handles_extra_brackets_without_crashing():
    author, title = split_label("[A] [B] C")
    assert author == "A"
    assert title == "[B] C"


# --------------------------------------------------------------------------- #
# normalize / label_matches
# --------------------------------------------------------------------------- #

def test_label_matches_is_case_insensitive():
    assert label_matches("[Crimson Rhythm] Porcelain Smile", "porcelain")


def test_label_matches_on_author_portion():
    # whole-label match: matching the author text counts
    assert label_matches("[Crimson Rhythm] Porcelain Smile", "crimson")


def test_label_matches_is_whitespace_insensitive():
    assert label_matches("Porcelain   Smile", "porcelain smile")


def test_label_matches_returns_false_when_absent():
    assert not label_matches("[Crimson Rhythm] Porcelain Smile", "banana")


def test_normalize_lowercases_and_collapses_whitespace():
    assert normalize("  Foo   BAR ") == "foo bar"


# --------------------------------------------------------------------------- #
# safe_filename
# --------------------------------------------------------------------------- #

def test_safe_filename_author_and_title():
    assert safe_filename("Crimson Rhythm", "Porcelain Smile") == (
        "Crimson Rhythm - Porcelain Smile.mp4")


def test_safe_filename_strips_illegal_chars():
    out = safe_filename("A/B", 'C:"D*?<>|E\\F')
    for ch in '\\/:*?"<>|':
        assert ch not in out
    assert out.endswith(".mp4")


def test_safe_filename_empty_author_has_no_leading_dash():
    assert safe_filename("", "Solo Title") == "Solo Title.mp4"


# --------------------------------------------------------------------------- #
# cover_to_mp4
# --------------------------------------------------------------------------- #

def test_cover_to_mp4_basic():
    assert cover_to_mp4(_BASE + "av1_720p_Foo_cover.jpg") == _BASE + "av1_720p_Foo.mp4"


def test_cover_to_mp4_strips_thumbnail_size_suffix():
    assert cover_to_mp4(_BASE + "av1_1080p_Bar_cover-210x120.jpg") == (
        _BASE + "av1_1080p_Bar.mp4")


def test_cover_to_mp4_collapses_double_dot_when_title_ends_with_dot():
    # title ends with '.', e.g. "I love big breasts."
    assert cover_to_mp4(_BASE + "av1_1080p_Breasts._cover.jpg") == (
        _BASE + "av1_1080p_Breasts.mp4")


@pytest.mark.parametrize("ext", ["jpg", "jpeg", "png", "webp"])
def test_cover_to_mp4_handles_multiple_extensions(ext):
    assert cover_to_mp4(_BASE + f"av1_720p_Baz_cover.{ext}") == _BASE + "av1_720p_Baz.mp4"


def test_cover_to_mp4_non_derivable_returns_empty():
    assert cover_to_mp4(_BASE + "some_random_image.jpg") == ""
    assert cover_to_mp4("") == ""


# --------------------------------------------------------------------------- #
# analyzer.derive.extract_cards
# --------------------------------------------------------------------------- #

from analyzer.crawl import PageResult  # noqa: E402
from analyzer.derive import extract_cards, VideoCard  # noqa: E402

_LISTING = "https://example-site.com/video-category/amv/"


def _card_html(slug: str, label: str, cover_name: str) -> str:
    """One ViewTube-style card: a .video-thumbnail link + an alt-labeled cover."""
    return (
        f'<div class="video-item"><div class="video-thumbnail">'
        f'<a href="/video/{slug}/">'
        f'<img alt="{label}" src="{_BASE}{cover_name}"></a>'
        f'</div><h5><a href="/video/{slug}/">{label}</a></h5></div>'
    )


def _listing_page(cards_html: str) -> PageResult:
    html = (
        "<html><body>"
        '<a href="/video/">Videos</a>'              # bare index, must be ignored
        '<a href="/video-category/amv/">AMV</a>'    # category, must be ignored
        '<a href="/author/someone/">someone</a>'    # author, must be ignored
        + cards_html +
        "</body></html>"
    )
    return PageResult(
        url=_LISTING, success=True, status_code=200,
        html=html, raw_html=html, markdown="",
    )


def test_extract_cards_returns_ordered_videocards():
    page = _listing_page(
        _card_html("haremv-feel", "[HareMV] Feel the Stars", "av1_1080p_HareMV-Feel_cover.jpg")
        + _card_html("crimson-porcelain", "[Crimson Rhythm] Porcelain Smile",
                     "av1_720p_Crimson-Porcelain_cover.jpg")
    )
    cards = extract_cards(page, page=1)
    assert [c.detail_url for c in cards] == [
        "https://example-site.com/video/haremv-feel/",
        "https://example-site.com/video/crimson-porcelain/",
    ]
    assert all(isinstance(c, VideoCard) for c in cards)


def test_extract_cards_pairs_label_and_cover_and_derives_mp4():
    page = _listing_page(
        _card_html("crimson-porcelain", "[Crimson Rhythm] Porcelain Smile",
                   "av1_720p_Crimson-Porcelain_cover.jpg"))
    (card,) = extract_cards(page, page=1)
    assert card.label == "[Crimson Rhythm] Porcelain Smile"
    assert card.author == "Crimson Rhythm"
    assert card.title == "Porcelain Smile"
    assert card.cover_url == _BASE + "av1_720p_Crimson-Porcelain_cover.jpg"
    assert card.mp4_url == _BASE + "av1_720p_Crimson-Porcelain.mp4"


def test_extract_cards_sets_position_and_page():
    page = _listing_page(
        _card_html("a", "[X] A", "av1_720p_A_cover.jpg")
        + _card_html("b", "[Y] B", "av1_720p_B_cover.jpg")
        + _card_html("c", "[Z] C", "av1_720p_C_cover.jpg"))
    cards = extract_cards(page, page=4)
    assert [c.position for c in cards] == [1, 2, 3]
    assert all(c.page == 4 for c in cards)


def test_extract_cards_empty_mp4_when_cover_missing():
    # card whose img has no derivable cover -> mp4_url empty (detail fallback)
    html_card = (
        '<div class="video-thumbnail"><a href="/video/nocover/">'
        '<img alt="[NoCov] Thing" src="https://example-site.com/preloader.gif"></a></div>'
    )
    (card,) = extract_cards(_listing_page(html_card), page=1)
    assert card.detail_url == "https://example-site.com/video/nocover/"
    assert card.mp4_url == ""


def test_extract_cards_ignores_non_video_links():
    # only the three nav links, no cards -> no VideoCards
    assert extract_cards(_listing_page(""), page=1) == []


# --------------------------------------------------------------------------- #
# build_page_url (shared with paginator)
# --------------------------------------------------------------------------- #

from marker_range import build_page_url  # noqa: E402


def test_build_page_url_page_1_is_base():
    assert build_page_url(_LISTING, 1, "{base}page/{n}/") == _LISTING


def test_build_page_url_later_page_uses_template():
    assert build_page_url(_LISTING, 3, "{base}page/{n}/") == (
        "https://example-site.com/video-category/amv/page/3/")


def test_build_page_url_strips_existing_page_suffix():
    started_on = "https://example-site.com/video-category/amv/page/2/"
    assert build_page_url(started_on, 5, "{base}page/{n}/") == (
        "https://example-site.com/video-category/amv/page/5/")


def test_build_page_url_without_template_appends_default():
    # no template configured -> default /page/{n}/ convention
    assert build_page_url(_LISTING, 2, "") == (
        "https://example-site.com/video-category/amv/page/2/")


# --------------------------------------------------------------------------- #
# MarkerRangeDownloader.scan()  (mocked render_page)
# --------------------------------------------------------------------------- #

from unittest import mock  # noqa: E402
from marker_range import MarkerRangeDownloader  # noqa: E402

_CFG = {
    "download_dir": "C:/tmp",
    "marker_scan_max_pages": 50,
    "pagination": {"delay_between_pages": 0},
    "site_profiles": {
        "/video-category/": {
            "video_link_patterns": ["/video/"],
            "pagination_url_template": "{base}page/{n}/",
        }
    },
}


def _pages(*page_labels):
    """Build a {url: PageResult} map for pages of card labels.

    page_labels is a list per page, each a list of (slug, label) tuples.
    Returns an async render_page stub reading from that map.
    """
    url_to_page = {}
    for i, labels in enumerate(page_labels, start=1):
        cards_html = "".join(
            _card_html(slug, label, f"av1_720p_{slug}_cover.jpg")
            for slug, label in labels
        )
        url = build_page_url(_LISTING, i, "{base}page/{n}/")
        url_to_page[url] = _listing_page(cards_html)

    async def fake_render(url, **kwargs):
        if url in url_to_page:
            return url_to_page[url]
        # Beyond defined pages -> an empty listing (no cards).
        return _listing_page("")

    return fake_render


def _downloader():
    return MarkerRangeDownloader(_CFG, log_callback=lambda *a, **k: None)


async def test_scan_marker_on_page1_position3():
    render = _pages([
        ("a", "[X] Alpha"), ("b", "[Y] Bravo"),
        ("c", "[Z] Charlie"), ("d", "[W] Delta")])
    dl = _downloader()
    with mock.patch("marker_range.render_page", render):
        result = await dl.scan(_LISTING, "charlie", max_pages=50)
    assert result.matched
    assert [c.title for c in result.to_download] == ["Alpha", "Bravo"]
    assert result.marker.title == "Charlie"
    assert result.pages_scanned == 1
    assert dl.progress["queued"] == 2


async def test_scan_marker_is_first_card():
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])
    dl = _downloader()
    with mock.patch("marker_range.render_page", render):
        result = await dl.scan(_LISTING, "alpha", max_pages=50)
    assert result.matched
    assert result.to_download == []
    assert result.marker.title == "Alpha"
    assert dl.progress["queued"] == 0


async def test_scan_marker_on_page3_spans_pages():
    render = _pages(
        [("a", "[X] Alpha"), ("b", "[Y] Bravo")],
        [("c", "[Z] Charlie"), ("d", "[W] Delta")],
        [("e", "[V] Echo"), ("f", "[U] Foxtrot")],
    )
    with mock.patch("marker_range.render_page", render):
        result = await _downloader().scan(_LISTING, "echo", max_pages=50)
    assert result.matched
    assert [c.title for c in result.to_download] == [
        "Alpha", "Bravo", "Charlie", "Delta"]
    assert result.pages_scanned == 3


async def test_scan_captures_page_one_first_card():
    render = _pages(
        [('a', '[A] Alpha'), ('b', '[B] Bravo')],
        [('c', '[C] Charlie')],
    )
    with mock.patch('marker_range.render_page', render):
        result = await _downloader().scan(
            _LISTING, 'charlie', max_pages=2)
    assert result.first_card.label == '[A] Alpha'


async def test_scan_no_match_within_cap_downloads_nothing():
    render = _pages([("a", "[X] Alpha")], [("b", "[Y] Bravo")])
    with mock.patch("marker_range.render_page", render):
        result = await _downloader().scan(_LISTING, "nonexistent", max_pages=2)
    assert not result.matched
    assert result.to_download == []
    assert result.reason == "cap_reached"
    assert result.pages_scanned == 2


async def test_scan_stops_on_empty_page():
    # page 1 has cards (no match), page 2 is empty -> stop, not found
    render = _pages([("a", "[X] Alpha")])   # page 2+ auto-empty
    with mock.patch("marker_range.render_page", render):
        result = await _downloader().scan(_LISTING, "zzz", max_pages=50)
    assert not result.matched
    assert result.reason == "empty_page"


async def test_scan_stops_at_first_newest_of_multiple_matches():
    # "amv" appears on page 1 and page 2; newest (page1) wins
    render = _pages(
        [("a", "[X] Alpha"), ("b", "[AMV] Bravo")],
        [("c", "[AMV] Charlie")],
    )
    with mock.patch("marker_range.render_page", render):
        result = await _downloader().scan(_LISTING, "amv", max_pages=50)
    assert result.matched
    assert result.marker.title == "Bravo"
    assert result.pages_scanned == 1


async def test_scan_request_stop_halts():
    render = _pages([("a", "[X] Alpha")], [("b", "[Y] Bravo")])
    dl = _downloader()
    dl.request_stop()
    with mock.patch("marker_range.render_page", render):
        result = await dl.scan(_LISTING, "bravo", max_pages=50)
    assert not result.matched
    assert result.reason == "stopped"


async def test_scan_render_failure_is_not_treated_as_end_of_catalog():
    # A failed render mid-scan must NOT be silently treated as an empty page
    # (which would truncate the range). It should retry, then fail-closed with
    # a distinct reason rather than "empty_page".
    calls = {"n": 0}

    async def flaky_render(url, **kwargs):
        # page 1 ok (no match), page 2 always fails to render
        if "page/2" in url:
            calls["n"] += 1
            return PageResult(url=url, success=False, status_code=None,
                              html="", raw_html="", markdown="", error="boom")
        return _listing_page(_card_html("a", "[X] Alpha", "av1_720p_a_cover.jpg"))

    with mock.patch("marker_range.render_page", flaky_render):
        result = await _downloader().scan(_LISTING, "zzz", max_pages=50)
    assert not result.matched
    assert result.reason == "render_failed"      # not "empty_page"
    assert calls["n"] >= 2                        # retried at least once


def test_scan_uses_config_cap_when_no_override():
    # marker_scan_max_pages from config bounds the scan when max_pages omitted
    dl = MarkerRangeDownloader({"marker_scan_max_pages": 7})
    assert dl._max_pages(None) == 7
    assert dl._max_pages(3) == 3


# --------------------------------------------------------------------------- #
# config DEFAULT_CONFIG cap key
# --------------------------------------------------------------------------- #

def test_default_config_has_marker_scan_max_pages():
    from config import DEFAULT_CONFIG
    assert DEFAULT_CONFIG.get("marker_scan_max_pages") == 50


# --------------------------------------------------------------------------- #
# download() / run()  integration (stubbed YtDlpDownloader)
# --------------------------------------------------------------------------- #

@pytest.fixture
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(marker_range.asyncio, "sleep", mock.AsyncMock())


class _StubDownloader:
    """Records download() calls; returns success unless url in fail_urls."""

    def __init__(self, config, log_callback=None):
        self.config = config
        _StubDownloader.calls = getattr(_StubDownloader, "calls", [])

    async def download(self, url, *, extra_headers=None, cookies=None):
        _StubDownloader.calls.append((url, self.config.get("outtmpl")))
        return url not in _StubDownloader.fail_urls


def _run_downloader(cfg=None):
    return MarkerRangeDownloader(cfg or _CFG, log_callback=lambda *a, **k: None)


def _reset_stub(fail_urls=()):
    _StubDownloader.calls = []
    _StubDownloader.fail_urls = set(fail_urls)


async def test_download_calls_ytdlp_per_card_in_order_with_naming():
    _reset_stub()
    render = _pages([
        ("a", "[X] Alpha"), ("b", "[Y] Bravo"), ("c", "[Z] Charlie")])
    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader):
        scan = await dl.scan(_LISTING, "bravo", max_pages=50)
        summary = await dl.download(scan)
    # Alpha is newer than Bravo; Bravo is the marker and is excluded.
    urls = [c[0] for c in _StubDownloader.calls]
    assert urls == [
        _BASE + "av1_720p_a.mp4",
    ]
    assert _BASE + "av1_720p_b.mp4" not in urls
    # outtmpl carries the "Author - Title.mp4" name
    outtmpls = [os.path.basename(c[1]) for c in _StubDownloader.calls]
    assert outtmpls == ["X - Alpha.mp4"]
    assert summary["completed"] == 1 and summary["failed"] == 0


async def test_download_falls_back_to_detail_when_cover_not_derivable():
    _reset_stub()
    # a card whose img has no cover -> mp4_url empty -> detail fallback
    html_cards = (
        '<div class="video-thumbnail"><a href="/video/nocover/">'
        '<img alt="[NC] NoCover" src="https://example-site.com/preloader.gif"></a></div>'
        + _card_html("marker", "[M] Stop Here", "av1_720p_marker_cover.jpg")
    )

    async def render(url, **kwargs):
        return _listing_page(html_cards)

    async def fake_detail(detail_url):
        return _BASE + "av1_720p_from_detail.mp4"

    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader), \
         mock.patch.object(dl, "_resolve_detail_mp4", fake_detail):
        scan = await dl.scan(_LISTING, "stop here", max_pages=1)
        summary = await dl.download(scan)
    assert _StubDownloader.calls[0][0] == _BASE + "av1_720p_from_detail.mp4"
    assert summary["completed"] == 1


async def test_download_continues_on_per_video_failure(no_retry_delay):
    fail_url = _BASE + "av1_720p_a.mp4"
    _reset_stub(fail_urls=[fail_url])
    render = _pages([
        ("a", "[X] Alpha"), ("b", "[Y] Bravo"), ("c", "[Z] Charlie")])
    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader):
        scan = await dl.scan(_LISTING, "charlie", max_pages=50)
        summary = await dl.download(scan)
    assert [url for url, _ in _StubDownloader.calls] == (
        [fail_url] * 6 + [_BASE + "av1_720p_b.mp4"])
    assert (summary["completed"], summary["failed"], summary["skipped"],
            summary["total"]) == (1, 1, 0, 2)
    (failure,) = summary["failures"]
    assert failure["title"] == "[X] Alpha"
    assert failure["url"] == "https://example-site.com/video/a/"
    assert "download" in failure["reason"].lower()
    assert dl.progress["failed"] == dl.progress["completed"] == 1


@pytest.mark.parametrize("unresolved_attempts", [5, 6])
async def test_run_retries_missing_url_and_continues(unresolved_attempts, no_retry_delay):
    _reset_stub()
    html = (
        _card_html("a", "[X] Alpha", "preloader.gif")
        + _card_html("b", "[Y] Bravo", "av1_720p_b_cover.jpg")
        + _card_html("c", "[Z] Charlie", "av1_720p_c_cover.jpg")
    )

    async def render(url, **kwargs):
        return _listing_page(html)

    detail_url = "https://example-site.com/video/a/"
    recovered_url = _BASE + "av1_720p_from_detail.mp4"
    resolve = mock.AsyncMock(side_effect=[""] * unresolved_attempts + [recovered_url])
    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader), \
         mock.patch.object(dl, "_resolve_detail_mp4", resolve):
        summary = await dl.run(_LISTING, "charlie", max_pages=1)

    assert resolve.await_args_list == [mock.call(detail_url)] * 6
    calls = [url for url, _ in _StubDownloader.calls]
    if unresolved_attempts == 5:
        assert calls == [recovered_url, _BASE + "av1_720p_b.mp4"]
        assert (summary["completed"], summary["failed"]) == (2, 0)
        assert summary["failures"] == []
        assert summary["checkpoint_candidate"] == "[X] Alpha"
    else:
        assert calls == [_BASE + "av1_720p_b.mp4"]
        assert (summary["completed"], summary["failed"]) == (1, 1)
        (failure,) = summary["failures"]
        assert failure["title"] == "[X] Alpha"
        assert failure["url"] == detail_url
        assert "url" in failure["reason"].lower()
        assert summary["checkpoint_candidate"] == "[Y] Bravo"
    assert summary["total"] == 2
    assert summary["skipped"] == 0
    assert dl.progress["completed"] == summary["completed"]
    assert dl.progress["failed"] == summary["failed"]
    assert marker_range.marker_run_is_complete(summary)


async def test_run_retries_false_download_result_until_success(no_retry_delay):
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])
    download = mock.AsyncMock(side_effect=[False] * 5 + [True])
    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader",
                    return_value=mock.Mock(download=download)):
        summary = await dl.run(_LISTING, "bravo")

    assert download.await_args_list == [mock.call(_BASE + "av1_720p_a.mp4")] * 6
    assert (summary["completed"], summary["failed"], summary["skipped"],
            summary["total"]) == (1, 0, 0, 1)
    assert summary["failures"] == []
    assert summary["checkpoint_candidate"] == "[X] Alpha"


async def test_run_with_all_downloads_failed_has_no_checkpoint_candidate(no_retry_delay):
    fail_url = _BASE + "av1_720p_a.mp4"
    _reset_stub(fail_urls=[fail_url])
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader):
        summary = await _run_downloader().run(_LISTING, "bravo")

    assert [url for url, _ in _StubDownloader.calls] == [fail_url] * 6
    assert (summary["completed"], summary["failed"], summary["skipped"],
            summary["total"]) == (0, 1, 0, 1)
    assert summary["checkpoint_candidate"] == ""
    assert not marker_range.marker_run_is_complete(summary)


async def test_run_stopped_after_match_cannot_advance_even_if_last_download_succeeds():
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])
    dl = _run_downloader()

    async def stop_during_download(url):
        dl.request_stop()
        return True

    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader",
                    return_value=mock.Mock(download=stop_during_download)):
        summary = await dl.run(_LISTING, "bravo")

    assert summary["matched"] is True
    assert summary["reason"] == "stopped"
    assert not marker_range.marker_run_is_complete(summary)


async def test_run_with_marker_first_uses_full_marker_label_as_candidate():
    _reset_stub()
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader):
        summary = await _run_downloader().run(_LISTING, "alpha")

    assert _StubDownloader.calls == []
    assert (summary["completed"], summary["failed"], summary["skipped"],
            summary["total"]) == (0, 0, 0, 0)
    assert summary["failures"] == []
    assert summary["checkpoint_candidate"] == "[X] Alpha"
    assert marker_range.marker_run_is_complete(summary)


async def test_unmatched_run_reports_no_checkpoint_candidate():
    render = _pages([('a', '[X] Alpha')])
    dl = _run_downloader()
    with mock.patch('marker_range.render_page', render):
        summary = await dl.run(_LISTING, 'missing', max_pages=1)
    assert summary['checkpoint_candidate'] == ''
    assert summary['failures'] == []


async def test_run_no_match_never_downloads():
    _reset_stub()
    render = _pages([("a", "[X] Alpha")])   # page 2 auto-empty
    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader):
        summary = await dl.run(_LISTING, "nonexistent")
    assert _StubDownloader.calls == []       # fail-closed
    assert summary["matched"] is False
    assert summary["completed"] == 0


async def test_download_escapes_percent_in_title_for_ytdlp():
    # A title with '%' must not be interpreted as a yt-dlp output template field.
    _reset_stub()
    render = _pages([
        ("pure", "[Band] 100% Pure"), ("marker", "[M] Stop Here")])
    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader):
        scan = await dl.scan(_LISTING, "stop here", max_pages=1)
        await dl.download(scan)
    outtmpl = _StubDownloader.calls[0][1]
    # literal percent is escaped to %% so yt-dlp writes "100% Pure.mp4"
    assert "100%% Pure.mp4" in outtmpl
    assert "%(" not in outtmpl.replace("%%", "")   # no stray template field


async def test_run_reports_full_first_label_as_checkpoint_candidate():
    _reset_stub()
    render = _pages([('a', '[X] Alpha'), ('b', '[Y] Bravo')])
    dl = _run_downloader()
    with mock.patch('marker_range.render_page', render), \
         mock.patch('marker_range.YtDlpDownloader', _StubDownloader):
        summary = await dl.run(_LISTING, 'bravo')
    assert summary['checkpoint_candidate'] == '[X] Alpha'


async def test_run_matches_then_downloads():
    _reset_stub()
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])
    dl = _run_downloader()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader):
        summary = await dl.run(_LISTING, "bravo")
    assert summary["matched"] is True
    assert summary["completed"] == 1
    assert [url for url, _ in _StubDownloader.calls] == [
        _BASE + "av1_720p_a.mp4"]


# --------------------------------------------------------------------------- #
# series_downloader CLI --dry-run
# --------------------------------------------------------------------------- #

import argparse  # noqa: E402
import io  # noqa: E402
import contextlib  # noqa: E402


async def test_cli_dry_run_prints_list_and_downloads_nothing():
    _reset_stub()
    import series_downloader
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo"), ("c", "[Z] Charlie")])
    args = argparse.Namespace(url=_LISTING, title="bravo", max_pages=None, dry_run=True)
    buf = io.StringIO()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("marker_range.YtDlpDownloader", _StubDownloader), \
         mock.patch("series_downloader.load_config", lambda: _CFG), \
         contextlib.redirect_stdout(buf):
        rc = await series_downloader._run(args)
    out = buf.getvalue()
    assert rc == 0
    assert "Marker matched" in out
    assert "Alpha" in out
    assert "Y - Bravo" not in out        # marker absent from download list
    assert "Z - Charlie" not in out      # cards after marker also absent
    assert _StubDownloader.calls == []   # dry-run never downloads


async def test_cli_dry_run_reports_not_found():
    _reset_stub()
    import series_downloader
    render = _pages([("a", "[X] Alpha")])   # page 2 auto-empty
    args = argparse.Namespace(url=_LISTING, title="zzz", max_pages=None, dry_run=True)
    buf = io.StringIO()
    with mock.patch("marker_range.render_page", render), \
         mock.patch("series_downloader.load_config", lambda: _CFG), \
         contextlib.redirect_stdout(buf):
        rc = await series_downloader._run(args)
    assert rc == 1
    assert "NOT found" in buf.getvalue()


# --------------------------------------------------------------------------- #
# Filename (non-exact) matching
# --------------------------------------------------------------------------- #

from marker_range import loose_key  # noqa: E402


def test_loose_key_reduces_label_and_filename_to_same_key():
    assert loose_key("[Crimson Rhythm] Smile: Part 2?") == "crimson rhythm smile part 2"
    assert loose_key("Crimson Rhythm - Smile Part 2.mp4") == "crimson rhythm smile part 2"


def test_loose_key_strips_uppercase_extension_and_fullwidth():
    assert loose_key("【Crimson】Smile（Part 2）.MP4") == "crimson smile part 2"


def test_loose_key_keeps_non_latin_letters():
    assert loose_key("[作者] Tiêu đề 2") == "作者 tiêu đề 2"


def test_label_matches_filename_only_when_not_exact():
    label = '[Crimson Rhythm] Smile: Part 2?'
    name = "Crimson Rhythm - Smile Part 2.mp4"
    assert not label_matches(label, name)
    assert label_matches(label, name, exact=False)


def test_label_matches_loose_still_matches_checkpoint_label():
    label = "[Crimson Rhythm] Porcelain Smile"
    assert label_matches(label, label, exact=False)


def test_label_matches_loose_empty_key_never_matches():
    assert not label_matches("[A] B", "[] .mp4", exact=False)


async def test_scan_finds_filename_query_only_when_not_exact():
    render = _pages([
        ("a", "[X] Alpha"), ("b", "[Y] Bravo: Part 2?"), ("c", "[Z] Charlie")])
    query = "Y - Bravo Part 2.mp4"
    with mock.patch("marker_range.render_page", render):
        exact = await _downloader().scan(_LISTING, query, max_pages=1)
        loose = await _downloader().scan(_LISTING, query, max_pages=1, exact=False)
    assert not exact.matched
    assert loose.matched
    assert loose.marker.title == "Bravo: Part 2?"
    assert [c.title for c in loose.to_download] == ["Alpha"]


@pytest.mark.parametrize("exact", [True, False])
async def test_run_summary_reports_exact_match(exact):
    render = _pages([("a", "[X] Alpha")])
    with mock.patch("marker_range.render_page", render):
        summary = await _run_downloader().run(
            _LISTING, "alpha", max_pages=1, exact=exact)
    assert summary["exact_match"] is exact


@pytest.mark.parametrize("label", [
    "[AC/DC] Live: Part2",
    "[Crimson] Smile:Part 2",
    '[Q] "Quoted"?Title',
    "[Crimson Rhythm] Smile: Part 2?",
])
def test_saved_filename_matches_its_card_when_not_exact(label):
    """The file name safe_filename gives a card always matches that card."""
    author, title = split_label(label)
    name = safe_filename(author, title)
    assert label_matches(label, name, exact=False)
