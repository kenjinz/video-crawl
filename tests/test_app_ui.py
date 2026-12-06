"""UI regression tests for the refreshed Tk main window.

Every test builds the real App on its own Tk root with a temp config.json and
stubbed backends, dialogs and detectors, then drives the real widgets and
handlers. Nothing here starts a browser, contacts a site or downloads a file.
No Tk root is created at import time: under pytest's output capture, a root
that outlives the collection step makes later interpreters start unreliably.
Each test is skipped instead on a host where Tk cannot start.
"""

import copy
import gc
import json
import re
import threading
import time
from types import SimpleNamespace
from unittest import mock

import pytest
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import app as app_module
import config
from app import App

URL = "https://example.com/video-category/a/"
OTHER_URL = "https://other.example.com/video-category/b/"
CHECKPOINT = "[A] Alpha"
NO_CHECKPOINT = "Saved checkpoint: none for this URL"
IDLE = {"start": "normal", "marker": "normal", "stop": "disabled"}
RUNNING = {"start": "disabled", "marker": "disabled", "stop": "normal"}
# Tk scaling is pixels per point. Windows starts at 96 DPI for 100%.
WINDOWS_SCALINGS = [
    pytest.param(96 / 72, id="100-percent"),
    pytest.param(144 / 72, id="150-percent"),
    pytest.param(168 / 72, id="175-percent"),
]


def complete_summary(**overrides):
    """What MarkerRangeDownloader returns for a run that reached its marker."""
    summary = {
        "matched": True, "reason": "matched", "completed": 2, "total": 2,
        "failed": 0, "failures": [], "skipped": 0, "checkpoint_candidate": CHECKPOINT,
    }
    summary.update(overrides)
    return summary


def descendants(widget):
    """Every widget below widget, depth first."""
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def inside(widget, ancestor):
    """True when widget is ancestor or lives inside it."""
    while widget is not None:
        if widget is ancestor:
            return True
        widget = widget.master
    return False


def pick(widgets, **options):
    """The widgets whose option values equal the given ones."""
    return [widget for widget in widgets
            if all(str(widget.cget(option)) == value
                   for option, value in options.items())]


def only(widgets, description):
    """The single widget in widgets, with a message when that is not so."""
    assert len(widgets) == 1, f"expected one {description}, found {len(widgets)}"
    return widgets[0]


def window_widgets(gui, kind):
    """Widgets of one kind in the main window, not in Details or Settings."""
    return [widget for widget in descendants(gui.root)
            if isinstance(widget, kind) and widget.winfo_toplevel() is gui.root]


def widgets_under(widget, kind):
    """Widgets of one kind anywhere below widget."""
    return [child for child in descendants(widget) if isinstance(child, kind)]


def controls(gui):
    """The main-window controls by role, found through the real widget tree."""
    app = gui.app
    entries = window_widgets(gui, ttk.Entry)
    buttons = window_widgets(gui, ttk.Button)

    def variable(name):
        return str(getattr(app, name))

    remove = getattr(app, "_url_remove_btn", None)
    if not isinstance(remove, ttk.Button):
        remove = only(pick(buttons, text="Remove"), "Remove button")
    browse = only([button for button in buttons
                   if str(button.cget("text")).startswith("Browse")], "Browse button")
    return {
        "url": app._url_combo,
        "remove": remove,
        "path": only(pick(entries, textvariable=variable("_path_var")), "path entry"),
        "browse": browse,
        "title": only(pick(entries, textvariable=variable("_marker_title_var")),
                      "title entry"),
        "marker": app._marker_btn,
        "pagination on": only(
            pick(window_widgets(gui, ttk.Checkbutton),
                 variable=variable("_pagination_enabled_var")),
            "pagination checkbutton"),
        "start page": only(pick(entries, textvariable=variable("_start_page_var")),
                           "start page entry"),
        "end page": only(pick(entries, textvariable=variable("_end_page_var")),
                         "end page entry"),
        "page selector": only(
            pick(entries, textvariable=variable("_page_selector_var")),
            "page selector entry"),
        "start": app._start_btn,
        "stop": app._stop_btn,
        "settings": app._settings_btn,
        "details": app._details_btn,
    }


def variable_labels(gui):
    """The labels that show variable text and could grow without limit."""
    labels = window_widgets(gui, ttk.Label)
    names = ("_saved_checkpoint_var", "_status_var", "_progress_var", "_problem_var")
    return {name: only(pick(labels, textvariable=str(getattr(gui.app, name))), name)
            for name in names}


def box_in_window(window, widget):
    """(left, top, right, bottom) of widget, in pixels from the window's corner."""
    left = widget.winfo_rootx() - window.winfo_rootx()
    top = widget.winfo_rooty() - window.winfo_rooty()
    return left, top, left + widget.winfo_width(), top + widget.winfo_height()


def assert_inside_window(window, widgets, context):
    """Every widget is mapped and lies completely inside its window."""
    width, height = window.winfo_width(), window.winfo_height()
    for name, widget in widgets.items():
        assert widget.winfo_ismapped(), f"{name} is not mapped {context}"
        left, top, right, bottom = box_in_window(window, widget)
        assert left >= 0 and top >= 0, f"{name} starts outside the window {context}"
        assert right <= width and bottom <= height, f"{name} ends outside the window {context}"


def resize_to_minimum(gui, window):
    width, height = window.minsize()
    window.geometry(f"{width}x{height}")
    gui.settle()
    assert (window.winfo_width(), window.winfo_height()) == (width, height)


def spin(root, done, timeout):
    """Run the real Tk main loop until done() holds or timeout seconds pass.

    The main loop is needed rather than update(): the app's download threads
    hand their callbacks over with root.after(), which only succeeds while the
    main thread is inside mainloop().
    """
    deadline = time.monotonic() + timeout
    outcome = {"pending": False, "error": None}

    def tick():
        try:
            finished = bool(done())
        except Exception as exc:
            outcome["error"] = exc
            finished = True
        if not finished and time.monotonic() < deadline:
            root.after(20, tick)
            return
        outcome["pending"] = not finished
        root.quit()

    root.after(20, tick)
    root.mainloop()
    return outcome


class Harness:
    """The real App on its own Tk root, with the stubs it talks to."""

    def __init__(self, app, root, config_path, settings, dialogs, factories):
        self.app = app
        self.root = root
        self.config_path = config_path
        self.settings = settings
        self.dialogs = dialogs
        self.browser_factory, self.orchestrator_factory, self.marker_factory = factories
        self.browser = self.browser_factory.return_value
        self.orchestrator = self.orchestrator_factory.return_value
        self.marker = self.marker_factory.return_value
        self._on_close = []
        self.callback_errors = []
        root.report_callback_exception = lambda *error: self.callback_errors.append(error)

    def settle(self):
        """Process pending events and idle layout once."""
        self.root.update_idletasks()
        self.root.update()
        self.raise_callback_error()

    def raise_callback_error(self):
        if self.callback_errors:
            _, error, traceback = self.callback_errors.pop(0)
            raise error.with_traceback(traceback)

    def wait_until(self, done, timeout=10.0):
        """Run the main loop until done() holds; fail if it never does."""
        def check():
            self.raise_callback_error()
            return done()

        outcome = spin(self.root, check, timeout)
        if outcome["error"] is not None:
            raise outcome["error"]
        assert not outcome["pending"], "timed out waiting for the app"

    def release_on_close(self, release):
        """Undo a hold on a running download when the test ends."""
        self._on_close.append(release)

    def transcript(self):
        """The full text of the Details transcript."""
        return self.app._log_text.get("1.0", "end-1c")

    def saved_config(self):
        """The config as last written to the temp config.json."""
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def close(self):
        for release in self._on_close:
            release()
        if self.app._running:
            spin(self.root, lambda: not self.app._running, 5.0)
        self.root.destroy()
        self.raise_callback_error()


