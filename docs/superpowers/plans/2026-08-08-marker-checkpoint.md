# Marker Checkpoint Persistence Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Persist and restore one safe marker-range checkpoint per category URL, advancing it only after every queued download succeeds.

**Architecture:** `config.py` owns normalized per-URL storage, `marker_range.py` reports the page-one first card and exposes a pure complete-run predicate, and `app.py` loads and saves checkpoints around the existing marker flow. Tk state changes only after `config.json` is written successfully.

**Tech Stack:** Python 3, Tkinter, asyncio/threading, pytest, pytest-asyncio, unittest.mock

## Global Constraints

- Work only on `feature/marker-checkpoint` in the isolated worktree.
- Store the full visible `[Author] Title` label, with one value per URL.
- Advance only when matched, `failed == skipped == 0`, `completed == total`, and a candidate exists.
- Zero queued videos may be successful; failed, cancelled, skipped, or unmatched runs retain the old value.
- Do not change Download All or CLI persistence, add history UI, add dependencies, or call live sites in tests.

---

### Task 1: Per-URL Configuration Helpers

**Files:**
- Modify: `config.py`
- Create: `tests/test_marker_checkpoints.py`

**Interfaces:**
- Produces: `normalize_marker_checkpoint_url(url: str) -> str`
- Produces: `get_marker_checkpoint(config: dict, url: str) -> str`
- Produces: `set_marker_checkpoint(config: dict, url: str, label: str) -> str`

- [ ] **Step 1: Write failing normalization and storage tests**

```python
import pytest

from config import (
    DEFAULT_CONFIG,
    get_marker_checkpoint,
    normalize_marker_checkpoint_url,
    set_marker_checkpoint,
)


@pytest.mark.parametrize(("raw", "expected"), [
    (" Example.COM/video-category/AMV ",
     "https://example.com/video-category/AMV/"),
    ("HTTP://Example.COM/video-category/AMV/page/12/#old",
     "http://example.com/video-category/AMV/"),
    ("https://Example.COM/video-category/AMV?sort=New#top",
     "https://example.com/video-category/AMV/?sort=New"),
    ("", ""),
    ("https://", ""),
])
def test_normalize_marker_checkpoint_url(raw, expected):
    assert normalize_marker_checkpoint_url(raw) == expected


def test_checkpoints_are_independent_and_store_full_labels():
    config = {"marker_checkpoints": {}}
    set_marker_checkpoint(config, "https://example.com/video-category/a",
                          "[Author A] Alpha")
    set_marker_checkpoint(config, "https://example.com/video-category/b/",
                          "[Author B] Bravo")
    assert get_marker_checkpoint(config, "example.com/video-category/a/") == "[Author A] Alpha"
    assert get_marker_checkpoint(config, "https://EXAMPLE.com/video-category/b") == "[Author B] Bravo"


def test_missing_or_malformed_mapping_is_safe():
    assert DEFAULT_CONFIG["marker_checkpoints"] == {}
    assert get_marker_checkpoint({}, "https://example.com/category") == ""
    assert get_marker_checkpoint({"marker_checkpoints": []},
                                 "https://example.com/category") == ""
```

- [ ] **Step 2: Verify the tests fail**

Run: `python -m pytest tests/test_marker_checkpoints.py -q`

Expected: import errors for the missing helpers.

- [ ] **Step 3: Implement the minimal helpers**

Add `marker_checkpoints: {}` to `DEFAULT_CONFIG`, import `re` and `urlsplit`/`urlunsplit`, then implement:

```python
def normalize_marker_checkpoint_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    path = re.sub(r"/page/\d+/?$", "", parsed.path, flags=re.IGNORECASE)
    path = path.rstrip("/") + "/"
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(),
                       path, parsed.query, ""))


def get_marker_checkpoint(config: dict, url: str) -> str:
    key = normalize_marker_checkpoint_url(url)
    values = config.get("marker_checkpoints")
    if not key or not isinstance(values, dict):
        return ""
    value = values.get(key, "")
    return value if isinstance(value, str) else ""


def set_marker_checkpoint(config: dict, url: str, label: str) -> str:
    key = normalize_marker_checkpoint_url(url)
    clean = (label or "").strip()
    if not key or not clean:
        return ""
    current = config.get("marker_checkpoints")
    values = dict(current) if isinstance(current, dict) else {}
    values[key] = clean
    config["marker_checkpoints"] = values
    return key
```

- [ ] **Step 4: Run targeted regression tests**

Run: `python -m pytest tests/test_marker_checkpoints.py tests/test_url_history.py -q`

Expected: all pass.

