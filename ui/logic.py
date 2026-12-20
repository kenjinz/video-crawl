"""Pure UI logic for the Qt front end.

Everything here is Qt-free (no PySide6 import, direct or indirect) so the
result texts, problem-line detection and run-status rules stay testable with
a plain Python interpreter.
"""

import re
from dataclasses import dataclass

# Logged lines that start with one of these report a failure the user must
# see. Matching is anchored, so a video title that contains "ERROR" never
# matches.
PROBLEM_PREFIXES: tuple[str, ...] = (
    "ERROR: ",
    "Marker checkpoint could not be saved: ",
    "[dl] FAILED after ",
)

# The one log line that says a marker run has found its title and starts
# downloading. It must match completely, so a video title can't imitate it.
# DOTALL: a title may contain a newline, and the message is one log item.
MARKER_DOWNLOADING: re.Pattern = re.compile(
    r"Marker matched: '.*'\. Downloading [1-9]\d* video\(s\)\.", re.DOTALL)
# engine/page_range.py logs this, with its leading blank line, before every video.
VIDEO_STARTED: re.Pattern = re.compile(r"\n--- Video [1-9]\d*/[1-9]\d* ---")

RESPONSIBLE_USE_NOTICE: str = (
    "General-purpose downloader — you are responsible for respecting each "
    "site's terms of service and copyright. Provided as-is, no warranty "
    "(GPLv3). See LICENSE.")

# Stage and status texts
STAGE_READY = "Ready"
STAGE_OPENING_BROWSER = "Reading the page..."
STAGE_WORKING_ON_PAGE = "Working on the page..."
STAGE_SEARCHING_TITLE = "Searching for title..."
STAGE_DOWNLOADING_NEWER = "Downloading newer videos..."
STAGE_DOWNLOADING = "Downloading videos..."
STOP_REQUESTED = "Stop requested"
STOP_NOT_SENT = "Stop not sent: still starting"
NO_RESULT_TEXT = "Ended with no result. See Activity."
URL_MISSING_TEXT = "Please enter a URL to process."
TITLE_MISSING_TEXT = "Enter part of the title of the video to stop at."
NO_CHECKPOINT_TEXT = "No saved checkpoint for this URL"
TITLE_HINT_TEXT = "Newer videos only. The matching title is skipped."
FILENAME_MATCH_HINT = (
    'Matching as a file name: brackets, punctuation and ".mp4" are ignored.')
# Added to a not-found line when the run matched the exact title.
FILENAME_RETRY_HINT = " Copied from a file name? Untick Exact title."
DEFAULT_YTDLP_FORMAT = "bv*+ba/b"

# Mode switch route keys; also RunState.kind.
MODE_TITLE = "title"
MODE_RANGE = "range"

# --- optional per-site sign-in ----------------------------------------------
# The sign-in window is the app's own browser on a saved app profile, so
# the user's everyday Chrome/Edge history stays untouched. The legacy
# Settings field stays what it always was: a separate, shared profile for
# every site that can affect ordinary history.
SIGN_IN_CHECK_TEXT = "Saved sign-in"
SIGN_IN_LINK_TEXT = "Sign in…"
SIGN_IN_FAILED_TEXT = ("The sign-in window did not finish. See Activity for "
                       "the reason.")

# Saved sign-in verification question: shown once on the GUI thread when the
# saved session is signed out or could not be verified.
SIGNIN_PROMPT_SIGNED_OUT = (
    "You're signed out. Continue downloading without signing in?")
SIGNIN_PROMPT_UNVERIFIED = (
    "We couldn't verify your saved sign-in. Continue downloading without "
    "signing in?")
SIGNIN_PROMPT_NOTE = "Some videos may be unavailable."
SIGNIN_CONTINUE_TEXT = "Continue without sign-in"
SIGNIN_CANCEL_TEXT = "Cancel"
SIGNIN_CANCELLED_TEXT = "Cancelled. Nothing was downloaded."
SIGNIN_VERIFIED_TEXT = "Saved sign-in verified — using it for this run."


def signin_prompt_text(status: str) -> str:
    """The question copy for a signed-out or unverified probe status."""
    if status == "signed_out":
        return SIGNIN_PROMPT_SIGNED_OUT
    return SIGNIN_PROMPT_UNVERIFIED


def sign_in_check_tooltip(origin: str) -> str:
    """The checkbox tooltip: the origin whose saved sign-in is reused."""
    return f"Use saved sign-in for {origin or 'this site'}"


def sign_in_window_open_text(origin: str) -> str:
    """Shown while the sign-in window is open."""
    return f"Sign-in window open for {origin} — close it when done."


