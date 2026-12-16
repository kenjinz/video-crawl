"""Tests for ui.logic — the pure, Qt-free logic module.

Covers the detection/mapping parts of AC 16, 18 and 22, the mapping part of
AC 11, and the pure parts of AC 26-27, plus the small helpers the window
relies on.
"""

import os
import subprocess
import sys

import pytest

from ui import logic as L
from ui.logic import RunState

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_run(kind=L.MODE_RANGE, pages=None, stop="", downloading=False):
    return RunState(
        run_id=1, kind=kind, pages=pages, stop=stop, downloading=downloading)


# ---------------------------------------------------------------------------
# Constants and the two stage regexes (AC 16 detection part)
# ---------------------------------------------------------------------------

def test_problem_prefixes_are_the_legacy_anchors():
    assert L.PROBLEM_PREFIXES == (
        "ERROR: ",
        "Marker checkpoint could not be saved: ",
        "[dl] FAILED after ",
    )


def test_marker_downloading_regex_is_full_match_only():
    # AC 16: the whole line must match, so a title can't imitate it.
    assert L.MARKER_DOWNLOADING.fullmatch(
        "Marker matched: 'X'. Downloading 3 video(s).")
    assert not L.MARKER_DOWNLOADING.fullmatch(
        "prefix Marker matched: 'X'. Downloading 3 video(s).")
    assert not L.MARKER_DOWNLOADING.fullmatch(
        "Marker matched: 'X'. Downloading 0 video(s).")
    assert not L.MARKER_DOWNLOADING.fullmatch(
        "Marker matched: 'X'. Downloading 3 video(s) with extra")


def test_video_started_regex_is_full_match_only():
    assert L.VIDEO_STARTED.fullmatch("\n--- Video 1/3 ---")
    assert not L.VIDEO_STARTED.fullmatch("\n--- Video 0/3 ---")
    assert not L.VIDEO_STARTED.fullmatch("\n--- Video 1/3 --- tail")


def test_responsible_use_notice_says_gplv3():
    assert "GPLv3" in L.RESPONSIBLE_USE_NOTICE


# ---------------------------------------------------------------------------
# log_line / is_problem / problem_line (AC 22 detection part)
# ---------------------------------------------------------------------------

def test_log_line_stringifies():
    assert L.log_line("abc") == "abc"
    assert L.log_line(123) == "123"


def test_log_line_broken_str_gets_placeholder():
    class Unprintable:
        def __str__(self):
            raise ValueError("no text")

    assert L.log_line(Unprintable()) == "<log message could not be displayed>"


@pytest.mark.parametrize("line,expected", [
    ("ERROR: boom", True),
    ("Marker checkpoint could not be saved: x", True),
    ("[dl] FAILED after 6 attempts: x", True),
    ("[scan] page 3 failed to render twice", True),
    ("[scan] page 3 has no video cards", False),
    ("video ERROR not found", False),
    (" ERROR: leading space", False),
])
def test_is_problem(line, expected):
    assert L.is_problem(line) is expected


@pytest.mark.parametrize("message,expected", [
    ("ERROR: boom", "ERROR: boom"),
    ("ERROR: a\nb", "ERROR: a"),
    ("ERROR: a\r\nb", "ERROR: a"),
    ("info\nERROR: second line", None),
    ("[scan] page 3 failed to render twice", "[scan] page 3 failed to render twice"),
    ("[scan] page 3 ok", None),
])
def test_problem_line(message, expected):
    assert L.problem_line(message) == expected


def test_problem_line_never_raises_on_unprintable():
    class Unprintable:
        def __str__(self):
            raise ValueError("no text")

    assert L.problem_line(Unprintable()) is None


# ---------------------------------------------------------------------------
# stage_from_log (AC 16 mapping part)
# ---------------------------------------------------------------------------

def test_stage_from_log_title_marker_matched():
    run = make_run(kind=L.MODE_TITLE)
    text = "Marker matched: 'X'. Downloading 3 video(s)."
    assert L.stage_from_log(run, text) == L.STAGE_DOWNLOADING_NEWER


def test_stage_from_log_range_video_started():
    run = make_run(kind=L.MODE_RANGE)
    assert L.stage_from_log(run, "\n--- Video 1/3 ---") == L.STAGE_DOWNLOADING


