---
phase: design
title: System Design & Architecture
description: Design for persistent URL history (editable combobox + remove control)
feature: url-history
date: 2026-06-28
---

# System Design & Architecture — URL History

## Architecture Overview
**What is the high-level system structure?**

Two layers, matching the app's existing separation (`config.py` = persistence/logic,
`app.py` = Tkinter UI):

```mermaid
graph TD
  UI[app.py Combobox + Remove btn] -->|reads on launch| Load[config.py load_config]
  UI -->|on Start: add_url_to_history| Logic[config.py history helpers]
  UI -->|on Remove: remove_url_from_history| Logic
  Logic -->|mutates list| Cfg[config dict url_history]
  UI -->|save_config| Disk[(config.json)]
  Load --> Cfg
```

- **UI layer (`app.py`)**: replaces the `ttk.Entry` with an editable `ttk.Combobox`
  bound to `self._url_var`; adds a small remove (`✕`) button. Reads history into the
  combobox `values` at build time; refreshes `values` after add/remove.
- **Logic layer (`config.py`)**: pure functions for add/remove that enforce dedup,
  newest-first ordering, and the cap. No Tkinter imports — unit-testable.
- **Storage**: existing `config.json` via `save_config`; new key `url_history`.

## Data Models
**What data do we need to manage?**

- New config key:
  ```json
  "url_history": ["https://most-recent.com/...", "https://older.com/...", "..."]
  ```
- A plain JSON array of normalized URL strings.
- Invariants enforced by the logic layer:
  - **Order:** index 0 = most recently used.
  - **Uniqueness:** no duplicate strings.
  - **Cap:** length ≤ `URL_HISTORY_MAX` (10).
- Added to `DEFAULT_CONFIG` as `"url_history": []`, so existing `config.json`
  files gain it automatically through the `_deep_merge` in `load_config`.

## API Design
**How do components communicate?**

Internal interfaces in `config.py`:

```python
URL_HISTORY_MAX = 10

def add_url_to_history(config: dict, url: str, max_items: int = URL_HISTORY_MAX) -> list:
    """Insert url at front, dedup, cap. Returns the updated list.
    Blank/whitespace urls are ignored (list returned unchanged).
    Mutates config['url_history'] in place and returns it."""

def remove_url_from_history(config: dict, url: str) -> list:
    """Remove url if present. Returns the updated list. Mutates in place."""
```

- Comparison is exact-string on the **normalized** URL (post-`https://` prefixing),
  matching what `_start_download` already produces before download.
- Both helpers tolerate a missing/non-list `url_history` (treat as `[]`).
- Persistence is the **caller's** responsibility: `app.py` calls `save_config(self.config)`
  after invoking a helper (Start already calls `save_config`; remove adds its own call).

UI wiring in `app.py`:
- `self._url_combo = ttk.Combobox(url_frame, textvariable=self._url_var, ...)`
  with `values=self.config.get("url_history", [])`.
- New `self._refresh_url_history()` helper sets `self._url_combo["values"]`.
- In `_start_download` (after URL normalization, before/after `save_config`):
  `add_url_to_history(self.config, url)` then `self._refresh_url_history()`.
- New `self._remove_current_url()`: reads `self._url_var`, calls
  `remove_url_from_history`, `save_config`, `_refresh_url_history`, clears field.

## Component Breakdown
**What are the major building blocks?**

- **`config.py`** (logic + storage):
  - `URL_HISTORY_MAX` constant.
  - `"url_history": []` in `DEFAULT_CONFIG`.
  - `add_url_to_history()`, `remove_url_from_history()`.
- **`app.py`** (UI):
  - URL `ttk.Combobox` (editable) replacing the `ttk.Entry` at lines 51–54.
  - Small `✕` remove button placed in the same `url_frame` row (compact).
  - `_refresh_url_history()` and `_remove_current_url()` methods.
  - One added call in `_start_download` to record the used URL.
- **`config.json`**: gains `"url_history": []` (auto-migrated).
- **Tests** (`tests/test_url_history.py` or similar): cover the pure helpers.

### Compact UI layout (single row, fits existing "Target Page" frame)
```
Target Page
┌────────────────────────────────────────────────────────┐
│ URL: [ https://site.com/videos                    ▼ ] [✕]│
└────────────────────────────────────────────────────────┘
```
- Combobox expands to fill width (`fill=X, expand=True`), preserving current look.
- `▼` opens the saved-URL dropdown; typing remains free-form.
- `✕` (width ~2-3) removes the URL currently in the field from history.

## Design Decisions
**Why did we choose this approach?**

- **Editable Combobox over Entry+button/listbox**: single widget does both jobs
  (type new / pick old) with zero added vertical space — best fit for "compact"
  and the existing one-row section. (User-selected.)
- **Logic in `config.py`, not `app.py`**: keeps dedup/cap/order pure and unit-testable,
  off the UI thread, and consistent with the app's existing module split.
- **Reuse `config.json`**: no new storage file, no new load/save path; the existing
  deep-merge handles migration for free.
- **Auto-save on Start**: capture point with zero extra clicks (user-selected),
  and Start already persists config + normalizes the URL, so it's the natural hook.
- **Save the normalized URL**: ensures dropdown entries are directly usable and
  dedup is consistent (avoids `site.com` vs `https://site.com` duplicates).
- **Caller-persists pattern**: helpers stay pure (easy to test); only the UI knows
  about disk timing.

Alternatives considered:
- Separate listbox panel — rejected: more vertical space, less compact.
- New dedicated history file — rejected: redundant with config persistence.
- Storing timestamps/labels — rejected: out of scope (non-goal).

## Non-Functional Requirements
**How should the system perform?**

- **Performance:** list ≤ 10 strings; all operations O(n) trivial — no measurable cost.
- **Reliability:** helpers tolerate missing/corrupt `url_history` (default to `[]`);
  no exceptions surface to the UI thread.
- **Compatibility:** existing `config.json` upgrades transparently; no breaking change
  to other keys or to Start/Stop/pagination/settings flows.
- **Maintainability:** logic isolated and unit-tested; UI change limited to the
  Target Page row plus two small methods.
- **Security/Privacy:** URLs stored locally in plaintext in `config.json` (same as
  existing download paths) — acceptable for a single-user desktop tool.
