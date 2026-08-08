# Marker Checkpoint Persistence Design

## Summary

Persist one marker checkpoint per category URL so the desktop app can remember
the newest video from a completed marker-range run. When the user returns days
or months later, selecting that category automatically fills the existing
"Stop at title" field with the saved full card label.

The checkpoint advances only after the marker is found and every queued video
downloads successfully. A partial or cancelled run keeps the previous
checkpoint, ensuring failed videos remain inside the next retry range.

## Goals

- Save the page-one, position-one card label after a fully successful
  "Download up to title" run.
- Store the complete visible label, including author, such as
  `[Author] Video Title`.
- Persist checkpoints in `config.json`, independently for each category URL.
- Restore the saved label automatically when the category URL is selected or
  entered again, including after an app restart.
- Keep the stop-title entry editable for first-time use and manual overrides.
- Preserve the prior checkpoint whenever the run is incomplete or persistence
  fails.

## Non-goals

- Checkpoint history, rollback, or a list-management screen.
- A global checkpoint shared by unrelated category URLs.
- Advancing checkpoints from "Start Download All" or the standalone CLI.
- Saving the marker typed by the user as the next checkpoint.
- Changing marker matching, pagination, download ordering, or the exclusive
  marker boundary.

## Persistence Model

`DEFAULT_CONFIG` gains an empty mapping:

```json
{
  "marker_checkpoints": {
    "https://example.com/video-category/example/": "[Author] Video Title"
  }
}
```

Each key is a normalized category URL and each value is exactly one non-empty
full card label. Existing configuration files remain compatible because the
current deep merge supplies the missing empty mapping.

### Category URL normalization

The checkpoint helpers normalize a URL consistently before lookup or storage:

1. Trim surrounding whitespace.
2. Add `https://` when no HTTP scheme is present, matching the GUI behavior.
3. Lowercase the scheme and network location while preserving path and query
   case.
4. Remove a trailing `/page/N` listing-page suffix.
5. Normalize the category path to one trailing slash.
6. Preserve the query string and discard the fragment.

This prevents trailing-slash and page-number variations from creating
duplicate checkpoints without combining genuinely different filtered URLs.

`config.py` owns three pure helpers:

```python
def normalize_marker_checkpoint_url(url: str) -> str: ...
def get_marker_checkpoint(config: dict, url: str) -> str: ...
def set_marker_checkpoint(config: dict, url: str, label: str) -> str: ...
```

Blank or malformed inputs return an empty lookup result and are not stored.
`set_marker_checkpoint` mutates the supplied configuration using a copied
mapping and returns the normalized key.

## Download Result Contract

`MarkerScanResult` gains a `first_card` field. During page-one extraction,
`MarkerRangeDownloader.scan()` captures `cards[0]` before checking the marker.
This DOM-first card is the existing listing order's top-left/newest video and
is the only valid checkpoint candidate.

`MarkerRangeDownloader.run()` adds the candidate's full label to its summary as
`checkpoint_candidate`. It reports the candidate but never writes preferences;
the GUI remains responsible for configuration persistence.

A pure success predicate treats a run as checkpoint-safe only when all of the
following are true:

```python
summary["matched"] is True
summary["reason"] == "matched"
summary["failed"] == 0
summary["skipped"] == 0
summary["completed"] == summary["total"]
bool(summary["checkpoint_candidate"])
```

The equality permits a zero-new-video run: if the saved marker is already the
first card, zero queued and zero completed is still a complete run and safely
retains that top card as the checkpoint.

## GUI Behavior

The existing marker-range entry remains editable. A read-only status line below
the marker controls displays either:

```text
Saved checkpoint: [Author] Video Title
```

or:

```text
Saved checkpoint: none for this URL
```

The URL combobox loads the URL-specific checkpoint on
`<<ComboboxSelected>>` and when URL entry loses focus. If no checkpoint exists,
the marker entry is cleared so a checkpoint from another category cannot be
used accidentally. The URL field should be completed before a first-time
manual marker is entered.

After a checkpoint-safe run, the app writes a copied configuration containing
the new value. Only after `save_config()` succeeds does it replace the active
in-memory configuration and schedule the marker entry and status line to show
the new label.

Removing a URL from URL history does not delete its checkpoint. The checkpoint
remains durable and will load if the category URL is entered again.

## Data Flow

1. The user chooses or enters a category URL.
2. The GUI normalizes it, reads `marker_checkpoints`, and auto-fills the marker
   entry when a value exists.
3. The user may accept or edit the marker and starts the existing marker-range
   action.
4. Scanning captures the first page's first card as `checkpoint_candidate`,
   finds the requested marker, and builds the exclusive download range.
5. Downloads run using the existing sequential yt-dlp path.
6. The GUI evaluates the completed summary.
7. Complete success persists the candidate and refreshes the two GUI strings;
   any other result leaves the previous checkpoint untouched.

## Failure Handling

- Marker not found, empty page, render failure, or page-cap exhaustion: do not
  save.
- User cancellation or stop request: skipped items prevent saving.
- Any per-video download or URL-resolution failure: failed items prevent
  saving.
- Candidate missing: do not save even if other counters appear complete.
- `config.json` write failure: keep the old in-memory checkpoint and displayed
  value, log a clear "downloads succeeded but checkpoint could not be saved"
  message, and leave downloaded files untouched.
- Unknown or invalid checkpoint data in an older/manual config: treat it as no
  saved checkpoint rather than failing the GUI.

## Components and Files

- `config.py`: default mapping, normalization, lookup, and mutation helpers.
- `marker_range.py`: first-card capture, candidate summary field, and pure
  complete-success predicate.
- `app.py`: checkpoint status line, URL event bindings, auto-fill behavior, and
  successful persistence.
- `tests/test_marker_checkpoints.py`: URL/config helper and GUI decision tests.
- `tests/test_marker_range.py`: scan/result contract and success-gate tests.
- `README.md`: short explanation of automatic per-category checkpoints.

No new dependency or background service is required.

## Testing Strategy

Tests use the current pytest and mocking patterns and do not access live sites.

- Normalization covers missing schemes, host casing, trailing slashes,
  `/page/N/`, query preservation, fragments, and blank input.
- Get/set helpers cover independent URLs, full Unicode labels, malformed stored
  mappings, and backward-compatible missing keys.
- Scan tests prove the candidate is always page one position one, including
  when the marker appears on a later page or is itself the first card.
- Success-predicate tests cover full success, zero-new-video success, failed,
  skipped/cancelled, unmatched, count mismatch, and missing candidate results.
- GUI-facing tests exercise checkpoint loading and persistence through small
  methods with mocked variables and `save_config`, avoiding a real Tk display.
- A save-error test proves the old in-memory value and visible label remain.
- The full existing suite guards URL history, marker exclusion, downloading,
  packaging, and profile behavior against regression.

## Acceptance Criteria

- A fully successful marker-range run stores the current top-left card's full
  `[Author] Title` label under the normalized category URL in `config.json`.
- Restarting the app and choosing the same category restores that label into
  "Stop at title" and shows it as the saved checkpoint.
- Two category URLs retain independent checkpoints.
- Failed, skipped, cancelled, unmatched, or partially completed runs do not
  replace the previous checkpoint.
- A configuration write error is visible in the log and does not falsely update
  the GUI.
- Existing configuration files load without migration work.
- All automated tests pass.
