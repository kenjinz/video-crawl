"""Tests for Download up to title (marker_range) on the headless engine.

Pure matching helpers, the checkpoint gate, and MarkerRangeDownloader with a
fake engine session and a fake resolver: no browser, no network, no download.
"""

import pytest

import marker_range
from marker_range import label_matches, normalize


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


# --------------------------------------------------------------------------- #
# MarkerRangeDownloader on the engine (fake session + fake resolver)
# --------------------------------------------------------------------------- #

import argparse  # noqa: E402
import contextlib  # noqa: E402
import io  # noqa: E402
from unittest import mock  # noqa: E402

from analyzer.crawl import PageResult  # noqa: E402
from engine.reader import page_url  # noqa: E402
from engine.resolver import Outcome  # noqa: E402
from marker_range import MarkerRangeDownloader  # noqa: E402

_LISTING = "https://example-site.com/video-category/amv/"
_GENERIC = "https://example-grid.test/latest?sort=new"

_CFG = {
    "download_dir": "C:/tmp",
    "marker_scan_max_pages": 50,
    "pagination": {"delay_between_pages": 0},
    "site_profiles": {
        "default": {"video_link_selector": "", "video_link_patterns": []},
        "/video-category/": {
            "video_link_patterns": ["/video/"],
            "pagination_url_template": "{base}page/{n}/",
        },
    },
}


def _card_html(slug: str, label: str) -> str:
    """One ViewTube-style card: thumbnail link with alt label + title link."""
    return (
        f'<div class="video-item"><div class="video-thumbnail">'
        f'<a href="/video/{slug}/"><img alt="{label}" src="/c/{slug}_cover.jpg"></a>'
        f'</div><h5><a href="/video/{slug}/">{label}</a></h5></div>'
    )


def _listing_page(url: str, cards_html: str) -> PageResult:
    html = (
        "<html><body>"
        '<a href="/video/">Videos</a>'              # bare index, never a card
        '<a href="/video-category/amv/">AMV</a>'    # category, never a card
        '<a href="/author/someone/">someone</a>'    # author, never a card
        + cards_html +
        "</body></html>"
    )
    return PageResult(url=url, success=True, status_code=200,
                      html=html, raw_html=html, markdown="")


def _pages(*page_labels):
    """A render(url) stub serving pages of (slug, label) cards; later pages empty."""
    url_to_page = {}
    for i, labels in enumerate(page_labels, start=1):
        url = page_url(_LISTING, i, "{base}page/{n}/")
        url_to_page[url] = _listing_page(
            url, "".join(_card_html(s, l) for s, l in labels))

    async def render(url):
        return url_to_page.get(url) or _listing_page(url, "")

    return render


def _session(render):
    class _Session:
        def __init__(self, config, log=None):
            self.user_agent = "UA-test"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def render(self, url):
            return await render(url)

        async def click_next(self, n, previous_first_url):
            return None

    return _Session


class _Resolver:
    """Succeeds unless ``plan[detail_url]`` lists outcomes to return first."""

    plan: dict = {}
    fetched: list = []
    on_fetch = None

    def __init__(self, session, config, log, names, downloader_cls=None, **kwargs):
        pass

    async def fetch(self, card):
        _Resolver.fetched.append(card.detail_url)
        if _Resolver.on_fetch:
            _Resolver.on_fetch(card)
        queue = _Resolver.plan.get(card.detail_url)
        if queue:
            return queue.pop(0)
        return Outcome(True, f"{card.text}.mp4", "")


@pytest.fixture(autouse=True)
def _reset_resolver():
    _Resolver.plan, _Resolver.fetched, _Resolver.on_fetch = {}, [], None


@contextlib.contextmanager
def _engine(render):
    with mock.patch("marker_range.EngineSession", _session(render)), \
         mock.patch("marker_range.VideoResolver", _Resolver):
        yield


def _dl(cfg=None):
    return MarkerRangeDownloader(cfg or _CFG, log_callback=lambda *a, **k: None)


def _vid(slug):
    return f"https://example-site.com/video/{slug}/"


