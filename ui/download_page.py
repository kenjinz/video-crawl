"""The Download page: Source, What to download and Progress cards."""

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget,
)
from qfluentwidgets import (
    BodyLabel, CardWidget, CaptionLabel, CheckBox, EditableComboBox, FluentIcon,
    IndeterminateProgressBar, LineEdit, MenuAnimationType, PrimaryPushButton,
    PushButton, RoundMenu, SegmentedWidget, SpinBox, StrongBodyLabel, ToolButton,
    TransparentToolButton, isDarkTheme,
)

import ui.logic as logic
from ui import dialogs
from ui.progress_view import ProgressView

# URLs longer than this are elided in the dropdown row; the tooltip keeps
# the full text.
_MAX_ROW_URL = 72

# The shared representable upper limit for From/To page spin boxes: the
# signed Qt int maximum. Older configs may legitimately hold large ranges
# (e.g. 1000-2000), so nothing below this limit is rewritten; only values
# Qt cannot represent (or non-numbers) are clamped to it.
_MAX_PAGE = 2147483647

# The From/To page spin boxes: compact, sized for a page number, not the
# card width.
_PAGE_SPIN_WIDTH = 120

# The checkpoint tag elides at this pixel width — under the card's content
# width at the window's minimum size, so long saved titles never widen the
# window and the full title stays available in the tag's tooltip.
_CHECKPOINT_ELIDE_PX = 430


