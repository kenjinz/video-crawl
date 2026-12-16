# Download Page Declutter and Per-Video Progress Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Compact the sign-in row and replace the one-line status with a per-page, per-video progress list fed by structured engine events.

**Architecture:** The engine orchestrators (`PageRangeRun`, `MarkerRangeDownloader`) gain an optional `on_progress(event: dict)` callback; yt-dlp percent flows up through `VideoResolver` via an `on_percent(float)` callback. `WorkerBridge` forwards events as `progress(run_id, event)`. A pure `ProgressModel` (new `ui/progress_model.py`) turns events into groups, counts, collapse state and status text; a `ProgressView` widget (new `ui/progress_view.py`) renders it inside the Progress card.

**Tech Stack:** Python 3, PySide6, qfluentwidgets, yt-dlp, pytest + pytest-qt (offscreen).

**Spec:** `docs/superpowers/specs/2026-12-16-ui-declutter-progress-design.md`

## Global Constraints

- Progress is never parsed from log text; only `on_progress` events drive the view.
- Events never carry URLs: video ids are `(page, position)` tuples.
- Callbacks default to `None` / no-op: the CLI (`series_downloader.py`) and every existing caller behave exactly as today.
- The percent and "Waiting Xs before next video..." log lines are skipped only when a progress callback is given.
- Long titles or many pages must never widen or heighten the window; titles elide on one line with the full title in a tooltip.
- The list's scroll area keeps a minimum of about 4 rows.
- The sign-in note never claims the sign-in worked.
- Checks run offscreen (`QT_QPA_PLATFORM=offscreen` is already forced by `tests/conftest.py`); run the suite with `python -m pytest -q`.
- Baseline before this plan: `512 passed, 11 deselected`.

## Review Focus

1. A progress event from a previous run arriving after a new run started — ignored (run_id check) → test in Task 5.
2. A 200-character title or 30 page groups — window minimum size unchanged → test in Task 5.
3. Stop pressed mid-page — remaining rows of that page show as stopped and the header says `· k stopped`; rows still queued/active when the run ends become stopped → tests in Tasks 1 and 3.
4. A signed run (runtime origin set) — no event payload contains `http` → test in Task 3.
5. A percent event for an unknown id or for a row already done — ignored, no crash, done row stays at 100 → test in Task 1.

---

### Task 1: Pure progress model

**Files:**
- Create: `ui/progress_model.py`
- Test: `tests/test_progress_model.py`

**Interfaces:**
- Produces (used by Tasks 5, 7):
  - Constants `QUEUED="queued"`, `ACTIVE="active"`, `DONE="done"`, `FAILED="failed"`, `SKIPPED="skipped"`.
  - `@dataclass VideoRow(id: tuple[int, int], title: str, state: str = QUEUED, percent: float = 0.0)`
  - `@dataclass PageGroup(page: int, videos: list[VideoRow], watched: int = 0, expanded: bool = True, user_toggled: bool = False)` with properties `done`, `failed`, `skipped`, `total` (ints) and `finished` (bool: no row queued/active).
  - `class ProgressModel`: `reset()`, `apply(event: dict) -> int | None` (page number whose group changed, None when ignored), `toggle(page: int) -> None`, `finish() -> None`, `groups: list[PageGroup]` (insertion order), `has_rows: bool`, `header_text(group: PageGroup) -> str`, `status_text(kind: str) -> str` (`kind` is `ui.logic.MODE_TITLE` / `MODE_RANGE`).
- Event shapes (exactly as the spec, ids are tuples):
  - `{"kind": "page", "page": n, "pages_total": m | None, "videos": [{"id": (n, pos), "title": str}], "watched": k}`
  - `{"kind": "video", "id": (n, pos), "state": "active" | "done" | "failed" | "skipped"}`
  - `{"kind": "percent", "id": (n, pos), "percent": float}`

- [ ] **Step 1: Write the failing tests**

