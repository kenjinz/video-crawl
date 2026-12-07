# PySide6 + Fluent UI redesign — implementation plan

Date: 2026-12-07 · Branch: `kenjinz/pyside6-fluent-ui` · Worktree:
`C:\Users\KenCr\orca\workspaces\idm-crawl\scallop`

Inputs: the approved design
[`docs/superpowers/specs/2026-12-07-pyside6-fluent-ui-design.md`](../specs/2026-12-07-pyside6-fluent-ui-design.md)
(the contract; this plan does not change its scope), the research notes
`.orca-progress/pyside6-fluent-ui-research.md`, `AGENTS.md`, and
`rules/orca-feature-workflow.md`.

Corrections applied from the research review:
- `make_version_info.py` has no MIT mention. It is **not** touched.
- PySide6 6.10.3 + PySide6-Fluent-Widgets 1.11.3 are proven only on Python
  3.14.6 locally. CI builds on 3.13. Step V9 checks 3.13; if it can't run
  locally, it stays an open verification gap until the CI release build.
- The Tk UI tests (`tests/test_app_ui.py`, `tests/test_gui_theme.py`, 113
  tests) were never run in this workspace (they open real Tk windows). They
  are replaced, not kept or ported test-by-test.

---

## 0. Ground rules for both workers

- **One writer per file.** Section 1 assigns every file. Never edit a file
  that belongs to the other worker. If you need a change there, report it to
  the coordinator.
- **Silent checks only.** No visible window, browser, modal dialog or focus
  change. No `python app.py` GUI launch. No live crawl and no real download.
  Every Qt process sets `QT_QPA_PLATFORM=offscreen` before Qt is imported.
- **No commit, no push**, unless the coordinator asks. Stay on
  `kenjinz/pyside6-fluent-ui`.
- **The backend does not change**: `orchestrator.py`, `paginator.py`,
  `marker_range.py`, `discoverer.py`, `auto_profiler.py`, `downloader.py`,
  `browser.py`, `config.py`, the CLI scripts.
- **Config access goes through the module**, so tests can patch it in one
  place: Qt code does `import config as cfg` and calls `cfg.save_config(...)`,
  `cfg.load_config()`, `cfg.add_url_to_history(...)`, and so on. It never uses
  `from config import save_config`. The same applies to `bootstrap`
  (`bootstrap.ensure_runtime`) and to `ui.dialogs` (section 2.2).
- New files must not contain the scrubbed site name
  (`tests/test_release_hygiene.py` scans tracked files). Use
  `example-site.com` or `example.com` in samples.

## 1. Summary and file-by-file change list

The Tk GUI (`app.py`, `gui_theme.py`) is replaced by a PySide6 +
qfluentwidgets `FluentWindow` with three pages (Download, Activity,
Settings), a Qt first-run setup window, and a Qt signal bridge for worker
threads. Pure UI logic moves to a Qt-free module. The project is relicensed
to GPLv3, the PyInstaller spec bundles Qt and drops tkinter, and
`--selftest` gains an offscreen Qt check.

| File | Change | Owner |
|---|---|---|
| `app.py` | Rewrite: bootstrap import first, `MainWindow(FluentWindow)`, `run_bootstrap_with_splash`, `main`. No Tk. | implementer |
| `ui/__init__.py` | New, empty (must not import submodules). | implementer |
| `ui/logic.py` | New, **Qt-free** pure logic (section 2.1). | implementer |
| `ui/dialogs.py` | New: the only place that opens folder pickers, message boxes and InfoBars (section 2.2). | implementer |
| `ui/worker_bridge.py` | New: `WorkerBridge` signals and `DownloadWorker` threads (section 2.3). | implementer |
| `ui/download_page.py` | New: `DownloadPage` (section 2.4). | implementer |
| `ui/activity_page.py` | New: `ActivityPage` (section 2.5). | implementer |
| `ui/settings_page.py` | New: `SettingsPage` (section 2.6). | implementer |
| `ui/setup_window.py` | New: `SetupWindow` for first-run provisioning (section 2.7). | implementer |
| `gui_theme.py` | Delete. | implementer |
| `bootstrap.py` | `selftest()` gains `_qt_selftest()` (section 2.9). Nothing else changes. | implementer |
| `VideoAutoDownloader.spec` | Collect qfluentwidgets / qframelesswindow; exclude tkinter and unused Qt modules. | implementer |
| `requirements.txt` | Add `PySide6==6.10.3`, `PySide6-Fluent-Widgets==1.11.3`; dev `pytest-qt>=4.4`. | implementer |
| `pytest.ini` | Register `visible` marker, `addopts = -m "not visible"`, `qt_api = pyside6`. | implementer |
| `scripts/render_ui.py` | New offscreen PNG renderer (section 7, V4). | implementer |
| `LICENSE` | Copyright header + full GPLv3 text. | implementer |
| `README.md` | Licence badge/section/legal paragraph to GPLv3 with v0.1.0-was-MIT note; Tkinter → PySide6/Fluent; Details → Activity; Settings description; "Start download all" → Page range. | implementer |
| `.github/RELEASE_NOTES_TEMPLATE.md` | "(MIT)" → "(GPLv3)". | implementer |
| `build.ps1`, `build.sh`, `.github/workflows/release.yml`, `make_version_info.py` | **Unchanged.** (The selftest sets the offscreen platform itself.) | — |
| `tests/conftest.py` | New: forced offscreen platform, config isolation, dialog guards, fakes. | test writer |
| `tests/test_ui_logic.py` | New: pure-logic tests. | test writer |
| `tests/test_app_ui.py` | Rewrite for Qt with pytest-qt (MainWindow, Download and Activity pages, run flow). | test writer |
| `tests/test_settings_page.py` | New. | test writer |
| `tests/test_worker_bridge.py` | New. | test writer |
| `tests/test_setup_and_main.py` | New: setup window, `main()` flags. | test writer |
| `tests/test_marker_checkpoints.py` | Update the `App.__new__` tests to the `MainWindow` seams; keep the pure `config` tests unchanged. | test writer |
| `tests/test_bootstrap.py` | Add Qt-selftest tests; keep existing tests passing. | test writer |
| `tests/test_redesign_hygiene.py` | New: licence, no-tkinter, requirements pins, copy rules on source. | test writer |
| `tests/test_visible.py` | New: `@pytest.mark.visible` tests (deselected by default). | test writer |
| `tests/test_gui_theme.py` | Delete. | test writer |
| `docs/superpowers/specs/2026-12-07-pyside6-fluent-ui-visible-checks.md` | New: manual visible-check list. | test writer |
| `tests/test_url_history.py`, `tests/test_release_hygiene.py`, backend tests | Unchanged. | — |

## 2. Public seams contract

Both workers code against these names. The implementer may add private
helpers but must not rename, drop or change these signatures. Wording in
quotes is exact (ASCII `...`, as today).

### 2.1 `ui/logic.py` — pure, no Qt import (not even indirectly)

