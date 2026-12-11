"""Edit institution, output folder, sites, machines, and analysis parameters."""

from __future__ import annotations

import copy
import re
from pathlib import Path

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .analysis import (
    coerce_number,
    default_phantom_config,
    load_analysis_params,
    missing_default_message,
    phantom_config_file,
    save_analysis_params,
    write_phantom_config,
)
from .icons import app_icon, set_button_icon
from .settings import DEFAULT_IMPORT_PATTERNS, as_bool, import_patterns, save_settings
from .watch_service import (
    FROZEN_APP_PARAMETERS,
    SOURCE_APP_PARAMETERS,
    WatchServicePlan,
    default_app_parameters,
    default_plan,
    format_nssm_commands,
    install_watch_service,
    is_admin,
    is_windows,
)

_IMPORT_REGEX_COLUMN = 5
_WATCH_COLUMN = 6

_PARAM_LABELS = {
    "hu_tolerance": "HU tolerance",
    "scaling_tolerance": "Scaling tolerance (mm)",
    "thickness_tolerance": "Slice thickness tolerance (mm)",
    "low_contrast_tolerance": "Low contrast tolerance",
    "cnr_threshold": "CNR threshold",
    "zip_after": "Zip after analysis",
    "contrast_method": "Contrast method",
    "visibility_threshold": "Visibility threshold",
    "thickness_slice_straddle": "Thickness slice straddle",
    "low_contrast_threshold": "Low contrast threshold",
    "high_contrast_threshold": "High contrast threshold",
    "invert": "Invert image",
    "ssd": "SSD (mm)",
    "low_contrast_method": "Low contrast method",
    "x_adjustment": "X adjustment (mm)",
    "y_adjustment": "Y adjustment (mm)",
    "angle_adjustment": "Angle adjustment (deg)",
    "roi_size_factor": "ROI size factor",
    "scaling_factor": "Scaling factor",
    "fwxm": "FWXM",
    "bb_edge_threshold_mm": "BB edge threshold (mm)",
}


def _param_label(path: tuple[str, ...]) -> str:
    if len(path) == 2 and path[0] == "expected_hu_values":
        return f"Expected HU, {path[1]}"
    if len(path) == 1 and path[0] in _PARAM_LABELS:
        return _PARAM_LABELS[path[0]]
    return path[-1].replace("_", " ").capitalize()


def _set_path(target: dict, path: tuple[str, ...], value) -> None:
    cursor = target
    for key in path[:-1]:
        cursor = cursor[key]
    cursor[path[-1]] = value