async def test_scan_marker_on_page1_position3():
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo"),
                     ("c", "[Z] Charlie"), ("d", "[W] Delta")])
    dl = _dl()
    with _engine(render):
        result = await dl.scan(_LISTING, "charlie", max_pages=50)
    assert result.matched
    assert [c.text for c in result.to_download] == ["[X] Alpha", "[Y] Bravo"]
    assert result.marker.text == "[Z] Charlie"
    assert result.pages_scanned == 1
    assert dl.progress["queued"] == 2


async def test_scan_ignores_index_category_and_author_links():
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        result = await _dl().scan(_LISTING, "bravo", max_pages=1)
    assert [c.detail_url for c in result.to_download] == [_vid("a")]


async def test_scan_marker_is_first_card():
    dl = _dl()
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        result = await dl.scan(_LISTING, "alpha", max_pages=50)
    assert result.matched and result.to_download == []
    assert result.marker.text == "[X] Alpha"
    assert dl.progress["queued"] == 0


async def test_scan_marker_on_page3_spans_pages():
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")],
                    [("c", "[Z] Charlie"), ("d", "[W] Delta")],
                    [("e", "[V] Echo"), ("f", "[U] Foxtrot")])
    with _engine(render):
        result = await _dl().scan(_LISTING, "echo", max_pages=50)
    assert result.matched
    assert [c.text for c in result.to_download] == [
        "[X] Alpha", "[Y] Bravo", "[Z] Charlie", "[W] Delta"]
    assert result.pages_scanned == 3


async def test_scan_captures_page_one_first_card():
    with _engine(_pages([("a", "[A] Alpha"), ("b", "[B] Bravo")], [("c", "[C] Charlie")])):
        result = await _dl().scan(_LISTING, "charlie", max_pages=2)
    assert result.first_card.text == "[A] Alpha"


async def test_scan_no_match_within_cap_downloads_nothing():
    with _engine(_pages([("a", "[X] Alpha")], [("b", "[Y] Bravo")])):
        result = await _dl().scan(_LISTING, "nonexistent", max_pages=2)
    assert not result.matched and result.to_download == []
    assert result.reason == "cap_reached" and result.pages_scanned == 2


async def test_scan_stops_on_empty_page():
    with _engine(_pages([("a", "[X] Alpha")])):
        result = await _dl().scan(_LISTING, "zzz", max_pages=50)
    assert not result.matched and result.reason == "empty_page"


async def test_scan_stops_when_page_repeats():
    page1 = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])

    async def render(url):  # every page serves page 1 again
        return await page1(page_url(_LISTING, 1, "{base}page/{n}/"))

    with _engine(render):
        result = await _dl().scan(_LISTING, "zzz", max_pages=50)
    assert not result.matched
    assert result.reason == "empty_page" and result.pages_scanned == 2


async def test_scan_stops_at_first_newest_of_multiple_matches():
    render = _pages([("a", "[X] Alpha"), ("b", "[AMV] Bravo")], [("c", "[AMV] Charlie")])
    with _engine(render):
        result = await _dl().scan(_LISTING, "amv", max_pages=50)
    assert result.matched and result.marker.text == "[AMV] Bravo"
    assert result.pages_scanned == 1


async def test_scan_request_stop_halts():
    dl = _dl()
    dl.request_stop()
    with _engine(_pages([("a", "[X] Alpha")], [("b", "[Y] Bravo")])):
        result = await dl.scan(_LISTING, "bravo", max_pages=50)
    assert not result.matched and result.reason == "stopped"


async def test_stop_during_scan_downloads_nothing():
    dl = _dl()
    page1 = _pages([("a", "[X] Alpha")], [("b", "[Y] Bravo")])

    async def render(url):
        if "page/2" in url:
            dl.request_stop()
        return await page1(url)

    with _engine(render):
        summary = await dl.run(_LISTING, "bravo")
    assert summary["reason"] == "stopped" and _Resolver.fetched == []
    assert not marker_range.marker_run_is_complete(summary)


async def test_scan_render_failure_is_not_treated_as_end_of_catalog():
    calls = {"n": 0}
    page1 = _pages([("a", "[X] Alpha")])

    async def flaky(url):
        if "page/2" in url:
            calls["n"] += 1
            return PageResult(url=url, success=False, status_code=None,
                              html="", raw_html="", markdown="", error="boom")
        return await page1(url)

    with _engine(flaky):
        result = await _dl().scan(_LISTING, "zzz", max_pages=50)
    assert not result.matched
    assert result.reason == "render_failed" and calls["n"] >= 2


