"""Tests for ui.worker_bridge: thread delivery and request_stop (AC 23-24).

Fake backends are monkeypatched into ``ui.worker_bridge`` so nothing launches a
browser or downloads. Each test waits for ``finished`` on the GUI thread with
qtbot.waitSignal and proves the other signals were delivered on that thread.
"""

import asyncio
import threading

import pytest
from PySide6.QtCore import QObject, Slot

from ui import logic as L
from ui import worker_bridge as wb

URL = "https://example.com/video-category/a/"


class Recorder(QObject):
    """A GUI-thread QObject whose slots record the thread they ran on."""

    def __init__(self):
        super().__init__()
        self.main_thread = threading.get_ident()
        self.log_items = []
        self.stage_items = []
        self.download_results = []
        self.marker_results = []
        self.finished = []

    @Slot(str)
    def on_log(self, message):
        self.log_items.append((threading.get_ident(), message))

    @Slot(int, str)
    def on_stage(self, run_id, text):
        self.stage_items.append((threading.get_ident(), run_id, text))

    @Slot(int, object)
    def on_download_result(self, run_id, results):
        self.download_results.append((threading.get_ident(), run_id, results))

    @Slot(int, str, object)
    def on_marker_result(self, run_id, url, summary):
        self.marker_results.append((threading.get_ident(), run_id, url, summary))

    @Slot(int)
    def on_finished(self, run_id):
        self.finished.append((threading.get_ident(), run_id))

    def assert_gui_thread(self, items):
        for item in items:
            assert item[0] == self.main_thread, f"off-thread delivery: {item}"


@pytest.fixture
def bridge_recorder(qapp):
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.log.connect(recorder.on_log)
    bridge.stage.connect(recorder.on_stage)
    bridge.download_result.connect(recorder.on_download_result)
    bridge.marker_result.connect(recorder.on_marker_result)
    bridge.finished.connect(recorder.on_finished)
    return bridge, recorder


class FakeBrowser:
    def __init__(self, config, log):
        self._log = log

    async def launch(self):
        await asyncio.sleep(0.05)

    async def close(self):
        pass


class FakeOrchestrator:
    def __init__(self, config, browser, log):
        self._log = log

    async def run(self, url):
        await asyncio.sleep(0.05)
        self._log("working on the page")
        return {"downloaded": ["a"], "failed": [], "skipped": [],
                "videos_found": 1, "pages_processed": 1}


class FakeMarker:
    exact_calls = []

    def __init__(self, config, log):
        self._log = log

    async def run(self, url, title, exact=True):
        FakeMarker.exact_calls.append(exact)
        await asyncio.sleep(0.05)
        return {"matched": True, "reason": "matched", "completed": 1,
                "failed": 0, "skipped": 0, "total": 1, "failures": [],
                "checkpoint_candidate": "[A] Alpha", "pages_scanned": 1}


# ---------------------------------------------------------------------------
# AC 23 — worker signals arrive on the GUI thread
# ---------------------------------------------------------------------------

def test_ac23_page_range_delivers_on_gui_thread(qtbot, bridge_recorder, monkeypatch):
    bridge, recorder = bridge_recorder
    monkeypatch.setattr(wb, "BrowserManager", FakeBrowser)
    monkeypatch.setattr(wb, "DownloadOrchestrator", FakeOrchestrator)
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})

    recorder.assert_gui_thread(recorder.log_items)
    recorder.assert_gui_thread(recorder.stage_items)
    recorder.assert_gui_thread(recorder.download_results)
    recorder.assert_gui_thread(recorder.finished)

    messages = [m for _, m in recorder.log_items]
    assert any(m == "Launching browser..." for m in messages)
    assert any(m == "working on the page" for m in messages)
    assert (1, L.STAGE_WORKING_ON_PAGE) in [
        (rid, text) for _, rid, text in recorder.stage_items]
    assert recorder.download_results[0][2]["downloaded"] == ["a"]
    assert recorder.finished[0][1] == 1


