from downloader import YtDlpDownloader


def _hook(d, pct):
    d._progress_hook({"status": "downloading", "_percent_str": f"{pct}%", "_speed_str": "1MiB/s"})


def test_without_callback_logs_every_ten_percent_as_before():
    lines = []
    d = YtDlpDownloader({}, lines.append)
    for p in (1.0, 5.0, 12.0, 25.5):
        _hook(d, p)
    assert lines == ["    1.0% at 1MiB/s", "    12.0% at 1MiB/s", "    25.5% at 1MiB/s"]


def test_with_callback_reports_whole_percent_changes_and_skips_percent_lines():
    lines, seen = [], []
    d = YtDlpDownloader({}, lines.append, on_percent=seen.append)
    for p in (1.2, 1.7, 2.1, 50.0):
        _hook(d, p)
    assert seen == [1.2, 2.1, 50.0] and lines == []
    d._progress_hook({"status": "finished", "filename": "x/a.mp4"})
    assert lines == ["    Finished: a.mp4"]


def test_percent_computed_from_byte_counts_when_available():
    seen = []
    d = YtDlpDownloader({}, lambda _m: None, on_percent=seen.append)
    d._progress_hook({"status": "downloading", "downloaded_bytes": 250, "total_bytes": 1000})
    d._progress_hook({"status": "downloading", "downloaded_bytes": 500,
                      "total_bytes_estimate": 1000, "_percent_str": "garbage"})
    assert seen == [25.0, 50.0]


def test_unusable_percent_reports_nothing_and_does_not_raise():
    lines, seen = [], []
    d = YtDlpDownloader({}, lines.append, on_percent=seen.append)
    d._progress_hook({"status": "downloading", "_percent_str": "Unknown%"})
    d._progress_hook({"status": "downloading"})
    assert seen == [] and lines == []