```python
from ui import progress_model as pm
from ui.logic import MODE_RANGE, MODE_TITLE

def page(n, count, total=None, watched=0):
    return {"kind": "page", "page": n, "pages_total": total, "watched": watched,
            "videos": [{"id": (n, i), "title": f"T{n}.{i}"} for i in range(1, count + 1)]}

def vid(n, i, state):
    return {"kind": "video", "id": (n, i), "state": state}

def test_page_event_creates_expanded_group_of_queued_rows():
    m = pm.ProgressModel(); assert m.apply(page(1, 3, total=5)) == 1
    g = m.groups[0]
    assert [r.state for r in g.videos] == [pm.QUEUED] * 3 and g.expanded and m.has_rows

def test_percent_updates_active_row_and_done_sets_100():
    m = pm.ProgressModel(); m.apply(page(1, 2)); m.apply(vid(1, 1, "active"))
    m.apply({"kind": "percent", "id": (1, 1), "percent": 68.0})
    assert m.groups[0].videos[0].percent == 68.0
    m.apply(vid(1, 1, "done")); assert m.groups[0].videos[0].percent == 100.0

def test_percent_for_unknown_or_done_row_is_ignored():
    m = pm.ProgressModel(); m.apply(page(1, 1)); m.apply(vid(1, 1, "done"))
    assert m.apply({"kind": "percent", "id": (1, 1), "percent": 5.0}) is None
    assert m.apply({"kind": "percent", "id": (9, 9), "percent": 5.0}) is None
    assert m.groups[0].videos[0].percent == 100.0

def test_page_all_done_collapses_but_failure_keeps_it_open():
    m = pm.ProgressModel(); m.apply(page(1, 1)); m.apply(page(2, 2))
    m.apply(vid(1, 1, "done")); assert not m.groups[0].expanded
    m.apply(vid(2, 1, "failed")); m.apply(vid(2, 2, "done")); assert m.groups[1].expanded

def test_user_toggle_wins_over_auto_collapse():
    m = pm.ProgressModel(); m.apply(page(1, 1))
    m.toggle(1); m.toggle(1)          # user opened it again by hand
    m.apply(vid(1, 1, "done")); assert m.groups[0].expanded

def test_header_text_counts():
    m = pm.ProgressModel(); m.apply(page(2, 4, watched=2))
    m.apply(vid(2, 1, "done")); m.apply(vid(2, 2, "failed")); m.apply(vid(2, 3, "skipped"))
    assert m.header_text(m.groups[0]) == "Page 2   1/4 · 1 failed · 1 stopped · 2 watched skipped"
    m2 = pm.ProgressModel(); m2.apply(page(1, 1)); m2.apply(vid(1, 1, "done"))
    assert m2.header_text(m2.groups[0]) == "Page 1   1/1 ✓"

def test_status_text_by_mode():
    m = pm.ProgressModel(); m.apply(page(1, 2, total=5)); m.apply(page(3, 2, total=5))
    m.apply(vid(1, 1, "done"))
    assert m.status_text(MODE_RANGE) == "Page 3 of 5 · 1 of 4 downloaded"
    assert m.status_text(MODE_TITLE) == "1 of 4 downloaded"

def test_finish_turns_queued_and_active_into_stopped():
    m = pm.ProgressModel(); m.apply(page(1, 2)); m.apply(vid(1, 1, "active"))
    m.finish(); assert [r.state for r in m.groups[0].videos] == [pm.SKIPPED] * 2

def test_reset_and_malformed_events():
    m = pm.ProgressModel(); m.apply(page(1, 1)); m.reset(); assert not m.has_rows
    assert m.apply({"kind": "nonsense"}) is None and m.apply({}) is None
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m pytest tests/test_progress_model.py -q`
Expected: FAIL — `ModuleNotFoundError: ui.progress_model`

- [ ] **Step 3: Implement `ui/progress_model.py`**

