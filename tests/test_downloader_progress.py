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
