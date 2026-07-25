---
phase: testing
title: Testing Strategy
description: Define testing approach, test cases, and quality assurance
---

# Testing Strategy

> Feature: **release-packaging**. Convention (from existing suite): `pytest`,
> `asyncio_mode = auto`, `unittest.mock`, **pure-logic + mocked-I/O only — no
> live network, no Tkinter, no real browser**. New tests live in `tests/`.
> Run: `./venv/Scripts/python.exe -m pytest`.

## Test Coverage Goals

- **Unit:** 100% of new **pure/testable** functions in `bootstrap.py` and
  `version.py`. Network/subprocess fetch code is exercised via **mocks** (assert
  it's *called correctly*), not by real downloads.
- **Part A** is validated by a **scrub assertion test** + the existing suite
  staying green (no behavior change).
- **Parts C/D** (build + CI) are validated by the **`--selftest` gate** and a
  **manual clean-VM checklist**, not by unit tests (they produce binaries/CI
  artifacts, not importable logic).
- Full end-to-end download from a real site is **manual** (a downloader hitting
  live sites in CI is out of scope by design — see design D-D1).

## Unit Tests

### `bootstrap.py` — path resolution (pure)  ✅ (tests/test_bootstrap.py)
- [x] `is_frozen()` returns False under pytest; True when `sys.frozen` set.
- [x] `app_data_dir()` resolves under `%LOCALAPPDATA%`; `VideoAutoDownloader`.
- [x] `browsers_dir()` / `tools_dir()` are subpaths of `app_data_dir()`.

### `bootstrap.py` — environment ordering (the linchpin)  ✅
- [x] `set_browser_env()` sets `PLAYWRIGHT_BROWSERS_PATH` to `browsers_dir()`.
- [x] `set_browser_env()` is idempotent.

### `bootstrap.py` — detection (pure, tmp_path fixtures)  ✅
- [x] `chromium_present()` True for a valid non-empty `chrome.exe`.
- [x] `chromium_present()` False when missing.
- [x] `chromium_present()` False for empty/partial binary (validate not exist).
- [x] `ffmpeg_path()` returns the `imageio_ffmpeg.get_ffmpeg_exe()` value.

### `bootstrap.py` — orchestration & fetch (mocked)  ✅
- [x] `ensure_runtime()` installs Chromium only when absent; skips when present.
- [x] `ensure_runtime()` never attempts an ffmpeg download (asserted no
  `install_ffmpeg` attr).
- [x] `install_chromium()` failure raises `BootstrapError` naming Chromium +
  remediation.
- [x] `update_ytdlp()` failure is swallowed — `ensure_runtime` still succeeds.
- [x] `ensure_runtime()` propagates `BootstrapError` (hard stop).

### `version.py`  ✅
- [x] `__version__` exists, is a semver-shaped string (`test_version_is_semver_
  shaped`).
- [ ] (Part D) tag↔version equality is checked in CI — deferred to M-D workflow.

### `downloader.py` (changed)  ✅
- [x] `_build_opts()` sets `ffmpeg_location` to `bootstrap.ffmpeg_path()` when it
  exists; omits it when the path doesn't exist. (no regression to opts)

### Part A — scrub / hygiene  ✅ (done — `tests/test_release_hygiene.py`)
- [x] A test asserts the shipped `DEFAULT_CONFIG` has empty `url_history`, no
  personal path in `download_dir`, and no real-domain key in `site_profiles`.
  (Adjusted from "empty download_dir": neutral `C:\Downloads\Videos` kept; test
  asserts it's not a personal `Users\`/`/home/` path.)
- [x] A repo-scoped `os.walk` scan asserts the scrubbed site name does **not**
  appear in tracked, shippable files (the guard file excludes itself).

## Integration Tests
- [x] **Import-order guard (D-B3)** — implemented as a **static AST check** on
  `app.py` source (`test_set_browser_env_called_before_playwright_imports` +
  `test_bootstrap_import_precedes_env_call`): asserts `bootstrap.set_browser_env()`
  precedes the first Playwright-touching import (`browser`/`orchestrator`/
  `marker_range`). Chosen over a runtime import test because `app` imports
  Playwright at module load; the AST check is cleaner and **proven to bite**
  (verified it fails when the order is reversed). ✅
- [x] `ensure_runtime()` mocked end-to-end: missing Chromium → install called →
  env set → ok; progress fallback on update failure. ✅

## End-to-End Tests (`--selftest`, CI gate)
- [x] `app.py --selftest` exits 0 when imports + bootstrap paths + ffmpeg resolve;
  prints `SELFTEST OK`. Verified from source: exit=0. (no network, no site)
- [x] `app.py --version` prints the version (`unknown` until `version.py` exists
  in Milestone C) and exits without launching the GUI or provisioning.
- [ ] `app.py --selftest` exits nonzero if a required package is missing —
  covered by design (selftest catches ImportError → returns 1); to be exercised
  against the **frozen** build in CI (Part D), where a mis-collected package is
  the real failure mode. (deferred to M-D)

## Test Data / Fixtures
- `monkeypatch` for `sys.frozen`, `os.environ`, `imageio_ffmpeg`, the Playwright
  driver locator, and `yt_dlp` update entrypoint.
- `tmp_path` fake browser dirs for `chromium_present()` (valid / missing /
  empty-file variants).
- No seed DB, no network, no Tk.

## Manual Testing (clean-VM checklist — Parts B+C+D)
Build validated on the dev machine (frozen `--selftest` exit 0, no browsers
bundled, `--version` 0.1.0). The clean-VM items below remain to be run on a
machine without Python/Playwright/ffmpeg before tagging a release:
- [ ] On a clean Windows machine: unzip the release (~187 MB), run the exe →
  first-run downloads Chromium with visible progress → GUI opens.
- [ ] Second launch performs **no** re-download.
- [ ] A real download completes (Chromium fallback path + bundled ffmpeg merge).
- [ ] Offline first run → clear `BootstrapError` message, no traceback.
- [ ] Right-click exe → Properties shows correct version + product name.
- [ ] SmartScreen "More info → Run anyway" path works per release notes.

**Build smoke (automated, done):**
- [x] `pyinstaller VideoAutoDownloader.spec` → exit 0.
- [x] Frozen `VideoAutoDownloader.exe --selftest` → `SELFTEST OK`, exit 0.
- [x] No `chrome.exe`/`headless_shell.exe` in the bundle (browsers excluded).

## Test Reporting & Coverage
- Command: `./venv/Scripts/python.exe -m pytest --cov=bootstrap --cov=version
  --cov-report=term-missing`.
- **Latest result (Phase 8): 115 passed.** Coverage: `version.py` **100%**,
  `bootstrap.py` **87%**.
- Remaining `bootstrap.py` misses (acceptable): the `update_ytdlp` body
  (169-182 — deferred no-op stub, don't test dead code) and two defensive
  branches (`chromium_present` OSError/glob edge, 93/104-105). All meaningful
  logic (paths, env, detection, orchestration, install success+failure,
  selftest, driver normalization) is covered.
- Manual clean-VM checklist signed off before tagging a release.

## Performance
- Non-goal for unit tests. Manual note: first-run Chromium download dominates;
  subsequent launches add only cheap detection (a few filesystem checks).
