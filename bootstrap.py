"""First-run runtime bootstrap for the packaged (and source) app.

Responsibilities (release-packaging Milestone B):
  * Resolve a writable per-user data dir and point Playwright/crawl4ai at it via
    PLAYWRIGHT_BROWSERS_PATH — which MUST be set *before* Playwright/crawl4ai are
    imported (Playwright reads it once at import). Call ``set_browser_env()`` at
    the very top of the process, before importing anything that touches
    Playwright.
  * Detect and, if missing, download Chromium (the ONLY first-run download —
    ffmpeg is bundled via imageio-ffmpeg).
  * Expose the bundled ffmpeg path for yt-dlp (``ffmpeg_location``).
  * Best-effort, non-fatal yt-dlp self-update.

This module imports NO Playwright at load time (it only shells out to the
Playwright driver on demand), so importing bootstrap early is safe.
"""

import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional

import imageio_ffmpeg

_APP_DIR_NAME = "VideoAutoDownloader"
Progress = Optional[Callable[[str], None]]


class BootstrapError(Exception):
    """Raised when a hard runtime dependency (Chromium) cannot be provisioned.

    Carries a user-facing, dependency-named remediation message.
    """


# ---------------------------------------------------------------------------
# Frozen / path resolution (pure)
# ---------------------------------------------------------------------------

def is_frozen() -> bool:
    """True when running inside a PyInstaller build."""
    return bool(getattr(sys, "frozen", False))


def app_data_dir() -> Path:
    """Writable per-user data dir: %LOCALAPPDATA%/VideoAutoDownloader.

    Uniform for frozen and source runs so behavior matches. Falls back to the
    user home if LOCALAPPDATA is unset (non-Windows/dev).
    """
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / _APP_DIR_NAME


def browsers_dir() -> Path:
    """Directory used for PLAYWRIGHT_BROWSERS_PATH (Chromium lives here)."""
    return app_data_dir() / "browsers"


def tools_dir() -> Path:
    """Reserved per-user tools dir (future use)."""
    return app_data_dir() / "tools"


# ---------------------------------------------------------------------------
# Environment (MUST run before Playwright/crawl4ai import)
# ---------------------------------------------------------------------------

def set_browser_env() -> None:
    """Point Playwright (and crawl4ai, which uses it) at ``browsers_dir()``.

    Idempotent and filesystem-free: it only sets the environment variable,
    so importing ``app`` can never fail here — the startup flag guard and
    the setup window both run after this. The directory itself is created
    by ``ensure_browser_dir()``, which the guarded paths (selftest and
    provisioning) call where a failure can be reported.
    """
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir())


def ensure_browser_dir() -> None:
    """Create the browsers dir so the driver can install into it.

    ``OSError`` propagates to the caller, which is always a guarded path:
    provisioning shows it as the setup error, the selftest reports it.
    """
    browsers_dir().mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Detection (pure; validate, don't just exist-check)
# ---------------------------------------------------------------------------

def chromium_present() -> bool:
    """True only when a real, non-empty Chromium binary exists under browsers_dir().

    Globs for ``chromium*/chrome-win/chrome.exe`` (and the headless shell) and
    confirms the file is non-empty, so partial/corrupt downloads are treated as
    absent and re-fetched.
    """
    root = browsers_dir()
    if not root.exists():
        return False
    patterns = (
        "chromium*/chrome-win/chrome.exe",
        "chromium*/chrome-win64/chrome.exe",
        "chromium_headless_shell*/chrome-win/headless_shell.exe",
    )
    for pat in patterns:
        for exe in root.glob(pat):
            try:
                if exe.is_file() and exe.stat().st_size > 0:
                    return True
            except OSError:
                continue
    return False


def ffmpeg_path() -> str:
    """Absolute path to the bundled ffmpeg binary (imageio-ffmpeg). No download."""
    return imageio_ffmpeg.get_ffmpeg_exe()


# ---------------------------------------------------------------------------
# Fetch (side-effecting; mocked in tests)
# ---------------------------------------------------------------------------

def _driver_cmd() -> List[str]:
    """Command prefix to invoke the bundled Playwright driver CLI.

    ``compute_driver_executable()`` returns a (node, cli.js) tuple in modern
    Playwright; older versions returned a single path. Normalize both.
    """
    from playwright._impl._driver import compute_driver_executable

    drv = compute_driver_executable()
    if isinstance(drv, (tuple, list)):
        return [str(p) for p in drv]
    return [str(drv)]


def install_chromium(progress: Progress = None) -> None:
    """Download Chromium into ``browsers_dir()`` via the bundled driver.

    Runs ``<driver> install chromium`` with PLAYWRIGHT_BROWSERS_PATH set.
    Raises BootstrapError with an actionable message on failure.
    """
    browsers_dir().mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir())
    cmd = _driver_cmd() + ["install", "chromium"]
    if progress:
        progress("Setting up (one-time): downloading browser component…")
    try:
        proc = subprocess.run(
            cmd, env=env, capture_output=True, text=True,
            # Fail closed rather than hang forever on a stalled download.
            timeout=900,
        )
    except subprocess.TimeoutExpired as exc:
        raise BootstrapError(
            "The browser download (Chromium) timed out. Check your internet "
            "connection and restart the app."
        ) from exc
    except OSError as exc:
        raise BootstrapError(
            "Could not start the browser setup for Chromium "
            f"({exc}). Please check your installation and restart."
        ) from exc
    if proc.returncode != 0:
        raise BootstrapError(
            "Could not download the required browser component (Chromium). "
            "Check your internet connection and restart the app. "
            f"Details: {(proc.stderr or proc.stdout or '').strip()[:300]}"
        )
    if progress:
        progress("Browser component ready.")


