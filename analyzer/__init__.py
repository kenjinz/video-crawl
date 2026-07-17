"""Site analyzer package.

Turns a listing-page URL into a `web-structure.md`-style reference doc plus a
ready-to-paste ``config.json`` site profile for the Video Auto-Downloader.

Pipeline:
    crawl.py   -> render page(s) via crawl4ai, return HTML/markdown/links/media
    derive.py  -> infer video-card selector, URL patterns, pagination, .mp4 link
    emit.py    -> render the markdown doc + the config profile block
    (site_analyzer.py wires these together as a CLI)
"""
