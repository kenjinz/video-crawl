"""engine.page_range: Page range on the headless engine (spec Modes, G8)."""

import copy
from urllib.parse import urljoin

import pytest
from bs4 import BeautifulSoup

from analyzer.crawl import PageResult
from config import DEFAULT_CONFIG
from engine.page_range import PageRangeRun
from tests.engine_fakes import FakeResolver, FakeSession, fixture_page
from ui.logic import VIDEO_STARTED

GRID = "http://127.0.0.1:8000/latest?sort=new"
GRID_P2 = "http://127.0.0.1:8000/latest?sort=new&page=2"
GRID_P3 = "http://127.0.0.1:8000/latest?sort=new&page=3"
CLICK = "http://127.0.0.1:8000/clickpager/list.html"
UNKNOWN = "http://127.0.0.1:8000/"


def run_config(start=1, end=1):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["pagination"].update(enabled=start > 1 or end > 1, start_page=start,
                             end_page=end, delay_between_pages=0)
    cfg["timeout_between_videos"] = 0
    return cfg


async def run(cfg, url, logs=None):
    log = (logs.append if logs is not None else (lambda _m: None))
    runner = PageRangeRun(cfg, log, session_cls=FakeSession, resolver_cls=FakeResolver)
    return runner, await runner.run(url)


@pytest.fixture(autouse=True)
def _reset():
    FakeResolver.reset()
    FakeSession.reset({})


async def test_range_downloads_pages_from_to_with_template():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list_p2.html", GRID_P2)})
    _, results = await run(run_config(1, 2), GRID)
    assert results["pages_processed"] == 2
    assert results["videos_found"] == 5
    assert [c.text for c in FakeResolver.fetched] == [
        "Blue Hour: A Walk", "Tin Roof", "Late Tram", "Cold Spring", "Red Kite"]
    assert len(results["downloaded"]) == 5 and results["failed"] == []
    assert FakeSession.closed


def _watch_grid_cards(page, *slugs):
    html = page.raw_html
    for slug in slugs:
        href = f'href="/watch/{slug}"'
        assert href in html
        html = html.replace(href, f'data-watched="true" {href}')
    page.html = page.raw_html = html
    return page


async def test_watched_first_card_does_not_start_or_supply_the_checkpoint():
    first = _watch_grid_cards(fixture_page("grid/list.html", GRID), "blue-hour")
    FakeSession.reset({GRID: first})
    logs = []
    _, results = await run(run_config(), GRID, logs)
    assert [c.text for c in FakeResolver.fetched] == ["Tin Roof", "Late Tram"]
    assert results["videos_found"] == 3
    assert results["watched_skipped"] == 1
    assert results["skipped"] == results["failed"] == []
    assert results["checkpoint_candidate"] == "Tin Roof"
    assert [line for line in logs if VIDEO_STARTED.fullmatch(line)] == [
        "\n--- Video 1/2 ---", "\n--- Video 2/2 ---",
    ]


async def test_watched_only_first_page_still_paginates_and_tracks_seen_cards():
    first = _watch_grid_cards(fixture_page("grid/list.html", GRID),
                             "blue-hour", "tin-roof", "late-tram")
    second = fixture_page("grid/list_p2_shifted.html", GRID_P2)
    FakeSession.reset({GRID: first, GRID_P2: second})
    logs = []
    _, results = await run(run_config(1, 2), GRID, logs)
    assert FakeSession.rendered == [GRID, GRID_P2]
    assert [c.text for c in FakeResolver.fetched] == ["Cold Spring", "Red Kite"]
    assert results["pages_processed"] == 2
    assert results["videos_found"] == 5
    assert results["watched_skipped"] == 3
    assert results["checkpoint_candidate"] == ""
    assert "No video links found on this page." not in logs
    assert len([line for line in logs if VIDEO_STARTED.fullmatch(line)]) == 2