class AnalysisParamForm(QWidget):
    """Editable copy of one phantom's analysis_params."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.form = QFormLayout(self)
        self._fields: list[tuple] = []

    def has_fields(self) -> bool:
        return bool(self._fields)

    def clear(self, message: str = "") -> None:
        while self.form.rowCount():
            self.form.removeRow(0)
        self._fields = []
        if message:
            note = QLabel(message)
            note.setWordWrap(True)
            self.form.addRow(note)

    def set_params(self, params: dict) -> None:
        self.clear()
        self._add_fields(params, ())

    def collect(self, source: dict) -> dict:
        result = copy.deepcopy(source)
        for prefix, widget, kind, original, label in self._fields:
            if kind == "bool":
                value = widget.isChecked()
            elif kind == "number":
                try:
                    value = coerce_number(widget.text(), original)
                except ValueError as exc:
                    raise ValueError(f"{label}: {exc}") from exc
            else:
                value = widget.text()
            _set_path(result, prefix, value)
        return result

    def _add_fields(self, value, prefix: tuple[str, ...]) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                self._add_fields(item, prefix + (str(key),))
            return
        label = _param_label(prefix)
        if isinstance(value, bool):
            widget = QCheckBox()
            widget.setChecked(value)
            kind = "bool"
        elif isinstance(value, (int, float)):
            widget = QLineEdit(str(value))
            kind = "number"
        else:
            widget = QLineEdit("" if value is None else str(value))
            kind = "text"
        self.form.addRow(label, widget)
        self._fields.append((prefix, widget, kind, value, label))


class InstallWatchServiceDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Install Watcher as Service")
        self.setModal(True)
        self.resize(640, 480)
        plan = default_plan()
        self.service_name = QLineEdit(plan.service_name)
        self.display_name = QLineEdit(plan.display_name)
        self.nssm_exe = QLineEdit(plan.nssm_exe)
        self.program_exe = QLineEdit(plan.program_exe)
        self.app_parameters = QLineEdit(plan.app_parameters)
        self.app_directory = QLineEdit(plan.app_directory)
        self.settings_file = QLineEdit(plan.settings_file)
        self.use_account = QCheckBox("Log on as this account (needed for UNC share access)")
        self.use_account.setChecked(bool(plan.account))
        self.account = QLineEdit(plan.account)
        self.account.setPlaceholderText(r"DOMAIN\username")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("Windows password for that account")
        self.replace_existing = QCheckBox("Replace the service if it already exists")
        self.replace_existing.setChecked(True)
        self.start_after = QCheckBox("Start the service after install")
        self.start_after.setChecked(True)
        self.use_account.toggled.connect(self._sync_account)
        self.program_exe.textChanged.connect(self._sync_app_parameters)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.addRow("service_name", self.service_name)
        form.addRow("display_name", self.display_name)
        form.addRow("nssm.exe", self._path_row(self.nssm_exe, "nssm"))
        form.addRow("program", self._path_row(self.program_exe, "exe"))
        form.addRow("arguments", self.app_parameters)
        form.addRow("app_directory", self._path_row(self.app_directory, "dir"))
        form.addRow("settings_file", self._path_row(self.settings_file, "json"))
        form.addRow("", self.use_account)
        form.addRow("account", self.account)
        form.addRow("password", self.password)
        form.addRow("", self.replace_existing)
        form.addRow("", self.start_after)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Install")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        note = QLabel(
            "Installs the import watcher with NSSM (https://nssm.cc). "
            "From source the program is python.exe with -u -m pylinac_imageqa watch. "
            "A packaged app uses --mode service. The selected settings file is "
            "passed as an environment variable, and its Users folder is the one "
            "the service uses. Use a Windows account that can read the "
            "import shares. Administrator rights are required."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #64748b;")
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)
        self._sync_account()

    def _path_row(self, edit: QLineEdit, kind: str) -> QWidget:
        button = QPushButton("...")
        button.setFixedWidth(32)
        button.clicked.connect(lambda: self._browse(edit, kind))
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(edit, 1)
        layout.addWidget(button, 0)
        return row

    def _browse(self, edit: QLineEdit, kind: str) -> None:
        start = edit.text().strip()
        if kind == "dir":
            path = QFileDialog.getExistingDirectory(self, "Select folder", start)
        elif kind == "json":
            path, _selected = QFileDialog.getOpenFileName(
                self, "Select settings file", start, "JSON (*.json);;All files (*)"
            )
        else:
            path, _selected = QFileDialog.getOpenFileName(
                self, "Select executable", start, "Programs (*.exe);;All files (*)"
            )
        if path:
            edit.setText(path)

    def _sync_account(self, *_args) -> None:
        enabled = self.use_account.isChecked()
        self.account.setEnabled(enabled)
        self.password.setEnabled(enabled)

    def _sync_app_parameters(self, *_args) -> None:
        current = self.app_parameters.text().strip()
        if current and current not in (SOURCE_APP_PARAMETERS, FROZEN_APP_PARAMETERS):
            return
        self.app_parameters.setText(default_app_parameters(self.program_exe.text().strip()))

    def plan(self) -> WatchServicePlan:
        return WatchServicePlan(
            service_name=self.service_name.text().strip(),
            display_name=self.display_name.text().strip(),
            nssm_exe=self.nssm_exe.text().strip(),
            program_exe=self.program_exe.text().strip(),
            app_parameters=self.app_parameters.text().strip(),
            app_directory=self.app_directory.text().strip(),
            settings_file=self.settings_file.text().strip(),
            account=self.account.text().strip() if self.use_account.isChecked() else "",
            password=self.password.text() if self.use_account.isChecked() else "",
            start_after=self.start_after.isChecked(),
            replace_existing=self.replace_existing.isChecked(),
        )


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setWindowIcon(app_icon())
        self.resize(1240, 720)
        self._settings = settings
        self._phantoms = list(settings.get("Phantoms") or [])
        self._auto_machine_ids: list[str] = []
        self._auto_checks: dict[tuple[str, str], bool] = {}
        for machine in settings.get("Machines") or []:
            machine_id = str(machine.get("id") or "")
            raw = machine.get("auto_process")
            if isinstance(raw, dict):
                selected = [key for key, flag in raw.items() if as_bool(flag)]
            elif isinstance(raw, list):
                selected = raw
            else:
                selected = []
            for phantom_id in selected:
                self._auto_checks[(machine_id, str(phantom_id))] = True
        self._param_edits: dict[str, dict] = {}
        self._file_params: dict[str, dict] = {}
        self._config_templates: dict[str, dict] = {}
        self._current_param_path: str | None = None
        self._loading_params = False
        self._machine_combo_index = 0
        self._phantom_combo_index = 0

        self.institution = QLineEdit(str(settings.get("Institution") or ""))
        self.import_root = QLineEdit(str(settings.get("import_root_folder") or ""))
        import_browse = QPushButton("Browse…")
        import_browse.clicked.connect(self._browse_import_root)
        set_button_icon(import_browse, "folder")
        self.output = QLineEdit(str(settings.get("OutputFolder") or ""))
        output_browse = QPushButton("Browse…")
        output_browse.clicked.connect(self._browse_output)
        set_button_icon(output_browse, "folder")
        self.config_folder = QLineEdit(str(settings.get("ConfigFolder") or ""))
        self.config_folder.setPlaceholderText("Built-in configs folder")
        config_browse = QPushButton("Browse…")
        config_browse.clicked.connect(self._browse_config_folder)
        set_button_icon(config_browse, "folder")
        self.users_folder = QLineEdit(str(settings.get("UsersFolder") or ""))
        self.users_folder.setPlaceholderText("Project _users folder")
        users_browse = QPushButton("Browse…")
        users_browse.clicked.connect(self._browse_users_folder)
        set_button_icon(users_browse, "folder")

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            [
                "Id",
                "Name",
                "Site",
                "Serial",
                "Station names",
                "Folder pattern",
                "Watch",
            ]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setSectionResizeMode(_IMPORT_REGEX_COLUMN, QHeaderView.Stretch)
        for machine in settings.get("Machines") or []:
            self._add_row(machine)
        add_row = QPushButton("Add machine")
        remove_row = QPushButton("Remove machine")
        add_row.clicked.connect(lambda: self._add_row({}))
        remove_row.clicked.connect(self._remove_row)
        set_button_icon(add_row, "add")
        set_button_icon(remove_row, "remove")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)

        form = QFormLayout()
        output_row = QHBoxLayout()
        output_row.addWidget(self.output, 1)
        output_row.addWidget(output_browse)
        config_row = QHBoxLayout()
        config_row.addWidget(self.config_folder, 1)
        config_row.addWidget(config_browse)
        users_row = QHBoxLayout()
        users_row.addWidget(self.users_folder, 1)
        users_row.addWidget(users_browse)
        import_row = QHBoxLayout()
        import_row.addWidget(self.import_root, 1)
        import_row.addWidget(import_browse)
        form.addRow("Institution", self.institution)
        form.addRow("Import root folder", import_row)
        form.addRow("Output folder", output_row)
        form.addRow("Config folder", config_row)
        form.addRow("Users folder", users_row)
        events = self._settings.get("Events") if isinstance(self._settings.get("Events"), dict) else {}
        self.event_email = QLineEdit(str(events.get("email") or ""))
        self.event_email.setPlaceholderText("physics@hospital.edu, oncall@hospital.edu")
        self.event_webhook = QLineEdit(str(events.get("webhook_url") or ""))
        self.event_webhook.setPlaceholderText("https://chat.googleapis.com/v1/spaces/...")
        self.event_error = QCheckBox("Errors")
        self.event_error.setChecked(as_bool(events.get("error")))
        self.event_start = QCheckBox("Service started")
        self.event_start.setChecked(as_bool(events.get("service_start")))
        self.event_stop = QCheckBox("Service stopped")
        self.event_stop.setChecked(as_bool(events.get("service_stop")))
        self.event_crash = QCheckBox("Service crashed")
        self.event_crash.setChecked(as_bool(events.get("service_crash")))
        event_checks = QWidget()
        event_row = QHBoxLayout(event_checks)
        event_row.setContentsMargins(0, 0, 0, 0)
        event_row.addWidget(self.event_error)
        event_row.addWidget(self.event_start)
        event_row.addWidget(self.event_stop)
        event_row.addWidget(self.event_crash)
        event_row.addStretch(1)
        form.addRow("Event email", self.event_email)
        form.addRow("Webhook URL", self.event_webhook)
        form.addRow("Notify", event_checks)

        row_buttons = QHBoxLayout()
        row_buttons.addWidget(add_row)
        row_buttons.addWidget(remove_row)
        row_buttons.addStretch(1)

        hint = QLabel(
            "Station names and serial numbers are matched to DICOM StationName and "
            "DeviceSerialNumber. The site is the machine's site. Separate extra "
            "station names with commas. Import Dicom Images and the watcher read "
            "{import root folder}/{machine id}. Folder pattern can be several regular "
            "expressions, separated by ;; . A case folder is read when its name matches "
            "any of them, such as yy-MM-dd_hh-mm-ss or YYYYMMDD_hhmmss. Config folder is where "
            "config.{site}.{device}.{phantom}.json files are read. Leave it blank "
            "to use _configs beside the exe, or the configs shipped with the app "
            "when running from source. Users folder is where each "
            "person's email and My Machines are stored. Leave it blank to use _users "
            "beside the exe, or the project _users folder when running from source. "
            "Event email and the webhook receive the checked app events. "
            "The webhook is a Google Chat incoming webhook, or any URL that accepts "
            "a JSON message with a text field. SMTP host and from address are on the Service tab. "
            "Watch turns on automatic "
            "processing for that machine when the app is started with --mode service."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #64748b;")

        general = QWidget()
        general_layout = QVBoxLayout(general)
        general_layout.addLayout(form)
        general_layout.addWidget(hint)
        general_layout.addWidget(self.table, 1)
        general_layout.addLayout(row_buttons)

        self.machine_combo = QComboBox()
        self.phantom_combo = QComboBox()
        self.machine_combo.currentIndexChanged.connect(
            lambda: self._on_analysis_choice(self.machine_combo, "_machine_combo_index")
        )
        self.phantom_combo.currentIndexChanged.connect(
            lambda: self._on_analysis_choice(self.phantom_combo, "_phantom_combo_index")
        )
        pick = QFormLayout()
        pick.addRow("Machine", self.machine_combo)
        pick.addRow("Phantom", self.phantom_combo)
        analysis_hint = QLabel(
            "These values are saved in the phantom config and read again on the next Run Analysis. "
            "Angle adjustment is degrees, and a negative value rotates counter-clockwise. "
            "A scaling factor below 1 shrinks the overlay."
        )
        analysis_hint.setWordWrap(True)
        analysis_hint.setStyleSheet("color: #64748b;")
        self.param_note = QLabel("")
        self.param_note.setWordWrap(True)
        self.param_note.setStyleSheet("color: #64748b;")
        self.param_form = AnalysisParamForm()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.param_form)
        analysis = QWidget()
        analysis_layout = QVBoxLayout(analysis)
        analysis_layout.addLayout(pick)
        analysis_layout.addWidget(analysis_hint)
        analysis_layout.addWidget(self.param_note)
        analysis_layout.addWidget(scroll, 1)

        self.tabs = QTabWidget()
        self.tabs.addTab(general, "General")
        self.tabs.addTab(self._sites_page(), "Sites")
        self.tabs.addTab(self._service_page(), "Service")
        self.tabs.addTab(analysis, "Analysis")
        self.tabs.currentChanged.connect(self._on_tab)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(buttons)

    def _browse_output(self):
        folder = QFileDialog.getExistingDirectory(self, "Output folder", self.output.text())
        if folder:
            self.output.setText(folder)

    def _browse_config_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Config folder", self.config_folder.text())
        if folder:
            self.config_folder.setText(folder)

    def _browse_users_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Users folder", self.users_folder.text())
        if folder:
            self.users_folder.setText(folder)

    def _browse_import_root(self):
        folder = QFileDialog.getExistingDirectory(self, "Import root folder", self.import_root.text())
        if folder:
            self.import_root.setText(folder)

    def _add_row(self, machine: dict):
        row = self.table.rowCount()
        self.table.insertRow(row)
        regex = " ;; ".join(import_patterns(machine.get("import_folder_regex")))
        if not regex and not machine.get("id"):
            regex = " ;; ".join(DEFAULT_IMPORT_PATTERNS)
        values = [
            machine.get("id") or "",
            machine.get("name") or "",
            machine.get("site") or "",
            machine.get("serial") or "",
            ", ".join(machine.get("station_names") or []),
            regex or "",
        ]
        for column, value in enumerate(values):
            self.table.setItem(row, column, QTableWidgetItem(str(value)))
        watch = QTableWidgetItem()
        watch.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
        watch.setCheckState(Qt.Checked if as_bool(machine.get("watch")) else Qt.Unchecked)
        self.table.setItem(row, _WATCH_COLUMN, watch)

    def _sites_page(self) -> QWidget:
        self.sites_table = QTableWidget(0, 2)
        self.sites_table.setHorizontalHeaderLabels(["Site", "Logo file"])
        self.sites_table.verticalHeader().setVisible(False)
        self.sites_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.sites_table.setSelectionMode(QTableWidget.SingleSelection)
        header = self.sites_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for site in self._settings.get("Sites") or []:
            if isinstance(site, dict):
                self._add_site_row(site)
        add_site = QPushButton("Add site")
        remove_site = QPushButton("Remove site")
        browse_logo = QPushButton("Browse logo")
        add_site.clicked.connect(lambda: self._add_site_row({}))
        remove_site.clicked.connect(self._remove_site_row)
        browse_logo.clicked.connect(self._browse_site_logo)
        set_button_icon(add_site, "add")
        set_button_icon(remove_site, "remove")
        set_button_icon(browse_logo, "folder")
        buttons = QHBoxLayout()
        buttons.addWidget(add_site)
        buttons.addWidget(remove_site)
        buttons.addWidget(browse_logo)
        buttons.addStretch(1)
        hint = QLabel(
            "Each machine uses the logo for its site. Leave the logo blank, or point it at a "
            "file that is not there, to use logo.jpg beside the program."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #64748b;")
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(hint)
        layout.addWidget(self.sites_table, 1)
        layout.addLayout(buttons)
        return page

    def _add_site_row(self, site: dict) -> None:
        row = self.sites_table.rowCount()
        self.sites_table.insertRow(row)
        self.sites_table.setItem(row, 0, QTableWidgetItem(str(site.get("id") or "")))
        self.sites_table.setItem(row, 1, QTableWidgetItem(str(site.get("logo_file") or "")))

    def _remove_site_row(self) -> None:
        row = self.sites_table.currentRow()
        if row >= 0:
            self.sites_table.removeRow(row)

    def _browse_site_logo(self) -> None:
        row = self.sites_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Sites", "Select a site first.")
            return
        current = self._site_cell(row, 1)
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Site logo",
            current,
            "Images (*.jpg *.jpeg *.png *.gif *.bmp);;All files (*)",
        )
        if not path:
            return
        item = self.sites_table.item(row, 1)
        if item is None:
            item = QTableWidgetItem()
            self.sites_table.setItem(row, 1, item)
        item.setText(path)

    def _site_cell(self, row: int, column: int) -> str:
        item = self.sites_table.item(row, column)
        return item.text().strip() if item is not None else ""

    def _sites_from_table(self) -> list[dict] | None:
        sites = []
        seen: set[str] = set()
        for row in range(self.sites_table.rowCount()):
            site_id = self._site_cell(row, 0)
            if not site_id:
                continue
            key = site_id.lower()
            if key in seen:
                QMessageBox.warning(self, "Settings", f"Site {site_id} is listed twice.")
                return None
            seen.add(key)
            sites.append({"id": site_id, "logo_file": self._site_cell(row, 1)})
        return sites

    def _service_page(self) -> QWidget:
        mail = self._settings.get("Email") if isinstance(self._settings.get("Email"), dict) else {}
        watcher = self._settings.get("Watcher") if isinstance(self._settings.get("Watcher"), dict) else {}
        self.poll_sec = QSpinBox()
        self.poll_sec.setRange(5, 3600)
        try:
            poll = int(float(watcher.get("poll_sec") or 15))
        except (TypeError, ValueError):
            poll = 15
        self.poll_sec.setValue(max(5, poll))
        self.poll_sec.setSuffix(" s")
        self.import_keep_months = QSpinBox()
        self.import_keep_months.setRange(0, 120)
        try:
            keep_months = int(watcher.get("import_keep_months") if watcher.get("import_keep_months") is not None else 6)
        except (TypeError, ValueError):
            keep_months = 6
        self.import_keep_months.setValue(max(0, keep_months))
        self.import_keep_months.setSuffix(" months")
        self.import_keep_months.setSpecialValueText("keep all")
        self.email_from = QLineEdit(str(mail.get("from_user") or ""))
        self.email_from.setPlaceholderText("radonc.physics")
        self.email_domain = QLineEdit(str(mail.get("domain") or ""))
        self.email_domain.setPlaceholderText("stonybrookmedicine.edu")
        self.email_host = QLineEdit(str(mail.get("host") or ""))
        self.email_host.setPlaceholderText("uhmc-imail.uhmc.sunysb.edu")
        self.email_port = QSpinBox()
        self.email_port.setRange(1, 65535)
        try:
            port = int(mail.get("port") or 25)
        except (TypeError, ValueError):
            port = 25
        self.email_port.setValue(port)
        self.email_ssl = QCheckBox("Use STARTTLS")
        self.email_ssl.setChecked(as_bool(mail.get("enable_ssl")))

        self.auto_table = QTableWidget(0, 1)
        self.auto_table.verticalHeader().setVisible(False)
        self.auto_table.setSelectionMode(QTableWidget.NoSelection)
        self._fill_auto_grid()

        form = QFormLayout()
        form.addRow("Poll interval", self.poll_sec)
        form.addRow("Remove import cases older than", self.import_keep_months)
        form.addRow("Email from", self.email_from)
        form.addRow("Email domain", self.email_domain)
        form.addRow("SMTP host", self.email_host)
        form.addRow("SMTP port", self.email_port)
        form.addRow("", self.email_ssl)
        note = QLabel(
            "Service mode (--mode service) watches {import root folder}/{machine id} for each machine "
            "whose Watch box is checked. The phantom comes from phantom_selections.json "
            "for that acquisition setup. Check a machine column only for the phantoms "
            "that machine should analyze automatically. Folders already in the import "
            "folder the first time the watcher starts are skipped. A case that was already "
            "analyzed is run again, and its previous DocuForms submission is replaced. An image with no saved "
            "phantom, a missing phantom config, and any other processing error are emailed to "
            "users who added the machine under User Settings → My Machines. "
            "Finished reports go to those same users. Case folders in a watched import "
            "folder are deleted once they are older than the age below. The age is the "
            "folder name when it is YYYYMMDD_hhmmss or yy-MM-dd_hh-mm-ss, and the folder's "
            "modified time otherwise. 0 keeps every case folder. _archived is left in place. "
            "A folder that is still receiving files is kept until the file count settles. "
            "Rotated service logs in _logs "
            "older than a year are deleted when the watcher starts. Watcher.log_keep_days "
            "changes that age, and 0 keeps them."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #64748b;")
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(note)
        layout.addLayout(form)
        layout.addWidget(self.auto_table, 1)
        if is_windows():
            install = QPushButton("Install Watcher as Service")
            install.clicked.connect(self._install_watch_service)
            layout.addWidget(install)
        return page

    def _listed_machines(self) -> list[tuple[str, str]]:
        machines = []
        for row in range(self.table.rowCount()):
            machine_id = self._cell(row, 0)
            if machine_id:
                machines.append((machine_id, self._cell(row, 1) or machine_id))
        return machines

    def _remember_auto_grid(self) -> None:
        table = getattr(self, "auto_table", None)
        if table is None:
            return
        for row in range(table.rowCount()):
            name = table.item(row, 0)
            if name is None:
                continue
            phantom_id = str(name.data(Qt.UserRole) or "").strip()
            if not phantom_id:
                continue
            for column, machine_id in enumerate(self._auto_machine_ids, start=1):
                check = table.item(row, column)
                self._auto_checks[(machine_id, phantom_id)] = (
                    check is not None and check.checkState() == Qt.Checked
                )

    def _fill_auto_grid(self) -> None:
        self._remember_auto_grid()
        machines = self._listed_machines()
        self._auto_machine_ids = [machine_id for machine_id, _name in machines]
        self.auto_table.setColumnCount(1 + len(machines))
        self.auto_table.setHorizontalHeaderLabels(["Phantom", *[name for _machine_id, name in machines]])
        self.auto_table.setRowCount(0)
        header = self.auto_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column in range(1, 1 + len(machines)):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        for phantom in self._phantoms:
            phantom_id = str(phantom.get("id") or "").strip()
            if not phantom_id:
                continue
            row = self.auto_table.rowCount()
            self.auto_table.insertRow(row)
            name = QTableWidgetItem(str(phantom.get("name") or phantom_id))
            name.setData(Qt.UserRole, phantom_id)
            name.setFlags(Qt.ItemIsEnabled)
            self.auto_table.setItem(row, 0, name)
            for column, machine_id in enumerate(self._auto_machine_ids, start=1):
                check = QTableWidgetItem()
                check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                checked = self._auto_checks.get((machine_id, phantom_id), False)
                check.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                self.auto_table.setItem(row, column, check)

    def _enabled_by_machine(self) -> dict[str, list[str]]:
        self._fill_auto_grid()
        enabled = {machine_id: [] for machine_id in self._auto_machine_ids}
        for row in range(self.auto_table.rowCount()):
            name = self.auto_table.item(row, 0)
            if name is None:
                continue
            phantom_id = str(name.data(Qt.UserRole) or "").strip()
            if not phantom_id:
                continue
            for column, machine_id in enumerate(self._auto_machine_ids, start=1):
                check = self.auto_table.item(row, column)
                if check is not None and check.checkState() == Qt.Checked:
                    enabled.setdefault(machine_id, []).append(phantom_id)
        return enabled

    def _remove_row(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)

    def _cell(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return item.text().strip() if item is not None else ""

    def _on_tab(self, index: int) -> None:
        if index == 2:
            self._fill_auto_grid()
        if index == 3:
            self._refresh_analysis_choices()

    def _machine_choices(self) -> list[tuple[str, str, str]]:
        choices = []
        for row in range(self.table.rowCount()):
            machine_id = self._cell(row, 0)
            site = self._cell(row, 2)
            name = self._cell(row, 1) or machine_id
            if machine_id and site:
                choices.append((site, machine_id, name))
        return choices

    def _refresh_analysis_choices(self) -> None:
        try:
            self._stash_current()
        except ValueError as exc:
            QMessageBox.warning(self, "Settings", str(exc))
            self.tabs.setCurrentIndex(2)
            return
        previous_machine = self.machine_combo.currentData()
        previous_phantom = self.phantom_combo.currentData()
        self._loading_params = True
        self.machine_combo.clear()
        for site, machine_id, name in self._machine_choices():
            self.machine_combo.addItem(f"{site} {name}", (site, machine_id))
        self.phantom_combo.clear()
        for phantom in self._phantoms:
            phantom_id = str(phantom.get("id") or "")
            if phantom_id:
                self.phantom_combo.addItem(str(phantom.get("name") or phantom_id), phantom_id)
        machine_index = self._combo_index(self.machine_combo, previous_machine)
        phantom_index = self._combo_index(self.phantom_combo, previous_phantom)
        self.machine_combo.setCurrentIndex(max(machine_index, 0))
        self.phantom_combo.setCurrentIndex(max(phantom_index, 0))
        self._machine_combo_index = self.machine_combo.currentIndex()
        self._phantom_combo_index = self.phantom_combo.currentIndex()
        self._loading_params = False
        self._show_selected()

    def _on_analysis_choice(self, combo: QComboBox, index_attr: str) -> None:
        if self._loading_params:
            return
        try:
            self._stash_current()
        except ValueError as exc:
            QMessageBox.warning(self, "Settings", str(exc))
            self._loading_params = True
            combo.setCurrentIndex(getattr(self, index_attr))
            self._loading_params = False
            return
        setattr(self, index_attr, combo.currentIndex())
        self._show_selected()

    def _combo_index(self, combo: QComboBox, data) -> int:
        for index in range(combo.count()):
            if combo.itemData(index) == data:
                return index
        return -1

    def _selected_identity(self) -> tuple[str, str, str] | None:
        machine = self.machine_combo.currentData()
        phantom = self.phantom_combo.currentData()
        if not isinstance(machine, tuple) or len(machine) != 2 or not phantom:
            return None
        site, machine_id = machine
        return str(site), str(machine_id), str(phantom)

    def _clear_form(self, message: str) -> None:
        self._current_param_path = None
        self.param_note.setText("")
        self.param_form.clear(message)

    def _show_selected(self) -> None:
        identity = self._selected_identity()
        if identity is None:
            self._clear_form("Choose a machine and a phantom.")
            return
        site, device, phantom = identity
        path = phantom_config_file(site, device, phantom, self.config_folder.text())
        key = str(path)
        if key not in self._file_params:
            if path.is_file():
                try:
                    self._file_params[key] = load_analysis_params(path)
                except (OSError, ValueError, TypeError) as exc:
                    self._clear_form(str(exc))
                    return
            else:
                template = default_phantom_config(phantom)
                if template is None:
                    name = self.phantom_combo.currentText() or phantom
                    message = missing_default_message(name)
                    self._clear_form(message)
                    QMessageBox.critical(self, "Settings", message)
                    return
                self._config_templates[key] = template
                self._file_params[key] = copy.deepcopy(template["analysis_params"])
        params = copy.deepcopy(self._param_edits.get(key, self._file_params[key]))
        self._current_param_path = key
        if key in self._config_templates and not path.is_file():
            self.param_note.setText(
                f"No config file yet. These are the default values. Save creates {path.name}."
            )
        else:
            self.param_note.setText("")
        self.param_form.set_params(params)

    def _collect(self) -> dict:
        if not self._current_param_path:
            return {}
        key = self._current_param_path
        source = self._param_edits.get(key, self._file_params.get(key, {}))
        return self.param_form.collect(source)

    def _stash_current(self) -> None:
        path = self._current_param_path
        if not path or not self.param_form.has_fields():
            return
        collected = self._collect()
        original = self._file_params.get(path)
        if collected != original:
            self._param_edits[path] = collected
        else:
            self._param_edits.pop(path, None)

    def _save(self):
        if self._store_settings():
            self.accept()

    def _store_settings(self) -> bool:
        if not self.output.text().strip():
            QMessageBox.warning(self, "Settings", "Enter an output folder.")
            return False
        enabled = self._enabled_by_machine()
        sites = self._sites_from_table()
        if sites is None:
            return False
        machines = []
        seen = set()
        for row in range(self.table.rowCount()):
            machine_id = self._cell(row, 0)
            if not machine_id:
                continue
            key = machine_id.lower()
            if key in seen:
                QMessageBox.warning(self, "Settings", f"Machine id {machine_id} is listed twice.")
                return False
            seen.add(key)
            site = self._cell(row, 2)
            if not site:
                QMessageBox.warning(self, "Settings", f"Enter a site for {machine_id}.")
                return False
            patterns = import_patterns(self._cell(row, _IMPORT_REGEX_COLUMN).replace(";;", "\n"))
            for pattern in patterns:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    QMessageBox.warning(
                        self,
                        "Settings",
                        f"Folder pattern for {machine_id} is not valid.\n{pattern}\n{exc}",
                    )
                    return False
            watch_item = self.table.item(row, _WATCH_COLUMN)
            machines.append(
                {
                    "id": machine_id,
                    "name": self._cell(row, 1) or machine_id,
                    "site": site,
                    "serial": self._cell(row, 3),
                    "station_names": self._cell(row, 4),
                    "import_folder_regex": patterns,
                    "watch": watch_item is not None and watch_item.checkState() == Qt.Checked,
                    "auto_process": enabled.get(machine_id, []),
                }
            )
        try:
            self._stash_current()
            pending = dict(self._param_edits)
            current = self._current_param_path
            if (
                current
                and current in self._config_templates
                and current not in pending
                and not Path(current).is_file()
            ):
                pending[current] = self._file_params[current]
            for path, params in pending.items():
                file = Path(path)
                if file.is_file():
                    save_analysis_params(file, params)
                else:
                    document = copy.deepcopy(self._config_templates[path])
                    document["analysis_params"] = params
                    write_phantom_config(file, document)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            QMessageBox.critical(self, "Settings", str(exc))
            return False
        phantoms = [
            {key: value for key, value in phantom.items() if key != "auto_process"}
            for phantom in self._phantoms
        ]
        self._result = {
            "Institution": self.institution.text().strip(),
            "import_root_folder": self.import_root.text().strip(),
            "OutputFolder": self.output.text().strip(),
            "ConfigFolder": self.config_folder.text().strip(),
            "UsersFolder": self.users_folder.text().strip(),
            "Sites": sites,
            "Machines": machines,
            "Phantoms": phantoms,
            "Email": {
                "from_user": self.email_from.text().strip(),
                "domain": self.email_domain.text().strip(),
                "host": self.email_host.text().strip(),
                "port": self.email_port.value(),
                "enable_ssl": self.email_ssl.isChecked(),
            },
            "Events": {
                "email": self.event_email.text().strip(),
                "webhook_url": self.event_webhook.text().strip(),
                "error": self.event_error.isChecked(),
                "service_start": self.event_start.isChecked(),
                "service_stop": self.event_stop.isChecked(),
                "service_crash": self.event_crash.isChecked(),
            },
            "Watcher": {
                "poll_sec": self.poll_sec.value(),
                "log_keep_days": (
                    self._settings.get("Watcher") or {}
                ).get("log_keep_days", 365)
                if isinstance(self._settings.get("Watcher"), dict)
                else 365,
                "import_keep_months": self.import_keep_months.value(),
            },
        }
        return True

    def _install_watch_service(self) -> None:
        dialog = InstallWatchServiceDialog(self)
        if dialog.exec_() != QDialog.Accepted:
            return
        plan = dialog.plan()
        if not plan.nssm_exe:
            QMessageBox.warning(
                self,
                "NSSM not found",
                "nssm.exe was not found. Install NSSM from https://nssm.cc, "
                "add it to PATH, or choose nssm.exe in the dialog.",
            )
            QDesktopServices.openUrl(QUrl("https://nssm.cc"))
            return
        if plan.account and not plan.password:
            answer = QMessageBox.question(
                self,
                "No password",
                "Account is set but the password is empty. Install anyway?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        save = QMessageBox.question(
            self,
            "Save settings",
            "Save the current settings to disk before installing the service?",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.Yes,
        )
        if save == QMessageBox.Cancel:
            return
        if save == QMessageBox.Yes:
            if not self._store_settings():
                return
            try:
                save_settings(self._result)
            except OSError as exc:
                QMessageBox.critical(self, "Settings", f"Could not save settings:\n{exc}")
                return
        if not is_admin():
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Administrator required")
            box.setText(
                "Installing a Windows service requires Administrator. "
                "Run this app as Administrator and try again, or run the NSSM commands "
                "in an elevated prompt (password is shown as <password>)."
            )
            box.setDetailedText(format_nssm_commands(plan))
            box.exec_()
            return
        ok, log = install_watch_service(plan)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Information if ok else QMessageBox.Critical)
        box.setWindowTitle("Watcher service")
        box.setText("Service installed." if ok else "Install failed.")
        box.setDetailedText(log)
        box.exec_()

    def values(self) -> dict:
        return getattr(self, "_result", {})


class AnalysisParamsDialog(QDialog):
    """Edit analysis parameters for one known site, device, and phantom."""

    def __init__(self, site: str, device: str, phantom: str, caption: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Analysis settings")
        self.setWindowIcon(app_icon())
        self.resize(560, 520)
        self._path = phantom_config_file(site, device, phantom)
        self._phantom = phantom
        self._phantom_name = caption.split("   ")[-1].strip() if caption else phantom
        self._original: dict | None = None

        heading = QLabel(caption or f"{site}  {device}  {phantom}")
        heading.setStyleSheet("font-weight: 600;")
        hint = QLabel(
            "Save these values, then run analysis. "
            "Angle adjustment is degrees, and a negative value rotates counter-clockwise. "
            "A scaling factor below 1 shrinks the overlay."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #64748b;")
        self.editor = AnalysisParamForm()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(self.editor)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self._save_button = buttons.button(QDialogButtonBox.Save)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        self._load()

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(hint)
        layout.addWidget(scroll, 1)
        layout.addWidget(buttons)

    def _load(self) -> None:
        if not self._path.is_file():
            if default_phantom_config(self._phantom) is None:
                self.editor.clear(missing_default_message(self._phantom_name))
                self._save_button.setEnabled(False)
                return
            self.editor.clear(f"No config file for this machine and phantom:\n{self._path.name}")
            self._save_button.setEnabled(False)
            return
        try:
            self._original = load_analysis_params(self._path)
        except (OSError, ValueError, TypeError) as exc:
            self.editor.clear(str(exc))
            self._save_button.setEnabled(False)
            return
        if not self._original:
            self.editor.clear("This config has no analysis parameters.")
            self._save_button.setEnabled(False)
            return
        self.editor.set_params(copy.deepcopy(self._original))

    def _save(self) -> None:
        if self._original is None:
            return
        try:
            params = self.editor.collect(self._original)
            if params != self._original:
                save_analysis_params(self._path, params)
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.critical(self, "Analysis settings", str(exc))
            return
        self.accept()


def edit_analysis_params(
    parent,
    site: str,
    device: str,
    phantom: str,
    caption: str = "",
) -> bool:
    path = phantom_config_file(site, device, phantom)
    name = caption.split("   ")[-1].strip() if caption else phantom
    if not path.is_file() and default_phantom_config(phantom) is None:
        QMessageBox.critical(parent, "Analysis settings", missing_default_message(name))
        return False
    dialog = AnalysisParamsDialog(site, device, phantom, caption, parent)
    return dialog.exec_() == QDialog.Accepted