def test_ac23_marker_delivers_on_gui_thread(qtbot, bridge_recorder, monkeypatch):
    bridge, recorder = bridge_recorder
    monkeypatch.setattr(wb, "MarkerRangeDownloader", FakeMarker)
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_marker(1, URL, "Episode", {})

    recorder.assert_gui_thread(recorder.stage_items)
    recorder.assert_gui_thread(recorder.marker_results)
    assert (1, L.STAGE_SEARCHING_TITLE) in [
        (rid, text) for _, rid, text in recorder.stage_items]
    # marker_results items are (ident, run_id, url, summary)
    assert recorder.marker_results[0][2] == URL
    assert recorder.marker_results[0][3]["matched"] is True


@pytest.mark.parametrize("exact", [True, False])
def test_marker_run_passes_exact_flag(qtbot, bridge_recorder, monkeypatch, exact):
    bridge, _recorder = bridge_recorder
    monkeypatch.setattr(wb, "MarkerRangeDownloader", FakeMarker)
    monkeypatch.setattr(FakeMarker, "exact_calls", [])
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_marker(1, URL, "Episode", {}, exact=exact)

    assert FakeMarker.exact_calls == [exact]


def test_ac23_exception_logs_error_and_still_finishes(
        qtbot, bridge_recorder, monkeypatch):
    bridge, recorder = bridge_recorder

    class BoomMarker:
        def __init__(self, config, log):
            self._log = log

        async def run(self, url, title, exact=True):
            await asyncio.sleep(0.05)
            raise RuntimeError("boom")

    monkeypatch.setattr(wb, "MarkerRangeDownloader", BoomMarker)
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_marker(1, URL, "Episode", {})

    assert any("ERROR: boom" in m for _, m in recorder.log_items)
    assert recorder.marker_results == []
    assert recorder.finished[0][1] == 1


def test_ac23_browser_launch_failure_logs_and_emits_no_result(
        qtbot, bridge_recorder, monkeypatch):
    bridge, recorder = bridge_recorder

    class FailBrowser:
        def __init__(self, config, log):
            self._log = log

        async def launch(self):
            await asyncio.sleep(0.05)
            raise RuntimeError("no chromium")

        async def close(self):
            pass

    monkeypatch.setattr(wb, "BrowserManager", FailBrowser)
    monkeypatch.setattr(wb, "DownloadOrchestrator", FakeOrchestrator)
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})

    messages = [m for _, m in recorder.log_items]
    assert any(m.startswith("ERROR launching browser: no chromium")
               for m in messages)
    assert any("browser component may be missing" in m for m in messages)
    assert recorder.download_results == []
    assert recorder.finished[0][1] == 1


# ---------------------------------------------------------------------------
# AC 24 — request_stop reflects whether a backend exists
# ---------------------------------------------------------------------------

def test_ac24_request_stop_false_before_backend():
    worker = wb.DownloadWorker(wb.WorkerBridge())
    assert worker.request_stop() is False


def test_ac24_request_stop_true_while_backend_exists(qtbot, monkeypatch):
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    worker = wb.DownloadWorker(bridge)

    backend_ready = threading.Event()
    release = threading.Event()
    instances = []

    class HeldMarker:
        def __init__(self, config, log):
            self.stopped = 0
            instances.append(self)

        def request_stop(self):
            self.stopped += 1

        async def run(self, url, title, exact=True):
            backend_ready.set()
            for _ in range(500):
                if release.is_set():
                    break
                await asyncio.sleep(0.01)
            return {"matched": False, "reason": "stopped", "completed": 0,
                    "failed": 0, "skipped": 0, "total": 0, "failures": [],
                    "checkpoint_candidate": "", "pages_scanned": 0}

    monkeypatch.setattr(wb, "MarkerRangeDownloader", HeldMarker)
    worker.start_marker(1, URL, "Episode", {})

    assert backend_ready.wait(5)
    assert worker.request_stop() is True
    # The stop request was actually forwarded to the backend, exactly once.
    assert instances[0].stopped == 1
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        release.set()


