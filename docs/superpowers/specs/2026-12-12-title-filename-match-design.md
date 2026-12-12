# "Exact title" checkbox for Up-to-title downloads — short design

## Why

The Up-to-title run stops at the first card whose `[Author] Title` label
contains the typed text (case- and whitespace-insensitive substring,
`marker_range.label_matches`). Normally the saved checkpoint fills the field
with the exact label, so this works.

When the checkpoint is lost (removed, or after a re-download) the owner
recovers by copying the name of the last downloaded file. That name is built
by `safe_filename`: `[Author] Title` becomes `Author - Title.mp4`, and
`\ / : * ? " < > |` are deleted. The exact match never finds it.

## Approaches

- **Checkbox on the Download page, ticked each launch (picked).** Sits under
  the title field where the text is pasted; can't stay off unnoticed.
- Segmented "Exact title / Filename" switch — same behavior, more visual
  weight; the owner preferred a single checkbox.
- Settings option remembered between launches — out of sight, easy to forget
  it is off.

## Design

- Download page, title panel: a `CheckBox` "Exact title" under the title
  field, ticked on startup. Not persisted.
- Ticked: matching is unchanged.
- Unticked ("filename" matching): both the query and each card label are
  reduced to a loose key before the substring test:
  1. strip a trailing `.mp4` (query only; case-insensitive),
  2. Unicode NFKC (full-width `【】（）：` → standard forms),
  3. lowercase,
  4. every character that is not a letter or digit becomes a space,
  5. collapse whitespace, trim.
  An empty key never matches.
  Example: `[Crimson Rhythm] Smile: Part 2?` and
  `Crimson Rhythm - Smile Part 2.mp4` both become `crimson rhythm smile part 2`.
- Plumbing: `MarkerRangeDownloader.scan/run(..., exact=True)`,
  `Worker.start_marker(..., exact=True)`; the summary carries `exact_match`.
- Unticked: the hint under the field reads "Matching as a file name:
  brackets, punctuation and ".mp4" are ignored." (my call).
- Ticked and the title was not found: the result line adds
  "Copied from a file name? Untick Exact title." (my call).

## Non-goals

Scan depth, what is downloaded, and how the checkpoint is saved do not change.
No automatic checkpoint recovery from the download folder.

## Tests

- Filename-style query (`Author - Title.mp4`, removed `:?"`) matches its card
  only when not exact.
- Full-width brackets/colon match standard ones when not exact.
- Exact mode behaves as before (existing tests).
- UI: checkbox ticked by default; unticking changes the hint; its state reaches
  `start_marker`; not-found hint appears only in exact mode.
