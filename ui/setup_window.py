"""The first-run setup window shown while bootstrap provisions Chromium."""

from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import SubtitleLabel


class SetupWindow(QWidget):
    """A small, unclosable progress window for first-run provisioning."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("setupWindow")
        self.setWindowTitle("Video Auto-Downloader — setup")
        self.setFixedSize(460, 120)
        self._finished = False

        self.message_label = SubtitleLabel("Starting…", self)
        self.message_label.setObjectName("setupMessage")
        self.message_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.addWidget(self.message_label, 0)

    def set_message(self, text: str) -> None:
        """Show one provisioning step; keeps the window responsive."""
        self.message_label.setText(text)
        QApplication.processEvents()

    def finish(self) -> None:
        """Allow closing, then close."""
        self._finished = True
        self.close()

    def closeEvent(self, event) -> None:
        """Provisioning can't be cancelled, so the window won't close early."""
        if self._finished:
            event.accept()
        else:
            event.ignore()
