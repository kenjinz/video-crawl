"""Render the redesigned UI offscreen to PNGs for review.

Builds MainWindow with an in-memory sample config and an inert worker (no
config.json is written, no run starts), resizes to the minimum size and
walks the public seams through the render states, saving window.grab() for
light and dark themes. See the plan's V4 step.

Usage (from the repo root, offscreen is forced by this script):
    python scripts/render_ui.py --scale 1.0 --out build/ui-render
    python scripts/render_ui.py --scale 1.5 --out build/ui-render
"""

import argparse
import os
import sys
import time

# The sample state rendered; no real site is referenced.
SAMPLE_CONFIG = {
    "download_dir": "C:\\Downloads\\Videos",
    "url_history": [
        "https://example.com/videos/",
        "https://example.com/amv/",
    ],
    "chrome_user_data_dir": "",
    "yt_dlp_format": "bv*+ba/b",
    "timeout_page_load": 60000,
    "timeout_between_videos": 3000,
    "marker_checkpoints": {
        "https://example.com/videos/": "Author — Episode 214",
    },
    "pagination": {
        "enabled": False,
        "start_page": 1,
        "end_page": 1,
        "page_number_selector": "",
    },
    "site_profiles": {},
}


class InertWorker:
    """A worker look-alike that never starts anything."""

    def __init__(self, bridge):
        self.bridge = bridge
        self.running = False

    def start_marker(self, *args, **kwargs):
        pass

    def start_page_range(self, *args, **kwargs):
        pass

    def request_stop(self):
        return False