async def test_unknown_site_downloads_nothing():
    async def render(url):
        html = '<html><body><a href="/about">About</a><a href="/contact">C</a></body></html>'
        return PageResult(url=url, success=True, status_code=200, html=html,
                          raw_html=html, markdown="")

    with _engine(render):
        summary = await _dl().run("https://example-unknown.test/", "anything")
    assert summary["matched"] is False and summary["reason"] == "not_understood"
    assert _Resolver.fetched == []


async def test_scan_matches_card_text_on_generic_site():
    from tests.engine_fakes import fixture_page

    async def render(url):
        return fixture_page("grid/list.html", url)

    with _engine(render):
        result = await _dl().scan(_GENERIC, "late tram", max_pages=1)
    assert result.matched
    assert [c.text for c in result.to_download] == ["Blue Hour: A Walk", "Tin Roof"]


async def test_scan_matches_viewtube_alt_text_and_existing_checkpoint():
    # A checkpoint saved by the old version is the full "[Author] Title" alt.
    from config import DEFAULT_CONFIG
    from tests.engine_fakes import fixture_page
    url = "https://example-site.com/video-category/demo/"

    async def render(u):
        return fixture_page("viewtube/list1.html", u)

    cfg = dict(DEFAULT_CONFIG, pagination={"delay_between_pages": 0})
    with _engine(render):
        result = await _dl(cfg).scan(url, "[Mira Sol] Glass Orchard", max_pages=1)
    assert result.matched
    assert [c.text for c in result.to_download] == [
        "[Mira Sol] Rainy Harbor", "[Ode Vance] Paper Lanterns"]


async def test_pasted_filename_translates_to_card_text():
    import config as cfg_mod
    cfg = dict(_CFG)
    cfg_mod.record_downloads(cfg, _LISTING, [(loose_key("Bravo Title (2).mp4"), "[Y] Bravo")])
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        summary = await _dl(cfg).run(_LISTING, "Bravo Title (2).mp4")
    assert summary["matched"] is True
    assert _Resolver.fetched == [_vid("a")]


def test_scan_uses_config_cap_when_no_override():
    dl = MarkerRangeDownloader({"marker_scan_max_pages": 7})
    assert dl._max_pages(None) == 7
    assert dl._max_pages(3) == 3


def test_default_config_has_marker_scan_max_pages():
    from config import DEFAULT_CONFIG
    assert DEFAULT_CONFIG.get("marker_scan_max_pages") == 50


async def test_run_matches_then_downloads_newest_first():
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo"), ("c", "[Z] Charlie")])):
        summary = await _dl().run(_LISTING, "charlie")
    assert summary["matched"] is True and summary["completed"] == 2
    assert _Resolver.fetched == [_vid("a"), _vid("b")]
    assert summary["checkpoint_candidate"] == "[X] Alpha"


async def test_summary_has_downloads_pairs():
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        summary = await _dl().run(_LISTING, "bravo")
    assert summary["downloads"] == [{"filename": "[X] Alpha.mp4", "card_text": "[X] Alpha"}]


async def test_download_continues_on_per_video_failure():
    _Resolver.plan = {_vid("a"): [Outcome(False, "", "Download failed")] * 6}
    dl = _dl()
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo"), ("c", "[Z] Charlie")])):
        summary = await dl.run(_LISTING, "charlie")
    assert _Resolver.fetched == [_vid("a")] * 6 + [_vid("b")]
    assert (summary["completed"], summary["failed"], summary["skipped"],
            summary["total"]) == (1, 1, 0, 2)
    (failure,) = summary["failures"]
    assert failure == {"title": "[X] Alpha", "reason": "Download failed", "url": _vid("a")}
    assert summary["checkpoint_candidate"] == "[Y] Bravo"
    assert dl.progress["failed"] == dl.progress["completed"] == 1
    assert marker_range.marker_run_is_complete(summary)


