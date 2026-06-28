---
phase: implementation
title: Implementation Guide
description: Implementation notes for persistent URL history
feature: url-history
date: 2026-06-28
---

# Implementation Guide — URL History

## Development Setup
**How do we get started?**

- No new dependencies. Python 3 + Tkinter (stdlib). Persistence via existing
  `config.json` through `config.py`.
- Run tests: `python -m unittest tests.test_url_history`
- Compile check: `python -m py_compile app.py config.py`

## Code Structure
**How is the code organized?**

- `config.py` — persistence + pure history logic.
- `app.py` — Tkinter UI; wires the combobox/remove button to the helpers.
- `tests/test_url_history.py` — unit tests for the helpers.

## Implementation Notes
**Key technical details to remember:**

### Core Features
- **Persistent storage**: new `url_history` key (JSON array of URL strings) in
  `config.json`, defaulted in `config.py:DEFAULT_CONFIG` and migrated into existing
  files via the existing `_deep_merge` in `load_config`.
- **add_url_to_history(config, url, max_items=URL_HISTORY_MAX)** (`config.py`):
  strips input; ignores blanks; removes any existing occurrence then `insert(0, url)`
  (dedup + newest-first); `del history[max_items:]` caps at 10. Tolerates
  missing/non-list value. Mutates in place and returns the list.
- **remove_url_from_history(config, url)** (`config.py`): list-comprehension filter;
  tolerant of missing/non-list value.
- **UI** (`app.py`): URL `ttk.Entry` replaced by editable `ttk.Combobox`
  (`self._url_combo`) bound to `self._url_var`, `values` seeded from history. A
  compact `✕` button (`width=3`) calls `_remove_current_url`. `_refresh_url_history`
  re-syncs `self._url_combo["values"]` after any change.
- **Capture point**: `_start_download` calls `add_url_to_history(self.config, url)`
  + `_refresh_url_history()` after URL normalization and immediately before the
  existing `save_config(self.config)` — so the normalized URL is what gets stored.

### Patterns & Best Practices
- **Caller-persists**: helpers are pure (no disk I/O); UI calls `save_config`.
  Keeps logic unit-testable and off the Tk event flow's storage concerns.
- Logic/UI separation mirrors the existing module split.

## Integration Points
**How do pieces connect?**

- `app.py` imports `add_url_to_history`, `remove_url_from_history` from `config`.
- Reads `config["url_history"]` at UI build time; writes through the helpers +
  `save_config`.

## Error Handling
**How do we handle failures?**

- Helpers default a missing/corrupt `url_history` to `[]` — no exceptions reach
  the UI thread.
- Blank/whitespace URLs are silently ignored by `add_url_to_history`.
- `_remove_current_url` no-ops on an empty field.

## Performance Considerations
**How do we keep it fast?**

- List capped at 10 strings; all ops are trivial O(n). No measurable cost; no
  caching needed.

## Security Notes
**What security measures are in place?**

- URLs stored in plaintext locally in `config.json`, consistent with existing
  stored paths. Single-user desktop tool — no auth/encryption in scope.
- The URL is normalized (scheme prepended) before storage; no validation beyond
  the existing Start-time checks.
