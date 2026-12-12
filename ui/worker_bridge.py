"""Qt signal bridge and worker threads for the two download flows.

The bridge is a QObject constructed on the GUI thread; worker threads emit
its signals and Qt's queued connections deliver them back to the GUI thread.
No widget is ever touched from a worker thread.
"""

import asyncio
import threading

from PySide6.QtCore import QObject, Signal

import ui.logic as logic
from browser import BrowserManager
from orchestrator import DownloadOrchestrator
from marker_range import MarkerRangeDownloader

# Same hint as today's Tk app: the likeliest cause of a launch failure is a
# missing/corrupt Chromium, and restarting re-runs setup automatically.
RESTART_HINT = (
    "The browser component may be missing or corrupt. Restart the "
    "app to re-run setup (it re-downloads Chromium automatically)."
)


class WorkerBridge(QObject):
    """Signals from the worker threads, delivered on the GUI thread."""

    log = Signal(str)
    stage = Signal(int, str)                  # run_id, stage text
    download_result = Signal(int, object)     # run_id, orchestrator results dict
    marker_result = Signal(int, str, object)  # run_id, url, marker summary dict
    finished = Signal(int)                    # run_id; always emitted, even on error


class DownloadWorker:
    """Starts the async download flows on daemon threads and stops them.

    One worker runs one flow at a time (the window enforces that); every
    start creates a fresh asyncio loop on the thread, exactly like today's
    Tk app, and always emits ``finished`` so the UI can always settle.
    """

    def __init__(self, bridge: WorkerBridge | None = None):
        # The bridge must live on the GUI thread, so it is created here
        # unless a caller (or a test) supplies its own.
        self.bridge = bridge if bridge is not None else WorkerBridge()
        self._lock = threading.Lock()
        self._orchestrator = None
        self._marker_dl = None
        self._running = False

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

    def request_stop(self) -> bool:
        """Forward a stop request; True when a backend object existed."""
        with self._lock:
            orchestrator = self._orchestrator
            marker_dl = self._marker_dl
        sent = False
        if orchestrator is not None:
            orchestrator.request_stop()
            sent = True
        if marker_dl is not None:
            marker_dl.request_stop()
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
        finally:
            loop.close()
            self._running = False
            self.bridge.finished.emit(run_id)

    async def _async_page_range(self, run_id: int, url: str,
                                config: dict) -> None:
        """The orchestrator flow: launch a browser, then run the pages."""
        self._log("Launching browser...")
        browser_manager = BrowserManager(config, self._log)
        flow_error = None

        try:
            await browser_manager.launch()
        except Exception as e:  # noqa: BLE001 - reported as a problem line
            # launch() starts Playwright before it tries to launch Chromium,
            # so a partial start needs closing; the launch error is the one
            # to report even when the cleanup after it fails too.
            try:
                await browser_manager.close()
            except Exception:  # noqa: BLE001 - the launch error matters more
                pass
            self._log(f"ERROR launching browser: {e}")
            self._log(RESTART_HINT)
            return

        try:
            with self._lock:
                self._orchestrator = DownloadOrchestrator(
                    config, browser_manager, self._log)
                orchestrator = self._orchestrator
            self.bridge.stage.emit(run_id, logic.STAGE_WORKING_ON_PAGE)
            results = await orchestrator.run(url)
            self.bridge.download_result.emit(run_id, results)
        except Exception as exc:  # noqa: BLE001 - re-raised after the close
            flow_error = exc
        finally:
            # Retire the Stop target under the lock on every exit, then
            # close the browser even when the flow raised — an exception in
            # the orchestrator constructor or run() must not leave a
            # browser context open on the stopped loop. A Stop pressed
            # during the close finds nothing to forward to.
            with self._lock:
                self._orchestrator = None
            try:
                await browser_manager.close()
            except Exception as close_exc:  # noqa: BLE001
                if flow_error is not None:
                    # The flow error is the one to report; note the close
                    # error separately so it is not lost.
                    self._log(f"ERROR: browser could not be closed: {close_exc}")
                else:
                    # The run itself succeeded; the close failure is the
                    # run's problem line. finished still fires.
                    flow_error = close_exc

        if flow_error is not None:
            raise flow_error

    def _run_marker(self, run_id: int, url: str, title: str,
                    config: dict, exact: bool = True) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(
                self._async_marker(run_id, url, title, config, exact))
        except Exception as e:  # noqa: BLE001 - the run must still finish
            self._log(f"ERROR: {e}")
        finally:
            loop.close()
            self._running = False
            self.bridge.finished.emit(run_id)

    async def _async_marker(self, run_id: int, url: str, title: str,
                            config: dict, exact: bool = True) -> None:
        """The marker flow: crawl4ai self-manages its browser, no manager."""
        self.bridge.stage.emit(run_id, logic.STAGE_SEARCHING_TITLE)
        with self._lock:
            self._marker_dl = MarkerRangeDownloader(config, self._log)
            marker_dl = self._marker_dl
        try:
            summary = await marker_dl.run(url, title, exact=exact)
            self.bridge.marker_result.emit(run_id, url, summary)
        finally:
            with self._lock:
                self._marker_dl = None
