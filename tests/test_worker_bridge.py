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


class FakePageRange:
    def __init__(self, config, log, on_progress=None):
        self._log = log
        self._on_progress = on_progress

    def request_stop(self):
        pass

    async def run(self, url):
        await asyncio.sleep(0.05)
        if self._on_progress:
            self._on_progress({"kind": "page", "page": 1})
        self._log("working on the page")
        return {"page_url": url, "downloaded": ["a"], "failed": [], "skipped": [],
                "videos_found": 1, "pages_processed": 1,
                "downloads": [{"filename": "A.mp4", "card_text": "A"}]}


class FakeMarker:
    exact_calls = []

    def __init__(self, config, log, on_progress=None):
        self._log = log
        self._on_progress = on_progress

    async def run(self, url, title, exact=True):
        FakeMarker.exact_calls.append(exact)
        if self._on_progress:
            self._on_progress({"kind": "page", "page": 1})
        await asyncio.sleep(0.05)
        return {"matched": True, "reason": "matched", "completed": 1,
                "failed": 0, "skipped": 0, "total": 1, "failures": [],
                "checkpoint_candidate": "[A] Alpha", "pages_scanned": 1}


# ---------------------------------------------------------------------------
# AC 23 — worker signals arrive on the GUI thread
# ---------------------------------------------------------------------------

def test_ac23_page_range_delivers_on_gui_thread(qtbot, bridge_recorder, monkeypatch):
    bridge, recorder = bridge_recorder
    monkeypatch.setattr(wb, "PageRangeRun", FakePageRange)
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})

    recorder.assert_gui_thread(recorder.log_items)
    recorder.assert_gui_thread(recorder.stage_items)
    recorder.assert_gui_thread(recorder.download_results)
    recorder.assert_gui_thread(recorder.finished)

    messages = [m for _, m in recorder.log_items]
    assert any(m == L.STAGE_OPENING_BROWSER for m in messages)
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


def _progress_events(bridge):
    events = []
    bridge.progress.connect(lambda rid, ev: events.append((rid, ev)))
    return events


def test_page_range_progress_reaches_bridge_with_run_id(
        qtbot, bridge_recorder, monkeypatch):
    bridge, _ = bridge_recorder
    events = _progress_events(bridge)
    monkeypatch.setattr(wb, "PageRangeRun", FakePageRange)
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(7, URL, {})

    assert events == [(7, {"kind": "page", "page": 1})]


def test_marker_progress_reaches_bridge_with_run_id(
        qtbot, bridge_recorder, monkeypatch):
    bridge, _ = bridge_recorder
    events = _progress_events(bridge)
    monkeypatch.setattr(wb, "MarkerRangeDownloader", FakeMarker)
    worker = wb.DownloadWorker(bridge)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_marker(9, URL, "Episode", {})

    assert events == [(9, {"kind": "page", "page": 1})]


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
        def __init__(self, config, log, on_progress=None):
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
        def __init__(self, config, log, on_progress=None):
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


def test_ac24_request_stop_reaches_page_range_backend(qtbot, monkeypatch):
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    worker = wb.DownloadWorker(bridge)
    ready, release, instances = threading.Event(), threading.Event(), []

    class HeldRange(FakePageRange):
        def __init__(self, config, log, on_progress=None):
            super().__init__(config, log)
            self.stopped = 0
            instances.append(self)

        def request_stop(self):
            self.stopped += 1

        async def run(self, url):
            ready.set()
            for _ in range(500):
                if release.is_set():
                    break
                await asyncio.sleep(0.01)
            return {"page_url": url, "downloaded": [], "failed": [], "skipped": [],
                    "videos_found": 0, "pages_processed": 0, "downloads": []}

    monkeypatch.setattr(wb, "PageRangeRun", HeldRange)
    worker.start_page_range(1, URL, {})
    assert ready.wait(5)
    assert worker.request_stop() is True
    assert instances[0].stopped == 1
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        release.set()
    # The retired backend is gone once the run has finished.
    assert worker.request_stop() is False


def test_page_range_error_is_logged_and_run_finishes(qtbot, monkeypatch):
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    bridge.log.connect(recorder.on_log)
    bridge.download_result.connect(recorder.on_download_result)
    worker = wb.DownloadWorker(bridge)

    class FailRange(FakePageRange):
        async def run(self, url):
            raise RuntimeError("run boom")

    monkeypatch.setattr(wb, "PageRangeRun", FailRange)
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})
    messages = [m for _, m in recorder.log_items]
    assert any("ERROR: run boom" in m for m in messages)
    assert not any("browser component may be missing" in m for m in messages)
    assert recorder.download_results == []
    assert worker.request_stop() is False