@pytest.mark.parametrize("failures_first", [5, 6])
async def test_run_retries_each_video_six_times(failures_first):
    _Resolver.plan = {_vid("a"): [Outcome(False, "", "Could not resolve a video URL")]
                      * failures_first}
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        summary = await _dl().run(_LISTING, "bravo")
    if failures_first == 5:
        assert (summary["completed"], summary["failed"]) == (1, 0)
        assert summary["checkpoint_candidate"] == "[X] Alpha"
    else:
        assert (summary["completed"], summary["failed"]) == (0, 1)
        assert summary["checkpoint_candidate"] == ""
        assert not marker_range.marker_run_is_complete(summary)
    assert len(_Resolver.fetched) == 6


async def test_run_stopped_after_match_cannot_advance_even_if_last_download_succeeds():
    dl = _dl()
    _Resolver.on_fetch = lambda card: dl.request_stop()
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        summary = await dl.run(_LISTING, "bravo")
    assert summary["matched"] is True and summary["reason"] == "stopped"
    assert not marker_range.marker_run_is_complete(summary)


async def test_run_with_marker_first_uses_full_marker_label_as_candidate():
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        summary = await _dl().run(_LISTING, "alpha")
    assert _Resolver.fetched == []
    assert (summary["completed"], summary["failed"], summary["skipped"],
            summary["total"]) == (0, 0, 0, 0)
    assert summary["checkpoint_candidate"] == "[X] Alpha"
    assert marker_range.marker_run_is_complete(summary)


def _watched_card_html(slug, label):
    return _card_html(slug, label).replace("<a href=", '<a data-is-watched="1" href=')


async def test_watched_marker_ends_scan_after_mixed_predecessors():
    async def render(url):
        return _listing_page(url, "".join([
            _watched_card_html("alpha", "Alpha"),
            _card_html("bravo", "Bravo"),
            _card_html("charlie", "Charlie"),
            _watched_card_html("marker", "Marker Title"),
            _card_html("older", "Older"),
        ]))

    dl = _dl()
    with _engine(render):
        scan = await dl.scan(_LISTING, "Marker Title", max_pages=1)
        assert scan.matched and scan.marker.watched
        assert [card.text for card in scan.to_download] == ["Bravo", "Charlie"]
        assert scan.watched_skipped == 1
        result = await dl.download(scan)

    assert _Resolver.fetched == [_vid("bravo"), _vid("charlie")]
    assert (result["total"], result["completed"], result["failed"], result["skipped"]) == (
        2, 2, 0, 0,
    )
    assert result["watched_skipped"] == 1
    assert result["checkpoint_candidate"] == "Bravo"
    assert marker_range.marker_run_is_complete(result)


@pytest.mark.parametrize("predecessor,stop,expected_candidate", [
    (False, False, "Marker Title"),
    (True, False, ""),
    (True, True, ""),
    (False, True, ""),
])
async def test_watched_marker_with_empty_queue_respects_checkpoint_guards(
    predecessor, stop, expected_candidate,
):
    async def render(url):
        before = _watched_card_html("alpha", "Alpha") if predecessor else ""
        return _listing_page(url, before + _watched_card_html("marker", "Marker Title"))

    dl = _dl()
    with _engine(render):
        scan = await dl.scan(_LISTING, "Marker Title", max_pages=1)
        assert scan.matched and scan.to_download == []
        if stop:
            dl.request_stop()
        result = await dl.download(scan)

    assert _Resolver.fetched == []
    assert result["reason"] == ("stopped" if stop else "matched")
    assert result["total"] == result["skipped"] == 0
    assert result["watched_skipped"] == int(predecessor)
    assert result["checkpoint_candidate"] == expected_candidate
    assert marker_range.marker_run_is_complete(result) is bool(expected_candidate)


async def test_unmatched_run_reports_no_checkpoint_candidate():
    with _engine(_pages([("a", "[X] Alpha")])):
        summary = await _dl().run(_LISTING, "missing", max_pages=1)
    assert summary["checkpoint_candidate"] == "" and summary["failures"] == []
    assert _Resolver.fetched == []


async def test_scan_finds_filename_query_only_when_not_exact():
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo: Part 2?"), ("c", "[Z] Charlie")])
    query = "Y - Bravo Part 2.mp4"
    with _engine(render):
        exact = await _dl().scan(_LISTING, query, max_pages=1)
        loose = await _dl().scan(_LISTING, query, max_pages=1, exact=False)
    assert not exact.matched
    assert loose.matched and loose.marker.text == "[Y] Bravo: Part 2?"


