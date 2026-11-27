"""List previous cases under the output folder."""

from __future__ import annotations

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .case_index import folder_key, forget_cases, merge_cases, refresh_index
from .cases import ImageCase, case_matches_filter, delete_case_folder
from .icons import app_icon
from .settings import output_dir


def _case_label(case: ImageCase) -> str:
    return (
        f"{case.folder.name if case.folder else ''}   "
        f"{case.device_name or case.device}   {case.phantom}   ({case.status})"
    )


class CaseListWorker(QThread):
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)
    updated = pyqtSignal(object)

    def __init__(self, output: str, settings: dict, parent=None):
        super().__init__(parent)
        self.output = output
        self.settings = settings

    def run(self):
        try:
            rows = refresh_index(
                self.output,
                list(self.settings.get("Phantoms") or []),
                list(self.settings.get("Machines") or []),
                on_progress=self.updated.emit,
            )
            self.finished_ok.emit(rows)
        except Exception as exc:
            self.failed.emit(str(exc))


def _file_names(case: ImageCase) -> list[str]:
    folder = case.folder
    if folder is None or not folder.is_dir():
        return []
    dicoms = [path for path in folder.glob("input*.dcm") if path.is_file()]
    names = []
    if dicoms:
        names.append(f"{len(dicoms)} DICOM file(s)")
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.lower() != ".dcm":
            names.append(path.name)
    return names