```python
PROBLEM_PREFIXES: tuple[str, ...]   # same four prefixes as today's _PROBLEM_PREFIXES
MARKER_DOWNLOADING: re.Pattern      # same regex and flags as today's _MARKER_DOWNLOADING
VIDEO_STARTED: re.Pattern           # same regex as today's _VIDEO_STARTED

RESPONSIBLE_USE_NOTICE: str = (
    "General-purpose downloader — you are responsible for respecting each "
    "site's terms of service and copyright. Provided as-is, no warranty "
    "(GPLv3). See LICENSE.")

# Stage and status texts
STAGE_READY = "Ready"
STAGE_OPENING_BROWSER = "Opening browser..."
STAGE_WORKING_ON_PAGE = "Working on the page..."
STAGE_SEARCHING_TITLE = "Searching for title..."
STAGE_DOWNLOADING_NEWER = "Downloading newer videos..."
STAGE_DOWNLOADING = "Downloading videos..."
STOP_REQUESTED = "Stop requested"
STOP_NOT_SENT = "Stop not sent: still starting"
NO_RESULT_TEXT = "Ended with no result. See Activity."
URL_MISSING_TEXT = "Please enter a URL to process."
TITLE_MISSING_TEXT = "Enter part of the title of the video to stop at."
NO_CHECKPOINT_TEXT = "No saved checkpoint for this URL"
DEFAULT_YTDLP_FORMAT = "bv*+ba/b"

MODE_TITLE = "title"    # mode switch route keys, also RunState.kind
MODE_RANGE = "range"

@dataclass
class RunState:
    run_id: int
    kind: str                 # MODE_TITLE | MODE_RANGE
    pages: int | None = None  # pages requested (range runs only)
    stop: str = ""            # "" | "requested" | "not_sent"
    downloading: bool = False
    has_result: bool = False

def log_line(message) -> str
    # str(message); "<log message could not be displayed>" if __str__ raises.
def is_problem(line: str) -> bool
    # today's _is_problem: "[scan] page " lines only if " failed to render twice";
    # otherwise anchored startswith(PROBLEM_PREFIXES).
def problem_line(message) -> str | None
    # First line of the message (split on "\n", "\r" stripped) when it is a
    # problem, else None. Never raises.
def stage_from_log(run: RunState | None, text: str) -> str | None
    # STAGE_DOWNLOADING_NEWER when run.kind == MODE_TITLE and
    # MARKER_DOWNLOADING.fullmatch(text); STAGE_DOWNLOADING when
    # run.kind == MODE_RANGE and VIDEO_STARTED.fullmatch(text); None when run is
    # None, run.stop == "requested", run.downloading, or no full match.
    # Pure: does not mutate run.
def stop_status(sent: bool) -> str           # STOP_REQUESTED / STOP_NOT_SENT
def checkpoint_text(label: str) -> str
    # f"Saved checkpoint: {label}" if label else NO_CHECKPOINT_TEXT
def normalize_url(raw: str) -> str
    # strip; "" stays ""; add "https://" unless it starts with http:// or https://
def page_range_settings(from_page: int, to_page: int) -> dict
    # {"enabled": from_page > 1 or to_page > 1, "start_page": from_page,
    #  "end_page": to_page}; ValueError if from_page < 1, to_page < 1 or
    #  to_page < from_page.
def requested_pages(from_page: int, to_page: int) -> int   # to - from + 1
def download_result_text(results: dict, run: RunState) -> str
    # today's _show_download_result decision table, with
    # "No pages processed. See Activity." in place of "See Details.";
    # run.pages is the requested page count, run.stop the stop state.
def marker_result_text(summary: dict) -> str
    # today's _marker_result_text, wording unchanged.
def marker_failures_message(failures: list[dict], checkpoint_saved: bool) -> str | None
    # None when failures is empty; otherwise today's text exactly:
    # "These videos failed after five retries.\n\n" + lines "{title} — {reason}"
    # + (saved note "\n\nFailed videos older than the saved checkpoint may fall
    #    outside the next download range." if checkpoint_saved)
    # + "\n\nSee the log for details."
def parse_timeout(text: str) -> int | None
    # int of the stripped text when it is a whole number >= 0, else None
    # ("", "abc", "1.5", "-1" -> None).
def merge_settings(live: dict, *, chrome_user_data_dir: str,
                   adguard_extension_path: str, yt_dlp_format: str,
                   timeout_page_load: int, timeout_between_videos: int,
                   page_number_selector: str) -> dict
    # New dict = copy of live (pagination dict copied, not shared) with those
    # keys set. Empty/blank yt_dlp_format -> DEFAULT_YTDLP_FORMAT. Blank
    # page_number_selector keeps live["pagination"]["page_number_selector"];
    # otherwise sets it (stripped). Never mutates live.
```

### 2.2 `ui/dialogs.py` — the only modal / popup seam

Callers always call these through the module (`from ui import dialogs` then
`dialogs.ask_directory(...)`), never `from ui.dialogs import ...`, so a test
can replace them with `monkeypatch.setattr(dialogs, "ask_directory", fake)`.

```python
def ask_directory(parent, title: str, start_dir: str) -> str
    # QFileDialog.getExistingDirectory; "" when cancelled.
def show_warning_box(parent, title: str, text: str) -> None
    # qfluentwidgets.MessageBox, modal, one OK button (hide/cancel button hidden).
def show_error_box(parent, title: str, text: str) -> None
    # Same, for errors (used for "Setup failed"; parent may be None).
def show_error_bar(parent, title: str, text: str):
    # qfluentwidgets.InfoBar.error at the top of parent, closable, stays until
    # closed (duration -1). Returns the InfoBar so the caller can close it.
```

### 2.3 `ui/worker_bridge.py`

Imports `BrowserManager`, `DownloadOrchestrator`, `MarkerRangeDownloader` at
module level by name (tests patch `ui.worker_bridge.MarkerRangeDownloader`
etc.). It never touches widgets.

```python
class WorkerBridge(QObject):
    log = Signal(str)
    stage = Signal(int, str)                 # run_id, stage text
    download_result = Signal(int, object)    # run_id, orchestrator results dict
    marker_result = Signal(int, str, object) # run_id, url, marker summary dict
    finished = Signal(int)                   # run_id; always emitted, even on error

class DownloadWorker:
    def __init__(self, bridge: WorkerBridge | None = None)
        # Creates its own WorkerBridge if none (must be constructed on the GUI thread).
    bridge: WorkerBridge
    running: bool                            # property; True from start_* until finished
    def start_page_range(self, run_id: int, url: str, config: dict) -> None
    def start_marker(self, run_id: int, url: str, title: str, config: dict) -> None
    def request_stop(self) -> bool
        # Calls request_stop() on the live orchestrator / marker downloader;
        # True when one existed, False otherwise. Guarded by a threading.Lock.
```

