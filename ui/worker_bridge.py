"""Qt signal bridge and worker threads for the download flows and the
optional site sign-in window.

The bridge is a QObject constructed on the GUI thread; worker threads emit
its signals and Qt's queued connections deliver them back to the GUI thread.
No widget is ever touched from a worker thread.
"""

import asyncio
import threading

from PySide6.QtCore import QObject, Signal

import ui.logic as logic
from engine import site_profile
from engine.page_range import PageRangeRun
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


class WorkerBridge(QObject):
    """Signals from the worker threads, delivered on the GUI thread."""

    log = Signal(str)
    stage = Signal(int, str)                  # run_id, stage text
    download_result = Signal(int, object)     # run_id, orchestrator results dict
    marker_result = Signal(int, str, object)  # run_id, url, marker summary dict
    finished = Signal(int)                    # run_id; always emitted, even on error
    progress = Signal(int, object)            # run_id, progress event dict
    signin_result = Signal(int, bool)         # run_id, completed normally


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

    @property
    def running(self) -> bool:
        """True from start_* until the flow's finished signal is emitted."""
        return self._running

    def _log(self, message) -> None:
        # A plain callable handed to the backend; every message is made
        # printable before it crosses the signal boundary.
        self.bridge.log.emit(logic.log_line(message))

    def start_page_range(self, run_id: int, url: str, config: dict) -> None:
        self._running = True
        threading.Thread(
            target=self._run_page_range, args=(run_id, url, config),
            daemon=True).start()

    def start_marker(self, run_id: int, url: str, title: str,
                     config: dict, exact: bool = True) -> None:
        self._running = True
        threading.Thread(
            target=self._run_marker, args=(run_id, url, title, config, exact),
            daemon=True).start()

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

    def request_stop(self) -> bool:
        """Forward a stop or cancel request; True when a target existed."""
        with self._lock:
            page_range = self._page_range
            marker_dl = self._marker_dl
            signin_cancel = self._signin_cancel
        sent = False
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

    def _run_page_range(self, run_id: int, url: str, config: dict) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                self._async_page_range(run_id, url, config))
        except Exception as e:  # noqa: BLE001 - the run must still finish
            self._log(f"ERROR: {e}")
            if _missing_browser(e):
                self._log(RESTART_HINT)
        finally:
            loop.close()
            self._running = False
            self.bridge.finished.emit(run_id)

    def _progress_cb(self, run_id: int):
        return lambda event: self.bridge.progress.emit(run_id, event)

    async def _async_page_range(self, run_id: int, url: str,
                                config: dict) -> None:
        """The Page range flow on the headless engine; no window is opened."""
        self._log(logic.STAGE_OPENING_BROWSER)
        try:
            with self._lock:
                self._page_range = PageRangeRun(
                    config, self._log, on_progress=self._progress_cb(run_id))
                page_range = self._page_range
            self.bridge.stage.emit(run_id, logic.STAGE_WORKING_ON_PAGE)
            results = await page_range.run(url)
            self.bridge.download_result.emit(run_id, results)
        finally:
            # Retire the Stop target on every exit; a Stop pressed after this
            # finds nothing to forward to.
            with self._lock:
                self._page_range = None

    def _run_marker(self, run_id: int, url: str, title: str,
                    config: dict, exact: bool = True) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                self._async_marker(run_id, url, title, config, exact))
        except Exception as e:  # noqa: BLE001 - the run must still finish
            self._log(f"ERROR: {e}")
            if _missing_browser(e):
                self._log(RESTART_HINT)
        finally:
            loop.close()
            self._running = False
            self.bridge.finished.emit(run_id)

    async def _async_marker(self, run_id: int, url: str, title: str,
                            config: dict, exact: bool = True) -> None:
        """The Download up to title flow on the headless engine."""
        self.bridge.stage.emit(run_id, logic.STAGE_SEARCHING_TITLE)
        with self._lock:
            self._marker_dl = MarkerRangeDownloader(
                config, self._log, on_progress=self._progress_cb(run_id))
            marker_dl = self._marker_dl
        try:
            summary = await marker_dl.run(url, title, exact=exact)
            self.bridge.marker_result.emit(run_id, url, summary)
        finally:
            with self._lock:
                self._marker_dl = None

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
