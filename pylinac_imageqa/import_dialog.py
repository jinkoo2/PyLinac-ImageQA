"""Pick a 2D or 3D series from a parsed folder."""

from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .cases import import_copy_count, store_imported_case
from .dicom_dump import first_dicom_file
from .icons import app_icon, set_button_icon
from .labeler_prompt import settings_with_labeler
from .dicom_scan import parse_named_child_folders
from .dicom_tags import show_dicom_tags
from .folders import archive_import_files, delete_folders, delete_import_files, find_empty_folders
from .match import MatchError, resolve_case
from .parse_cache import ParseCache, parse_cache_file
from .phantom_memory import (
    PhantomMemory,
    acquisition_signature,
    read_selection_file,
    remember_in_file,
    selection_file,
)
from .settings import import_patterns, output_dir, project_root

_PHANTOM_COLUMN = 13



_DATE_COLUMN = 3
_TIME_COLUMN = 4
_NUMBER_COLUMNS = (9, 12)  # Beam number, Files
# Columns whose first header click sorts newest / largest first.
_DESCENDING_FIRST = (_DATE_COLUMN, _TIME_COLUMN)


def row_values(item: dict) -> list[str]:
    """Text of every column except Phantom, in table order."""
    return [
        "3D" if int(item.get("dim") or 2) == 3 else "2D",
        str(item.get("patient") or ""),
        str(item.get("modality") or ""),
        str(item.get("date") or ""),
        str(item.get("time") or ""),
        str(item.get("description") or ""),
        str(item.get("plan_file") or ""),
        str(item.get("plan_name") or ""),
        str(item.get("beam_name") or ""),
        str(item.get("beam_number") or ""),
        str(item.get("operator") or ""),
        str(item.get("station") or ""),
        str(len(item.get("files") or [])),
    ]


def _sort_key(item: dict, column: int):
    """Sort key for one column, or None when the cell is empty."""
    if column == _PHANTOM_COLUMN:
        text = str(item.get("phantom") or "")
        return text.lower() or None
    values = row_values(item)
    text = values[column] if 0 <= column < len(values) else ""
    if not text:
        return None
    if column == _DATE_COLUMN:
        # Dates are YYYY-MM-DD and times HH:MM:SS, so text order is time order.
        return (text, values[_TIME_COLUMN])
    if column in _NUMBER_COLUMNS:
        try:
            return (0, float(text), "")
        except ValueError:
            return (1, 0.0, text.lower())
    return text.lower()


def sort_series(series: list[dict], column: int, descending: bool) -> list[dict]:
    """Rows sorted by one column. Empty cells go last in either direction, and
    equal rows keep their order."""
    filled = [item for item in series if _sort_key(item, column) is not None]
    empty = [item for item in series if _sort_key(item, column) is None]
    filled.sort(key=lambda item: _sort_key(item, column), reverse=descending)
    return filled + empty


def newest_first(series: list[dict]) -> list[dict]:
    """Sort by acquisition date and time, newest on top; rows without a date go last."""
    return sort_series(series, _DATE_COLUMN, True)


def _same_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def preview_folder(files: list[str]) -> Path:
    """Local folder for a labeler project. The source DICOM folder is left unchanged."""
    digest = hashlib.sha1("\n".join(files).encode("utf-8")).hexdigest()[:16]
    folder = Path(tempfile.gettempdir()) / "pylinac-imageqa" / "import-preview" / digest
    folder.mkdir(parents=True, exist_ok=True)
    return folder

