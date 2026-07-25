---
phase: requirements
title: Requirements & Problem Understanding
description: Clarify the problem space, gather requirements, and define success criteria
---

# Requirements & Problem Understanding

> Feature: **release-packaging**
> Branch: `feature-release-packaging`
> Goal: turn the working Python desktop tool into a downloadable Windows
> release that a user can grab from GitHub and run — no clone, no `pip install`,
> no `playwright install`, no manual `ffmpeg` setup.

## Confirmed decisions (from stakeholder Q&A)

These are settled inputs, not open questions:

- **Distribution model:** Open-source GitHub repo. End users download a build
  artifact from **GitHub Releases** and run it. No store, no commercial channel.
- **Legal stance:** Position as a **generic downloader; users responsible**.
  Strip specific site names from the shipped product; add a LICENSE + usage
  disclaimer.
- **Packaging model:** **Slim PyInstaller `.exe` + first-run setup.** The build
  is small (~30–60 MB); heavy dependencies (Playwright Chromium, crawl4ai's
  browser, ffmpeg) are fetched on first launch, not baked in.
- **Build pipeline:** **GitHub Actions.** Pushing a version tag builds the
  Windows `.exe` and attaches it to a GitHub Release automatically.
- **Product scope:** **GUI only** (`app.py`). CLI helper scripts
  (`site_analyzer.py`, `series_downloader.py`, `scrape_pages.py`) remain
  dev-only repo scripts and are **not** packaged.
- **Code signing:** **Ship unsigned + document the SmartScreen bypass** for v1.
  No certificate purchase.
- **yt-dlp freshness:** **Pin a known-good version in the build, self-update on
  launch** so downloads keep working between releases.

## Work breakdown (four independent parts)

This feature is split so each part can be planned, implemented, and verified on
its own. Parts are ordered by independence; **Part A has no dependency on the
packaging toolchain** and can land first.

| Part | Title | Depends on |
|---|---|---|
| **A** | OSS / legal hygiene | none |
| **B** | First-run dependency bootstrap | A (disclaimer copy reuse only) |
| **C** | PyInstaller packaging | B (bootstrap must exist to bundle) |
| **D** | CI release pipeline | C (needs a build to run) |

---

## Part A — OSS / legal hygiene

### Problem Statement

- The repo has **no LICENSE**, so "open source" is not yet true in any legal
  sense — without a license, default copyright means others may not legally
  reuse it.
- The working tree contains **specific site names** in config, docs, and history
  that must not ship in a public product positioned as a *generic* tool. The
  existing `.gitignore` already keeps `config.json`, `web-structure.md`, and
  `docs/sites/*` local — but code defaults, README examples, and built-in site
  profiles still reference real sites.
- There is no **usage disclaimer** telling users they are responsible for
  complying with the source sites' terms and copyright. The chosen legal stance
  ("generic tool, users responsible") requires this to be explicit.
- Affected: the maintainer publishing the repo (copyright/ToS exposure) and any
  user who downloads it (needs to know their responsibilities).

### Goals & Objectives

**Primary goals**
- Add a **LICENSE** file (recommended: **MIT** — permissive, standard for a
  small OSS tool; final choice is an open question below).
- Add a **usage disclaimer** (in `README.md` and surfaced once in-app or in the
  release notes) stating: the tool is a general-purpose downloader; the user is
  solely responsible for respecting site terms of service and copyright; no
  warranty.
- **Scrub specific site identifiers** from everything that ships: replace real
  site names/URLs in `config.py` defaults, README examples, and built-in
  `site_profiles` with neutral placeholders (the README already uses
  `some-page.com`/`newsite.com` in places — make this consistent everywhere).
- Ensure the **default shipped `config.json`** (generated from `DEFAULT_CONFIG`)
  contains no personal site names, no personal `download_dir`, and no
  `url_history`.

**Secondary goals**
- Add a short **"Legal / Responsible use"** section to the README.
- Confirm `.gitignore` continues to keep user-identifying artifacts local
  (already true for `config.json`, `web-structure.md`, `docs/sites/*`,
  `memory/memory.db`).

**Non-goals**
- Not removing the *capability* to download from any site — only removing
  hard-coded references to specific real sites from the shipped defaults.
- Not adding a click-through EULA or telemetry.
- No changes to download logic, discovery, or profiles' *behavior* — only the
  *names/example values* they carry.

### User Stories & Use Cases

- As the maintainer, I want a LICENSE so the repo is legally publishable as open
  source.
- As a downloader user, I want a clear disclaimer so I understand I'm
  responsible for how I use the tool.
