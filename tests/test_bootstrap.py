"""Unit tests for bootstrap.py (release-packaging Milestone B).

Covers testing-doc scenarios: path resolution, env ordering, Chromium
detection (valid/missing/partial), ffmpeg path, and ensure_runtime
orchestration (idempotency, fail-closed on Chromium, non-fatal yt-dlp update).

Pure-logic + mocked I/O only — no real download, no network, no Tkinter.
Run: ./venv/Scripts/python.exe -m pytest tests/test_bootstrap.py
"""

import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import bootstrap  # noqa: E402


# --------------------------------------------------------------------------
# is_frozen / path resolution
# --------------------------------------------------------------------------

def test_is_frozen_false_under_pytest():
    assert bootstrap.is_frozen() is False


def test_is_frozen_true_when_sys_frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert bootstrap.is_frozen() is True


def test_app_data_dir_uses_localappdata(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    d = bootstrap.app_data_dir()
    assert str(tmp_path) in str(d)
    assert d.name == "VideoAutoDownloader"


def test_browsers_and_tools_are_subpaths(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    base = bootstrap.app_data_dir()
    assert bootstrap.browsers_dir().parent == base
    assert bootstrap.tools_dir().parent == base
    assert bootstrap.browsers_dir().name == "browsers"


# --------------------------------------------------------------------------
# set_browser_env — the linchpin ordering guarantee
# --------------------------------------------------------------------------

def test_set_browser_env_points_at_browsers_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    bootstrap.set_browser_env()
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(bootstrap.browsers_dir())


def test_set_browser_env_idempotent(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    bootstrap.set_browser_env()
    first = os.environ["PLAYWRIGHT_BROWSERS_PATH"]
    bootstrap.set_browser_env()
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == first


# --------------------------------------------------------------------------
# chromium_present — validate, don't exist-check
# --------------------------------------------------------------------------

def _make_chrome(browsers_root, size=1234):
    exe = browsers_root / "chromium-1234" / "chrome-win" / "chrome.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"x" * size)
    return exe


def test_chromium_present_true_for_valid_binary(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "browsers_dir", lambda: tmp_path)
    _make_chrome(tmp_path)
    assert bootstrap.chromium_present() is True


def test_chromium_present_false_when_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "browsers_dir", lambda: tmp_path)
    assert bootstrap.chromium_present() is False


def test_chromium_present_false_for_empty_binary(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "browsers_dir", lambda: tmp_path)
    _make_chrome(tmp_path, size=0)  # partial/corrupt download
    assert bootstrap.chromium_present() is False


# --------------------------------------------------------------------------
# ffmpeg_path — bundled, no download
# --------------------------------------------------------------------------

def test_ffmpeg_path_returns_imageio_binary(monkeypatch):
    monkeypatch.setattr(
        bootstrap.imageio_ffmpeg, "get_ffmpeg_exe", lambda: r"C:\x\ffmpeg.exe"
    )
    assert bootstrap.ffmpeg_path() == r"C:\x\ffmpeg.exe"


# --------------------------------------------------------------------------
# ensure_runtime orchestration
# --------------------------------------------------------------------------

def test_ensure_runtime_installs_chromium_when_missing(monkeypatch):
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "chromium_present", lambda: False)
    install = mock.Mock()
    monkeypatch.setattr(bootstrap, "install_chromium", install)
    monkeypatch.setattr(bootstrap, "update_ytdlp", mock.Mock())
    bootstrap.ensure_runtime()
    install.assert_called_once()


def test_ensure_runtime_always_calls_install_even_when_present(monkeypatch):
    # install_chromium self-verifies and is a fast no-op when up-to-date; we
    # always call it so a STALE chromium-<oldrev> (lingering after a Playwright
    # bump) can't wrongly satisfy a bare existence check and strand the user.
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "chromium_present", lambda: True)
    install = mock.Mock()
    monkeypatch.setattr(bootstrap, "install_chromium", install)
    monkeypatch.setattr(bootstrap, "update_ytdlp", mock.Mock())
    bootstrap.ensure_runtime()
    install.assert_called_once()


def test_ensure_runtime_propagates_bootstrap_error(monkeypatch):
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "chromium_present", lambda: False)

    def boom(progress=None):
        raise bootstrap.BootstrapError("no chromium")

    monkeypatch.setattr(bootstrap, "install_chromium", boom)
    monkeypatch.setattr(bootstrap, "update_ytdlp", mock.Mock())
    with pytest.raises(bootstrap.BootstrapError):
        bootstrap.ensure_runtime()


def test_ensure_runtime_ytdlp_update_is_non_fatal(monkeypatch):
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "chromium_present", lambda: True)
    monkeypatch.setattr(bootstrap, "install_chromium", mock.Mock())

    def boom(progress=None):
        raise RuntimeError("network down")

    monkeypatch.setattr(bootstrap, "update_ytdlp", boom)
    # Must not raise — update failure is swallowed.
    bootstrap.ensure_runtime()


