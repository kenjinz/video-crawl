"""Tests for durable per-category marker checkpoints."""

import pytest

import config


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
