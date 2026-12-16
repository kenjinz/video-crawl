"""UI regression tests for the PySide6 + Fluent main window.

Every test builds the real MainWindow on the offscreen platform through the
``window`` fixture (a fake worker + recorded config save), then drives the
public seams. Nothing here starts a browser, contacts a site or downloads a
file. Acceptance criteria are tagged as ``AC n`` in names and docstrings.
"""

import asyncio
import copy
import threading

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QApplication, QPushButton
from qfluentwidgets import CaptionLabel, FluentWindow, SegmentedItem

import config
from ui import logic as L

URL = "https://example.com/video-category/a/"
OTHER_URL = "https://other.example.com/video-category/b/"
CHECKPOINT = "[A] Alpha"


def complete_summary(**overrides):
    """What MarkerRangeDownloader returns for a run that reached its marker."""
    s = {
        "matched": True, "reason": "matched", "completed": 2, "total": 2,
        "failed": 0, "failures": [], "skipped": 0,
        "checkpoint_candidate": CHECKPOINT,
    }
    s.update(overrides)
    return s


def _nav_widget(window, route_key):
    """The navigation item widget for a route key (AC 1)."""
    return window.navigationInterface.panel.widget(route_key)


def _layout_widgets(layout):
    """The widgets held directly by a QLayout."""
    return [layout.itemAt(i).widget() for i in range(layout.count())
            if layout.itemAt(i).widget() is not None]


def _inside(parent, child):
    """True when child's rectangle lies fully inside parent (AC 31)."""
    top_left = child.mapTo(parent, child.rect().topLeft())
    bottom_right = child.mapTo(parent, child.rect().bottomRight())
    return parent.rect().contains(top_left) and parent.rect().contains(bottom_right)


def _mode_segment(page, text):
    """The SegmentedItem of the mode switch with the given text (AC 2)."""
    for item in page.mode_switch.findChildren(SegmentedItem):
        if item.text() == text:
            return item
    return None


# ---------------------------------------------------------------------------
# AC 1 — window structure and navigation
# ---------------------------------------------------------------------------

def test_ac1_main_window_structure(window):
    assert isinstance(window, FluentWindow)
    import version
    assert window.windowTitle() == f"Video Auto-Downloader v{version.__version__}"

    panel = window.navigationInterface.panel
    assert set(panel.items) == {"downloadPage", "activityPage", "settingsPage"}
    assert panel.widget("downloadPage").text() == "Download"
    assert panel.widget("activityPage").text() == "Activity"
    assert panel.widget("settingsPage").text() == "Settings"

    top = _layout_widgets(panel.topLayout)
    bottom = _layout_widgets(panel.bottomLayout)
    assert panel.widget("downloadPage") in top
    assert panel.widget("activityPage") in top
    assert panel.widget("settingsPage") in bottom

    # Download page is current on open
    assert window.stackedWidget.currentWidget() is window.download_page


# ---------------------------------------------------------------------------
# AC 2 — mode switch shows the matching panel only
# ---------------------------------------------------------------------------

def test_ac2_mode_switch_toggles_panels(window):
    page = window.download_page
    assert page.mode() == L.MODE_TITLE
    assert page.title_panel.isVisible()
    assert not page.range_panel.isVisible()

    page.set_mode(L.MODE_RANGE)
    assert page.mode() == L.MODE_RANGE
    assert page.range_panel.isVisible()
    assert not page.title_panel.isVisible()

    page.set_mode(L.MODE_TITLE)
    assert page.mode() == L.MODE_TITLE
    assert page.title_panel.isVisible()
    assert not page.range_panel.isVisible()


def test_ac2_mode_segments_clickable(window, qtbot):
    page = window.download_page
    range_item = _mode_segment(page, "Page range")
    title_item = _mode_segment(page, "Up to title")
    assert range_item is not None and title_item is not None

    qtbot.mouseClick(range_item, Qt.LeftButton)
    assert page.mode() == L.MODE_RANGE
    assert page.range_panel.isVisible()
    assert not page.title_panel.isVisible()

    qtbot.mouseClick(title_item, Qt.LeftButton)
    assert page.mode() == L.MODE_TITLE
    assert page.title_panel.isVisible()
    assert not page.range_panel.isVisible()


# ---------------------------------------------------------------------------
# AC 3 — mode is not persisted
# ---------------------------------------------------------------------------

def test_ac3_mode_not_persisted(make_window):
    win = make_window()
    page = win.download_page
    page.set_url_text(URL)
    page.set_mode(L.MODE_RANGE)
    assert win.start_run() is True

    # No mode key is written, and a fresh window opens in title mode.
    assert "mode" not in win.config
    assert all("mode" not in c for c in win.save_config_calls)

    reopened = make_window(overrides=win.config)
    assert reopened.download_page.mode() == L.MODE_TITLE


# ---------------------------------------------------------------------------
# AC 4 — URL history and empty field
# ---------------------------------------------------------------------------

def test_ac4_url_combo_lists_history_and_field_starts_empty(window):
    page = window.download_page
    combo = page.url_combo
    assert combo.count() == len(window.config["url_history"])
    items = [combo.itemText(i) for i in range(combo.count())]
    assert items == window.config["url_history"]
    assert page.url_text() == ""


# ---------------------------------------------------------------------------
# AC 5 — removing a history entry
# ---------------------------------------------------------------------------

def test_ac5_remove_current_url_via_connected_signal(window):
    page = window.download_page
    window.config["marker_checkpoints"][URL] = CHECKPOINT
    page.set_url_text(URL)
    page.display_checkpoint(CHECKPOINT)

    # The documented ✕ seam, delivered to the window handler.
    page.request_remove_history(URL)

    assert window.config["url_history"] == [OTHER_URL]
    assert window.save_config_calls[-1]["url_history"] == [OTHER_URL]
    assert window.config["marker_checkpoints"][URL] == CHECKPOINT
    assert page.url_text() == ""
    assert page.title_edit.text() == ""
    assert page.checkpoint_label.text() == L.NO_CHECKPOINT_TEXT
    assert page.url_combo.count() == 1


