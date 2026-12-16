"""engine.media: recognise media traffic and pick the best stream."""

from engine.media import is_media, pick_best_media


def _resp(url, status=200, ctype="video/mp4", size="0"):
    return {"event_type": "response", "url": url, "status": status,
            "headers": {"content-type": ctype, "content-length": size}}


def _req(url, headers=None):
    return {"event_type": "request", "url": url, "method": "GET",
            "headers": headers or {}, "resource_type": "media"}


def test_is_media_by_extension_and_content_type():
    assert is_media("https://cdn.example-site.com/a/master.m3u8")
    assert is_media("https://cdn.example-site.com/a/blob", "video/mp4")
    assert not is_media("https://example-site.com/video/rainy-harbor/", "text/html")


def test_pick_best_prefers_higher_resolution():
    events = [_resp("https://cdn/v_480p.mp4", size="900"),
              _resp("https://cdn/v_1080p.mp4", size="100")]
    assert pick_best_media(events)["url"] == "https://cdn/v_1080p.mp4"


def test_pick_best_breaks_ties_by_size():
    events = [_resp("https://cdn/a.mp4", size="10"), _resp("https://cdn/b.mp4", size="99")]
    assert pick_best_media(events)["url"] == "https://cdn/b.mp4"


def test_pick_best_ignores_errors_and_requests_only():
    events = [_req("https://cdn/only-requested.mp4"),
              _resp("https://cdn/missing.mp4", status=404)]
    assert pick_best_media(events) is None


def test_pick_best_accepts_partial_content_and_carries_request_headers():
    events = [_req("https://cdn/v.mp4", {"referer": "https://example-site.com/video/x/"}),
              _resp("https://cdn/v.mp4", status=206)]
    best = pick_best_media(events)
    assert best == {"url": "https://cdn/v.mp4",
                    "request_headers": {"referer": "https://example-site.com/video/x/"}}


def test_pick_best_none_when_empty():
    assert pick_best_media([]) is None