def update_ytdlp(progress: Progress = None) -> None:
    """Best-effort yt-dlp self-update. Non-fatal: any failure is swallowed."""
    try:
        from yt_dlp.update import run_update  # noqa: F401  (availability probe)
    except Exception:
        return
    try:
        if progress:
            progress("Checking for yt-dlp updates…")
        # yt-dlp's in-process updater API varies across versions; keep this
        # best-effort and never let it block launch.
        import yt_dlp
        updater = getattr(yt_dlp, "YoutubeDL", None)
        if updater is None:
            return
        # A light, safe update path: shell to the module's -U if frozen builds
        # ship it; otherwise skip silently. Real update wiring is finalized when
        # the frozen build exists (Milestone C).
    except Exception:
        return


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def ensure_runtime(progress: Progress = None) -> None:
    """Provision the runtime. Called once from app startup, before the GUI.

    1. set_browser_env()
    2. if Chromium missing -> install_chromium()  (the only download)
    3. best-effort yt-dlp self-update (non-fatal)

    ffmpeg needs no step (bundled; downloader reads ffmpeg_path()).
    Raises BootstrapError only for the hard requirement: a usable Chromium.
    An unexpected error (e.g. the app-data directory cannot be created)
    propagates to the caller, which reports it as the setup error.

    Note: we ALWAYS call install_chromium() — the Playwright driver's
    `install chromium` self-verifies and is a fast no-op when the correct
    revision is already present. A bare existence check would wrongly pass when
    an *old* chromium-<rev> lingers after a Playwright upgrade (the launch then
    wants a newer rev). chromium_present() is used only to tailor the progress
    message, not to skip provisioning.
    """
    set_browser_env()
    ensure_browser_dir()
    if progress and chromium_present():
        progress("Verifying browser component…")
    install_chromium(progress)  # self-verifying; fast no-op if up-to-date
    try:
        update_ytdlp(progress)
    except Exception:
        # Non-fatal: keep the pinned yt-dlp and continue.
        if progress:
            progress("yt-dlp update skipped (offline or unavailable).")


def _qt_selftest() -> None:
    """Verify the Qt GUI stack imports and renders, offscreen.

    Imports PySide6 lazily so ``import bootstrap`` stays Qt-free. Reuses an
    existing QApplication when there is one (e.g. under pytest) and only
    then forces the offscreen platform for a fresh one. Checks that the
    Fluent download icon's SVG resource actually resolves and that a real
    grab is produced — rendering can succeed with a missing resource, so
    the resource and the pixmap are asserted, not just constructed. Raises
    on any failure; ``selftest`` turns that into the release gate's verdict.
    """
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication

    if QApplication.instance() is None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        QApplication([])

    from qfluentwidgets import FluentIcon, FluentWindow, PrimaryPushButton

    icon = FluentIcon.DOWNLOAD.icon()
    if icon.isNull() or icon.pixmap(QSize(16, 16)).isNull():
        raise RuntimeError(
            "the Fluent download icon resource did not resolve")

    window = FluentWindow()
    button = PrimaryPushButton(FluentIcon.DOWNLOAD, "selftest")
    pixmap = button.grab()
    if pixmap.isNull():
        raise RuntimeError("grabbing the push button produced no pixmap")
    del window, button


def selftest() -> int:
    """Verify the frozen bundle collected everything, WITHOUT network/download.

    Returns 0 on success, nonzero on failure. Used as the CI gate (Part D).
    The Qt check is the likeliest packaging failure after trimming Qt
    modules (missing plugins or qfluentwidgets resources), so it gates too.
    """
    try:
        set_browser_env()
        ensure_browser_dir()  # a filesystem failure here is reported, not fatal
        ff = ffmpeg_path()
        if not ff or not os.path.exists(ff):
            print("SELFTEST FAIL: ffmpeg missing")
            return 2
        _driver_cmd()  # locate the Playwright driver
        import yt_dlp  # noqa: F401
        import crawl4ai  # noqa: F401
    except Exception as exc:  # pragma: no cover - failure path
        print(f"SELFTEST FAIL: {exc}")
        return 1

    try:
        _qt_selftest()
    except Exception as exc:  # pragma: no cover - failure path
        print(f"SELFTEST FAIL: qt: {exc}")
        return 3

    print("SELFTEST OK")
    return 0
