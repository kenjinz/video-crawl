---
phase: implementation
title: Implementation Guide
description: Technical implementation notes, patterns, and code guidelines
---

# Implementation Guide

> Feature: **release-packaging**. Implemented incrementally by milestone. This
> doc records what actually shipped per milestone (files, decisions, deviations).

## Phase 7 — Check Implementation (design alignment review)

Reviewed all shipped files against the design/requirements docs. **Overall:
strong alignment** — every design decision (D-B1…D-D5, D-C1…D-C4) is reflected in
code, and the requirements coverage table has no gaps. One real bug fixed during
the check; two low-severity follow-ups recorded.

**Fixed during check:**
- **`app.py` splash re-entrancy (bug).** `_run_bootstrap_with_splash` scheduled
  `work()` via `splash.after(50, work)` *and* called `work()` directly — during
  the blocking download, `progress()`'s `splash.update()` pumped the loop and
  could fire the scheduled `work()` re-entrantly, re-running `ensure_runtime()`.
  Idempotency masked it, but it was a genuine defect. Now runs provisioning
  exactly once on the UI thread; no `after()` scheduling. Re-verified: compile,
  `--selftest` OK, 105 tests pass.

**Follow-ups (low severity, not blocking):**
- ~~No automated test for the D-B3 import-order linchpin.~~ **CLOSED in Phase 8**
  — added a static AST guard on `app.py` (`test_set_browser_env_called_before_
  playwright_imports`) that asserts the ordering and is proven to fail when
  reversed. Plus `test_bootstrap_import_precedes_env_call`.
- **`update_ytdlp()` is a structural no-op** (documented in M-B) — real update
  wiring deferred. Non-fatal by design; acceptable for v1 but should be
  finished or explicitly dropped before claiming "self-updating yt-dlp" as a
  user-facing feature.
- **`monitoring` feature doc left as template** — acceptable (a desktop tool has
  no runtime monitoring surface); deployment doc covers the release/rollback
  story instead.

## Phase 9 — Final Code Review (findings + resolutions)

Holistic pre-commit review + an **independent adversarial review** of
`bootstrap.py`/`app.py`/`downloader.py`. Findings and what was done:

**Fixed during review (important):**
- **Stale Chromium revision after a Playwright bump** (`bootstrap.py`).
  `chromium_present()` matched *any* `chromium-*` dir, so an old rev lingering
  after an upgrade would skip install and then fail at launch. **Fix:**
  `ensure_runtime()` now **always** calls `install_chromium()` (the driver's
  `install chromium` self-verifies and is a fast no-op when current);
  `chromium_present()` is used only for the progress message. Test updated
  (`test_ensure_runtime_always_calls_install_even_when_present`).
- **No download timeout** (`bootstrap.py:install_chromium`). A stalled download
  hung forever. **Fix:** `subprocess.run(..., timeout=900)` →
  `TimeoutExpired` mapped to `BootstrapError` (fail-closed, actionable).
- **Splash close → uncaught `TclError` crash** (`app.py`). Clicking the setup
  window's X destroyed the root; the later `splash.destroy()` then raised
  outside the `try`, crashing `main()`. **Fix:**
  `splash.protocol("WM_DELETE_WINDOW", lambda: None)` (unclosable during setup)
  + guarded `progress()`/`destroy()` with `winfo_exists()`/`try TclError`.

**Fixed during review (nice-to-have):**
- **Misleading frozen launch-failure message** (`app.py`) — replaced
  "run python -m playwright install chromium" (meaningless in a frozen build)
  with "restart to re-run setup (re-downloads Chromium automatically)".

**Accepted / documented (not fixed):**
- **`update_ytdlp()` triple-swallow** — deferred no-op; when real update wiring
  lands (M-C follow-up), tighten the nested `except`s so bugs aren't hidden.
- **`_driver_cmd()` uses a private Playwright API** — correct for current
  versions; `selftest()` (CI gate) catches a missing/renamed driver pre-release.
- **`downloader` bare `except`** — appropriate fallback (no bundled ffmpeg →
  yt-dlp PATH lookup); `os.path.exists` guard covers the missing-file case.

**Repo hygiene:**
- **CRLF churn** — repo already had CRLF committed (`core.autocrlf=true`, no
  `.gitattributes`). Added `.gitattributes` (LF for source/config, CRLF for
  `.ps1`/`.vbs`, binary for assets). Real content change is ~264 lines; the rest
  was EOL. **Planned commit sequence:** (1) one `chore: normalize line endings`
  commit, then (2) per-milestone feat commits on top for clean diffs.

Re-verified after fixes: `py_compile` OK, `--selftest` OK, **115 tests pass**.

---

## Milestone A — OSS / legal hygiene  ✅ (complete)

### Files changed / added
- **`LICENSE`** (new) — MIT, `Copyright (c) 2026 kenjinz`. (A1)
- **`README.md`** — new **"Legal / Responsible use"** section + TOC entry;
  disclaimer links to LICENSE. (A2)
- **`app.py`** — `_check_first_run()` now logs a one-line responsible-use
  reminder on startup pointing to the LICENSE. Unobtrusive; no new dialog. (A5)