def test_stage_from_log_other_kinds_line_do_not_match():
    run = make_run(kind=L.MODE_TITLE)
    assert L.stage_from_log(run, "\n--- Video 1/3 ---") is None
    run = make_run(kind=L.MODE_RANGE)
    assert L.stage_from_log(
        run, "Marker matched: 'X'. Downloading 3 video(s).") is None


@pytest.mark.parametrize("run", [
    None,
    make_run(stop="requested"),
    make_run(downloading=True),
])
def test_stage_from_log_returns_none_when_inactive(run):
    assert L.stage_from_log(run, "\n--- Video 1/3 ---") is None


def test_stage_from_log_does_not_mutate_run():
    run = make_run(kind=L.MODE_TITLE)
    before = repr(run)
    L.stage_from_log(run, "Marker matched: 'X'. Downloading 3 video(s).")
    assert repr(run) == before


# ---------------------------------------------------------------------------
# stop_status / checkpoint_text / normalize_url
# ---------------------------------------------------------------------------

def test_stop_status():
    assert L.stop_status(True) == L.STOP_REQUESTED
    assert L.stop_status(False) == L.STOP_NOT_SENT


def test_checkpoint_text():
    assert L.checkpoint_text("[A] Alpha") == "Saved checkpoint: [A] Alpha"
    assert L.checkpoint_text("") == L.NO_CHECKPOINT_TEXT


@pytest.mark.parametrize("raw,expected", [
    ("example.com/a/", "https://example.com/a/"),
    ("  example.com/a/  ", "https://example.com/a/"),
    ("https://example.com/a/", "https://example.com/a/"),
    ("http://example.com/a/", "http://example.com/a/"),
    ("HTTPS://example.com/a/", "HTTPS://example.com/a/"),
    ("HTTP://Example.COM/a/", "HTTP://Example.COM/a/"),
    ("ftp://example.com/x", "ftp://example.com/x"),
    ("file:///etc/passwd", "file:///etc/passwd"),
    ("", ""),
    ("   ", ""),
])
def test_normalize_url(raw, expected):
    assert L.normalize_url(raw) == expected


# ---------------------------------------------------------------------------
# page_range_settings / requested_pages (AC 11 mapping part)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("from_page,to_page,expected", [
    (1, 1, {"enabled": False, "start_page": 1, "end_page": 1}),
    (1, 3, {"enabled": True, "start_page": 1, "end_page": 3}),
    (2, 2, {"enabled": True, "start_page": 2, "end_page": 2}),
])
def test_page_range_settings(from_page, to_page, expected):
    assert L.page_range_settings(from_page, to_page) == expected


@pytest.mark.parametrize("from_page,to_page", [
    (0, 1),
    (1, 0),
    (3, 2),
])
def test_page_range_settings_rejects_invalid(from_page, to_page):
    with pytest.raises(ValueError):
        L.page_range_settings(from_page, to_page)


def test_requested_pages():
    assert L.requested_pages(1, 1) == 1
    assert L.requested_pages(1, 3) == 3
    assert L.requested_pages(2, 2) == 1


# ---------------------------------------------------------------------------
# download_result_text — every branch (AC 18)
# ---------------------------------------------------------------------------