def sign_in_saved_text(origin: str) -> str:
    """Normal sign-in completion: the window closed, reuse is offered,
    and no verified claim is ever made."""
    return (f"Sign-in window closed for {origin}. Tick Saved sign-in to "
            "reuse it.")


@dataclass
class RunState:
    """What the window needs to know about the one active run.

    stop is "" until Stop is pressed, then "requested" when a worker received
    it or "not_sent" when none existed yet. pages is the number of pages a
    page-range run was asked to process.
    """

    run_id: int
    kind: str                 # MODE_TITLE | MODE_RANGE
    pages: int | None = None  # pages requested (range runs only)
    stop: str = ""             # "" | "requested" | "not_sent"
    downloading: bool = False
    has_result: bool = False


def log_line(message) -> str:
    """The text of a log message. An object that can't be printed gets a placeholder."""
    try:
        return str(message)
    except Exception:  # noqa: BLE001 - a broken __str__ must not stop the log
        return "<log message could not be displayed>"


def is_problem(line: str) -> bool:
    """Tell whether a logged line reports a failure the user must see."""
    if line.startswith("[scan] page "):
        return " failed to render twice" in line
    return line.startswith(PROBLEM_PREFIXES)


def problem_line(message) -> str | None:
    """The first line of a problem message, or None when it is not one.

    Never raises: a message that can't be read is not a problem line.
    """
    try:
        line = str(message).partition("\n")[0].rstrip("\r")
    except Exception:  # noqa: BLE001
        return None
    return line if is_problem(line) else None


def stage_from_log(run: RunState | None, text: str) -> str | None:
    """The downloading stage this log line announces, or None.

    The whole line must match, so a title can't imitate it. Pure: run is not
    mutated; the caller records that the stage was applied.
    """
    if run is None or run.stop == "requested" or run.downloading:
        return None
    if run.kind == MODE_TITLE and MARKER_DOWNLOADING.fullmatch(text):
        return STAGE_DOWNLOADING_NEWER
    if run.kind == MODE_RANGE and VIDEO_STARTED.fullmatch(text):
        return STAGE_DOWNLOADING
    return None


def stop_status(sent: bool) -> str:
    """The status line after Stop was pressed."""
    return STOP_REQUESTED if sent else STOP_NOT_SENT


def checkpoint_text(label: str) -> str:
    """What the checkpoint tag shows for a saved label ("" = none saved)."""
    return f"Saved checkpoint: {label}" if label else NO_CHECKPOINT_TEXT


# A URL with an explicit scheme is written "scheme://" (or, for some
# unsupported schemes, "scheme:/"); the slash after the colon is what
# separates a real scheme from a bare "host:port" — urlsplit alone would
# read "example.test" as the scheme of "example.test:8443/path" and
# starve it of its https://.
_EXPLICIT_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):/{1,2}")


def normalize_url(raw: str) -> str:
    """A URL ready to use: stripped, with https:// added to a bare host
    or host:port (example.test:8443 and localhost:8443 keep working).

    An explicit scheme is honored as written: http(s) in any casing is
    accepted, and an explicitly unsupported scheme (ftp://, file:/…)
    passes through untouched, so downstream validation rejects the real
    scheme instead of being fed a mangled double scheme like
    https://ftp://host.
    """
    url = raw.strip()
    if not url:
        return url
    if _EXPLICIT_SCHEME_RE.match(url):
        return url
    return "https://" + url


def page_range_settings(from_page: int, to_page: int) -> dict:
    """The pagination dict a From/To pair means. 1 to 1 = just this page."""
    if from_page < 1 or to_page < 1:
        raise ValueError("page numbers must be >= 1")
    if to_page < from_page:
        raise ValueError("end page must be >= start page")
    return {
        "enabled": from_page > 1 or to_page > 1,
        "start_page": from_page,
        "end_page": to_page,
    }


def requested_pages(from_page: int, to_page: int) -> int:
    """How many pages a From/To pair asks the worker to process."""
    return to_page - from_page + 1