def _pump(app, ms=300):
    """Process events for about ms so Fluent animations settle."""
    deadline = time.monotonic() + ms / 1000.0
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _grab(window, path):
    pixmap = window.grab()
    if not pixmap.save(path):
        raise RuntimeError(f"could not write {path}")
    # The pixmap is physical pixels (logical size x device pixel ratio);
    # reporting the logical window size instead misread the scale.
    print(f"{path}: {pixmap.width()}x{pixmap.height()} "
          f"(dpr {pixmap.devicePixelRatio():g})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scale", type=float, default=1.0,
                        help="QT_SCALE_FACTOR for this render (1.0 or 1.5)")
    parser.add_argument("--out", default="build/ui-render",
                        help="output folder for the PNGs")
    args = parser.parse_args()

    # Offscreen at the chosen scale, before anything imports Qt.
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["QT_SCALE_FACTOR"] = str(args.scale)
    # The offscreen platform finds no fonts on Windows by default, which
    # renders every glyph as a tofu box. Point it at the system fonts; the
    # app's family (qfluentwidgets' default: Segoe UI first) then resolves.
    if sys.platform == "win32" and not os.environ.get("QT_QPA_FONTDIR"):
        font_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        if os.path.isdir(font_dir):
            os.environ["QT_QPA_FONTDIR"] = font_dir
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, repo_root)

    import config as cfg

    # The render must not touch the user's config.json or Chrome profile.
    cfg.save_config = lambda *a, **k: None
    cfg.ensure_download_dir = lambda *a, **k: None

    import ui.logic as logic
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import Theme, setTheme

    import app as app_module
    from ui.worker_bridge import WorkerBridge

    os.makedirs(args.out, exist_ok=True)
    scale_token = str(args.scale)

    app = QApplication([])

    for theme, theme_name in ((Theme.LIGHT, "light"), (Theme.DARK, "dark")):
        setTheme(theme)
        window = app_module.MainWindow(
            config=SAMPLE_CONFIG, worker=InertWorker(WorkerBridge()))
        # Mica can only be painted by the DWM behind a real window; offscreen
        # it would leave the background fully transparent (rendering as
        # white). Disabling it makes the window paint the theme's solid
        # background colour — the same fallback the app uses on Windows 10.
        window.setMicaEffectEnabled(False)
        window.resize(window.minimumSize())
        window.show()
        _pump(app)
        page = window.download_page

        # --- Download states, each set through the public seams ---

        # idle-title: a URL with a saved checkpoint, no run.
        page.set_url_text("https://example.com/videos/")
        window.load_marker_checkpoint()
        _pump(app, 100)
        _grab(window, os.path.join(
            args.out, f"download-idle-title-{theme_name}-{scale_token}x.png"))

        # idle-range: the rare From/To mode.
        page.set_mode(logic.MODE_RANGE)
        _pump(app, 100)
        _grab(window, os.path.join(
            args.out, f"download-idle-range-{theme_name}-{scale_token}x.png"))

        # running: back on title mode, mid-run with the indeterminate bar.
        page.set_mode(logic.MODE_TITLE)
        page.display_checkpoint("Episode 215 — Example")
        page.set_url_text("https://example.com/videos/")
        page.set_status(logic.STAGE_DOWNLOADING_NEWER)
        page.set_running(True)
        _pump(app, 100)
        _grab(window, os.path.join(
            args.out, f"download-running-{theme_name}-{scale_token}x.png"))

        # finished: result line filled, back to Ready.
        page.set_running(False)
        page.set_status(logic.STAGE_READY)
        page.set_result("Finished: 12 downloaded, 0 failed, 0 skipped")
        _pump(app, 100)
        _grab(window, os.path.join(
            args.out, f"download-finished-{theme_name}-{scale_token}x.png"))

        # error: a problem line as the InfoBar the user would see.
        window.show_problem(
            "ERROR: could not load https://example.com/videos/")
        _pump(app)
        _grab(window, os.path.join(
            args.out, f"download-error-{theme_name}-{scale_token}x.png"))
        window.close_problem_bar()
        _pump(app, 100)

        # progress: a range run with the per-page video list populated.
        page.set_mode(logic.MODE_RANGE)
        page.set_url_text("https://example.com/videos/")
        if not window.start_run():
            raise RuntimeError("could not start the sample range run")
        run_id = window.current_run.run_id
        long_title = ("A very long example video title that should elide "
                      "instead of clipping at the minimum window width")
        for n, count in ((1, 12), (2, 12), (3, 7)):
            videos = [{"id": (n, i), "title": f"Example video {n}-{i + 1}"}
                      for i in range(count)]
            if n == 3:
                videos[4]["title"] = long_title
            window.bridge.progress.emit(run_id, {
                "kind": "page", "page": n, "pages_total": 3,
                "videos": videos, "watched": 0})
            if n == 1:
                for i in range(count):
                    window.bridge.progress.emit(run_id, {
                        "kind": "video", "id": (1, i), "state": "done"})
            elif n == 2:
                for i in range(count):
                    window.bridge.progress.emit(run_id, {
                        "kind": "video", "id": (2, i),
                        "state": "failed" if i == 5 else "done"})
            else:
                for i in range(3):
                    window.bridge.progress.emit(run_id, {
                        "kind": "video", "id": (3, i), "state": "done"})
                window.bridge.progress.emit(run_id, {
                    "kind": "video", "id": (3, 4), "state": "active"})
                window.bridge.progress.emit(run_id, {
                    "kind": "percent", "id": (3, 4), "percent": 68.0})
        _pump(app, 300)
        _grab(window, os.path.join(
            args.out, f"download-progress-{theme_name}-{scale_token}x.png"))

        # --- The other two pages ---

        window.log("Opening browser...")
        window.log("Working on the page...")
        window.log("Ended with no result. See Activity.")
        window.switchTo(window.activity_page)
        _pump(app, 400)  # the page switch animation is 250 ms
        _grab(window, os.path.join(
            args.out, f"activity-{theme_name}-{scale_token}x.png"))

        window.switchTo(window.settings_page)
        _pump(app, 400)
        _grab(window, os.path.join(
            args.out, f"settings-{theme_name}-{scale_token}x.png"))

        window.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
