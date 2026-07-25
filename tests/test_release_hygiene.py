"""Release-packaging Milestone A hygiene tests.

Covers testing-doc scenarios:
  * DEFAULT_CONFIG carries no personal identifiers (A3).
  * The scrubbed specific site name never reappears in tracked, shippable
    source/test files (A4) — a guard so a future edit can't silently reintroduce
    it into the public repo.

Pure-logic + repo-scan only. No network, no Tkinter, no browser.
"""

import hashlib
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import DEFAULT_CONFIG  # noqa: E402

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The specific site name(s) scrubbed from the public build. Case-insensitive.
# Both historical spellings map to the placeholder ``example-site``.
_SCRUBBED_LEN = 8
_SCRUBBED_DIGESTS = frozenset({
    "9f3ecb2d6399b5c1ef66fecab2d50aca0e4b46e7e31ca3f958ba0ee981e24d0f",
    "7b37715175562bdbc7b246b75031f7861705b754f5a403ddcc7f925d7cb304ed",
})


def _contains_scrubbed(text):
    """True if ``text`` contains a scrubbed site name, case-insensitively.

    Digests rather than literals: a guard that spells out the name it forbids
    would itself publish that name to anyone reading the repo. Both names are
    the same length, so a fixed-width rolling window over lowercased text
    catches them anywhere a plain substring match would.
    """
    lowered = text.lower()
    for i in range(len(lowered) - _SCRUBBED_LEN + 1):
        window = lowered[i:i + _SCRUBBED_LEN].encode("utf-8")
        if hashlib.sha256(window).hexdigest() in _SCRUBBED_DIGESTS:
            return True
    return False


class _ScrubShim:
    """Regex-like shim so existing ``.search(...)`` call sites keep working."""

    @staticmethod
    def search(text):
        return _contains_scrubbed(text) or None


_SCRUBBED = _ScrubShim()

# Extensions that end up visible to anyone browsing/cloning the public repo.
_SHIPPABLE_EXTS = {".py", ".md", ".txt", ".json", ".ps1", ".yml", ".yaml", ".cfg", ".ini"}

# Directories excluded from the scan (build artifacts, local-only, VCS).
_SKIP_DIRS = {".git", ".worktrees", "venv", ".venv", "__pycache__",
              ".pytest_cache", "dist", "build", ".crawl4ai"}


class TestDefaultConfigHygiene(unittest.TestCase):
    """A3: shipped defaults contain no personal identifiers."""

    def test_url_history_empty(self):
        self.assertEqual(DEFAULT_CONFIG.get("url_history", []), [])

    def test_download_dir_is_not_personal(self):
        # Neutral default is acceptable; must not embed a user name/profile path.
        dl = DEFAULT_CONFIG.get("download_dir", "")
        self.assertNotRegex(dl, re.compile(r"users\\|/home/", re.IGNORECASE))

    def test_site_profiles_have_no_real_domain_key(self):
        # Profile keys must be generic ("default") or path-based ("/video-.../"),
        # never a real hostname.
        for key in DEFAULT_CONFIG.get("site_profiles", {}):
            self.assertFalse(_SCRUBBED.search(key), f"profile key leaks site: {key}")

    def test_default_config_has_no_scrubbed_name(self):
        import json
        self.assertIsNone(_SCRUBBED.search(json.dumps(DEFAULT_CONFIG)))


class TestNoScrubbedSiteNameInRepo(unittest.TestCase):
    """A4: the scrubbed site name is absent from all shippable tracked files."""

    def test_scrubbed_name_absent_everywhere(self):
        offenders = []
        # This guard file necessarily contains the pattern literally; skip it.
        self_path = os.path.abspath(__file__)
        for dirpath, dirnames, filenames in os.walk(_REPO_ROOT):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in filenames:
                if os.path.splitext(name)[1].lower() not in _SHIPPABLE_EXTS:
                    continue
                path = os.path.join(dirpath, name)
                if os.path.abspath(path) == self_path:
                    continue
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                        if _SCRUBBED.search(fh.read()):
                            offenders.append(os.path.relpath(path, _REPO_ROOT))
                except OSError:
                    continue
        self.assertEqual(
            offenders, [],
            f"scrubbed site name reappeared in: {offenders}",
        )


if __name__ == "__main__":
    unittest.main()
