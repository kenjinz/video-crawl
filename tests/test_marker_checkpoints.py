"""Tests for durable per-category marker checkpoints (AC 20).

The pure ``config.*`` tests are unchanged from the Tk version. The window-level
tests drive the MainWindow seams (``persist_marker_checkpoint``,
``load_marker_checkpoint``, ``remove_history_url``, ``bridge.marker_result``)
through the ``window`` fixture.
"""

from unittest import mock

import pytest

import config

URL = "https://example.com/video-category/a/"
CHECKPOINT = "[A] Alpha"


def complete_summary(**overrides):
    summary = {
        "matched": True,
        "reason": "matched",
        "failed": 0,
        "failures": [],
        "skipped": 0,
        "completed": 1,
        "total": 1,
        "checkpoint_candidate": CHECKPOINT,
    }
    summary.update(overrides)
    return summary


# ---------------------------------------------------------------------------
# AC 20 — checkpoint persistence through the MainWindow seams
# ---------------------------------------------------------------------------

def test_ac20_complete_run_persists_and_displays_candidate(window):
    window.config["marker_checkpoints"] = {}
    window.download_page.set_url_text(URL)

    assert window.persist_marker_checkpoint(URL, complete_summary())

    assert window.config["marker_checkpoints"][URL] == CHECKPOINT
    assert window.download_page.title_edit.text() == CHECKPOINT
    assert window.download_page.checkpoint_label.text() == (
        f"Saved checkpoint: {CHECKPOINT}")
    assert f"Saved checkpoint: {CHECKPOINT}" in window.activity_page.text()


@pytest.mark.parametrize("overrides", [
    {"failed": 1},
    {"completed": 0, "failed": 1, "checkpoint_candidate": ""},
    {"reason": "stopped"},
])
def test_ac20_unsafe_run_does_not_replace_checkpoint(window, overrides):
    window.config["marker_checkpoints"] = {URL: "[Old] Marker"}

    assert not window.persist_marker_checkpoint(
        URL, complete_summary(**overrides))

    assert window.config["marker_checkpoints"][URL] == "[Old] Marker"


def test_ac20_save_error_keeps_old_checkpoint_and_display(window, monkeypatch):
    window.config["marker_checkpoints"] = {URL: "[Old] Marker"}
    window.download_page.set_url_text(URL)
    window.download_page.display_checkpoint("[Old] Marker")
    monkeypatch.setattr(
        config, "save_config", mock.Mock(side_effect=OSError("disk full")))

    assert not window.persist_marker_checkpoint(
        URL, complete_summary(checkpoint_candidate="[New] Marker"))

    assert window.config["marker_checkpoints"][URL] == "[Old] Marker"
    assert window.download_page.title_edit.text() == "[Old] Marker"
    assert "could not be saved" in window.activity_page.text()


def test_ac20_load_marker_checkpoint_known_and_unknown(window):
    window.config["marker_checkpoints"] = {URL: CHECKPOINT}
    page = window.download_page

    page.set_url_text(URL)
    window.load_marker_checkpoint()
    assert page.title_edit.text() == CHECKPOINT

    page.set_url_text("https://other.example.com/video-category/b/")
    window.load_marker_checkpoint()
    assert page.title_edit.text() == ""


def test_ac20_marker_result_persists_with_url_and_summary(window):
    window.config["marker_checkpoints"] = {}
    window.download_page.set_url_text(URL)
    window.download_page.title_edit.setText("Episode")
    window.start_run()

    window.bridge.marker_result.emit(1, URL, complete_summary())

    assert window.config["marker_checkpoints"][URL] == CHECKPOINT


def test_ac20_saved_checkpoint_round_trips_through_disk(
        qtbot, fake_worker, sample_config):
    import copy
    import app as app_module

    # Real save_config/load_config under the temp-path isolation (no patched
    # save). MainWindow(config=None) loads config.json from disk itself.
    cfg = copy.deepcopy(sample_config)
    cfg["marker_checkpoints"] = {}
    config.save_config(cfg)

    win = app_module.MainWindow(config=None, worker=fake_worker)
    qtbot.addWidget(win)
    win.download_page.set_url_text(URL)
    assert win.persist_marker_checkpoint(URL, complete_summary())

    # Reopen without passing the old dict; the checkpoint comes from disk.
    reopened = app_module.MainWindow(config=None, worker=fake_worker)
    qtbot.addWidget(reopened)
    reopened.download_page.set_url_text(URL)
    reopened.load_marker_checkpoint()

    assert reopened.config["marker_checkpoints"][URL] == CHECKPOINT
    assert reopened.download_page.title_edit.text() == CHECKPOINT
    assert reopened.download_page.checkpoint_label.text() == (
        f"Saved checkpoint: {CHECKPOINT}")