async def test_stop_leaves_only_eligible_cards_unfinished():
    first = _watch_grid_cards(fixture_page("grid/list.html", GRID), "tin-roof")
    FakeSession.reset({GRID: first})
    runner = PageRangeRun(run_config(), lambda _m: None,
                          session_cls=FakeSession, resolver_cls=FakeResolver)
    FakeResolver.on_fetch = lambda card: runner.request_stop()
    results = await runner.run(GRID)
    assert [c.text for c in FakeResolver.fetched] == ["Blue Hour: A Walk"]
    assert results["videos_found"] == 3
    assert results["watched_skipped"] == 1
    assert results["skipped"] == [urljoin(GRID, "/watch/late-tram")]
    assert results["checkpoint_candidate"] == ""


async def test_range_starts_at_from_page():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list_p2.html", GRID_P2)})
    _, results = await run(run_config(2, 2), GRID)
    assert [c.text for c in FakeResolver.fetched] == ["Cold Spring", "Red Kite"]
    assert results["pages_processed"] == 1


@pytest.mark.parametrize("start,end", [(1, 1), (2, 2), (1, 2)])
async def test_model_range_downloads_only_requested_video_grid(start, end):
    listing = "https://video.example.test/model/test-creator/videos?o=cm"
    second = f"{listing}&page=2"

    def model_page(url, first):
        videos = "".join(
            f'<li class="videoBox"><a href="/view_video.php?viewkey=ph{i}">Video {i}</a></li>'
            for i in range(first, first + 40)
        )
        html = f"""
            <header><a href="/model/test-creator">Creator</a></header>
            <ul id="mostRecentVideosSection">{videos}</ul>
            <a href="{second}">2</a>
            <aside><div class="videoBox"><a href="/view_video.php?viewkey=ph999">
                Suggested video</a></div></aside>
        """
        links = [{"href": urljoin(url, a["href"])}
                 for a in BeautifulSoup(html, "html.parser").find_all("a", href=True)]
        return PageResult(url, True, 200, html, html, "", internal_links=links)

    FakeSession.reset({listing: model_page(listing, 1), second: model_page(second, 41)})
    _, results = await run(run_config(start, end), listing)

    assert FakeSession.rendered == ([listing] if end == 1 else [listing, second])
    assert results["pages_processed"] == end - start + 1
    assert [card.text for card in FakeResolver.fetched] == [
        f"Video {i}" for i in range((start - 1) * 40 + 1, end * 40 + 1)]


async def test_click_pagination_reaches_page_2():
    p2 = fixture_page("clickpager/list.html", CLICK)
    p2.raw_html = p2.html = p2.raw_html.replace("amber-field", "iron-bridge").replace(
        "Amber Field", "Iron Bridge").replace("still-water", "low-tide").replace(
        "Still Water", "Low Tide")
    FakeSession.reset({CLICK: fixture_page("clickpager/list.html", CLICK)}, clicks={2: p2})
    _, results = await run(run_config(2, 2), CLICK)
    assert [c.text for c in FakeResolver.fetched] == ["Iron Bridge", "Low Tide"]


async def test_unknown_site_downloads_nothing():
    FakeSession.reset({UNKNOWN: fixture_page("unknown/list.html", UNKNOWN)})
    logs = []
    _, results = await run(run_config(1, 1), UNKNOWN, logs)
    assert results["pages_processed"] == 0 and FakeResolver.fetched == []
    assert "Could not understand this site — downloading nothing." in logs


async def test_unreachable_from_page_downloads_nothing():
    # No page 3 exists: From=3 must download nothing, not page 1.
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    logs = []
    _, results = await run(run_config(3, 4), GRID, logs)
    assert results["pages_processed"] == 0 and FakeResolver.fetched == []
    assert "ERROR: Could not reach page 3 — downloading nothing." in logs


async def test_later_unreachable_page_keeps_earlier_downloads():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list_p2.html", GRID_P2)})
    _, results = await run(run_config(1, 3), GRID)
    assert results["pages_processed"] == 2
    assert len(results["downloaded"]) == 5


