"""Manual site sign-in: the app's one visible browser window.

The user starts it from the Download page; it is never part of a download
run, which stay headless (spec G1). The window opens the site's dedicated
app profile (:mod:`engine.site_profile`) — never the user's everyday
Chrome/Edge profile, and never the legacy shared ``chrome_user_data_dir`` —
so the signed-in session stays out of ordinary browser history. It shows
the site's origin root; the user signs in as on any site and finishes by
closing the window, popups included. Sites can still record the visit and
the playback, and the window keeps its own local history.

Only fixed, user-facing messages ever reach the ``log`` callback: raw
exceptions are never reported, so no session data (URLs, cookies, profile
paths) can leak through a failure. The profile's exclusive lock is taken
before Chromium opens and released only after the browser is fully closed.

This module also defines the sign-in wall error the engine flows convert
into their fail-closed "sign in again" outcomes.
"""

import asyncio
import threading
from typing import Callable, Optional

from engine.site_profile import (
    PROFILE_IN_USE_MESSAGE,
    ProfileLock,
    origin_key,
)

SIGN_IN_WALL_MESSAGE = (
    "This site requires sign-in. Use the Sign in button on the Download "
    "page, sign in again, then retry.")


class SignInWallError(Exception):
    """A confirmed login wall in a signed run; the flow stops with guidance."""


# --------------------------------------------------------------------------- #
# The visible sign-in window (the only headed launch in the app)
# --------------------------------------------------------------------------- #

SIGN_IN_BROWSER_MISSING = (
    "The browser component may be missing or corrupt. Restart the app to "
    "re-run setup (it re-downloads Chromium automatically).")

SIGN_IN_LAUNCH_FAILED = (
    "The sign-in browser could not open. Another window may already be "
    "using this site's saved profile — close it and try again.")

# How often a cancel request is noticed while the window is open.
_POLL_S = 0.2


def _desktop_ua() -> str:
    """The same desktop UA the headless engine uses (engine.session)."""
    from engine.session import DESKTOP_UA  # lazy: no import cycle, no weight
    return DESKTOP_UA


def _missing_browser(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "executable doesn't exist" in text or "browsertype.launch" in text


def _is_timeout(exc: BaseException) -> bool:
    """True when the exception is one of the timeout flavors."""
    return type(exc).__name__ == "TimeoutError"


async def _goto(page, origin: str, cancel) -> None:
    """Navigate the sign-in window to the origin root.

    A shutdown request interrupts the navigation instead of waiting it
    out; without one, a navigation error (an unreachable origin, an early
    close) leaves the window usable for the user to finish in.
    """
    if cancel is not None and cancel.is_set():
        return
    task = asyncio.ensure_future(page.goto(origin))
    if cancel is None:
        await task
        return
    while not cancel.is_set():
        done, _pending = await asyncio.wait({task}, timeout=_POLL_S)
        if done:
            task.result()  # raise through, exactly like a plain await
            return
    if not task.done():
        task.cancel()
        try:
            await task
        except Exception:  # noqa: BLE001 - the interrupt is the point
            pass


async def _wait_for_close(context, closed, cancel):
    """Wait for the whole context to close; None when a cancel came first.

    The context's close event fires only after every page (popups included)
    is gone and the browser process exits, so one close signal is the
    whole-closure signal. With a pre-registered close listener the wait
    has no timeout at all — a long, user-paced sign-in session is never
    cut short, and a close during navigation is never missed. Without a
    listener (the faked contexts in tests) the context's own
    ``wait_for_event`` stands in; Playwright arms each of those with its
    default 30-second timeout, so every expiry re-arms and the overall
    wait never times out either.
    """
    if closed is not None:
        if cancel is None:
            await closed.wait()
            return True
        while not cancel.is_set():
            try:
                await asyncio.wait_for(closed.wait(), timeout=_POLL_S)
                return True
            except asyncio.TimeoutError:
                continue
        return None
    while True:
        if cancel is not None and cancel.is_set():
            return None
        try:
            task = asyncio.ensure_future(context.wait_for_event("close"))
            if cancel is None:
                return await task
            done, _pending = await asyncio.wait({task}, timeout=_POLL_S)
            if done:
                return task.result()
        except Exception as exc:  # noqa: BLE001
            if _is_timeout(exc):
                continue  # the armed wait expired; a close never does
            return None  # the context died before its close reached us


async def _close_quietly(context) -> None:
    """Close the sign-in context; a pending cancellation cannot stop it.

    Ownership ends fully closed: after the user's close this is a no-op;
    after a cancel it is what shuts every page (popups included) from the
    owning loop. The gather keeps the close awaited even under a second
    cancellation, and that cancellation is dropped — the launcher settles
    with a normal result instead of raising.
    """
    try:
        await asyncio.gather(context.close(), return_exceptions=True)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001 - never mask the outcome
        pass


async def run_sign_in(url: str, directory, *,
                      log: Optional[Callable[[str], None]] = None,
                      cancel: Optional[threading.Event] = None) -> bool:
    """Open ``url``'s origin root in a visible Chromium on ``directory``.

    The directory is the site's dedicated app profile; the user signs in as
    usual and finishes by closing the window. Returns True on a normal
    (user-initiated) close, False on cancel, an early close or a launch
    failure — and always closes the context and stops Playwright before
    returning. Failures reach ``log`` as fixed messages only.
    """
    from playwright.async_api import async_playwright  # lazy: kept off the
    # import path of everything that does not open the window itself.

    note = log or (lambda _message: None)
    try:
        origin = origin_key(url)
    except ValueError:
        note("The sign-in URL is not a valid site address.")
        return False

    lock = ProfileLock(directory)
    try:
        if not lock.try_lock():
            note(PROFILE_IN_USE_MESSAGE)
            return False
    except OSError:
        note("The app's saved-profile directory could not be created.")
        return False

    try:
        async with async_playwright() as playwright:
            try:
                context = await playwright.chromium.launch_persistent_context(
                    str(directory), headless=False, user_agent=_desktop_ua())
            except Exception as exc:  # noqa: BLE001 - classified, not surfaced
                note(SIGN_IN_BROWSER_MISSING if _missing_browser(exc)
                     else SIGN_IN_LAUNCH_FAILED)
                return False
            # The close listener goes up BEFORE any navigation, so a close
            # during the first page load is as much a normal close as one
            # an hour later. Faked contexts without an "on" channel fall
            # back to the context's own wait in _wait_for_close.
            closed = asyncio.Event()
            on_close = getattr(context, "on", None)
            if on_close is not None:
                on_close("close", lambda *a: closed.set())
            else:
                closed = None
            # One finally around ALL postlaunch work — navigation and the
            # close wait alike: whatever happens, the context is closed
            # from the owning loop before the lock is released.
            try:
                try:
                    # Reuse the window's initial page when the browser made
                    # one; only open a tab of our own when there is none.
                    pages = getattr(context, "pages", None) or []
                    page = pages[0] if pages else await context.new_page()
                    await _goto(page, origin, cancel)
                except Exception:  # noqa: BLE001 - an early close during
                    # navigation or a failed load both leave the window
                    # usable; how the window ends is decided below.
                    pass
                try:
                    done = await _wait_for_close(context, closed, cancel)
                except Exception:  # noqa: BLE001 - the context died before
                    # its close could reach us: an early close.
                    done = None
                return done is not None
            finally:
                await _close_quietly(context)
    except asyncio.CancelledError:
        # A cancelled caller still settles: the cleanup above has closed
        # the window, Playwright has stopped, and the only honest result
        # for a sign-in that never finished is False.
        return False
    finally:
        lock.unlock()
