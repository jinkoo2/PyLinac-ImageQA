"""Pylinac-ImageQA window, laid out like CTQA-CatPhan."""

from __future__ import annotations

import getpass
import logging

from PyQt5.QtCore import Qt, QSettings, QSize, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .analysis import phantom_config_path, run_case
from .docuforms import submit_case
from .emailer import send_analysis_report
from .icons import app_icon, app_pixmap, button_icon
from .case_page import CasePage
from .case_index import cached_cases, folder_key, remember_case
from .cases import ImageCase, case_title, load_case, relocate_case, write_case
from .import_dialog import ImportDialog
from .open_dialog import CaseListWorker, OpenCaseDialog
from .settings import SettingsError, load_settings, machine_import_folder, output_dir, save_settings
from .settings_dialog import SettingsDialog
from .user_settings_dialog import UserSettingsDialog

logger = logging.getLogger(__name__)
APP_TITLE = "Pylinac-ImageQA"


def _install_exception_notify() -> None:
    """Email and webhook an exception that escapes the window."""
    import sys

    previous = sys.excepthook

    def hook(exc_type, value, traceback):
        try:
            from .events import notify_event
            from .settings import load_settings

            notify_event(load_settings(), "error", exc_type.__name__, str(value))
        except Exception:
            pass
        previous(exc_type, value, traceback)

    sys.excepthook = hook


class AnalyzeWorker(QThread):
    log_line = pyqtSignal(str)
    finished_ok = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self, case: ImageCase, settings: dict, parent=None):
        super().__init__(parent)
        self.case = case
        self.settings = settings

    def run(self):
        try:
            run_case(self.case, self.settings, self.log_line.emit)
            folder = "" if self.case.folder is None else str(self.case.folder)
            self.finished_ok.emit(folder)
        except Exception as exc:
            logger.exception("analysis failed")
            from .events import notify_event

            notify_event(self.settings, "error", "Analysis failed", str(exc))
            self.failed.emit(str(exc))


