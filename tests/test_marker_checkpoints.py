"""Tests for durable per-category marker checkpoints."""

import asyncio
from threading import get_ident
from unittest import mock

import pytest

import config
from app import App


class FakeVar:
    def __init__(self, value=''):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class ImmediateRoot:
    def after(self, _delay, callback):
        callback()


class FakeCombo:
    def __init__(self):
        self.bindings = {}
        self.options = {}

    def bind(self, event, callback):
        self.bindings[event] = callback

    def __setitem__(self, key, value):
        self.options[key] = value


def make_app(settings, url='https://example.com/video-category/a/'):
    app = App.__new__(App)
    app.config = settings
    app.root = ImmediateRoot()
    app._url_var = FakeVar(url)
    app._marker_title_var = FakeVar('stale')
    app._saved_checkpoint_var = FakeVar()
    app._log_message = mock.Mock()
    return app


def test_load_checkpoint_fills_entry_and_status():
    app = make_app({'marker_checkpoints': {
        'https://example.com/video-category/a/': '[A] Alpha',
    }})
    app._load_marker_checkpoint()
    assert app._marker_title_var.get() == '[A] Alpha'
    assert app._saved_checkpoint_var.get() == 'Saved checkpoint: [A] Alpha'


def test_checkpoint_loading_binds_url_selection_and_focus_out():
    app = App.__new__(App)
    app._url_combo = FakeCombo()
    app._bind_marker_checkpoint_events()
    assert set(app._url_combo.bindings) == {
        '<<ComboboxSelected>>', '<FocusOut>',
    }
    assert all(
        callback.__self__ is app
        for callback in app._url_combo.bindings.values()
    )


def test_unknown_url_clears_cross_category_title():
    app = make_app({'marker_checkpoints': {}})
    app._load_marker_checkpoint()
    assert app._marker_title_var.get() == ''
    assert app._saved_checkpoint_var.get() == (
        'Saved checkpoint: none for this URL')


def test_removing_url_history_clears_display_but_keeps_checkpoint(monkeypatch):
    url = 'https://example.com/video-category/a/'
    app = make_app({
        'url_history': [url],
        'marker_checkpoints': {url: '[A] Alpha'},
    }, url)
    app._url_combo = FakeCombo()
    monkeypatch.setattr('app.save_config', mock.Mock())

    app._remove_current_url()

    assert app.config['url_history'] == []
    assert app.config['marker_checkpoints'][url] == '[A] Alpha'
    assert app._url_var.get() == ''
    assert app._marker_title_var.get() == ''
    assert app._saved_checkpoint_var.get() == (
        'Saved checkpoint: none for this URL')


def complete_summary(**overrides):
    summary = {
        'matched': True,
        'reason': 'matched',
        'failed': 0,
        'failures': [],
        'skipped': 0,
        'completed': 1,
        'total': 1,
        'checkpoint_candidate': '[A] Alpha',
    }
    summary.update(overrides)
    return summary


def test_complete_run_persists_and_displays_candidate(monkeypatch):
    app = make_app({'marker_checkpoints': {}})
    save = mock.Mock()
    monkeypatch.setattr('app.save_config', save)

    assert app._persist_marker_checkpoint(
        app._url_var.get(), complete_summary())
    save.assert_called_once_with(app.config)
    assert config.get_marker_checkpoint(
        app.config, app._url_var.get()) == '[A] Alpha'
    assert app._marker_title_var.get() == '[A] Alpha'
    assert app._saved_checkpoint_var.get() == 'Saved checkpoint: [A] Alpha'


@pytest.mark.parametrize('overrides', [
    {'failed': 1},
    {'completed': 0, 'failed': 1, 'checkpoint_candidate': ''},
    {'reason': 'stopped'},
])
def test_unsafe_run_does_not_replace_checkpoint(monkeypatch, overrides):
    app = make_app({'marker_checkpoints': {
        'https://example.com/video-category/a/': '[Old] Marker',
    }})
    save = mock.Mock()
    monkeypatch.setattr('app.save_config', save)

    assert not app._persist_marker_checkpoint(
        app._url_var.get(), complete_summary(**overrides))
    save.assert_not_called()
    assert config.get_marker_checkpoint(
        app.config, app._url_var.get()) == '[Old] Marker'