- As a privacy-conscious maintainer, I want to be sure no personal site names or
  paths leak into the public build or default config.

### Success Criteria

- A `LICENSE` file exists at repo root with the chosen license text and correct
  copyright line.
- `README.md` contains a "Legal / Responsible use" section with the disclaimer.
- `grep` for the known specific site name(s) across **tracked, shippable** files
  (excluding already-git-ignored local files) returns **zero** hits.
- `DEFAULT_CONFIG` in `config.py` produces a `config.json` with empty/neutral
  `download_dir`, empty `url_history`, and placeholder-only `site_profiles`.
- Existing test suite still passes (scrubbing changes no behavior).

### Constraints & Assumptions

- Placeholder site profiles must remain **structurally valid** so the app still
  launches and the auto-profile fallback still works on arbitrary sites.
- Windows desktop, Python 3.13 — unchanged.
- Assumption: MIT is acceptable; if not, the license choice is trivial to swap
  before any code depends on it.

### Open Questions (Part A) — resolved

- **License choice:** **MIT** (resolved). Permissive, standard, includes the
  as-is/no-warranty clause that complements the "users responsible" stance.
- **Copyright holder string:** **`kenjinz`** (GitHub username, from the `origin`
  remote `github.com/kenjinz/idm-crawl`). LICENSE line: `Copyright (c) 2026
  kenjinz`.

---

## Part B — First-run dependency bootstrap

### Problem Statement

