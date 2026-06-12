# Video Site Scraper — Page Structure Reference

A reference document for building an automated video downloader against this WordPress-based video platform.

---

## Site Overview

- **CMS:** WordPress with the ViewTube theme
- **Base URL:** `https://example-site.com`
- **Auth required for downloads:** No — all video files are direct public links

---

## 1. Category Listing Page

**URL pattern:**
```
https://example-site.com/video-category/{category}/
https://example-site.com/video-category/{category}/page/{n}/
```

Replace `{category}` with the desired category slug (e.g. `amv`, `3d`, `challenge`).

**Pagination:**
- 10 videos per page
- Page links appear at the bottom of the listing
- Iterate from page `1` up to the final page number found in the pagination block

**Each video card contains:**

| Field | HTML Location |
|---|---|
| Video page URL | `<h5><a href="…">` — the card title link |
| Title | Text content of the `<h5><a>` element |
| Thumbnail | `<img>` inside the card (lazy-loaded; real URL injected after JS) |
| Author username | `<a href="/author/{username}/">` |
| View count | Plain text in the card footer |
| Upload time | Relative timestamp text (e.g. `2 days ago`) |

**Scraping tip:** The thumbnail `src` starts as a placeholder GIF. For the real thumbnail URL, either execute JavaScript or read the `og:image` meta tag on the individual video page instead.

---

## 2. Video Detail Page

**URL pattern:**
```
https://example-site.com/video/{slug}/
```

**Key data points:**

| Field | Source |
|---|---|
| Title | `<h1>` tag, or `og:title` meta |
| Thumbnail | `og:image` meta tag |
| Direct download URL | `<a>` element labeled `DL` — contains a `.mp4` href |
| Creator name | Text block below title: `vmh Maker: {name}` |
| Category | `<a href="/video-category/{cat}/">` link on the page |
| Duration | Text on the video info block (e.g. `9:25`) |
| Upload date | Text on the video info block (e.g. `May 22 2026`) |
| View count | Text on the video info block |

**Download URL structure:**
```
https://example-site.com/wp-content/uploads/{year}/{month}/{filename}.mp4
```

The download link is a **plain HTTP URL** — no authentication, cookies, or tokens required. A simple `GET` request is sufficient.

---

## 4. Notes & Caveats

- **Rate limiting:** Add a short delay (e.g. `time.sleep(1)`) between requests to avoid being blocked.
- **Resume support:** Check if the file already exists before downloading to support resumable runs.
- **Encoding:** Video files are served as `.mp4` (AV1 or H.264 depending on the upload). The filename in the URL reflects the encoding, e.g. `av1_720p_…`.
- **Pagination edge case:** The last page link may not be visible on all category pages if there are fewer than 5 pages — always check for the `Next` button as a fallback.
- **Thumbnail scraping:** Thumbnails lazy-load in the browser. Use the `og:image` meta tag on the video detail page for reliable thumbnail URLs without needing a headless browser.