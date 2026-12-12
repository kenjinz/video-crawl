# "Exact title" checkbox Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an Up-to-title run match a pasted download filename when the "Exact title" checkbox is unticked.

**Architecture:** A loose-key matcher in `marker_range.py`, selected by an `exact` flag threaded from a Download-page checkbox through `app.start_run` → `Worker.start_marker` → `MarkerRangeDownloader.run/scan`. The run summary carries `exact_match` so the result text can add a hint.

**Tech Stack:** Python 3, PySide6 + qfluentwidgets, pytest + pytest-qt.

**Spec:** `docs/superpowers/specs/2026-12-12-title-filename-match-design.md`

## Global Constraints

- Checkbox text: `Exact title`; ticked on startup; never persisted to config.
- Unticked hint copy: `Matching as a file name: brackets, punctuation and ".mp4" are ignored.`
- Exact-mode not-found suffix: ` Copied from a file name? Untick Exact title.`
- Exact mode (default everywhere, `exact=True`) must behave exactly as today.
- Run checks offscreen (no visible windows); `QT_QPA_PLATFORM=offscreen` is set by `tests/conftest.py`.

## Review Focus

- Query that is only punctuation (e.g. `[]`, `.mp4`) in loose mode → loose key empty → must not match (otherwise the very first card matches and nothing downloads). Test in Task 1.
- Query with `.MP4` upper-case extension → stripped. Test in Task 1.
- Non-Latin titles (Japanese/Vietnamese letters) must survive the loose key (letters are kept, not stripped). Test in Task 1.
- A saved checkpoint label in the field with the box unticked still matches its card. Test in Task 1.
- Stopped/matched runs never show the filename hint. Test in Task 3.

---

### Task 1: Loose matcher and `exact` flag in the scanner

**Files:**
- Modify: `marker_range.py` (helpers near `label_matches`; `scan`, `run`, `download`)
- Test: `tests/test_marker_range.py`

**Interfaces:**
- Produces: `loose_key(text: str) -> str`; `label_matches(card_label: str, query: str, exact: bool = True) -> bool`; `MarkerRangeDownloader.scan(category_url, query, max_pages=None, exact=True)`; `MarkerRangeDownloader.run(category_url, query, max_pages=None, exact=True) -> dict` whose summary includes `"exact_match": bool`.

- [ ] **Step 1: Write failing tests**

```python
def test_loose_key_reduces_label_and_filename_to_same_key():
    assert loose_key("[Crimson Rhythm] Smile: Part 2?") == "crimson rhythm smile part 2"
    assert loose_key("Crimson Rhythm - Smile Part 2.mp4") == "crimson rhythm smile part 2"

def test_loose_key_strips_uppercase_extension_and_fullwidth():
    assert loose_key("【Crimson】Smile（Part 2）.MP4") == "crimson smile part 2"

def test_loose_key_keeps_non_latin_letters():
    assert loose_key("[作者] Tiêu đề 2") == "作者 tiêu đề 2"

def test_label_matches_filename_only_when_not_exact():
    label = '[Crimson Rhythm] Smile: Part 2?'
    name = "Crimson Rhythm - Smile Part 2.mp4"
    assert not label_matches(label, name)
    assert label_matches(label, name, exact=False)

def test_label_matches_loose_still_matches_checkpoint_label():
    label = "[Crimson Rhythm] Porcelain Smile"
    assert label_matches(label, label, exact=False)

def test_label_matches_loose_empty_key_never_matches():
    assert not label_matches("[A] B", "[] .mp4", exact=False)
```

Plus one async scan test, mirroring the existing `scan` tests' mocked `render_page`: a query in filename form (`"<Author> - <Title>.mp4"` built from a fixture card label) finds the card with `exact=False` and returns `"cap_reached"`/not matched with default `exact`.

- [ ] **Step 2: Run** `python -m pytest tests/test_marker_range.py -q` — Expected: new tests FAIL (`loose_key` undefined / unexpected kwarg).