Behaviour (ported from today's `_run_download_thread`, `_async_download`,
`_run_marker_thread`, `_async_marker`):
- Each `start_*` starts a `threading.Thread(daemon=True)` that creates a new
  asyncio loop, runs the flow, logs `f"ERROR: {e}"` on an exception, closes the
  loop and emits `finished(run_id)` in `finally`.
- Log callback handed to the backend is `bridge.log.emit` (a plain callable;
  messages are passed through `logic.log_line` before emitting).
- Page range: logs "Launching browser...", `BrowserManager(config, log)`,
  `await launch()`; on failure logs `f"ERROR launching browser: {e}"` plus
  today's restart hint and returns. Then creates `DownloadOrchestrator`,
  emits `stage(run_id, STAGE_WORKING_ON_PAGE)`, `results = await run(url)`,
  emits `download_result(run_id, results)`, closes the browser in `finally`.
- Title: emits `stage(run_id, STAGE_SEARCHING_TITLE)`, creates
  `MarkerRangeDownloader(config, log)`, `summary = await run(url, title)`,
  emits `marker_result(run_id, url, summary)`.
- Delivery to the GUI thread relies on Qt's automatic queued connection (the
  bridge and the receivers live on the GUI thread; emits come from the worker
  thread). No widget is touched from a worker thread.

### 2.4 `ui/download_page.py`

```python
class DownloadPage(QWidget):                 # objectName "downloadPage"
    # signals
    url_committed = Signal(str)              # history pick, Enter, focus-out
    history_remove_requested = Signal(str)   # the ✕ on a history entry
    download_dir_chosen = Signal(str)        # folder picked via the field's button
    action_clicked = Signal()                # Download / Stop button
    mode_changed = Signal(str)               # MODE_TITLE | MODE_RANGE

    # widgets (attribute name — objectName)
    url_combo            # EditableComboBox — "urlCombo", accessibleName "URL"
    url_warning          # inline warning label — "urlWarning", hidden by default
    save_to_edit         # LineEdit — "saveToEdit", accessibleName "Save to"
    save_to_button       # folder ToolButton inside/next to the field — "saveToButton"
    mode_switch          # SegmentedWidget, route keys "title", "range" — "modeSwitch"
    title_panel          # container — "titlePanel"
    title_edit           # LineEdit — "titleEdit", accessibleName "Title to stop at"
    title_warning        # inline warning label — "titleWarning", hidden by default
    checkpoint_label     # "checkpointLabel"
    range_panel          # container — "rangePanel"
    from_spin            # SpinBox — "fromSpin", min 1, accessibleName "From page"
    to_spin              # SpinBox — "toSpin", min = from_spin.value(), accessibleName "To page"
    status_label         # "statusLabel"
    action_button        # PrimaryPushButton — "actionButton"
    progress_bar         # IndeterminateProgressBar — "progressBar"
    result_label         # "resultLabel"

    # methods
    def mode(self) -> str
    def set_mode(self, mode: str) -> None            # shows only that mode's panel
    def url_text(self) -> str                        # current URL field text
    def set_url_text(self, text: str) -> None
    def set_history(self, urls: list[str]) -> None   # replaces items, keeps the typed text, emits nothing
    def request_remove_history(self, url: str) -> None  # what the ✕ calls; emits history_remove_requested
    def display_checkpoint(self, label: str) -> None # title_edit text + checkpoint_label via logic.checkpoint_text
    def title_text(self) -> str
    def download_dir(self) -> str
    def set_download_dir(self, path: str) -> None
    def page_range(self) -> tuple[int, int]
    def set_page_range(self, from_page: int, to_page: int) -> None  # clamps to >= 1 and to >= from
    def show_url_warning(self, text: str) -> None    # "" hides it
    def show_title_warning(self, text: str) -> None  # "" hides it
    def set_status(self, text: str) -> None
    def status(self) -> str
    def set_result(self, text: str) -> None
    def result(self) -> str
    def set_running(self, running: bool) -> None
        # True: action_button text "Stop", enabled, progress_bar visible.
        # False: text "Download", enabled, progress_bar hidden.
    def set_stop_pending(self) -> None               # action_button disabled
```

Rules: the page holds no config and calls no backend. Editing the URL text
hides `url_warning`; editing the title hides `title_warning`. Setting
`from_spin` above `to_spin` raises `to_spin` to match. The folder button calls
`dialogs.ask_directory(self, "Select Download Directory", current or "C:\\")`;
a non-empty answer sets the field and emits `download_dir_chosen(path)`.
`url_committed` fires on a history pick (`currentIndexChanged` from user
action), on Enter, and on focus-out of the URL field; `set_history` blocks
signals while repopulating. The ✕ mechanism is the builder's choice
(design: custom delegate or Fluent menu), but it must call
`request_remove_history(url)`.

### 2.5 `ui/activity_page.py`

```python
class ActivityPage(QWidget):        # objectName "activityPage"
    log_view                        # read-only monospace PlainTextEdit — "logView"
    clear_button                    # "clearLogButton", text "Clear"
    def append(self, line: str) -> None   # appends one message and scrolls to the end
    def clear(self) -> None
    def text(self) -> str                 # the whole transcript, "\n"-joined
```

### 2.6 `ui/settings_page.py`

```python
class SettingsPage(QWidget):                  # objectName "settingsPage"
    settings_saved = Signal(dict)             # the merged config that was saved
    def __init__(self, get_config: Callable[[], dict], parent=None)
    # widgets (attribute — objectName)
    chrome_dir_edit       # "chromeDirEdit";   chrome_dir_button   "chromeDirButton"
    adguard_edit          # "adguardEdit";     adguard_button      "adguardButton"
    ytdlp_format_edit     # "ytdlpFormatEdit"
    timeout_page_edit     # "timeoutPageEdit"
    timeout_between_edit  # "timeoutBetweenEdit"
    timeout_error         # inline error label — "timeoutError", hidden by default
    page_selector_edit    # "pageSelectorEdit"
    def reload(self) -> None   # refill every field from get_config()
    def commit(self) -> bool
        # parse_timeout both fields; if either is None: show timeout_error,
        # save nothing, return False. Otherwise merged = logic.merge_settings(
        # get_config(), ...); if merged == get_config(): hide error, return True
        # without writing. Else cfg.save_config(merged); on any exception:
        # dialogs.show_error_bar(self.window(), "Settings not saved", str(exc)),
        # return False. On success emit settings_saved(merged), return True.
```

Groups as in the design: Browser (Chrome user data directory with folder
button and hint "Leave it empty to use a temporary profile."; AdGuard
extension path (optional) with folder button), Download (yt-dlp format with
hint "The default, bv*+ba/b, takes the best video+audio. It needs ffmpeg."),
Timeouts (milliseconds: Page load, Between videos), Advanced (fallback page
selector, hint that sites are normally detected automatically). Each line
edit's `editingFinished` calls `commit()`. Each folder button calls
`dialogs.ask_directory(...)` and, on a non-empty answer, sets the field and
calls `commit()`. No Save, Cancel or Auto-Detect button. `reload()` runs on
construction and whenever the page is shown.

