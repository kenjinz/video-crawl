---
phase: requirements
title: Requirements & Problem Understanding
description: Persistent URL history for the Target Page input
feature: url-history
date: 2026-06-28
---

# Requirements & Problem Understanding — URL History

## Problem Statement
**What problem are we solving?**

- The Video Auto-Downloader's "Target Page" URL field (`app.py`, plain `ttk.Entry`)
  starts empty every launch. URLs are not persisted anywhere — `config.json`
  holds download dir, pagination, and site profiles, but no URL history.
- The user works with only a handful of recurring URLs and currently has to
  retype (or paste) one every session.
- **Who is affected:** the single desktop user of this app.
- **Current workaround:** manual retyping / pasting from elsewhere each run.

## Goals & Objectives
**What do we want to achieve?**

Primary goals:
- Persist URLs across sessions so previously-used URLs can be reselected without
  retyping.
- Let the input accept **either** a freshly typed URL **or** a previously saved one
  from the same control.
- Present this in a **compact** UI (senior UI/UX request) that fits the existing
  single-row "Target Page" section.

Secondary goals:
- Let the user remove saved URLs they no longer want.
- Keep the most relevant URLs surfaced (most-recent-first, de-duplicated, capped).

Non-goals (out of scope):
- No per-URL metadata (labels, tags, notes, last-used timestamps shown in UI).
- No import/export of the URL list.
- No cloud/sync persistence — local `config.json` only.
- No reordering UI beyond the automatic most-recent-first ordering.

## User Stories & Use Cases
**How will users interact with the solution?**

- As a user, I want to pick a URL I used before from a dropdown, so that I don't
  retype it every session.
- As a user, I want to type a brand-new URL into the same field, so that the
  control isn't restrictive.
- As a user, when I click **Start Download All**, I want the URL I used to be
  remembered automatically, so that it's there next time without extra steps.
- As a user, I want my saved URLs to survive closing and reopening the app, so
  that my short working set is always available.
- As a user, I want to remove a saved URL I no longer need, so that the list
  stays clean and short.

Key workflows:
1. **Reuse:** open app → click dropdown → select URL → Start.
2. **New URL:** open app → type URL → Start → URL is auto-saved to history.
3. **Remove:** select a saved URL → click remove control → it disappears from
   the list and from persisted storage.

Edge cases to consider:
- Empty/whitespace-only URL → not saved (existing "No URL" guard already blocks Start).
- URL normalization: Start already prepends `https://` when the scheme is missing
  (`app.py:193-195`). The **normalized** URL is what gets saved, so the dropdown
  shows usable values and dedup works correctly.
- Duplicate URL re-used → moves to the top of the list rather than creating a
  second entry (dedup, newest-first).
- History at cap (10) → adding a new distinct URL drops the oldest.
- Removing the currently-shown URL → field is cleared (or left as free text);
  the app does not crash and nothing is auto-reselected incorrectly.
- Corrupt/missing `url_history` key in `config.json` → treated as empty list, no error.
- Pre-existing `config.json` without the key → migrates cleanly to an empty list
  via the existing deep-merge in `load_config`.

## Success Criteria
**How will we know when we're done?**

- The Target Page field is an editable control that both accepts typed input and
  offers previously-used URLs.
- After using a URL and restarting the app, that URL appears in the dropdown.
- The list is de-duplicated, most-recent-first, and capped at 10 entries.
- A user can remove a selected saved URL; the removal persists across restart.
- History logic (add/remove/cap/dedup/order) is implemented as pure, unit-tested
  functions independent of Tkinter.
- `python -m py_compile app.py config.py` passes; history unit tests pass.
- No regression to existing Start/Stop/pagination/settings behavior.

Acceptance criteria (testable):
- AC1: Adding a URL puts it at index 0 of history.
- AC2: Re-adding an existing URL moves it to index 0 without duplication.
- AC3: Adding an 11th distinct URL keeps length at 10 and drops the oldest.
- AC4: Removing a URL deletes exactly that entry and persists.
- AC5: Blank/whitespace URLs are never stored.
- AC6: Saved URLs are loaded into the dropdown on app launch.

## Constraints & Assumptions
**What limitations do we need to work within?**

Technical constraints:
- Python 3 + Tkinter/ttk desktop app; persistence via existing `config.json`
  (`config.py` `load_config`/`save_config`, with deep-merge of defaults).
- Single-user, single-process desktop context; no concurrency concerns.
- Must reuse the existing config save path; do not introduce a new storage file.

Assumptions:
- Cap of 10 recent URLs is sufficient ("only interact with several urls").
- Auto-save on Start is the desired capture point (no separate save button).
- Most-recent-first ordering is the most useful default.

## Questions & Open Items
**What do we still need to clarify?**

- RESOLVED — Widget: editable `ttk.Combobox` (type or pick in one control).
- RESOLVED — Save behavior: auto-save on Start, keep ~10, dedup, newest-first.
- RESOLVED — Management: provide a small remove control for the selected URL.
- RESOLVED — Storage: persist in existing `config.json` under `url_history`.
- None outstanding.