def base_settings(tmp_path, **overrides):
    """A complete config whose distinct values tell the Settings fields apart."""
    settings = copy.deepcopy(config.DEFAULT_CONFIG)
    settings.update({
        "download_dir": str(tmp_path / "downloads"),
        "adguard_extension_path": "C:\\ext\\adguard",
        "chrome_user_data_dir": "C:\\chrome-profile",
        "yt_dlp_format": "bv*[height<=720]+ba/b",
        "timeout_page_load": 12345,
        "timeout_between_videos": 678,
        "url_history": [],
        "marker_checkpoints": {},
    })
    settings.update(overrides)
    return settings


def new_root(scaling=None):
    """A fresh Tk root with the scaling set, or a skipped test without Tk.

    A start that fails right after another interpreter was torn down is retried,
    because that failure is spurious on Windows; Tk counts as unavailable only
    when every attempt fails.
    """
    for _ in range(4):
        try:
            root = tk.Tk()
        except tk.TclError as failure:
            error = failure
            continue
        if scaling is not None:
            root.tk.call("tk", "scaling", scaling)
        return root
    pytest.skip(f"Tk is unavailable: {error}")


def build_harness(tmp_path, monkeypatch, index, scaling, overrides):
    """Create App() on a fresh root with a temp config and stubbed dependencies."""
    settings = base_settings(tmp_path, **overrides)
    config_path = tmp_path / f"config{index}.json"
    # Write the config first: for a missing file load_config() returns a shallow
    # copy of DEFAULT_CONFIG, whose nested dicts the app must never mutate.
    config_path.write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_FILE", str(config_path))
    dialogs = SimpleNamespace(
        warning=mock.Mock(return_value="ok"),
        error=mock.Mock(return_value="ok"),
        info=mock.Mock(return_value="ok"),
        askdirectory=mock.Mock(return_value=""),
    )
    monkeypatch.setattr(app_module.messagebox, "showwarning", dialogs.warning)
    monkeypatch.setattr(app_module.messagebox, "showerror", dialogs.error)
    monkeypatch.setattr(app_module.messagebox, "showinfo", dialogs.info)
    monkeypatch.setattr(app_module.filedialog, "askdirectory", dialogs.askdirectory)
    factories = (
        mock.Mock(return_value=mock.Mock(launch=mock.AsyncMock(), close=mock.AsyncMock())),
        mock.Mock(return_value=mock.Mock(run=mock.AsyncMock(return_value={
            "downloaded": [], "failed": [], "skipped": [],
        }))),
        mock.Mock(return_value=mock.Mock(run=mock.AsyncMock())),
    )
    monkeypatch.setattr(app_module, "BrowserManager", factories[0])
    monkeypatch.setattr(app_module, "DownloadOrchestrator", factories[1])
    monkeypatch.setattr(app_module, "MarkerRangeDownloader", factories[2])
    detector = mock.Mock(return_value="")
    # app.py imports the detector by name, so its own reference is the one used.
    monkeypatch.setattr(app_module, "auto_detect_adguard_extension_path", detector)
    monkeypatch.setattr(config, "auto_detect_adguard_extension_path", detector)
    root = new_root(scaling)  # scaling is set before App() builds any widget
    monkeypatch.setattr(tk, "Tk", lambda *args, **kwargs: root)
    try:
        app = App()
    except BaseException:
        root.destroy()
        raise
    return Harness(app, root, config_path, settings, dialogs, factories)


@pytest.fixture
def gui_factory(tmp_path, monkeypatch):
    """Build Harness objects; every root is destroyed when the test ends."""
    made = []

    def make(scaling=None, **overrides):
        harness = build_harness(tmp_path, monkeypatch, len(made), scaling, overrides)
        made.append(harness)
        return harness

    yield make
    for harness in reversed(made):
        harness.close()
    # Drop the harnesses now, so Tk deletes each interpreter before the next
    # test creates its own.
    made.clear()
    gc.collect()


@pytest.fixture
def gui(gui_factory):
    return gui_factory()


def states(gui):
    """The ttk state of the three action buttons, by role."""
    buttons = (("start", "_start_btn"), ("marker", "_marker_btn"), ("stop", "_stop_btn"))
    return {role: str(getattr(gui.app, name).cget("state")) for role, name in buttons}


def fill_with_long_text(gui):
    """Put very long strings in every variable of the main window."""
    filler = "x" * 500
    app = gui.app
    app._url_var.set("https://example.com/" + filler)
    app._path_var.set("C:\\" + "long path \\" * 60)
    app._marker_title_var.set('[作者] "Café" 100% [brackets] ' + filler)
    app._saved_checkpoint_var.set("Saved checkpoint: " + filler)
    app._status_var.set(filler)
    app._progress_var.set(filler)
    app._problem_var.set("Last error: " + filler)


class TestGeometry:
    """AC-LAYOUT: controls fit at the opening and minimum sizes."""

    def test_window_opens_compact_with_room_for_content(self, gui_factory):
        gui = gui_factory(scaling=96 / 72)
        gui.settle()
        root = gui.root
        assert root.minsize() == (700, 500)
        assert root.winfo_width() >= 900
        assert 500 <= root.winfo_height() < 700
        assert root.winfo_height() >= root.winfo_reqheight()
        assert_inside_window(root, {**controls(gui), **variable_labels(gui)}, "at startup")

    @pytest.mark.parametrize("long_text", [False, True], ids=["short-text", "long-text"])
    @pytest.mark.parametrize("scaling", WINDOWS_SCALINGS)
    def test_main_controls_fit_at_initial_and_minimum_size(self, gui_factory, scaling, long_text):
        gui = gui_factory(scaling=scaling)
        if long_text:
            fill_with_long_text(gui)
        gui.settle()
        if scaling == 96 / 72:
            assert gui.root.minsize() == (700, 500)
        widgets = controls(gui)
        for size in ("initial", "minimum"):
            if size == "minimum":
                resize_to_minimum(gui, gui.root)
            context = f"at {size} size and scaling {scaling:.3f}"
            assert_inside_window(gui.root, {**widgets, **variable_labels(gui)}, context)
            for name in ("start page", "end page", "page selector", "stop"):
                widget = widgets[name]
                assert widget.winfo_width() >= widget.winfo_reqwidth(), f"{name} clipped {context}"
                assert widget.winfo_height() >= widget.winfo_reqheight(), f"{name} clipped {context}"


MAIN_ORDER = [
    "url", "remove", "path", "browse", "title", "marker", "pagination on",
    "start page", "end page", "page selector", "start", "stop", "details", "settings",
]


def focus_cycle(start):
    """The widgets Tab reaches from start, in order, before it returns to start."""
    cycle, widget = [], start.tk_focusNext()
    while widget is not start and len(cycle) < 100:
        cycle.append(widget)
        widget = widget.tk_focusNext()
    return cycle