- The chosen **slim `.exe`** ships without the heavy runtime dependencies, so a
  freshly-downloaded build on a clean machine has **no browser and no ffmpeg**.
  Without a bootstrap step, the first download attempt fails with a raw
  Playwright/ffmpeg error (today `app.py:315` only prints "run `python -m
  playwright install chromium`" — meaningless to a non-dev end user).
- This is the **primary risk of the slim model**: more can go wrong on first run
  than with a fat bundle. Bootstrap must therefore be **explicit, observable,
  and fail loudly with actionable instructions** — never a silent hang.
- Affected: every first-time user of a release build, and any user whose browser
  cache/ffmpeg was removed.

**Key simplification (confirmed by code inspection):** both browser stacks use
**Playwright's Chromium** — `browser.py` calls
`self._playwright.chromium.launch_persistent_context()` (no `channel="chrome"`,
no `executable_path`), and crawl4ai's `AsyncWebCrawler` drives Playwright too.
So **one** Playwright Chromium install serves both, located via the
`PLAYWRIGHT_BROWSERS_PATH` env var. The first-run fetch list is therefore just:
**(1) Playwright Chromium, (2) ffmpeg.** yt-dlp is a bundled Python dependency
updated in-process, not a downloaded browser.

### Goals & Objectives

**Primary goals**
- On launch (before any download can be attempted), run a **preflight check**
  that detects whether each required runtime dependency is present:
  1. **Playwright Chromium** — under a writable per-user browsers dir pointed to
     by `PLAYWRIGHT_BROWSERS_PATH`.
  2. **ffmpeg** — an `ffmpeg` binary discoverable by yt-dlp (via a per-user tools
     dir on `PATH`/`ffmpeg_location`, or a system install).
- If a dependency is **missing**, fetch it with **visible progress in the GUI
  log** and a modal/blocking indication that setup is running, then continue.
- On **fetch failure** (offline, blocked, disk full): stop, show a clear message
  naming the missing dependency and a manual remediation link/step — **never**
  proceed to a download that will fail cryptically.
- **Frozen-runtime awareness:** when running as a PyInstaller build
  (`getattr(sys, "frozen", False)`), resolve all writable paths to a **per-user
  app data dir** (e.g. `%LOCALAPPDATA%\VideoAutoDownloader\`), not next to the
  `.exe` (which may be read-only / in Program Files). Set
  `PLAYWRIGHT_BROWSERS_PATH` and crawl4ai's browser location to that dir
  **before** Playwright/crawl4ai are imported/started.
- **yt-dlp self-update on launch** (pinned baseline in the build + best-effort
  update), per the confirmed decision. Must be non-fatal: if the update check
  fails (offline), fall back to the pinned version and log it.
- **Persist bootstrap state** so subsequent launches are fast: a downloaded
  Chromium/ffmpeg is detected as present and **not re-downloaded**.

**Secondary goals**
- A **"Setup / first run"** experience that a non-dev understands: what's being
  downloaded, rough size, and that it's one-time.
- Bootstrap logic is **importable and unit-testable** in isolation (pure
  path/detection functions separated from the network fetch), so Part B can be
  verified without a clean VM for every change.
- Works identically when run **from source** (dev) and **frozen** (release) —
  from source it defers to normal Playwright install locations if already set up.

**Non-goals**
- Not bundling Chromium/ffmpeg into the exe (that's the rejected fat-bundle
  model).
- Not building an auto-updater for the **app itself** (only yt-dlp self-updates;
  app updates come via new GitHub releases).
- Not supporting non-Windows platforms in this iteration (Windows-only release).
- No silent background downloads without user-visible progress.

### User Stories & Use Cases

- As a first-time user, I download the `.exe`, run it, and it tells me "Setting
  up (one-time): downloading browser…" with progress, then works — I never see a
  Python traceback or run a pip command.
- As a returning user, the app launches straight to the UI because setup already
  completed and its artifacts are cached.
- As an offline user, if setup can't download, I get a clear message ("Could not
  download the browser component — check your internet connection and restart")
  instead of a failed download later.
- As a user whose downloads suddenly break because a site changed, yt-dlp has
  quietly self-updated on launch so it keeps working.

**Primary workflow (first run, frozen build):**
1. Exe launches; bootstrap resolves the per-user data dir and sets
   `PLAYWRIGHT_BROWSERS_PATH` before importing Playwright/crawl4ai.
2. Preflight: Chromium missing → fetch via Playwright's own installer into that
   dir, streaming progress to the GUI log. ffmpeg missing → fetch into the
   per-user tools dir.
3. yt-dlp best-effort self-update.
4. UI becomes ready; downloads work.

**Edge cases:**
- Partial/corrupt prior download → detection must validate, not just check a path
  exists; re-fetch if invalid.
- Program Files (read-only) install location → all writes go to
  `%LOCALAPPDATA%`, never beside the exe.
- System already has ffmpeg on PATH → detect and skip that fetch.
- Antivirus/SmartScreen blocks the child download → surface as a clear failure.

### Success Criteria

- On a **clean Windows machine** (no Python, no Playwright, no ffmpeg), running
  the built exe results in a working download after a one-time setup, with
  progress shown and no traceback. (Verified in Part C/testing via a clean VM or
  a Windows CI runner smoke test.)
- Bootstrap **detection functions** are unit-tested: "present", "missing",
  "corrupt/partial" for both Chromium and ffmpeg, plus frozen-vs-source path
  resolution. No network needed for these tests (fetch is mocked).
- Second launch performs **no re-download** (idempotent; cache respected).
- Fetch failure produces a **specific, actionable** message per dependency and
  halts before the download flow — asserted by test.
- yt-dlp self-update is **non-fatal**: with the network stubbed to fail, the app
  still launches on the pinned version and logs the fallback.
- `PLAYWRIGHT_BROWSERS_PATH` (and crawl4ai's browser dir) are set **before**
  first import of Playwright/crawl4ai — asserted by test or import-order design.

### Constraints & Assumptions

**Technical constraints**
- Windows desktop, Python 3.13, Tkinter GUI. Frozen via PyInstaller (Part C).
- Must set browser-path env vars **before** `browser.py` / `analyzer/crawl.py`
  import or start Playwright — so bootstrap runs at the very top of `main()`,
  before `App()` constructs anything that touches Playwright.
- Reuse existing modules unchanged in behavior: `browser.py`,
  `analyzer/crawl.py`, `downloader.py`. Bootstrap is **additive** — a new module
  (e.g. `bootstrap.py`) called from `app.main()`.
- ffmpeg fetch source must be a stable, license-compatible Windows build
  (open question below).

**Assumptions**
- A single Playwright Chromium satisfies both `browser.py` and crawl4ai
  (confirmed by inspection — neither pins a system Chrome channel).
- The user has internet on first run (documented requirement of the slim model).
- Per-user `%LOCALAPPDATA%` is writable (standard on Windows).

### Open Questions (Part B) — to resolve in Design (Phase 3)

- **ffmpeg fetch source & method:** e.g. yt-dlp's own ffmpeg helper, a pinned
  gyan.dev/BtbN release zip, or `imageio-ffmpeg` as a Python dep. Trade-off:
  extra dependency vs. controlling the download. **Recommend** evaluating
  `imageio-ffmpeg` (pip-installable, ships a known ffmpeg) vs. a pinned zip.
- **Chromium fetch mechanism when frozen:** call Playwright's Python install API
  in-process vs. shelling to a bundled `playwright install`. Frozen builds can't
  easily shell to the module — likely use the in-process install API.
- **crawl4ai browser location:** confirm crawl4ai honors
  `PLAYWRIGHT_BROWSERS_PATH` (it uses Playwright underneath) vs. needing its own
  env var / `crawl4ai-setup` equivalent at runtime.
- **Setup UX surface:** GUI log only, vs. a dedicated modal progress dialog for
  first run. Recommend a simple blocking progress window for legibility.
- **Per-user dir name/layout:** `%LOCALAPPDATA%\VideoAutoDownloader\{browsers,
  tools}` — confirm final naming.

## Part C — PyInstaller packaging

### Problem Statement

- There is currently **no build definition**: shipping requires clone + venv +
  `pip install` + `playwright install`. End users won't do this.
- There is **no version string anywhere** in the codebase (confirmed by grep) —
  a release needs a single source of truth for the version that the exe, the
  About/log line, and the CI tag all agree on.
- The build must be **slim** (heavy browsers excluded — Part B fetches them at
  runtime), yet still include the non-obvious Python pieces PyInstaller misses by
  default (yt-dlp's lazy extractors, crawl4ai data files, Playwright's driver).

### Goals & Objectives

**Primary goals**
- A **PyInstaller build definition** (a `.spec` file, committed) that packages
  the **GUI entry point** `app.py:main` into a Windows executable named
  recognizably (e.g. `VideoAutoDownloader.exe`).
- **Slim output:** exclude Playwright's browser binaries and ffmpeg from the exe
  (Part B fetches them). Bundle only Python code + small data files.
- **Version stamping:** introduce a single `__version__` (e.g. in a new
  `version.py` or `_version.py`) that:
  - is embedded in the Windows exe file properties (via a version-info resource),
  - is shown in the app (title bar/About/log line), and
  - is what the CI tag maps to (Part D).
- **Icon:** use the existing `app.ico` for the exe.
- Correctly handle PyInstaller **hidden imports / data collection** for:
  - **yt-dlp** — its extractors are lazily imported; needs
    `--collect-all yt_dlp` or equivalent in the spec.
  - **crawl4ai** — ships data files/JS; needs its package data collected.
  - **Playwright** — its Python package + driver must be included (the driver,
    not the browsers).
- The build must run **from the repo** with a documented single command (and be
  reproducible by CI in Part D).

**Secondary goals**
- A convenience **local build script** (`build.ps1` or a `pyinstaller` invocation
  documented in README) so the maintainer can produce the exe locally to iterate
  before wiring CI.
- Keep the spec readable and commented (this is a debugging-heavy area).

**Non-goals**
- No installer/MSI (a bare `.exe` on Releases is the agreed deliverable). One-file
  vs one-folder is an open question below, but an NSIS/MSI installer is out.
- No code signing (confirmed: ship unsigned).
- Not packaging the CLI helper scripts (GUI only, confirmed).

### User Stories & Use Cases

- As the maintainer, I run one command and get a `VideoAutoDownloader.exe` I can
  double-click on a clean machine.
- As a user, right-clicking the exe → Properties shows a real version number and
  product name, not "python".
- As a user, the app's title bar/log shows the version so bug reports are
  pinnable to a release.

**Edge cases:**
- yt-dlp extractor missing at runtime because it wasn't collected → must be
  caught by a smoke test that actually downloads.
- crawl4ai failing to find its data files when frozen → same.
- Antivirus false-positive on a PyInstaller one-file exe (common) — a factor in
  the one-file vs one-folder decision.

### Success Criteria

- `pyinstaller <spec>` (or `build.ps1`) produces a runnable
  `VideoAutoDownloader.exe`.
- The exe **launches the GUI** on a machine without a dev environment (validated
  together with Part B's bootstrap, ideally on a Windows CI runner or clean VM).
- Exe file properties show the correct **version** and product name; the app
  displays the same version.
- A **smoke test** (documented, run in Part D CI) confirms the frozen app can
  reach the point of a successful download — proving yt-dlp/crawl4ai/Playwright
  were collected correctly.
- Build **excludes** browser binaries (artifact size in the slim target range,
  ~30–60 MB, not ~400 MB+).

### Constraints & Assumptions

- Windows, Python 3.13, PyInstaller. GUI is Tkinter (bundles cleanly).
- Depends on **Part B** existing: the frozen app calls bootstrap at startup, so
  packaging and bootstrap must be validated together.
- The spec must not hard-code absolute machine paths (CI must build it too).

### Open Questions (Part C) — to resolve in Design (Phase 3)

- **One-file vs one-folder:** one-file is tidier to distribute but slower to
  start, extracts to temp, and trips antivirus more often; one-folder (zipped)
  starts faster and is AV-friendlier but is a folder, not a single exe.
  **Recommend** deciding in Design after weighing AV false-positives — leaning
  one-folder-in-a-zip for reliability, or one-file for "download and run"
  simplicity. Directly affects the "grab and run" UX.
- **Where `__version__` lives** and how it's injected into the PyInstaller
  version-info resource (static file vs. generated at build time from the git
  tag).
- Exact **hidden-imports/collect** list — to be finalized empirically during
  implementation (smoke test drives this).

---

## Part D — CI release pipeline

### Problem Statement

- Even with a working local build (Part C), publishing means manually building on
  the maintainer's machine and uploading — error-prone and non-reproducible. The
  confirmed decision is **GitHub Actions builds and publishes on a tag**.
- Users need the SmartScreen "unknown publisher" bypass documented **at the point
  of download** (the Release notes), since the build is unsigned.

### Goals & Objectives

**Primary goals**
- A **GitHub Actions workflow** that triggers on pushing a **version tag**
  (e.g. `v*.*.*`), runs on a **Windows runner**, and:
  1. Checks out, sets up Python 3.13,
  2. Installs build/runtime Python deps (not the browsers),
  3. Runs the **Part C build** to produce the exe,
  4. Runs the **smoke test** (fail the release if the frozen app is broken),
  5. Creates/updates a **GitHub Release** for the tag and **attaches the exe**.
- Release notes include the **SmartScreen bypass instructions** ("More info →
  Run anyway") and a one-line "first run downloads components" note (Part B).
- The exe/version in the build matches the **git tag** (single source of truth
  with Part C's `__version__`).

**Secondary goals**
- Publish a **SHA-256 checksum** of the exe alongside it so users can verify the
  download.
- Auto-generate a changelog section from commits (best-effort).

**Non-goals**
- No signing/notarization step (unsigned, confirmed).
- No auto-publish to any store or package index.
- No multi-OS matrix (Windows-only release this iteration).

### User Stories & Use Cases

- As the maintainer, I push `git tag v0.1.0 && git push --tags`, and a Release
  with the exe attached appears without any manual build/upload.
- As a user on the Releases page, I download the exe, hit SmartScreen, and the
  release notes tell me exactly how to proceed.
- As a security-conscious user, I verify the exe's SHA-256 against the published
  checksum.

**Edge cases:**
- Build or smoke test fails → **no Release is published** (don't ship a broken
  exe).
- Re-tagging / re-running → workflow updates the existing Release idempotently
  rather than erroring.

### Success Criteria

- Pushing a `v*.*.*` tag produces a **GitHub Release** with the exe (and checksum)
  attached, **only when** build + smoke test pass.
- The workflow file is committed and uses **no secrets beyond the default
  `GITHUB_TOKEN`** (public repo, no signing).
- Release notes render the SmartScreen bypass + first-run note.
- The published exe's embedded version equals the tag.
- A dry-run (workflow on a test tag or `workflow_dispatch`) is demonstrated green
  before relying on it.

### Constraints & Assumptions

- GitHub Actions, Windows runner (`windows-latest`), Python 3.13.
- Depends on **Part C** (needs a build command) and indirectly Part B (smoke test
  exercises bootstrap — may need network on the runner to fetch Chromium/ffmpeg;
  see open question).
- Uses `GITHUB_TOKEN` with `contents: write` permission for Releases.

### Open Questions (Part D) — to resolve in Design (Phase 3)

- **Smoke-test depth on CI:** a full download requires the runner to fetch
  Chromium/ffmpeg (bandwidth/time) and hit a live site (flaky, and a *downloader*
  hitting real sites in CI is questionable). **Recommend** a **lighter frozen
  smoke test**: launch the exe, run bootstrap against a controlled/local target
  or `--selftest` flag that verifies imports + bootstrap paths without a real
  external download. Full download validation stays a manual/clean-VM step
  (Part C/testing).
- **Version scheme & tag pattern:** `v0.1.0` semver on tags; confirm.
- **Checksum format/publish:** `.sha256` sidecar file vs. notes only.
- **Changelog automation:** action choice vs. manual notes for v1.

---

## Global Open Items

- License + copyright holder (Part A) — **blocks Part A completion.**
- Confirm the single canonical "specific site name" to scrub against (the README
  uses placeholders already; need the real one to grep for in `config.py` /
  history). Will confirm during Part A implementation via a scoped grep.
