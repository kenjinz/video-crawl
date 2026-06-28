---
phase: planning
title: Project Planning & Task Breakdown
description: Task breakdown for persistent URL history
feature: url-history
date: 2026-06-28
---

# Project Planning & Task Breakdown — URL History

## Milestones
**What are the major checkpoints?**

- [x] M1: Logic layer — history helpers + config default, unit-tested.
- [x] M2: UI layer — editable combobox + remove control wired to helpers.
- [x] M3: Verification — compile, tests, manual smoke; docs reconciled.

## Task Breakdown
**What specific work needs to be done?**

### Phase 1: Foundation (logic + storage) — `config.py`
- [x] Task 1.1: Add `URL_HISTORY_MAX = 10` constant and `"url_history": []` to
      `DEFAULT_CONFIG`.
- [x] Task 1.2: Implement `add_url_to_history(config, url, max_items=URL_HISTORY_MAX)`
      — strip/ignore blanks, dedup, insert at front, cap. Mutates + returns list.
- [x] Task 1.3: Implement `remove_url_from_history(config, url)` — remove if present,
      tolerate missing/non-list. Mutates + returns list.

### Phase 2: Core Features (UI) — `app.py`
- [x] Task 2.1: Replace URL `ttk.Entry` (lines 51–54) with editable `ttk.Combobox`
      bound to `self._url_var`, `values` seeded from `config["url_history"]`.
- [x] Task 2.2: Add compact `✕` remove button in the same row.
- [x] Task 2.3: Add `_refresh_url_history()` to update combobox `values`.
- [x] Task 2.4: Add `_remove_current_url()` (remove + save_config + refresh + clear).
- [x] Task 2.5: In `_start_download`, after URL normalization + `save_config`, call
      `add_url_to_history(self.config, url)` and `_refresh_url_history()`.

### Phase 3: Integration & Polish
- [x] Task 3.1: Add unit tests for the two helpers (AC1–AC6).
- [x] Task 3.2: `python -m py_compile app.py config.py`; run tests.
- [x] Task 3.3: Reconcile docs (implementation/testing), final review.

## Dependencies
**What needs to happen in what order?**

- Phase 1 (logic) before Phase 2 (UI calls the helpers).
- Tests (3.1) depend on Phase 1 being complete.
- No external/service dependencies. Standard library + Tkinter only.

## Timeline & Estimates
**When will things be done?**

- Phase 1: ~15 min. Phase 2: ~20 min. Phase 3: ~15 min. Single session.

## Risks & Mitigation
**What could go wrong?**

- **Combobox styling/behavior differences vs Entry** → keep same pack options
  (`fill=X, expand=True`); editable state is default for ttk.Combobox.
- **Saving un-normalized URL causing dupes** → save the post-prefix URL (design).
- **Corrupt config key** → helpers default to `[]`; covered by a test.
- **Regression to Start flow** → minimal insertion point; verify Start still works.

## Resources Needed
**What do we need to succeed?**

- No new dependencies. Python stdlib `unittest` for tests (no test runner installed
  is assumed — will use `python -m unittest` / `py_compile`).