class DocuFormsWorker(QThread):
    finished_ok = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, case: ImageCase, settings: dict, parent=None):
        super().__init__(parent)
        self.case = case
        self.settings = settings

    def run(self):
        try:
            self.finished_ok.emit(submit_case(self.case, self.settings))
        except Exception as exc:
            logger.exception("DocuForms push failed")
            from .events import notify_event

            notify_event(self.settings, "error", "DocuForms push failed", str(exc))
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(app_icon())
        self.resize(1120, 840)
        self.settings = load_settings()
        self.qs = QSettings("MachineQA", "PylinacImageQA")
        self._list_worker: QThread | None = None
        self._worker: AnalyzeWorker | None = None
        self._busy_page: CasePage | None = None
        self._open_dialog: OpenCaseDialog | None = None
        self._import_dialog: ImportDialog | None = None

        self.hint = QLabel(
            "Choose one of your machines, then Import Dicom Images. Parse reads case folders named "
            "yy-MM-dd_hh-mm-ss in {import root}/{machine id}. "
            "Machine, site, performed by, and date come from that DICOM header. "
            "Import copies the image into the output folder. "
            "Run Analysis on the case tab runs pylinac on those copied files. "
            "The gear beside it edits that case's analysis parameters.\n\n"
            "Open Case: review previous cases already in the output folder. "
            "Filter the list, then open or delete the selected cases. "
            "The saved list appears immediately and refreshes in the background. "
            "Ctrl+click or Shift+click opens several at once.\n\n"
            "Push to DocuForms sends the analysis to DocuForms2."
        )
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: #64748b;")
        empty = QWidget()
        empty.setStyleSheet("QWidget { background: #ffffff; }")
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(16, 16, 16, 16)
        empty_layout.addWidget(self.hint)
        empty_layout.addStretch(1)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self._close_case_tab)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.stack = QStackedWidget()
        self.stack.addWidget(empty)
        self.stack.addWidget(self.tabs)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_heading())
        layout.addWidget(self._build_toolbar())
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.statusBar().showMessage("Ready")
        self._refresh_heading()

    def closeEvent(self, event):
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, APP_TITLE, "Wait for analysis to finish before quitting.")
            event.ignore()
            return
        self._save_window()
        self._save_machine_selection()
        if self._import_dialog is not None:
            self._import_dialog._allow_close = True
        super().closeEvent(event)

    def show_saved(self) -> None:
        geometry = self.qs.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        state = int(self.qs.value("window_state", 0) or 0)
        if state & int(Qt.WindowFullScreen):
            self.showFullScreen()
            return
        if state & int(Qt.WindowMaximized):
            self.showMaximized()
            return
        self.show()

    def _save_window(self) -> None:
        state = int(self.windowState())
        if state & int(Qt.WindowMinimized):
            state &= ~int(Qt.WindowMinimized)
        self.qs.setValue("geometry", self.saveGeometry())
        self.qs.setValue("window_state", state)
        self.qs.sync()

    def _make_action(self, text, icon_name, slot, shortcut=None):
        action = QAction(button_icon(icon_name, 22), text, self)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(slot)
        self.addAction(action)
        return action

    def _tool_button(self, action: QAction) -> QToolButton:
        button = QToolButton()
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        button.setIconSize(QSize(20, 20))
        button.setAutoRaise(True)
        return button

    def _build_heading(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("appHeading")
        bar.setStyleSheet(
            """
            QWidget#appHeading { background: #1f3a5f; }
            QWidget#appHeading QLabel { color: #f8fafc; background: transparent; }
            """
        )
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(app_pixmap(28))
        title = QLabel(APP_TITLE)
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.heading_institution = QLabel()
        self.heading_institution.setStyleSheet("color: #cbd5e1;")
        self.heading_user = QLabel()
        self.heading_user.setStyleSheet("font-weight: 600;")
        layout.addWidget(mark)
        layout.addWidget(title)
        layout.addWidget(self.heading_institution)
        layout.addStretch(1)
        layout.addWidget(self.heading_user)
        return bar

    def _refresh_heading(self) -> None:
        institution = str(self.settings.get("Institution") or "")
        self.heading_institution.setText(institution)
        self.heading_institution.setVisible(bool(institution))
        self.heading_user.setText(getpass.getuser())

    def _build_toolbar(self) -> QWidget:
        self.import_act = self._make_action("Import Dicom Images", "import", self.import_case, "Ctrl+I")
        self.open_act = self._make_action("Open Case", "folder", self.open_case, "Ctrl+O")
        settings_act = self._make_action("Settings", "settings", self.open_settings, "Ctrl+,")
        user_act = self._make_action("User Settings", "user", self.open_user_settings)
        help_act = self._make_action("Help", "help", self._show_help)
        run_act = QAction("Run Analysis", self)
        run_act.setShortcut("Ctrl+R")
        run_act.triggered.connect(self._run_current_case)
        self.addAction(run_act)

        panel = QWidget()
        panel.setStyleSheet(
            "QWidget { background: #f3f4f6; }"
            "QToolButton { padding: 4px 8px; }"
        )
        self.machine_combo = QComboBox()
        self.machine_combo.setMinimumWidth(180)
        self.machine_combo.currentIndexChanged.connect(self._save_machine_selection)
        self._fill_my_machines()

        layout = QHBoxLayout(panel)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(8)
        layout.addWidget(QLabel("My Machines"))
        layout.addWidget(self.machine_combo)
        layout.addWidget(self._tool_button(self.import_act))
        layout.addWidget(self._tool_button(self.open_act))
        layout.addStretch(1)
        layout.addWidget(self._tool_button(settings_act))
        layout.addWidget(self._tool_button(user_act))
        layout.addWidget(self._tool_button(help_act))
        return panel

    def _fill_my_machines(self) -> None:
        from .users import current_user_profile, machines_for_profile

        preferred = str(self.qs.value("selected_device", "") or "")
        self._my_machine_rows = machines_for_profile(self.settings, current_user_profile())
        self.machine_combo.blockSignals(True)
        self.machine_combo.clear()
        for machine in self._my_machine_rows:
            machine_id = str(machine.get("id") or "")
            name = str(machine.get("name") or machine_id)
            site = str(machine.get("site") or "")
            label = f"{name} ({site})" if site else name
            self.machine_combo.addItem(label, machine_id)
        index = self.machine_combo.findData(preferred)
        self.machine_combo.setCurrentIndex(index if index >= 0 else 0)
        self.machine_combo.blockSignals(False)
        self.machine_combo.setEnabled(bool(self._my_machine_rows))

    def _save_machine_selection(self) -> None:
        self.qs.setValue("selected_device", str(self.machine_combo.currentData() or ""))
        self.qs.sync()
        self._apply_import_folder()

    def _selected_machine(self) -> dict | None:
        device_id = str(self.machine_combo.currentData() or "")
        for machine in getattr(self, "_my_machine_rows", []):
            if str(machine.get("id") or "").lower() == device_id.lower():
                return machine
        return None

    def _notify_choose_machines(self) -> None:
        QMessageBox.information(
            self,
            APP_TITLE,
            "Select the machines you use under User Settings.",
        )
        self.open_user_settings()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if getattr(self, "_my_machines_notice_shown", False):
            return
        self._my_machines_notice_shown = True
        if not getattr(self, "_my_machine_rows", []):
            self._notify_choose_machines()

    def _apply_import_folder(self) -> None:
        dialog = self._import_dialog
        machine = self._selected_machine()
        if dialog is None or machine is None:
            return
        dialog.set_import_source(
            machine_import_folder(self.settings, machine),
            machine.get("import_folder_regex") or [],
            str(machine.get("id") or ""),
        )

    def import_case(self):
        machine = self._selected_machine()
        if machine is None:
            self._notify_choose_machines()
            return
        folder = machine_import_folder(self.settings, machine)
        regex = machine.get("import_folder_regex") or []
        machine_id = str(machine.get("id") or "")
        if self._import_dialog is None:
            dialog = ImportDialog(
                self.settings,
                folder=folder,
                folder_regex=regex,
                machine_id=machine_id,
                parent=self,
            )
            dialog.import_requested.connect(self._import_selected)
            self._import_dialog = dialog
        else:
            self._import_dialog._settings = self.settings
            self._import_dialog.set_import_source(folder, regex, machine_id)
        self._import_dialog.show_window()

    def _import_selected(self) -> None:
        dialog = self._import_dialog
        if dialog is None:
            return
        destination = output_dir(self.settings)
        if not str(destination):
            QMessageBox.warning(self, APP_TITLE, "Set the output folder in Settings.")
            return
        opened = 0
        problems = list(dialog.import_problems)
        for case in dialog.imported_cases:
            try:
                remember_case(case, destination)
            except OSError:
                pass
            self._open_tab(case)
            opened += 1
        if problems:
            QMessageBox.warning(self, APP_TITLE, "\n\n".join(problems))
        if opened:
            self.statusBar().showMessage(f"Imported {opened} image(s)")
        elif problems:
            self.statusBar().showMessage("Import did not finish")
        else:
            self.statusBar().showMessage("Machine was not recognized")

    def open_case(self):
        if self._open_dialog is not None:
            self._open_dialog.raise_()
            self._open_dialog.activateWindow()
            return
        machine = self._selected_machine()
        if machine is None:
            self._notify_choose_machines()
            return
        folder = output_dir(self.settings)
        if not str(folder):
            QMessageBox.warning(self, APP_TITLE, "Set the output folder in Settings.")
            return
        if not folder.is_dir():
            QMessageBox.warning(self, APP_TITLE, f"Output folder was not found:\n{folder}")
            return
        dialog = OpenCaseDialog(self.settings, str(machine.get("id") or ""), self)
        dialog.cases_deleted.connect(self._on_cases_deleted)
        dialog.show_rows(cached_cases(folder), refreshing=True)
        self._open_dialog = dialog
        if self._list_worker is None or not self._list_worker.isRunning():
            worker = CaseListWorker(str(folder), self.settings, self)
            worker.updated.connect(self._on_cases_progress)
            worker.finished_ok.connect(self._on_cases_ok)
            worker.failed.connect(self._on_cases_fail)
            self._list_worker = worker
            worker.start()
        self.statusBar().showMessage("Refreshing cases…")
        accepted = dialog.exec_() == OpenCaseDialog.Accepted
        chosen = list(dialog.selected_rows)
        if not chosen and isinstance(dialog.selected, ImageCase):
            chosen = [dialog.selected]
        self._open_dialog = None
        if not accepted or not chosen:
            self.statusBar().showMessage("Ready")
            return
        opened = 0
        phantoms = list(self.settings.get("Phantoms") or [])
        machines = list(self.settings.get("Machines") or [])
        for selected in chosen:
            if selected.folder is None:
                continue
            loaded = load_case(selected.folder, phantoms, machines)
            self._open_tab(loaded or selected)
            opened += 1
        if opened:
            self.statusBar().showMessage(f"Opened {opened} case(s)")

    def _on_cases_progress(self, rows) -> None:
        dialog = self._open_dialog
        if dialog is not None:
            dialog.show_rows(rows if isinstance(rows, list) else [], refreshing=True, merge=True)

    def _on_cases_fail(self, message: str) -> None:
        self._list_worker = None
        dialog = self._open_dialog
        if dialog is not None:
            dialog.show_error(message)
            self.statusBar().showMessage("Could not refresh cases")
            return
        self.statusBar().showMessage("Could not list cases")
        QMessageBox.critical(self, APP_TITLE, message)

    def _on_cases_ok(self, rows) -> None:
        self._list_worker = None
        dialog = self._open_dialog
        if dialog is None:
            return
        dialog.show_rows(rows if isinstance(rows, list) else [], refreshing=False)

    def case_is_busy(self, folder) -> bool:
        page = self._busy_page
        if page is None or page.case.folder is None:
            return False
        return folder_key(page.case.folder) == folder_key(folder)

    def _on_cases_deleted(self, folders: object) -> None:
        if not isinstance(folders, list):
            return
        keys = {folder_key(path) for path in folders}
        for index in range(self.tabs.count() - 1, -1, -1):
            page = self.tabs.widget(index)
            if not isinstance(page, CasePage) or page.case.folder is None:
                continue
            if folder_key(page.case.folder) not in keys:
                continue
            self.tabs.removeTab(index)
            page.deleteLater()
        self._show_tabs(self.tabs.count() > 0)
        self._on_tab_changed(self.tabs.currentIndex())
        self.statusBar().showMessage("Ready")

    def open_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec_() != SettingsDialog.Accepted:
            return
        self.settings = dialog.values()
        save_settings(self.settings)
        self.settings = load_settings()
        if self._import_dialog is not None:
            self._import_dialog._settings = self.settings
        self._fill_my_machines()
        self._apply_import_folder()
        self._refresh_heading()
        self.statusBar().showMessage("Settings saved")

    def open_user_settings(self):
        UserSettingsDialog(self.settings, self).exec_()
        self._fill_my_machines()
        self._apply_import_folder()

    def _current_page(self) -> CasePage | None:
        page = self.tabs.currentWidget()
        return page if isinstance(page, CasePage) else None

    def _show_tabs(self, show: bool) -> None:
        self.stack.setCurrentIndex(1 if show and self.tabs.count() else 0)

    def _open_tab(self, case: ImageCase) -> None:
        page = CasePage(case, self.settings, self)
        page.run_requested.connect(lambda p=page: self._run_case(p))
        page.docuforms_requested.connect(lambda p=page: self._push_to_docuforms(p))
        index = self.tabs.addTab(page, case_title(case))
        self.tabs.setCurrentIndex(index)
        self._show_tabs(True)
        self.setWindowTitle(f"{APP_TITLE} - {case_title(case)}")

    def _close_case_tab(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if widget is self._busy_page:
            QMessageBox.information(self, APP_TITLE, "Wait for analysis to finish before closing this tab.")
            return
        self.tabs.removeTab(index)
        if widget is not None:
            widget.deleteLater()
        self._show_tabs(self.tabs.count() > 0)
        self._on_tab_changed(self.tabs.currentIndex())

    def _on_tab_changed(self, index: int) -> None:
        page = self.tabs.widget(index) if index >= 0 else None
        if isinstance(page, CasePage):
            self.setWindowTitle(f"{APP_TITLE} - {page.title()}")
            return
        self.setWindowTitle(APP_TITLE)

    def _run_current_case(self) -> None:
        page = self._current_page()
        if page is not None:
            self._run_case(page)

    def _run_case(self, page: CasePage) -> None:
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, APP_TITLE, "Analysis is already running.")
            return
        page.sync_phantom()
        case = page.case
        if not case.phantom:
            QMessageBox.warning(self, APP_TITLE, "Choose a phantom, then run the analysis.")
            return
        if not case.site or not case.device:
            QMessageBox.warning(self, APP_TITLE, "This image has no machine, so the site is unknown.")
            return
        config = phantom_config_path(case)
        if not config.is_file():
            QMessageBox.warning(self, APP_TITLE, f"Phantom config not found:\n{config}")
            return
        destination = output_dir(self.settings)
        if not str(destination):
            QMessageBox.warning(self, APP_TITLE, "Set the output folder in Settings.")
            return
        relocate_case(case, destination)
        try:
            destination.mkdir(parents=True, exist_ok=True)
            write_case(case)
        except OSError as exc:
            QMessageBox.critical(self, APP_TITLE, f"Could not create the case folder:\n{exc}")
            return
        try:
            remember_case(case, destination)
        except OSError:
            pass
        page.path_hint.setText(str(case.folder))
        page.set_busy(True)
        self._busy_page = page
        self.import_act.setEnabled(False)
        self.statusBar().showMessage(f"Analyzing {case.folder.name}…")
        worker = AnalyzeWorker(case, self.settings, self)
        worker.log_line.connect(lambda line, p=page: self._on_analysis_log(p, line))
        worker.finished_ok.connect(self._on_analysis_ok)
        worker.failed.connect(self._on_analysis_fail)
        self._worker = worker
        worker.start()

    def _on_analysis_log(self, page: CasePage, line: str) -> None:
        self.statusBar().showMessage(line[:180])
        if page.case.folder is not None:
            page.path_hint.setText(str(page.case.folder))

    def _on_analysis_ok(self, folder: str) -> None:
        page = self._busy_page
        self._busy_page = None
        self._worker = None
        self.import_act.setEnabled(True)
        if page is not None:
            loaded = None
            if folder:
                loaded = load_case(
                    folder,
                    list(self.settings.get("Phantoms") or []),
                    list(self.settings.get("Machines") or []),
                )
            if loaded is not None:
                page.apply_case(loaded)
            else:
                page.case.status = "analyzed"
                page.set_busy(False)
                page.reload()
            page.set_busy(False)
            index = self.tabs.indexOf(page)
            if index >= 0:
                self.tabs.setTabText(index, page.title())
            self.statusBar().showMessage(f"Analysis finished: {page.case.folder.name if page.case.folder else ''}")
            finished = page.case
        else:
            self.statusBar().showMessage("Analysis finished.")
            finished = None
        note = self._report_email_note(finished)
        QMessageBox.information(self, APP_TITLE, "Analysis finished." + note)

    def _report_email_note(self, case: ImageCase | None) -> str:
        if case is None:
            return ""
        try:
            mailed = send_analysis_report(case, self.settings)
        except Exception:
            logger.exception("report email failed")
            return "\n\nThe report email could not be sent."
        if mailed.sent:
            return "\n\nReport emailed to " + ", ".join(mailed.sent) + "."
        if mailed.reason:
            return "\n\nReport email was not sent: " + mailed.reason
        return ""

    def _on_analysis_fail(self, message: str) -> None:
        page = self._busy_page
        self._busy_page = None
        self._worker = None
        self.import_act.setEnabled(True)
        if page is not None:
            page.set_busy(False)
            if page.case.folder is not None:
                loaded = load_case(
                    page.case.folder,
                    list(self.settings.get("Phantoms") or []),
                    list(self.settings.get("Machines") or []),
                )
                if loaded is not None:
                    page.apply_case(loaded)
        self.statusBar().showMessage("Analysis failed")
        QMessageBox.critical(self, APP_TITLE, message)

    def _push_to_docuforms(self, page: CasePage) -> None:
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, APP_TITLE, "Wait for the current task to finish.")
            return
        folder = page.case.folder
        if folder is None or not (folder / "result.json").is_file():
            QMessageBox.warning(self, APP_TITLE, "Run Analysis before pushing to DocuForms.")
            return
        page.set_busy(True)
        self._busy_page = page
        self.import_act.setEnabled(False)
        self.statusBar().showMessage("Pushing to DocuForms…")
        worker = DocuFormsWorker(page.case, self.settings, self)
        worker.finished_ok.connect(self._on_docuforms_ok)
        worker.failed.connect(self._on_docuforms_fail)
        self._worker = worker
        worker.start()

    def _finish_docuforms(self) -> CasePage | None:
        page = self._busy_page
        self._busy_page = None
        self._worker = None
        self.import_act.setEnabled(True)
        if page is not None:
            page.set_busy(False)
        return page

    def _on_docuforms_ok(self, result: object) -> None:
        self._finish_docuforms()
        info = result if isinstance(result, dict) else {}
        form = str(info.get("form_id") or "")
        created = " The form was created." if info.get("created") else ""
        self.statusBar().showMessage(f"Pushed to DocuForms {form}")
        QMessageBox.information(self, APP_TITLE, f"Pushed to DocuForms.\n{form}{created}")

    def _on_docuforms_fail(self, message: str) -> None:
        self._finish_docuforms()
        self.statusBar().showMessage("DocuForms push failed")
        QMessageBox.critical(self, APP_TITLE, message)

    def _show_help(self):
        QMessageBox.information(
            self,
            APP_TITLE,
            "Import Dicom Images\n"
            "1. Choose one of your machines. Import Dicom Images opens {import root}/{machine id}. "
            "Parse reads only the direct case folders named yy-MM-dd_hh-mm-ss. "
            "Clear Parse Cache deletes the saved parse for this machine so the next Parse reads every folder.\n"
            "2. Select one or more 2D or 3D images from the list. "
            "View Image opens the selected image in Image Labeler before it is imported: "
            "Image Labeler 2D when Kind is 2D, and Image Labeler 3D when Kind is 3D. "
            "Delete Images removes the selected images from the import folder after confirmation. "
            "Archive Images moves them to _archived under the import folder, inside a folder with the same case name.\n"
            "3. Machine is taken from StationName or DeviceSerialNumber. "
            "Site comes from that machine. Performed by is OperatorsName. "
            "Date is the acquisition, series, or study date.\n"
            "4. Import copies the DICOM files into the output folder. "
            "Run Analysis runs pylinac on those copied files. "
            "The gear beside Run Analysis edits parameters for this site, device, and phantom.\n"
            "5. Push to DocuForms sends result.json and result.pdf to DocuForms2. "
            "The form id is pylinac_imageqa_{site}_{device}_{phantom}, and the form is created the first time.\n\n"
            "Open Case lists previous cases for the device selected on the toolbar. "
            "The saved list appears immediately, then a refresh updates it. "
            "Type in Filter to keep cases whose folder, machine, phantom, status, or date contains that text. "
            "Select one or more, then Open or Delete. Ctrl+click or Shift+click selects several.\n\n"
            "View Image opens Image Labeler 3D for a 3D case and Image Labeler 2D for a 2D case. "
            "After a Jaw Calibration analysis, View Image also draws the detected points. "
            "View Baseline Case opens the baseline workspace named by baseline_case_file "
            "in that config's data folder. "
            "Image Labeler paths are stored in local.json beside the program. "
            "View Image asks you to select the program when that file or the executable is missing.\n\n"
            "A 3D image uses CatPhan when that is the only 3D phantom. "
            "A 2D image uses the series description when it names the phantom; otherwise choose one on the case.",
        )


def run_app() -> int:
    _install_exception_notify()
    app = QApplication.instance() or QApplication([])
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MachineQA.PylinacImageQA")
    except Exception:
        pass
    icon = app_icon()
    app.setWindowIcon(icon)
    font = app.font()
    font.setPointSize(max(font.pointSize() + 3, 13))
    app.setFont(font)
    try:
        window = MainWindow()
    except SettingsError as exc:
        QMessageBox.critical(None, APP_TITLE, str(exc))
        return 1
    window.show_saved()
    return app.exec_()
