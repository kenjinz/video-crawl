"""engine.page_range: Page range on the headless engine (spec Modes, G8)."""

import copy

import pytest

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


async def test_range_starts_at_from_page():
    FakeSession.reset({GRID: fixture_page("grid/list.html", GRID),
                       GRID_P2: fixture_page("grid/list_p2.html", GRID_P2)})
    _, results = await run(run_config(2, 2), GRID)
    assert [c.text for c in FakeResolver.fetched] == ["Cold Spring", "Red Kite"]
    assert results["pages_processed"] == 1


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
