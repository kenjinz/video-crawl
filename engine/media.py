"""Recognise video traffic captured by crawl4ai and pick the best stream.

Ported from the retired Playwright ``network_monitor.py`` as pure functions over
crawl4ai's ``network_requests`` event dicts.
"""

import re
from typing import Dict, List, Optional

_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mkv", ".avi", ".flv", ".m3u8", ".ts")
_VIDEO_PATTERNS = (r"videoplayback", r"video/mp4", r"mime=video",
                   r"itag=\d+", r"quality=", r"stream")
_RESOLUTION_PATTERNS = (r"(\d{3,4})p", r"quality[=_](\d{3,4})",
                        r"res[=_](\d{3,4})", r"height[=_](\d{3,4})")
# 206: browsers fetch <video> media with Range requests.
_OK_STATUSES = (200, 206)


def is_media(url: str, content_type: str = "") -> bool:
    """True when the URL or its content type looks like a video stream."""
    ctype = (content_type or "").lower()
    if "video/" in ctype or "application/octet-stream" in ctype:
        return True
    low = (url or "").lower()
    if any(ext in low for ext in _VIDEO_EXTENSIONS):
        return True
    return any(re.search(p, low) for p in _VIDEO_PATTERNS)


def _resolution(url: str) -> int:
    for pattern in _RESOLUTION_PATTERNS:
        match = re.search(pattern, url)
        if match:
            return int(match.group(1))
    return 0


def _length(headers: Dict) -> int:
    try:
        return int(_header(headers, "content-length") or 0)
    except ValueError:
        return 0


def _header(headers: Dict, name: str) -> str:
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return value
    return ""


def pick_best_media(events: List[dict]) -> Optional[dict]:
    """The highest-resolution, then largest, media response; None if none.

    Returns ``{"url", "request_headers"}``; the headers come from the request
    event for the same URL, or ``{}``.
    """
    candidates = [
        e for e in events
        if e.get("event_type") == "response"
        and e.get("status") in _OK_STATUSES
        and is_media(e.get("url", ""), _header(e.get("headers") or {}, "content-type"))
    ]
    if not candidates:
        return None
    best = max(candidates, key=lambda e: (_resolution(e["url"]),
                                          _length(e.get("headers") or {})))
    request_headers: Dict = {}
    for e in events:
        if e.get("event_type") == "request" and e.get("url") == best["url"]:
            request_headers = dict(e.get("headers") or {})
            break
    return {"url": best["url"], "request_headers": request_headers}
