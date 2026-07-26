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
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import DEFAULT_CONFIG  # noqa: E402

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# SHA-256 digests of the specific site name(s) scrubbed from the public build.
# Both historical spellings map to the placeholder ``example-site``.
#
# Digests rather than literals: a guard that spells out the name it forbids
# would itself publish that name to anyone reading the repo — defeating the
# scrub it exists to enforce. Hashing keeps the check effective while leaving
# nothing to read. Both names are the same length, so a fixed-width rolling
# window over lowercased text catches them anywhere a substring match would —
# embedded in a longer word or URL, not just on word boundaries.
_SCRUBBED_LEN = 8
_SCRUBBED_DIGESTS = frozenset({
    "9f3ecb2d6399b5c1ef66fecab2d50aca0e4b46e7e31ca3f958ba0ee981e24d0f",
    "7b37715175562bdbc7b246b75031f7861705b754f5a403ddcc7f925d7cb304ed",
})


def _contains_hashed(text, digests, length):
    """True if any ``length``-char window of ``text`` hashes into ``digests``.

    Parameterised so the tests below can verify the matching mechanism against
    a throwaway word — proving the scan really fires — without the source ever
    naming, or reassembling, the site it is guarding.
    """
    lowered = text.lower()
    for i in range(len(lowered) - length + 1):
        window = lowered[i:i + length]
        if hashlib.sha256(window.encode("utf-8")).hexdigest() in digests:
            return True
    return False


def _contains_scrubbed(text):
    """True if ``text`` contains a scrubbed site name, case-insensitively."""
    return _contains_hashed(text, _SCRUBBED_DIGESTS, _SCRUBBED_LEN)

# Extensions that end up visible to anyone browsing/cloning the public repo.
# ``.log`` is included because run logs record live scraped URLs: an untracked
# log sitting in the tree is one ``git add -A`` away from being published.
_SHIPPABLE_EXTS = {".py", ".md", ".txt", ".json", ".ps1", ".yml", ".yaml",
                   ".cfg", ".ini", ".log"}

def _publishable_files():
    """Paths that would land in a public clone: tracked files, plus untracked
    files that no .gitignore rule covers.

    Asking git — rather than walking the filesystem — is what makes this guard
    trustworthy. Gitignored local artifacts (``config.json``, the per-site
    ``docs/sites/*`` dumps) legitimately contain the site name and must not
    fail the build; an untracked-and-unignored run log legitimately must.
    """
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=_REPO_ROOT, capture_output=True, text=True, check=True,
    ).stdout
    return [p for p in out.split("\0") if p]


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
            self.assertFalse(_contains_scrubbed(key),
                             f"profile key leaks site: {key}")

    def test_default_config_has_no_scrubbed_name(self):
        import json
        self.assertFalse(_contains_scrubbed(json.dumps(DEFAULT_CONFIG)))


class TestScrubDetectorItself(unittest.TestCase):
    """The digest-based detector is only worth as much as its own correctness:
    a matcher that silently never fires would make A4 pass vacuously."""

    # A harmless stand-in of the same length as the real names. Exercising the
    # matcher on this proves the mechanism fires, embeds anywhere, and is
    # case-insensitive — without the real name appearing in this file.
    _CANARY = "sentinel"
    _CANARY_DIGESTS = frozenset({
        hashlib.sha256(_CANARY.encode("utf-8")).hexdigest(),
    })

    def _match(self, text):
        return _contains_hashed(text, self._CANARY_DIGESTS, len(self._CANARY))

    def test_matches_exact_embedded_and_uppercased(self):
        self.assertTrue(self._match(self._CANARY))
        self.assertTrue(self._match(f"https://{self._CANARY}.com/video/x/"))
        self.assertTrue(self._match(self._CANARY.upper()))
        self.assertTrue(self._match(f"prefix{self._CANARY}suffix"))

    def test_ignores_unrelated_and_degenerate_text(self):
        self.assertFalse(self._match("https://example-site.com/video/"))
        self.assertFalse(self._match(""))
        self.assertFalse(self._match("short"))

    def test_real_digest_set_is_wired_up(self):
        # Guards against the digest set being emptied or the length going stale.
        self.assertEqual(len(_SCRUBBED_DIGESTS), 2)
        self.assertTrue(all(len(d) == 64 for d in _SCRUBBED_DIGESTS))
        self.assertEqual(_SCRUBBED_LEN, 8)


class TestNoScrubbedSiteNameInRepo(unittest.TestCase):
    """A4: the scrubbed site name is absent from all shippable tracked files."""

    def test_scrubbed_name_absent_everywhere(self):
        offenders = []
        # No self-exemption: this file stores digests, not the name, so it is
        # scanned like any other and would fail if someone pasted the literal.
        for rel in _publishable_files():
            if os.path.splitext(rel)[1].lower() not in _SHIPPABLE_EXTS:
                continue
            path = os.path.join(_REPO_ROOT, rel)
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                    if _contains_scrubbed(fh.read()):
                        offenders.append(rel)
            except OSError:
                continue
        self.assertEqual(
            offenders, [],
            f"scrubbed site name reappeared in: {offenders}",
        )


if __name__ == "__main__":
    unittest.main()
