"""The Settings page: Fluent setting cards that save when edited."""

import textwrap
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, CardWidget, FluentIcon, IconWidget,
    isDarkTheme, LineEdit, ScrollArea, SettingCardGroup, ToolButton,
)

import ui.logic as logic
import config as cfg
from ui import dialogs

# Characters per hint line: the hint spans the card's full width now that
# the field lives on its own row, so this only picks the wrap point.
_HINT_WIDTH = 56

# Field widths, sized to what the fields hold instead of the card width:
# paths and format strings get room to read, timeouts hold milliseconds.
_FIELD_WIDTH = 300
_TIMEOUT_FIELD_WIDTH = 130


class _EditSettingCard(CardWidget):
    """A settings card sized to its content: title and hint on the first
    row, the capped field (never stretched across the card) below it.

    Saving happens on ``editingFinished`` (each edit commits immediately),
    so there is no Save or Cancel button anywhere on the page.
    """

    def __init__(self, icon, title, content, edit: LineEdit,
                 button: ToolButton = None, parent=None,
                 field_width: int = _FIELD_WIDTH):
        super().__init__(parent)
        self.edit = edit
        edit.setFixedWidth(field_width)
        edit.setClearButtonEnabled(False)

        self.titleLabel = BodyLabel(title, self)
        self.contentLabel = CaptionLabel(self)
        # The hint is pre-wrapped: explicit line breaks make the label's
        # size hint cover every line (Qt's height-for-width chain is not
        # reliable through nested layouts, so a wordWrap label can clip).
        if content:
            self.contentLabel.setText(textwrap.fill(content, _HINT_WIDTH))
        else:
            self.contentLabel.hide()

        self.iconWidget = IconWidget(icon, self)
        self.iconWidget.setFixedSize(16, 16)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(self.iconWidget, 0, Qt.AlignmentFlag.AlignTop)
        head.addSpacing(4)
        title_column = QVBoxLayout()
        title_column.setSpacing(4)
        title_column.addWidget(self.titleLabel)
        title_column.addWidget(self.contentLabel)
        head.addLayout(title_column)
        head.addStretch(1)

        field_row = QHBoxLayout()
        field_row.setSpacing(4)
        field_row.addWidget(edit)
        if button is not None:
            field_row.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        field_row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(8)
        layout.addLayout(head)
        layout.addLayout(field_row)
        # SettingCardGroup's ExpandLayout places each card at the card's
        # CURRENT height, so the card must size itself (as SettingCard
        # does); the layout's size hint covers the wrapped hint lines.
        self.setFixedHeight(self.sizeHint().height())


def _folder_button(edit: LineEdit, title: str, on_picked=None) -> ToolButton:
    """A folder button that fills `edit` through the dialogs seam."""
    button = ToolButton(FluentIcon.FOLDER)
    button.setFixedSize(30, 25)
    button.setToolTip(title)

    def pick():
        current = edit.text().strip()
        path = dialogs.ask_directory(None, title, current or "C:\\")
        if path:
            edit.setText(path)
            if on_picked is not None:
                on_picked()

    button.clicked.connect(pick)
    return button


