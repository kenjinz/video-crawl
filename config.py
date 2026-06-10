"""Configuration management for IDM Video Auto-Downloader."""

import json
import os
import glob
from pathlib import Path

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

DEFAULT_CONFIG = {
    "idm_path": "C:\\Program Files (x86)\\Internet Download Manager\\IDMan.exe",
    "download_dir": "C:\\Downloads\\Videos",
    "chrome_user_data_dir": "",
    "idm_extension_path": "",
    "adguard_extension_path": "",
    "timeout_page_load": 30000,
    "timeout_video_play": 5000,
    "timeout_idm_panel": 8000,
    "timeout_between_videos": 3000,
    "pagination": {
        "enabled": False,
        "start_page": 1,
        "end_page": 1,
        "page_number_selector": ".pagination a, .page-link, .pager a, a[href*='page'], [class*='pagination'] a",
        "delay_between_pages": 3000,
    },
    "idm_selectors": {
        "panel_container": "",
        "resolution_items": "",
        "download_button": "",
        "calibrated": False,
    },
    "site_profiles": {
        "default": {
            "video_link_selector": "a[href*='video'], a[href*='watch'], a[href*='play'], a[href*='/v/']",
            "video_link_patterns": ["/watch", "/video", "/embed", "/play", "/v/"],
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
        }
    },
}


def load_config() -> dict:
    """Load config from config.json, creating it with defaults if missing."""
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()

    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        config = json.load(f)

    # Merge with defaults for any missing keys
    merged = _deep_merge(DEFAULT_CONFIG, config)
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


def get_site_profile(config: dict, url: str) -> dict:
    """Get the most specific site profile for a given URL."""
    profiles = config.get("site_profiles", {})

    # Check for domain-specific profile
    from urllib.parse import urlparse
    parsed = urlparse(url)
    domain = parsed.netloc.lower()

    # Try exact domain match, then partial match
    for profile_key in profiles:
        if profile_key == "default":
            continue
        if profile_key in domain:
            return profiles[profile_key]

    return profiles.get("default", DEFAULT_CONFIG["site_profiles"]["default"])


def auto_detect_idm_extension_path() -> str:
    """Try to auto-detect IDM Chrome extension path."""
    # Common locations for Chrome extensions on Windows
    user_profile = os.environ.get("USERPROFILE", "")
    if not user_profile:
        return ""

    chrome_ext_base = os.path.join(
        user_profile,
        "AppData", "Local", "Google", "Chrome",
        "User Data", "Default", "Extensions",
        "ngpampappnmepgilojfohadhhmbhlaek"
    )

    if os.path.isdir(chrome_ext_base):
        # Get the latest version folder
        versions = glob.glob(os.path.join(chrome_ext_base, "*"))
        if versions:
            # Sort by modification time, return latest
            versions.sort(key=os.path.getmtime, reverse=True)
            return versions[0]

    return ""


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


def ensure_download_dir(config: dict) -> None:
    """Create download directory if it doesn't exist."""
    download_dir = config.get("download_dir", "")
    if download_dir:
        os.makedirs(download_dir, exist_ok=True)
