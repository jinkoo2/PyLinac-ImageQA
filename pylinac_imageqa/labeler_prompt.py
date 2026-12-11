"""Ask for an Image Labeler executable and remember it in local.json."""

from __future__ import annotations

from pathlib import Path

from PyQt5.QtWidgets import QFileDialog, QMessageBox

from .settings import LABELER_2D, LABELER_3D, app_directory, labeler_executable, remember_labeler

_TITLES = {LABELER_2D: "Image Labeler 2D", LABELER_3D: "Image Labeler 3D"}


def labeler_key(dim: int) -> str:
    return LABELER_3D if int(dim) == 3 else LABELER_2D


def settings_with_labeler(parent, settings: dict, dim: int) -> dict | None:
    """Return settings that name an existing labeler executable.

    When local.json is missing, the path is blank, or the file is gone, ask
    the user to select the program and store that path in local.json.
    Cancel returns None.
    """
    key = labeler_key(dim)
    title = _TITLES[key]
    explicit = str((settings or {}).get(key) or "").strip()
    exe = explicit if explicit and Path(explicit).is_file() else labeler_executable(key)
    if not exe:
        chosen, _selected = QFileDialog.getOpenFileName(
            parent,
            f"Select {title}",
            str(app_directory()),
            "Programs (*.exe);;All files (*.*)",
        )
        chosen = str(chosen or "").strip()
        if not chosen:
            return None
        if not Path(chosen).is_file():
            QMessageBox.warning(parent, "View Image", f"{title} was not found.\n{chosen}")
            return None
        remember_labeler(key, chosen)
        exe = chosen
    updated = dict(settings or {})
    updated[key] = exe
    return updated
