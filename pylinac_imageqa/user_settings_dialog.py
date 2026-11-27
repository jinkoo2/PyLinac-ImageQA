"""The signed-in Windows user's email and My Machines list."""

from __future__ import annotations

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .settings import load_settings
from .users import (
    current_user_profile,
    looks_like_email,
    normalize_my_machines,
    os_user_email,
    save_user_profile,
    suggested_email,
)


class UserSettingsDialog(QDialog):
    def __init__(self, settings: dict | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("User settings")
        self.setWindowFlags(
            Qt.Window
            | Qt.WindowTitleHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowMinMaxButtonsHint
            | Qt.WindowCloseButtonHint
        )
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.resize(480, 520)
        self.settings = settings if settings is not None else load_settings()
        profile = current_user_profile()

        self.user_id = QLabel(str(profile.get("id") or ""))
        self.user_id.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.display_name = QLineEdit(str(profile.get("display_name") or ""))
        self.email = QLineEdit(suggested_email(profile.get("email"), os_user_email()))
        self.email.setPlaceholderText("you@hospital.edu")

        self.machines = QListWidget()
        self.machines.setSelectionMode(QListWidget.NoSelection)
        selected = {item.casefold() for item in normalize_my_machines(profile.get("my_machines"))}
        for machine in self.settings.get("Machines") or []:
            machine_id = str(machine.get("id") or "").strip()
            if not machine_id:
                continue
            name = str(machine.get("name") or machine_id)
            site = str(machine.get("site") or "")
            label = f"{name} ({site})" if site else name
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, machine_id)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            tokens = {machine_id.casefold(), name.casefold()}
            item.setCheckState(Qt.Checked if tokens & selected else Qt.Unchecked)
            self.machines.addItem(item)
        if self.machines.count() == 0:
            empty = QListWidgetItem("No machines in Settings yet.")
            empty.setFlags(Qt.NoItemFlags)
            self.machines.addItem(empty)

        form = QFormLayout()
        form.addRow("User", self.user_id)
        form.addRow("Display name", self.display_name)
        form.addRow("Email", self.email)
        form.addRow("My machines", self.machines)
        note = QLabel(
            "Add or remove the machines you follow. When an analysis finishes, "
            "result.pdf is emailed to every user who listed that machine here. "
            "Clinic SMTP is set under Settings, on the Service tab."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #64748b;")

        save_btn = QPushButton("Save")
        close_btn = QPushButton("Close")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._save)
        close_btn.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(close_btn)
        buttons.addWidget(save_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(form, 1)
        layout.addWidget(note)
        layout.addLayout(buttons)

    def _checked_ids(self) -> list[str]:
        chosen: list[str] = []
        for row in range(self.machines.count()):
            item = self.machines.item(row)
            if item is None or not (item.flags() & Qt.ItemIsUserCheckable):
                continue
            if item.checkState() == Qt.Checked:
                machine_id = str(item.data(Qt.UserRole) or "").strip()
                if machine_id:
                    chosen.append(machine_id)
        return chosen

    def _save(self) -> None:
        email = self.email.text().strip()
        machines = self._checked_ids()
        if email and not looks_like_email(email):
            QMessageBox.warning(self, "User settings", "Enter an email address like name@hospital.edu.")
            self.email.setFocus()
            return
        if machines and not looks_like_email(email):
            QMessageBox.warning(
                self,
                "User settings",
                "Enter your email so finished reports for these machines can be sent to you.",
            )
            self.email.setFocus()
            return
        profile = current_user_profile()
        profile["email"] = email
        profile["display_name"] = self.display_name.text().strip()
        profile["my_machines"] = machines
        save_user_profile(profile)
        self.accept()
