# Site Analyzer — from a link to a downloader-ready profile

This folder holds auto-generated **page-structure references**, one per site,
plus the ready-to-paste `config.json` site profile for each. They're produced by
[`site_analyzer.py`](../../site_analyzer.py), which uses
[crawl4ai](https://github.com/unclecode/crawl4ai) to render a page and derive
the selectors the Video Auto-Downloader needs.

The goal: **you give a link, you get a `.md` file with everything needed to
build/configure the downloader for that page** — modeled on the hand-written
[`web-structure.md`](../../web-structure.md).

---

## One-time setup

```powershell
pip install -r requirements.txt
crawl4ai-setup           # installs the crawl4ai Playwright browser
# (optional sanity check)
crawl4ai-doctor
```

---

## Usage

Analyze a listing/category page and also sample the first video for its
download link:

```powershell
python site_analyzer.py https://example.com/video-category/amv/ --auto-detail
```

Sample a **specific** detail page instead of auto-picking:

```powershell
python site_analyzer.py https://example.com/video-category/amv/ ^
    --detail https://example.com/video/some-clip/
```

Choose the output path:

```powershell
python site_analyzer.py https://example.com/cat/ -o docs/sites/example.md
```

### What you get

1. `docs/sites/<domain>.md` — a reference doc with:
   - the video-detail **URL pattern(s)**
   - the **CSS selector** for the video-card link
   - **pagination** mode (URL-template vs. click) + template/selector
   - the detail page's **direct `.mp4` link** selector + an example URL
   - title / thumbnail sources
   - a **ready-to-paste config profile** block
2. The same config profile printed to your terminal.

---

## Privacy: generated docs stay local

The per-site docs name the exact sites you scrape, so they are **never meant to
be pushed**. Two layers enforce this:

1. **`.gitignore`** ignores `docs/sites/*` (this `README.md` is the only tracked
   file in here) and crawl4ai's `.crawl4ai/` render cache.
2. **A runtime guard** in `site_analyzer.py` runs `git check-ignore` on the
   output path *before writing*. If the target is **not** git-ignored (e.g. you
   passed `-o somewhere/else.md`), it refuses to write:

   ```
   ! REFUSING to write: somewhere/else.md
     This path is NOT git-ignored, so the site name could be pushed...
   ```

   Keep outputs under `docs/sites/`. If you truly need to write elsewhere and
   accept the risk, pass `--force`.

---

## Wiring the profile into the downloader

`config.py` treats its in-code `site_profiles` as authoritative (profiles in
`config.json` on disk are discarded on load — see the note in `config.py`). So
paste the generated profile block into the `site_profiles` dict in
[`config.py`](../../config.py), for example:

```python
"site_profiles": {
    "default": { ... },
    "/video/": {          # <- key from the generated profile
        "video_link_selector": ".video-card a",
        "video_link_patterns": ["/video/"],
        "direct_link_selector": "a.dl-btn, a[href$='.mp4']",
        "pagination_url_template": "{base}page/{n}/",
        ...
    },
}
```

Path-based keys (like `/video/`) match by URL path, so one profile works for any
domain running the same CMS/theme. Domain keys match by hostname.

---

## Always verify before a big run

The analyzer uses heuristics. Before downloading hundreds of videos:

- open the generated `.md` and confirm the **sample video links** are real
  detail pages (not category/author/nav links);
- confirm the **direct download URL** actually plays;
- if the doc notes "no direct `.mp4` link found," the site streams
  (HLS/DASH) — the downloader's network-capture fallback path handles that, but
  expect it to open a browser tab per video.
