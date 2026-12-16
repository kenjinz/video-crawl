"""The Download page's per-page video progress list.

Renders :class:`ui.progress_model.ProgressModel`: one collapsible group per
page (header: chevron + counts) with one row per video (state icon, elided
title, and for the active video a determinate bar and percent). All state
lives in the model; this widget only mirrors it.
"""

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel, CaptionLabel, FluentIcon, IconWidget, ProgressBar, ScrollArea,
)

from ui.progress_model import (
    ACTIVE, DONE, FAILED, QUEUED, SKIPPED, PageGroup, ProgressModel, VideoRow,
)

# Row height budget: the list's minimum shows about this many rows.
_ROW_HEIGHT = 26
_MIN_ROWS = 4
_ICON_PX = 14
_BAR_WIDTH = 120

_STATE_ICONS = {
    QUEUED: FluentIcon.HISTORY,
    ACTIVE: FluentIcon.DOWNLOAD,
    DONE: FluentIcon.ACCEPT_MEDIUM.colored("#0F7B0F", "#6CCB5F"),
    FAILED: FluentIcon.CANCEL_MEDIUM.colored("#C42B1C", "#FF99A4"),
    SKIPPED: FluentIcon.REMOVE,
}

_STATE_NAMES = {
    QUEUED: "Queued", ACTIVE: "Downloading", DONE: "Downloaded",
    FAILED: "Failed", SKIPPED: "Stopped",
}


class _ElidedLabel(BodyLabel):
    """A one-line label that elides to its width and never widens a layout."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored,
                           QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.set_full_text(text)

    def set_full_text(self, text: str) -> None:
        self._full = text
        self.setToolTip(text)
        self._elide()

    def full_text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        self.setText(self.fontMetrics().elidedText(
            self._full, Qt.TextElideMode.ElideRight, max(0, self.width())))


class _VideoRowWidget(QWidget):
    def __init__(self, row: VideoRow, parent=None):
        super().__init__(parent)
        self.setFixedHeight(_ROW_HEIGHT)
        self.icon = IconWidget(_STATE_ICONS[QUEUED], self)
        self.icon.setFixedSize(_ICON_PX, _ICON_PX)
        self.title_label = _ElidedLabel(row.title, self)
        self.bar = ProgressBar(self)
        self.bar.setRange(0, 100)
        self.bar.setFixedWidth(_BAR_WIDTH)
        self.percent_label = CaptionLabel("", self)
        self.percent_label.setFixedWidth(36)
        self.percent_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 0, 4, 0)
        layout.setSpacing(8)
        layout.addWidget(self.icon)
        layout.addWidget(self.title_label, 1)
        layout.addWidget(self.bar)
        layout.addWidget(self.percent_label)
        self.render(row)

    def render(self, row: VideoRow) -> None:
        self.icon.setIcon(_STATE_ICONS.get(row.state, _STATE_ICONS[QUEUED]))
        self.icon.setToolTip(_STATE_NAMES.get(row.state, ""))
        active = row.state == ACTIVE
        if active:
            value = int(max(0.0, min(100.0, row.percent)))
            self.bar.setValue(value)
            self.percent_label.setText(f"{value}%")
        self.bar.setVisible(active)
        self.percent_label.setVisible(active)


class _GroupHeader(QWidget):
    """The clickable header line of a page group."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(_ROW_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chevron = IconWidget(FluentIcon.CHEVRON_DOWN_MED, self)
        self.chevron.setFixedSize(12, 12)
        self.label = _ElidedLabel("", self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(8)
        layout.addWidget(self.chevron)
        layout.addWidget(self.label, 1)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton \
                and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class _PageGroupWidget(QWidget):
    def __init__(self, group: PageGroup, parent=None):
        super().__init__(parent)
        self.header = _GroupHeader(self)
        self.header_label = self.header.label
        self.body = QWidget(self)
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        self.rows: dict[tuple, _VideoRowWidget] = {}
        for row in group.videos:
            widget = _VideoRowWidget(row, self.body)
            self.rows[row.id] = widget
            body_layout.addWidget(widget)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.body)

    def render(self, group: PageGroup, header_text: str) -> None:
        self.header.label.set_full_text(header_text)
        self.header.chevron.setIcon(
            FluentIcon.CHEVRON_DOWN_MED if group.expanded
            else FluentIcon.CHEVRON_RIGHT_MED)
        for row in group.videos:
            self.rows[row.id].render(row)
        self.body.setVisible(group.expanded and bool(group.videos))