- **18 tracked files** — scrubbed the two specific real-site name variants →
  placeholder **`example-site`** across source comments, test fixtures, and
  prior feature docs (whole-repo scope). (A4)
- **`tests/test_release_hygiene.py`** (new) — 5 tests: `DEFAULT_CONFIG` hygiene
  (A3) + a repo-scan guard that fails if the scrubbed name reappears (A4).

### Key decisions & deviations
- **A3 `DEFAULT_CONFIG` was already clean** — `url_history` empty, no personal
  paths, profiles keyed by `"default"` and the **path** key `/video-category/`
  (never a real domain). So A3 became an *audit + assertion test* rather than an
  edit. `download_dir` kept as the neutral `C:\Downloads\Videos` (not personal);
  the hygiene test asserts it contains no `Users\`/`/home/` path.
- **Scrub was behavior-safe by construction:** in source `.py` files the site
  name appeared **only in comments/docstrings**; profile matching uses the URL
  *path*, not the domain — so replacing the name changes no logic. The 81→86
  green suite is the regression guard.
- **Placeholder = `example-site.com`** (chosen); both historical spellings
  collapse to it.

### Gotcha handled (important)
A blind `sed` global replace renamed a **test function identifier**
(`test_..._known_<site>` → `..._known_example-site`), which is invalid Python
(hyphen in identifier) and broke collection. Fixed to `..._known_example_site`
(underscore). Lesson recorded: identifier occurrences need `_`, string/URL/
comment occurrences use the `example-site.com` hostname form. The hygiene
guard test also had to **exclude itself** (it contains the scrubbed pattern
literally in its regex).

### Verification evidence (fresh)
- `python -m py_compile app.py` → OK.
- `pytest -q` → **86 passed** (81 pre-existing + 5 new).
- repo scan for the scrubbed site name, excluding the guard file → **0**.

## Milestone B — First-run bootstrap  ✅ (complete, TDD)

### Files changed / added
- **`bootstrap.py`** (new) — path resolution, `set_browser_env`,
  `chromium_present`, `ffmpeg_path`, `install_chromium`, `update_ytdlp`,
  `ensure_runtime`, `selftest`, `BootstrapError`. No Playwright import at load.
- **`tests/test_bootstrap.py`** (new) — 18 tests (16 bootstrap + 2 downloader),
  written **before** the module (RED→GREEN).
- **`app.py`** — `import bootstrap; bootstrap.set_browser_env()` at **module
  top** (before browser/orchestrator/marker_range imports); `main()` handles
  `--version`/`--selftest` and runs `_run_bootstrap_with_splash()` (Tk progress +
  `BootstrapError` messagebox) before building the GUI.
- **`downloader.py`** — `_build_opts()` sets guarded `ffmpeg_location =
  bootstrap.ffmpeg_path()`.
- **`requirements.txt`** — added `imageio-ffmpeg>=0.5.1`.

### Key decisions & deviations (discovered during implementation)
- **`compute_driver_executable()` returns a tuple** `(node.exe, cli.js)` in this
  Playwright version, not a single path. `_driver_cmd()` normalizes both shapes;
  the install command is `node cli.js install chromium`.
- **Env must be set at `app.py` module top, not inside `main()`** — `app.py`
  imports `browser`/`orchestrator`/`marker_range` at module level, which
  transitively import Playwright. Setting env in `main()` would be too late.
  Honors design intent D-B3 at the correct location.
- **Windowed-app splash:** since the release build is `console=False`, first-run
  Chromium download shows a minimal Tk progress window (`_run_bootstrap_with_
  splash`) rather than console output.
- **`update_ytdlp` kept minimal/no-op-safe** this milestone — yt-dlp's
  in-process updater API varies by version and only matters for the frozen
  build; real wiring is finalized in M-C. It is structurally non-fatal now.
- **`selftest()`** verifies ffmpeg path + Playwright driver locate + `import
  yt_dlp`/`crawl4ai`, prints `SELFTEST OK`, exits 0 — no network. This is the
  Part-D CI gate.

### Interaction with Milestone A's hygiene guard (caught a real leak)
Documenting the scrub in these very docs reintroduced the literal site name,
which the A4 repo-scan guard **correctly failed on**. Reworded the docs to
describe the scrub without spelling the names. The guard doing its job across
milestones is the intended behavior.

### Verification evidence (fresh)
- `py_compile app.py bootstrap.py downloader.py` → OK.
- `app.py --selftest` → `SELFTEST OK`, exit 0 (no network).
- `app.py --version` → prints version (`unknown` pre-M-C).
- `pytest -q` → **104 passed** (86 from M-A + 18 new).

## Milestone C — PyInstaller packaging  ✅ (complete, build verified)

### Files added
- **`version.py`** — `__version__ = "0.1.0"` (single source of truth). Shown in
  app title bar + `--version`.
- **`make_version_info.py`** — generates `file_version_info.txt` (Windows
  VERSIONINFO resource) from `version.__version__`. `file_version_info.txt` is
  git-ignored (generated at build time).
- **`VideoAutoDownloader.spec`** — one-folder build; `collect_all` for
  yt_dlp/crawl4ai/playwright/imageio_ffmpeg; `console=False`; `icon=app.ico`;
  version resource; `upx=False` (UPX trips AV on unsigned builds).
- **`build.ps1`** — gen version resource → PyInstaller → `--selftest` gate →
  zip + sha256.
- `.gitignore` — added `file_version_info.txt`, `build_out*.log`, `*.zip`.

### Build outcome (verified on this machine)
- `pyinstaller VideoAutoDownloader.spec` → exit 0.
- **Frozen** `VideoAutoDownloader.exe --selftest` → `SELFTEST OK`, exit 0 —
  proves `collect_all` captured yt_dlp / crawl4ai / Playwright driver correctly
  (the "works from source, breaks frozen" trap is avoided). `--version` → 0.1.0.
- **No Chromium bundled** (confirmed: no `chrome.exe`/`headless_shell.exe`) —
  correctly fetched on first run by bootstrap.

### Size — important deviation from the design estimate
- Design estimated ~40–80 MB; **actual extracted folder is ~446 MB**, and the
  **user-facing download (zip) is ~187 MB**. The original estimate was wrong.
- **Root causes (all required, not bloat):** two Node driver runtimes —
  `playwright/driver/node.exe` (~89 MB, we call Playwright directly) and
  `patchright/driver/node.exe` (~89 MB, crawl4ai imports patchright at load) —
  plus the bundled `imageio_ffmpeg` ffmpeg binary (~84 MB, per decision D-B1).
- **Trim applied (safe):** excluded crawl4ai's optional ML deps that our code
  path never imports — `scipy`, `tokenizers`, `hf_xet`, `torch`, `transformers`,
  `sentence_transformers`, `sklearn`, `matplotlib`, `pandas`. Saved ~86 MB
  (532 → 446 MB). Verified `--selftest` still passes after excludes.
- **Could NOT exclude** `numpy`, `tiktoken`, `patchright`, `PIL` — importing
  crawl4ai loads them transitively (verified); excluding them breaks `--selftest`.
- **Reframe:** the slim-model win is real but is about **excluding the ~150 MB
  Chromium** (still fetched at runtime), not a tiny bundle. 187 MB compressed is
  reasonable for a browser-automation tool; a naive fat bundle would be ~600 MB+.
- **Further reduction requires dropping crawl4ai** (design-level change,
  declined this iteration) — recorded as a future optimization.

## Milestone D — CI release  ✅ (authored + locally validated; live dry-run pending push)

### Files added
- **`.github/workflows/release.yml`** — `windows-latest`; triggers on `v*.*.*`
  tags + `workflow_dispatch`. Steps: checkout → setup-python 3.13 → install deps
  (+pyinstaller) → **assert tag == version.py** → gen version resource → build →
  **`--selftest` gate** → zip + sha256 → (dry-run) upload artifact / (tag)
  publish Release via `softprops/action-gh-release@v2` with the notes template.
  `permissions: contents: write`, default `GITHUB_TOKEN` only.
- **`.github/RELEASE_NOTES_TEMPLATE.md`** — SmartScreen bypass, one-time
  first-run download note, checksum-verify instructions.
- **`README.md`** — "Download & run (release build)" (end-user) + "Building &
  Releasing" (maintainer) sections + TOC entry; corrected the stale
  "personal use / not for distribution" License line to MIT.

### Key decisions & deviations
- **Dry-run uploads an artifact instead of publishing.** `workflow_dispatch`
  (non-tag) runs build+selftest+zip and uploads the zip as a workflow artifact;
  the publish step is gated on `startsWith(github.ref, 'refs/tags/')`. Lets us
  prove green before trusting a real tag (design D-D2).
- **Tag↔version assertion** (D-D4/D-C3) fails the job on mismatch — verified the
  logic locally (`v0.1.0` passes, `v9.9.9` rejected).
- **`--selftest` is the same gate** used locally in `build.ps1` (design D-D1) —
  no live-site download in CI.

### Validation evidence
- `release.yml` parses; 10 steps; triggers `push`(tags `v*.*.*`) +
  `workflow_dispatch`; `permissions: contents: write` — inspected via PyYAML.
- Version-assert logic simulated locally: match passes, mismatch throws.
- **NOT yet run live:** GitHub Actions cannot execute from a local worktree. The
  `workflow_dispatch` dry-run (D3) must be triggered after the branch is pushed
  to GitHub. This is the one remaining external validation step for the feature.

## Error Handling (feature-wide, planned in B/C/D)
- Bootstrap fail-closed on Chromium via `BootstrapError` (Part B).
- yt-dlp self-update best-effort/non-fatal (Part B).
- CI: broken build / failed `--selftest` ⇒ no Release (Part D).

## Security Notes
- No secrets introduced. Public repo; CI uses default `GITHUB_TOKEN` only (D).
- Privacy: scrubbed all specific site identifiers from shippable files (A);
  user-identifying artifacts remain git-ignored (`config.json`, `docs/sites/*`,
  `memory/memory.db`).