Rules beyond the tests: an `active` event expands its group unless `user_toggled`; a page event for a page already present is ignored (returns None); `status_text(MODE_RANGE)` uses the latest page event's `page` and its `pages_total`, and falls back to the title-mode text when `pages_total` is None; `header_text` uses three spaces after `Page n`, `✓` only when every row is done, and omits zero counts. `apply` never raises on a malformed event.

- [ ] **Step 4: Run to verify they pass**

Run: `python -m pytest tests/test_progress_model.py -q` — Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add ui/progress_model.py tests/test_progress_model.py
git commit -m "feat: pure progress model for per-page video progress"
```

---

### Task 2: Percent callback through downloader and resolver

**Files:**
- Modify: `downloader.py` (`YtDlpDownloader.__init__` ~174, `_progress_hook` ~315)
- Modify: `engine/resolver.py` (`VideoResolver.__init__` ~81, construction at ~119 and ~197)
- Test: `tests/test_engine_resolver.py`, new `tests/test_downloader_progress.py`

**Interfaces:**
- Produces: `YtDlpDownloader(config, log_callback=None, on_percent: Callable[[float], None] | None = None)`; `VideoResolver(session, config, log, names, downloader_cls=YtDlpDownloader, on_percent: Callable[[float], None] | None = None)`. The resolver passes `on_percent=` to `downloader_cls` **only when it is not None**, so existing fakes taking `(config, log=None)` keep working.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_downloader_progress.py
from downloader import YtDlpDownloader

def _hook(d, pct): d._progress_hook({"status": "downloading", "_percent_str": f"{pct}%", "_speed_str": "1MiB/s"})

def test_without_callback_logs_every_ten_percent_as_before():
    lines = []; d = YtDlpDownloader({}, lines.append)
    for p in (1.0, 5.0, 12.0, 25.5): _hook(d, p)
    assert lines == ["    1.0% at 1MiB/s", "    12.0% at 1MiB/s", "    25.5% at 1MiB/s"]

def test_with_callback_reports_whole_percent_changes_and_skips_percent_lines():
    lines, seen = [], []; d = YtDlpDownloader({}, lines.append, on_percent=seen.append)
    for p in (1.2, 1.7, 2.1, 50.0): _hook(d, p)
    assert seen == [1.2, 2.1, 50.0] and lines == []
    d._progress_hook({"status": "finished", "filename": "x/a.mp4"})
    assert lines == ["    Finished: a.mp4"]
```

The first test pins today's behaviour (a line each time the 10% bucket rises, starting at bucket 0). In `tests/test_engine_resolver.py` add `test_on_percent_reaches_the_downloader`: a `FakeDownloader` subclass whose `__init__(self, config, log=None, on_percent=None)` records `on_percent`; build `VideoResolver(..., downloader_cls=Sub, on_percent=cb)`, run `fetch` on the existing direct-link fixture and assert the recorded callback `is cb`. Add `test_no_on_percent_keeps_two_arg_construction` with the plain `FakeDownloader` (no `on_percent` param) and no callback: fetch succeeds.

- [ ] **Step 2: Run to verify they fail**

Run: `python -m pytest tests/test_downloader_progress.py tests/test_engine_resolver.py -q`
Expected: FAIL — unexpected keyword `on_percent`.

- [ ] **Step 3: Implement** — store `on_percent`; in the hook, when it is set, call it with the float percent whenever `int(pct)` differs from the last reported int (reset to -1 on finished/error) and do not log the percent line; otherwise keep the 10% logging. Resolver stores `on_percent` and adds it to both `downloader_cls(...)` calls when set.

- [ ] **Step 4: Run** `python -m pytest tests/test_downloader_progress.py tests/test_engine_resolver.py -q` — Expected: PASS.

- [ ] **Step 5: Commit** — `git commit -m "feat: optional percent callback from yt-dlp through the resolver"`

---

### Task 3: Orchestrators emit progress events

