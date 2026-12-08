"""The only place the app opens modal dialogs, folder pickers and InfoBars.

Callers use these through the module — ``from ui import dialogs`` then
``dialogs.ask_directory(...)`` — never ``from ui.dialogs import ...``, so a
test can replace a dialog wholesale with ``dialogs.ask_directory = fake``.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox
from qfluentwidgets import InfoBar, InfoBarPosition, MessageBox


def ask_directory(parent, title: str, start_dir: str) -> str:
    """Ask for one existing directory; "" when the picker is cancelled."""
    return QFileDialog.getExistingDirectory(parent, title, start_dir) or ""


def show_warning_box(parent, title: str, text: str) -> None:
    """A modal warning box with a single OK button."""
    box = MessageBox(title, text, parent)
    box.cancelButton.hide()
    box.exec()


def show_error_box(parent, title: str, text: str) -> None:
    """A modal error box with a single OK button. parent may be None.

    The parentless case is the first-run "Setup failed" box, shown before
    any window exists. A Fluent MessageBox cannot take a None parent (its
    mask dialog reads the parent's geometry at once), so the parentless box
    is a plain critical message box instead — same one-button dismissal.
    """
    if parent is None:
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle(title)
        box.setText(text)
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.exec()
        return
    box = MessageBox(title, text, parent)
    box.cancelButton.hide()
    box.exec()


def show_error_bar(parent, title: str, text: str):
    """An error InfoBar at the top of parent; stays until it is closed.

    Returns the InfoBar so the caller can close it (only one is open at a
    time); duration -1 means it never dismisses itself.
    """
    return InfoBar.error(
        title=title,
        content=text,
        orient=Qt.Orientation.Horizontal,
        isClosable=True,
        position=InfoBarPosition.TOP,
        duration=-1,
        parent=parent,
    )