def test_ensure_runtime_does_not_download_ffmpeg(monkeypatch):
    # ffmpeg is bundled; ensure_runtime must never try to fetch it.
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "chromium_present", lambda: True)
    monkeypatch.setattr(bootstrap, "install_chromium", mock.Mock())
    monkeypatch.setattr(bootstrap, "update_ytdlp", mock.Mock())
    assert not hasattr(bootstrap, "install_ffmpeg")


# --------------------------------------------------------------------------
# install_chromium — fail-closed with actionable message
# --------------------------------------------------------------------------

def test_install_chromium_raises_actionable_on_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "browsers_dir", lambda: tmp_path)
    monkeypatch.setattr(
        bootstrap, "_driver_cmd", lambda: ["node.exe", "cli.js"]
    )

    def fake_run(cmd, **kw):
        return mock.Mock(returncode=1, stdout="", stderr="boom")

    monkeypatch.setattr(bootstrap.subprocess, "run", fake_run)
    with pytest.raises(bootstrap.BootstrapError) as ei:
        bootstrap.install_chromium()
    assert "chromium" in str(ei.value).lower()


# --------------------------------------------------------------------------
# downloader.py integration (B9): ffmpeg_location wiring
# --------------------------------------------------------------------------

def test_downloader_sets_ffmpeg_location(monkeypatch, tmp_path):
    import downloader
    ff = tmp_path / "ffmpeg.exe"
    ff.write_bytes(b"x")
    monkeypatch.setattr(bootstrap, "ffmpeg_path", lambda: str(ff))
    dl = downloader.YtDlpDownloader({"download_dir": str(tmp_path)})
    opts = dl._build_opts()
    assert opts.get("ffmpeg_location") == str(ff)


def test_downloader_omits_ffmpeg_location_when_missing(monkeypatch, tmp_path):
    import downloader
    monkeypatch.setattr(bootstrap, "ffmpeg_path", lambda: r"C:\does\not\exist.exe")
    dl = downloader.YtDlpDownloader({"download_dir": str(tmp_path)})
    opts = dl._build_opts()
    assert "ffmpeg_location" not in opts


# --------------------------------------------------------------------------
# app.py import-order linchpin (design D-B3) — static source check
#
# The single most critical constraint: bootstrap.set_browser_env() MUST run
# before any module that imports Playwright is imported (browser / orchestrator
# / marker_range), because Playwright reads PLAYWRIGHT_BROWSERS_PATH once at
# import. We assert this structurally via AST so a future reorder fails the
# suite, without importing the heavy app modules here.
# --------------------------------------------------------------------------

def _app_source_lines():
    import ast
    app_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app.py"
    )
    with open(app_path, "r", encoding="utf-8") as fh:
        src = fh.read()
    return ast.parse(src), src


def test_set_browser_env_called_before_playwright_imports():
    import ast
    tree, _ = _app_source_lines()

    env_call_line = None
    playwright_import_lines = []
    _pw_mods = {"browser", "orchestrator", "marker_range"}

    for node in ast.walk(tree):
        # bootstrap.set_browser_env() call
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "set_browser_env"
        ):
            env_call_line = node.lineno if env_call_line is None else min(
                env_call_line, node.lineno
            )
        # `from browser import ...` / orchestrator / marker_range
        if isinstance(node, ast.ImportFrom) and node.module in _pw_mods:
            playwright_import_lines.append(node.lineno)
        # `import browser` etc.
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _pw_mods:
                    playwright_import_lines.append(node.lineno)

    assert env_call_line is not None, "app.py must call set_browser_env()"
    assert playwright_import_lines, "expected Playwright-touching imports in app.py"
    assert env_call_line < min(playwright_import_lines), (
        f"set_browser_env() at line {env_call_line} must come BEFORE the first "
        f"Playwright-touching import at line {min(playwright_import_lines)} "
        "(design D-B3)."
    )


def test_bootstrap_import_precedes_env_call():
    # `import bootstrap` must itself precede the set_browser_env() call.
    import ast
    tree, _ = _app_source_lines()
    bootstrap_import_line = None
    env_call_line = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            a.name == "bootstrap" for a in node.names
        ):
            bootstrap_import_line = node.lineno
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "set_browser_env"
        ):
            if env_call_line is None:
                env_call_line = node.lineno
    assert bootstrap_import_line is not None
    assert env_call_line is not None
    assert bootstrap_import_line < env_call_line


# --------------------------------------------------------------------------
# _driver_cmd normalization / install_chromium success / selftest / update
# --------------------------------------------------------------------------

def test_driver_cmd_normalizes_tuple(monkeypatch):
    # Modern Playwright returns (node, cli.js); _driver_cmd must return a list.
    fake = mock.Mock()
    fake.compute_driver_executable = lambda: ("node.exe", "cli.js")
    monkeypatch.setitem(sys.modules, "playwright._impl._driver", fake)
    assert bootstrap._driver_cmd() == ["node.exe", "cli.js"]