**Files:**
- Modify: `engine/page_range.py` (`PageRangeRun.__init__`, `run` page loop ~100-125, `_download_page` ~182-227)
- Modify: `marker_range.py` (`MarkerRangeDownloader.__init__` ~113, `_download` ~279-337, resolver construction ~280)
- Modify: `tests/engine_fakes.py` (`FakeResolver.__init__` gains `**kwargs`), `tests/test_marker_range.py` (`_Resolver.__init__` gains `**kwargs`)
- Test: `tests/test_engine_page_range.py`, `tests/test_marker_range.py`

**Interfaces:**
- Consumes: event shapes from Task 1; `VideoResolver(..., on_percent=...)` from Task 2.
- Produces: `PageRangeRun(config, log, session_cls=EngineSession, resolver_cls=VideoResolver, on_progress=None)`; `MarkerRangeDownloader(config, log_callback=None, on_progress=None)`. The existing `MarkerRangeDownloader.progress` property is untouched. Both construct their resolver with `on_percent=` only when `on_progress` is set; the percent callback emits `{"kind": "percent", "id": <current card id>, ...}` for the card being fetched.

Emission rules:
- Page range: after `eligible` is computed and before `_download_page`, emit one `page` event with `pages_total=end`, the eligible cards as videos (`id=(card.page, card.position)`, `title=card.text`) and `watched=watched_now`. Skip the event when there are no eligible cards. Per card: `active` before `fetch`, then `done` / `failed`. On stop inside `_download_page`, emit `skipped` for each remaining card. The "Waiting Xs" line is not logged when `on_progress` is set (the sleep still happens).
- Title mode: in `_download`, before the loop, group `cards` by `card.page` in order and emit one `page` event per page with `pages_total=None` and `watched=0` (title mode has no per-page watched counts; the summary line already reports them). Per card: `active` once (not per retry), then `done` or `failed` after the last attempt; on stop, `skipped` for the rest.
- A sign-in wall emits nothing extra; `ProgressModel.finish()` settles leftover rows.

- [ ] **Step 1: Write the failing tests** (use the existing fakes/fixtures in each file; collect events with `events = []` and `on_progress=events.append`):
  - `test_page_range_emits_page_then_active_done_per_card` — two cards on page 1: `events[0]["kind"] == "page"`, `events[0]["pages_total"] == <end>`, ids `[(1, 1), (1, 2)]`, then states `active, done, active, done` in order.
  - `test_page_range_failed_card_emits_failed`.
  - `test_page_range_stop_emits_skipped_for_rest` — request stop during the first fetch: remaining card gets `skipped`.
  - `test_page_range_watched_count_in_page_event`.
  - `test_page_range_without_callback_logs_waiting_line` and `test_page_range_with_callback_omits_waiting_line` (non-zero `timeout_between_videos`).
  - `test_signed_run_events_carry_no_urls` — config with `site_profile.RUNTIME_ORIGIN_KEY` set: `"http" not in repr(events)`.
  - `test_marker_emits_page_groups_from_card_pages` — to-download cards on pages 1 and 2: two `page` events, `pages_total is None`.
  - `test_marker_retry_emits_one_active_and_final_state`.
  - `test_marker_stop_emits_skipped_for_rest`.

- [ ] **Step 2: Run** `python -m pytest tests/test_engine_page_range.py tests/test_marker_range.py -q` — Expected: new tests FAIL (unexpected keyword `on_progress`).

- [ ] **Step 3: Implement** the rules above; a private `_emit(event)` on each orchestrator calls `on_progress` when set and swallows nothing (a UI callback bug should surface in tests).

- [ ] **Step 4: Run** the same command plus `python -m pytest -q` — Expected: all PASS, nothing else regressed.

- [ ] **Step 5: Commit** — `git commit -m "feat: page and video progress events from both download flows"`

---

### Task 4: Bridge forwards progress events

**Files:**
- Modify: `ui/worker_bridge.py` (`WorkerBridge` signals ~37-42, `_async_page_range` ~147, `_async_marker` ~179)
- Test: `tests/test_worker_bridge.py`