# ---------------------------------------------------------------------------
# Pure config.* tests (unchanged)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            " Example.COM/video-category/AMV ",
            "https://example.com/video-category/AMV/",
        ),
        (
            "HTTP://Example.COM/video-category/AMV/page/12/#old",
            "http://example.com/video-category/AMV/",
        ),
        (
            "https://Example.COM/video-category/AMV?sort=New#top",
            "https://example.com/video-category/AMV/?sort=New",
        ),
        ("", ""),
        ("https://", ""),
    ],
)
def test_normalizes_category_url_for_checkpoint_lookup(raw, expected):
    assert config.normalize_marker_checkpoint_url(raw) == expected


def test_checkpoints_are_independent_and_store_full_labels():
    settings = {'marker_checkpoints': {}}
    config.set_marker_checkpoint(
        settings, 'https://example.com/video-category/a', '[Author A] Alpha')
    config.set_marker_checkpoint(
        settings, 'https://example.com/video-category/b/', '[Author B] Bravo')

    assert config.get_marker_checkpoint(
        settings, 'example.com/video-category/a/') == '[Author A] Alpha'
    assert config.get_marker_checkpoint(
        settings, 'https://EXAMPLE.com/video-category/b') == '[Author B] Bravo'


def test_missing_or_malformed_checkpoint_mapping_is_safe():
    assert config.DEFAULT_CONFIG['marker_checkpoints'] == {}
    assert config.get_marker_checkpoint(
        {}, 'https://example.com/video-category/a') == ''
    assert config.get_marker_checkpoint(
        {'marker_checkpoints': []},
        'https://example.com/video-category/a',
    ) == ''


def test_blank_checkpoint_input_is_not_stored():
    settings = {'marker_checkpoints': []}
    assert config.set_marker_checkpoint(settings, '', '[A] Alpha') == ''
    assert settings['marker_checkpoints'] == []
    assert config.set_marker_checkpoint(
        settings, 'https://example.com/video-category/a', '   ') == ''
    assert settings['marker_checkpoints'] == []


def test_valid_checkpoint_replaces_malformed_mapping():
    settings = {'marker_checkpoints': None}
    config.set_marker_checkpoint(
        settings, 'https://example.com/video-category/a', '[A] Alpha')
    assert settings['marker_checkpoints'] == {
        'https://example.com/video-category/a/': '[A] Alpha',
    }


def test_checkpoint_survives_config_file_round_trip(tmp_path, monkeypatch):
    config_path = tmp_path / 'config.json'
    monkeypatch.setattr(config, 'CONFIG_FILE', str(config_path))
    settings = dict(config.DEFAULT_CONFIG)
    config.set_marker_checkpoint(
        settings,
        'https://example.com/video-category/a',
        '[作者] Café Alpha',
    )

    config.save_config(settings)
    reloaded = config.load_config()

    assert config.get_marker_checkpoint(
        reloaded, 'https://example.com/video-category/a/'
    ) == '[作者] Café Alpha'


# --- download records (pasted file name -> card text, spec G7a) -------------

def test_record_downloads_and_lookup():
    import config as cfg
    conf = {}
    cfg.record_downloads(conf, "https://example-site.com/video-category/amv/page/3/",
                         [("rainy harbor", "[Mira Sol] Rainy Harbor")])
    assert cfg.recorded_card_text(
        conf, "https://example-site.com/video-category/amv/", "rainy harbor") == (
        "[Mira Sol] Rainy Harbor")
    assert cfg.recorded_card_text(conf, "https://example-site.com/video-category/amv/",
                                  "unknown") == ""
    assert cfg.recorded_card_text({}, "https://example-site.com/x/", "rainy harbor") == ""


def test_record_downloads_caps_per_url():
    import config as cfg
    conf = {}
    url = "https://example-site.com/video-category/amv/"
    cfg.record_downloads(conf, url, [(f"k{i}", f"t{i}") for i in range(5003)])
    records = conf["download_records"][cfg.normalize_marker_checkpoint_url(url)]
    assert len(records) == 5000
    assert "k0" not in records and "k5002" in records


def test_record_downloads_ignores_bad_input():
    import config as cfg
    conf = {"download_records": "corrupt"}
    cfg.record_downloads(conf, "not a url", [("a", "b")])
    cfg.record_downloads(conf, "https://example-site.com/x/", [("", "b"), ("a", "")])
    assert cfg.recorded_card_text(conf, "https://example-site.com/x/", "a") == ""


def test_load_drops_adguard_and_show_browser(tmp_path, monkeypatch):
    import json
    import config as cfg
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"adguard_extension_path": "C:/x", "show_browser": True,
                                "download_dir": "D:/dl"}), encoding="utf-8")
    monkeypatch.setattr(cfg, "CONFIG_FILE", str(path))
    loaded = cfg.load_config()
    assert "adguard_extension_path" not in loaded and "show_browser" not in loaded
    assert loaded["download_dir"] == "D:/dl"