class SettingsPage(QWidget):
    """Every setting, grouped as in the design; edits save immediately."""

    settings_saved = Signal(dict)             # the merged config that was saved

    def __init__(self, get_config: Callable[[], dict], parent=None):
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self._get_config = get_config
        self._build_widgets()
        self.reload()

    def _build_widgets(self) -> None:
        def edit(object_name: str) -> LineEdit:
            widget = LineEdit(self)
            widget.setObjectName(object_name)
            return widget

        # Browser
        self.chrome_dir_edit = edit("chromeDirEdit")
        self.chrome_dir_button = _folder_button(
            self.chrome_dir_edit, "Select Chrome User Data Directory",
            lambda: self.commit())
        self.chrome_dir_button.setObjectName("chromeDirButton")
        self.adguard_edit = edit("adguardEdit")
        self.adguard_button = _folder_button(
            self.adguard_edit, "Select AdGuard AdBlocker Extension Directory",
            lambda: self.commit())
        self.adguard_button.setObjectName("adguardButton")

        browser = SettingCardGroup("Browser", self)
        browser.addSettingCard(_EditSettingCard(
            FluentIcon.GLOBE, "Chrome user data directory",
            "Leave it empty to use a temporary profile.",
            self.chrome_dir_edit, self.chrome_dir_button, self))
        browser.addSettingCard(_EditSettingCard(
            FluentIcon.BROOM, "AdGuard extension path (optional)",
            "Fetched automatically on launch when left empty.",
            self.adguard_edit, self.adguard_button, self))

        # Download
        self.ytdlp_format_edit = edit("ytdlpFormatEdit")
        download = SettingCardGroup("Download", self)
        download.addSettingCard(_EditSettingCard(
            FluentIcon.VIDEO, "yt-dlp format",
            "The default, bv*+ba/b, takes the best video+audio. It needs ffmpeg.",
            self.ytdlp_format_edit, parent=self))

        # Timeouts
        self.timeout_page_edit = edit("timeoutPageEdit")
        self.timeout_between_edit = edit("timeoutBetweenEdit")
        self.timeout_error = QLabel("", self)
        self.timeout_error.setObjectName("timeoutError")
        self.timeout_error.hide()
        timeouts = SettingCardGroup("Timeouts (milliseconds)", self)
        timeouts.addSettingCard(_EditSettingCard(
            FluentIcon.SPEED_HIGH, "Page load", "",
            self.timeout_page_edit, parent=self,
            field_width=_TIMEOUT_FIELD_WIDTH))
        timeouts.addSettingCard(_EditSettingCard(
            FluentIcon.STOP_WATCH, "Between videos", "",
            self.timeout_between_edit, parent=self,
            field_width=_TIMEOUT_FIELD_WIDTH))

        # Advanced
        self.page_selector_edit = edit("pageSelectorEdit")
        advanced = SettingCardGroup("Advanced", self)
        advanced.addSettingCard(_EditSettingCard(
            FluentIcon.DEVELOPER_TOOLS, "Fallback page selector",
            "Sites are normally detected automatically; this is only used when"
            " detection fails.",
            self.page_selector_edit, parent=self))

        # The groups scroll when the window is shorter than the cards.
        content = QWidget(self)
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(20, 20, 20, 20)
        content_layout.setSpacing(14)
        content_layout.addWidget(browser)
        content_layout.addWidget(self.timeout_error)
        content_layout.addWidget(download)
        content_layout.addWidget(timeouts)
        content_layout.addWidget(advanced)
        content_layout.addStretch(1)

        self.scroll_area = ScrollArea(self)
        self.scroll_area.setWidget(content)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.enableTransparentBackground()

        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.addWidget(self.scroll_area)

        # Every finished edit commits; a folder pick sets the field and
        # commits too (setText alone does not fire editingFinished).
        for line_edit in (self.chrome_dir_edit, self.adguard_edit,
                          self.ytdlp_format_edit, self.timeout_page_edit,
                          self.timeout_between_edit, self.page_selector_edit):
            line_edit.editingFinished.connect(lambda: self.commit())

    # --- data flow -----------------------------------------------------------

    def reload(self) -> None:
        """Refill every field from the live config."""
        config = self._get_config()
        self.chrome_dir_edit.setText(config.get("chrome_user_data_dir", ""))
        self.adguard_edit.setText(config.get("adguard_extension_path", ""))
        self.ytdlp_format_edit.setText(
            config.get("yt_dlp_format", logic.DEFAULT_YTDLP_FORMAT))
        self.timeout_page_edit.setText(
            str(config.get("timeout_page_load", 30000)))
        self.timeout_between_edit.setText(
            str(config.get("timeout_between_videos", 3000)))
        pagination = config.get("pagination") or {}
        self.page_selector_edit.setText(
            pagination.get("page_number_selector", ""))
        self.timeout_error.hide()

    def commit(self) -> bool:
        """Save the fields into the live config; False when not saved."""
        timeout_page = logic.parse_timeout(self.timeout_page_edit.text())
        timeout_between = logic.parse_timeout(self.timeout_between_edit.text())
        if timeout_page is None or timeout_between is None:
            self._show_timeout_error()
            return False

        live = self._get_config()
        merged = logic.merge_settings(
            live,
            chrome_user_data_dir=self.chrome_dir_edit.text(),
            adguard_extension_path=self.adguard_edit.text(),
            yt_dlp_format=self.ytdlp_format_edit.text(),
            timeout_page_load=timeout_page,
            timeout_between_videos=timeout_between,
            page_number_selector=self.page_selector_edit.text(),
        )
        if merged == live:
            self.timeout_error.hide()
            return True

        try:
            cfg.save_config(merged)
        except Exception as exc:  # noqa: BLE001 - any write error stays visible
            dialogs.show_error_bar(
                self.window(), "Settings not saved", str(exc))
            return False

        self.timeout_error.hide()
        self.settings_saved.emit(merged)
        return True

    def _show_timeout_error(self) -> None:
        color = "#FF99A4" if isDarkTheme() else "#C42B1C"
        self.timeout_error.setText("Timeout values must be integers.")
        self.timeout_error.setStyleSheet(
            f"color: {color}; padding-left: 16px;")
        self.timeout_error.show()

    def showEvent(self, event) -> None:
        """Refill the fields whenever the page becomes visible."""
        super().showEvent(event)
        self.reload()