**Interfaces:**
- Produces: `WorkerBridge.progress = Signal(int, object)` — `(run_id, event dict)`. Both flows pass `on_progress=lambda event: self.bridge.progress.emit(run_id, event)` to the orchestrator constructors.

- [ ] **Step 1: Write the failing test** `test_page_range_progress_reaches_bridge_with_run_id` (and the marker twin), following the file's existing pattern for faking the orchestrator: the fake orchestrator calls its `on_progress({"kind": "page", ...})` inside `run`; assert the bridge's `progress` signal fired with `(run_id, that event)`.
- [ ] **Step 2: Run** `python -m pytest tests/test_worker_bridge.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests/test_worker_bridge.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: worker bridge forwards progress events"`

---

### Task 5: Progress view on the Download page, wired to the window

**Files:**
- Create: `ui/progress_view.py`
- Modify: `ui/download_page.py` (Progress card ~351-368, `set_running` ~617)
- Modify: `app.py` (`_connect_signals` ~145, `start_run`, `_on_stage`, `_on_finished` ~387-407)
- Test: `tests/test_app_ui.py`

**Interfaces:**
- Consumes: `ProgressModel` (Task 1), `WorkerBridge.progress` (Task 4).
- Produces:
  - `class ProgressView(QWidget)` (objectName `progressView`): `model: ProgressModel`, `reset()`, `apply(event: dict) -> None` (re-renders only the changed group), `finish()`, `toggle_page(page: int)`, `group_widget(page: int) -> QWidget | None`, `row_widget(id) -> QWidget | None`. Each row exposes `title_label` (elided, full title in tooltip), `bar` (determinate `ProgressBar`, visible only while active) and `percent_label`. Each group header is clickable and calls `toggle_page`.
  - `DownloadPage.progress_view: ProgressView`; the Progress card gets layout stretch 1 and replaces the page's bottom `addStretch(1)`; the scroll area's minimum height is about 4 rows.
  - `DownloadPage.hide_busy_bar() -> None` hides and stops the indeterminate bar.
- Window behaviour (`app.py`):
  - `start_run` calls `progress_view.reset()` once the run really starts.
  - New `_on_progress(run_id, event)`: ignore when `current_run` is None or `run_id` differs; `progress_view.apply(event)`; once `model.has_rows`, call `hide_busy_bar()` and `set_status(model.status_text(run.kind))`.
  - `_on_stage` stops changing the status once `model.has_rows` is true; stop-request status texts still apply.
  - `_on_finished` calls `progress_view.finish()` and keeps the list; status goes back to Ready as today.

- [ ] **Step 1: Write the failing tests** (driving `window.bridge.progress.emit(run_id, event)` after `start_run` with the fake worker, like the existing `_on_stage` tests):
  - `test_progress_events_build_page_groups_and_status` — page + done events → one group, `status()` is `"Page 1 of 3 · 1 of 2 downloaded"` (range mode), the indeterminate bar is hidden.
  - `test_stale_run_progress_is_ignored` — emit with `run_id - 1` → no groups.
  - `test_active_row_shows_percent_bar` — active + percent 68 → `row.bar.isVisible()` and `percent_label.text() == "68%"`.
  - `test_clicking_header_collapses_group`.
  - `test_new_run_clears_list_and_finished_run_keeps_it`.
  - `test_long_titles_and_many_pages_keep_minimum_size` — record `window.minimumSize()`, emit 30 page events with 200-character titles, assert the minimum size is unchanged.
  - Keep `test_ac31_download_controls_fit_at_minimum_size` passing; add `progress_view` to its always-visible set if that set is the mechanism.
- [ ] **Step 2: Run** `python -m pytest tests/test_app_ui.py -q` — Expected: new tests FAIL.
- [ ] **Step 3: Implement** with qfluentwidgets widgets (`ScrollArea` or `SmoothScrollArea`, `ProgressBar`, `CaptionLabel`/`BodyLabel`, Fluent icons for row states: queued, active, done, failed, stopped). Title elision uses `fontMetrics().elidedText` on resize, the way `display_checkpoint` already does.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: all PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: per-page video progress list on the Download page"`