async def test_repeated_page_stops_range():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list.html", GRID_P2)})
    logs = []
    _, results = await run(run_config(1, 2), GRID, logs)
    assert results["pages_processed"] == 1
    assert len(FakeResolver.fetched) == 3
    assert any("repeats page 1" in line for line in logs)


async def test_stop_marks_rest_skipped():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    runner = PageRangeRun(run_config(1, 1), lambda _m: None,
                          session_cls=FakeSession, resolver_cls=FakeResolver)
    FakeResolver.on_fetch = lambda card: runner.request_stop()
    results = await runner.run(GRID)
    assert len(results["downloaded"]) == 1
    assert len(results["skipped"]) == 2


async def test_logs_video_started_lines():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    logs = []
    await run(run_config(1, 1), GRID, logs)
    started = [line for line in logs if VIDEO_STARTED.fullmatch(line)]
    assert started == ["\n--- Video 1/3 ---", "\n--- Video 2/3 ---", "\n--- Video 3/3 ---"]


async def test_results_include_downloads_pairs():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    FakeResolver.reset(fail={"http://127.0.0.1:8000/watch/tin-roof"})
    _, results = await run(run_config(1, 1), GRID)
    assert results["downloads"] == [
        {"filename": "Blue Hour: A Walk.mp4", "card_text": "Blue Hour: A Walk"},
        {"filename": "Late Tram.mp4", "card_text": "Late Tram"}]
    assert results["failed"] == ["http://127.0.0.1:8000/watch/tin-roof"]


async def test_wrong_template_with_from_2_downloads_nothing():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list.html", GRID_P2),
                       GRID_P3: fixture_page("grid/list.html", GRID_P3)})
    logs = []
    _, results = await run(run_config(2, 3), GRID, logs)
    assert FakeResolver.fetched == []
    assert results["pages_processed"] == 0
    assert any("repeats page 1" in line for line in logs)


async def test_card_shifted_onto_next_page_is_not_downloaded_twice():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list_p2_shifted.html", GRID_P2)})
    _, results = await run(run_config(1, 2), GRID)
    assert [c.text for c in FakeResolver.fetched] == [
        "Blue Hour: A Walk", "Tin Roof", "Late Tram", "Cold Spring", "Red Kite"]
    assert results["pages_processed"] == 2


async def test_stop_while_clicking_to_from_page_stops_quickly():
    p2 = fixture_page("clickpager/list.html", CLICK)
    p2.raw_html = p2.html = p2.raw_html.replace("amber-field", "iron-bridge")
    FakeSession.reset({CLICK: fixture_page("clickpager/list.html", CLICK)},
                      clicks={2: p2, 3: p2, 4: p2})
    clicked = []
    runner = PageRangeRun(run_config(4, 4), lambda _m: None,
                          session_cls=FakeSession, resolver_cls=FakeResolver)

    def on_click(n):
        clicked.append(n)
        runner.request_stop()

    FakeSession.on_click = on_click
    results = await runner.run(CLICK)
    assert clicked == [2]
    assert FakeResolver.fetched == [] and results["pages_processed"] == 0


# --- Title point (checkpoint) after a complete run ----------------------------

async def test_complete_run_from_page_1_offers_newest_title_as_checkpoint():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list_p2.html", GRID_P2)})
    _, results = await run(run_config(1, 2), GRID)
    assert results["checkpoint_candidate"] == "Blue Hour: A Walk"


async def test_no_checkpoint_when_a_video_failed():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    FakeResolver.reset(fail={"http://127.0.0.1:8000/watch/late-tram"})
    _, results = await run(run_config(1, 1), GRID)
    assert results["checkpoint_candidate"] == ""


async def test_no_checkpoint_when_stopped():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    runner = PageRangeRun(run_config(1, 1), lambda _m: None,
                          session_cls=FakeSession, resolver_cls=FakeResolver)
    FakeResolver.on_fetch = lambda card: runner.request_stop()
    results = await runner.run(GRID)
    assert results["checkpoint_candidate"] == ""


async def test_no_checkpoint_when_range_starts_after_page_1():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list_p2.html", GRID_P2)})
    _, results = await run(run_config(2, 2), GRID)
    assert len(results["downloaded"]) == 2
    assert results["checkpoint_candidate"] == ""