def _clamp_page(value) -> int:
    """A page number that fits the spin boxes: 1.._MAX_PAGE."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 1
    return min(max(1, number), _MAX_PAGE)


class _HistoryRow(QWidget):
    """One history dropdown row: the URL and a small ✕ that forgets it."""

    def __init__(self, url: str, on_remove, parent=None):
        super().__init__(parent)
        label = QLabel(self)
        label.setToolTip(url)
        label.setText(url if len(url) <= _MAX_ROW_URL
                      else url[:_MAX_ROW_URL - 3] + "...")

        remove = TransparentToolButton(FluentIcon.CLOSE, self)
        remove.setFixedSize(28, 28)
        remove.setToolTip("Forget this URL")
        remove.clicked.connect(lambda: on_remove(url))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 2, 0)
        layout.setSpacing(0)
        layout.addWidget(label, 1)
        layout.addWidget(remove, 0, Qt.AlignmentFlag.AlignRight)
        self.setFixedHeight(28)
        self.adjustSize()


class HistoryComboBox(EditableComboBox):
    """An editable combo whose dropdown rows each carry a ✕ remove button.

    Picking a row behaves exactly like picking an item in a plain combo box
    (the field text is set and ``activated`` / ``textActivated`` fire); the ✕
    emits ``removeRequested(url)`` and closes the dropdown.
    """

    removeRequested = Signal(str)

    def _onReturnPressed(self):
        """Enter commits the typed URL, but never adopts it as a history item.

        The inherited handler would insert unknown text into the dropdown
        items; only a run that starts (or an explicit history change) does
        that. Committing for the checkpoint lookup is handled separately by
        the page's own returnPressed connection.
        """

    def _showComboMenu(self):
        if not self.items:
            return

        # parent=: the combo is not the menu title.
        menu = RoundMenu(parent=self)

        def on_remove(url: str) -> None:
            self.removeRequested.emit(url)
            menu.close()

        for item in self.items:
            row = _HistoryRow(item.text, on_remove)
            menu.addWidget(
                row,
                selectable=True,
                onClick=lambda checked=False, text=item.text:
                    self._onItemClicked(self.findText(text)),
            )

        if menu.view.width() < self.width():
            menu.view.setMinimumWidth(self.width())
            menu.adjustSize()

        menu.setMaxVisibleItems(self.maxVisibleItems())
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.closedSignal.connect(self._onDropMenuClosed)
        self.dropMenu = menu

        # determine the animation type by choosing the maximum height of view
        x = -menu.width() // 2 + menu.layout().contentsMargins().left() + self.width() // 2
        pd = self.mapToGlobal(QPoint(x, self.height()))
        hd = menu.view.heightForAnimation(pd, MenuAnimationType.DROP_DOWN)

        pu = self.mapToGlobal(QPoint(x, 0))
        hu = menu.view.heightForAnimation(pu, MenuAnimationType.PULL_UP)

        if hd >= hu:
            menu.view.adjustSize(pd, MenuAnimationType.DROP_DOWN)
            menu.exec(pd, aniType=MenuAnimationType.DROP_DOWN)
        else:
            menu.view.adjustSize(pu, MenuAnimationType.PULL_UP)
            menu.exec(pu, aniType=MenuAnimationType.PULL_UP)


class DownloadPage(QWidget):
    """The one page a download is started from. It holds no config itself
    and never calls a backend — the window owns both."""

    url_committed = Signal(str)              # history pick, Enter, focus-out
    history_remove_requested = Signal(str)   # the ✕ on a history entry
    download_dir_chosen = Signal(str)        # folder picked via the field's button
    action_clicked = Signal()
    mode_changed = Signal(str)               # MODE_TITLE | MODE_RANGE
    url_edited = Signal(str)                 # every user edit of the URL field
    sign_in_clicked = Signal()               # the Sign in button
    use_sign_in_toggled = Signal(bool)       # the Use saved sign-in checkbox

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("downloadPage")
        self._mode = logic.MODE_TITLE
        # Sign-in row state; the window pushes all of it (this page never
        # touches the config or any backend).
        self._sign_in_available = False
        self._sign_in_busy = False
        self._running = False

        self._build_widgets()
        self._connect_signals()
        self._build_layout()

    # --- construction ------------------------------------------------------

    def _build_widgets(self) -> None:
        # Source card
        self.url_combo = HistoryComboBox(self)
        self.url_combo.setObjectName("urlCombo")
        self.url_combo.setAccessibleName("URL")
        self.url_combo.setPlaceholderText("Paste the listing page URL")

        self.url_warning = CaptionLabel("", self)
        self.url_warning.setObjectName("urlWarning")
        self.url_warning.hide()

        # Optional site sign-in: a manual, visible-login action beside the
        # URL. The checkbox enables reuse for this origin only.
        self.use_sign_in_check = CheckBox(
            logic.sign_in_row_text(""), self)
        self.use_sign_in_check.setObjectName("useSignInCheck")
        self.use_sign_in_check.setToolTip(
            "Reuse the app's saved sign-in for this site's downloads.")

        self.sign_in_button = PushButton(FluentIcon.PEOPLE, "Sign in", self)
        self.sign_in_button.setObjectName("signInButton")
        self.sign_in_button.setToolTip(
            "Open the app's own browser window to sign in to this site.")

        self.sign_in_note = CaptionLabel("", self)
        self.sign_in_note.setObjectName("signInNote")
        self.sign_in_note.setWordWrap(True)
        self.sign_in_hint = CaptionLabel(logic.SIGN_IN_HINT_TEXT, self)
        self.sign_in_hint.setObjectName("signInHint")
        self.sign_in_hint.setWordWrap(True)

        self.save_to_edit = LineEdit(self)
        self.save_to_edit.setObjectName("saveToEdit")
        self.save_to_edit.setAccessibleName("Save to")

        self.save_to_button = ToolButton(FluentIcon.FOLDER, self)
        self.save_to_button.setObjectName("saveToButton")
        self.save_to_button.setToolTip("Select Download Directory")
        self.save_to_button.setFixedSize(30, 25)
        self.save_to_button.clicked.connect(self._choose_download_dir)
        # The folder button sits inside the field, like the combo's arrow;
        # the text margin keeps typed text out from under it.
        self.save_to_edit.hBoxLayout.addWidget(
            self.save_to_button, 0, Qt.AlignmentFlag.AlignRight)
        self.save_to_edit.setTextMargins(0, 0, 34, 0)

        # What to download card
        self.mode_switch = SegmentedWidget(self)
        self.mode_switch.setObjectName("modeSwitch")

        self.title_panel = QWidget(self)
        self.title_panel.setObjectName("titlePanel")
        self.title_edit = LineEdit(self.title_panel)
        self.title_edit.setObjectName("titleEdit")
        self.title_edit.setAccessibleName("Title to stop at")
        self.title_edit.setPlaceholderText("Part of the title to stop at")
        self.title_warning = CaptionLabel("", self.title_panel)
        self.title_warning.setObjectName("titleWarning")
        self.title_warning.hide()
        # Ticked on every launch, never saved: unticking is a one-off
        # recovery step (paste a downloaded file's name).
        self.exact_title_check = CheckBox("Exact title", self.title_panel)
        self.exact_title_check.setObjectName("exactTitleCheck")
        self.exact_title_check.setChecked(True)
        self.checkpoint_label = CaptionLabel(
            logic.NO_CHECKPOINT_TEXT, self.title_panel)
        self.checkpoint_label.setObjectName("checkpointLabel")
        title_hint = CaptionLabel(logic.TITLE_HINT_TEXT, self.title_panel)
        title_hint.setWordWrap(True)
        self._title_hint = title_hint

        self.range_panel = QWidget(self)
        self.range_panel.setObjectName("rangePanel")
        self.range_panel.hide()
        self.from_spin = SpinBox(self.range_panel)
        self.from_spin.setObjectName("fromSpin")
        self.from_spin.setAccessibleName("From page")
        self.from_spin.setRange(1, _MAX_PAGE)
        self.from_spin.setFixedWidth(_PAGE_SPIN_WIDTH)
        self.to_spin = SpinBox(self.range_panel)
        self.to_spin.setObjectName("toSpin")
        self.to_spin.setAccessibleName("To page")
        self.to_spin.setRange(1, _MAX_PAGE)
        self.to_spin.setFixedWidth(_PAGE_SPIN_WIDTH)
        self.to_spin.setMinimum(self.from_spin.value())
        range_hint = CaptionLabel(
            "1 to 1 downloads just this page.", self.range_panel)
        range_hint.setWordWrap(True)
        self._range_hint = range_hint

        # Progress card
        self.status_label = BodyLabel(logic.STAGE_READY, self)
        self.status_label.setObjectName("statusLabel")
        # The status line's text grows with the run's counts; it must never
        # widen the window, so the layout ignores its text width.
        self.status_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.action_button = PrimaryPushButton(
            FluentIcon.DOWNLOAD, "Download", self)
        self.action_button.setObjectName("actionButton")
        self.progress_bar = IndeterminateProgressBar(self, start=False)
        self.progress_bar.setObjectName("progressBar")
        self.progress_bar.hide()
        self.progress_view = ProgressView(self)
        self.result_label = BodyLabel("", self)
        self.result_label.setObjectName("resultLabel")
        self.result_label.setWordWrap(True)

    def _connect_signals(self) -> None:
        combo = self.url_combo
        # A user edit (typing, pasting) invalidates the warning; programmatic
        # setText does not fire textEdited and does not hide it.
        combo.textEdited.connect(lambda text: self.show_url_warning(""))
        combo.textEdited.connect(self.url_edited.emit)
        combo.clearButton.clicked.connect(lambda: self.show_url_warning(""))
        combo.textActivated.connect(lambda url: self.url_committed.emit(url))
        combo.returnPressed.connect(self._commit_url_text)
        combo.removeRequested.connect(self.request_remove_history)
        combo.installEventFilter(self)
        self.title_edit.textEdited.connect(
            lambda _text: self.show_title_warning(""))
        self.exact_title_check.toggled.connect(self._on_exact_title_toggled)
        self.from_spin.valueChanged.connect(self._on_from_changed)
        self.action_button.clicked.connect(self.action_clicked.emit)
        self.sign_in_button.clicked.connect(self.sign_in_clicked.emit)
        self.use_sign_in_check.toggled.connect(self.use_sign_in_toggled.emit)
        self.mode_switch.addItem(
            logic.MODE_TITLE, "Up to title",
            lambda: self._on_mode_clicked(logic.MODE_TITLE))
        self.mode_switch.addItem(
            logic.MODE_RANGE, "Page range",
            lambda: self._on_mode_clicked(logic.MODE_RANGE))
        self.mode_switch.setCurrentItem(logic.MODE_TITLE)

    def _build_layout(self) -> None:
        def card(title: str):
            card_widget = CardWidget(self)
            card_layout = QVBoxLayout(card_widget)
            card_layout.setContentsMargins(16, 8, 16, 8)
            card_layout.setSpacing(6)
            card_layout.addWidget(StrongBodyLabel(title, card_widget))
            return card_widget, card_layout

        # Source
        source, source_layout = card("Source")
        form = QFormLayout()
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        form.addRow(BodyLabel("URL", source), self.url_combo)
        sign_in_row = QHBoxLayout()
        sign_in_row.setContentsMargins(0, 0, 0, 0)
        sign_in_row.setSpacing(8)
        sign_in_row.addWidget(self.use_sign_in_check)
        sign_in_row.addStretch(1)
        sign_in_row.addWidget(self.sign_in_button)
        form.addRow(BodyLabel("Sign in", source), sign_in_row)
        form.addRow(BodyLabel("Save to", source), self.save_to_edit)
        source_layout.addLayout(form)
        source_layout.addWidget(self.url_warning)
        source_layout.addWidget(self.sign_in_note)
        source_layout.addWidget(self.sign_in_hint)

        # What to download
        what, what_layout = card("What to download")
        what_layout.addWidget(self.mode_switch)

        title_layout = QVBoxLayout(self.title_panel)
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)
        title_layout.addWidget(self.title_edit)
        title_layout.addWidget(self.title_warning)
        title_layout.addWidget(self.exact_title_check)
        title_layout.addWidget(self.checkpoint_label)
        title_layout.addWidget(self._title_hint)
        what_layout.addWidget(self.title_panel)

        range_row = QHBoxLayout()
        range_row.setContentsMargins(0, 0, 0, 0)
        range_row.setSpacing(8)
        range_row.addWidget(BodyLabel("From", self.range_panel))
        range_row.addWidget(self.from_spin)
        range_row.addWidget(BodyLabel("To", self.range_panel))
        range_row.addWidget(self.to_spin)
        range_row.addStretch(1)
        range_layout = QVBoxLayout(self.range_panel)
        range_layout.setContentsMargins(0, 0, 0, 0)
        range_layout.setSpacing(8)
        range_layout.addLayout(range_row)
        range_layout.addWidget(self._range_hint)
        what_layout.addWidget(self.range_panel)

        # Progress
        progress, progress_layout = card("Progress")
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        status_row.addWidget(self.status_label, 1)
        status_row.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignRight)
        progress_layout.addLayout(status_row)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.progress_view, 1)
        progress_layout.addWidget(self.result_label)

        # The Progress card takes the page's remaining height: many pages
        # scroll inside its list instead of growing the window.
        page = QVBoxLayout(self)
        page.setContentsMargins(20, 14, 20, 14)
        page.setSpacing(12)
        page.addWidget(source)
        page.addWidget(what)
        page.addWidget(progress, 1)
        self._set_tab_order()

    def _set_tab_order(self) -> None:
        """A deliberate keyboard route: Source fields, both mode options,
        then the mode-specific fields, then the action button.

        The in-field buttons (the dropdown arrow, the Save-to folder) become
        real stops, and the hidden mode's fields are skipped automatically
        because Qt skips hidden widgets.
        """
        for button in (self.url_combo.dropButton, self.save_to_button):
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        title_item = self.mode_switch.items[logic.MODE_TITLE]
        range_item = self.mode_switch.items[logic.MODE_RANGE]
        QWidget.setTabOrder(self.url_combo, self.url_combo.dropButton)
        QWidget.setTabOrder(self.url_combo.dropButton, self.use_sign_in_check)
        QWidget.setTabOrder(self.use_sign_in_check, self.sign_in_button)
        QWidget.setTabOrder(self.sign_in_button, self.save_to_edit)
        QWidget.setTabOrder(self.save_to_edit, self.save_to_button)
        QWidget.setTabOrder(self.save_to_button, title_item)
        QWidget.setTabOrder(title_item, range_item)
        QWidget.setTabOrder(range_item, self.title_edit)
        QWidget.setTabOrder(self.title_edit, self.exact_title_check)
        QWidget.setTabOrder(self.exact_title_check, self.from_spin)
        QWidget.setTabOrder(self.from_spin, self.to_spin)
        QWidget.setTabOrder(self.to_spin, self.action_button)

    # --- mode ---------------------------------------------------------------

    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        """Show only the chosen mode's panel (no signal is emitted)."""
        if mode not in (logic.MODE_TITLE, logic.MODE_RANGE):
            return
        self._mode = mode
        self.title_panel.setVisible(mode == logic.MODE_TITLE)
        self.range_panel.setVisible(mode == logic.MODE_RANGE)
        if self.mode_switch.currentRouteKey() != mode:
            self.mode_switch.setCurrentItem(mode)

    def _on_mode_clicked(self, mode: str) -> None:
        self.set_mode(mode)
        self.mode_changed.emit(mode)

    # --- URL and history ----------------------------------------------------

    def url_text(self) -> str:
        return self.url_combo.currentText()

    def set_url_text(self, text: str) -> None:
        combo = self.url_combo
        index = combo.findText(text)
        if index >= 0:
            combo.setCurrentIndex(index)
        else:
            combo.setCurrentIndex(-1)
            combo.setText(text)

    def set_history(self, urls: list) -> None:
        """Replace the dropdown items, keeping the typed text; emits nothing."""
        combo = self.url_combo
        typed = combo.currentText()
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItems(list(urls))
            combo.setCurrentIndex(-1)
            combo.setText(typed)
        finally:
            combo.blockSignals(False)

    def request_remove_history(self, url: str) -> None:
        """What the ✕ on a history entry calls."""
        self.history_remove_requested.emit(url)

    def _commit_url_text(self) -> None:
        self.url_committed.emit(self.url_combo.currentText())

    def eventFilter(self, obj, event) -> bool:
        # Focus-out of the URL field commits it (loads its checkpoint), but
        # not while the dropdown is open — picking an entry commits instead.
        if obj is self.url_combo and event.type() == QEvent.Type.FocusOut:
            menu = self.url_combo.dropMenu
            if menu is None or not menu.isVisible():
                self._commit_url_text()
        return super().eventFilter(obj, event)

    # --- optional site sign-in ------------------------------------------------

    def refresh_sign_in(self, url_valid: bool, origin: str,
                        origin_enabled: bool) -> None:
        """The window pushes the current URL's sign-in state; emits nothing.

        Called on every URL edit, commit and history pick so the row always
        shows the origin the field holds now.
        """
        self._sign_in_available = url_valid
        self.use_sign_in_check.setText(logic.sign_in_row_text(origin))
        # A programmatic tick must not read as the user choosing reuse.
        self.use_sign_in_check.blockSignals(True)
        try:
            self.use_sign_in_check.setChecked(origin_enabled)
        finally:
            self.use_sign_in_check.blockSignals(False)
        self._apply_sign_in_availability()

    def use_sign_in_checked(self) -> bool:
        return self.use_sign_in_check.isChecked()

    def set_sign_in_note(self, text: str) -> None:
        """An outcome or guidance line under the Sign in row."""
        self.sign_in_note.setText(text)

    def sign_in_note(self) -> str:
        return self.sign_in_note.text()

    def set_sign_in_busy(self, busy: bool) -> None:
        """While a sign-in window is open, both actions stay disabled."""
        self._sign_in_busy = busy
        if busy:
            self.sign_in_button.setEnabled(False)
            self.use_sign_in_check.setEnabled(False)
            self.action_button.setEnabled(False)
        else:
            self.action_button.setEnabled(True)  # no run can be live meanwhile
            self._apply_sign_in_availability()

    def _apply_sign_in_availability(self) -> None:
        """One place for the cross-disable rules of the two actions.

        The action button's state during a run stays owned by set_running
        and set_stop_pending; only a live sign-in window touches it.
        """
        if self._sign_in_busy:
            self.sign_in_button.setEnabled(False)
            self.use_sign_in_check.setEnabled(False)
            return
        self.sign_in_button.setEnabled(
            self._sign_in_available and not self._running)
        self.use_sign_in_check.setEnabled(self._sign_in_available)

    # --- title, checkpoint, download directory ------------------------------

    def title_text(self) -> str:
        return self.title_edit.text()

    def exact_title(self) -> bool:
        """False: match the title as a downloaded file name."""
        return self.exact_title_check.isChecked()

    def _on_exact_title_toggled(self, checked: bool) -> None:
        self._title_hint.setText(
            logic.TITLE_HINT_TEXT if checked else logic.FILENAME_MATCH_HINT)

    def display_checkpoint(self, label: str) -> None:
        """Show a saved checkpoint in the title field and the tag under it.

        The tag is a single line that elides at a fixed pixel budget, so a
        long saved title never needs wrap space the card does not have and
        never widens the window; the tooltip keeps the full title, and the
        editable title field and the stored checkpoint keep it too.
        """
        self.title_edit.setText(label)
        metrics = self.checkpoint_label.fontMetrics()
        self.checkpoint_label.setText(metrics.elidedText(
            logic.checkpoint_text(label),
            Qt.TextElideMode.ElideRight, _CHECKPOINT_ELIDE_PX))
        self.checkpoint_label.setToolTip(label)

    def download_dir(self) -> str:
        return self.save_to_edit.text()

    def set_download_dir(self, path: str) -> None:
        self.save_to_edit.setText(path)

    def _choose_download_dir(self) -> None:
        current = self.save_to_edit.text().strip()
        path = dialogs.ask_directory(
            self, "Select Download Directory", current or "C:\\")
        if path:
            self.save_to_edit.setText(path)
            self.download_dir_chosen.emit(path)

    # --- page range ----------------------------------------------------------

    def page_range(self) -> tuple[int, int]:
        return self.from_spin.value(), self.to_spin.value()

    def set_page_range(self, from_page: int, to_page: int) -> None:
        """Set From/To, clamped to the representable range and to >= from.

        Values from a persisted config can be out of the representable range
        (or not numbers at all); both are normalized before they reach Qt,
        so loading a config can neither rewrite it (a silently capped From
        with an uncapped To) nor crash startup with an OverflowError.
        """
        from_page = _clamp_page(from_page)
        to_page = _clamp_page(to_page)
        to_page = max(from_page, to_page)
        self.from_spin.setValue(from_page)
        self.to_spin.setMinimum(from_page)
        self.to_spin.setValue(to_page)

    def _on_from_changed(self, value: int) -> None:
        # From above To raises To; To can never fall below From.
        self.to_spin.setMinimum(value)
        if self.to_spin.value() < value:
            self.to_spin.setValue(value)

    # --- warnings ------------------------------------------------------------

    def _warning_color(self) -> str:
        return "#FF99A4" if isDarkTheme() else "#C42B1C"

    def show_url_warning(self, text: str) -> None:
        """An inline warning under the URL field; "" hides it."""
        if not text:
            self.url_warning.hide()
            return
        self.url_warning.setText(text)
        self.url_warning.setStyleSheet(f"color: {self._warning_color()};")
        self.url_warning.show()

    def show_title_warning(self, text: str) -> None:
        """An inline warning under the title field; "" hides it."""
        if not text:
            self.title_warning.hide()
            return
        self.title_warning.setText(text)
        self.title_warning.setStyleSheet(f"color: {self._warning_color()};")
        self.title_warning.show()

    # --- status, result and the action button -------------------------------

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def status(self) -> str:
        return self.status_label.text()

    def set_result(self, text: str) -> None:
        self.result_label.setText(text)

    def result(self) -> str:
        return self.result_label.text()

    def set_running(self, running: bool) -> None:
        """True: the button says Stop (close icon) and the bar is visible."""
        self._running = running
        if running:
            self.action_button.setIcon(FluentIcon.CLOSE)
            self.action_button.setText("Stop")
            self.action_button.setEnabled(True)
            self.progress_bar.show()
            self.progress_bar.start()
        else:
            self.action_button.setIcon(FluentIcon.DOWNLOAD)
            self.action_button.setText("Download")
            self.action_button.setEnabled(True)
            self.hide_busy_bar()
        # A run and a sign-in window never overlap: while a run is live,
        # the Sign in button stays out of reach.
        self._apply_sign_in_availability()

    def hide_busy_bar(self) -> None:
        """Hide and stop the indeterminate bar (the list now shows progress)."""
        self.progress_bar.hide()
        self.progress_bar.stop()

    def set_stop_pending(self) -> None:
        """Stop was pressed; the button waits for the run to end."""
        self.action_button.setEnabled(False)