def test_missing_browser_error_adds_restart_hint(qtbot, monkeypatch):
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    bridge.log.connect(recorder.on_log)
    worker = wb.DownloadWorker(bridge)

    class NoChromium(FakePageRange):
        async def run(self, url):
            raise RuntimeError("BrowserType.launch: Executable doesn't exist at C:/x")

    monkeypatch.setattr(wb, "PageRangeRun", NoChromium)
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})
    assert any("browser component may be missing" in m for _, m in recorder.log_items)


def test_page_range_constructor_error_finishes(qtbot, monkeypatch):
    bridge = wb.WorkerBridge()
    recorder = Recorder()
    bridge.finished.connect(recorder.on_finished)
    bridge.log.connect(recorder.on_log)
    worker = wb.DownloadWorker(bridge)

    class BoomRange:
        def __init__(self, config, log, on_progress=None):
            raise RuntimeError("ctor boom")

    monkeypatch.setattr(wb, "PageRangeRun", BoomRange)
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_page_range(1, URL, {})
    assert any("ERROR: ctor boom" in m for _, m in recorder.log_items)
    assert worker.request_stop() is False


# ---------------------------------------------------------------------------
# Dedicated sign-in worker action (plan item 3)
# ---------------------------------------------------------------------------
#
# ``start_signin(run_id, url, config)`` runs ``engine.signin.run_sign_in`` on a
# thread, reserves the busy state synchronously, is cancelled via the shared
# ``request_stop``, and always settles with exactly one ``finished``.

def _patch_signin_dir(monkeypatch, tmp_path):
    from engine import site_profile
    monkeypatch.setattr(site_profile, "profile_dir", lambda url: tmp_path / "profile")


def test_start_signin_reserves_busy_and_finishes_once(qtbot, monkeypatch, tmp_path):
    _patch_signin_dir(monkeypatch, tmp_path)
    bridge = wb.WorkerBridge()
    worker = wb.DownloadWorker(bridge)

    ready = threading.Event()
    release = threading.Event()

    async def fake_run_sign_in(url, directory, *, log=None, cancel=None):
        ready.set()
        while not (release.is_set() or (cancel and cancel.is_set())):
            await asyncio.sleep(0.01)
        return True

    monkeypatch.setattr(wb, "run_sign_in", fake_run_sign_in)

    assert worker.start_signin(1, URL, {}) is True
    assert worker.running is True          # reserved synchronously
    assert ready.wait(5)
    release.set()
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        pass
    assert worker.running is False


def test_start_signin_refused_while_busy(qtbot, monkeypatch, tmp_path):
    _patch_signin_dir(monkeypatch, tmp_path)
    bridge = wb.WorkerBridge()
    worker = wb.DownloadWorker(bridge)

    release = threading.Event()

    async def fake_run_sign_in(url, directory, *, log=None, cancel=None):
        while not release.is_set():
            await asyncio.sleep(0.01)
        return True

    monkeypatch.setattr(wb, "run_sign_in", fake_run_sign_in)

    assert worker.start_signin(1, URL, {}) is True
    assert worker.start_signin(2, URL, {}) is False   # a double click is refused
    release.set()
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        pass
    assert worker.running is False


def test_signin_request_stop_cancels_and_finishes_once(qtbot, monkeypatch, tmp_path):
    _patch_signin_dir(monkeypatch, tmp_path)
    bridge = wb.WorkerBridge()
    worker = wb.DownloadWorker(bridge)

    ready = threading.Event()

    async def fake_run_sign_in(url, directory, *, log=None, cancel=None):
        ready.set()
        while not (cancel and cancel.is_set()):
            await asyncio.sleep(0.01)
        return False

    monkeypatch.setattr(wb, "run_sign_in", fake_run_sign_in)

    worker.start_signin(1, URL, {})
    assert ready.wait(5)
    assert worker.request_stop() is True   # forwarded to the sign-in cancel
    with qtbot.waitSignal(bridge.finished, timeout=5000):
        pass
    assert worker.running is False


def test_signin_reports_result_and_finishes_once(qtbot, monkeypatch, tmp_path):
    _patch_signin_dir(monkeypatch, tmp_path)
    bridge = wb.WorkerBridge()
    worker = wb.DownloadWorker(bridge)

    results = []
    bridge.signin_result.connect(lambda rid, ok: results.append((rid, ok)))

    async def fake_run_sign_in(url, directory, *, log=None, cancel=None):
        return False          # e.g. the user cancelled or the launch failed

    monkeypatch.setattr(wb, "run_sign_in", fake_run_sign_in)

    with qtbot.waitSignal(bridge.finished, timeout=5000):
        worker.start_signin(1, URL, {})
    assert results == [(1, False)]
    assert worker.running is False
