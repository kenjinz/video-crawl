# PySide6 + Fluent UI redesign — design

Date: 2026-12-07 · Branch: `kenjinz/pyside6-fluent-ui` (from `master` @ dc5108c),
PR target `master` · Status: draft for approval

## Intent

The Tkinter/ttk (`clam`) UI looks dated, even after the July refresh. The
limiting factor is the toolkit, not Python: ttk can't do rounded controls,
Mica, animation, system dark mode or a modern title bar. The owner wants the
app to look modern and stay **simple**: fewer buttons, one obvious action.

Research (2026-12-07) settled the toolkit: PySide6 is used ~10–20× more than
Flet 1.0 by every recent measure, and the most popular modern downloaders on
GitHub (Ghost-Downloader-3, Bili23-Downloader) use PySide6 +
PySide6-Fluent-Widgets under GPLv3. The owner chose the same stack and
licence.

## Goals

1. Rebuild the GUI in **PySide6 + PySide6-Fluent-Widgets** (`qfluentwidgets`),
   Windows 11 Fluent look, following the system light/dark theme, with Mica on
   Windows 11.
2. Keep these functions, all working as they do today:
   - **Saved URLs** — editable URL field with history dropdown; removing an
     entry from history.
   - **Save to** directory, persisted to config.
   - **Stop at title** (marker-range download) — the default, everyday mode.
   - **Saved checkpoint** per URL — auto-loaded when a URL is chosen or typed,
     shown under the title field, saved after a complete run (existing
     `config.py` / `marker_range.py` logic, unchanged).
   - **Progress status** — current stage, activity indicator, one-line result.
3. Keep a **Page range** mode (From/To page) for the rare "download pages N–M"
   case. It replaces "Start download all" and the "Enable pagination" checkbox.
