---
phase: testing
title: Testing Strategy
description: Test plan and results for persistent URL history
feature: url-history
date: 2026-06-28
---

# Testing Strategy — URL History

## Test Coverage Goals
**What level of testing do we aim for?**

- Unit-test 100% of the new pure logic (`add_url_to_history`,
  `remove_url_from_history`) including edge cases.
- UI wiring (Tkinter) verified via `py_compile` + manual smoke; not unit-tested
  (Tk widgets require a display and are thin wrappers over the tested helpers).

## Test Cases
**What scenarios do we cover?**

Automated (`tests/test_url_history.py`, 13 tests):
- AC1 — add puts URL at front / newest-first (`test_add_puts_url_at_front`,
  `test_add_newest_first`).
- AC2 — re-adding existing URL moves to front, no duplicate
  (`test_readd_existing_moves_to_front_no_dupe`).
- AC3 — cap at 10 drops oldest (`test_cap_drops_oldest`).
- AC4 — remove deletes exact entry (`test_remove_deletes_exact_entry`).
- AC5 — blank/whitespace never stored (`test_blank_url_not_stored`).
- Robustness — whitespace stripped; missing key; non-list value; return-is-list;
  remove absent is no-op; remove tolerates missing/non-list key.

Manual / smoke:
- Config migration: `load_config()` adds `url_history: []` to existing
  `config.json` (verified — key present after load).
- AC6 — saved URLs load into the combobox dropdown on launch (combobox `values`
  seeded from `config["url_history"]`; logic path verified headlessly).

## Test Results
**Latest run evidence:**

- `python -m py_compile app.py config.py` → COMPILE_OK.
- `python -m unittest tests.test_url_history` → Ran 13 tests, OK.
- Migration check → `'url_history' in config.json` → True.

## Gaps & Follow-ups
**What is not covered?**

- No automated GUI/integration test driving the actual Tk combobox (would need a
  headless display harness); mitigated by keeping logic fully testable and UI thin.