def test_ac5_remove_last_history_entry_leaves_empty_dropdown(window):
    page = window.download_page
    window.config["url_history"] = [URL]
    page.set_history([URL])
    page.set_url_text(URL)

    page.request_remove_history(URL)

    assert window.config["url_history"] == []
    assert page.url_combo.count() == 0


def test_ac5_remove_other_url_leaves_field_alone(window):
    page = window.download_page
    page.set_url_text(URL)
    page.display_checkpoint(CHECKPOINT)

    page.request_remove_history(OTHER_URL)

    assert window.config["url_history"] == [URL]
    assert window.save_config_calls[-1]["url_history"] == [URL]
    assert page.url_text() == URL
    assert page.title_edit.text() == CHECKPOINT


# ---------------------------------------------------------------------------
# AC 6 — checkpoint loads on pick / Enter / focus-out
# ---------------------------------------------------------------------------

def test_ac6_load_marker_checkpoint_known_and_unknown(window):
    page = window.download_page
    window.config["marker_checkpoints"][URL] = CHECKPOINT

    page.set_url_text(URL)
    window.load_marker_checkpoint()
    assert page.title_edit.text() == CHECKPOINT
    assert page.checkpoint_label.text() == f"Saved checkpoint: {CHECKPOINT}"

    page.set_url_text(OTHER_URL)
    window.load_marker_checkpoint()
    assert page.title_edit.text() == ""
    assert page.checkpoint_label.text() == L.NO_CHECKPOINT_TEXT


def test_ac6_enter_commits_url_and_loads_checkpoint(window, qtbot):
    page = window.download_page
    window.config["marker_checkpoints"][URL] = CHECKPOINT
    page.set_url_text(URL)

    qtbot.keyClick(page.url_combo, Qt.Key.Key_Return)

    assert page.title_edit.text() == CHECKPOINT
    assert page.checkpoint_label.text() == f"Saved checkpoint: {CHECKPOINT}"


def test_ac6_focus_out_commits_url_and_loads_checkpoint(window):
    page = window.download_page
    window.config["marker_checkpoints"][URL] = CHECKPOINT
    page.set_url_text(URL)

    QApplication.sendEvent(page.url_combo, QFocusEvent(QEvent.Type.FocusOut))

    assert page.title_edit.text() == CHECKPOINT
    assert page.checkpoint_label.text() == f"Saved checkpoint: {CHECKPOINT}"


def _item_url(view, index):
    """The URL text of a dropdown row item (read from its label)."""
    from PySide6.QtWidgets import QLabel
    row = view.itemWidget(view.item(index))
    labels = row.findChildren(QLabel)
    return labels[0].text() if labels else ""


def test_ac6_saved_row_selection_loads_checkpoint(window, qtbot):
    # Open the real history popup and click a saved URL row. A revert of the
    # RoundMenu constructor (RoundMenu(self) instead of RoundMenu(parent=self))
    # would raise here, so this also guards B1.
    page = window.download_page
    window.config["marker_checkpoints"][URL] = CHECKPOINT

    combo = page.url_combo
    qtbot.mouseClick(combo.dropButton, Qt.LeftButton)
    qtbot.waitUntil(lambda: combo.dropMenu is not None, timeout=2000)
    view = combo.dropMenu.view

    row_index = next(
        i for i in range(view.count()) if _item_url(view, i) == URL)
    qtbot.mouseClick(
        view.viewport(), Qt.LeftButton,
        pos=view.visualItemRect(view.item(row_index)).center())

    assert page.title_edit.text() == CHECKPOINT
    assert page.checkpoint_label.text() == f"Saved checkpoint: {CHECKPOINT}"

def test_ac7_save_to_starts_as_download_dir(window):
    assert window.download_page.download_dir() == window.config["download_dir"]


def test_ac7_folder_button_saves_pick(window, dialog_calls):
    page = window.download_page
    dialog_calls.ask_directory_answer = "C:\\Videos2"
    page.save_to_button.click()
    assert page.download_dir() == "C:\\Videos2"
    assert window.config["download_dir"] == "C:\\Videos2"
    assert window.save_config_calls


def test_ac7_folder_button_empty_changes_nothing(window, dialog_calls):
    page = window.download_page
    before = page.download_dir()
    dialog_calls.ask_directory_answer = ""
    page.save_to_button.click()
    assert page.download_dir() == before
    assert window.save_config_calls == []


# ---------------------------------------------------------------------------
# AC 8 / AC 9 — inline warnings instead of modal boxes
# ---------------------------------------------------------------------------

def test_ac8_empty_url_warns_without_worker_or_dialog(window, dialog_calls):
    page = window.download_page
    page.set_url_text("")
    assert window.start_run() is False
    assert page.url_warning.isVisible()
    assert page.url_warning.text() == L.URL_MISSING_TEXT
    assert not window.worker.start_marker.called
    assert not window.worker.start_page_range.called
    assert dialog_calls == []

    # Typing in the field hides the warning (a user edit, not set_url_text).
    page.url_combo.textEdited.emit("x")
    assert not page.url_warning.isVisible()


def test_ac9_blank_title_warns_without_worker_or_dialog(window, dialog_calls):
    page = window.download_page
    page.set_url_text(URL)
    page.set_mode(L.MODE_TITLE)
    page.title_edit.setText("")
    assert window.start_run() is False
    assert page.title_warning.isVisible()
    assert page.title_warning.text() == L.TITLE_MISSING_TEXT
    assert not window.worker.start_marker.called
    assert dialog_calls == []


