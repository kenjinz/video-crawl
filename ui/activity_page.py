"""The Activity page: a read-only transcript of every logged message."""

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import PlainTextEdit, PushButton


class ActivityPage(QWidget):
    """Every logged message in order, newest at the end, one Clear button."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("activityPage")

        self.clear_button = PushButton("Clear", self)
        self.clear_button.setObjectName("clearLogButton")
        self.clear_button.clicked.connect(self.clear)

        header = QHBoxLayout()
        header.addStretch(1)
        header.addWidget(self.clear_button)

        self.log_view = PlainTextEdit(self)
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(PlainTextEdit.LineWrapMode.NoWrap)
        self.log_view.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        layout.addLayout(header)
        layout.addWidget(self.log_view, 1)

    def append(self, line: str) -> None:
        """Append one message and scroll so its end is visible."""
        self.log_view.appendPlainText(line)
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear(self) -> None:
        """Empty the transcript."""
        self.log_view.clear()

    def text(self) -> str:
        """The whole transcript."""
        return self.log_view.toPlainText()