@pytest.mark.parametrize("exact", [True, False])
async def test_run_summary_reports_exact_match(exact):
    with _engine(_pages([("a", "[X] Alpha")])):
        summary = await _dl().run(_LISTING, "alpha", max_pages=1, exact=exact)
    assert summary["exact_match"] is exact


async def test_cli_dry_run_prints_list_and_downloads_nothing():
    import series_downloader
    args = argparse.Namespace(url=_LISTING, title="bravo", max_pages=None, dry_run=True)
    buf = io.StringIO()
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo"), ("c", "[Z] Charlie")])), \
         mock.patch("series_downloader.load_config", lambda: _CFG), \
         contextlib.redirect_stdout(buf):
        rc = await series_downloader._run(args)
    out = buf.getvalue()
    assert rc == 0 and "Marker matched" in out
    assert "[X] Alpha" in out and "[Z] Charlie" not in out.split("Would download")[1]
    assert _Resolver.fetched == []


async def test_cli_dry_run_reports_not_found():
    import series_downloader
    args = argparse.Namespace(url=_LISTING, title="zzz", max_pages=None, dry_run=True)
    buf = io.StringIO()
    with _engine(_pages([("a", "[X] Alpha")])), \
         mock.patch("series_downloader.load_config", lambda: _CFG), \
         contextlib.redirect_stdout(buf):
        rc = await series_downloader._run(args)
    assert rc == 1 and "NOT found" in buf.getvalue()


async def test_scan_skips_card_already_seen_on_earlier_page():
    # A new upload shifts page 1's last card onto page 2.
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")],
                    [("b", "[Y] Bravo"), ("c", "[Z] Charlie"), ("m", "[M] Marker")])
    with _engine(render):
        result = await _dl().scan(_LISTING, "Marker", max_pages=50)
    assert result.matched
    assert [c.detail_url for c in result.to_download] == [_vid("a"), _vid("b"), _vid("c")]


# --- Sign-in wall: a signed scan fails closed without a download -------------

_SIGNED_CFG = dict(_CFG, signin_origins=["https://example-site.com"])


def _login_form(url):
    html = ('<html><body><form action="/login">'
            '<input type="password" name="p"></form></body></html>')
    return PageResult(url=url, success=True, status_code=200, html=html,
                      raw_html=html, markdown="")


async def test_scan_signin_wall_fails_closed():
    async def render(url):
        return _login_form(url)

    with _engine(render):
        summary = await _dl(_SIGNED_CFG).run(_LISTING, "anything")
    assert summary["matched"] is False
    assert summary["reason"] == "signin_required"
    assert _Resolver.fetched == []
    assert not marker_range.marker_run_is_complete(summary)


async def test_public_scan_wall_keeps_normal_failure():
    async def render(url):
        return _login_form(url)

    with _engine(render):
        summary = await _dl(_CFG).run(_LISTING, "anything")
    assert summary["reason"] != "signin_required"
    assert summary["matched"] is False
    assert _Resolver.fetched == []


async def test_wall_in_download_sets_signin_required_and_stops_retries():
    from engine.signin import SignInWallError
    calls = []

    def raise_wall(card):
        calls.append(card.detail_url)
        raise SignInWallError("This site requires sign-in. ...")

    _Resolver.on_fetch = raise_wall
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        summary = await _dl(_SIGNED_CFG).run(_LISTING, "bravo")
    assert summary["reason"] == "signin_required"
    assert summary["completed"] == 0
    assert len(calls) == 1                 # no six-retry loop on a wall
    assert not marker_range.marker_run_is_complete(summary)


async def test_signed_download_failure_redacts_detail_url():
    # A signed job's Activity output never carries the full video detail URL
    # (which can embed tokens): the failed-video line redacts it to the origin.
    from engine import site_profile
    logs = []
    cfg = dict(_SIGNED_CFG,
               **{site_profile.RUNTIME_ORIGIN_KEY: "https://example-site.com"})
    _Resolver.plan = {_vid("a"): [Outcome(False, "", "Download failed")] * 6}
    dl = MarkerRangeDownloader(cfg, log_callback=logs.append)
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        summary = await dl.run(_LISTING, "bravo")
    assert summary["failed"] == 1
    assert not any(_vid("a") in line for line in logs)


