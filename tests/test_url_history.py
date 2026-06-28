"""Unit tests for URL history helpers in config.py.

Covers acceptance criteria AC1-AC6 from the url-history feature requirements.
Pure-logic tests — no Tkinter, no disk I/O.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import (  # noqa: E402
    add_url_to_history,
    remove_url_from_history,
    URL_HISTORY_MAX,
)


class TestAddUrlToHistory(unittest.TestCase):
    def test_add_puts_url_at_front(self):
        # AC1
        cfg = {"url_history": []}
        add_url_to_history(cfg, "https://a.com")
        self.assertEqual(cfg["url_history"], ["https://a.com"])

    def test_add_newest_first(self):
        # AC1
        cfg = {"url_history": []}
        add_url_to_history(cfg, "https://a.com")
        add_url_to_history(cfg, "https://b.com")
        self.assertEqual(cfg["url_history"], ["https://b.com", "https://a.com"])

    def test_readd_existing_moves_to_front_no_dupe(self):
        # AC2
        cfg = {"url_history": ["https://b.com", "https://a.com"]}
        add_url_to_history(cfg, "https://a.com")
        self.assertEqual(cfg["url_history"], ["https://a.com", "https://b.com"])

    def test_cap_drops_oldest(self):
        # AC3
        cfg = {"url_history": []}
        for i in range(URL_HISTORY_MAX + 5):
            add_url_to_history(cfg, f"https://site{i}.com")
        self.assertEqual(len(cfg["url_history"]), URL_HISTORY_MAX)
        # newest present, oldest dropped
        self.assertEqual(cfg["url_history"][0], f"https://site{URL_HISTORY_MAX + 4}.com")
        self.assertNotIn("https://site0.com", cfg["url_history"])

    def test_blank_url_not_stored(self):
        # AC5
        cfg = {"url_history": []}
        add_url_to_history(cfg, "")
        add_url_to_history(cfg, "   ")
        self.assertEqual(cfg["url_history"], [])

    def test_whitespace_is_stripped_before_store(self):
        cfg = {"url_history": []}
        add_url_to_history(cfg, "  https://a.com  ")
        self.assertEqual(cfg["url_history"], ["https://a.com"])

    def test_tolerates_missing_key(self):
        cfg = {}
        add_url_to_history(cfg, "https://a.com")
        self.assertEqual(cfg["url_history"], ["https://a.com"])

    def test_tolerates_non_list_value(self):
        cfg = {"url_history": None}
        add_url_to_history(cfg, "https://a.com")
        self.assertEqual(cfg["url_history"], ["https://a.com"])

    def test_returns_the_list(self):
        cfg = {"url_history": []}
        result = add_url_to_history(cfg, "https://a.com")
        self.assertIs(result, cfg["url_history"])


class TestRemoveUrlFromHistory(unittest.TestCase):
    def test_remove_deletes_exact_entry(self):
        # AC4
        cfg = {"url_history": ["https://b.com", "https://a.com"]}
        remove_url_from_history(cfg, "https://a.com")
        self.assertEqual(cfg["url_history"], ["https://b.com"])

    def test_remove_absent_is_noop(self):
        cfg = {"url_history": ["https://b.com"]}
        remove_url_from_history(cfg, "https://missing.com")
        self.assertEqual(cfg["url_history"], ["https://b.com"])

    def test_remove_tolerates_missing_key(self):
        cfg = {}
        remove_url_from_history(cfg, "https://a.com")
        self.assertEqual(cfg["url_history"], [])

    def test_remove_tolerates_non_list_value(self):
        cfg = {"url_history": "nope"}
        remove_url_from_history(cfg, "https://a.com")
        self.assertEqual(cfg["url_history"], [])


if __name__ == "__main__":
    unittest.main()