class OpenCaseDialog(QDialog):
    cases_deleted = pyqtSignal(object)

    def __init__(self, settings: dict, device_id: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Open Case")
        self.setWindowIcon(app_icon())
        self.resize(760, 480)
        self._settings = settings
        self._device_id = device_id
        self._rows: list[ImageCase] = []
        self._refreshing = False
        self.selected: ImageCase | None = None
        self.selected_rows: list[ImageCase] = []

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter")
        self.filter_edit.setClearButtonEnabled(True)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(300)
        self.filter_edit.textChanged.connect(lambda _text: self._filter_timer.start())
        self._filter_timer.timeout.connect(self._on_filter_changed)
        self.status_label = QLabel("Scanning cases…")
        self.status_label.setStyleSheet("color: #64748b;")
        self.case_list = QListWidget()
        self.case_list.setSortingEnabled(False)
        self.case_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.file_list = QListWidget()
        self.case_list.currentItemChanged.connect(self._on_case_changed)
        self.case_list.itemSelectionChanged.connect(self._on_selection)
        self.case_list.itemDoubleClicked.connect(self._accept_current)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_current)
        buttons.rejected.connect(self.reject)
        self.ok_button = buttons.button(QDialogButtonBox.Ok)
        self.ok_button.setText("Open")
        self.ok_button.setEnabled(False)
        self.delete_button = buttons.addButton("Delete", QDialogButtonBox.DestructiveRole)
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self._delete_selected)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filter"))
        filter_row.addWidget(self.filter_edit, 1)
        top = QHBoxLayout()
        top.addWidget(self.status_label)
        top.addStretch(1)

        lists = QSplitter(Qt.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("Cases"))
        left_layout.addWidget(self.case_list, 1)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(QLabel("Case files"))
        right_layout.addWidget(self.file_list, 1)
        lists.addWidget(left)
        lists.addWidget(right)
        lists.setStretchFactor(0, 3)
        lists.setStretchFactor(1, 2)

        layout = QVBoxLayout(self)
        layout.addLayout(filter_row)
        layout.addLayout(top)
        layout.addWidget(lists, 1)
        layout.addWidget(buttons)

    def show_rows(self, rows: list[ImageCase], refreshing: bool = False, merge: bool = False) -> None:
        incoming = list(rows)
        if merge:
            incoming = merge_cases(self._rows, incoming)
        self._refreshing = refreshing
        visible = self._visible(incoming)
        if self._same_visible(visible):
            self._rows = incoming
            self._publish_status(len(self._selected_cases()))
            return
        selected_keys = {folder_key(case.folder) for case in self._selected_cases() if case.folder is not None}
        current = self.case_list.currentItem()
        current_key = ""
        if current is not None:
            case = current.data(Qt.UserRole)
            if isinstance(case, ImageCase) and case.folder is not None:
                current_key = folder_key(case.folder)
        self._rows = incoming
        self._apply_rows(selected_keys, current_key)

    def show_error(self, message: str) -> None:
        self._refreshing = False
        if self._visible(self._rows):
            self.status_label.setText("Refresh failed. Showing the saved list.")
            return
        self.status_label.setText("Scan failed")
        self.case_list.clear()
        self.case_list.addItem(message)

    def _query(self) -> str:
        return self.filter_edit.text().strip()

    def _for_device(self, rows: list[ImageCase]) -> list[ImageCase]:
        wanted = self._device_id.lower()
        if not wanted:
            return list(rows)
        return [case for case in rows if case.device.lower() == wanted]

    def _visible(self, rows: list[ImageCase]) -> list[ImageCase]:
        query = self._query()
        return [case for case in self._for_device(rows) if case_matches_filter(case, query)]

    def _same_visible(self, visible: list[ImageCase]) -> bool:
        current = self._visible(self._rows)
        if len(current) != len(visible):
            return False
        return [_case_label(case) for case in current] == [_case_label(case) for case in visible]

    def _apply_rows(self, selected_keys: set[str] | None = None, current_key: str = ""):
        selected_keys = selected_keys or set()
        self.case_list.blockSignals(True)
        self.case_list.clear()
        self.file_list.clear()
        self.selected = None
        self.selected_rows = []
        current_item = None
        for case in self._visible(self._rows):
            item = QListWidgetItem(_case_label(case).strip())
            item.setData(Qt.UserRole, case)
            if case.status == "analyzed":
                item.setForeground(QColor("#15803d"))
            else:
                item.setForeground(QColor("#64748b"))
            self.case_list.addItem(item)
            key = folder_key(case.folder) if case.folder is not None else ""
            if key and key in selected_keys:
                item.setSelected(True)
            if key and key == current_key:
                current_item = item
        if current_item is not None:
            self.case_list.setCurrentItem(current_item)
        elif self.case_list.count() and not selected_keys:
            self.case_list.setCurrentRow(0)
        self.case_list.blockSignals(False)
        selected_count = len(self._selected_cases())
        self.ok_button.setEnabled(bool(selected_count))
        self.delete_button.setEnabled(bool(selected_count))
        self._publish_status(selected_count)
        current = self.case_list.currentItem()
        if current is not None and current.isSelected():
            case = current.data(Qt.UserRole)
            self._show_files(case if isinstance(case, ImageCase) else None)
        else:
            self.file_list.clear()

    def _publish_status(self, selected_count: int) -> None:
        shown = len(self._visible(self._rows))
        total = len(self._for_device(self._rows))
        filtered = bool(self._query())
        if selected_count > 1:
            text = f"{selected_count} cases selected"
        elif self._refreshing and shown == 0 and not filtered:
            text = "Scanning cases…"
        elif filtered:
            text = f"{shown} of {total} cases"
            if self._refreshing:
                text += ". Refreshing…"
        elif self._refreshing:
            text = f"{shown} cases. Refreshing…"
        else:
            text = f"{shown} cases. Ctrl+click or Shift+click selects several."
        self.status_label.setText(text)

    def _selected_cases(self) -> list[ImageCase]:
        cases = []
        for row in range(self.case_list.count()):
            item = self.case_list.item(row)
            if item is None or not item.isSelected():
                continue
            case = item.data(Qt.UserRole)
            if isinstance(case, ImageCase):
                cases.append(case)
        return cases

    def _show_files(self, case: ImageCase | None) -> None:
        self.file_list.clear()
        if case is None:
            return
        names = _file_names(case)
        if not names:
            self.file_list.addItem("(no case files)")
            return
        for name in names:
            self.file_list.addItem(name)

    def _on_case_changed(self, current, _previous):
        if current is None or not current.isSelected():
            return
        case = current.data(Qt.UserRole)
        self._show_files(case if isinstance(case, ImageCase) else None)

    def _on_selection(self):
        rows = self._selected_cases()
        self.ok_button.setEnabled(bool(rows))
        self.delete_button.setEnabled(bool(rows))
        self._publish_status(len(rows))
        current = self.case_list.currentItem()
        if current is not None and current.isSelected():
            case = current.data(Qt.UserRole)
            self._show_files(case if isinstance(case, ImageCase) else None)
        elif rows:
            self._show_files(rows[-1])
        else:
            self.file_list.clear()

    def _on_filter_changed(self) -> None:
        selected = {folder_key(case.folder) for case in self._selected_cases() if case.folder is not None}
        current = self.case_list.currentItem()
        current_key = ""
        if current is not None:
            case = current.data(Qt.UserRole)
            if isinstance(case, ImageCase) and case.folder is not None:
                current_key = folder_key(case.folder)
        self._apply_rows(selected, current_key)

    def _case_is_busy(self, case: ImageCase) -> bool:
        parent = self.parent()
        folder = case.folder
        if parent is None or folder is None:
            return False
        checker = getattr(parent, "case_is_busy", None)
        return bool(checker(folder)) if callable(checker) else False

    def _delete_selected(self) -> None:
        rows = self._selected_cases()
        if not rows:
            return
        busy = [case for case in rows if self._case_is_busy(case)]
        if busy:
            QMessageBox.information(
                self,
                "Open Case",
                "Wait for analysis to finish before deleting a case that is running.",
            )
            return
        count = len(rows)
        names = [case.folder.name if case.folder else "case" for case in rows[:8]]
        if count > len(names):
            names.append(f"and {count - 8} more")
        answer = QMessageBox.question(
            self,
            "Open Case",
            f"Delete {count} case(s) from the output folder?\n\n" + "\n".join(names),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        destination = output_dir(self._settings)
        removed: list[ImageCase] = []
        problems: list[str] = []
        for case in rows:
            label = case.folder.name if case.folder else "case"
            try:
                delete_case_folder(case, destination)
            except (OSError, ValueError) as exc:
                problems.append(f"{label}: {exc}")
                continue
            removed.append(case)
        if removed:
            try:
                forget_cases(destination, [case.folder for case in removed if case.folder is not None])
            except OSError as exc:
                problems.append(str(exc))
            gone = {folder_key(case.folder) for case in removed if case.folder is not None}
            self._rows = [case for case in self._rows if case.folder is None or folder_key(case.folder) not in gone]
            self.cases_deleted.emit([case.folder for case in removed if case.folder is not None])
            self._apply_rows()
        if problems:
            QMessageBox.warning(self, "Open Case", "\n".join(problems))

    def _accept_current(self, *_args):
        rows = self._selected_cases()
        if not rows:
            return
        self.selected_rows = rows
        self.selected = rows[0]
        self.accept()