# ---------------------------------------------------------------------------
# AC 10 — valid title run
# ---------------------------------------------------------------------------

def test_ac10_valid_title_run(window):
    page = window.download_page
    page.set_url_text("example.com/a/")
    page.title_edit.setText("Episode")
    page.set_download_dir("C:\\Downloads\\Videos2")

    assert window.start_run() is True

    assert page.url_text() == "https://example.com/a/"
    assert window.config["url_history"][0] == "https://example.com/a/"
    assert window.config["download_dir"] == "C:\\Downloads\\Videos2"
    assert window.save_config_calls
    assert window.ensure_download_dir_calls
    window.worker.start_marker.assert_called_once_with(
        1, "https://example.com/a/", "Episode", window.config, exact=True)
    assert page.status() == L.STAGE_SEARCHING_TITLE
    assert page.action_button.text() == "Stop"
    assert page.progress_bar.isVisible()
    assert page.result() == ""


# ---------------------------------------------------------------------------
# AC 11 — range run maps From/To to pagination
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("from_page,to_page,enabled", [
    (1, 1, False),
    (1, 3, True),
    (2, 2, True),
])
def test_ac11_range_run_maps_pagination(window, from_page, to_page, enabled):
    page = window.download_page
    page.set_url_text(URL)
    page.set_mode(L.MODE_RANGE)
    page.set_page_range(from_page, to_page)

    assert window.start_run() is True

    assert window.config["pagination"]["enabled"] is enabled
    assert window.config["pagination"]["start_page"] == from_page
    assert window.config["pagination"]["end_page"] == to_page
    assert window.config["pagination"]["page_number_selector"] == (
        config.DEFAULT_CONFIG["pagination"]["page_number_selector"])
    window.worker.start_page_range.assert_called_once()
    assert page.status() == L.STAGE_OPENING_BROWSER


# ---------------------------------------------------------------------------
# AC 12 — From/To spin boxes
# ---------------------------------------------------------------------------

def test_ac12_spin_boxes_minimum_and_tracking(window):
    page = window.download_page
    assert page.from_spin.minimum() == 1
    assert page.to_spin.minimum() == 1

    page.set_page_range(1, 3)
    assert page.page_range() == (1, 3)

    # Raising From above To raises To to match.
    page.from_spin.setValue(5)
    assert page.page_range() == (5, 5)

    # To cannot go below From.
    page.to_spin.setValue(2)
    assert page.page_range() == (5, 5)


def test_ac12_initial_values_come_from_config_clamped(make_window):
    win = make_window({"pagination": {"start_page": 2, "end_page": 2}})
    page = win.download_page
    assert page.page_range() == (2, 2)


# ---------------------------------------------------------------------------
# AC 13 — one run at a time
# ---------------------------------------------------------------------------