- [ ] **Step 5: Commit Task 1**

```bash
git add config.py tests/test_marker_checkpoints.py
git commit -m "feat(config): persist per-url marker checkpoints"
```

### Task 2: Candidate Capture and Complete-Run Gate

**Files:**
- Modify: `marker_range.py`
- Modify: `tests/test_marker_range.py`

**Interfaces:**
- Produces: `MarkerScanResult.first_card`
- Produces: summary key `checkpoint_candidate: str`
- Produces: `marker_run_is_complete(summary: dict) -> bool`

- [ ] **Step 1: Write failing candidate and gate tests**

```python
from marker_range import marker_run_is_complete


async def test_scan_captures_page_one_first_card():
    render = _pages(
        [("a", "[A] Alpha"), ("b", "[B] Bravo")],
        [("c", "[C] Charlie")],
    )
    with mock.patch("marker_range.render_page", render):
        result = await _downloader().scan(_LISTING, "charlie", max_pages=2)
    assert result.first_card.label == "[A] Alpha"


@pytest.mark.parametrize(("overrides", "expected"), [
    ({}, True),
    ({"total": 0, "completed": 0}, True),
    ({"failed": 1}, False),
    ({"skipped": 1}, False),
    ({"matched": False}, False),
    ({"completed": 1, "total": 2}, False),
    ({"checkpoint_candidate": ""}, False),
])
def test_marker_run_complete_gate(overrides, expected):
    summary = {
        "matched": True, "reason": "matched", "failed": 0, "skipped": 0,
        "completed": 2, "total": 2,
        "checkpoint_candidate": "[A] Alpha",
    }
    summary.update(overrides)
    assert marker_run_is_complete(summary) is expected
```

- [ ] **Step 2: Verify the tests fail**

Run: `python -m pytest tests/test_marker_range.py -q`

Expected: missing field/function failures.

- [ ] **Step 3: Implement first-card propagation**

Add `first_card: Optional["object"] = None` as the final `MarkerScanResult` field. In `scan()`, initialize `first_card = None`, assign `cards[0]` after the first successful non-empty page extraction, and pass `first_card=first_card` through every later result. In `run()`, add this key to matched and unmatched summaries:

```python
checkpoint_candidate = scan.first_card.label if scan.first_card else ""
summary["checkpoint_candidate"] = checkpoint_candidate
```

Add the pure predicate:

```python
def marker_run_is_complete(summary: dict) -> bool:
    return (
        summary.get("matched") is True
        and summary.get("reason") == "matched"
        and summary.get("failed") == 0
        and summary.get("skipped") == 0
        and summary.get("completed") == summary.get("total")
        and bool(summary.get("checkpoint_candidate"))
    )
```

- [ ] **Step 4: Run marker tests**

Run: `python -m pytest tests/test_marker_range.py -q`

Expected: all pass.

- [ ] **Step 5: Commit Task 2**

```bash
git add marker_range.py tests/test_marker_range.py
git commit -m "feat(marker-range): report safe checkpoint candidates"
```

### Task 3: GUI Auto-Fill and Safe Persistence

**Files:**
- Modify: `app.py`
- Modify: `tests/test_marker_checkpoints.py`

**Interfaces:**
- Consumes: Task 1 helpers, `marker_run_is_complete()`, `root.after()`, and `save_config()`.
- Produces: `App._load_marker_checkpoint(event=None)`, `App._display_marker_checkpoint(label: str)`, and `App._persist_marker_checkpoint(url: str, summary: dict) -> bool`.

- [ ] **Step 1: Write failing headless App tests**

```python
from unittest import mock

from app import App


class FakeVar:
    def __init__(self, value=""):
        self.value = value
    def get(self):
        return self.value
    def set(self, value):
        self.value = value


class ImmediateRoot:
    def after(self, _delay, callback):
        callback()


def make_app(config, url="https://example.com/video-category/a/"):
    app = App.__new__(App)
    app.config = config
    app.root = ImmediateRoot()
    app._url_var = FakeVar(url)
    app._marker_title_var = FakeVar("stale")
    app._saved_checkpoint_var = FakeVar()
    app._log_message = mock.Mock()
    return app


def test_load_checkpoint_fills_entry_and_status():
    app = make_app({"marker_checkpoints": {
        "https://example.com/video-category/a/": "[A] Alpha"}})
    app._load_marker_checkpoint()
    assert app._marker_title_var.get() == "[A] Alpha"
    assert app._saved_checkpoint_var.get() == "Saved checkpoint: [A] Alpha"


def test_unknown_url_clears_cross_category_title():
    app = make_app({"marker_checkpoints": {}})
    app._load_marker_checkpoint()
    assert app._marker_title_var.get() == ""
    assert app._saved_checkpoint_var.get() == "Saved checkpoint: none for this URL"


def test_save_error_preserves_old_checkpoint(monkeypatch):
    app = make_app({"marker_checkpoints": {
        "https://example.com/video-category/a/": "[Old] Marker"}})
    app._display_marker_checkpoint("[Old] Marker")
    monkeypatch.setattr("app.save_config",
                        mock.Mock(side_effect=OSError("disk full")))
    summary = {
        "matched": True, "reason": "matched", "failed": 0, "skipped": 0,
        "completed": 1, "total": 1, "checkpoint_candidate": "[New] Marker",
    }
    assert not app._persist_marker_checkpoint(app._url_var.get(), summary)
    assert get_marker_checkpoint(app.config, app._url_var.get()) == "[Old] Marker"
    assert app._marker_title_var.get() == "[Old] Marker"
```