- [ ] **Step 3: Implement.** `loose_key`: strip a trailing `.mp4` case-insensitively, `unicodedata.normalize("NFKC", ...)`, `casefold()`, replace `[^\w]|_` with space (keeps Unicode letters/digits), collapse whitespace, trim. `label_matches(..., exact=True)`: exact path unchanged; loose path returns False for an empty loose query key, else substring of `loose_key(card_label)`. Thread `exact` through `scan` → `label_matches`, and `run` → `scan`; `run` adds `summary["exact_match"] = exact` before returning.

- [ ] **Step 4: Run** `python -m pytest tests/test_marker_range.py -q` — Expected: all PASS.

- [ ] **Step 5: Commit** `git commit -m "Match up-to-title by filename when not exact"`

### Task 2: Thread `exact` through the worker

**Files:**
- Modify: `ui/worker_bridge.py` (`start_marker`, `_run_marker`, `_async_marker`)
- Test: `tests/test_worker_bridge.py`

**Interfaces:**
- Consumes: `MarkerRangeDownloader.run(..., exact=...)` (Task 1).
- Produces: `Worker.start_marker(run_id: int, url: str, title: str, config: dict, exact: bool = True) -> None`.

- [ ] **Step 1: Write failing test** `test_marker_run_passes_exact_flag`: with `MarkerRangeDownloader` patched as existing marker tests do, `start_marker(..., exact=False)` leads to `run(url, title, exact=False)`.
- [ ] **Step 2: Run** `python -m pytest tests/test_worker_bridge.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** — pass `exact` through the thread args to `marker_dl.run(url, title, exact=exact)`.
- [ ] **Step 4: Run** same command — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Pass the exact-title flag to the marker run"`

### Task 3: Checkbox, hint and not-found text

**Files:**
- Modify: `ui/download_page.py` (title panel widgets, layout, tab order), `app.py:start_run`, `ui/logic.py` (`marker_result_text`, new copy constants)
- Test: `tests/test_app_ui.py`, `tests/test_ui_logic.py`

**Interfaces:**
- Consumes: `Worker.start_marker(..., exact=...)` (Task 2); summary key `exact_match` (Task 1).
- Produces: `DownloadPage.exact_title_check` (qfluentwidgets `CheckBox`, objectName `exactTitleCheck`); `DownloadPage.exact_title() -> bool`; `logic.FILENAME_MATCH_HINT`, `logic.FILENAME_RETRY_HINT`.

- [ ] **Step 1: Write failing tests**
  - `test_exact_title_checked_by_default(window)`: `page.exact_title() is True`; hint text is the existing `"Newer videos only. The matching title is skipped."`.
  - `test_unticking_exact_title_changes_hint(window)`: uncheck → hint == `L.FILENAME_MATCH_HINT`; re-check → original hint.
  - `test_title_run_passes_exact_flag(window)`: uncheck, start run → `start_marker.assert_called_once_with(1, url, "Episode", window.config, exact=False)`. Update `test_ac10_valid_title_run` to expect `exact=True`.
  - `test_marker_result_text` parametrize additions: `{"matched": False, "reason": "cap_reached", "pages_scanned": 3, "exact_match": True}` → `"Title not found in 3 pages (search limit)." + L.FILENAME_RETRY_HINT`; same with `exact_match: False` → no suffix; `{"matched": False, "reason": "stopped", "exact_match": True, ...}` → no suffix; `render_failed` → no suffix.
- [ ] **Step 2: Run** `python -m pytest tests/test_app_ui.py tests/test_ui_logic.py -q` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.** Checkbox placed between `title_warning` and `checkpoint_label`, checked at construction, inserted in tab order after `title_edit`. Toggling swaps `_title_hint` text. `start_run` passes `exact=page.exact_title()` for title runs. `marker_result_text` appends `FILENAME_RETRY_HINT` only for the not-found reasons (`cap_reached`, `empty_page`, fallback) when `summary.get("exact_match") is True`.
- [ ] **Step 4: Run** full suite `python -m pytest -q` — Expected: all PASS.
- [ ] **Step 5: Commit** `git commit -m "Add the Exact title checkbox to the Download page"`
