"""Qt signal bridge and worker threads for the download flows and the
optional site sign-in window.

The bridge is a QObject constructed on the GUI thread; worker threads emit
its signals and Qt's queued connections deliver them back to the GUI thread.
No widget is ever touched from a worker thread.
"""

import asyncio
import threading
from contextlib import asynccontextmanager
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

import ui.logic as logic
from engine import site_profile
from engine.page_range import PageRangeRun
from engine.session import EngineSession
from engine.signin import run_sign_in
from marker_range import MarkerRangeDownloader

# The likeliest cause of a browser launch failure is a missing/corrupt
# Chromium, and restarting re-runs setup automatically.
RESTART_HINT = (
    "The browser component may be missing or corrupt. Restart the "
    "app to re-run setup (it re-downloads Chromium automatically)."
)


def _missing_browser(exc: BaseException) -> bool:
    """True when an error says the headless Chromium could not be started."""
    text = str(exc).lower()
    return "executable doesn't exist" in text or "browsertype.launch" in text


class _PreflightError(Exception):
    """A sanitized operational failure in the saved-sign-in preflight."""

    def __init__(self, cause: BaseException, message: str):
        super().__init__(message)
        self.cause = cause
        self.safe_message = message


_PREFLIGHT_START_FAILED = "ERROR: The saved sign-in browser could not be started."
_PREFLIGHT_TEARDOWN_FAILED = (
    "ERROR: The saved sign-in browser could not be closed cleanly.")
_PREFLIGHT_CONFIG_FAILED = (
    "ERROR: " + site_profile.SIGNIN_CONFIG_INCONSISTENT_MESSAGE)
_SAFE_PROFILE_MESSAGES = {
    site_profile.PROFILE_IN_USE_MESSAGE,
    site_profile.PROFILE_DIR_FAILED_MESSAGE,
    site_profile.SIGNIN_CONFIG_INCONSISTENT_MESSAGE,
}


def _profile_error_message(exc: BaseException, fallback: str) -> str:
    """Preserve only fixed, sanitized profile guidance; never raw exception text."""
    if isinstance(exc, site_profile.ProfileError):
        text = str(exc)
        if text in _SAFE_PROFILE_MESSAGES:
            return "ERROR: " + text
    return fallback


def _resolve_future(future, value: bool) -> None:
    if not future.done():
        future.set_result(bool(value))


@dataclass
class _Preflight:
    config: dict
    session: object = None
    first_page: object = None
    cancelled: bool = False


def _cancelled_page_range_result() -> dict:
    # No raw URL rides on a cancelled result signal.
    return {
        "page_url": "", "videos_found": 0, "downloaded": [], "failed": [],
        "skipped": [], "pages_processed": 0, "downloads": [],
        "checkpoint_candidate": "", "watched_skipped": 0,
        "reason": "signin_cancelled", "signin_cancelled": True,
    }


def _cancelled_marker_summary() -> dict:
    return {
        "matched": False, "reason": "signin_cancelled", "completed": 0,
        "failed": 0, "failures": [], "skipped": 0, "total": 0,
        "watched_skipped": 0, "checkpoint_candidate": "", "pages_scanned": 0,
        "downloads": [], "signin_cancelled": True,
    }


class WorkerBridge(QObject):
    """Signals from the worker threads, delivered on the GUI thread."""

    log = Signal(str)
    stage = Signal(int, str)                  # run_id, stage text
    download_result = Signal(int, object)     # run_id, orchestrator results dict
    marker_result = Signal(int, str, object)  # run_id, url, marker summary dict
    finished = Signal(int)                    # run_id; always emitted, even on error
    progress = Signal(int, object)            # run_id, progress event dict
    signin_result = Signal(int, bool)         # run_id, completed normally
    signin_prompt = Signal(int, str)          # run_id, signed_out | unverified


