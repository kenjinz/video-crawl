"""Tests for the first-run setup window and the app entry point (AC 32-33, 43)."""

import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _patch_setup_window(monkeypatch, app_module, cls):
    """Replace SetupWindow whichever way app.py imported it."""
    monkeypatch.setattr(app_module, "SetupWindow", cls, raising=False)
    try:
        import ui.setup_window as sw
    except Exception:
        return
    monkeypatch.setattr(sw, "SetupWindow", cls, raising=False)


def _recording_setup():
    """The real offscreen SetupWindow, recording every instance it creates."""
    from ui.setup_window import SetupWindow

    instances = []

    class RecordingSetup(SetupWindow):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)

    return RecordingSetup, instances


# ---------------------------------------------------------------------------
# AC 32 — run_bootstrap_with_splash
# ---------------------------------------------------------------------------

def test_ac32_splash_progress_and_success(qapp, monkeypatch, dialog_calls):
    import app as app_module
    import bootstrap

    def ensure(progress=None):
        if progress:
            progress("Step 1")
            progress("Step 2")

    monkeypatch.setattr(bootstrap, "ensure_runtime", ensure)
    recording_cls, instances = _recording_setup()
    _patch_setup_window(monkeypatch, app_module, recording_cls)

    app_module.run_bootstrap_with_splash(qapp)

    # The real SetupWindow shows each progress message in its label, then
    # finish() closes it.
    win = instances[0]
    assert win.message_label.text() == "Step 2"
    assert not win.isVisible()
    assert dialog_calls.by_name("show_error_box") == []


def test_ac32_splash_error_shows_box_and_exits(qapp, monkeypatch, dialog_calls):
    import app as app_module
    import bootstrap

    def ensure(progress=None):
        raise bootstrap.BootstrapError("no chromium")

    monkeypatch.setattr(bootstrap, "ensure_runtime", ensure)
    recording_cls, _ = _recording_setup()
    _patch_setup_window(monkeypatch, app_module, recording_cls)

    with pytest.raises(SystemExit) as excinfo:
        app_module.run_bootstrap_with_splash(qapp)

    assert excinfo.value.code == 1
    boxes = dialog_calls.by_name("show_error_box")
    assert len(boxes) == 1
    assert boxes[0]["args"][0] is None
    assert boxes[0]["args"][1] == "Setup failed"
    assert boxes[0]["args"][2] == "no chromium"


def test_ac32_parentless_setup_error_dialog_real(qapp, monkeypatch, dialog_calls):
    import app as app_module
    import bootstrap
    from PySide6.QtWidgets import QMessageBox
    from ui import dialogs as dialogs_module

    def ensure(progress=None):
        raise bootstrap.BootstrapError("no chromium")

    monkeypatch.setattr(bootstrap, "ensure_runtime", ensure)

    # Stub only the low-level modal exec; the real parentless QMessageBox path
    # inside show_error_box is exercised (the autouse recorder is bypassed).
    captured = []

    def fake_exec(self):
        captured.append((self.windowTitle(), self.text()))
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(
        dialogs_module, "show_error_box",
        dialog_calls.originals["show_error_box"])

    with pytest.raises(SystemExit) as excinfo:
        app_module.run_bootstrap_with_splash(qapp)

    assert excinfo.value.code == 1
    assert captured == [("Setup failed", "no chromium")]


def test_ac32_unexpected_provisioning_error_shows_setup_error_and_exits(
        qapp, monkeypatch, dialog_calls):
    # R2-1 regression: a non-BootstrapError from provisioning must still show
    # the setup error and exit 1, never proceed to the main window.
    import app as app_module
    import bootstrap

    def ensure(progress=None):
        raise OSError("disk error")

    monkeypatch.setattr(bootstrap, "ensure_runtime", ensure)
    recording_cls, _ = _recording_setup()
    _patch_setup_window(monkeypatch, app_module, recording_cls)

    with pytest.raises(SystemExit) as excinfo:
        app_module.run_bootstrap_with_splash(qapp)

    assert excinfo.value.code == 1
    boxes = dialog_calls.by_name("show_error_box")
    assert len(boxes) == 1
    assert boxes[0]["args"][1] == "Setup failed"
    assert "disk error" in boxes[0]["args"][2]


# ---------------------------------------------------------------------------
# AC 33 — main() --version / --selftest create no QApplication
# ---------------------------------------------------------------------------