class ScanWorker(QThread):
    finished_ok = pyqtSignal(object)
    folder_done = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(int)

    def __init__(self, folder: str, folder_regex: str | list[str], cache_path: str = "", parent=None):
        super().__init__(parent)
        self.folder = folder
        self.folder_regex = folder_regex
        self.cache_path = cache_path

    def run(self):
        try:
            stats: dict = {}

            def publish(batch: list[dict]) -> None:
                for row in batch:
                    row["source_folder"] = self.folder
                self.folder_done.emit(batch)

            rows = parse_named_child_folders(
                self.folder,
                self.folder_regex,
                progress=self.progress.emit,
                cache_path=self.cache_path or None,
                stats=stats,
                on_folder=publish,
            )
            for row in rows:
                row["source_folder"] = self.folder
            self.finished_ok.emit(
                {"series": rows, "reused": stats.get("reused", 0), "read": stats.get("read", 0)}
            )
        except Exception as exc:
            from .events import notify_event
            from .settings import load_settings

            notify_event(load_settings(), "error", "Import scan failed", str(exc))
            self.failed.emit(str(exc))


class ImportWorker(QThread):
    finished_ok = pyqtSignal(object, object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(int, int, str)

    def __init__(self, rows: list[dict], settings: dict, destination: str, parent=None):
        super().__init__(parent)
        self.rows = rows
        self.settings = settings
        self.destination = destination

    def run(self):
        try:
            cases = []
            problems: list[str] = []
            pending = []
            total = 0
            for series in self.rows:
                label = series.get("description") or series.get("modality") or "image"
                try:
                    case = resolve_case(series, self.settings)
                except MatchError as exc:
                    problems.append(f"{label}: {exc}")
                    continue
                pending.append((label, case))
                total += import_copy_count(case)
            done = 0
            self.progress.emit(0, total, "")
            for label, case in pending:
                def on_file(_path: str, label: str = str(label)) -> None:
                    nonlocal done
                    done += 1
                    self.progress.emit(done, total, label)

                try:
                    store_imported_case(case, Path(self.destination), on_file=on_file)
                except (OSError, ValueError, FileNotFoundError) as exc:
                    problems.append(f"{label}: {exc}")
                    continue
                cases.append(case)
            self.finished_ok.emit(cases, problems)
        except Exception as exc:
            from .events import notify_event

            notify_event(self.settings, "error", "Import failed", str(exc))
            self.failed.emit(str(exc))


class EmptyFolderWorker(QThread):
    finished_ok = pyqtSignal(object, object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(int)

    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self.folder = folder

    def run(self):
        try:
            found, errors = find_empty_folders(self.folder, progress=self.progress.emit)
            self.finished_ok.emit(found, errors)
        except Exception as exc:
            self.failed.emit(str(exc))


class EmptyFoldersDialog(QDialog):
    def __init__(self, folders: list[str], errors: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Remove Empty Folders")
        self.setWindowIcon(app_icon())
        self.resize(760, 480)
        count = len(folders)
        if count:
            text = f"{count} empty folder(s). Remove deletes these folders."
        else:
            text = "No empty folders were found."
        if errors:
            text += "\n" + errors[0]
        summary = QLabel(text)
        summary.setWordWrap(True)
        self.folder_list = QListWidget()
        self.folder_list.setAlternatingRowColors(True)
        self.folder_list.addItems(sorted(folders, key=str.lower))
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.remove_button = buttons.addButton("Remove", QDialogButtonBox.AcceptRole)
        self.remove_button.setEnabled(count > 0)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(summary)
        layout.addWidget(self.folder_list, 1)
        layout.addWidget(buttons)


class ImportDialog(QDialog):
    import_requested = pyqtSignal()
    dismissed = pyqtSignal()
    def __init__(
        self,
        settings: dict,
        folder: str = "",
        folder_regex: str | list[str] = "",
        machine_id: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Import Dicom Images")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.Window
            | Qt.WindowSystemMenuHint
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowMaximizeButtonHint
            | Qt.WindowCloseButtonHint
        )
        self.resize(1180, 560)
        self._series: list[dict] = []
        self._settings = settings
        self._memory = self._load_memory()
        self._filling_phantoms = False
        self._wait_cursor = False
        self._scan_gen = 0
        self._busy = False
        self._worker: QThread | None = None
        self.selected: dict | None = None
        self.selected_rows: list[dict] = []
        self.imported_cases: list = []
        self.import_problems: list[str] = []
        self._folder_regex = tuple(import_patterns(folder_regex))
        self._machine_id = str(machine_id or "")
        self._allow_close = False
        self._importing = False

        self.folder_edit = QLineEdit(folder)
        self.browse_button = QPushButton("Browse…")
        self.remove_empty_button = QPushButton("Remove Empty Folders")
        self.parse_button = QPushButton("Parse")
        self.clear_cache_button = QPushButton("Clear Parse Cache")
        self.clear_cache_button.setToolTip("Delete the saved parse for this machine. The next Parse reads every case folder.")
        self.browse_button.clicked.connect(self._browse_folder)
        self.remove_empty_button.clicked.connect(self._remove_empty_folders)
        self.parse_button.clicked.connect(self._parse)
        self.clear_cache_button.clicked.connect(self._clear_parse_cache)
        set_button_icon(self.browse_button, "folder")
        set_button_icon(self.remove_empty_button, "empty")
        set_button_icon(self.parse_button, "parse")
        set_button_icon(self.clear_cache_button, "empty")
        folder_row = QHBoxLayout()
        folder_row.addWidget(QLabel("Import folder"))
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(self.browse_button)
        folder_row.addWidget(self.remove_empty_button)
        folder_row.addWidget(self.parse_button)
        folder_row.addWidget(self.clear_cache_button)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.tags_button = QPushButton("Dicom Tags")
        self.tags_button.setEnabled(False)
        self.tags_button.clicked.connect(self._show_dicom_tags)
        set_button_icon(self.tags_button, "tags")
        self.view_button = QPushButton("View Image")
        self.view_button.setEnabled(False)
        self.view_button.clicked.connect(self._view_image)
        set_button_icon(self.view_button, "view")
        self.delete_button = QPushButton("Delete Images")
        self.delete_button.setEnabled(False)
        self.delete_button.setToolTip("Delete the selected images from the import folder.")
        self.delete_button.clicked.connect(self._delete_images)
        set_button_icon(self.delete_button, "remove")
        self.archive_button = QPushButton("Archive Images")
        self.archive_button.setEnabled(False)
        self.archive_button.setToolTip("Move the selected images to _archived under this import folder.")
        self.archive_button.clicked.connect(self._archive_images)
        set_button_icon(self.archive_button, "folder")
        tags_row = QHBoxLayout()
        tags_row.addWidget(self.tags_button)
        tags_row.addWidget(self.view_button)
        tags_row.addWidget(self.delete_button)
        tags_row.addWidget(self.archive_button)
        tags_row.addStretch(1)

        self.table = QTableWidget(0, 14)
        self.table.setHorizontalHeaderLabels(
            [
                "Kind",
                "Patient",
                "Modality",
                "Date",
                "Time",
                "Description",
                "Plan file",
                "Plan name",
                "Beam name",
                "Beam number",
                "Acquired by",
                "Station",
                "Files",
                "Phantom",
            ]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._on_selection)
        self.table.itemDoubleClicked.connect(self._accept_row)
        # Sorting is done on self._series (rows index into it), not by Qt.
        self._sort_column = _DATE_COLUMN
        self._sort_descending = True
        header = self.table.horizontalHeader()
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setSortIndicator(self._sort_column, Qt.DescendingOrder)
        header.sectionClicked.connect(self._on_header_clicked)
        header.setToolTip("Click a column header to sort. Click again to reverse.")

        self.summary = QLabel(
            "Parse reads case folders named yy-MM-dd_hh-mm-ss directly inside this folder. "
            "Ctrl+click or Shift+click selects several images."
        )
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color: #334155;")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_row)
        buttons.rejected.connect(self._dismiss)
        self.ok_button = buttons.button(QDialogButtonBox.Ok)
        self.cancel_button = buttons.button(QDialogButtonBox.Cancel)
        self.ok_button.setText("Import")
        self.ok_button.setEnabled(False)

        layout = QVBoxLayout(self)
        layout.addLayout(folder_row)
        layout.addWidget(self.progress)
        layout.addLayout(tags_row)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.summary)
        layout.addWidget(buttons)

    def folder_path(self) -> str:
        return self.folder_edit.text().strip()

    def set_import_source(self, folder: str, folder_regex: str | list[str], machine_id: str = "") -> None:
        folder = str(folder or "").strip()
        regex = tuple(import_patterns(folder_regex))
        self._machine_id = str(machine_id or "")
        if folder == self.folder_path() and regex == self._folder_regex:
            return
        self._scan_gen += 1
        self._release_worker()
        if self._busy:
            self._set_busy(False)
        self._folder_regex = regex
        self.folder_edit.setText(folder)
        self._fill_table([])
        self.summary.setText("")

    def closeEvent(self, event) -> None:
        if self._allow_close:
            super().closeEvent(event)
            return
        event.ignore()
        self._dismiss()

    def _dismiss(self) -> None:
        if self._importing:
            return
        self.dismissed.emit()
        self.hide()

    def show_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def done(self, result: int) -> None:
        self._scan_gen += 1
        self._set_busy(False)
        self._release_worker()
        super().done(result)

    def _set_busy(self, busy: bool, wait: bool = True) -> None:
        if busy == self._busy:
            return
        self._busy = busy
        self.folder_edit.setEnabled(not busy)
        self.browse_button.setEnabled(not busy)
        self.remove_empty_button.setEnabled(not busy)
        self.parse_button.setEnabled(not busy)
        self.clear_cache_button.setEnabled(not busy)
        selected = bool(self._selected_indexes())
        self.tags_button.setEnabled(not busy and selected)
        self.view_button.setEnabled(not busy and selected)
        self.delete_button.setEnabled(not busy and selected)
        self.archive_button.setEnabled(not busy and selected)
        if busy:
            self.ok_button.setEnabled(False)
            if wait:
                QApplication.setOverrideCursor(Qt.WaitCursor)
                self._wait_cursor = True
            self.progress.show()
            return
        if self._wait_cursor:
            QApplication.restoreOverrideCursor()
            self._wait_cursor = False
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        rows = self._selected_indexes()
        ready, _problems = self._resolved(rows) if rows else ([], [])
        self.ok_button.setEnabled(bool(ready))

    def _browse_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Import folder", self.folder_path() or "")
        if folder:
            self.folder_edit.setText(folder)

    def _remove_empty_folders(self) -> None:
        folder = self.folder_path()
        if not folder:
            self.summary.setText("Choose an import folder.")
            return
        if not Path(folder).is_dir():
            self.summary.setText("Import folder was not found.")
            return
        self._scan_gen += 1
        generation = self._scan_gen
        self._release_worker()
        self._set_busy(True)
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.summary.setText("Looking for empty folders…")
        worker = EmptyFolderWorker(folder)
        worker.progress.connect(lambda count, gen=generation: self._on_empty_progress(count, gen))
        worker.finished_ok.connect(
            lambda found, errors, gen=generation: self._on_empty_ok(found, errors, gen)
        )
        worker.failed.connect(lambda message, gen=generation: self._on_scan_fail(message, gen))
        self._worker = worker
        worker.start()

    def _show_dicom_tags(self) -> None:
        rows = self._selected_indexes()
        if not rows:
            self.summary.setText("Select an image to view its DICOM tags.")
            return
        series = self._series[rows[0]]
        files = [str(path) for path in (series.get("files") or [])]
        path = first_dicom_file(files)
        if path is None:
            self.summary.setText("The selected image file was not found.")
            return
        note = ""
        if int(series.get("dim") or 2) == 3 and len(files) > 1:
            note = f"First image of {len(files)}."
        show_dicom_tags(path, self, note)

    def _view_image(self) -> None:
        rows = self._selected_indexes()
        if not rows:
            self.summary.setText("Select an image to view.")
            return
        series = self._series[rows[0]]
        files = [str(path) for path in (series.get("files") or [])]
        if not any(Path(path).is_file() for path in files):
            QMessageBox.information(self, "View Image", "No DICOM file is available for this image.")
            return
        dim = 3 if int(series.get("dim") or 2) == 3 else 2
        settings = settings_with_labeler(self, self._settings, dim)
        if settings is None:
            return
        self._settings = settings
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if dim == 3:
                from .viewer_3d import launch_viewer
            else:
                from .viewer_2d import launch_viewer

            launch_viewer(settings, files, preview_folder(files))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            QMessageBox.critical(self, "View Image", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def _delete_images(self) -> None:
        rows = self._selected_indexes()
        if not rows:
            self.summary.setText("Select images to delete.")
            return
        chosen = [self._series[row] for row in rows]
        files: list[str] = []
        labels: list[str] = []
        for series in chosen:
            paths = [str(path) for path in (series.get("files") or [])]
            files.extend(paths)
            label = str(series.get("description") or series.get("modality") or "image")
            count = len(paths)
            labels.append(f"{label} ({count} file)" if count == 1 else f"{label} ({count} files)")
        if not files:
            self.summary.setText("The selected images have no files to delete.")
            return
        if len(chosen) == 1:
            question = f"Delete this image from the import folder?\n\n{labels[0]}"
        else:
            question = f"Delete {len(chosen)} images ({len(files)} files) from the import folder?\n\n" + "\n".join(labels)
        answer = QMessageBox.question(self, "Delete Images", question, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            self.summary.setText("Delete canceled.")
            return
        removed, errors = delete_import_files(self.folder_path(), files)
        self._drop_series(chosen, removed)
        if errors:
            self.summary.setText(f"Deleted {len(removed)} file(s). {errors[0]}")
            return
        self.summary.setText(f"Deleted {len(removed)} file(s) from the import folder.")

    def _archive_images(self) -> None:
        rows = self._selected_indexes()
        if not rows:
            self.summary.setText("Select images to archive.")
            return
        chosen = [self._series[row] for row in rows]
        files = [str(path) for series in chosen for path in (series.get("files") or [])]
        if not files:
            self.summary.setText("The selected images have no files to archive.")
            return
        moved, errors = archive_import_files(self.folder_path(), files)
        self._drop_series(chosen, moved)
        if errors:
            self.summary.setText(f"Archived {len(moved)} file(s). {errors[0]}")
            return
        self.summary.setText(f"Archived {len(moved)} file(s) to _archived.")

    def _drop_series(self, chosen: list[dict], gone_paths: list[str]) -> None:
        gone = {_same_path(path) for path in gone_paths}
        kept = []
        for series in self._series:
            series_files = [str(path) for path in (series.get("files") or [])]
            if series in chosen and series_files and all(_same_path(path) in gone for path in series_files):
                continue
            kept.append(series)
        self._fill_table(kept)

    def _clear_parse_cache(self) -> None:
        removed = ParseCache(self._parse_cache_path()).clear()
        if removed:
            self.summary.setText("Parse cache cleared. The next Parse reads every case folder.")
            return
        self.summary.setText("There is no parse cache for this machine.")

    def _parse(self) -> None:
        folder = self.folder_path()
        if not folder:
            self.summary.setText("Choose an import folder.")
            return
        if not self._folder_regex:
            self.summary.setText("This device has no import folder pattern.")
            return
        self._scan_gen += 1
        generation = self._scan_gen
        self._release_worker()
        self._set_busy(True, wait=False)
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self._fill_table([])
        self.summary.setText("Reading DICOM…")
        worker = ScanWorker(folder, self._folder_regex, str(self._parse_cache_path()))
        worker.progress.connect(lambda count, gen=generation: self._on_scan_progress(count, gen))
        worker.folder_done.connect(lambda batch, gen=generation: self._on_scan_folder(batch, gen))
        worker.finished_ok.connect(lambda rows, gen=generation: self._on_scan_ok(rows, gen))
        worker.failed.connect(lambda message, gen=generation: self._on_scan_fail(message, gen))
        self._worker = worker
        worker.start()

    def _release_worker(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is None:
            return
        try:
            worker.progress.disconnect()
            worker.finished_ok.disconnect()
            worker.failed.disconnect()
        except TypeError:
            pass
        worker.finished.connect(worker.deleteLater)

    def _on_empty_progress(self, count: int, generation: int) -> None:
        if generation != self._scan_gen:
            return
        self.summary.setText(f"Looking for empty folders… {count} folder(s)")

    def _on_empty_ok(self, found, errors, generation: int) -> None:
        if generation != self._scan_gen:
            return
        self._worker = None
        self._set_busy(False)
        folders = [str(path) for path in (found or [])]
        problems = list(errors or [])
        dialog = EmptyFoldersDialog(folders, problems, self)
        if dialog.exec_() != EmptyFoldersDialog.Accepted:
            if folders:
                self.summary.setText("Removal canceled.")
            else:
                text = "No empty folders were found."
                if problems:
                    text += " " + problems[0]
                self.summary.setText(text)
            return
        removed, delete_errors = delete_folders(folders)
        if delete_errors:
            self.summary.setText(f"Removed {removed} empty folder(s). {delete_errors[0]}")
            return
        self.summary.setText(f"Removed {removed} empty folder(s).")

    def _on_scan_progress(self, count: int, generation: int) -> None:
        if generation != self._scan_gen:
            return
        shown = len(self._series)
        listed = f" {shown} image(s) listed." if shown else ""
        self.summary.setText(f"Reading DICOM… {count} file(s).{listed}")

    def _on_scan_fail(self, message: str, generation: int) -> None:
        if generation != self._scan_gen:
            return
        self._worker = None
        self._importing = False
        self.cancel_button.setEnabled(True)
        self._set_busy(False)
        self.summary.setText(message)

    def _on_scan_ok(self, rows, generation: int) -> None:
        if generation != self._scan_gen:
            return
        self._worker = None
        self._set_busy(False)
        if isinstance(rows, dict):
            series = list(rows.get("series") or [])
            reused = int(rows.get("reused") or 0)
            read = int(rows.get("read") or 0)
        else:
            series = rows if isinstance(rows, list) else []
            reused = 0
            read = 0
        if len(self._series) != len(series):
            self._fill_table(series)
        if not series:
            self.summary.setText("No DICOM images were found in that folder.")
            return
        note = ""
        if reused and not read:
            note = f" All {reused} folder(s) were already parsed."
        elif reused:
            note = f" {reused} folder(s) reused, {read} read."
        self.summary.setText(f"{len(series)} image(s).{note} Ctrl+click or Shift+click selects several.")
        if series and not self._selected_indexes():
            self.table.selectRow(0)

    def _sorted(self, series: list[dict]) -> list[dict]:
        return sort_series(series, self._sort_column, self._sort_descending)

    def _on_header_clicked(self, column: int) -> None:
        if column == self._sort_column:
            self._sort_descending = not self._sort_descending
        else:
            self._sort_column = column
            self._sort_descending = column in _DESCENDING_FIRST
        self.table.horizontalHeader().setSortIndicator(
            column, Qt.DescendingOrder if self._sort_descending else Qt.AscendingOrder
        )
        if self._series:
            self._redraw(list(self._series))

    def _fill_table(self, series: list[dict]) -> None:
        self._memory = self._load_memory()
        self._series = self._sorted(series)
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._series))
        for row, item in enumerate(self._series):
            self._write_row(row, item)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(_PHANTOM_COLUMN, 180)
        self.ok_button.setEnabled(False)

    def _write_row(self, row: int, item: dict) -> None:
        for column, value in enumerate(row_values(item)):
            self.table.setItem(row, column, QTableWidgetItem(str(value)))
        self._set_phantom_cell(row, item)

    def _append_parsed(self, rows: list[dict]) -> None:
        if not rows:
            return
        start = len(self._series)
        picked = self._redraw(self._series + list(rows))
        if start == 0 or not picked:
            self.table.selectRow(0)
        else:
            self._on_selection()

    def _redraw(self, series: list[dict]) -> list[int]:
        """Show ``series`` in the current sort order. The rows the user picked
        stay selected while rows move around them. Returns their ids."""
        picked = [id(self._series[row]) for row in self._selected_indexes()]
        self._series = self._sorted(series)
        self.table.blockSignals(True)
        self.table.selectionModel().blockSignals(True)
        try:
            self.table.clearSelection()
            self.table.setRowCount(len(self._series))
            for row, item in enumerate(self._series):
                self._write_row(row, item)
            self.table.resizeColumnsToContents()
            self.table.setColumnWidth(_PHANTOM_COLUMN, 180)
            if picked:
                mode = self.table.selectionMode()
                self.table.setSelectionMode(QTableWidget.MultiSelection)
                for row, item in enumerate(self._series):
                    if id(item) in picked:
                        self.table.selectRow(row)
                self.table.setSelectionMode(mode)
        finally:
            self.table.selectionModel().blockSignals(False)
            self.table.blockSignals(False)
        return picked

    def _on_scan_folder(self, batch, generation: int) -> None:
        if generation != self._scan_gen:
            return
        rows = list(batch or [])
        self._append_parsed(rows)

    def _parse_cache_path(self):
        folder = output_dir(self._settings)
        base = folder if str(folder) else project_root()
        return parse_cache_file(base, self._machine_id)

    def _selection_path(self):
        folder = output_dir(self._settings)
        if str(folder):
            return selection_file(folder)
        return selection_file(project_root())

    def _load_memory(self) -> PhantomMemory:
        return PhantomMemory(read_selection_file(self._selection_path()))

    def _save_memory(self, series: dict, phantom_id: str) -> str:
        try:
            self._memory = remember_in_file(self._selection_path(), series, phantom_id)
        except OSError as exc:
            self._memory.remember(series, phantom_id)
            return f"Could not save the shared phantom choice.\n{self._selection_path()}\n{exc}"
        return ""

    def _phantom_choices(self, dim: int) -> list[tuple[str, str]]:
        choices = []
        for item in self._settings.get("Phantoms") or []:
            if int(item.get("dim") or 2) != dim:
                continue
            phantom_id = str(item.get("id") or "")
            if phantom_id:
                choices.append((phantom_id, str(item.get("name") or phantom_id)))
        return choices

    def _set_phantom_cell(self, row: int, series: dict) -> None:
        dim = 3 if int(series.get("dim") or 2) == 3 else 2
        recorded = self._memory.phantom_for(series)
        valid = {phantom_id for phantom_id, _name in self._phantom_choices(dim)}
        phantom_id = recorded if recorded in valid else ""
        series["phantom"] = phantom_id
        combo = QComboBox()
        combo.addItem("", "")
        selected = 0
        for index, (choice_id, name) in enumerate(self._phantom_choices(dim), start=1):
            combo.addItem(name, choice_id)
            if choice_id == phantom_id:
                selected = index
        combo.setCurrentIndex(selected)
        combo.currentIndexChanged.connect(lambda _index, row=row: self._on_phantom_picked(row))
        self.table.setCellWidget(row, _PHANTOM_COLUMN, combo)

    def _phantom_combo(self, row: int) -> QComboBox | None:
        widget = self.table.cellWidget(row, _PHANTOM_COLUMN)
        return widget if isinstance(widget, QComboBox) else None

    def _on_phantom_picked(self, row: int) -> None:
        if self._filling_phantoms or row < 0 or row >= len(self._series):
            return
        combo = self._phantom_combo(row)
        if combo is None:
            return
        phantom_id = str(combo.currentData() or "")
        series = self._series[row]
        save_error = self._save_memory(series, phantom_id)
        signature = acquisition_signature(series)
        self._filling_phantoms = True
        try:
            for other, item in enumerate(self._series):
                if acquisition_signature(item) != signature:
                    continue
                item["phantom"] = phantom_id
                other_combo = self._phantom_combo(other)
                if other_combo is None:
                    continue
                other_combo.blockSignals(True)
                other_combo.setCurrentIndex(max(other_combo.findData(phantom_id), 0))
                other_combo.blockSignals(False)
        finally:
            self._filling_phantoms = False
        self._on_selection()
        if save_error:
            self.summary.setText(self.summary.text() + "\n" + save_error)

    def _selected_indexes(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectionModel().selectedRows()})

    def _resolved(self, rows: list[int]) -> tuple[list[dict], list[str]]:
        ready: list[dict] = []
        problems: list[str] = []
        for row in rows:
            series = self._series[row]
            label = series.get("description") or series.get("modality") or f"row {row + 1}"
            try:
                resolve_case(series, self._settings)
            except MatchError as exc:
                problems.append(f"{label}: {exc}")
                continue
            ready.append(series)
        return ready, problems

    def _on_selection(self):
        rows = self._selected_indexes()
        self.tags_button.setEnabled(bool(rows))
        self.view_button.setEnabled(bool(rows))
        self.delete_button.setEnabled(bool(rows))
        self.archive_button.setEnabled(bool(rows))
        if self._busy:
            ready, _problems = self._resolved(rows) if rows else ([], [])
            self.ok_button.setEnabled(bool(ready))
            return
        if not rows:
            self.ok_button.setEnabled(False)
            self.summary.setText("Select one or more images. Use Ctrl+click or Shift+click for several.")
            return
        ready, problems = self._resolved(rows)
        self.ok_button.setEnabled(bool(ready))
        if len(rows) == 1 and ready:
            case = resolve_case(ready[0], self._settings)
            phantom = case.phantom or "(choose on the case)"
            operator = case.performed_by or "(not in the DICOM header)"
            when = " ".join(part for part in (case.performed_date, case.performed_time) if part)
            when = when or "(not in the DICOM header)"
            self.summary.setText(
                f"Machine {case.device_name}    Site {case.site}    "
                f"Performed by {operator}    Date {when}    Phantom {phantom}"
            )
            return
        if len(rows) == 1 and problems:
            self.summary.setText(problems[0])
            return
        text = f"{len(ready)} of {len(rows)} selected images will be imported."
        if problems:
            text += "\n" + problems[0]
        self.summary.setText(text)

    def _accept_row(self, *_args):
        if self._busy or self._importing:
            return
        ready, _problems = self._resolved(self._selected_indexes())
        if not ready:
            return
        destination = output_dir(self._settings)
        if not str(destination):
            self.summary.setText("Set the output folder in Settings.")
            return
        self.selected_rows = ready
        self.selected = ready[0]
        self.imported_cases = []
        self.import_problems = []
        total = sum(len(series.get("files") or []) for series in ready)
        self._scan_gen += 1
        generation = self._scan_gen
        self._release_worker()
        self._importing = True
        self.cancel_button.setEnabled(False)
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(0)
        self.progress.setFormat("Importing %v of %m")
        self.progress.setTextVisible(True)
        self._set_busy(True, wait=False)
        self.summary.setText("Importing…")
        worker = ImportWorker(ready, self._settings, str(destination))
        worker.progress.connect(
            lambda done, count, label, gen=generation: self._on_import_progress(done, count, label, gen)
        )
        worker.finished_ok.connect(
            lambda cases, problems, gen=generation: self._on_import_ok(cases, problems, gen)
        )
        worker.failed.connect(lambda message, gen=generation: self._on_scan_fail(message, gen))
        self._worker = worker
        worker.start()

    def _on_import_progress(self, done: int, total: int, label: str, generation: int) -> None:
        if generation != self._scan_gen:
            return
        total = max(int(total), 1)
        self.progress.setMaximum(total)
        self.progress.setValue(min(int(done), total))
        name = f"{label} — " if label else ""
        self.summary.setText(f"Importing {name}{done} of {total} file(s)")

    def _on_import_ok(self, cases, problems, generation: int) -> None:
        if generation != self._scan_gen:
            return
        self._worker = None
        self.imported_cases = list(cases or [])
        self.import_problems = list(problems or [])
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.show()
        self.summary.setText("Opening the case…")
        QApplication.processEvents()
        self.import_requested.emit()
        self._importing = False
        self.cancel_button.setEnabled(True)
        self._set_busy(False)
        self.hide()