class ProgressView(QWidget):
    """Collapsible per-page groups of per-video rows, in a scroll area."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("progressView")
        self.model = ProgressModel()
        self._groups: dict[int, _PageGroupWidget] = {}
        self._last_active = None   # id of the row that was active last
        self._scroll_pending = False

        self.scroll = ScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.enableTransparentBackground()
        self.scroll.setMinimumHeight(_ROW_HEIGHT * _MIN_ROWS)
        self.scroll.setSizePolicy(QSizePolicy.Policy.Ignored,
                                  QSizePolicy.Policy.Expanding)

        self._content = QWidget()
        self._content.setObjectName("progressViewContent")
        self._content.setStyleSheet(
            "#progressViewContent { background: transparent; }")
        self._list = QVBoxLayout(self._content)
        # Right margin: the overlay scroll bar must not cover row text.
        self._list.setContentsMargins(0, 0, 12, 0)
        self._list.setSpacing(2)
        self._list.addStretch(1)
        self.scroll.setWidget(self._content)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.scroll)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,
                           QSizePolicy.Policy.Expanding)

    # --- public API --------------------------------------------------------

    def reset(self) -> None:
        """Clear the model and every group widget (a new run starts)."""
        self.model.reset()
        for widget in self._groups.values():
            self._list.removeWidget(widget)
            widget.deleteLater()
        self._groups = {}
        self._last_active = None

    def apply(self, event: dict) -> None:
        """Feed one engine event; only the changed group is re-rendered."""
        activating = event.get("kind") == "video" and event.get("state") == ACTIVE
        following = self._following() if activating else False
        page = self.model.apply(event)
        if page is None:
            return
        group = self._group(page)
        if group is None:
            return
        widget = self._groups.get(page)
        if widget is None:
            widget = _PageGroupWidget(group, self._content)
            widget.header.clicked.connect(
                lambda p=page: self.toggle_page(p))
            # Before the trailing stretch, so groups stack from the top.
            self._list.insertWidget(self._list.count() - 1, widget)
            self._groups[page] = widget
        self._render(group)
        if activating:
            self._last_active = tuple(event.get("id"))
            if following:
                self._scroll_to(event.get("id"))

    def finish(self) -> None:
        """The run ended: unfinished rows become stopped; keep the list."""
        self.model.finish()
        for group in self.model.groups:
            self._render(group)

    def toggle_page(self, page: int) -> None:
        self.model.toggle(page)
        group = self._group(page)
        if group is not None:
            self._render(group)

    def group_widget(self, page: int) -> QWidget | None:
        return self._groups.get(page)

    def row_widget(self, id) -> QWidget | None:
        key = tuple(id)
        for widget in self._groups.values():
            if key in widget.rows:
                return widget.rows[key]
        return None

    # --- internals ---------------------------------------------------------

    def _following(self) -> bool:
        """True unless the user scrolled away from the active video.

        Following: nothing was active yet, a follow scroll is still queued,
        or the previously active row (its group header if the group is
        collapsed) is at least partly in the viewport.
        """
        if self._last_active is None or self._scroll_pending:
            return True
        target = self.row_widget(self._last_active)
        if target is None:
            return True
        if not target.isVisible():
            target = next((w for w in self._groups.values()
                           if self._last_active in w.rows), None)
            if target is None or not target.isVisible():
                return True
        viewport = self.scroll.viewport()
        top = target.mapTo(viewport, target.rect().topLeft()).y()
        bottom = target.mapTo(viewport, target.rect().bottomLeft()).y()
        return bottom > 0 and top < viewport.height()

    def _scroll_to(self, id) -> None:
        """Bring a row into view once the layout has placed it (next turn
        of the event loop, after an expand or a new group)."""
        key = tuple(id)

        self._scroll_pending = True

        def scroll() -> None:
            self._scroll_pending = False
            row = self.row_widget(key)  # None if a reset removed it
            if row is not None and row.isVisible():
                # A group added in the same burst may not be placed yet:
                # its layout request, and the scroll area's resize of the
                # content that follows from it, are still queued. Run them
                # now so the row's position and the scroll range are real.
                QCoreApplication.sendPostedEvents(
                    None, QEvent.Type.LayoutRequest)
                self.scroll.ensureWidgetVisible(row, 0, 0)

        QTimer.singleShot(0, self, scroll)

    def _group(self, page: int) -> PageGroup | None:
        for group in self.model.groups:
            if group.page == page:
                return group
        return None

    def _render(self, group: PageGroup) -> None:
        widget = self._groups.get(group.page)
        if widget is not None:
            widget.render(group, self.model.header_text(group))