# --- Sign-in wall: a signed job fails closed with sign-in guidance -----------

GRID_ORIGIN = "http://127.0.0.1:8000"
LOGIN_FORM_HTML = ('<html><body><form action="/login">'
                   '<input type="password" name="p"></form></body></html>')


def _signed_run_config(start=1, end=1):
    cfg = run_config(start, end)
    cfg["signin_origins"] = [GRID_ORIGIN]
    return cfg


def _wall_page(url):
    return PageResult(url=url, success=False, status_code=401, html="",
                      raw_html="", markdown="", error="HTTP 401")


def _login_form_page(url):
    return PageResult(url=url, success=True, status_code=200, html=LOGIN_FORM_HTML,
                      raw_html=LOGIN_FORM_HTML, markdown="", internal_links=[])


async def test_signed_run_401_wall_downloads_nothing_with_guidance():
    FakeSession.reset({GRID: _wall_page(GRID)})
    logs = []
    _, results = await run(_signed_run_config(1, 1), GRID, logs)
    assert results.get("signin_required") is True
    assert results["downloaded"] == [] and results["failed"] == []
    assert results["checkpoint_candidate"] == ""
    assert FakeResolver.fetched == []
    assert any("requires sign-in" in line for line in logs)


async def test_signed_run_login_form_wall_detected_before_analysis():
    FakeSession.reset({GRID: _login_form_page(GRID)})
    logs = []
    _, results = await run(_signed_run_config(1, 1), GRID, logs)
    assert results.get("signin_required") is True
    assert results["checkpoint_candidate"] == ""
    assert FakeResolver.fetched == []
    assert any("requires sign-in" in line for line in logs)


async def test_public_run_wall_keeps_generic_failure():
    FakeSession.reset({GRID: _wall_page(GRID)})
    logs = []
    _, results = await run(run_config(1, 1), GRID, logs)
    assert not results.get("signin_required")
    assert FakeResolver.fetched == []
    assert not any("requires sign-in" in line for line in logs)


async def test_wall_from_resolver_sets_signin_required_and_blocks_checkpoint():
    # A confirmed wall raised while resolving one video is not one failed
    # video: it ends the run with guidance and blocks the checkpoint.
    from engine.signin import SignInWallError
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})

    def raise_wall(_card):
        raise SignInWallError("This site requires sign-in. ...")

    FakeResolver.on_fetch = raise_wall
    logs = []
    _, results = await run(_signed_run_config(1, 1), GRID, logs)
    assert results.get("signin_required") is True
    assert results["downloaded"] == []
    assert results["checkpoint_candidate"] == ""
    assert any("requires sign-in" in line for line in logs)


async def test_generic_resolver_error_is_still_a_per_video_failure():
    # Only the distinct SignInWallError ends the run; other errors stay local
    # so one broken video never ends a run.
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})

    def raise_generic(_card):
        raise RuntimeError("boom")

    FakeResolver.on_fetch = raise_generic
    _, results = await run(_signed_run_config(1, 1), GRID)
    assert not results.get("signin_required")
    assert len(results["failed"]) == 3
    assert results["pages_processed"] == 1


# --- progress events ---------------------------------------------------------

async def run_events(cfg, url, logs=None, stop_on_fetch=False):
    events = []
    log = (logs.append if logs is not None else (lambda _m: None))
    runner = PageRangeRun(cfg, log, session_cls=FakeSession, resolver_cls=FakeResolver,
                          on_progress=events.append)
    if stop_on_fetch:
        FakeResolver.on_fetch = lambda card: runner.request_stop()
    return events, await runner.run(url)


def _video_states(events):
    return [(e["id"], e["state"]) for e in events if e["kind"] == "video"]