def test_ac13_one_run_at_a_time(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    assert window.start_run() is True
    assert window.current_run is not None
    assert page.action_button.text() == "Stop"

    window.worker.start_marker.reset_mock()
    assert window.start_run() is False
    window.worker.start_marker.assert_not_called()


def test_action_button_starts_and_stops_via_click(window, qtbot):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")

    qtbot.mouseClick(page.action_button, Qt.LeftButton)
    assert page.action_button.text() == "Stop"
    window.worker.start_marker.assert_called_once()

    qtbot.mouseClick(page.action_button, Qt.LeftButton)  # Stop, not start again
    window.worker.request_stop.assert_called_once()
    window.worker.start_marker.assert_called_once()


# ---------------------------------------------------------------------------
# AC 14 — stop status
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("sent,status", [
    (True, L.STOP_REQUESTED),
    (False, L.STOP_NOT_SENT),
])
def test_ac14_stop_status_and_disabled_until_finished(window, sent, status):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    window.worker.request_stop.return_value = sent
    window.stop_run()
    assert page.status() == status
    assert not page.action_button.isEnabled()

    window.bridge.finished.emit(1)
    assert page.action_button.isEnabled()


# ---------------------------------------------------------------------------
# AC 15 — bridge.stage applies to the current run only
# ---------------------------------------------------------------------------

def test_ac15_stage_applies_to_current_run_only(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    window.bridge.stage.emit(999, L.STAGE_WORKING_ON_PAGE)
    assert page.status() == L.STAGE_SEARCHING_TITLE

    window.bridge.stage.emit(1, L.STAGE_WORKING_ON_PAGE)
    assert page.status() == L.STAGE_WORKING_ON_PAGE

    # After a stop request, further stages are ignored.
    window.worker.request_stop.return_value = True
    window.stop_run()
    assert page.status() == L.STOP_REQUESTED
    window.bridge.stage.emit(1, L.STAGE_DOWNLOADING)
    assert page.status() == L.STOP_REQUESTED


def test_ac15_stage_ignored_once_downloading(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    window.current_run.downloading = True
    window.bridge.stage.emit(1, L.STAGE_DOWNLOADING)
    assert page.status() == L.STAGE_SEARCHING_TITLE


# ---------------------------------------------------------------------------
# AC 16 — downloading stages arrive through log()
# ---------------------------------------------------------------------------

def test_ac16_title_run_marker_matched_sets_downloading(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    window.log("Marker matched: 'X'. Downloading 3 video(s).")
    assert page.status() == L.STAGE_DOWNLOADING_NEWER
    assert window.current_run.downloading is True


def test_ac16_range_run_video_started_sets_downloading(window):
    page = window.download_page
    page.set_url_text(URL)
    page.set_mode(L.MODE_RANGE)
    window.start_run()

    window.log("\n--- Video 1/3 ---")
    assert page.status() == L.STAGE_DOWNLOADING
    assert window.current_run.downloading is True


# ---------------------------------------------------------------------------
# AC 17 — finished resets the page
# ---------------------------------------------------------------------------

def test_ac17_finished_no_result(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    window.bridge.finished.emit(1)

    assert page.status() == L.STAGE_READY
    assert page.action_button.text() == "Download"
    assert page.action_button.isEnabled()
    assert not page.progress_bar.isVisible()
    assert window.current_run is None
    assert page.result() == L.NO_RESULT_TEXT


# ---------------------------------------------------------------------------
# AC 19 — marker result persists the checkpoint and warns on failures
# ---------------------------------------------------------------------------

def test_ac19_marker_result_persists_and_sets_result(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    summary = complete_summary(completed=2, total=2)
    window.bridge.marker_result.emit(1, URL, summary)

    assert window.config["marker_checkpoints"][URL] == CHECKPOINT
    assert page.result() == "Finished: 2 downloaded, 0 failed, 0 skipped"


def test_ac19_marker_failures_show_warning_box_once(window, dialog_calls):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    failure = {"title": "[B] Bravo", "reason": "Could not resolve a video URL"}
    summary = complete_summary(completed=1, failed=1, total=2,
                               failures=[failure])
    window.bridge.marker_result.emit(1, URL, summary)

    boxes = dialog_calls.by_name("show_warning_box")
    assert len(boxes) == 1
    assert boxes[0]["args"][1] == "Video downloads failed"
    assert "These videos failed after five retries." in boxes[0]["args"][2]
    assert "[B] Bravo — Could not resolve a video URL" in boxes[0]["args"][2]
    # The run is complete (total == completed + failed), so the checkpoint is
    # saved and the note appears.
    assert "saved checkpoint" in boxes[0]["args"][2]


def test_ac19_marker_warning_delivered_on_gui_thread_from_worker(
        window, dialog_calls, qtbot):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    failure = {"title": "[B] Bravo", "reason": "Could not resolve a video URL"}
    summary = complete_summary(completed=1, failed=1, total=2,
                               failures=[failure])

    def emit_from_worker():
        window.bridge.marker_result.emit(1, URL, summary)

    thread = threading.Thread(target=emit_from_worker, daemon=True)
    thread.start()
    thread.join()

    # The queued delivery shows the warning box on the GUI thread.
    qtbot.waitUntil(
        lambda: bool(dialog_calls.by_name("show_warning_box")), timeout=2000)
    boxes = dialog_calls.by_name("show_warning_box")
    assert len(boxes) == 1
    assert boxes[0]["args"][1] == "Video downloads failed"
    assert boxes[0]["thread"] == threading.get_ident()


# ---------------------------------------------------------------------------
# AC 21 — Activity transcript
# ---------------------------------------------------------------------------

def test_ac21_activity_notice_log_and_clear(window):
    act = window.activity_page
    assert act.text().splitlines()[0] == L.RESPONSIBLE_USE_NOTICE
    assert act.log_view.isReadOnly()

    window.log("second line")
    assert act.text().splitlines()[-1] == "second line"

    act.clear()
    assert act.text() == ""


def test_ac21_activity_overflows_scrolls_and_clears_via_button(window, qtbot):
    act = window.activity_page
    for i in range(100):
        window.log(f"line {i}")

    qtbot.wait(50)
    scrollbar = act.log_view.verticalScrollBar()
    assert scrollbar.maximum() > 0
    assert scrollbar.value() == scrollbar.maximum()  # scrolled to the end
    assert act.text().splitlines()[-1] == "line 99"  # ordering kept

    qtbot.mouseClick(act.clear_button, Qt.LeftButton)
    assert act.text() == ""


# ---------------------------------------------------------------------------
# AC 22 — problem lines show an error bar and set last_problem
# ---------------------------------------------------------------------------

def test_ac22_problem_line_shows_error_bar(window, dialog_calls):
    window.log("ERROR: boom\nsecond line")
    assert window.last_problem == "ERROR: boom"

    bars = dialog_calls.by_name("show_error_bar")
    assert len(bars) == 1
    assert bars[0]["args"][2] == "ERROR: boom"

    # A non-problem line does not change it.
    window.log("video ERROR not found")
    assert window.last_problem == "ERROR: boom"
    assert len(dialog_calls.by_name("show_error_bar")) == 1


def test_ac22_only_one_error_bar_open_at_a_time(window, dialog_calls):
    window.log("ERROR: first")
    window.log("ERROR: second")
    bars = dialog_calls.by_name("show_error_bar")
    assert len(bars) == 2
    bars[0]["result"].close.assert_called_once()
    assert window.last_problem == "ERROR: second"


def test_ac22_new_run_clears_last_problem_and_closes_bar(window, dialog_calls):
    page = window.download_page
    window.log("ERROR: before run")
    bars = dialog_calls.by_name("show_error_bar")
    assert window.last_problem == "ERROR: before run"

    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    assert window.start_run() is True

    assert window.last_problem == ""
    bars[0]["result"].close.assert_called_once()


# ---------------------------------------------------------------------------
# Download records: a pasted file name can later find its card (spec G7a)
# ---------------------------------------------------------------------------

def test_marker_result_records_downloads(window):
    from marker_range import loose_key
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    summary = complete_summary(completed=1, total=1)
    summary["downloads"] = [{"filename": "Rainy Harbor.mp4",
                             "card_text": "[Mira Sol] Rainy Harbor"}]
    window.bridge.marker_result.emit(1, URL, summary)

    assert config.recorded_card_text(window.config, URL, loose_key(
        "Rainy Harbor.mp4")) == "[Mira Sol] Rainy Harbor"
    assert window.save_config_calls


def test_page_range_result_records_downloads(window):
    from marker_range import loose_key
    page = window.download_page
    page.set_url_text(URL)
    page.set_mode(L.MODE_RANGE)
    window.start_run()

    results = {"page_url": URL, "downloaded": ["u"], "failed": [], "skipped": [],
               "videos_found": 1, "pages_processed": 1,
               "downloads": [{"filename": "Tin Roof.mp4", "card_text": "Tin Roof"}]}
    window.bridge.download_result.emit(1, results)

    assert config.recorded_card_text(window.config, URL, loose_key(
        "Tin Roof.mp4")) == "Tin Roof"


def _range_results(candidate):
    return {"page_url": URL, "downloaded": ["u"], "failed": [], "skipped": [],
            "videos_found": 1, "pages_processed": 1, "downloads": [],
            "checkpoint_candidate": candidate}


def test_complete_page_range_saves_checkpoint(window):
    page = window.download_page
    page.set_url_text(URL)
    page.set_mode(L.MODE_RANGE)
    window.start_run()

    window.bridge.download_result.emit(1, _range_results("Rainy Harbor"))

    assert window.config["marker_checkpoints"][URL] == "Rainy Harbor"
    assert window.save_config_calls
    assert page.checkpoint_label.text() == "Saved checkpoint: Rainy Harbor"
    assert "Saved checkpoint: Rainy Harbor" in window.activity_page.text()


def test_page_range_without_candidate_keeps_checkpoint(window):
    window.config["marker_checkpoints"][URL] = CHECKPOINT
    page = window.download_page
    page.set_url_text(URL)
    page.set_mode(L.MODE_RANGE)
    window.start_run()

    window.bridge.download_result.emit(1, _range_results(""))

    assert window.config["marker_checkpoints"][URL] == CHECKPOINT


def test_first_run_no_longer_touches_adguard(make_window):
    win = make_window()
    assert "AdGuard" not in win.activity_page.text()


# ---------------------------------------------------------------------------
# AC 30 — no legacy widget copy; one text push button on Download
# ---------------------------------------------------------------------------

FORBIDDEN_WIDGET_WORDS = ("Details", "Start download all", "Enable pagination",
                          "Remove", "Browse")


def test_ac30_no_forbidden_widget_text(window):
    offenders = []
    for widget in window.findChildren(QPushButton):
        text = widget.text()
        for word in FORBIDDEN_WIDGET_WORDS:
            if word in text:
                offenders.append((widget.objectName(), text))
    for widget in window.download_page.findChildren(QPushButton):
        text = widget.text()
        for word in FORBIDDEN_WIDGET_WORDS:
            if word in text:
                offenders.append((widget.objectName(), text))
    assert offenders == []


def _descendant_of(widget, ancestor):
    parent = widget.parent()
    while parent is not None:
        if parent is ancestor:
            return True
        parent = parent.parent()
    return False


def test_ac30_download_page_has_one_text_push_button(window):
    page = window.download_page
    # The mode switch segments are SegmentedItems (QPushButton subclasses);
    # they are the mode switch, not action buttons, so they are excluded.
    buttons = [w for w in page.findChildren(QPushButton)
               if w.text() and not _descendant_of(w, page.mode_switch)]
    # The Download action and the optional Sign in button are the page's only
    # text push buttons.
    assert {b.objectName() for b in buttons} == {"actionButton", "signInButton"}


# ---------------------------------------------------------------------------
# AC 31 — every Download-page control fits at minimum size
# ---------------------------------------------------------------------------

_ALWAYS_VISIBLE = ("url_combo", "save_to_edit", "save_to_button", "mode_switch",
                   "status_label", "action_button", "result_label",
                   "progress_view")
_TITLE_VISIBLE = ("title_panel", "title_edit", "checkpoint_label")
_RANGE_VISIBLE = ("range_panel", "from_spin", "to_spin")


def _assert_visible_inside(window, names, context):
    page = window.download_page
    for name in names:
        widget = getattr(page, name)
        assert widget.isVisible(), f"{name} not visible {context}"
        assert _inside(window, widget), f"{name} outside window {context}"
        container = widget.parentWidget()
        if container is not None:
            assert _inside(container, widget), (
                f"{name} clipped by its container {context}")


def test_ac31_download_controls_fit_at_minimum_size(window, qtbot):
    page = window.download_page
    window.resize(window.minimumSize())
    qtbot.wait(100)

    _assert_visible_inside(window, _ALWAYS_VISIBLE, "title idle")
    _assert_visible_inside(window, _TITLE_VISIBLE, "title idle")

    page.set_mode(L.MODE_RANGE)
    qtbot.wait(50)
    _assert_visible_inside(window, _ALWAYS_VISIBLE, "range idle")
    _assert_visible_inside(window, _RANGE_VISIBLE, "range idle")

    page.set_mode(L.MODE_TITLE)
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()
    qtbot.wait(50)
    _assert_visible_inside(window, _ALWAYS_VISIBLE, "title running")
    _assert_visible_inside(window, _TITLE_VISIBLE, "title running")
    _assert_visible_inside(window, ("progress_bar",), "title running")

    # Running range mode too.
    window.bridge.finished.emit(1)
    page.set_mode(L.MODE_RANGE)
    page.set_url_text(URL)
    window.start_run()
    qtbot.wait(50)
    _assert_visible_inside(window, _ALWAYS_VISIBLE, "range running")
    _assert_visible_inside(window, _RANGE_VISIBLE, "range running")
    _assert_visible_inside(window, ("progress_bar",), "range running")


# ---------------------------------------------------------------------------
# AC 44 — closing during a run stops the worker
# ---------------------------------------------------------------------------

def test_ac44_close_during_run_requests_stop_and_closes(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    window.start_run()

    window.worker.request_stop.reset_mock()
    window.close()
    window.worker.request_stop.assert_called_once()
    assert not window.isVisible()


# ---------------------------------------------------------------------------
# Regression tests for implementer-owned fixes (may fail until they land)
# ---------------------------------------------------------------------------

def test_m4_existing_range_above_999_loads_and_runs_unchanged(make_window):
    # M4 regression: a persisted range above the old 999 cap must load and
    # start a run with the same page numbers, not be silently truncated.
    win = make_window({"pagination": {"start_page": 1000, "end_page": 2000}})
    page = win.download_page
    assert page.page_range() == (1000, 2000)

    page.set_url_text(URL)
    page.set_mode(L.MODE_RANGE)
    assert win.start_run() is True
    assert win.config["pagination"]["start_page"] == 1000
    assert win.config["pagination"]["end_page"] == 2000


def test_m4_theme_follows_system_scheme_changes(window):
    # m4 regression: the open window maps Qt's system scheme signal to the
    # resolved Fluent theme in both directions, without a native window.
    from PySide6.QtGui import QGuiApplication
    from qfluentwidgets import Theme, qconfig

    hints = QGuiApplication.styleHints()
    changed = getattr(hints, "colorSchemeChanged", None)
    assert changed is not None

    changed.emit(Qt.ColorScheme.Dark)
    assert qconfig.theme == Theme.DARK

    changed.emit(Qt.ColorScheme.Light)
    assert qconfig.theme == Theme.LIGHT


def test_real_worker_delivers_to_mainwindow_on_gui_thread(
        qtbot, sample_config, monkeypatch):
    # m8: a real DownloadWorker with a fake backend, driven through a real
    # offscreen MainWindow, delivers its own log to the GUI-thread receiver.
    # The window logs its startup notice and checkpoint save itself, so this
    # asserts specifically on the worker's "scanning" message — a disconnected
    # bridge.log would leave only the window's own (GUI-thread) logs.
    import app as app_module
    from ui import worker_bridge as wb

    class RecordingWindow(app_module.MainWindow):
        def __init__(self, *args, **kwargs):
            self.log_records = []
            super().__init__(*args, **kwargs)

        def log(self, message):
            self.log_records.append((message, threading.get_ident()))
            super().log(message)

    class FakeMarker:
        def __init__(self, config, log, on_progress=None):
            self._log = log

        async def run(self, url, title, exact=True):
            self._log("scanning")
            await asyncio.sleep(0.01)
            return complete_summary()

    monkeypatch.setattr(wb, "MarkerRangeDownloader", FakeMarker)

    worker = wb.DownloadWorker()
    win = RecordingWindow(
        config=copy.deepcopy(sample_config), worker=worker)
    qtbot.addWidget(win)
    win.show()
    win.download_page.set_url_text(URL)
    win.download_page.title_edit.setText("Episode")

    with qtbot.waitSignal(worker.bridge.finished, timeout=5000):
        win.start_run()

    gui_thread = threading.get_ident()
    scanning = [record for record in win.log_records
                if "scanning" in str(record[0])]
    assert scanning, "the worker's 'scanning' message never reached the window"
    assert all(thread == gui_thread for _, thread in scanning), (
        f"worker log delivered off the GUI thread: {scanning}")
    assert win.config["marker_checkpoints"][URL] == CHECKPOINT


# ---------------------------------------------------------------------------
# Exact title checkbox (filename matching)
# ---------------------------------------------------------------------------

_TITLE_HINT = "Newer videos only. The matching title is skipped."


def test_exact_title_checked_by_default(window):
    page = window.download_page
    assert page.exact_title() is True
    assert page.exact_title_check.text() == "Exact title"
    assert page._title_hint.text() == _TITLE_HINT


def test_unticking_exact_title_changes_hint(window):
    page = window.download_page
    page.exact_title_check.setChecked(False)
    assert page.exact_title() is False
    assert page._title_hint.text() == L.FILENAME_MATCH_HINT
    page.exact_title_check.setChecked(True)
    assert page._title_hint.text() == _TITLE_HINT


def test_title_run_passes_exact_flag(window):
    page = window.download_page
    page.set_url_text("example.com/a/")
    page.title_edit.setText("Author - Episode.mp4")
    page.exact_title_check.setChecked(False)

    assert window.start_run() is True

    window.worker.start_marker.assert_called_once_with(
        1, "https://example.com/a/", "Author - Episode.mp4", window.config,
        exact=False)


def test_exact_title_not_persisted(window):
    window.download_page.exact_title_check.setChecked(False)
    assert not any("exact" in key for key in window.config)


# ---------------------------------------------------------------------------
# Dedicated site sign-in (plan item 2)
# ---------------------------------------------------------------------------
#
# The Download page gains a "Sign in" button and a "Use saved sign-in" checkbox
# beside the URL.  Manual sign-in is enabled by a valid URL alone, independent
# of range/title validation, and never starts a download run.

def test_signin_controls_exist_on_download_page(window):
    page = window.download_page
    assert page.sign_in_button is not None
    assert page.sign_in_button.text() == "Sign in…"
    assert page.use_sign_in_check is not None
    assert page.use_sign_in_check.text() == "Saved sign-in"
    assert page.sign_in_button.toolTip() == ""
    page.set_url_text(URL)
    window._refresh_sign_in()
    assert page.use_sign_in_check.text() == "Saved sign-in"
    assert page.use_sign_in_check.toolTip() == (
        "Use saved sign-in for https://example.com")


def test_no_sign_in_hint_paragraph(window):
    page = window.download_page
    assert not hasattr(page, "sign_in_hint")
    for label in page.findChildren(CaptionLabel):
        assert "never your everyday Chrome" not in label.text()


def test_sign_in_link_emits_signal_without_opening_a_url(
        window, qtbot, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        lambda url: opened.append(url) or True)
    page = window.download_page
    page.set_url_text(URL)
    window._refresh_sign_in()
    with qtbot.waitSignal(page.sign_in_clicked, timeout=500):
        page.sign_in_button.click()
    assert opened == []


def test_sign_in_note_hidden_when_empty_and_cleared_on_untick(window):
    page = window.download_page
    page.set_url_text(URL)
    window._refresh_sign_in()
    assert page.sign_in_note.isHidden()
    page.set_sign_in_note("something")
    assert not page.sign_in_note.isHidden()
    page.use_sign_in_check.setChecked(True)
    page.use_sign_in_check.setChecked(False)
    assert page.sign_in_note.text() == ""
    assert page.sign_in_note.isHidden()


def test_failed_signin_note_points_to_activity(window):
    page = window.download_page
    page.set_url_text(URL)
    window._refresh_sign_in()
    page.sign_in_button.click()
    window._on_signin_result(window._signin_run_id, False)
    assert page.sign_in_note.text() == L.SIGN_IN_FAILED_TEXT


def test_signin_starts_with_valid_url_even_without_title(window):
    page = window.download_page
    page.set_url_text(URL)
    window._refresh_sign_in()              # the window pushes the URL's origin
    page.title_edit.setText("")            # no title, no range: still signable
    page.sign_in_button.click()
    window.worker.start_signin.assert_called_once()
    window.worker.start_marker.assert_not_called()
    window.worker.start_page_range.assert_not_called()


def test_signin_requires_a_valid_url(window):
    page = window.download_page
    page.set_url_text("")
    window._refresh_sign_in()
    page.sign_in_button.click()
    window.worker.start_signin.assert_not_called()


def test_start_run_never_launches_the_visible_signin(window):
    page = window.download_page
    # Title mode
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    assert window.start_run() is True
    window.worker.start_marker.assert_called_once()
    window.worker.start_signin.assert_not_called()

    # Range mode
    window.bridge.finished.emit(1)
    page.set_mode(L.MODE_RANGE)
    page.set_url_text(URL)
    assert window.start_run() is True
    window.worker.start_page_range.assert_called_once()
    window.worker.start_signin.assert_not_called()


def test_signin_marks_run_snapshot_with_runtime_origin(window):
    # Ticking "Use saved sign-in" derives the private runtime origin on the
    # run's snapshot only, never on the live config.
    page = window.download_page
    page.set_url_text(URL)
    window._refresh_sign_in()
    page.use_sign_in_check.setChecked(True)
    page.title_edit.setText("Episode")

    assert window.start_run() is True
    snapshot = window.worker.start_marker.call_args[0][3]
    assert snapshot["runtime_sign_in_origin"] == "https://example.com"
    assert "runtime_sign_in_origin" not in window.config


# ---------------------------------------------------------------------------
# Per-page video progress list (bridge.progress -> ProgressView)
# ---------------------------------------------------------------------------

def _page_event(page, count, pages_total=3, title="Episode", watched=0):
    return {"kind": "page", "page": page, "pages_total": pages_total,
            "videos": [{"id": (page, i), "title": f"{title} {page}.{i}"}
                       for i in range(count)],
            "watched": watched}


def _start_range_run(window):
    page = window.download_page
    page.set_mode(L.MODE_RANGE)
    page.set_url_text(URL)
    assert window.start_run() is True
    return window.current_run.run_id


def test_progress_events_build_page_groups_and_status(window):
    page = window.download_page
    run_id = _start_range_run(window)
    assert page.progress_bar.isVisible()

    window.bridge.progress.emit(run_id, _page_event(1, 2))
    window.bridge.progress.emit(
        run_id, {"kind": "video", "id": (1, 0), "state": "done"})

    view = page.progress_view
    assert [g.page for g in view.model.groups] == [1]
    assert view.group_widget(1) is not None
    assert page.status() == "Page 1 of 3 · 1 of 2 downloaded"
    assert not page.progress_bar.isVisible()


def test_stale_run_progress_is_ignored(window):
    page = window.download_page
    run_id = _start_range_run(window)

    window.bridge.progress.emit(run_id - 1, _page_event(1, 2))

    assert page.progress_view.model.groups == []
    assert page.progress_view.group_widget(1) is None
    assert page.status() == L.STAGE_OPENING_BROWSER


def test_progress_after_rows_keeps_status_over_stage(window):
    page = window.download_page
    run_id = _start_range_run(window)
    window.bridge.progress.emit(run_id, _page_event(1, 2))

    window.bridge.stage.emit(run_id, L.STAGE_WORKING_ON_PAGE)
    window.log("--- Video 1/2 ---")
    assert page.status() == "Page 1 of 3 · 0 of 2 downloaded"

    window.worker.request_stop.return_value = True
    window.stop_run()
    assert page.status() == L.STOP_REQUESTED


def test_active_row_shows_percent_bar(window, qtbot):
    page = window.download_page
    run_id = _start_range_run(window)
    window.bridge.progress.emit(run_id, _page_event(1, 2))
    window.bridge.progress.emit(
        run_id, {"kind": "video", "id": (1, 0), "state": "active"})
    window.bridge.progress.emit(
        run_id, {"kind": "percent", "id": (1, 0), "percent": 68.4})
    qtbot.wait(20)

    view = page.progress_view
    row = view.row_widget((1, 0))
    assert row.bar.isVisible()
    assert row.bar.value() == 68
    assert row.percent_label.text() == "68%"
    assert row.title_label.toolTip() == "Episode 1.0"

    queued = view.row_widget((1, 1))
    assert not queued.bar.isVisible()

    window.bridge.progress.emit(
        run_id, {"kind": "video", "id": (1, 0), "state": "done"})
    assert not row.bar.isVisible()


def test_clicking_header_collapses_group(window, qtbot):
    page = window.download_page
    run_id = _start_range_run(window)
    window.bridge.progress.emit(run_id, _page_event(1, 2))
    qtbot.wait(20)

    view = page.progress_view
    group = view.group_widget(1)
    row = view.row_widget((1, 0))
    assert row.isVisible()

    qtbot.mouseClick(group.header, Qt.MouseButton.LeftButton)
    assert not view.model.groups[0].expanded
    assert not row.isVisible()

    qtbot.mouseClick(group.header, Qt.MouseButton.LeftButton)
    assert view.model.groups[0].expanded
    assert row.isVisible()


def test_new_run_clears_list_and_finished_run_keeps_it(window):
    page = window.download_page
    view = page.progress_view
    run_id = _start_range_run(window)
    window.bridge.progress.emit(run_id, _page_event(1, 2))
    window.bridge.progress.emit(
        run_id, {"kind": "video", "id": (1, 0), "state": "active"})

    window.bridge.finished.emit(run_id)
    assert page.status() == L.STAGE_READY
    assert view.group_widget(1) is not None
    assert view.model.groups[0].videos[0].state == "skipped"
    assert "2 stopped" in view.group_widget(1).header_label.full_text()

    run_id = _start_range_run(window)
    assert view.model.groups == []
    assert view.group_widget(1) is None
    assert view.row_widget((1, 0)) is None


def test_long_titles_and_many_pages_keep_minimum_size(window, qtbot):
    page = window.download_page
    minimum = window.minimumSize()
    size = window.size()
    run_id = _start_range_run(window)
    window.bridge.progress.emit(
        run_id, _page_event(1, 1, pages_total=30, title="short"))
    qtbot.wait(50)
    page.layout().invalidate()
    layout_minimum = page.layout().minimumSize()

    for n in range(2, 31):
        window.bridge.progress.emit(
            run_id, _page_event(n, 3, pages_total=30, title="x" * 200))
    qtbot.wait(50)
    page.layout().invalidate()

    assert window.minimumSize() == minimum
    assert window.size() == size
    assert page.layout().minimumSize() == layout_minimum
    row = page.progress_view.row_widget((30, 0))
    assert row.title_label.toolTip() == "x" * 200 + " 30.0"


def test_active_row_scrolls_into_view(window, qtbot):
    page = window.download_page
    view = page.progress_view
    run_id = _start_range_run(window)
    window.bridge.progress.emit(run_id, _page_event(1, 30))
    qtbot.wait(50)
    bar = view.scroll.verticalScrollBar()
    assert bar.maximum() > 0
    assert bar.value() == 0

    window.bridge.progress.emit(
        run_id, {"kind": "video", "id": (1, 29), "state": "active"})
    qtbot.wait(50)

    assert bar.value() > 0
    row = view.row_widget((1, 29))
    viewport = view.scroll.viewport()
    top = row.mapTo(viewport, row.rect().topLeft()).y()
    bottom = row.mapTo(viewport, row.rect().bottomLeft()).y()
    assert 0 <= top and bottom <= viewport.height()


def test_title_mode_progress_status(window):
    page = window.download_page
    page.set_url_text(URL)
    page.title_edit.setText("Episode")
    assert window.start_run() is True
    run_id = window.current_run.run_id

    window.bridge.progress.emit(
        run_id, _page_event(1, 2, pages_total=None))
    window.bridge.progress.emit(
        run_id, {"kind": "video", "id": (1, 0), "state": "done"})

    assert page.status() == "1 of 2 downloaded"
    assert not page.progress_bar.isVisible()


def test_progress_after_stop_request_keeps_stop_text(window):
    page = window.download_page
    run_id = _start_range_run(window)
    window.bridge.progress.emit(run_id, _page_event(1, 2))

    window.worker.request_stop.return_value = True
    window.stop_run()
    assert page.status() == L.STOP_REQUESTED

    window.bridge.progress.emit(
        run_id, {"kind": "video", "id": (1, 0), "state": "done"})
    assert page.status() == L.STOP_REQUESTED


def test_active_row_scrolls_into_view_right_after_its_page_event(qtbot):
    # The normal start of a real page: its page event and its first active
    # event arrive back to back, before the layout has placed the new group.
    from ui.progress_view import ProgressView

    view = ProgressView()
    qtbot.addWidget(view)
    view.resize(500, 200)
    view.show()
    qtbot.wait(30)

    for n, count in ((1, 12), (2, 12)):
        view.apply(_page_event(n, count))
        for i in range(count):
            state = "failed" if (n, i) == (2, 5) else "done"
            view.apply({"kind": "video", "id": (n, i), "state": "active"})
            view.apply({"kind": "video", "id": (n, i), "state": state})
    view.apply(_page_event(3, 7))
    view.apply({"kind": "video", "id": (3, 4), "state": "active"})
    qtbot.wait(300)

    bar = view.scroll.verticalScrollBar()
    assert bar.value() > 0
    row = view.row_widget((3, 4))
    viewport = view.scroll.viewport()
    top = row.mapTo(viewport, row.rect().topLeft()).y()
    bottom = row.mapTo(viewport, row.rect().bottomLeft()).y()
    assert 0 <= top and bottom <= viewport.height()


def test_active_row_does_not_yank_a_user_who_scrolled_away(qtbot):
    from ui.progress_view import ProgressView

    view = ProgressView()
    qtbot.addWidget(view)
    view.resize(500, 200)
    view.show()
    qtbot.wait(30)
    view.apply(_page_event(1, 30))
    view.apply({"kind": "video", "id": (1, 28), "state": "active"})
    qtbot.wait(100)
    bar = view.scroll.verticalScrollBar()
    assert bar.value() > 0

    bar.setValue(0)
    view.apply({"kind": "video", "id": (1, 28), "state": "done"})
    view.apply({"kind": "video", "id": (1, 29), "state": "active"})
    qtbot.wait(100)
    assert bar.value() == 0
