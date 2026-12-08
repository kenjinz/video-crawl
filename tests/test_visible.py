"""Visible-only tests, deselected by default (``pytest.ini``: ``-m "not visible"``).

These open a real platform window and run only in the owner-approved final
phase, with ``IDM_UI_VISIBLE=1``:

    pytest -m visible
"""

import os

import pytest
from qfluentwidgets import Theme, qconfig, setTheme

pytestmark = [
    pytest.mark.visible,
    pytest.mark.skipif(
        os.environ.get("IDM_UI_VISIBLE") != "1",
        reason="visible tests run only with IDM_UI_VISIBLE=1",
    ),
]


def test_visible_real_window_shows_three_nav_items(window):
    assert window.isVisible()
    items = window.navigationInterface.panel.items
    assert set(items) == {"downloadPage", "activityPage", "settingsPage"}


def test_visible_window_not_smaller_than_minimum(window):
    assert window.width() >= window.minimumWidth()
    assert window.height() >= window.minimumHeight()


def test_visible_theme_follows_forced_switch():
    setTheme(Theme.DARK)
    assert qconfig.theme == Theme.DARK
    setTheme(Theme.LIGHT)
    assert qconfig.theme == Theme.LIGHT