Also test that a complete result calls `save_config`, updates the copied config, entry, and status; and that a failed result never calls `save_config`.

- [ ] **Step 2: Verify the App tests fail**

Run: `python -m pytest tests/test_marker_checkpoints.py -q`

Expected: missing App method failures.

- [ ] **Step 3: Implement UI and persistence methods**

Bind `<<ComboboxSelected>>` and `<FocusOut>` on `_url_combo` to `_load_marker_checkpoint`. Create `_saved_checkpoint_var` and a gray, left-aligned status label below the marker frame. Implement:

```python
def _display_marker_checkpoint(self, label: str):
    self._marker_title_var.set(label)
    self._saved_checkpoint_var.set(
        f"Saved checkpoint: {label}" if label
        else "Saved checkpoint: none for this URL")


def _load_marker_checkpoint(self, _event=None):
    self._display_marker_checkpoint(
        get_marker_checkpoint(self.config, self._url_var.get()))


def _persist_marker_checkpoint(self, url: str, summary: dict) -> bool:
    if not marker_run_is_complete(summary):
        return False
    candidate = summary["checkpoint_candidate"]
    updated = dict(self.config)
    if not set_marker_checkpoint(updated, url, candidate):
        return False
    try:
        save_config(updated)
    except (OSError, TypeError, ValueError) as exc:
        self._log_message(
            f"Downloads succeeded, but checkpoint could not be saved: {exc}")
        return False
    self.config = updated
    self.root.after(0, lambda: self._display_marker_checkpoint(candidate))
    self._log_message(f"Saved checkpoint: {candidate}")
    return True
```

Call `_persist_marker_checkpoint(url, summary)` after `run()` returns. Clearing URL history clears the visible entry/status but does not delete its stored checkpoint.

- [ ] **Step 4: Run focused integration tests**

Run: `python -m pytest tests/test_marker_checkpoints.py tests/test_url_history.py tests/test_marker_range.py -q`

Expected: all pass.

- [ ] **Step 5: Commit Task 3**

```bash
git add app.py tests/test_marker_checkpoints.py
git commit -m "feat(gui): auto-fill successful marker checkpoints"
```

### Task 4: Documentation and Final Verification

**Files:**
- Modify: `README.md`

**Interfaces:**
- Produces: user-facing explanation of durable, per-category, success-only checkpoints.

- [ ] **Step 1: Document remembered checkpoints**

Add near the existing marker-range notes:

```markdown
### Remembered marker checkpoints

After a **Download up to title** run finishes with every queued video
successfully downloaded, the app saves the current top-left video's full
`[Author] Title` label for that category URL. Selecting the same URL later
automatically fills **Stop at title**, including after restarting the app.

Checkpoints are stored per category in the local `config.json`. Failed,
cancelled, skipped, or unmatched runs keep the previous checkpoint so the
next run retries the same range.
```

- [ ] **Step 2: Run all verification commands**

Run: `python -m pytest -q`

Expected: all tests pass.

Run: `python app.py --version`

Expected: success and the current version on stdout.

Run: `python -m compileall -q app.py config.py marker_range.py tests`

Expected: success with no output.

Run: `git diff master...HEAD --check`

Expected: no whitespace errors.

- [ ] **Step 3: Commit Task 4**

```bash
git add README.md
git commit -m "docs: explain remembered marker checkpoints"
```

- [ ] **Step 4: Re-run final evidence after the last commit**

Run: `python -m pytest -q`

Run: `git diff master...HEAD --check`

Run: `git status --short --branch`

Expected: the full suite passes, the diff check is empty, and the feature worktree is clean.