async def test_page_range_emits_page_then_active_done_per_card():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    events, _ = await run_events(run_config(1, 1), GRID)
    assert events[0]["kind"] == "page"
    assert events[0]["pages_total"] == 1 and events[0]["page"] == 1
    ids = [v["id"] for v in events[0]["videos"]]
    assert ids == [(1, 1), (1, 2), (1, 3)]
    assert events[0]["videos"][0]["title"] == "Blue Hour: A Walk"
    assert _video_states(events) == [
        ((1, 1), "active"), ((1, 1), "done"), ((1, 2), "active"), ((1, 2), "done"),
        ((1, 3), "active"), ((1, 3), "done")]


async def test_page_range_failed_card_emits_failed():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    FakeResolver.reset(fail={urljoin(GRID, "/watch/tin-roof")})
    events, _ = await run_events(run_config(), GRID)
    assert _video_states(events)[2:4] == [((1, 2), "active"), ((1, 2), "failed")]


async def test_page_range_stop_emits_skipped_for_rest():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    events, _ = await run_events(run_config(), GRID, stop_on_fetch=True)
    assert _video_states(events) == [
        ((1, 1), "active"), ((1, 1), "done"), ((1, 2), "skipped"), ((1, 3), "skipped")]


async def test_page_range_watched_count_in_page_event():
    first = _watch_grid_cards(fixture_page("grid/list.html", GRID), "tin-roof")
    FakeSession.reset({GRID: first})
    events, _ = await run_events(run_config(), GRID)
    assert events[0]["watched"] == 1
    assert [v["title"] for v in events[0]["videos"]] == ["Blue Hour: A Walk", "Late Tram"]


async def test_page_range_without_callback_logs_waiting_line():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    cfg = run_config()
    cfg["timeout_between_videos"] = 1
    logs = []
    await run(cfg, GRID, logs)
    assert any("Waiting" in line for line in logs)


async def test_page_range_with_callback_omits_waiting_line():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    cfg = run_config()
    cfg["timeout_between_videos"] = 1
    logs = []
    await run_events(cfg, GRID, logs)
    assert not any("Waiting" in line for line in logs)


async def test_signed_run_events_carry_no_urls():
    from engine import site_profile
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    cfg = run_config()
    cfg[site_profile.RUNTIME_ORIGIN_KEY] = "http://127.0.0.1:8000"
    events, _ = await run_events(cfg, GRID)
    assert events and "http" not in repr(events)


async def test_page_range_all_watched_page_emits_empty_page_event():
    first = _watch_grid_cards(fixture_page("grid/list.html", GRID),
                             "blue-hour", "tin-roof", "late-tram")
    FakeSession.reset({GRID: first})
    events, _ = await run_events(run_config(), GRID)
    pages = [e for e in events if e["kind"] == "page"]
    assert len(pages) == 1
    assert pages[0]["page"] == 1 and pages[0]["videos"] == []
    assert pages[0]["watched"] == 3
    assert _video_states(events) == []


async def test_page_range_blank_card_text_falls_back_to_video_position(monkeypatch):
    import dataclasses
    import engine.page_range as pr
    real = pr.read_cards
    monkeypatch.setattr(pr, "read_cards", lambda *a: [
        dataclasses.replace(c, text="") for c in real(*a)])
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID)})
    events, _ = await run_events(run_config(), GRID)
    assert [v["title"] for v in events[0]["videos"]] == [
        "Video 1", "Video 2", "Video 3"]


async def test_verified_first_listing_preserves_from_page_and_session_ownership():
    first = fixture_page("grid/list.html", GRID)
    second = fixture_page("grid/list_p2.html", GRID_P2)
    FakeSession.reset({GRID_P2: second})
    cfg = run_config(2, 2)

    async with FakeSession(cfg) as borrowed:
        runner = PageRangeRun(cfg, lambda _m: None, session_cls=FakeSession,
                              resolver_cls=FakeResolver, session=borrowed,
                              first_page=first)
        result = await runner.run(GRID)
        assert not FakeSession.closed

    assert FakeSession.closed
    assert FakeSession.rendered == [GRID_P2]
    assert [card.text for card in FakeResolver.fetched] == ["Cold Spring", "Red Kite"]
    assert result["pages_processed"] == 1