class DownloadWorker:
    """Starts the async download flows on daemon threads and stops them.

    One worker runs one flow at a time (the window enforces that); every
    start creates a fresh asyncio loop on the thread, exactly like today's
    Tk app, and always emits ``finished`` so the UI can always settle.

    The one extra action is the explicit sign-in window: one at a time,
    reserved synchronously at start, cancelled from the GUI thread without
    blocking it, and always settled with exactly one ``finished``.
    """

    def __init__(self, bridge: WorkerBridge | None = None):
        # The bridge must live on the GUI thread, so it is created here
        # unless a caller (or a test) supplies its own.
        self.bridge = bridge if bridge is not None else WorkerBridge()
        self._lock = threading.Lock()
        self._page_range = None
        self._marker_dl = None
        self._running = False
        self._signin_cancel = None
        self._cancel_event = None
        self._pending_answer = None

    @property
    def running(self) -> bool:
        """True from start_* until the flow's finished signal is emitted."""
        return self._running

    def _log(self, message) -> None:
        # A plain callable handed to the backend; every message is made
        # printable before it crosses the signal boundary.
        self.bridge.log.emit(logic.log_line(message))

    def _reserve_run(self):
        """Reserve the busy slot and a per-run cancellation event synchronously."""
        with self._lock:
            if self._running:
                return None
            self._running = True
            self._cancel_event = threading.Event()
            self._pending_answer = None
            self._page_range = None
            self._marker_dl = None
            self._signin_cancel = None
            return self._cancel_event

    def start_page_range(self, run_id: int, url: str, config: dict) -> bool:
        if self._reserve_run() is None:
            return False
        threading.Thread(
            target=self._run_page_range, args=(run_id, url, config),
            daemon=True).start()
        return True

    def start_marker(self, run_id: int, url: str, title: str,
                     config: dict, exact: bool = True) -> bool:
        if self._reserve_run() is None:
            return False
        threading.Thread(
            target=self._run_marker, args=(run_id, url, title, config, exact),
            daemon=True).start()
        return True

    def start_signin(self, run_id: int, url: str, config: dict) -> bool:
        """Open one visible sign-in window; False while anything is running.

        The busy slot is reserved synchronously before the thread launches,
        so a double click can never start two windows.
        """
        with self._lock:
            if self._running:
                return False
            self._running = True
            self._signin_cancel = threading.Event()
        threading.Thread(
            target=self._run_signin, args=(run_id, url, config),
            daemon=True).start()
        return True

    def _wake_pending_locked(self, pending, value: bool) -> bool:
        if pending is None or pending.get("answered"):
            return False
        pending["answered"] = True
        loop, future = pending.get("loop"), pending.get("future")
        if loop is None or future is None:
            return False
        try:
            loop.call_soon_threadsafe(_resolve_future, future, bool(value))
        except RuntimeError:
            return False
        return True

    def request_stop(self) -> bool:
        """Forward a stop or cancel request; True when a target existed."""
        with self._lock:
            page_range = self._page_range
            marker_dl = self._marker_dl
            signin_cancel = self._signin_cancel
            cancel_event = self._cancel_event
            pending = self._pending_answer
            sent = False
            if cancel_event is not None:
                cancel_event.set()
                sent = True
            if pending is not None and self._wake_pending_locked(pending, False):
                sent = True
        if page_range is not None:
            page_range.request_stop()
            sent = True
        if marker_dl is not None:
            marker_dl.request_stop()
            sent = True
        if signin_cancel is not None:
            # The sign-in window's loop polls this; closing every page of
            # it then happens on its own asyncio loop.
            signin_cancel.set()
            sent = True
        return sent

    def answer_signin_prompt(self, run_id: int, continue_guest: bool) -> bool:
        """Deliver one prompt answer from the GUI thread; stale/duplicate rejected."""
        with self._lock:
            pending = self._pending_answer
            if pending is None or pending.get("run_id") != run_id:
                return False
            if pending.get("answered"):
                return False
            if self._cancel_event is not None and self._cancel_event.is_set():
                return False
            pending["answered"] = True
            loop, future = pending.get("loop"), pending.get("future")
            if loop is None or future is None:
                return False
            try:
                loop.call_soon_threadsafe(
                    _resolve_future, future, bool(continue_guest))
            except RuntimeError:
                return False
            return True

    def _current_cancel(self):
        with self._lock:
            return self._cancel_event

    def _log_preflight_error(self, error: _PreflightError) -> None:
        """Fixed sanitized preflight failure text; never the exception string."""
        self._log(error.safe_message)
        if _missing_browser(error.cause):
            self._log(RESTART_HINT)

    async def _close_preflight_session(self, session) -> None:
        try:
            await session.__aexit__(None, None, None)
        except Exception as exc:  # noqa: BLE001 - teardown failure stops the run
            raise _PreflightError(exc, _PREFLIGHT_TEARDOWN_FAILED) from exc

    async def _await_signin_answer(self, run_id: int, status: str,
                                   cancel_event) -> bool:
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        pending = {"run_id": run_id, "loop": loop, "future": future,
                   "answered": False}
        with self._lock:
            if cancel_event.is_set() or self._cancel_event is not cancel_event:
                return False
            self._pending_answer = pending
        try:
            if cancel_event.is_set():
                return False
            self.bridge.signin_prompt.emit(run_id, status)
            return bool(await future)
        finally:
            with self._lock:
                if self._pending_answer is pending:
                    self._pending_answer = None

    @asynccontextmanager
    async def _preflight(self, run_id: int, url: str, config: dict):
        """One shared saved-sign-in preflight for both download modes.

        Public runs bypass the probe with the original config. An explicit
        opt-in validates, probes once in the locked session and either keeps
        that session for the verified flow, or tears it down and releases
        the lock before asking one nonblocking question. Only an explicit
        Continue yields a clean guest config.
        """
        cancel = self._current_cancel()
        if cancel is None:
            cancel = threading.Event()
        if cancel.is_set():
            yield _Preflight(config=config, cancelled=True)
            return
        if not site_profile.has_runtime_opt_in(config):
            yield _Preflight(config=config)
            return
        try:
            site_profile.validate_runtime_opt_in(config, url)
        except Exception as exc:  # noqa: BLE001 - fail closed, sanitized
            raise _PreflightError(
                exc, _profile_error_message(exc, _PREFLIGHT_CONFIG_FAILED)) from exc
        if cancel.is_set():
            yield _Preflight(config=config, cancelled=True)
            return
        try:
            session = EngineSession(config, self._log, url=url)
            await session.__aenter__()
        except Exception as exc:  # noqa: BLE001 - startup failure stops the run
            raise _PreflightError(
                exc, _profile_error_message(exc, _PREFLIGHT_START_FAILED)) from exc
        if cancel.is_set():
            await self._close_preflight_session(session)
            yield _Preflight(config=config, cancelled=True)
            return
        try:
            probe = await session.probe_signin(url)
            status = getattr(probe, "status", site_profile.UNVERIFIED)
            first_page = getattr(probe, "page", None)
        except Exception:  # noqa: BLE001 - bounded probe failures are unverified
            status = site_profile.UNVERIFIED
            first_page = None
        if status == site_profile.SIGNED_IN and first_page is not None:
            if cancel.is_set():
                await self._close_preflight_session(session)
                yield _Preflight(config=config, cancelled=True)
                return
            self._log(logic.SIGNIN_VERIFIED_TEXT)
            try:
                yield _Preflight(config=config, session=session,
                                 first_page=first_page)
            finally:
                await self._close_preflight_session(session)
            return
        # Signed out or unverified: fully tear down and release the lock
        # before asking anything; no signed page/browser state survives.
        probe = None
        first_page = None
        if status not in (site_profile.SIGNED_OUT, site_profile.UNVERIFIED):
            status = site_profile.UNVERIFIED
        await self._close_preflight_session(session)
        session = None
        if cancel.is_set():
            yield _Preflight(config=config, cancelled=True)
            return
        answer = await self._await_signin_answer(run_id, status, cancel)
        if cancel.is_set() or not answer:
            yield _Preflight(config=config, cancelled=True)
            return
        try:
            guest = site_profile.guest_config(config)
        except Exception as exc:  # noqa: BLE001 - sanitized operational error
            raise _PreflightError(exc, _PREFLIGHT_CONFIG_FAILED) from exc
        if cancel.is_set():
            yield _Preflight(config=config, cancelled=True)
            return
        yield _Preflight(config=guest)

    def _finish_run(self, run_id: int) -> None:
        """Retire pending state and targets before the single finished signal."""
        with self._lock:
            self._page_range = None
            self._marker_dl = None
            self._pending_answer = None
            self._cancel_event = None
            self._running = False
        self.bridge.finished.emit(run_id)

    def _run_page_range(self, run_id: int, url: str, config: dict) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                self._async_page_range(run_id, url, config))
        except _PreflightError as exc:
            self._log_preflight_error(exc)
        except Exception as e:  # noqa: BLE001 - the run must still finish
            self._log(f"ERROR: {e}")
            if _missing_browser(e):
                self._log(RESTART_HINT)
        finally:
            loop.close()
            self._finish_run(run_id)

    def _progress_cb(self, run_id: int):
        return lambda event: self.bridge.progress.emit(run_id, event)

    async def _async_page_range(self, run_id: int, url: str,
                                config: dict) -> None:
        """The Page range flow on the headless engine; no window is opened."""
        self._log(logic.STAGE_OPENING_BROWSER)
        result = None
        cancelled = False
        async with self._preflight(run_id, url, config) as plan:
            if plan.cancelled:
                cancelled = True
            else:
                page_range = None
                with self._lock:
                    cancel = self._cancel_event
                    if cancel is None or not cancel.is_set():
                        borrow = {}
                        if plan.session is not None:
                            borrow = {"session": plan.session,
                                      "first_page": plan.first_page}
                        page_range = PageRangeRun(
                            plan.config, self._log,
                            on_progress=self._progress_cb(run_id),
                            **borrow)
                        self._page_range = page_range
                    else:
                        cancelled = True
                if page_range is None:
                    cancelled = True
                else:
                    self.bridge.stage.emit(run_id, logic.STAGE_WORKING_ON_PAGE)
                    try:
                        result = await page_range.run(url)
                    finally:
                        with self._lock:
                            if self._page_range is page_range:
                                self._page_range = None
        if cancelled:
            self.bridge.download_result.emit(
                run_id, _cancelled_page_range_result())
        elif result is not None:
            self.bridge.download_result.emit(run_id, result)

    def _run_marker(self, run_id: int, url: str, title: str,
                    config: dict, exact: bool = True) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                self._async_marker(run_id, url, title, config, exact))
        except _PreflightError as exc:
            self._log_preflight_error(exc)
        except Exception as e:  # noqa: BLE001 - the run must still finish
            self._log(f"ERROR: {e}")
            if _missing_browser(e):
                self._log(RESTART_HINT)
        finally:
            loop.close()
            self._finish_run(run_id)

    async def _async_marker(self, run_id: int, url: str, title: str,
                            config: dict, exact: bool = True) -> None:
        """The Download up to title flow on the headless engine."""
        summary = None
        cancelled = False
        async with self._preflight(run_id, url, config) as plan:
            if plan.cancelled:
                cancelled = True
            else:
                marker_dl = None
                with self._lock:
                    cancel = self._cancel_event
                    if cancel is None or not cancel.is_set():
                        borrow = {}
                        if plan.session is not None:
                            borrow = {"session": plan.session,
                                      "first_page": plan.first_page}
                        marker_dl = MarkerRangeDownloader(
                            plan.config, self._log,
                            on_progress=self._progress_cb(run_id),
                            **borrow)
                        self._marker_dl = marker_dl
                    else:
                        cancelled = True
                if marker_dl is None:
                    cancelled = True
                else:
                    self.bridge.stage.emit(run_id, logic.STAGE_SEARCHING_TITLE)
                    try:
                        summary = await marker_dl.run(url, title, exact=exact)
                    finally:
                        with self._lock:
                            if self._marker_dl is marker_dl:
                                self._marker_dl = None
        if cancelled:
            self.bridge.marker_result.emit(
                run_id, "", _cancelled_marker_summary())
        elif summary is not None:
            self.bridge.marker_result.emit(run_id, url, summary)

    def _run_signin(self, run_id: int, url: str, config: dict) -> None:
        """The visible sign-in window on its own loop; settles exactly once.

        ``engine.signin.run_sign_in`` owns the profile lock, the launch and
        the full teardown; this thread only drives it and always emits
        ``finished`` so the UI can always settle.
        """
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        with self._lock:
            cancel = self._signin_cancel
        try:
            directory = site_profile.profile_dir(url)
            ok = loop.run_until_complete(
                run_sign_in(url, directory, log=self._log, cancel=cancel))
            self.bridge.signin_result.emit(run_id, bool(ok))
        except Exception as e:  # noqa: BLE001 - the window must still finish
            self._log(f"ERROR: {e}")
            if _missing_browser(e):
                self._log(RESTART_HINT)
            self.bridge.signin_result.emit(run_id, False)
        finally:
            with self._lock:
                self._signin_cancel = None
            loop.close()
            self._running = False
            self.bridge.finished.emit(run_id)