### 2.7 `ui/setup_window.py`

```python
class SetupWindow(QWidget):          # objectName "setupWindow", title "Video Auto-Downloader — setup"
    message_label                    # "setupMessage", initial text "Starting…"
    def set_message(self, text: str) -> None   # sets label, then QApplication.processEvents()
    def finish(self) -> None                   # allows close, then closes
    # closeEvent is ignored until finish() (provisioning can't be cancelled)
```

### 2.8 `app.py`

```python
import bootstrap                     # first two statements, unchanged order:
bootstrap.set_browser_env()          # before anything that imports Playwright

class MainWindow(FluentWindow):
    def __init__(self, config: dict | None = None, *, worker=None)
        # config None -> cfg.load_config(). worker None -> DownloadWorker().
        # Order: store config; build pages; addSubInterface Download (top,
        # FluentIcon.DOWNLOAD), Activity (top, FluentIcon.HISTORY), Settings
        # (NavigationItemPosition.BOTTOM, FluentIcon.SETTING); connect
        # signals; set history, Save to (config["download_dir"]), From/To
        # (config["pagination"] start/end, clamped); log RESPONSIBLE_USE_NOTICE;
        # first-run AdGuard check; settings_page.reload(); set minimum size.
        # Title f"Video Auto-Downloader v{version.__version__}" ("dev" if the
        # import fails). Window icon app.ico when the file exists.
    config: dict                     # the live config
    download_page: DownloadPage
    activity_page: ActivityPage
    settings_page: SettingsPage
    worker                           # DownloadWorker or a test fake with the same API
    bridge: WorkerBridge             # = worker.bridge
    current_run: RunState | None
    last_problem: str                # "" or the last problem line shown
    def start_run(self) -> bool      # True when a run really started
    def stop_run(self) -> None
    def log(self, message) -> None   # GUI-thread entry; bridge.log is connected to it
    def load_marker_checkpoint(self) -> None    # for download_page.url_text()
    def persist_marker_checkpoint(self, url: str, summary: dict) -> bool
    def remove_history_url(self, url: str) -> None
    def show_problem(self, line: str) -> None   # closes the previous InfoBar, opens a new one

def run_bootstrap_with_splash(app) -> None
def main() -> None
```

Behaviour contract (each maps to an acceptance criterion in section 5):
- `action_clicked` → `stop_run()` when `current_run` is set, else
  `start_run()`.
- `start_run()` while a run is active returns False and does nothing.
- `start_run()`: `url = logic.normalize_url(url_text())`; empty → URL warning,
  return False. Put the normalised URL back in the field. Title mode with a
  blank title → title warning, return False. Then: Save-to text (if
  non-empty) into `config["download_dir"]`; range mode →
  `config["pagination"].update(page_range_settings(from, to))`;
  `cfg.add_url_to_history`; refresh history; `cfg.save_config(config)`;
  `cfg.ensure_download_dir(config)`; clear warnings, the result line,
  `last_problem` and close the open InfoBar; new `RunState` (serial run ids
  from 1); status `STAGE_SEARCHING_TITLE` (title) or `STAGE_OPENING_BROWSER`
  (range, with `pages=requested_pages`); `set_running(True)`; call
  `worker.start_marker(run_id, url, title, config)` or
  `worker.start_page_range(run_id, url, config)`; return True.
- `stop_run()`: `sent = worker.request_stop()`; `run.stop = "requested"` if
  sent else `run.stop or "not_sent"`; if the run has no result yet, status
  `stop_status(sent)`; `set_stop_pending()`.
- `bridge.stage(run_id, text)`: applied only to the current run, and only when
  `run.stop != "requested"` and not `run.downloading`.
- `log(message)`: `text = log_line(message)`; append to Activity;
  `problem_line(text)` → `show_problem`; `stage_from_log(current_run, text)`
  → set status and `run.downloading = True`. Never raises.
- `bridge.download_result(run_id, results)` (current run only):
  `has_result = True`, `set_result(download_result_text(results, run))`.
- `bridge.marker_result(run_id, url, summary)` (current run only):
  `saved = persist_marker_checkpoint(url, summary)`, set result to
  `marker_result_text(summary)`, then, when
  `marker_failures_message(...)` is not None,
  `dialogs.show_warning_box(self, "Video downloads failed", message)`.
- `bridge.finished(run_id)` (current run only): no result → result
  `NO_RESULT_TEXT`; status `STAGE_READY`; `set_running(False)`;
  `current_run = None`.
- `persist_marker_checkpoint` and `load_marker_checkpoint` port today's
  `_persist_marker_checkpoint` / `_load_marker_checkpoint` exactly (copy of
  config, `set_marker_checkpoint`, save, log
  "Marker checkpoint could not be saved: ..." on `OSError/TypeError/ValueError`,
  replace `self.config` on success, refresh the display only when the
  normalised current URL matches, log "Saved checkpoint: {candidate}").
- `remove_history_url(url)`: `cfg.remove_url_from_history`, save, refresh
  history; when `url` equals the stripped field text, clear the field and
  `display_checkpoint("")`. The checkpoint stays in `marker_checkpoints`.
- `download_dir_chosen(path)`: `config["download_dir"] = path`, save.
- `settings_saved(merged)`: `self.config = merged`; log "Settings saved.".
- First-run check: when `config["adguard_extension_path"]` is empty, call
  `cfg.auto_detect_adguard_extension_path()`; if it finds one, store, save,
  log `f"Auto-detected AdGuard AdBlocker: {path}"`.
- `closeEvent`: when a run is active, `worker.request_stop()`; then accept.
- `run_bootstrap_with_splash(app)`: show `SetupWindow`,
  `bootstrap.ensure_runtime(progress=window.set_message)`, `finish()`; on
  `bootstrap.BootstrapError` → `dialogs.show_error_box(None, "Setup failed",
  str(exc))`, then `sys.exit(1)`.
- `main()`: `--version` prints the version and returns; `--selftest` →
  `sys.exit(bootstrap.selftest())`. Neither creates a `QApplication`.
  Otherwise: `QApplication`, `setTheme(Theme.AUTO)`, Mica on (the
  `FluentWindow` default on Windows 11; keep it enabled),
  `run_bootstrap_with_splash`, `MainWindow().show()`, `sys.exit(app.exec())`.

### 2.9 `bootstrap.py`

```python
def _qt_selftest() -> None
    # Imports PySide6 lazily (never at bootstrap import time). If no
    # QApplication exists: os.environ["QT_QPA_PLATFORM"] = "offscreen" and
    # create one. Construct a qfluentwidgets FluentWindow and a
    # PrimaryPushButton with FluentIcon.DOWNLOAD, call grab() on the button,
    # then delete both. Raises on any failure.
def selftest() -> int
    # Existing checks unchanged, then _qt_selftest(); on exception print
    # f"SELFTEST FAIL: qt: {exc}" and return 3. "SELFTEST OK" / 0 otherwise.
```

## 3. Implementation tasks (implementer, in order)

