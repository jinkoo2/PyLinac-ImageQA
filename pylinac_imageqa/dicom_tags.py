"""Dialog that shows one DICOM file in dcmdump style."""

from __future__ import annotations

from pathlib import Path

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

from .dicom_dump import filter_dump_lines, format_dicom_dump
from .icons import app_icon


def show_dicom_tags(path: str | Path, parent=None, note: str = "") -> None:
    file_path = Path(path)
    try:
        text = format_dicom_dump(file_path)
    except Exception as exc:
        QMessageBox.warning(
            parent,
            "Dicom Tags",
            f"Could not read DICOM tags:\n{file_path}\n\n{exc}",
        )
        return
    dialog = DicomTagsDialog(file_path, text, note, parent)
    dialog.exec_()


class DicomTagsDialog(QDialog):
    def __init__(self, path: Path, text: str, note: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dicom Tags")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.Window
            | Qt.WindowSystemMenuHint
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowMaximizeButtonHint
            | Qt.WindowCloseButtonHint
        )
        self.resize(920, 680)
        title = str(path)
        if note:
            title = f"{path}\n{note}"
        self._lines = text.splitlines()
        heading = QLabel(title)
        heading.setWordWrap(True)
        heading.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter tags, for example patient")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_count = QLabel()
        self.filter_count.setStyleSheet("color: #64748b;")
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter"))
        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.filter_count)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(200)
        self.filter_edit.textChanged.connect(lambda _text: self._filter_timer.start())
        self._filter_timer.timeout.connect(self._apply_filter)
        self.dump = QPlainTextEdit()
        self.dump.setReadOnly(True)
        self.dump.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.dump.setFont(QFont("Consolas", 10))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addLayout(filter_row)
        layout.addWidget(self.dump, 1)
        layout.addWidget(buttons)
        self._apply_filter()
        self.filter_edit.setFocus()

    def _apply_filter(self) -> None:
        shown = filter_dump_lines(self._lines, self.filter_edit.text())
        self.dump.setPlainText("\n".join(shown))
        if self.filter_edit.text().strip():
            self.filter_count.setText(f"{len(shown)} of {len(self._lines)}")
            return
        self.filter_count.setText(str(len(self._lines)))