---

### Task 6: Compact sign-in row

**Files:**
- Modify: `ui/logic.py` (~57-95)
- Modify: `ui/download_page.py` (`_build_widgets` ~174-192, `_build_layout` ~308-320, `refresh_sign_in` ~460, `set_sign_in_note` ~480)
- Modify: `app.py` (`_on_use_sign_in_toggled` ~441, `_on_signin_result` ~453)
- Test: `tests/test_app_ui.py` (~991-1060), `tests/test_ui_logic.py`

**Interfaces / exact copy:**
- Remove `SIGN_IN_HINT_TEXT`, `sign_in_row_text`, `sign_in_retained_text`, and the `sign_in_hint` label.
- `SIGN_IN_CHECK_TEXT = "Use saved sign-in"`
- `sign_in_check_tooltip(origin: str) -> str`: `"Reuse the app's saved sign-in for {origin or 'this site'}. The app cannot verify you are signed in, and some sites expire sessions: if the site still asks, sign in again."`
- `SIGN_IN_LINK_TEXT = "Sign in…"`; `SIGN_IN_LINK_TOOLTIP = "Opens the app's own browser window (never your everyday browser). Close it when done."`
- `sign_in_window_open_text(origin)` → `"Sign-in window open for {origin} — close it when done."`
- `sign_in_saved_text(origin)` → `"Sign-in window closed for {origin}. Tick Use saved sign-in to reuse it."`
- `SIGN_IN_FAILED_TEXT = "The sign-in window did not finish. See Activity for the reason."` (used by `_on_signin_result`)
- Unticking the checkbox clears the note (`set_sign_in_note("")`).
- `sign_in_button` becomes a qfluentwidgets `HyperlinkButton` (keep objectName `signInButton`, attribute name, signal and tab order). The row sits under the URL in a form row with an empty label: checkbox left, link right. `sign_in_note` is hidden when empty.

- [ ] **Step 1: Update and add the failing tests**
  - Update `test_signin_controls_exist_on_download_page`: `sign_in_button.text() == "Sign in…"`, checkbox text `"Use saved sign-in"` for any URL, tooltip contains the origin and `"cannot verify"`.
  - `test_no_sign_in_hint_paragraph` — no child `CaptionLabel` on the page contains `"never your everyday Chrome"`.
  - `test_sign_in_note_hidden_when_empty_and_cleared_on_untick`.
  - `test_saved_note_makes_no_success_claim` — `sign_in_saved_text("https://a.example")` contains `"window closed"` and not `"signed in"`.
  - Keep `test_ac30_download_page_has_one_text_push_button` passing (a `HyperlinkButton` is a `QPushButton`; objectName unchanged).
- [ ] **Step 2: Run** `python -m pytest tests/test_app_ui.py tests/test_ui_logic.py -q` — Expected: updated/new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: all PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: compact sign-in row without the explanation paragraph"`

---

### Task 7: Render check and final verification

**Files:**
- Modify: `scripts/render_ui.py`

- [ ] **Step 1:** Add a render state `progress` that starts a fake range run and emits sample events through `window.bridge.progress`: page 1 (12 videos, all done → collapsed), page 2 (12 videos, one failed), page 3 (7 videos, 3 done, one active at 68%, a long title). Use example-only titles (no real site names).
- [ ] **Step 2:** Run `python scripts/render_ui.py --scale 1.0 --out build/ui-render` and `--scale 1.5`; open the PNGs (light and dark) and check: the sign-in row is one line, no hint paragraph, the list is readable at minimum size, long titles elide, and nothing is clipped.
- [ ] **Step 3:** Run `python -m pytest -q` — Expected: `0 failed`, passed count above the 512 baseline.
- [ ] **Step 4: Commit** — `git commit -m "chore: render state for the progress list"`