Run every Python command with the project venv (section 7, V0) and
`QT_QPA_PLATFORM=offscreen` set.

1. **Dependencies and pytest config.** `requirements.txt`: add
   `PySide6==6.10.3` and `PySide6-Fluent-Widgets==1.11.3` with the other
   runtime deps, `pytest-qt>=4.4` under dev deps. Never add `PyQt-Fluent-Widgets`.
   `pytest.ini`: add `qt_api = pyside6`, `markers = visible: needs a real
   visible window or the owner; run only in the owner-approved final phase`,
   `addopts = -m "not visible"`.
2. **`ui/logic.py`.** Move `_PROBLEM_PREFIXES`, the two regexes, `_log_line`,
   `_is_problem`, the result-text builders and the run-status rules out of
   `app.py` into the functions of section 2.1. No Qt import; check with V3.
3. **`ui/dialogs.py`** per section 2.2.
4. **`ui/worker_bridge.py`** per section 2.3, porting the thread and async
   bodies. Protect `_orchestrator` / `_marker_dl` with a lock.
5. **`ui/activity_page.py`**, then **`ui/download_page.py`**, then
   **`ui/settings_page.py`**, then **`ui/setup_window.py`**, per sections
   2.4–2.7. Widget choices are the builder's (design "Left to the builder"),
   within the names fixed above. Layout per the design's wireframe: three
   cards (Source, What to download, Progress); Page range must not take more
   visual weight than Up to title (it is the second segment, and its fields
   are hidden until chosen).
6. **`app.py`.** Rewrite per section 2.8. Keep the bootstrap import first.
   Choose a minimum size that keeps every Download-page control visible
   (check with the AC 31 test and the render PNGs).
7. **Delete `gui_theme.py`.** Grep the tree for `tkinter`, `gui_theme`,
   `messagebox`, `filedialog`; only docs may still mention them.
8. **`bootstrap.py`** selftest Qt check per section 2.9.
9. **`scripts/render_ui.py`** per V4: offscreen, sample state, PNG set. It
   must not write `config.json` and must not start a worker.
10. **Licence and docs.** `LICENSE`: two header lines
    `Video Auto-Downloader` / `Copyright (C) 2026 kenjinz`, a blank line, then
    the verbatim GPLv3 text (copy it from the installed
    `pyside6_fluent_widgets-1.11.3.dist-info/LICENSE` or another local copy,
    674 lines; do not fetch from the web). README: licence badge and section
    → GPLv3, the "Legal / Responsible use" paragraph → GPLv3, add "Versions up
    to v0.1.0 were released under the MIT License.", update the Tkinter /
    Details / Settings / Start download all wording. Release notes template:
    "(MIT)" → "(GPLv3)".
11. **Packaging.** `VideoAutoDownloader.spec`: add `qfluentwidgets` and
    `qframelesswindow` to the `collect_all` loop; extend `_EXCLUDE` with
    `tkinter`, `_tkinter` and unused Qt modules (QtWebEngine*, QtWebChannel,
    QtQml, QtQuick*, Qt3D*, QtMultimedia*, QtCharts, QtDataVisualization,
    QtGraphs, QtPdf*, QtBluetooth, QtPositioning, QtLocation, QtSensors,
    QtSerialPort, QtNfc, QtRemoteObjects, QtScxml, QtDesigner, QtTest,
    QtSpatialAudio, QtHttpServer, QtTextToSpeech). If the selftest then fails
    because qfluentwidgets needs one of them, put that one back. Keep the
    offscreen and windows platform plugins (the selftest needs offscreen).
12. **Run V1–V8** and fix anything in your files. Report test failures in
    test-writer files to the coordinator rather than editing them.

## 4. Test tasks (test writer)

Write tests from section 5's criteria and section 2's seams only. Use
pytest-qt's `qtbot`; never call `exec()` on a dialog; never `show()` outside
the offscreen platform.

1. **`tests/conftest.py`** (top of file, before any other import):
   - Unless `IDM_UI_VISIBLE=1`, force `os.environ["QT_QPA_PLATFORM"] = "offscreen"`
     (assignment, not `setdefault`).
   - Autouse fixture `isolated_config`: `monkeypatch.setattr(config,
     "CONFIG_FILE", str(tmp_path / "config.json"))` and
     `config.auto_detect_adguard_extension_path` → `lambda: ""`, so no test
     touches the real `config.json` or the user's Chrome profile.
   - Autouse fixture `no_real_dialogs`: replace `ui.dialogs.ask_directory`,
     `show_warning_box`, `show_error_box`, `show_error_bar` with recorders
     (`dialog_calls` fixture exposes the list; `ask_directory` returns a
     configurable answer, default ""). Also patch
     `PySide6.QtWidgets.QFileDialog.getExistingDirectory` and
     `PySide6.QtWidgets.QDialog.exec` to raise `AssertionError("real dialog
     opened")`, so a bypass fails instead of blocking. Skip the `ui.*` part
     gracefully if PySide6 is not importable (backend tests must still run).
   - Fixtures `fake_worker` (object with a real `WorkerBridge`, recorded
     `start_marker` / `start_page_range` calls, settable `request_stop`
     return value, `running` flag) and `window` (`MainWindow(config=sample,
     worker=fake_worker)` added to `qtbot`, with `cfg.save_config` and
     `cfg.ensure_download_dir` recorded).
   - Visible tests: `pytest.mark.visible` tests are additionally
     `skipif(os.environ.get("IDM_UI_VISIBLE") != "1")`.
2. **`tests/test_ui_logic.py`**: AC 16, 18, 22 (detection part), 11 (mapping
   part), 26–27 (pure part), plus `normalize_url`, `checkpoint_text`,
   `stop_status`, `log_line` with a broken `__str__`, `marker_failures_message`
   wording, and an import check that `ui.logic` pulls in no `PySide6` module
   (run in a subprocess with `-c "import ui.logic, sys; assert not any(m.startswith('PySide6') for m in sys.modules)"`).
3. **`tests/test_app_ui.py`**: AC 1–17, 19, 21–22, 28–31, 44 against
   `MainWindow` with `fake_worker`. Simulate the worker by emitting
   `fake_worker.bridge` signals.
4. **`tests/test_settings_page.py`**: AC 25–28 with a `get_config` lambda over
   a dict that the test mutates between edits (live-config merge).
5. **`tests/test_worker_bridge.py`**: AC 23–24 with
   `ui.worker_bridge.MarkerRangeDownloader`, `DownloadOrchestrator` and
   `BrowserManager` monkeypatched to async fakes; wait with
   `qtbot.waitSignal(bridge.finished, timeout=5000)`; record
   `threading.get_ident()` in slots to prove GUI-thread delivery.
6. **`tests/test_setup_and_main.py`**: AC 32–33 (`bootstrap.ensure_runtime`
   monkeypatched; `sys.argv` monkeypatched; assert no `QApplication` created
   by `--version` in a subprocess with the offscreen env, or by checking
   `QApplication.instance()` before/after in-process).