def test_save_error_preserves_old_checkpoint_and_display(monkeypatch):
    app = make_app({'marker_checkpoints': {
        'https://example.com/video-category/a/': '[Old] Marker',
    }})
    app._display_marker_checkpoint('[Old] Marker')
    monkeypatch.setattr(
        'app.save_config', mock.Mock(side_effect=OSError('disk full')))

    assert not app._persist_marker_checkpoint(
        app._url_var.get(),
        complete_summary(checkpoint_candidate='[New] Marker'),
    )
    assert config.get_marker_checkpoint(
        app.config, app._url_var.get()) == '[Old] Marker'
    assert app._marker_title_var.get() == '[Old] Marker'
    assert app._saved_checkpoint_var.get() == (
        'Saved checkpoint: [Old] Marker')
    app._log_message.assert_called_once()
    assert 'could not be saved' in app._log_message.call_args.args[0]


@pytest.mark.asyncio
async def test_marker_flow_attempts_checkpoint_persistence(monkeypatch):
    app = make_app({'marker_checkpoints': {}})
    app._status_var = FakeVar()
    app._progress_var = FakeVar()
    app._persist_marker_checkpoint = mock.Mock(return_value=True)
    summary = complete_summary()

    class FakeMarkerDownloader:
        def __init__(self, _config, _log):
            pass

        async def run(self, _url, _title):
            return summary

    monkeypatch.setattr('app.MarkerRangeDownloader', FakeMarkerDownloader)
    await app._async_marker(app._url_var.get(), '[Old] Marker')

    app._persist_marker_checkpoint.assert_called_once_with(
        app._url_var.get(), summary)


@pytest.mark.asyncio
async def test_marker_flow_schedules_failure_warning_on_main_thread(monkeypatch):
    app = make_app({'marker_checkpoints': {}})
    app._status_var = FakeVar()
    app._progress_var = FakeVar()
    app._persist_marker_checkpoint = mock.Mock(return_value=True)
    callbacks = []
    app.root.after = lambda _delay, callback: callbacks.append(callback)
    failure = {
        'title': '[B] Bravo',
        'reason': 'Could not resolve a video URL',
        'url': 'https://example.com/video/bravo/',
    }
    summary = complete_summary(total=2, failed=1, failures=[failure])
    downloader = mock.Mock(run=mock.AsyncMock(return_value=summary))
    monkeypatch.setattr('app.MarkerRangeDownloader', mock.Mock(return_value=downloader))
    warnings = []

    def showwarning(title, message, **kwargs):
        warnings.append((get_ident(), message))

    monkeypatch.setattr('app.messagebox.showwarning', showwarning)
    main_thread = get_ident()

    def run_marker_worker():
        assert get_ident() != main_thread
        asyncio.run(app._async_marker(app._url_var.get(), '[Old] Marker'))

    await asyncio.to_thread(run_marker_worker)
    assert warnings == []
    for callback in callbacks:
        callback()

    ((warning_thread, message),) = warnings
    assert warning_thread == main_thread
    assert failure['title'] in message
    assert failure['reason'] in message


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


def test_partial_checkpoint_is_saved_and_restored_on_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'CONFIG_FILE', str(tmp_path / 'config.json'))
    url = 'https://example.com/video-category/a/'
    settings = dict(config.DEFAULT_CONFIG, marker_checkpoints={url: '[Old] Marker'})
    config.save_config(settings)
    app = make_app(config.load_config(), url)
    summary = complete_summary(
        total=2, failed=1, checkpoint_candidate='[B] Bravo',
        failures=[{
            'title': '[A] Alpha',
            'reason': 'Download failed',
            'url': 'https://example.com/video/alpha/',
        }],
    )

    assert app._persist_marker_checkpoint(url, summary)
    restarted_app = make_app(config.load_config(), url)
    restarted_app._load_marker_checkpoint()
    assert restarted_app._marker_title_var.get() == '[B] Bravo'
    assert restarted_app._saved_checkpoint_var.get() == 'Saved checkpoint: [B] Bravo'
