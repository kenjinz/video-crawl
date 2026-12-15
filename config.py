"""Configuration management for Video Auto-Downloader."""

import json
import os
import glob
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

# Keys removed when IDM support was replaced with yt-dlp. Silently dropped on
# first load so existing config.json files don't cause errors.
_IDM_REMOVED_KEYS = {"idm_path", "idm_extension_path", "idm_selectors", "timeout_idm_panel"}

# Maximum number of recently-used URLs kept in url_history.
URL_HISTORY_MAX = 10

DEFAULT_CONFIG = {
    'marker_checkpoints': {},
    'download_records': {},
    "download_dir": "C:\\Downloads\\Videos",
    "url_history": [],
    "chrome_user_data_dir": "",
    "adguard_extension_path": "",
    "yt_dlp_format": "bv*+ba/b",
    "yt_dlp_merge_format": "mp4",
    "timeout_page_load": 60000,
    "timeout_video_play": 10000,
    "timeout_between_videos": 3000,
    # Safety cap for marker-range download: max listing pages to scan when
    # searching for the marker title before giving up (fail-closed).
    "marker_scan_max_pages": 50,
    "pagination": {
        "enabled": False,
        "start_page": 1,
        "end_page": 1,
        "page_number_selector": ".pagination a, .page-link, .pager a, a[href*='page'], [class*='pagination'] a",
        "delay_between_pages": 3000,
    },
    "site_profiles": {
        "default": {
            "video_link_selector": "a[href*='video'], a[href*='watch'], a[href*='play'], a[href*='/v/']",
            "video_link_patterns": ["/watch", "/video/", "/embed", "/play", "/v/"],
            "thumbnail_selector": "a:has(img)",
            "play_button_selectors": [
                "video",
                "[aria-label*='Play' i]",
                ".ytp-play-button",
                ".vjs-big-play-button",
                ".play-button",
                ".btn-play",
                "button[title*='Play' i]",
                ".plyr__control--overlaid",
            ],
            "exclude_patterns": ["*ad*", "*sponsor*", "*promo*", "*banner*", "javascript:"],
        },
        # Profile for ViewTube-theme WordPress sites.
        # Matched by URL path, not domain — works with any domain that uses
        # /video-category/ listing pages and /video/slug/ detail pages.
        "/video-category/": {
            # Thumbnail link on each video card — wraps the <img> and points to /video/slug/
            "video_link_selector": ".video-thumbnail a",
            "video_link_patterns": ["/video/"],
            "play_button_selectors": [],
            "exclude_patterns": [],
            # Disable thumbnail fallback — .video-thumbnail a already finds the right links
            "thumbnail_selector": "",
            # <a> labeled "DL" on the detail page — direct .mp4 link
            "direct_link_selector": "a.dl-btn, a[href$='.mp4']",
            # URL-template pagination: {base} = category URL, {n} = page number
            "pagination_url_template": "{base}page/{n}/",
            # The card's full label lives in its cover image's alt text; the
            # title link shows a shorter text. Saved checkpoints use the alt.
            "card_text_source": "img_alt",
        },
    },
}


def load_config() -> dict:
    """Load config from config.json, creating it with defaults if missing."""
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()

    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = json.load(f)

    # Silently drop keys that were removed when IDM support was replaced
    removed = _IDM_REMOVED_KEYS & config.keys()
    if removed:
        for key in removed:
            del config[key]

    # site_profiles from disk are DISCARDED — code defaults in this file are
    # always authoritative.  This ensures selector/pattern fixes take effect
    # immediately without requiring users to delete config.json.
    # Non-profile user settings (download_dir, timeouts, pagination, etc.)
    # are still merged from disk as normal.
    config.pop("site_profiles", None)
    merged = _deep_merge(DEFAULT_CONFIG, config)
    save_config(merged)
    return merged


def save_config(config: dict) -> None:
    """Save config to config.json."""
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)


def _deep_merge(defaults: dict, overrides: dict) -> dict:
    """Deep merge overrides into defaults."""
    result = defaults.copy()
    for key, value in overrides.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def normalize_marker_checkpoint_url(url: str) -> str:
    '''Return the stable category key used for marker checkpoints.'''
    raw = (url or '').strip()
    if not raw:
        return ''
    if '://' not in raw:
        raw = 'https://' + raw

    parsed = urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ('http', 'https') or not parsed.netloc:
        return ''

    path = re.sub(r'/page/\d+/?$', '', parsed.path, flags=re.IGNORECASE)
    path = path.rstrip('/') + '/'
    return urlunsplit((scheme, parsed.netloc.lower(), path, parsed.query, ''))


def get_marker_checkpoint(config: dict, url: str) -> str:
    '''Return the saved full card label for a category URL.'''
    key = normalize_marker_checkpoint_url(url)
    values = config.get('marker_checkpoints')
    if not key or not isinstance(values, dict):
        return ''
    value = values.get(key, '')
    return value if isinstance(value, str) else ''