def result(**overrides):
    base = {
        "downloaded": [], "failed": [], "skipped": [],
        "videos_found": 0, "pages_processed": 1,
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("results,run,expected", [
    (result(pages_processed=0), make_run(pages=1),
     "No pages processed. See Activity."),
    (result(downloaded=["a"], skipped=["s", "t"]),
     make_run(pages=1, stop="requested"),
     "Stopped: 1 downloaded, 0 failed, 2 unfinished"),
    (result(downloaded=["a"]), make_run(pages=3),
     "Processed 1 of 3 pages. 1 downloaded."),
    (result(downloaded=["a"], failed=["f"]), make_run(pages=3),
     "Processed 1 of 3 pages. 1 downloaded, 1 failed, 0 skipped"),
    (result(videos_found=0), make_run(pages=1), "No videos found."),
    (result(videos_found=3), make_run(pages=1), "No videos found."),
    (result(downloaded=["a", "b", "c"], videos_found=3), make_run(pages=1),
     "Completed: 3 downloaded"),
    (result(downloaded=["a", "b", "c"], failed=["f"], skipped=["s", "t"],
            videos_found=3), make_run(pages=1),
     "Partial: 3 downloaded, 1 failed, 2 skipped"),
])
def test_download_result_text_branches(results, run, expected):
    assert L.download_result_text(results, run) == expected


# ---------------------------------------------------------------------------
# marker_result_text — every branch (AC 18)
# ---------------------------------------------------------------------------

def summary(**overrides):
    base = {
        "matched": True, "reason": "matched", "completed": 0, "failed": 0,
        "skipped": 0, "total": 0, "pages_scanned": 0,
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("s,expected", [
    (summary(), "No new videos since the marker."),
    (summary(completed=2, total=2), "Finished: 2 downloaded, 0 failed, 0 skipped"),
    (summary(reason="stopped", completed=1, skipped=2, total=3),
     "Stopped: 1 downloaded, 0 failed, 2 unfinished"),
    (summary(matched=False, reason="stopped", completed=1, skipped=2, total=3),
     "Stopped: 1 downloaded, 0 failed, 2 unfinished"),
    (summary(matched=False, reason="cap_reached", pages_scanned=3),
     "Title not found in 3 pages (search limit)."),
    (summary(matched=False, reason="empty_page", pages_scanned=3),
     "Title not found; listing ended at page 3."),
    (summary(matched=False, reason="render_failed"),
     "Search failed: a page did not load."),
    (summary(matched=False, reason="not_found"),
     "Title not found. Nothing downloaded."),
])
def test_marker_result_text_branches(s, expected):
    assert L.marker_result_text(s) == expected


@pytest.mark.parametrize("requested", [1, 3])
def test_watched_only_range_reports_the_count(requested):
    text = L.download_result_text(
        result(videos_found=2, watched_skipped=2), make_run(pages=requested),
    )
    assert "2 already watched" in text
    assert "No videos found." not in text


def test_watched_only_marker_result_reports_the_count():
    text = L.marker_result_text(summary(watched_skipped=2))
    assert "2 already watched" in text
    assert "No new videos since the marker." not in text


def test_stopped_results_keep_watched_and_unfinished_counts_separate():
    range_text = L.download_result_text(
        result(downloaded=["a"], skipped=["b"], videos_found=5, watched_skipped=3),
        make_run(pages=1, stop="requested"),
    )
    marker_text = L.marker_result_text(
        summary(reason="stopped", completed=1, skipped=1, total=2, watched_skipped=3),
    )
    for text in (range_text, marker_text):
        assert text.startswith("Stopped:")
        assert "1 unfinished" in text
        assert "3 already watched" in text


@pytest.mark.parametrize("s,base", [
    (summary(matched=False, reason="cap_reached", pages_scanned=3),
     "Title not found in 3 pages (search limit)."),
    (summary(matched=False, reason="empty_page", pages_scanned=3),
     "Title not found; listing ended at page 3."),
    (summary(matched=False, reason="not_found"),
     "Title not found. Nothing downloaded."),
])
def test_marker_not_found_suggests_filename_only_in_exact_mode(s, base):
    assert L.marker_result_text({**s, "exact_match": True}) == (
        base + L.FILENAME_RETRY_HINT)
    assert L.marker_result_text({**s, "exact_match": False}) == base


@pytest.mark.parametrize("s", [
    summary(matched=False, reason="stopped", completed=1, skipped=2, total=3),
    summary(matched=False, reason="render_failed"),
    summary(completed=2, total=2),
])
def test_filename_hint_never_on_other_outcomes(s):
    assert L.FILENAME_RETRY_HINT not in L.marker_result_text(
        {**s, "exact_match": True})


def test_filename_hint_copy():
    assert L.FILENAME_RETRY_HINT == " Copied from a file name? Untick Exact title."
    assert L.FILENAME_MATCH_HINT == (
        'Matching as a file name: brackets, punctuation and ".mp4" are ignored.')


# ---------------------------------------------------------------------------
# marker_failures_message (AC 19 wording)
# ---------------------------------------------------------------------------

def test_marker_failures_message_none_when_no_failures():
    assert L.marker_failures_message([], False) is None


def test_marker_failures_message_wording_without_checkpoint():
    msg = L.marker_failures_message(
        [{"title": "[B] Bravo", "reason": "Download failed"}], False)
    assert msg.startswith("These videos failed after five retries.")
    assert "[B] Bravo — Download failed" in msg
    assert msg.endswith("\n\nSee the log for details.")
    assert "saved checkpoint" not in msg


def test_marker_failures_message_adds_checkpoint_note_only_when_saved():
    failures = [{"title": "[B] Bravo", "reason": "Download failed"}]
    assert "saved checkpoint" not in L.marker_failures_message(failures, False)
    assert "saved checkpoint" in L.marker_failures_message(failures, True)


# ---------------------------------------------------------------------------
# parse_timeout (AC 26) / merge_settings (AC 27)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("0", 0),
    ("42", 42),
    ("  42  ", 42),
    ("", None),
    ("abc", None),
    ("1.5", None),
    ("-1", None),
])
def test_parse_timeout(text, expected):
    assert L.parse_timeout(text) == expected