7. **`tests/test_marker_checkpoints.py`**: rewrite the `App.__new__` tests to
   use the `window` fixture: `load_marker_checkpoint`,
   `persist_marker_checkpoint`, `remove_history_url`, the marker flow through
   `bridge.marker_result` (persist called with url and summary; failure box
   recorded on the GUI thread). Keep every pure `config` test as is. AC 20.
8. **`tests/test_bootstrap.py`**: keep existing tests; add
   `_qt_selftest` success (real, offscreen) and failure
   (`monkeypatch.setattr(bootstrap, "_qt_selftest", raising)` → `selftest()
   == 3`), and that `import bootstrap` in a fresh subprocess loads no
   `PySide6` module. AC 34.
9. **`tests/test_redesign_hygiene.py`**: AC 35–37 and the source-level copy
   rules of AC 30.
10. **Delete `tests/test_gui_theme.py`.** Replace `tests/test_app_ui.py`
    wholesale (no Tk import remains under `tests/`).
11. **`tests/test_visible.py`** (`pytestmark = pytest.mark.visible`): real
    platform window opens and shows the three nav items; window not smaller
    than minimum at the real DPI; theme follows a forced light/dark switch.
    They must skip unless `IDM_UI_VISIBLE=1`.
12. **`docs/superpowers/specs/2026-12-07-pyside6-fluent-ui-visible-checks.md`**:
    the manual list of AC 42, each with steps and the expected result.
13. Run V1–V2 and report failures that point at application code to the
    coordinator rather than editing it.

## 5. Acceptance criteria

"Auto" = automated, offscreen, in the default `pytest` run. "Render" =
checked by an agent from the V4 PNGs. "Build" = V6–V8. "Visible" = only in
the owner-approved final phase (`pytest -m visible` or the manual list).

**Window and navigation**
1. `MainWindow` is a `qfluentwidgets.FluentWindow` titled
   `Video Auto-Downloader v{version.__version__}`, with nav items Download,
   Activity (top) and Settings (bottom); the Download page is current on
   open. *Auto.*
2. The Download page opens in mode `"title"`: `title_panel` visible,
   `range_panel` hidden; `set_mode("range")` shows only `range_panel`, and
   back. *Auto.*
3. The mode is not persisted: after using range mode and saving config, a new
   `MainWindow` opens in `"title"`, and no new config key is written. *Auto.*

**Source card**
4. `url_combo` items equal `config["url_history"]` in order; the field starts
   empty. *Auto.*
5. `request_remove_history(url)` removes it from `config["url_history"]`,
   saves, and updates the items. When `url` is the current field text, the
   field and the title are cleared and `checkpoint_label` reads
   "No saved checkpoint for this URL"; `config["marker_checkpoints"]` keeps
   its entry. Removing another entry leaves the field alone. *Auto.* (The ✕
   click itself: *Visible*.)
6. Picking a history item, pressing Enter, and focus-out each load that URL's
   checkpoint: `title_edit` = label, `checkpoint_label` = "Saved checkpoint:
   {label}"; an unknown URL clears the title and shows "No saved checkpoint
   for this URL". *Auto.*
7. `save_to_edit` starts as `config["download_dir"]`. The folder button calls
   `dialogs.ask_directory`; a path sets the field, `config["download_dir"]`
   and saves; "" changes nothing. *Auto.* (Real picker: *Visible*.)

**Starting a run**
8. Empty URL → `url_warning` visible with "Please enter a URL to process.",
   no worker call, no dialog. Typing in the field hides it. *Auto.*
9. Title mode with a blank title → `title_warning` visible with "Enter part of
   the title of the video to stop at.", no worker call, no dialog. *Auto.*
10. Valid title run: field shows the normalised URL (`example.com/a/` →
    `https://example.com/a/`); the URL is first in history; Save-to text is
    saved as `download_dir`; `save_config` and `ensure_download_dir` called;
    `worker.start_marker(1, url, title, config)` called once; status
    "Searching for title..."; button "Stop"; progress bar visible; result
    line empty. *Auto.*
11. Range run: `worker.start_page_range` called once; `config["pagination"]`
    is `{enabled: False, start 1, end 1}` for 1–1, `{True, 1, 3}` for 1–3,
    `{True, 2, 2}` for 2–2; `page_number_selector` unchanged; status
    "Opening browser...". *Auto.*
12. From/To: both minimum 1; setting From above To raises To to From; To
    cannot go below From. Initial values come from `config["pagination"]`
    (clamped). *Auto.*
13. One run at a time: while a run is active the button says "Stop", and
    `start_run()` returns False without a worker call. *Auto.*

**Progress and stop**
14. Stop with `request_stop() == True` → status "Stop requested"; with False
    → "Stop not sent: still starting"; the button is disabled until
    `finished`. *Auto.*
15. `bridge.stage` updates the status for the current run only; it is
    ignored for another run id, after "Stop requested", and once downloading.
    *Auto.*
16. A title run whose log gets the full line `Marker matched: 'X'.
    Downloading 3 video(s).` shows "Downloading newer videos..."; a range run
    with `"\n--- Video 1/3 ---"` shows "Downloading videos...". Partial lines,
    titles containing these strings, and the other kind's line do not. *Auto.*
17. `finished` → status "Ready", button "Download" enabled, progress bar
    hidden, `current_run` None; without a result, result line "Ended with no
    result. See Activity.". *Auto.*
18. `download_result_text` and `marker_result_text` give today's texts for
    every branch (No pages processed / Stopped / Processed N of M / No videos
    found / Completed / Partial; Stopped / No new videos since the marker /
    Finished / Title not found in N pages (search limit) / listing ended at
    page N / Search failed / Title not found. Nothing downloaded.), with "See
    Activity." replacing "See Details.". *Auto.*
19. A marker result calls `persist_marker_checkpoint(url, summary)`, sets the
    result line, and, when failures exist, calls `dialogs.show_warning_box`
    once on the GUI thread with title "Video downloads failed" and the exact
    `marker_failures_message` text (saved-checkpoint note only when saved).
    *Auto.*
20. Checkpoint semantics are unchanged: a complete run saves and displays the
    candidate and logs "Saved checkpoint: X"; an incomplete run does not; a
    save error keeps the old checkpoint and display and logs "Marker
    checkpoint could not be saved: ..."; a saved checkpoint is shown again by
    a new window. *Auto.*

**Activity and feedback**
21. Activity shows every logged message in order, read-only, scrolled to the
    end; the first line is exactly `RESPONSIBLE_USE_NOTICE` (says GPLv3);
    Clear empties it. *Auto.*
22. A problem line (`ERROR: x`, `ERROR launching browser: x`, `Marker
    checkpoint could not be saved: x`, `[dl] FAILED after x`, `[scan] page 3
    failed to render twice`) calls `dialogs.show_error_bar` with its first
    line and sets `last_problem`; a non-problem line (a title containing
    "ERROR", `[scan] page 3 ok`) does not. A new run start clears
    `last_problem` and closes the open bar. *Auto.*