def set_marker_checkpoint(config: dict, url: str, label: str) -> str:
    '''Store one full card label for a normalized category URL.'''
    key = normalize_marker_checkpoint_url(url)
    clean = (label or '').strip()
    if not key or not clean:
        return ''
    current = config.get('marker_checkpoints')
    values = dict(current) if isinstance(current, dict) else {}
    values[key] = clean
    config['marker_checkpoints'] = values
    return key


# Newest downloads kept per listing URL for pasted-file-name lookups (G7a).
DOWNLOAD_RECORDS_MAX = 5000


def record_downloads(config: dict, url: str, pairs: list) -> None:
    """Remember ``(file_key, card_text)`` pairs for a listing URL.

    ``file_key`` is the downloaded file name reduced by ``loose_key``; the
    newest ``DOWNLOAD_RECORDS_MAX`` per URL are kept. Bad input is ignored.
    """
    key = normalize_marker_checkpoint_url(url)
    if not key:
        return
    current = config.get('download_records')
    records = dict(current) if isinstance(current, dict) else {}
    entry = records.get(key)
    entry = dict(entry) if isinstance(entry, dict) else {}
    for file_key, card_text in pairs:
        if not file_key or not card_text:
            continue
        entry.pop(file_key, None)          # re-insert as newest
        entry[file_key] = card_text
    while len(entry) > DOWNLOAD_RECORDS_MAX:
        entry.pop(next(iter(entry)))
    records[key] = entry
    config['download_records'] = records


def recorded_card_text(config: dict, url: str, file_key: str) -> str:
    """The card text recorded for a downloaded file of this listing, or ''."""
    key = normalize_marker_checkpoint_url(url)
    records = config.get('download_records')
    if not key or not file_key or not isinstance(records, dict):
        return ''
    entry = records.get(key)
    value = entry.get(file_key, '') if isinstance(entry, dict) else ''
    return value if isinstance(value, str) else ''


def get_site_profile(config: dict, url: str) -> dict:
    """Get the most specific site profile for a given URL.

    Profile keys are matched in two ways:
      - Domain key  (e.g. "example.com")  — matched against the URL's hostname.
      - Path key    (e.g. "/video-category/") — matched against the URL's full
        path, so one profile covers any domain running the same CMS/theme.
    """
    profiles = config.get("site_profiles", {})

    from urllib.parse import urlparse
    parsed = urlparse(url)
    domain = parsed.netloc.lower()
    path   = parsed.path.lower()

    for profile_key in profiles:
        if profile_key == "default":
            continue
        if profile_key.startswith("/"):
            # Path-based key: match against the URL path
            if profile_key.lower() in path:
                return profiles[profile_key]
        else:
            # Domain-based key: match against hostname
            if profile_key.lower() in domain:
                return profiles[profile_key]

    return profiles.get("default", DEFAULT_CONFIG["site_profiles"]["default"])


def auto_detect_adguard_extension_path() -> str:
    """Try to auto-detect AdGuard AdBlocker Chrome extension path."""
    user_profile = os.environ.get("USERPROFILE", "")
    if not user_profile:
        return ""

    # AdGuard AdBlocker extension ID
    chrome_ext_base = os.path.join(
        user_profile,
        "AppData", "Local", "Google", "Chrome",
        "User Data", "Default", "Extensions",
        "bgnkhhnnamicmpeenaelnjfhikgbkllg"
    )

    if os.path.isdir(chrome_ext_base):
        versions = glob.glob(os.path.join(chrome_ext_base, "*"))
        if versions:
            versions.sort(key=os.path.getmtime, reverse=True)
            return versions[0]

    return ""


def add_url_to_history(config: dict, url: str, max_items: int = URL_HISTORY_MAX) -> list:
    """Record a URL in config['url_history'], most-recent-first.

    De-duplicates (re-using an existing URL moves it to the front), caps the
    list at ``max_items``, and ignores blank/whitespace-only URLs. Tolerates a
    missing or non-list ``url_history`` value. Mutates ``config`` in place and
    returns the updated list. Caller is responsible for persisting via
    ``save_config``.
    """
    history = config.get("url_history")
    if not isinstance(history, list):
        history = []

    url = (url or "").strip()
    if not url:
        config["url_history"] = history
        return history

    # Drop any existing occurrence, then prepend so the URL becomes most-recent.
    history = [u for u in history if u != url]
    history.insert(0, url)
    del history[max_items:]

    config["url_history"] = history
    return history


def remove_url_from_history(config: dict, url: str) -> list:
    """Remove ``url`` from config['url_history'] if present.

    Tolerates a missing or non-list ``url_history`` value. Mutates ``config`` in
    place and returns the updated list. Caller persists via ``save_config``.
    """
    history = config.get("url_history")
    if not isinstance(history, list):
        history = []

    history = [u for u in history if u != url]
    config["url_history"] = history
    return history


def ensure_download_dir(config: dict) -> None:
    """Create download directory if it doesn't exist."""
    download_dir = config.get("download_dir", "")
    if download_dir:
        os.makedirs(download_dir, exist_ok=True)