def test_driver_cmd_normalizes_single_path(monkeypatch):
    fake = mock.Mock()
    fake.compute_driver_executable = lambda: "driver.exe"
    monkeypatch.setitem(sys.modules, "playwright._impl._driver", fake)
    assert bootstrap._driver_cmd() == ["driver.exe"]


def test_install_chromium_success(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "browsers_dir", lambda: tmp_path)
    monkeypatch.setattr(bootstrap, "_driver_cmd", lambda: ["node.exe", "cli.js"])
    monkeypatch.setattr(
        bootstrap.subprocess, "run",
        lambda cmd, **kw: mock.Mock(returncode=0, stdout="ok", stderr=""),
    )
    msgs = []
    bootstrap.install_chromium(progress=msgs.append)
    # progress reported start + ready
    assert any("browser" in m.lower() for m in msgs)


def test_install_chromium_raises_on_oserror(monkeypatch, tmp_path):
    monkeypatch.setattr(bootstrap, "browsers_dir", lambda: tmp_path)
    monkeypatch.setattr(bootstrap, "_driver_cmd", lambda: ["node.exe", "cli.js"])

    def boom(cmd, **kw):
        raise OSError("cannot exec")

    monkeypatch.setattr(bootstrap.subprocess, "run", boom)
    with pytest.raises(bootstrap.BootstrapError):
        bootstrap.install_chromium()


def test_update_ytdlp_is_safe_when_updater_absent(monkeypatch):
    # If yt_dlp.update import fails, update_ytdlp returns quietly (non-fatal).
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "yt_dlp.update":
            raise ImportError("no updater")
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    bootstrap.update_ytdlp()  # must not raise


def test_ensure_runtime_progress_on_update_failure(monkeypatch):
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "chromium_present", lambda: True)
    monkeypatch.setattr(bootstrap, "install_chromium", mock.Mock())
    monkeypatch.setattr(
        bootstrap, "update_ytdlp",
        mock.Mock(side_effect=RuntimeError("net")),
    )
    msgs = []
    bootstrap.ensure_runtime(progress=msgs.append)
    assert any("yt-dlp" in m.lower() for m in msgs)


def test_selftest_ok(monkeypatch, tmp_path):
    ff = tmp_path / "ffmpeg.exe"
    ff.write_bytes(b"x")
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "ffmpeg_path", lambda: str(ff))
    monkeypatch.setattr(bootstrap, "_driver_cmd", lambda: ["node.exe", "cli.js"])
    # The Qt check (added by the redesign) is exercised separately; keep this
    # test on the non-Qt selftest logic so it stays fast and headless-safe.
    monkeypatch.setattr(bootstrap, "_qt_selftest", lambda: None, raising=False)
    assert bootstrap.selftest() == 0


def test_selftest_fails_when_ffmpeg_missing(monkeypatch):
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "ffmpeg_path", lambda: r"C:\nope\ffmpeg.exe")
    assert bootstrap.selftest() == 2


# --------------------------------------------------------------------------
# version.py (C1)
# --------------------------------------------------------------------------

def test_version_is_semver_shaped():
    import re as _re
    import version
    assert isinstance(version.__version__, str)
    assert _re.match(r"^\d+\.\d+\.\d+$", version.__version__), version.__version__


# --------------------------------------------------------------------------
# Qt selftest (AC 34, redesign)
# --------------------------------------------------------------------------

def test_qt_selftest_succeeds_offscreen():
    # The real Qt check runs in a fresh, bounded subprocess on the offscreen
    # platform, constructs a FluentWindow + PrimaryPushButton and renders it.
    # A no-op stand-in could not pass this.
    import subprocess
    code = (
        "import bootstrap; bootstrap._qt_selftest(); "
        "from PySide6.QtWidgets import QApplication; "
        "print('PLATFORM', QApplication.instance().platformName())"
    )
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=repo_root, env=env,
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PLATFORM offscreen" in proc.stdout


def test_selftest_returns_3_when_qt_check_raises(monkeypatch, tmp_path, capsys):
    ff = tmp_path / "ffmpeg.exe"
    ff.write_bytes(b"x")
    monkeypatch.setattr(bootstrap, "set_browser_env", mock.Mock())
    monkeypatch.setattr(bootstrap, "ffmpeg_path", lambda: str(ff))
    monkeypatch.setattr(bootstrap, "_driver_cmd", lambda: ["node.exe", "cli.js"])
    monkeypatch.setattr(
        bootstrap, "_qt_selftest",
        mock.Mock(side_effect=RuntimeError("missing plugin")))
    assert bootstrap.selftest() == 3
    assert "SELFTEST FAIL: qt: missing plugin" in capsys.readouterr().out


def test_import_bootstrap_loads_no_pyside6():
    import subprocess
    code = (
        "import bootstrap; import sys; "
        "bad = [m for m in sys.modules "
        "if m.startswith(('PySide6', 'qfluentwidgets'))]; "
        "print(bad); sys.exit(bool(bad))"
    )
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=repo_root, env=env,
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