23. Worker → GUI: with fake backends, `log`, `stage`, `download_result` /
    `marker_result` and `finished` arrive on the GUI thread; an exception in
    the flow logs `ERROR: <msg>` and still emits `finished`; a browser launch
    failure logs `ERROR launching browser: <msg>` plus the restart hint and
    emits no result. *Auto.*
24. `request_stop()` returns False before a backend object exists and True
    (forwarding `request_stop()`) while one does. *Auto.*

**Settings**
25. Fields show the config values. Editing one field and finishing the edit
    saves `merge_settings(live, ...)`, where `live` is the config at that
    moment (a URL or checkpoint written after the page was built is kept);
    `settings_saved` is emitted, `window.config` replaced, "Settings saved."
    logged. Finishing an edit with no change writes nothing. *Auto.*
26. Timeout text "", "abc", "1.5" or "-1" shows `timeout_error` and saves
    nothing; fixing it hides the error and saves. *Auto.*
27. Blank yt-dlp format saves `bv*+ba/b`; blank fallback selector keeps the
    existing `pagination.page_number_selector`; a non-blank one replaces it.
    *Auto.*
28. Folder buttons use `dialogs.ask_directory` and save on a pick. A save
    error shows an error bar and keeps the old config. No button in the
    window has the text "Save", "Cancel" or "Auto-Detect". *Auto.*
29. First run: an empty AdGuard path plus a detected path → stored, saved,
    "Auto-detected AdGuard AdBlocker: {path}" logged; a non-empty path → the
    detector is not called. *Auto.*

**Simplicity and layout**
30. No widget text in the window contains "Details", "Start download all",
    "Enable pagination", "Remove" or "Browse"; the Download page has exactly
    one push button with text (the action button). *Auto.*
31. With the window shown offscreen at `minimumSize()`, every Download-page
    control of section 2.4 (both modes, running and idle) is visible and lies
    inside the window. *Auto.* Same at 150% scale and in light/dark:
    *Render* (AC 39).

**Startup, selftest, packaging**
32. `run_bootstrap_with_splash`: progress messages appear in
    `SetupWindow.message_label`; on `BootstrapError` → `show_error_box(None,
    "Setup failed", msg)` and `SystemExit(1)`; on success the window closes
    and no box appears. *Auto.*
33. `main()` with `--version` prints the version; with `--selftest` exits
    with `bootstrap.selftest()`'s code; neither creates a `QApplication` or
    window. *Auto.*
34. `bootstrap.selftest()` returns 0 with the Qt check passing offscreen,
    3 with "SELFTEST FAIL: qt: ..." when `_qt_selftest` raises; importing
    `bootstrap` loads no PySide6 module. *Auto.*
35. No `.py` file in the repo imports `tkinter`; `gui_theme.py` and
    `tests/test_gui_theme.py` are gone; the spec excludes `tkinter`. *Auto.*
36. `LICENSE` contains "GNU GENERAL PUBLIC LICENSE", "Version 3, 29 June
    2007" and "Copyright (C) 2026 kenjinz"; README and the release-notes
    template say GPLv3, and README mentions MIT only in the v0.1.0 note.
    *Auto.*
37. `requirements.txt` pins `PySide6==6.10.3` and
    `PySide6-Fluent-Widgets==1.11.3`, lists `pytest-qt`, and has no
    `PyQt-Fluent-Widgets`, `PyQt5` or `PyQt6`. *Auto.*
38. `pytest` (default options) is green; `visible` tests are deselected;
    every backend test file is unchanged and passing. *Auto (V1).*
39. `scripts/render_ui.py` writes the 28 PNGs of V4; an agent confirms each
    shows all its controls unclipped and readable in light and dark, at
    minimum size and at 150%. *Render.*
40. `build.ps1` succeeds; the built exe's `--selftest` exits 0 in the
    background; `dist\VideoAutoDownloader` has no `tkinter` / `_tkinter`
    files; the folder size is recorded. *Build.*
41. PySide6 6.10.3 + PySide6-Fluent-Widgets 1.11.3 install and pass an
    offscreen import-and-construct probe on Python 3.13. *V9; else an open
    gap closed by the CI release build.*