def test_ac24_request_stop_false_during_browser_launch(qtbot, monkeypatch):
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    worker = wb.DownloadWorker(bridge)

    launch_started = threading.Event()
    release = threading.Event()

    class HeldBrowser:
        def __init__(self, config, log):
            pass

        async def launch(self):
            launch_started.set()
            for _ in range(500):
                if release.is_set():
                    break
                await asyncio.sleep(0.01)

        async def close(self):
            pass

    monkeypatch.setattr(wb, "BrowserManager", HeldBrowser)
    monkeypatch.setattr(wb, "DownloadOrchestrator", FakeOrchestrator)

    worker.start_page_range(1, URL, {})
    assert launch_started.wait(5)
    # During launch there is no backend yet, so Stop is not forwarded.
    assert worker.request_stop() is False
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        release.set()


def test_browser_close_failure_clears_backend_after_finished(qtbot, monkeypatch):
    # M2 regression: a browser cleanup error must not leave a retired backend
    # that Stop can still reach after the run has finished.
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    worker = wb.DownloadWorker(bridge)
    instances = []

    class CloseFailBrowser:
        def __init__(self, config, log):
            pass

        async def launch(self):
            await asyncio.sleep(0.01)

        async def close(self):
            raise RuntimeError("close boom")

    class Orchestrator:
        def __init__(self, config, browser, log):
            self.stopped = 0
            instances.append(self)

        def request_stop(self):
            self.stopped += 1

        async def run(self, url):
            await asyncio.sleep(0.01)
            return {"downloaded": [], "failed": [], "skipped": [],
                    "videos_found": 0, "pages_processed": 0}

    monkeypatch.setattr(wb, "BrowserManager", CloseFailBrowser)
    monkeypatch.setattr(wb, "DownloadOrchestrator", Orchestrator)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})

    # The retired backend must be gone even though close() failed.
    assert worker.request_stop() is False


def test_browser_closed_when_flow_raises(qtbot, monkeypatch):
    # M2 regression: when the orchestrator flow raises (run() or its
    # constructor), the browser must still be closed and the error logged,
    # while finished still fires and no stale backend is left behind.
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    bridge.log.connect(recorder.on_log)
    worker = wb.DownloadWorker(bridge)
    closed = []

    class RecordingBrowser:
        def __init__(self, config, log):
            pass

        async def launch(self):
            await asyncio.sleep(0.01)

        async def close(self):
            closed.append(True)

    class FailOrchestrator:
        def __init__(self, config, browser, log):
            pass

        async def run(self, url):
            await asyncio.sleep(0.01)
            raise RuntimeError("run boom")

    monkeypatch.setattr(wb, "BrowserManager", RecordingBrowser)
    monkeypatch.setattr(wb, "DownloadOrchestrator", FailOrchestrator)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})

    assert closed == [True]  # close() was attempted despite run() raising
    assert any("ERROR: run boom" in m for _, m in recorder.log_items)
    assert worker.request_stop() is False


def test_browser_closed_when_constructor_raises(qtbot, monkeypatch):
    # M2 regression (constructor path): a raising DownloadOrchestrator(...)
    # must still close the browser and settle the run.
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    bridge.log.connect(recorder.on_log)
    worker = wb.DownloadWorker(bridge)
    closed = []

    class RecordingBrowser:
        def __init__(self, config, log):
            pass

        async def launch(self):
            await asyncio.sleep(0.01)

        async def close(self):
            closed.append(True)

    class BoomOrchestrator:
        def __init__(self, config, browser, log):
            raise RuntimeError("ctor boom")

    monkeypatch.setattr(wb, "BrowserManager", RecordingBrowser)
    monkeypatch.setattr(wb, "DownloadOrchestrator", BoomOrchestrator)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})

    assert closed == [True]
    assert any("ERROR: ctor boom" in m for _, m in recorder.log_items)
    assert worker.request_stop() is False
