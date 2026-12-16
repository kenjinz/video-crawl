"""Tests for ui.settings_page: save-on-edit with a live config (AC 25-28).

The page is built against a ``get_config`` lambda over a dict the test mutates
between edits, so the live-config merge (a URL or checkpoint written after the
page was built is kept) is exercised directly.
"""

import copy

import pytest
from PySide6.QtWidgets import QAbstractButton

import config
from ui import logic as L
from ui.settings_page import SettingsPage


def _sample(tmp_path):
    cfg = copy.deepcopy(config.DEFAULT_CONFIG)
    cfg.update({
        "download_dir": str(tmp_path / "downloads"),
        "chrome_user_data_dir": "C:\\chrome",
        "yt_dlp_format": "bv*[height<=720]+ba/b",
        "timeout_page_load": 12345,
        "timeout_between_videos": 678,
    })
    return cfg


@pytest.fixture
def make_settings(qtbot, tmp_path, monkeypatch):
    def _make(overrides=None):
        live = _sample(tmp_path)
        if overrides:
            for key, value in overrides.items():
                if isinstance(value, dict) and isinstance(live.get(key), dict):
                    live[key].update(value)
                else:
                    live[key] = value

        saved = []
        emitted = []
        monkeypatch.setattr(
            config, "save_config", lambda c: saved.append(copy.deepcopy(c)))
        page = SettingsPage(get_config=lambda: live)
        qtbot.addWidget(page)
        page.show()
        qtbot.wait(30)
        page.settings_saved.connect(lambda c: emitted.append(copy.deepcopy(c)))
        page._live = live
        page._saved = saved
        page._emitted = emitted
        return page

    return _make


@pytest.fixture
def settings(make_settings):
    return make_settings()


# ---------------------------------------------------------------------------
# AC 25 — fields show config; edit saves a live merge; no-change writes nothing
# ---------------------------------------------------------------------------

def test_ac25_fields_show_config_values(settings):
    page = settings
    live = page._live
    assert page.chrome_dir_edit.text() == live["chrome_user_data_dir"]
    assert page.ytdlp_format_edit.text() == live["yt_dlp_format"]
    assert page.timeout_page_edit.text() == str(live["timeout_page_load"])
    assert page.timeout_between_edit.text() == str(live["timeout_between_videos"])
    assert page.page_selector_edit.text() == (
        live["pagination"]["page_number_selector"])


def test_ac25_edit_saves_live_merge(settings):
    page = settings
    live = page._live
    # Non-field config written after the page was built (a URL, a checkpoint)
    # must be kept, not clobbered by the settings merge.
    live["url_history"] = ["https://example.com/"]
    live["marker_checkpoints"] = {"https://example.com/": "[A] Alpha"}

    page.ytdlp_format_edit.setText("bv*+ba")
    page.ytdlp_format_edit.editingFinished.emit()

    merged = page._saved[-1]
    assert merged["yt_dlp_format"] == "bv*+ba"
    assert merged["url_history"] == ["https://example.com/"]
    assert merged["marker_checkpoints"] == {"https://example.com/": "[A] Alpha"}
    assert page._emitted == [merged]
    # live is never mutated
    assert live["yt_dlp_format"] == "bv*[height<=720]+ba/b"


def test_ac25_no_change_writes_nothing(settings):
    page = settings
    page.ytdlp_format_edit.editingFinished.emit()
    assert page._saved == []
    assert page._emitted == []


def test_ac25_settings_saved_replaces_window_config_and_logs(window):
    old_config = window.config
    merged = dict(window.config)
    merged["timeout_page_load"] = 999
    window.settings_page.settings_saved.emit(merged)
    # The live config is replaced with the merged value (a dict may be copied
    # through the Qt signal, so compare values, not identity).
    assert window.config["timeout_page_load"] == 999
    assert window.config is not old_config
    assert "Settings saved." in window.activity_page.text()


# ---------------------------------------------------------------------------
# AC 26 — invalid timeout is rejected; fixing it saves
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", ["", "abc", "1.5", "-1"])
def test_ac26_invalid_timeout_rejected(settings, bad):
    page = settings
    page.timeout_page_edit.setText(bad)
    page.timeout_page_edit.editingFinished.emit()
    assert page.timeout_error.isVisible()
    assert page._saved == []


def test_ac26_fixing_timeout_hides_error_and_saves(settings):
    page = settings
    page.timeout_page_edit.setText("abc")
    page.timeout_page_edit.editingFinished.emit()
    assert page.timeout_error.isVisible()

    page.timeout_page_edit.setText("5000")
    page.timeout_page_edit.editingFinished.emit()
    assert not page.timeout_error.isVisible()
    assert page._saved[-1]["timeout_page_load"] == 5000


# ---------------------------------------------------------------------------
# AC 27 — blank yt-dlp format and blank/non-blank page selector
# ---------------------------------------------------------------------------

def test_ac27_blank_ytdlp_saves_default(settings):
    page = settings
    page.ytdlp_format_edit.setText("")
    page.ytdlp_format_edit.editingFinished.emit()
    assert page._saved[-1]["yt_dlp_format"] == L.DEFAULT_YTDLP_FORMAT


def test_ac27_blank_selector_keeps_existing(make_settings):
    page = make_settings({"pagination": {"page_number_selector": ".keep"}})
    page.page_selector_edit.setText("   ")
    page.ytdlp_format_edit.setText("bv*+ba")  # force a save to inspect the merge
    page.ytdlp_format_edit.editingFinished.emit()
    assert page._saved[-1]["pagination"]["page_number_selector"] == ".keep"
    assert page._saved[-1]["yt_dlp_format"] == "bv*+ba"


def test_ac27_nonblank_selector_replaces_and_strips(settings):
    page = settings
    page.page_selector_edit.setText("  .new  ")
    page.page_selector_edit.editingFinished.emit()
    assert page._saved[-1]["pagination"]["page_number_selector"] == ".new"


# ---------------------------------------------------------------------------
# AC 28 — folder buttons; save error keeps old config; no legacy buttons
# ---------------------------------------------------------------------------

def test_ac28_folder_button_saves_pick(settings, dialog_calls):
    page = settings
    dialog_calls.ask_directory_answer = "C:\\new-chrome"
    page.chrome_dir_button.click()
    assert page.chrome_dir_edit.text() == "C:\\new-chrome"
    assert page._saved[-1]["chrome_user_data_dir"] == "C:\\new-chrome"


def test_ac28_save_error_shows_error_bar_and_keeps_old_config(
        settings, dialog_calls, monkeypatch):
    page = settings

    def boom(c):
        raise OSError("read only")

    monkeypatch.setattr(config, "save_config", boom)
    page.ytdlp_format_edit.setText("bv*")
    page.ytdlp_format_edit.editingFinished.emit()

    bars = dialog_calls.by_name("show_error_bar")
    assert len(bars) == 1
    assert bars[0]["args"][1] == "Settings not saved"
    # old config is kept
    assert page._live["yt_dlp_format"] == "bv*[height<=720]+ba/b"
    assert page._emitted == []


def test_ac28_no_save_cancel_autodetect_buttons(window):
    for button in window.findChildren(QAbstractButton):
        assert button.text() not in ("Save", "Cancel", "Auto-Detect")


def test_no_adguard_field(settings):
    assert not hasattr(settings, "adguard_edit")
    assert not hasattr(settings, "adguard_button")