def download_result_text(results: dict, run: RunState) -> str:
    """One line for a page-range run, from the counts it reports.

    run.pages is the number of pages the run was asked to process, run.stop
    its stop state; together they tell a short result from a full one.
    """
    if (results.get("signin_cancelled")
            or results.get("reason") == "signin_cancelled"):
        return SIGNIN_CANCELLED_TEXT
    done, failed = len(results["downloaded"]), len(results["failed"])
    skipped = len(results["skipped"])
    watched = results.get("watched_skipped", 0)
    watched_note = f", {watched} already watched" if watched else ""
    counts = f"{done} downloaded, {failed} failed, {skipped} skipped"
    pages, requested = results.get("pages_processed"), run.pages
    if pages == 0:
        return "No pages processed. See Activity."
    if run.stop == "requested" and skipped:
        # Stop reached the worker and it left videos unfinished: only then
        # is the run stopped. A late stop leaves no skipped videos.
        return f"Stopped: {done} downloaded, {failed} failed, {skipped} unfinished{watched_note}"
    if pages and requested and pages < requested:
        if failed or skipped:
            tail = f"{counts}{watched_note}"
        elif watched:
            tail = f"{done} downloaded, {watched} already watched"
        else:
            tail = f"{done} downloaded."
        return f"Processed {pages} of {requested} pages. {tail}"
    if results.get("videos_found") == 0 or not (done or failed or skipped):
        # Watched-only pages are not an empty listing: say what was skipped.
        if watched:
            return f"No new videos: {watched} already watched."
        return "No videos found."
    if not failed and not skipped:
        return f"Completed: {done} downloaded{watched_note}"
    return f"Partial: {counts}{watched_note}"


def marker_result_text(summary: dict) -> str:
    """One line for a marker run, using only what the summary reports."""
    done, failed = summary.get("completed", 0), summary.get("failed", 0)
    skipped, total = summary.get("skipped", 0), summary.get("total", 0)
    watched = summary.get("watched_skipped", 0)
    watched_note = f", {watched} already watched" if watched else ""
    counts = f"{done} downloaded, {failed} failed, {skipped} skipped"
    # After a stop the backend counts what it never got to as skipped.
    unfinished_counts = f"{done} downloaded, {failed} failed, {skipped} unfinished"
    reason, pages = summary.get("reason"), summary.get("pages_scanned", 0)
    if (summary.get("signin_cancelled")
            or reason == "signin_cancelled"):
        return SIGNIN_CANCELLED_TEXT
    if summary.get("matched"):
        # A stop asked for after the last video does not make the run stopped.
        if reason == "stopped" and (skipped or total != done + failed):
            return f"Stopped: {unfinished_counts}{watched_note}"
        if total == 0:
            # Everything before the marker was already watched, not absent.
            if watched:
                return f"No new videos since the marker: {watched} already watched."
            return "No new videos since the marker."
        return f"Finished: {counts}{watched_note}"
    if reason == "stopped":
        return f"Stopped: {unfinished_counts}{watched_note}"
    if reason == "not_understood":
        return "Could not understand this site. Nothing downloaded."
    if reason == "render_failed":
        return "Search failed: a page did not load."
    if reason == "cap_reached":
        text = f"Title not found in {pages} pages (search limit)."
    elif reason == "empty_page":
        text = f"Title not found; listing ended at page {pages}."
    else:
        text = "Title not found. Nothing downloaded."
    if summary.get("exact_match") is True:
        text += FILENAME_RETRY_HINT
    return text


def marker_failures_message(failures: list, checkpoint_saved: bool) -> str | None:
    """The warning text for videos that failed after five retries.

    None when there were no failures. The checkpoint note appears only when
    the checkpoint was saved.
    """
    if not failures:
        return None
    details = "\n".join(
        f"{failure['title']} — {failure['reason']}" for failure in failures)
    message = f"These videos failed after five retries.\n\n{details}"
    if checkpoint_saved:
        message += (
            "\n\nFailed videos older than the saved checkpoint may "
            "fall outside the next download range.")
    return message + "\n\nSee the log for details."


def parse_timeout(text: str) -> int | None:
    """The timeout in milliseconds that text stands for, or None.

    None for anything that is not a whole number >= 0 ("", "abc", "1.5",
    "-1"), so a rejected value can be told from a valid zero.
    """
    try:
        value = int(text.strip())
    except (AttributeError, ValueError):
        return None
    return value if value >= 0 else None


def merge_settings(live: dict, *, chrome_user_data_dir: str,
                   yt_dlp_format: str,
                   timeout_page_load: int, timeout_between_videos: int,
                   page_number_selector: str) -> dict:
    """A new config: live plus the settings-page fields. live is not mutated.

    A blank yt-dlp format falls back to the default; a blank fallback page
    selector keeps the existing pagination value. Anything else the window
    wrote into live meanwhile (a URL, a checkpoint) is kept.
    """
    merged = dict(live)
    merged["pagination"] = dict(live.get("pagination") or {})
    merged["chrome_user_data_dir"] = chrome_user_data_dir
    merged["yt_dlp_format"] = yt_dlp_format.strip() or DEFAULT_YTDLP_FORMAT
    merged["timeout_page_load"] = timeout_page_load
    merged["timeout_between_videos"] = timeout_between_videos
    selector = page_number_selector.strip()
    if selector:
        merged["pagination"]["page_number_selector"] = selector
    return merged
