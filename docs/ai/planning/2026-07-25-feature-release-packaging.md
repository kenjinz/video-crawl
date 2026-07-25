---
phase: planning
title: Project Planning & Task Breakdown
description: Break down work into actionable tasks and estimate timeline
---

# Project Planning & Task Breakdown

> Feature: **release-packaging**. Milestones = the four parts (A→B→C→D).
> Traceability: each task links to requirements/design/testing. Order respects
> dependencies (A independent; C needs B; D needs C).

## Milestones

- [x] **M-A — OSS/legal hygiene** (LICENSE, disclaimer, scrub) — independent ✅
- [x] **M-B — First-run bootstrap** (`bootstrap.py`, ffmpeg wiring, `--selftest`) ✅
- [x] **M-C — PyInstaller packaging** (`version.py`, spec, `build.ps1`) ✅
- [x] **M-D — CI release** (`release.yml`, notes, checksum) ✅ *(D3 live dry-run needs push)*

## Task Breakdown

### M-A — OSS / legal hygiene  (design: Part A)  ✅ all done
- [x] **A1** Add `LICENSE` (MIT, `Copyright (c) 2026 kenjinz`). ✅
- [x] **A2** Add README "Legal / Responsible use" disclaimer section + TOC. ✅
- [x] **A3** Audit `DEFAULT_CONFIG` — already clean (empty `url_history`,
  path-key profiles, no personal path); added hygiene assertion test. ✅
- [x] **A4** Whole-repo scrub of the specific site name → `example-site` across
  18 files; added self-excluding repo-scan guard test. **0** hits remain. ✅
- [x] **A5** In-app responsible-use log line in `_check_first_run()`. ✅
  - Evidence: `pytest -q` → 86 passed; `py_compile app.py` OK; scrub grep → 0.

### M-B — First-run bootstrap  (design: Part B)  ✅ all done
- [x] **B1** Added `imageio-ffmpeg>=0.5.1` to `requirements.txt` (installed 0.6.0).
- [x] **B2** `bootstrap.py` pure fns: `is_frozen`, `app_data_dir`,
  `browsers_dir`, `tools_dir`, `ffmpeg_path`. ✅
- [x] **B3** `set_browser_env()` + idempotency. ✅
- [x] **B4** `chromium_present()` validate-not-exist (valid/missing/partial). ✅
- [x] **B5** `install_chromium()` via driver subprocess + `BootstrapError`.
  **Deviation:** `compute_driver_executable()` returns a `(node, cli.js)` tuple
  in this Playwright — normalized in `_driver_cmd()`. ✅
- [x] **B6** `update_ytdlp()` best-effort/non-fatal. **Note:** kept intentionally
  minimal/no-op-safe; real in-process update wiring finalized against the frozen
  build in M-C (yt-dlp updater API varies by version). ✅
- [x] **B7** `ensure_runtime()` orchestration. ✅
- [x] **B8** `app.py`: `set_browser_env()` at **module top** (before
  browser/orchestrator imports, not just in `main()` — they import at module
  level) + first-run Tk splash + `BootstrapError` messagebox. ✅
- [x] **B9** `downloader.py` `_build_opts()` → guarded `ffmpeg_location`. ✅
- [x] **B10** `app.py --selftest` (+ `--version`); `selftest()` in bootstrap. ✅
  - Evidence: `--selftest` → `SELFTEST OK` exit 0; `pytest -q` → 104 passed.

### M-C — PyInstaller packaging  (design: Part C)  ✅ all done
- [x] **C1** `version.py` (`__version__=0.1.0`); shown in app title + `--version`.
  (test: semver-shaped) ✅
- [x] **C2** `VideoAutoDownloader.spec` (one-folder, `collect_all` ×4,
  `console=False`, `app.ico`, version resource, `upx=False`). ✅
- [x] **C3** `make_version_info.py` → `file_version_info.txt` (git-ignored). ✅
- [x] **C4** `build.ps1` (gen resource → build → `--selftest` gate → zip+sha256). ✅
- [x] **C5** Build green; **frozen `--selftest` exit 0**; **no browsers bundled**.
  **Deviation:** size ~446 MB folder / ~187 MB zip (est. was 40–80 MB — wrong).
  Trimmed crawl4ai ML extras (−86 MB, `--selftest` still green); floor is set by
  2× node.exe + bundled ffmpeg. Further cuts need dropping crawl4ai (deferred). ✅

### M-D — CI release  (design: Part D)
- [x] **D1** `.github/workflows/release.yml` — tag `v*.*.*` + `workflow_dispatch`,
  `windows-latest`, deps, tag==version assert, gen resource, build, `--selftest`
  gate, zip+sha256, tag-gated `action-gh-release`; dry-run uploads an artifact.
  YAML structure + version-assert logic validated locally. ✅
- [x] **D2** `.github/RELEASE_NOTES_TEMPLATE.md` (SmartScreen bypass, first-run
  note, checksum-verify). ✅
- [~] **D3** Dry-run via `workflow_dispatch` — **workflow is ready and locally
  validated, but the live run REQUIRES pushing the branch to GitHub** (cannot run
  Actions from a local worktree). Deferred to when the branch is pushed. ⏳
- [x] **D4** README: "Download & run (release build)" + "Building & Releasing"
  (maintainer) sections + TOC; fixed the stale "personal use / not for
  distribution" License line → MIT. ✅

## Dependencies
- M-A: none (do first / in parallel).
- M-B: `imageio-ffmpeg` (B1) before B2+. B8 depends on B2–B7. B9 depends on B2.
- M-C: depends on M-B (frozen app calls bootstrap; `--selftest` is the gate).
- M-D: depends on M-C (needs the spec/build); smoke = B10's `--selftest`.

## Risks & Mitigation
- **R1 PyInstaller misses lazy yt_dlp/crawl4ai pieces** → `collect_all` + the
  `--selftest` gate catches "works from source, broken frozen" before release.
- **R2 First-run Chromium fetch is the only download that can fail** → fail-closed
  `BootstrapError` with remediation; manual offline test in checklist.
- **R3 Env-var set too late** (Playwright reads it once at import) → B8 ordering
  test guards it explicitly.
- **R4 Unsigned SmartScreen friction** → documented bypass in release notes (D2).
- **R5 imageio-ffmpeg ships ffmpeg but not ffprobe** → acceptable for current
  merge formats (D-B1); revisit if a format needs ffprobe.
- **R6 AV false-positive on exe** → mitigated by one-folder-in-zip (D-C1).

## Test-scenario coverage (every testing scenario → task)
- Path/env/detection/orchestration unit tests → **B2–B7, B10**.
- `downloader` opts test → **B9**. Import-order integration → **B8**.
- `--selftest` e2e → **B10** (gate used by **C5, D1, D3**).
- `version` tests → **C1**. DEFAULT_CONFIG + scrub tests → **A3, A4**.
- Manual clean-VM checklist → **C5 (build)** + **D3/D4 (release)**.

## Sequencing note
Recommended order: **M-A** (fast, independent, shippable) → **M-B** (core logic,
fully unit-tested) → **M-C** (package + selftest) → **M-D** (automate). Each
milestone ends with `verify` evidence before advancing (per lifecycle rules).