4. Fewer buttons: one **Download** button that becomes **Stop** while running.
5. Relicense the project from MIT to **GPLv3** (required by
   PySide6-Fluent-Widgets' non-commercial licence).

## Non-goals

- No change to download, discovery, auto-profile, pagination or checkpoint
  *backend* behaviour (`orchestrator.py`, `paginator.py`, `marker_range.py`,
  `discoverer.py`, `auto_profiler.py`, `downloader.py`, `config.py` logic).
- No "to the last page" option (owner: not needed, keep it simple).
- No per-site selector editor. Page selectors are already derived per site by
  `AutoProfiler`; the global selector is only a fallback.
- No per-video determinate progress bar (the backend doesn't report
  per-video byte progress to the UI today; not adding it now).
- No change to the CLI dev scripts.

## Anti-goals (a failure even if it works)

- A busier screen than today: more visible buttons, more fields, more panels.
- Page range taking equal visual weight with Up to title.
- Breaking the checkpoint behaviour, the first-run Chromium setup, or the
  release build.

## Constraints

- Python 3.13 in CI (`.github/workflows/release.yml`); PySide6 6.10.x supports it.
- Release = PyInstaller one-folder build (`VideoAutoDownloader.spec`), unsigned,
  slim (browsers fetched on first run by `bootstrap.py`). Qt adds roughly
  60–100 MB; accepted. Trim unused Qt modules where easy (WebEngine, Qml,
  Quick3D, Multimedia, etc.).
- `bootstrap` must still be imported before anything that imports Playwright
  (see top of `app.py`).
- Downloads run on a background thread with their own asyncio loop
  (`_run_download_thread`, `_run_marker_thread`); the UI must be updated only
  on the Qt main thread.
- Do not install `PyQt-Fluent-Widgets` alongside `PySide6-Fluent-Widgets` (same
  import name `qfluentwidgets`). Pin `PySide6` and `PySide6-Fluent-Widgets`
  to compatible versions (reference projects use PySide6 6.10.3 +
  PySide6-Fluent-Widgets 1.11.3).
- Live crawls of real sites and real downloads need the owner's explicit
  authorisation (Orca rules).

## Approaches considered

| Option | Trade-off | Outcome |
|---|---|---|
| Reskin Tkinter with sv-ttk | Smallest change; still Tk underneath, limited polish | Rejected — owner wants a real modern look |
| PySide6, plain Qt (keep MIT) | Native Win11 style since Qt 6.7, LGPL; less polish (no nav rail, Mica, InfoBar) | Rejected — owner prefers the Fluent pack |
| **PySide6 + Fluent Widgets, GPLv3** | Best look, proven by the top downloaders; GPL and +60–100 MB exe | **Chosen** |
| Flet 1.0 | Modern, async-friendly; far smaller ecosystem, stable only since Sept 2026 | Rejected on adoption data |

## The design

### Window

`qfluentwidgets.FluentWindow`, title "Video Auto-Downloader v{version}",
app icon `app.ico`. Theme follows the system (`Theme.AUTO`); Mica enabled on
Windows 11. Left navigation rail with three pages:

| Rail item | Icon | Page |
|---|---|---|
| Download (top, default) | download | Download page |
| Activity (top) | history/document | Log transcript |
| Settings (bottom) | settings | Settings page |

This replaces the old "Details" and "Settings" buttons and the separate
Details window.

### Download page

```
Download
┌ Source ─────────────────────────────────────────────┐
│ URL      [ https://example-site.com/cat/        ▾ ] │
│ Save to  [ C:\Downloads\Videos               📁  ] │
└──────────────────────────────────────────────────────┘
┌ What to download ───────────────────────────────────┐
│  [ Up to title | Page range ]   ← segmented switch  │
│                                                      │
│  (Up to title)                                       │
│  [ Part of the title to stop at                  ]   │
│  ● Saved checkpoint: "Episode 214 – …"               │
│  Downloads newer videos only. The match is skipped.  │
│                                                      │
│  (Page range)                                        │
│  From [ 1 ]  To [ 1 ]     1 to 1 = just this page    │
└──────────────────────────────────────────────────────┘
┌ Progress ───────────────────────────────────────────┐
│ Ready                                 [ ⬇ Download ] │
│ ░░░░░░░░░░░░░░░░░░░░░░ (indeterminate while running) │
│ Finished: 12 downloaded, 0 failed, 0 skipped         │
└──────────────────────────────────────────────────────┘
```

**Source card**
- URL: editable combo box with the saved history (`config["url_history"]`).
  Each dropdown entry has a small ✕ that removes it from history
  (`remove_url_from_history` + `save_config`). Replaces the Remove button.
  If the removed entry is the current URL, clear the field and the checkpoint
  display (today's behaviour).
- Picking a history item, or leaving the field (focus out / Enter), loads that
  URL's checkpoint (`get_marker_checkpoint`) into the title field and the
  checkpoint tag — same triggers as today.
- Save to: line edit with a trailing folder button inside the field that opens
  the folder picker and saves `download_dir`. Replaces Browse.

**What to download card**
- A two-segment switch: **Up to title** (default) | **Page range**.
- The window always opens on **Up to title**; the choice is not persisted
  (owner: page range is rare, keep it simple).
- Only the selected mode's fields are visible.
- Up to title: title line edit, checkpoint tag ("Saved checkpoint: …" or
  "No saved checkpoint for this URL"), one muted hint line.
- Page range: From and To spin boxes (min 1, To ≥ From enforced by the
  controls), one muted hint "1 to 1 downloads just this page". Values are
  saved to `config["pagination"]` as today.

**Progress card**
- Status line (stage text, same wording as today: "Searching for title…",
  "Opening browser…", "Working on the page…", "Downloading newer videos…",
  "Downloading videos…", "Stop requested", "Ready").
- The one action button sits on the status line's right: accent
  **Download** when idle; **Stop** while a run is active. After Stop is
  pressed it is disabled until the run ends.
- Indeterminate progress bar, visible only while a run is active.
- Result line: the existing one-line result texts (`_marker_result_text`,
  `_show_download_result`), unchanged in wording.

**Starting a run**
- Up to title → the existing marker-range flow (`MarkerRangeDownloader`).
  Empty title → inline warning ("Enter part of the title of the video to stop
  at.") instead of a modal box.
- Page range → the existing orchestrator flow with
  `pagination.enabled = (To > 1 or From > 1)`, `start_page = From`,
  `end_page = To`. From 1 To 1 = single page, identical to today's "Start
  download all" with pagination off.
- Empty URL → inline warning on the URL field.
- URL normalisation (add `https://`), adding to history, saving config and
  `ensure_download_dir` stay as today.

**Feedback**
- Logged problem lines (`_PROBLEM_PREFIXES`) show as a Fluent `InfoBar`
  (error) at the top of the window instead of the red "Last error" line.
- Failed videos after a marker run show in a Fluent `MessageBox` with the same
  text as today's warning.
- The legal/responsible-use notice stays as the first Activity log line,
  updated to say GPLv3.

**Wording**
- Result lines that say "See Details." say "See Activity." (the Details
  window no longer exists).

### First-run setup window

`_run_bootstrap_with_splash` (today a Tk window plus a Tk "Setup failed" error
box) moves to Qt: a small frameless/plain Qt window shown before `MainWindow`
with the same progress text, kept responsive from the bootstrap progress
callback (`QApplication.processEvents()`), and a Qt/Fluent message box on
failure. With this, no Tk is left and `tkinter` is excluded from the build.
*(Designer's call.)*

### Activity page

Read-only monospace log of every message (same content as today's Details
window), auto-scrolls to the end, with one "Clear" button in the page header.

### Settings page

Fluent setting cards grouped as today:
- **Browser:** Chrome user data directory (folder picker), AdGuard extension
  path (folder picker), with today's hints. The AdGuard **Auto-Detect** button
  is dropped (fewer buttons): `_check_first_run` already auto-detects the path
  silently whenever it is empty, so clearing the field and restarting
  re-detects it. *(Designer's call.)*
- **Download:** yt-dlp format string, with today's hint.
- **Timeouts:** page load, between videos (ms).
- **Advanced:** fallback page selector (`pagination.page_number_selector`),
  with a hint that sites are normally detected automatically.

Changes save when edited (Fluent style), using the live config so a
checkpoint or URL written meanwhile is kept (today's `current_config`
behaviour). No Save/Cancel buttons. Invalid timeout values are rejected
inline and not saved.

### Threading

Replace the 100 ms Tk polling of the log queue with a Qt signal bridge: a
`QObject` with signals (`log(str)`, `stage(str)`, `finished(...)`, etc.)
emitted from the worker thread and delivered to the UI thread by Qt's queued
connections. The worker threads and their asyncio loops stay as they are.

### Run-state simplification

With one action button, only one run can be active at a time. The
overlapping-runs bookkeeping (`combined`, "Multiple runs active",
"Download still active") is removed. The stop semantics stay:
"Stop requested" when a worker received it, "Stop not sent: still starting"
otherwise; result texts distinguish stopped vs finished as today.

### Code layout

- `app.py` — entry point and `MainWindow` (FluentWindow).
- New `ui/` package: `download_page.py`, `activity_page.py`,
  `settings_page.py`, `worker_bridge.py` (signals + thread start/stop).
- Keep pure logic that is UI-independent and testable (result-text builders,
  problem-line detection, stage regexes) in a module with no Qt import, so
  tests can cover it without a display.
- Delete `gui_theme.py` and its test (Fluent handles theming).

### Licence switch

- `LICENSE` → full GPLv3 text, `Copyright (C) 2026 kenjinz`.
- README: licence badge/section and the "Legal / Responsible use" paragraph
  say GPLv3; note that v0.1.0 was released under MIT.
- Startup notice in the Activity log says GPLv3.
- `.github/RELEASE_NOTES_TEMPLATE.md` (says "(MIT)"), `make_version_info.py`
  and any other metadata that names MIT.
- `tests/test_release_hygiene.py` updated if it checks licence text.

### Packaging

- `requirements.txt`: add pinned `PySide6` and `PySide6-Fluent-Widgets`.
- `VideoAutoDownloader.spec`: collect PySide6/qfluentwidgets resources;
  exclude `tkinter` and unused Qt modules; keep `--selftest` passing.
- `build.ps1` / `build.sh` / CI unchanged except for what the spec needs.
- **`--selftest` gains a Qt check** (`bootstrap.selftest()`): import PySide6
  and qfluentwidgets, create a `QApplication` with the `offscreen` platform,
  and construct one Fluent widget. This makes the release gate catch a build
  that is missing Qt plugins or qfluentwidgets resources (the likeliest
  packaging failure after trimming Qt modules). *(Designer's call.)*

### Tests

- Rewrite `tests/test_app_ui.py` for Qt using `pytest-qt` (`qtbot`), with
  `QT_QPA_PLATFORM=offscreen` so it runs headless. No new CI test workflow:
  tests run locally as today (the release workflow keeps Windows minutes low).
  *(Designer's call.)*
- Keep `test_marker_checkpoints.py` and `test_url_history.py` behaviour
  coverage; update only where they import Tk UI.
- Cover: history remove via ✕, checkpoint load on select/focus-out, mode
  switch shows the right fields, Download↔Stop states, page-range → config
  mapping (1–1 = pagination off), result texts, problem → InfoBar, settings
  save-on-edit preserving live config.

## Verification

**All local checks run silently.** The owner works on the same machine while
checks run, so nothing may open a visible window, steal focus, show a modal
dialog, or launch a visible browser. Concretely:

- Every Qt process started by tests, scripts or agents sets
  `QT_QPA_PLATFORM=offscreen` (set in `tests/conftest.py` before any Qt
  import, and in any helper script).
- Tests never block on a dialog: `MessageBox`, `QFileDialog` and `InfoBar` are
  patched or driven by `qtbot`; a test that would open a real modal fails
  rather than waits.
- **Visual check without a window:** a helper script (e.g.
  `scripts/render_ui.py`) builds `MainWindow` offscreen, fills it with sample
  state (idle, running, finished, error InfoBar; both switch modes), and
  saves PNGs with `widget.grab().save(...)` for light and dark themes, at
  the minimum size and at 150% scale (`QT_SCALE_FACTOR=1.5`). Agents review
  those PNGs; the owner looks at them only when asked. Mica isn't drawn
  offscreen; that is accepted.
- `--selftest` of the built exe runs offscreen (its Qt check uses the
  `offscreen` platform) and in the background.
- No live crawl or real download, and no visible `python app.py` launch, as
  part of routine checks. Those happen only when the owner asks.

**Checks that need the visible app** (real window, real title bar/Mica, a
real folder picker, a live crawl/download, or launching the built exe
normally) are not run during implementation or review. Each one is:

- written as a pytest test marked `@pytest.mark.visible` (registered in
  `pytest.ini`, deselected by default via `addopts = -m "not visible"`), or,
  when it can't be automated, listed as a manual step in
  `docs/superpowers/specs/2026-12-07-pyside6-fluent-ui-visible-checks.md`;
- run only in the **final phase, after the owner explicitly approves it**,
  with `pytest -m visible` plus the manual list.

Pass criteria:
- `pytest` green (existing backend tests untouched and passing).
- Rendered PNGs show every Download-page control at the minimum size and at
  150% scale, in light and dark.
- `build.ps1` succeeds; the built exe's `--selftest` passes; record the
  exe folder size.

## Left to the builder

- Exact Fluent widgets and icons for each element (e.g. `SegmentedWidget`,
  `EditableComboBox`, `SpinBox`, `IndeterminateProgressBar`, `InfoBar`),
  within the layout above.
- Spacing, card titles, and window default/minimum size (minimum must keep
  all Download-page controls visible).
- How the ✕-per-history-item is implemented (custom delegate or Fluent menu).
