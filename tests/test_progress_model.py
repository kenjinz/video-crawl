from ui import progress_model as pm
from ui.logic import MODE_RANGE, MODE_TITLE


def page(n, count, total=None, watched=0):
    return {"kind": "page", "page": n, "pages_total": total, "watched": watched,
            "videos": [{"id": (n, i), "title": f"T{n}.{i}"} for i in range(1, count + 1)]}


def vid(n, i, state):
    return {"kind": "video", "id": (n, i), "state": state}


def test_page_event_creates_expanded_group_of_queued_rows():
    m = pm.ProgressModel(); assert m.apply(page(1, 3, total=5)) == 1
    g = m.groups[0]
    assert [r.state for r in g.videos] == [pm.QUEUED] * 3 and g.expanded and m.has_rows


def test_percent_updates_active_row_and_done_sets_100():
    m = pm.ProgressModel(); m.apply(page(1, 2)); m.apply(vid(1, 1, "active"))
    m.apply({"kind": "percent", "id": (1, 1), "percent": 68.0})
    assert m.groups[0].videos[0].percent == 68.0
    m.apply(vid(1, 1, "done")); assert m.groups[0].videos[0].percent == 100.0


def test_percent_for_unknown_or_done_row_is_ignored():
    m = pm.ProgressModel(); m.apply(page(1, 1)); m.apply(vid(1, 1, "done"))
    assert m.apply({"kind": "percent", "id": (1, 1), "percent": 5.0}) is None
    assert m.apply({"kind": "percent", "id": (9, 9), "percent": 5.0}) is None
    assert m.groups[0].videos[0].percent == 100.0


def test_page_all_done_collapses_but_failure_keeps_it_open():
    m = pm.ProgressModel(); m.apply(page(1, 1)); m.apply(page(2, 2))
    m.apply(vid(1, 1, "done")); assert not m.groups[0].expanded
    m.apply(vid(2, 1, "failed")); m.apply(vid(2, 2, "done")); assert m.groups[1].expanded


def test_user_toggle_wins_over_auto_collapse():
    m = pm.ProgressModel(); m.apply(page(1, 1))
    m.toggle(1); m.toggle(1)          # user opened it again by hand
    m.apply(vid(1, 1, "done")); assert m.groups[0].expanded


def test_header_text_counts():
    m = pm.ProgressModel(); m.apply(page(2, 4, watched=2))
    m.apply(vid(2, 1, "done")); m.apply(vid(2, 2, "failed")); m.apply(vid(2, 3, "skipped"))
    assert m.header_text(m.groups[0]) == "Page 2   1/4 · 1 failed · 1 stopped · 2 watched skipped"
    m2 = pm.ProgressModel(); m2.apply(page(1, 1)); m2.apply(vid(1, 1, "done"))
    assert m2.header_text(m2.groups[0]) == "Page 1   1/1 ✓"


def test_status_text_by_mode():
    m = pm.ProgressModel(); m.apply(page(1, 2, total=5)); m.apply(page(3, 2, total=5))
    m.apply(vid(1, 1, "done"))
    assert m.status_text(MODE_RANGE) == "Page 3 of 5 · 1 of 4 downloaded"
    assert m.status_text(MODE_TITLE) == "1 of 4 downloaded"


def test_finish_turns_queued_and_active_into_stopped():
    m = pm.ProgressModel(); m.apply(page(1, 2)); m.apply(vid(1, 1, "active"))
    m.finish(); assert [r.state for r in m.groups[0].videos] == [pm.SKIPPED] * 2


def test_reset_and_malformed_events():
    m = pm.ProgressModel(); m.apply(page(1, 1)); m.reset(); assert not m.has_rows
    assert m.apply({"kind": "nonsense"}) is None and m.apply({}) is None


def test_fully_watched_page_advances_status_and_has_plain_header():
    m = pm.ProgressModel(); m.apply(page(1, 2, total=5)); m.apply(page(3, 0, total=5, watched=12))
    assert m.status_text(MODE_RANGE) == "Page 3 of 5 · 0 of 2 downloaded"
    g = m.groups[1]
    assert m.header_text(g) == "Page 3   0/0 · 12 watched skipped"