42. Manual visible list (in the visible-checks doc): real window with Fluent
    title bar and Mica on Windows 11; theme follows the system light/dark
    setting; real folder pickers (Save to, Chrome dir, AdGuard); the ✕ on a
    history entry; keyboard tab order across the Download page; InfoBar and
    failure MessageBox look; first-run setup window during a real Chromium
    download; a real title run and a real 1–1 page-range run on an
    owner-chosen URL (needs the owner's authorisation); the built exe
    launched normally. *Visible.*
43. `main()` sets `Theme.AUTO`; the render shows both themes. *Auto (patched
    `setTheme` recorder) + Render.*
44. Closing the window during a run calls `worker.request_stop()` and
    closes. *Auto.*

## 6. Edge cases

- URL typed with spaces or without a scheme; `http://` kept as is.
- Removing the URL that is in the field vs. another entry; removing the last
  history entry (empty dropdown); history at `URL_HISTORY_MAX`.
- `set_history` while the user has typed text: the text stays and no
  checkpoint load fires.
- Focus-out on an empty URL field: shows "No saved checkpoint for this URL"
  and does not warn.
- A checkpoint label with quotes, brackets or a newline (titles can contain
  them); the stage regex must still need a full match.
- Stop pressed before the worker created its backend (`not_sent`), then the
  run continues and finishes normally; Stop pressed after the result arrived
  (status untouched, run is only closing).
- Signals for an old run id arriving after a new run started (ignored).
- `finished` without any result (browser launch failure) → "Ended with no
  result. See Activity."
- A worker exception whose `__str__` raises (`log_line` placeholder).
- Problem lines arriving in bursts: only one InfoBar open at a time.
- Settings edited while a run is active: the run keeps its config copy
  semantics as today (the worker got the dict at start; settings replace
  `window.config` with a new dict).
- Settings `editingFinished` fires twice (Enter then focus-out): second
  commit writes nothing.
- `save_config` raising (read-only file) in settings, checkpoint persist,
  history removal and run start. Run start and history removal keep today's
  behaviour (no special handling); settings and checkpoint paths handle it as
  specified.
- Config with missing `pagination` keys or `start_page`/`end_page` < 1 or
  end < start: spin boxes clamp.
- Window at minimum size with long URL / long checkpoint / long result text:
  text elides or wraps, never widens the window.
- 150% scale: minimum size still fits a 1366×768 screen less the taskbar
  (check the PNG dimensions in V4).
- `--selftest` in a process where a `QApplication` already exists (pytest):
  reuse it, do not set the platform.
- No `app.ico` present (tests from another cwd): window still builds.

## 7. Verification commands

Run from the worktree root in PowerShell. All silent: offscreen Qt, no
browser, no network beyond `pip install`, nothing visible.

**V0 — project venv (once).** The repo has no venv; system Python is 3.14.6.

```powershell
py -3.14 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller
```
Expected: exit 0. `venv\` is git-ignored and is what `build.ps1` prefers.

**V1 — full default test run.**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```
Expected: exit 0, 0 failed; summary shows the `visible` tests as deselected.
The 160 baseline backend tests still pass (their files are unchanged, except
`test_marker_checkpoints.py` and `test_bootstrap.py` as planned).

**V2 — visible tests are deselected and skip-guarded.**

```powershell
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --collect-only -m visible
```
Expected: lists only `tests/test_visible.py` items. (Do **not** run them.)

**V3 — pure logic has no Qt; no Tk anywhere.**

```powershell
.\venv\Scripts\python.exe -c "import sys, ui.logic; bad=[m for m in sys.modules if m.startswith(('PySide6','qfluentwidgets','tkinter'))]; print(bad); sys.exit(bool(bad))"
git grep -n -E "^\s*(import tkinter|from tkinter)" -- "*.py"
```
Expected: `[]` and exit 0; `git grep` prints nothing (exit 1).

**V4 — offscreen render PNG set.**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\venv\Scripts\python.exe scripts\render_ui.py --scale 1.0 --out build\ui-render
.\venv\Scripts\python.exe scripts\render_ui.py --scale 1.5 --out build\ui-render
```
The script itself forces `QT_QPA_PLATFORM=offscreen` and sets
`QT_SCALE_FACTOR` from `--scale` before importing Qt; it builds
`MainWindow(config=<in-memory sample>, worker=<inert fake>)` with
`config.save_config` and `config.auto_detect_adguard_extension_path`
patched out, resizes to `minimumSize()`, sets each state through the public
seams, waits ~300 ms of event processing for animations, and saves
`window.grab()`. Expected: exit 0 each, and these 28 files in `build\ui-render\`
(`build/` is git-ignored), each non-empty:

- `download-{state}-{theme}-{scale}x.png` for state in `idle-title`,
  `idle-range`, `running`, `finished`, `error` (InfoBar open), theme in
  `light`, `dark`, scale in `1.0`, `1.5` → 20 files;
- `activity-{theme}-{scale}x.png` and `settings-{theme}-{scale}x.png` → 8 files.

The script prints each path and the window size in pixels. An agent opens
the PNGs and checks AC 31/39/43. Mica is not drawn offscreen (accepted).

**V5 — packaging dry check (fast, before a full build).**

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\venv\Scripts\python.exe -c "import bootstrap, sys; sys.exit(bootstrap.selftest())"
```
Expected: prints `SELFTEST OK`, exit 0 (needs Playwright's driver and
imageio-ffmpeg from V0; no browser download).

**V6 — PyInstaller build + selftest gate (background, silent).** Run as a
background command; it takes several minutes.

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\build.ps1 *> build\build.log; "exit=$LASTEXITCODE"
```
Expected: log ends with `==> Done: ...zip` and the SHA-256; no `throw`. The
gate inside `build.ps1` runs `--selftest` with `Start-Process -Wait
-NoNewWindow`; the exe is windowed and the Qt check is offscreen, so nothing
appears. Do not double-click or launch the exe without `--selftest`.

**V7 — selftest exit code on the built exe (re-check).**

```powershell
$p = Start-Process -FilePath dist\VideoAutoDownloader\VideoAutoDownloader.exe -ArgumentList "--selftest" -Wait -PassThru -NoNewWindow -WindowStyle Hidden; $p.ExitCode
```
(If PowerShell rejects `-NoNewWindow` with `-WindowStyle`, drop
`-WindowStyle Hidden`.) Expected: `0`.

**V8 — bundle contents and size.**

```powershell
Get-ChildItem dist\VideoAutoDownloader -Recurse -Include "*tkinter*","_tkinter*","tcl*","tk86*" | Select-Object -First 5 FullName
"{0:N0} MB" -f ((Get-ChildItem dist\VideoAutoDownloader -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
```
Expected: the first command prints nothing; record the size in the
verification report (the design expects roughly +60–100 MB over the Tk build;
over that is a finding to report, not a failure).

**V9 — Python 3.13 probe (if available).**

```powershell
py -3.13 --version
```
If 3.13 exists: create `%TEMP%\idm-py313` with `py -3.13 -m venv`, install
`PySide6==6.10.3 PySide6-Fluent-Widgets==1.11.3`, and run an offscreen probe
that imports both, creates `QApplication`, constructs `FluentWindow`,
`EditableComboBox`, `SegmentedWidget`, `SpinBox`,
`IndeterminateProgressBar`, and grabs one PNG. Expected: exit 0. If 3.13 is
not installed (the research found none), do **not** install a Python runtime
without asking the coordinator; record AC 41 as an open verification gap,
closed by the first CI release build (`workflow_dispatch` dry run builds on
3.13 and runs the same selftest), which needs the owner's push approval.

**Final phase only (after the owner approves):**

```powershell
$env:IDM_UI_VISIBLE = "1"
.\venv\Scripts\python.exe -m pytest -q -m visible
```
plus the manual list in
`docs/superpowers/specs/2026-12-07-pyside6-fluent-ui-visible-checks.md`.

## 8. Risks and open questions

- **Python 3.13 compatibility is unproven locally** (AC 41). PySide6 6.10.x
  publishes 3.13 wheels, so the risk is low, but the only proof will be the
  CI build unless a 3.13 runtime is approved for local install.
- **The ✕ per history entry.** qfluentwidgets' `EditableComboBox` dropdown
  has no per-item buttons; the implementer needs a custom drop-down or menu
  item widget. Its look and clicking it are visible-only checks (AC 5, 42);
  the automated seam is `request_remove_history`.
- **Trimming Qt modules can break qfluentwidgets or the offscreen plugin in
  the frozen build.** The Qt selftest (FluentWindow + icon + grab, offscreen)
  is the gate; if it fails, remove excludes one at a time. The PyInstaller
  PySide6 hook must still ship `platforms/qoffscreen.dll` for the selftest;
  confirm in V6/V8.
- **Exe size** is an estimate (60–100 MB more); untrimmed PySide6 is 629 MB.
  V8 records the real number.
- **`qfluentwidgets` prints a "QFluentWidgets Pro" banner on import** to
  stdout. Harmless in the windowed exe and in tests; noted so nobody chases
  it.
- **GitHub licence detection** may not recognise GPLv3 with the two-line
  copyright header above the text. If the owner cares about the badge on the
  repo page, move the copyright line to README only; this does not affect
  compliance.
- **Building locally needs the full requirements in a venv** (crawl4ai,
  Playwright driver, imageio-ffmpeg). V0 installs them; this is a pip
  download, not a site crawl.
- **pytest-qt with PySide6 offscreen on Windows** has worked in the probe
  for construction and `grab()`; focus events (AC 6) are sent directly with
  `QApplication.sendEvent(QFocusEvent(...))` since offscreen windows don't
  take real focus.