class TestKeyboard:
    """Tab follows the visual order and the keyboard operates the buttons."""

    def test_tab_reaches_every_control_in_visual_order(self, gui):
        gui.settle()
        app = gui.app
        assert app._url_combo.winfo_viewable(), "the main window is not viewable"
        by_widget = {widget: role for role, widget in controls(gui).items()}
        # Tab skips a disabled Stop; enable it to see the complete order.
        assert app._stop_btn not in focus_cycle(app._url_combo)
        app._stop_btn.configure(state=tk.NORMAL)
        cycle = [app._url_combo, *focus_cycle(app._url_combo)]
        assert [by_widget[widget] for widget in cycle if widget in by_widget] == MAIN_ORDER

    def test_space_on_the_start_button_starts_a_download(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        app._start_btn.focus_force()
        gui.settle()
        assert gui.root.focus_get() is app._start_btn
        app._start_btn.event_generate("<KeyPress-space>")
        app._start_btn.event_generate("<KeyRelease-space>")
        gui.wait_until(lambda: app._progress_var.get() and not app._running)
        gui.orchestrator.run.assert_awaited_once()

    def test_escape_hides_the_details_window(self, gui):
        gui.settle()
        gui.app._show_details()
        gui.settle()
        window = gui.app._log_window
        gui.app._log_text.focus_force()
        gui.settle()
        assert window.focus_get() is gui.app._log_text
        gui.app._log_text.event_generate("<Escape>")
        gui.settle()
        assert window.state() == "withdrawn"


def ten_urls():
    return [f"https://site{index}.example.com/category/" for index in range(10)]


class TestUrlHistory:
    """AC-PRESERVE: the URL history combobox keeps its behaviour."""

    def test_combobox_lists_the_saved_history_most_recent_first(self, gui_factory):
        history = ten_urls()
        gui = gui_factory(url_history=history)
        gui.settle()
        assert tuple(gui.app._url_combo.cget("values")) == tuple(history)

    def test_download_all_remembers_the_url_first_without_growing_past_ten(self, gui_factory):
        gui = gui_factory(url_history=ten_urls())
        gui.settle()
        new_url = "https://new.example.com/category/"
        gui.app._url_var.set(new_url)
        gui.app._start_btn.invoke()
        gui.wait_until(lambda: not gui.app._running)
        saved = gui.saved_config()["url_history"]
        assert saved == [new_url] + ten_urls()[:9]
        assert gui.app.config["url_history"] == saved
        assert tuple(gui.app._url_combo.cget("values")) == tuple(saved)

    def test_remove_deletes_the_url_but_keeps_its_checkpoint(self, gui_factory):
        gui = gui_factory(url_history=[URL, OTHER_URL], marker_checkpoints={URL: CHECKPOINT})
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        app._marker_title_var.set("typed")
        app._saved_checkpoint_var.set("Saved checkpoint: typed")
        controls(gui)["remove"].invoke()
        gui.settle()
        saved = gui.saved_config()
        assert saved["url_history"] == [OTHER_URL]
        assert saved["marker_checkpoints"] == {URL: CHECKPOINT}
        assert app._url_var.get() == ""
        assert app._marker_title_var.get() == ""
        assert app._saved_checkpoint_var.get() == NO_CHECKPOINT
        assert tuple(app._url_combo.cget("values")) == (OTHER_URL,)


class TestCheckpoints:
    """AC-PRESERVE: checkpoint auto-fill and persistence."""

    def test_selecting_a_known_url_fills_its_checkpoint(self, gui_factory):
        gui = gui_factory(marker_checkpoints={URL: CHECKPOINT})
        gui.settle()
        gui.app._marker_title_var.set("typed")
        gui.app._url_var.set(URL)
        gui.app._url_combo.event_generate("<<ComboboxSelected>>")
        gui.settle()
        assert gui.app._marker_title_var.get() == CHECKPOINT
        assert gui.app._saved_checkpoint_var.get() == f"Saved checkpoint: {CHECKPOINT}"

    def test_selecting_an_unknown_url_clears_the_checkpoint(self, gui_factory):
        gui = gui_factory(marker_checkpoints={URL: CHECKPOINT})
        gui.settle()
        gui.app._marker_title_var.set("typed")
        gui.app._url_var.set(OTHER_URL)
        gui.app._url_combo.event_generate("<<ComboboxSelected>>")
        gui.settle()
        assert gui.app._marker_title_var.get() == ""
        assert gui.app._saved_checkpoint_var.get() == NO_CHECKPOINT

    def test_leaving_the_url_field_loads_the_checkpoint(self, gui_factory):
        gui = gui_factory(marker_checkpoints={URL: CHECKPOINT})
        gui.settle()
        app = gui.app
        app._url_combo.focus_force()
        gui.settle()
        assert gui.root.focus_get() is app._url_combo
        app._url_var.set(URL)
        controls(gui)["path"].focus_set()
        gui.settle()
        assert app._marker_title_var.get() == CHECKPOINT
        assert app._saved_checkpoint_var.get() == f"Saved checkpoint: {CHECKPOINT}"

    def test_complete_marker_run_saves_and_refills_the_checkpoint(self, gui):
        gui.settle()
        gui.marker.run.return_value = complete_summary()
        gui.app._url_var.set(URL)
        gui.app._marker_title_var.set("any title")
        gui.app._marker_btn.invoke()
        gui.wait_until(lambda: not gui.app._running)
        assert gui.saved_config()["marker_checkpoints"] == {URL: CHECKPOINT}
        assert gui.app._marker_title_var.get() == CHECKPOINT
        assert gui.app._saved_checkpoint_var.get() == f"Saved checkpoint: {CHECKPOINT}"
        assert "2 downloaded, 0 failed, 0 skipped" in gui.app._progress_var.get()


class TestMarkerFlow:
    """The Download up to title button and its Stop button."""

    @pytest.mark.parametrize(("url", "title", "warning"), [
        ("", "any title", ("No URL", "Please enter a URL to process.")),
        (URL, "", ("No title", "Enter part of the title of the video to stop at.")),
    ])
    def test_missing_url_or_title_warns_and_starts_nothing(self, gui, url, title, warning):
        gui.settle()
        threads_before = set(threading.enumerate())
        gui.app._url_var.set(url)
        gui.app._marker_title_var.set(title)
        gui.app._marker_btn.invoke()
        gui.settle()
        gui.dialogs.warning.assert_called_once_with(*warning)
        assert gui.marker_factory.call_count == 0
        assert not gui.app._running
        assert states(gui) == IDLE
        assert set(threading.enumerate()) <= threads_before

    def test_running_marker_download_can_be_stopped(self, gui):
        gui.settle()
        entered, release = threading.Event(), threading.Event()
        gui.release_on_close(release.set)

        async def run(_url, _title):
            entered.set()
            release.wait(10)
            return complete_summary()

        gui.marker.run = mock.AsyncMock(side_effect=run)
        gui.app._url_var.set(URL)
        gui.app._marker_title_var.set("any title")
        gui.app._marker_btn.invoke()
        assert states(gui) == RUNNING
        assert gui.app._status_var.get() == "Searching for title..."
        gui.wait_until(entered.is_set)
        gui.app._stop_btn.invoke()
        assert gui.app._status_var.get() == "Stop requested"
        gui.marker.request_stop.assert_called_once_with()
        assert str(gui.app._stop_btn.cget("state")) == "disabled"
        release.set()
        gui.wait_until(lambda: not gui.app._running)
        assert states(gui) == IDLE
        assert gui.app._status_var.get() == "Ready"

    def test_failed_videos_warn_once_and_set_the_problem_line(self, gui):
        gui.settle()
        failure = {
            "title": "[B] Bravo",
            "reason": "Could not resolve a video URL",
            "url": "https://example.com/video/bravo/",
        }
        failure_line = (f"[dl] FAILED after 6 attempts: {failure['title']} — "
                        f"{failure['reason']} ({failure['url']})")

        async def run(_url, _title):
            gui.marker_factory.call_args.args[1](failure_line)  # the app's log callback
            return complete_summary(total=2, completed=1, failed=1, failures=[failure])

        gui.marker.run = mock.AsyncMock(side_effect=run)
        gui.app._url_var.set(URL)
        gui.app._marker_title_var.set("any title")
        gui.app._marker_btn.invoke()
        gui.wait_until(lambda: not gui.app._running)
        gui.dialogs.warning.assert_called_once()
        title, message = gui.dialogs.warning.call_args.args[:2]
        assert title == "Video downloads failed"
        assert failure["title"] in message
        assert "See the log for details." in message
        gui.wait_until(lambda: gui.app._problem_var.get() != "")
        assert gui.app._problem_var.get() == "Last error: " + failure_line


class TestDownloadAllFlow:
    """The Start download all button, from validation to the final summary."""

    @pytest.mark.parametrize(("start_page", "end_page", "message"), [
        ("abc", "1", "Page numbers must be integers."),
        ("0", "1", "Page numbers must be >= 1."),
        ("3", "2", "End page must be >= start page."),
    ])
    def test_bad_page_numbers_show_the_existing_error_and_save_nothing(
            self, gui, monkeypatch, start_page, end_page, message):
        gui.settle()
        save = mock.Mock()
        monkeypatch.setattr(app_module, "save_config", save)
        gui.app._url_var.set(URL)
        gui.app._start_page_var.set(start_page)
        gui.app._end_page_var.set(end_page)
        gui.app._start_btn.invoke()
        gui.settle()
        gui.dialogs.error.assert_called_once_with("Invalid", message)
        save.assert_not_called()
        assert gui.browser_factory.call_count == 0
        assert not gui.app._running
        assert states(gui) == IDLE

    def test_valid_run_saves_pagination_and_reports_the_summary(self, gui):
        gui.settle()
        gui.orchestrator.run.return_value = {
            "downloaded": ["a", "b", "c"], "failed": ["f"], "skipped": ["s", "t"]}
        app = gui.app
        app._url_var.set(URL)
        app._pagination_enabled_var.set(True)
        app._start_page_var.set("2")
        app._end_page_var.set("5")
        app._page_selector_var.set(".pager a")
        app._start_btn.invoke()
        assert str(app._start_btn.cget("state")) == "disabled"
        gui.wait_until(lambda: not app._running)
        saved = gui.saved_config()["pagination"]
        wanted = {"enabled": True, "start_page": 2, "end_page": 5,
                  "page_number_selector": ".pager a"}
        assert {key: saved[key] for key in wanted} == wanted
        gui.browser.close.assert_awaited_once()
        assert gui.browser_factory.call_args.args[0] is app.config
        assert "3 downloaded, 1 failed, 2 skipped" in app._progress_var.get()
        assert (app._status_var.get(), str(app._stop_btn.cget("state"))) == ("Ready", "disabled")

    def test_browser_launch_failure_sets_the_problem_line_and_restores_the_buttons(self, gui):
        gui.settle()
        gui.browser.launch.side_effect = RuntimeError("no chromium")
        gui.app._url_var.set(URL)
        gui.app._start_btn.invoke()
        gui.wait_until(lambda: not gui.app._running)
        gui.wait_until(lambda: gui.app._problem_var.get() != "")
        problem = gui.app._problem_var.get()
        assert problem == "Last error: ERROR launching browser: no chromium"
        assert "browser component" not in problem  # the guidance stays in the transcript
        assert "The browser component may be missing or corrupt." in gui.transcript()
        assert gui.app._status_var.get() == "Ready"
        assert (states(gui)["start"], states(gui)["stop"]) == ("normal", "disabled")


def principal_status(app):
    return app._status_var.get().casefold()


def displayed_result(app):
    return f"{app._status_var.get()} {app._progress_var.get()}".strip().casefold()


def pause_download(gui):
    release = threading.Event()
    gui.release_on_close(release.set)
    return release


class TestRunStatus:
    @pytest.mark.parametrize("multiline", [False, True], ids=["single-line", "multiline-label"])
    def test_marker_search_then_download_has_no_invented_counts(self, gui_factory, multiline):
        gui = gui_factory(scaling=168 / 72)
        gui.settle()
        app = gui.app
        resize_to_minimum(gui, gui.root)
        search_finished = pause_download(gui)
        download_finished = pause_download(gui)
        title = "a long marker title " * 30
        app._url_var.set(URL)
        app._marker_title_var.set(title)
        app._progress_var.set("Previous result")
        scan_line = f"[scan] page 1: {URL}"
        matched_label = f"{title.strip()}\ncontinued on a second line" if multiline else title
        match_line = f"Marker matched: '{matched_label}'. Downloading 2 video(s)."
        video_line = "[dl] 1. Example Author - Example video"

        async def run(_url, _title):
            log = gui.marker_factory.call_args.args[1]
            log(scan_line)
            assert search_finished.wait(10)
            log(match_line)
            log(video_line)
            assert download_finished.wait(10)
            return complete_summary()

        gui.marker.run.side_effect = run
        app._marker_btn.invoke()
        gui.wait_until(lambda: scan_line in gui.transcript())
        assert "search" in principal_status(app)
        assert "previous result" not in displayed_result(app)
        assert not re.search(r"\b\d+\s+(downloaded|failed|skipped)\b", displayed_result(app))

        search_finished.set()
        gui.wait_until(lambda: video_line in gui.transcript())
        assert match_line in gui.transcript()
        assert "download" in principal_status(app)
        assert not re.search(r"\b\d+\s+(downloaded|failed|skipped)\b", displayed_result(app))
        status = variable_labels(gui)["_status_var"]
        assert_inside_window(gui.root, {"status": status, "Stop": app._stop_btn},
                             "while downloading at 175% DPI")
        assert app._stop_btn.instate(["!disabled"])

        download_finished.set()
        gui.wait_until(lambda: not app._running)
        assert "2 downloaded" in displayed_result(app)
        assert gui.saved_config()["marker_checkpoints"] == {URL: CHECKPOINT}

    @pytest.mark.parametrize(("reason", "matched", "words"), [
        ("matched", True, r"no (new|videos)"),
        ("cap_reached", False, r"not found|no match"),
        ("render_failed", False, r"error|failed|could not|couldn't"),
        ("stopped", False, r"stopped|cancelled"),
    ])
    def test_marker_terminal_result_matches_backend_outcome(self, gui, reason, matched, words):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        app._marker_title_var.set("Cutoff title")
        gui.marker.run.return_value = complete_summary(
            reason=reason, matched=matched, total=0, completed=0, pages_scanned=3,
            checkpoint_candidate=CHECKPOINT if matched else "",
        )
        app._marker_btn.invoke()
        gui.wait_until(lambda: not app._running)
        result = displayed_result(app)
        assert re.search(words, result), result
        if reason == "render_failed":
            assert "not found" not in result
        assert gui.saved_config()["marker_checkpoints"] == ({URL: CHECKPOINT} if matched else {})

    def test_interrupted_marker_result_reports_unfinished_videos(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        app._marker_title_var.set("Cutoff title")
        gui.marker.run.return_value = complete_summary(
            reason="stopped", total=3, completed=1, skipped=2,
        )
        app._marker_btn.invoke()
        gui.wait_until(lambda: not app._running)
        result = displayed_result(app)
        assert "stopped" in result and "1 downloaded" in result
        assert re.search(r"2 (unfinished|not finished|not completed)", result), result
        assert gui.saved_config()["marker_checkpoints"] == {}

    def test_download_all_opening_work_and_partial_result_follow_backend(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        app._progress_var.set("Previous result")
        launch_started = threading.Event()
        launch_finished = pause_download(gui)
        discovery_finished = pause_download(gui)
        run_finished = pause_download(gui)
        discovering = "Discovering video links on current page..."
        video_started = "\n--- Video 1/3 ---"

        async def launch():
            launch_started.set()
            assert launch_finished.wait(10)

        async def run(_url):
            log = gui.orchestrator_factory.call_args.args[2]
            log(discovering)
            assert discovery_finished.wait(10)
            log("Found 3 video links on this page")
            log(video_started)
            assert run_finished.wait(10)
            return {"downloaded": ["ok"], "failed": ["error"], "skipped": ["skip"],
                    "videos_found": 3, "pages_processed": 1}

        gui.browser.launch.side_effect = launch
        gui.orchestrator.run.side_effect = run
        app._start_btn.invoke()
        gui.wait_until(launch_started.is_set)
        assert "browser" in principal_status(app)
        assert "previous result" not in displayed_result(app)
        launch_finished.set()
        gui.wait_until(lambda: discovering in gui.transcript())
        assert re.search(r"working|discover|find|search", principal_status(app))
        discovery_finished.set()
        gui.wait_until(lambda: video_started in gui.transcript())
        assert "downloading" in principal_status(app)
        assert not re.search(r"\b\d+\s+(downloaded|failed|skipped)\b", displayed_result(app))
        run_finished.set()
        gui.wait_until(lambda: not app._running)
        result = displayed_result(app)
        assert all(count in result for count in ("1 downloaded", "1 failed", "1 skipped"))
        assert "partial" in result

    def test_download_all_reports_partial_page_coverage_even_without_failed_downloads(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        app._pagination_enabled_var.set(True)
        app._start_page_var.set("1")
        app._end_page_var.set("3")

        async def run(_url):
            log = gui.orchestrator_factory.call_args.args[2]
            log("Pagination enabled: pages 1 to 3")
            log("PAGE 1 of 3")
            log("Could not navigate to page 2. Stopping pagination.")
            return {"page_url": URL, "downloaded": ["ok"], "failed": [], "skipped": [],
                    "videos_found": 1, "pages_processed": 1}

        gui.orchestrator.run.side_effect = run
        app._start_btn.invoke()
        gui.wait_until(lambda: not app._running)
        result = displayed_result(app)
        assert "1 downloaded" in result and "completed:" not in result, result
        assert re.search(r"1\s*(?:/|of)\s*3\s+pages?", result), result

    def test_stop_during_browser_launch_is_not_forwarded_and_run_completes(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        launch_started = threading.Event()
        launch_finished = pause_download(gui)

        async def launch():
            launch_started.set()
            assert launch_finished.wait(10)

        gui.browser.launch.side_effect = launch
        gui.orchestrator.run.return_value = {
            "page_url": URL, "downloaded": ["ok"], "failed": [], "skipped": [],
            "videos_found": 1, "pages_processed": 1,
        }
        app._start_btn.invoke()
        gui.wait_until(launch_started.is_set)
        app._stop_btn.invoke()
        gui.orchestrator_factory.assert_not_called()
        launch_finished.set()
        gui.wait_until(lambda: not app._running)
        gui.orchestrator.request_stop.assert_not_called()
        result = displayed_result(app)
        assert "completed" in result and "1 downloaded" in result, result
        assert "stop" not in result

    @pytest.mark.parametrize("interrupted", [True, False], ids=["confirmed-stop", "late-stop"])
    def test_download_all_stop_reports_only_confirmed_interruption(self, gui, interrupted):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        entered = threading.Event()
        finish = pause_download(gui)

        async def run(_url):
            entered.set()
            assert finish.wait(10)
            if interrupted:
                gui.orchestrator_factory.call_args.args[2]("Stopped by user at video 2/3")
            return {"page_url": URL, "downloaded": ["ok"], "failed": [],
                    "skipped": ["a", "b"] if interrupted else [],
                    "videos_found": 3 if interrupted else 1, "pages_processed": 1}

        gui.orchestrator.run.side_effect = run
        app._start_btn.invoke()
        gui.wait_until(entered.is_set)
        app._stop_btn.invoke()
        gui.orchestrator.request_stop.assert_called_once_with()
        assert re.search(r"stopping|stop requested", principal_status(app))
        finish.set()
        gui.wait_until(lambda: not app._running)
        result = displayed_result(app)
        assert "1 downloaded" in result
        if interrupted:
            assert "stopped" in result and "stop requested" not in result, result
            assert re.search(r"2 (unfinished|skipped|not finished|not completed)", result), result
        else:
            assert "completed" in result and "stop" not in result, result

    def test_download_all_reports_no_videos_after_empty_discovery(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)

        async def run(_url):
            log = gui.orchestrator_factory.call_args.args[2]
            log("Discovering video links on current page...")
            log("Found 0 video links on this page")
            log("No video links found on this page.")
            return {"downloaded": [], "failed": [], "skipped": [],
                    "videos_found": 0, "pages_processed": 1}

        gui.orchestrator.run.side_effect = run
        app._start_btn.invoke()
        gui.wait_until(lambda: not app._running)
        result = displayed_result(app)
        assert re.search(r"no (new )?videos|nothing to download", result), result

    def test_download_all_launch_failure_does_not_display_a_success_or_counts(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        gui.browser.launch.side_effect = RuntimeError("browser launch failed")
        app._start_btn.invoke()
        gui.wait_until(lambda: not app._running)
        gui.wait_until(lambda: "browser launch failed" in gui.transcript())
        terminal = displayed_result(app)
        assert re.search(r"error|failed|no result|could not finish", terminal), terminal
        assert "browser launch failed" in app._problem_var.get()
        assert not re.search(r"\b\d+\s+(downloaded|failed|skipped)\b", terminal)

    def test_stop_during_browser_cleanup_does_not_override_known_result(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        close_entered = threading.Event()
        close_finished = pause_download(gui)
        gui.orchestrator.run.return_value = {
            "downloaded": ["completed video"], "failed": [], "skipped": [],
            "videos_found": 1, "pages_processed": 1,
        }

        async def close():
            close_entered.set()
            assert close_finished.wait(10)

        gui.browser.close.side_effect = close
        app._start_btn.invoke()
        gui.wait_until(lambda: close_entered.is_set() and
                       "1 downloaded" in displayed_result(app))
        app._stop_btn.invoke()
        gui.settle()
        assert "1 downloaded" in displayed_result(app)
        assert not re.search(r"stop(ped|ping| requested)", displayed_result(app))
        close_finished.set()
        gui.wait_until(lambda: not app._running)

    def test_late_phase_and_stop_do_not_replace_finished_marker_result(self, gui):
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        app._marker_title_var.set("Cutoff title")
        gui.marker.run.return_value = complete_summary()
        app._marker_btn.invoke()
        gui.wait_until(lambda: not app._running)
        terminal = displayed_result(app)
        assert "2 downloaded" in terminal

        # Simulate a backend phase message already in flight when the run ended.
        log = gui.marker_factory.call_args.args[1]
        late_phase = "Marker matched: 'Cutoff title'. Downloading 2 video(s)."
        log(late_phase)
        app._stop_btn.invoke()
        gui.wait_until(lambda: late_phase in gui.transcript())
        gui.marker.request_stop.assert_not_called()
        assert displayed_result(app) == terminal

    def test_overlap_stays_neutral_until_both_runs_end_and_keeps_checkpoint(
            self, gui_factory, monkeypatch):
        poll = App._poll_log_queue
        monkeypatch.setattr(App, "_poll_log_queue", lambda self: None)
        gui = gui_factory()
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        entered_all, entered_marker = threading.Event(), threading.Event()
        finish_all, finish_marker = pause_download(gui), pause_download(gui)
        failed_video = {"title": "overlap-only detail", "reason": "unavailable", "url": URL}
        error_line = f"[dl] FAILED after 6 attempts: overlap-only detail ({URL})"
        buffered_error = "ERROR: last overlap diagnostic"

        async def all_run(_url):
            entered_all.set()
            assert finish_all.wait(10)
            gui.orchestrator_factory.call_args.args[2](buffered_error)
            return {"downloaded": ["all result"], "failed": [], "skipped": [],
                    "videos_found": 1, "pages_processed": 1}

        async def marker_run(_url, _title):
            log = gui.marker_factory.call_args.args[1]
            log(f"[scan] page 1: {URL}")
            log(error_line)
            entered_marker.set()
            assert finish_marker.wait(10)
            return complete_summary(completed=1, failed=1, failures=[failed_video])

        gui.orchestrator.run.side_effect = all_run
        gui.marker.run.side_effect = marker_run
        app._start_btn.invoke()
        gui.wait_until(entered_all.is_set)
        assert app._marker_btn.instate(["!disabled"])
        app._marker_title_var.set("Cutoff title")
        app._marker_btn.invoke()
        gui.wait_until(entered_marker.is_set)
        poll(app)
        assert error_line in gui.transcript()
        combined = principal_status(app)
        assert re.search(r"both|two|multiple|downloads", combined), combined
        assert not re.search(r"\b\d+\s+(downloaded|failed|skipped)\b", displayed_result(app))
        assert not app._problem_var.get()

        finish_marker.set()
        gui.wait_until(lambda: app._marker_dl is None and principal_status(app) != combined)
        assert gui.saved_config()["marker_checkpoints"] == {URL: CHECKPOINT}
        assert "active" in principal_status(app)
        assert not re.search(r"\b\d+\s+(downloaded|failed|skipped)\b", displayed_result(app))
        assert not app._problem_var.get()
        assert not re.search(r"search|discover|starting|stopping", principal_status(app))

        finish_all.set()
        gui.wait_until(lambda: principal_status(app) == "ready")
        poll(app)
        assert not re.search(r"\b\d+\s+(downloaded|failed|skipped)\b", displayed_result(app))
        assert not app._problem_var.get()
        assert error_line in gui.transcript()
        assert buffered_error in gui.transcript()
        assert gui.saved_config()["marker_checkpoints"] == {URL: CHECKPOINT}


def detail_buttons(gui):
    """The ttk buttons inside the Details window."""
    return widgets_under(gui.app._log_window, ttk.Button)


class TestDetailsWindow:
    """AC-NOISE: the transcript lives in a reusable Details window."""

    @pytest.mark.parametrize("scaling", WINDOWS_SCALINGS[1:])
    def test_details_controls_fit_at_minimum_size(self, gui_factory, scaling):
        gui = gui_factory(scaling=scaling)
        gui.settle()
        gui.app._details_btn.invoke()
        window = gui.app._log_window
        resize_to_minimum(gui, window)
        clear = only(pick(detail_buttons(gui), text="Clear Log"), "Clear Log button")
        context = f"in Details at minimum size and scaling {scaling}"
        assert_inside_window(window, {"Clear Log": clear, "transcript": gui.app._log_text},
                             context)
        assert clear.winfo_height() >= clear.winfo_reqheight(), context
        assert clear.winfo_width() >= clear.winfo_reqwidth(), context

    def test_details_window_starts_hidden_and_out_of_focus(self, gui):
        gui.settle()
        window = gui.app._log_window
        assert window.state() == "withdrawn"
        assert not gui.app._log_text.winfo_ismapped()
        assert gui.app._log_text.winfo_toplevel() is window
        assert not window_widgets(gui, tk.Text), "the main window shows the transcript"
        focused = gui.root.focus_get()
        assert focused is None or not inside(focused, window)

    def test_details_window_is_reused_across_close_and_reopen(self, gui):
        gui.settle()
        app = gui.app
        window = app._log_window
        app._details_btn.invoke()
        gui.settle()
        assert window.state() == "normal"
        assert window.winfo_ismapped()
        assert not window.transient()
        assert gui.root.grab_current() is None
        app._log_message("kept line")
        gui.wait_until(lambda: "kept line" in gui.transcript())
        # Close it the way the window manager does.
        handler = window.tk.call("wm", "protocol", window._w, "WM_DELETE_WINDOW")
        assert handler, "Details has no WM_DELETE_WINDOW handler"
        window.tk.eval(handler)
        gui.settle()
        assert window.state() == "withdrawn"
        toplevels = [widget for widget in gui.root.winfo_children()
                     if isinstance(widget, tk.Toplevel)]
        app._show_details()
        app._hide_details()
        app._show_details()
        app._hide_details()
        gui.settle()
        assert app._log_window is window
        assert [widget for widget in gui.root.winfo_children()
                if isinstance(widget, tk.Toplevel)] == toplevels
        assert "kept line" in gui.transcript()

    def test_lines_logged_while_hidden_still_reach_the_transcript(self, gui):
        gui.settle()
        for line in ("hidden one", "hidden two"):
            gui.app._log_message(line)
        gui.wait_until(lambda: "hidden two" in gui.transcript())
        assert gui.app._log_window.state() == "withdrawn"
        assert gui.transcript().splitlines()[-2:] == ["hidden one", "hidden two"]

    def test_clear_log_empties_the_transcript_and_keeps_it_read_only(self, gui):
        gui.settle()
        app = gui.app
        app._show_details()
        gui.settle()
        app._log_message("to be cleared")
        gui.wait_until(lambda: "to be cleared" in gui.transcript())
        assert str(app._log_text.cget("state")) == "disabled"
        only(pick(detail_buttons(gui), text="Clear Log"), "Clear Log button").invoke()
        assert gui.transcript() == ""
        app._log_text.insert("end", "typed text")
        assert gui.transcript() == ""
        assert app._log_text.bind("<Key>") == ""  # nothing intercepts keys

    def test_transcript_uses_a_fixed_width_9_point_font(self, gui):
        gui.settle()
        font = tkfont.Font(root=gui.root, font=gui.app._log_text.cget("font"))
        assert font.actual("size") == 9
        assert font.measure("iiiiiiiiii") == font.measure("WWWWWWWWWW")


class TestProblemLine:
    """Only lines that start with a known error prefix reach the problem line."""

    def test_problem_line_is_a_label_on_the_main_window(self, gui):
        gui.settle()
        assert gui.app._problem_var.get() == ""
        labels = window_widgets(gui, ttk.Label)
        label = only(pick(labels, textvariable=str(gui.app._problem_var)), "problem label")
        assert label.winfo_ismapped()
        assert str(label.cget("style")) == "Problem.TLabel"

    @pytest.mark.parametrize(("line", "expected"), [
        ("ERROR: boom", "Last error: ERROR: boom"),
        ("ERROR launching browser: no chromium", "Last error: ERROR launching browser: no chromium"),
        ("Marker checkpoint could not be saved: disk full",
         "Last error: Marker checkpoint could not be saved: disk full"),
        ("[dl] FAILED after 6 attempts: [B] Bravo — reason (url)",
         "Last error: [dl] FAILED after 6 attempts: [B] Bravo — reason (url)"),
        ("[scan] page 3 failed to render twice — aborting (fail-closed, downloading nothing).",
         "Last error: [scan] page 3 failed to render twice — aborting (fail-closed, downloading nothing)."),
        ("ERROR: a\nb", "Last error: ERROR: a"),
        ("info\nERROR: on the second line", ""),
        ("video ERROR not found", ""),
        ("[3] Best of [dl] FAILED after 6 attempts (remix)", ""),
        (" ERROR: leading space", ""),
        ("[scan] page 3 has no video cards — stopping.", ""),
        ("[scan] page 3 render failed (timeout); retrying...", ""),
    ])
    def test_only_anchored_error_prefixes_set_the_problem_line(self, gui, line, expected):
        gui.settle()
        gui.app._log_message(line)
        gui.wait_until(lambda: line + "\n" in gui.transcript())
        assert gui.app._problem_var.get() == expected

    def test_non_string_log_message_reaches_the_transcript_without_stopping_polling(self, gui):
        gui.settle()
        gui.app._problem_var.set("unchanged")
        gui.app._log_message(12345)
        gui.app._log_message("after the number")
        gui.wait_until(lambda: "after the number" in gui.transcript())
        assert gui.transcript().splitlines()[-2:] == ["12345", "after the number"]
        assert gui.app._problem_var.get() == "unchanged"

    @pytest.mark.parametrize("message", [12345, None, object()])
    def test_note_problem_ignores_messages_that_are_not_text(self, gui, message):
        gui.settle()
        gui.app._problem_var.set("unchanged")
        gui.app._note_problem(message)
        assert gui.app._problem_var.get() == "unchanged"

    def test_unprintable_log_message_does_not_break_read_only_transcript(self, gui):
        class Unprintable:
            def __str__(self):
                raise ValueError("no text")

        gui.settle()
        gui.app._problem_var.set("unchanged")
        gui.app._log_message(Unprintable())
        gui.app._log_message("after the unprintable message")
        gui.wait_until(lambda: "after the unprintable message" in gui.transcript())
        assert gui.app._log_text.cget("state") == tk.DISABLED
        assert gui.app._problem_var.get() == "unchanged"

    def test_buffered_error_is_logged_without_resurfacing_after_retry(self, gui_factory, monkeypatch):
        poll = App._poll_log_queue
        # Control the periodic poll so a late message from the first run stays buffered.
        monkeypatch.setattr(App, "_poll_log_queue", lambda self: None)
        gui = gui_factory()
        gui.settle()
        app = gui.app
        app._url_var.set(URL)
        gui.browser.launch.side_effect = RuntimeError("previous run failed")
        app._start_btn.invoke()
        assert app._running
        gui.wait_until(lambda: not app._running)
        failure = "ERROR: delayed diagnostic from previous run"
        gui.browser_factory.call_args.args[1](failure)
        assert failure not in gui.transcript()

        gui.browser.launch.side_effect = None
        app._start_btn.invoke()
        assert app._running
        poll(app)
        assert failure in gui.transcript()
        assert app._problem_var.get() == ""
        gui.wait_until(lambda: not app._running)

    def test_problem_line_clears_only_when_a_run_really_starts(self, gui):
        gui.settle()
        gui.marker.run.return_value = complete_summary()
        app = gui.app
        app._url_var.set(URL)
        app._problem_var.set("Last error: old problem")
        app._marker_btn.invoke()  # refused: no title
        app._start_page_var.set("abc")
        app._start_btn.invoke()  # refused: bad page number
        assert app._problem_var.get() == "Last error: old problem"
        app._marker_title_var.set("any title")
        app._marker_btn.invoke()  # starts
        assert app._problem_var.get() == ""
        gui.wait_until(lambda: not app._running)
        app._start_page_var.set("1")
        app._problem_var.set("Last error: another problem")
        app._start_btn.invoke()  # starts
        assert app._problem_var.get() == ""
        gui.wait_until(lambda: not app._running)


def open_settings(gui):
    """Open Settings through its button and return the dialog window."""
    gui.settle()
    gui.app._settings_btn.invoke()
    gui.settle()
    return only([widget for widget in gui.root.winfo_children()
                 if isinstance(widget, tk.Toplevel) and widget.title() == "Settings"],
                "Settings dialog")


def assert_settings_control_reachable(gui, dialog, name, control):
    def has_focus():
        if dialog.focus_get() is control:
            return True
        control.focus_force()
        return False

    # Give the window manager time to deliver focus and Tk to reveal the control.
    gui.wait_until(has_focus, timeout=2)
    # Check the scroll viewport as well as the Toplevel bounds.
    container = control.master
    while container is not dialog:
        assert_inside_window(container, {name: control}, "after moving focus")
        container = container.master
    assert_inside_window(dialog, {name: control}, "after moving focus")


def settings_entry(dialog, value):
    return only([entry for entry in widgets_under(dialog, ttk.Entry) if entry.get() == value],
                f"Settings field with value {value!r}")


def edit_settings_entry(dialog, old_value, new_value):
    entry = settings_entry(dialog, old_value)
    entry.delete(0, "end")
    entry.insert(0, new_value)


def settings_button(dialog, text):
    return only(pick(widgets_under(dialog, ttk.Button), text=text), f"{text} button")


class TestSettings:
    """The Settings dialog keeps its fields, validation and save behaviour."""

    @pytest.mark.parametrize("scaling", WINDOWS_SCALINGS[1:])
    @pytest.mark.parametrize("size", ["initial", "minimum"])
    def test_settings_controls_are_reachable_at_initial_and_minimum_size(
            self, gui_factory, scaling, size):
        gui = gui_factory(scaling=scaling)
        dialog = open_settings(gui)
        if size == "minimum":
            resize_to_minimum(gui, dialog)

        buttons = widgets_under(dialog, ttk.Button)
        entries = widgets_under(dialog, ttk.Entry)
        assert len(entries) == 5
        footer = {label: only(pick(buttons, text=label), f"{label} button")
                  for label in ("Save", "Cancel")}
        fields = {f"field with value {entry.get()!r}": entry for entry in entries}
        actions = {f"{button.cget('text')} button {index}": button
                   for index, button in enumerate(buttons, start=1)}
        context = f"in Settings at {size} size and scaling {scaling}"
        assert_inside_window(dialog, footer, context)
        for name, widget in {**fields, **actions}.items():
            assert_settings_control_reachable(gui, dialog, name, widget)
            assert widget.winfo_height() >= widget.winfo_reqheight(), f"{name} clipped {context}"
        for name, button in actions.items():
            assert button.winfo_width() >= button.winfo_reqwidth(), f"{name} clipped {context}"
        assert_inside_window(dialog, footer, context)

    def test_settings_footer_and_timeout_fields_are_reachable_on_short_display(
            self, gui_factory, monkeypatch):
        monkeypatch.setattr(tk.Misc, "winfo_screenheight", lambda self: 768)
        gui = gui_factory(scaling=168 / 72)
        dialog = open_settings(gui)
        assert dialog.winfo_height() <= 768
        buttons = widgets_under(dialog, ttk.Button)
        footer = {name: only(pick(buttons, text=name), f"{name} button")
                  for name in ("Save", "Cancel")}
        assert_inside_window(dialog, footer, "on a 768-pixel display")

        entries = widgets_under(dialog, ttk.Entry)
        timeouts = {value: only([entry for entry in entries if entry.get() == value],
                                f"timeout field with value {value}")
                    for value in ("12345", "678")}
        assert all(field in focus_cycle(entries[0]) for field in timeouts.values())
        for name, field in timeouts.items():
            assert_settings_control_reachable(gui, dialog, name, field)
        assert_inside_window(dialog, footer, "after reaching the timeout fields")

    def test_settings_open_as_a_modal_dialog_prefilled_from_the_config(self, gui):
        dialog = open_settings(gui)
        assert dialog.grab_status() in ("local", "global")
        assert str(dialog.transient()) == str(gui.root)
        entries = widgets_under(dialog, ttk.Entry)
        fields = ("adguard_extension_path", "chrome_user_data_dir", "yt_dlp_format")
        expected = {gui.settings[field] for field in fields} | {"12345", "678"}
        assert len(entries) == 5
        assert {entry.get() for entry in entries} == expected
        panels = widgets_under(dialog, ttk.Labelframe)
        browser = only(pick(panels, text="Browser"), "Browser group")
        assert not pick(panels, text="Folders")
        assert {entry.get() for entry in widgets_under(browser, ttk.Entry)} == {
            gui.settings["adguard_extension_path"], gui.settings["chrome_user_data_dir"],
        }

    def test_a_non_integer_timeout_is_rejected_and_the_dialog_stays_open(self, gui):
        dialog = open_settings(gui)
        before = gui.config_path.read_text(encoding="utf-8")
        page_load = only([entry for entry in widgets_under(dialog, ttk.Entry)
                          if entry.get() == "12345"], "page load timeout entry")
        page_load.delete(0, "end")
        page_load.insert(0, "soon")
        only(pick(widgets_under(dialog, ttk.Button), text="Save"),
             "Save button").invoke()
        gui.dialogs.error.assert_called_once_with(
            "Invalid", "Timeout values must be integers.")
        assert dialog.winfo_exists() and dialog.winfo_viewable()
        assert gui.config_path.read_text(encoding="utf-8") == before

    def test_saving_five_preferences_preserves_current_config_and_unsaved_path(self, gui):
        app = gui.app
        unsaved_path = str(gui.config_path.parent / "typed but unsaved")
        app._path_var.set(unsaved_path)
        dialog = open_settings(gui)
        wanted = {
            "adguard_extension_path": "C:\\ext\\new",
            "chrome_user_data_dir": "C:\\chrome-new",
            "yt_dlp_format": "bv*+ba",
            "timeout_page_load": 23456,
            "timeout_between_videos": 789,
        }
        for key, value in wanted.items():
            edit_settings_entry(dialog, str(gui.settings[key]), str(value))

        # A completion callback may save config while the dialog is open.
        config.add_url_to_history(app.config, URL)
        assert app._persist_marker_checkpoint(URL, complete_summary())
        current = gui.saved_config()
        assert current["url_history"] == [URL]
        assert current["marker_checkpoints"] == {URL: CHECKPOINT}
        assert current["download_dir"] == gui.settings["download_dir"]

        settings_button(dialog, "Save").invoke()
        gui.wait_until(lambda: "Settings saved." in gui.transcript())
        assert not dialog.winfo_exists()
        assert gui.saved_config() == {**current, **wanted}
        assert app.config == {**current, **wanted}
        assert app._path_var.get() == unsaved_path

    def test_cancel_discards_pending_preferences_without_touching_main_save_to(self, gui):
        gui.app._path_var.set("unsaved main path")
        dialog = open_settings(gui)
        before = gui.saved_config()
        edit_settings_entry(dialog, "12345", "23456")
        settings_button(dialog, "Cancel").invoke()
        gui.settle()
        assert not dialog.winfo_exists()
        assert gui.saved_config() == before
        assert gui.app.config == before
        assert gui.app._path_var.get() == "unsaved main path"
        assert "Settings saved." not in gui.transcript()

    def test_failed_save_keeps_pending_edits_without_mutating_config(self, gui, monkeypatch):
        gui.app._path_var.set("unsaved main path")
        dialog = open_settings(gui)
        before = gui.saved_config()
        edit_settings_entry(dialog, "12345", "23456")
        save = mock.Mock(side_effect=OSError("disk unavailable"))
        monkeypatch.setattr(app_module, "save_config", save)
        settings_button(dialog, "Save").invoke()
        gui.settle()
        save.assert_called_once()
        gui.dialogs.error.assert_called_once()
        assert dialog.winfo_exists() and dialog.winfo_viewable()
        assert settings_entry(dialog, "23456").get() == "23456"
        assert gui.saved_config() == before
        assert gui.app.config == before
        assert gui.app._path_var.get() == "unsaved main path"
        assert "Settings saved." not in gui.transcript()

    @pytest.mark.parametrize(("key", "title"), [
        ("chrome_user_data_dir", "Select Chrome User Data Directory"),
        ("adguard_extension_path", "Select AdGuard AdBlocker Extension Directory"),
    ])
    def test_browser_browse_updates_only_its_field(self, gui, key, title):
        dialog = open_settings(gui)
        before = gui.saved_config()
        entry = settings_entry(dialog, gui.settings[key])
        browser = only(pick(widgets_under(dialog, ttk.Labelframe), text="Browser"),
                       "Browser group")
        row = entry.grid_info()["row"]
        browse = only([button for button in pick(widgets_under(browser, ttk.Button), text="Browse")
                       if button.grid_info()["row"] == row], "Browse button for the field")
        gui.dialogs.askdirectory.return_value = "chosen directory"
        browse.invoke()
        gui.dialogs.askdirectory.assert_called_once_with(title=title)
        assert entry.get() == "chosen directory"
        assert gui.saved_config() == before

    def test_auto_detect_reports_whether_adguard_was_found(self, gui, monkeypatch):
        detector = mock.Mock(side_effect=["C:\\ext\\found", ""])
        monkeypatch.setattr(app_module, "auto_detect_adguard_extension_path", detector)
        dialog = open_settings(gui)
        auto_detect = only(pick(widgets_under(dialog, ttk.Button), text="Auto-Detect"),
                           "Auto-Detect button")
        auto_detect.invoke()
        shown = [entry.get() for entry in widgets_under(dialog, ttk.Entry)]
        assert "C:\\ext\\found" in shown
        gui.dialogs.info.assert_called_once_with(
            "Found", "AdGuard AdBlocker detected:\nC:\\ext\\found")
        auto_detect.invoke()
        gui.dialogs.warning.assert_called_once_with(
            "Not Found", "Could not auto-detect AdGuard AdBlocker path.")
        assert detector.call_count == 2

    def test_settings_stay_modal_while_details_is_open(self, gui):
        gui.settle()
        gui.app._show_details()
        dialog = open_settings(gui)
        assert gui.root.grab_current() is dialog
        only(pick(widgets_under(dialog, ttk.Button), text="Cancel"),
             "Cancel button").invoke()
        gui.settle()
        assert gui.root.grab_current() is None
        assert gui.app._log_window.state() == "normal"


class TestCopyRules:
    """Buttons keep their words, in sentence case, without emoji."""
    def test_main_window_buttons_keep_their_words_without_emoji(self, gui):
        gui.settle()
        labels = {role: str(widget.cget("text"))
                  for role, widget in controls(gui).items()
                  if isinstance(widget, ttk.Button)}
        for role, words in (("start", "Start download all"), ("stop", "Stop"),
                            ("marker", "Download up to title"), ("settings", "Settings"),
                            ("remove", "Remove"), ("details", "Details")):
            assert labels[role] == words, role
        assert labels["browse"].startswith("Browse")
        assert not any(label.isupper() or set("▶■⚙⏬✕·") & set(label)
                       for label in labels.values())