def test_merge_settings_copies_and_never_mutates_live():
    live = {
        "url_history": ["https://example.com/"],
        "pagination": {"enabled": False, "start_page": 1, "end_page": 1,
                       "page_number_selector": ".keep"},
    }
    merged = L.merge_settings(
        live, chrome_user_data_dir="",
        yt_dlp_format="", timeout_page_load=5, timeout_between_videos=6,
        page_number_selector="",
    )
    assert merged is not live
    assert merged["pagination"] is not live["pagination"]
    assert merged["url_history"] == ["https://example.com/"]
    assert merged["yt_dlp_format"] == L.DEFAULT_YTDLP_FORMAT
    assert merged["timeout_page_load"] == 5
    assert merged["timeout_between_videos"] == 6
    # blank selector keeps the existing value
    assert merged["pagination"]["page_number_selector"] == ".keep"
    # live untouched
    assert live["pagination"]["page_number_selector"] == ".keep"
    assert "yt_dlp_format" not in live


def test_merge_settings_nonblank_selector_replaces_and_is_stripped():
    live = {"pagination": {"page_number_selector": ".keep"}}
    merged = L.merge_settings(
        live, chrome_user_data_dir="",
        yt_dlp_format="bv*", timeout_page_load=1, timeout_between_videos=2,
        page_number_selector="  .new  ",
    )
    assert merged["pagination"]["page_number_selector"] == ".new"


# ---------------------------------------------------------------------------
# ui.logic pulls in no Qt (subprocess import check)
# ---------------------------------------------------------------------------

def test_ui_logic_imports_no_qt_modules():
    code = (
        "import sys; import ui.logic; "
        "bad = [m for m in sys.modules if m.startswith(('PySide6', "
        "'qfluentwidgets', 'tkinter'))]; print(bad); sys.exit(bool(bad))"
    )
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env,
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_stage_text_no_longer_mentions_a_browser():
    assert L.STAGE_OPENING_BROWSER == "Reading the page..."


def test_marker_result_text_for_unreadable_site():
    summary = {"matched": False, "reason": "not_understood", "pages_scanned": 1,
               "completed": 0, "failed": 0, "skipped": 0, "total": 0,
               "exact_match": True}
    assert L.marker_result_text(summary) == (
        "Could not understand this site. Nothing downloaded.")


def test_sign_in_check_tooltip_names_origin():
    assert L.sign_in_check_tooltip("https://a.example") == (
        "Use saved sign-in for https://a.example")
    assert L.sign_in_check_tooltip("") == "Use saved sign-in for this site"


def test_saved_note_names_the_checkbox():
    assert "Tick Saved sign-in" in L.sign_in_saved_text("https://a.example")


def test_saved_note_makes_no_success_claim():
    text = L.sign_in_saved_text("https://a.example")
    assert "window closed" in text
    assert "signed in" not in text


def test_sign_in_window_open_text():
    assert L.sign_in_window_open_text("https://a.example") == (
        "Sign-in window open for https://a.example — close it when done.")