def test_ac33_version_prints_and_creates_no_qapp():
    code = (
        "import sys; sys.argv = ['app.py', '--version']; "
        "from PySide6.QtWidgets import QApplication; "
        "import app; app.main(); "
        "print('NO_QAPP', QApplication.instance() is None)"
    )
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    import version
    assert version.__version__ in proc.stdout
    assert "NO_QAPP True" in proc.stdout


def test_ac33_selftest_exits_with_selftest_code(monkeypatch):
    import app as app_module
    import bootstrap
    from PySide6.QtWidgets import QApplication

    monkeypatch.setattr(sys, "argv", ["app.py", "--selftest"])
    monkeypatch.setattr(bootstrap, "selftest", lambda: 7)
    before = QApplication.instance()

    with pytest.raises(SystemExit) as excinfo:
        app_module.main()

    assert excinfo.value.code == 7
    assert QApplication.instance() is before


# ---------------------------------------------------------------------------
# AC 43 — main() sets Theme.AUTO
# ---------------------------------------------------------------------------

def test_ac43_main_sets_theme_auto(monkeypatch):
    from unittest import mock

    import app as app_module
    import qfluentwidgets
    from qfluentwidgets import Theme as RealTheme

    monkeypatch.setattr(sys, "argv", ["app.py"])
    theme_calls = []
    monkeypatch.setattr(
        app_module, "setTheme", lambda t: theme_calls.append(t), raising=False)
    monkeypatch.setattr(
        qfluentwidgets, "setTheme", lambda t: theme_calls.append(t),
        raising=False)
    monkeypatch.setattr(
        app_module, "run_bootstrap_with_splash", lambda app: None,
        raising=False)
    fake_window = mock.Mock()
    monkeypatch.setattr(
        app_module, "MainWindow", lambda *a, **k: fake_window, raising=False)

    fake_app = mock.Mock()
    fake_app.exec = mock.Mock(return_value=0)
    monkeypatch.setattr(
        app_module, "QApplication", lambda *a, **k: fake_app, raising=False)

    with pytest.raises(SystemExit) as excinfo:
        app_module.main()

    assert excinfo.value.code == 0
    assert theme_calls == [RealTheme.AUTO]


# ---------------------------------------------------------------------------
# AC 38 — the native platform is allowed only for a visible-only run + opt-in
# ---------------------------------------------------------------------------

def test_ac38_native_platform_requires_visible_selection_and_optin():
    import importlib.util

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "conftest.py")
    spec = importlib.util.spec_from_file_location("_conftest_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    allow = module._allow_native_platform

    # Native only for the exact visible-only selector plus the opt-in.
    assert allow("visible", {"IDM_UI_VISIBLE": "1"}) is True
    assert allow("visible", {}) is False
    # Negative and mixed expressions must stay offscreen even with the opt-in.
    assert allow("not(visible)", {"IDM_UI_VISIBLE": "1"}) is False
    assert allow("not visible", {"IDM_UI_VISIBLE": "1"}) is False
    assert allow("visible or slow", {"IDM_UI_VISIBLE": "1"}) is False
    assert allow("visible and not slow", {"IDM_UI_VISIBLE": "1"}) is False
    assert allow(None, {"IDM_UI_VISIBLE": "1"}) is False
    assert allow("", {"IDM_UI_VISIBLE": "1"}) is False


# ---------------------------------------------------------------------------
# AC 34 — packaged startup entry rejects a missing Qt payload
# ---------------------------------------------------------------------------

def test_ac34_packaged_selftest_rejects_missing_qt():
    # A fresh, bounded subprocess runs the real app.py entry point with Qt
    # import rejected, as a broken frozen Qt payload would. The --selftest flag
    # is dispatched before any Qt import, so the failure reaches bootstrap's
    # guarded "SELFTEST FAIL: qt: ..." path and exits 3.
    code = (
        "import builtins; _real = builtins.__import__;\n"
        "def _reject(name, *a, **k):\n"
        "    if name == 'PySide6' or name.startswith('PySide6.'):\n"
        "        raise ImportError('No module named PySide6 (simulated)')\n"
        "    return _real(name, *a, **k)\n"
        "builtins.__import__ = _reject;\n"
        "import runpy, sys; sys.argv = ['app.py', '--selftest'];\n"
        "runpy.run_path('app.py', run_name='__main__')\n"
    )
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "SELFTEST FAIL: qt:" in proc.stdout