def _dl_events(cfg=None):
    events = []
    dl = MarkerRangeDownloader(cfg or _CFG, log_callback=lambda *a, **k: None,
                               on_progress=events.append)
    return dl, events


def _states(events):
    return [(e["id"], e["state"]) for e in events if e["kind"] == "video"]


async def test_marker_emits_page_groups_from_card_pages():
    dl, events = _dl_events()
    render = _pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")], [("c", "[Z] Charlie"),
                                                                ("d", "[W] Delta")])
    with _engine(render):
        await dl.run(_LISTING, "delta")
    pages = [e for e in events if e["kind"] == "page"]
    assert [e["page"] for e in pages] == [1, 2]
    assert all(e["pages_total"] is None and e["watched"] == 0 for e in pages)
    assert [v["id"] for v in pages[0]["videos"]] == [(1, 1), (1, 2)]
    assert [v["id"] for v in pages[1]["videos"]] == [(2, 1)]


async def test_marker_retry_emits_one_active_and_final_state():
    _Resolver.plan = {_vid("a"): [Outcome(False, "", "Download failed")] * 2}
    dl, events = _dl_events()
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        await dl.run(_LISTING, "bravo")
    assert len(_Resolver.fetched) == 3
    assert _states(events) == [((1, 1), "active"), ((1, 1), "done")]


async def test_marker_exhausted_retries_emit_failed_once():
    _Resolver.plan = {_vid("a"): [Outcome(False, "", "Download failed")] * 6}
    dl, events = _dl_events()
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        await dl.run(_LISTING, "bravo")
    assert _states(events) == [((1, 1), "active"), ((1, 1), "failed")]


async def test_marker_stop_emits_skipped_for_rest():
    dl, events = _dl_events()
    _Resolver.on_fetch = lambda card: dl.request_stop()
    _Resolver.plan = {_vid("a"): [Outcome(False, "", "Download failed")] * 6}
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo"), ("c", "[Z] Charlie")])):
        await dl.run(_LISTING, "charlie")
    assert _states(events) == [
        ((1, 1), "active"), ((1, 1), "skipped"), ((1, 2), "skipped")]


async def test_marker_percent_callback_only_when_progress_set():
    seen = []

    class _Capturing(_Resolver):
        def __init__(self, *a, **kw):
            seen.append(kw)

    dl, events = _dl_events()
    with mock.patch("marker_range.EngineSession", _session(_pages([("a", "[X] A"), ("b", "[Y] B")]))), \
            mock.patch("marker_range.VideoResolver", _Capturing):
        await dl.run(_LISTING, "b")
        await _dl().run(_LISTING, "b")
    assert "on_percent" in seen[0] and "on_percent" not in seen[1]
    seen[0]["on_percent"](42.0)
    assert events[-1] == {"kind": "percent", "id": (1, 1), "percent": 42.0}


async def test_marker_blank_card_text_falls_back_to_video_position(monkeypatch):
    import dataclasses
    real = marker_range.read_cards
    monkeypatch.setattr(marker_range, "read_cards", lambda *a: [
        dataclasses.replace(c, text="" if "Alpha" in c.text else c.text)
        for c in real(*a)])
    dl, events = _dl_events()
    with _engine(_pages([("a", "[X] Alpha"), ("b", "[Y] Bravo")])):
        await dl.run(_LISTING, "bravo")
    page = next(e for e in events if e["kind"] == "page")
    assert [v["title"] for v in page["videos"]] == ["Video 1"]


@pytest.mark.parametrize("exact", [True, False])
async def test_verified_first_listing_preserves_marker_exactness(exact):
    labels = [("a", "[X] Alpha"), ("b", "[Y] Bravo")]
    first = await _pages(labels)(_LISTING)
    rendered = []

    async def render(url):
        rendered.append(url)
        return _listing_page(url, "")

    with _engine(render):
        async with marker_range.EngineSession(_CFG) as borrowed:
            runner = MarkerRangeDownloader(_CFG, session=borrowed, first_page=first)
            result = await runner.run(_LISTING, "Y Bravo.mp4", max_pages=1, exact=exact)

    assert rendered == []
    assert result["exact_match"] is exact
    assert result["matched"] is not exact
    assert _Resolver.fetched == ([] if exact else [_vid("a")])
