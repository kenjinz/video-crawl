"""Shared pytest fixtures for the PySide6 + Fluent UI redesign.

The offscreen Qt platform is forced *before* any Qt import. The native platform
is re-enabled in ``pytest_configure`` only when the visible tests are actually
selected AND the owner opted in with ``IDM_UI_VISIBLE=1``; every other
combination stays offscreen, so a stale opt-in in the shell can never make the
default suite open a real window.
"""

import os
import threading


def _allow_native_platform(marker_expr, env):
    """Native platform is allowed only for the exact visible-only selector plus
    the owner's opt-in (AC 38 / silent-check rule).

    Any other expression — ``not(visible)``, ``visible or slow``, ``not
    visible``, or no marker at all — selects the ordinary suite (or a mix), so
    it must stay offscreen even with a stale ``IDM_UI_VISIBLE=1`` in the shell.
    """
    return (env.get("IDM_UI_VISIBLE") == "1"
            and (marker_expr or "").strip() == "visible")


# Force the offscreen platform before any Qt import.
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import copy
from unittest import mock

import pytest

import config


def pytest_configure(config):
    """Allow the native platform only for a visible-only run with the opt-in."""
    marker_expr = getattr(config.option, "markexpr", None)
    if _allow_native_platform(marker_expr, os.environ):
        os.environ.pop("QT_QPA_PLATFORM", None)
    else:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Point config at a temp file and disable AdGuard auto-detection.

    No test may touch the real config.json or the user's Chrome profile.
    """
    monkeypatch.setattr(config, "CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.setattr(
        config, "auto_detect_adguard_extension_path", lambda: ""
    )


class _DialogCalls(list):
    """Recorded dialog calls, plus the configurable ask_directory answer."""

    def __init__(self):
        super().__init__()
        self.ask_directory_answer = ""

    def by_name(self, name):
        return [call for call in self if call["name"] == name]


@pytest.fixture
def dialog_calls():
    """The list of dialog calls the no_real_dialogs fixture records."""
    return _DialogCalls()


@pytest.fixture(autouse=True)
def no_real_dialogs(monkeypatch, dialog_calls):
    """Replace every modal/popup seam with a recorder; fail on a real dialog.

    A test that would open a real modal must fail, not block. The ui.* part is
    skipped gracefully when PySide6 is not importable, so backend tests run.
    """

    def _fake(name):
        def _call(*args, **kwargs):
            if name == "ask_directory":
                result = dialog_calls.ask_directory_answer
            elif name == "show_error_bar":
                result = mock.Mock(name="InfoBar")
            else:
                result = None
            dialog_calls.append(
                {"name": name, "args": args, "kwargs": kwargs,
                 "result": result, "thread": threading.get_ident()}
            )
            return result

        return _call

    try:
        from ui import dialogs as ui_dialogs
    except Exception:
        ui_dialogs = None
    if ui_dialogs is not None:
        # Keep the real functions reachable, so a test can exercise the true
        # modal seam (e.g. the parentless setup error dialog) and only stub
        # the low-level exec().
        dialog_calls.originals = {
            name: getattr(ui_dialogs, name)
            for name in ("ask_directory", "show_warning_box",
                         "show_error_box", "show_error_bar")
        }
        for name in dialog_calls.originals:
            monkeypatch.setattr(ui_dialogs, name, _fake(name))

    try:
        from PySide6 import QtWidgets
    except Exception:
        QtWidgets = None
    if QtWidgets is not None:
        def _blocked(*_args, **_kwargs):
            raise AssertionError("a real modal dialog was opened")

        monkeypatch.setattr(
            QtWidgets.QFileDialog, "getExistingDirectory", _blocked)
        monkeypatch.setattr(QtWidgets.QDialog, "exec", _blocked)


def _deep_update(base, updates):
    """Recursively merge ``updates`` into ``base``, in place."""
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value


@pytest.fixture
def sample_config(tmp_path):
    """A complete in-memory config whose values are easy to tell apart."""
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg.update({
        "download_dir": str(tmp_path / "downloads"),
        "url_history": [
            "https://example.com/video-category/a/",
            "https://other.example.com/video-category/b/",
        ],
        "marker_checkpoints": {},
        "adguard_extension_path": "C:\\ext\\adguard",
        "chrome_user_data_dir": "C:\\chrome-profile",
        "yt_dlp_format": "bv*[height<=720]+ba/b",
        "timeout_page_load": 12345,
        "timeout_between_videos": 678,
    })
    return cfg


@pytest.fixture
def fake_worker(qapp):
    """A DownloadWorker stand-in with a real WorkerBridge and recorded calls."""
    from ui import worker_bridge as wb

    worker = mock.Mock()
    worker.bridge = wb.WorkerBridge()
    worker.running = False
    worker.request_stop = mock.Mock(return_value=True)
    worker.start_marker = mock.Mock()
    worker.start_page_range = mock.Mock()
    return worker


@pytest.fixture
def make_window(qtbot, fake_worker, sample_config, monkeypatch):
    """Build a MainWindow on a fresh config; record save/ensure calls."""

    def _make(overrides=None):
        import app as app_module

        cfg = copy.deepcopy(sample_config)
        if overrides:
            _deep_update(cfg, copy.deepcopy(overrides))

        save_calls = []
        ensure_calls = []
        monkeypatch.setattr(
            config, "save_config",
            lambda c: save_calls.append(copy.deepcopy(c)))
        monkeypatch.setattr(
            config, "ensure_download_dir",
            lambda c: ensure_calls.append(copy.deepcopy(c)))

        win = app_module.MainWindow(config=cfg, worker=fake_worker)
        qtbot.addWidget(win)
        win.show()
        qtbot.wait(30)
        win.save_config_calls = save_calls
        win.ensure_download_dir_calls = ensure_calls
        return win

    return _make


@pytest.fixture
def window(make_window):
    """A shown MainWindow built on the sample config with a fake worker."""
    return make_window()


# --- local fixture web server (engine integration tests) -------------------

import functools
import http.server
import threading
from pathlib import Path as _Path

_SITES_DIR = _Path(__file__).parent / "fixtures" / "sites"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # keep test output clean
        pass


@pytest.fixture(scope="session")
def site_server():
    """Serve tests/fixtures/sites on 127.0.0.1; yields the base URL."""
    handler = functools.partial(_QuietHandler, directory=str(_SITES_DIR))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
