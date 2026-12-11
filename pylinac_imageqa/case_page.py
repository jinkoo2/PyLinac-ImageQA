"""One case tab: identity from the DICOM header, analysis, and the result."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np

from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QDesktopServices, QFont, QImage, QPixmap
from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .analysis import load_phantom_config, phantom_pass_fail
from .cases import ImageCase, case_title, dicom_files_in_case
from .icons import set_button_icon
from .settings_dialog import edit_analysis_params
from .dicom_dump import first_dicom_file
from .dicom_tags import show_dicom_tags
from .moments import format_image_moments
from .preview import auto_window, equalize, load_preview, load_volume, source_preview_file, to_uint8
from .technique import TechniqueItem, render_detail_html, technique_lines
from .labeler_prompt import settings_with_labeler
from .viewer_2d import launch_viewer as launch_viewer_2d
from .viewer_3d import launch_viewer as launch_viewer_3d

_PASS = "#15803d"
_FAIL = "#dc2626"
_MUTED = "#64748b"
_LIVE_MOMENT_WORKERS: set[QThread] = set()


class _VolumeMoments(QThread):
    done = pyqtSignal(str)

    def __init__(self, files: list[str]):
        super().__init__()
        self._files = list(files)

    def run(self) -> None:
        try:
            volume = load_volume(self._files)
            if volume is None:
                self.done.emit("Could not read the image pixels.")
                return
            self.done.emit(format_image_moments(volume))
        except Exception as exc:
            self.done.emit(f"Could not calculate image moments.\n{exc}")


class CasePage(QWidget):
    run_requested = pyqtSignal()
    docuforms_requested = pyqtSignal()

    def __init__(self, case: ImageCase, settings: dict, parent=None):
        super().__init__(parent)
        self.case = case
        self.settings = settings
        self._busy = False
        self._moment_busy = False
        self._moment_gen = 0
        self.destroyed.connect(self._release_moment_cursor)

        self.run_btn = QPushButton("Run Analysis")
        self.analysis_btn = QPushButton()
        self.analysis_btn.setToolTip("Analysis settings")
        self.analysis_btn.setAccessibleName("Analysis settings")
        self.docuforms_btn = QPushButton("Push to DocuForms")
        self.report_btn = QPushButton("View Report")
        self.tags_btn = QPushButton("Dicom Tags")
        self.view_btn = QPushButton("View Image")
        self.baseline_btn = QPushButton("View Baseline Case")
        self.baseline_btn.setToolTip("Open the baseline workspace in Image Labeler 2D.")
        self.run_btn.clicked.connect(self.run_requested.emit)
        self.analysis_btn.clicked.connect(self.edit_analysis_settings)
        self.docuforms_btn.clicked.connect(self.docuforms_requested.emit)
        set_button_icon(self.run_btn, "run")
        set_button_icon(self.analysis_btn, "settings")
        set_button_icon(self.docuforms_btn, "docuforms")
        set_button_icon(self.report_btn, "report")
        set_button_icon(self.tags_btn, "tags")
        set_button_icon(self.view_btn, "view")
        set_button_icon(self.baseline_btn, "view")
        self.report_btn.clicked.connect(self.view_report)
        self.tags_btn.clicked.connect(self.show_dicom_tags)
        self.view_btn.clicked.connect(self.view_image)
        self.baseline_btn.clicked.connect(self.view_baseline_case)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.run_btn)
        buttons.addWidget(self.analysis_btn)
        buttons.addWidget(self.docuforms_btn)
        buttons.addWidget(self.report_btn)
        buttons.addWidget(self.tags_btn)
        buttons.addWidget(self.view_btn)
        buttons.addWidget(self.baseline_btn)
        buttons.addStretch(1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()

        self.header_when = QLabel()
        self.header_user = QLabel()
        self.header_machine = QLabel()
        self.header_site = QLabel()
        self.header_status = QLabel()
        self.header_status.setStyleSheet("font-weight: 700;")
        for label in (
            self.header_when,
            self.header_user,
            self.header_machine,
            self.header_site,
            self.header_status,
        ):
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        meta = QHBoxLayout()
        meta.setSpacing(18)
        meta.addWidget(self.header_when)
        meta.addWidget(self.header_user)
        meta.addWidget(self.header_machine)
        meta.addWidget(self.header_site)
        meta.addWidget(self.header_status)
        meta.addStretch(1)

        self.path_hint = QLabel()
        self.path_hint.setWordWrap(True)
        self.path_hint.setStyleSheet("color: #64748b;")
        self.path_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.phantom_combo = QComboBox()
        self.phantom_combo.currentIndexChanged.connect(self._on_phantom_changed)
        phantom_row = QHBoxLayout()
        phantom_row.addWidget(QLabel("Phantom"))
        phantom_row.addWidget(self.phantom_combo, 1)
        phantom_row.addStretch(1)

        self.tags = QLabel()
        self.tags.setWordWrap(True)
        self.tags.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.moments_btn = QPushButton("Calculate Image Moments")
        self.moments_btn.clicked.connect(self._calculate_moments)
        set_button_icon(self.moments_btn, "moments")
        moments_row = QHBoxLayout()
        moments_row.addWidget(self.moments_btn)
        moments_row.addStretch(1)
        self.moments_result = QLabel()
        self.moments_result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.moments_result.setFont(QFont("Consolas", 10))
        self.moments_result.hide()
        self.source_caption = QLabel("Source image")
        self.source_caption.setStyleSheet("color: #64748b;")
        self.source_image = QLabel()
        self.source_image.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._source_pixels = None
        self._source_invert = False
        self._pix_min = 0.0
        self._pix_max = 1.0
        self.level_slider = QSlider(Qt.Horizontal)
        self.window_slider = QSlider(Qt.Horizontal)
        for slider in (self.level_slider, self.window_slider):
            slider.setRange(0 if slider is self.level_slider else 1, 1000)
            slider.setFixedWidth(120)
        self.level_value = QLabel()
        self.window_value = QLabel()
        for label in (self.level_value, self.window_value):
            label.setFixedWidth(64)
        self.equalize_box = QCheckBox("Equalize")
        self.equalize_box.setChecked(True)
        self.auto_window_btn = QPushButton("Auto")
        set_button_icon(self.auto_window_btn, "auto")
        self.level_slider.valueChanged.connect(self._render_source)
        self.window_slider.valueChanged.connect(self._render_source)
        self.equalize_box.stateChanged.connect(self._render_source)
        self.auto_window_btn.clicked.connect(self._apply_auto_window)
        self.window_panel = QWidget()
        self.window_panel.setObjectName("imageToolbar")
        self.window_panel.setStyleSheet(
            "QWidget#imageToolbar { background: #f3f4f6; border-radius: 4px; }"
        )
        panel_layout = QHBoxLayout(self.window_panel)
        panel_layout.setContentsMargins(8, 4, 8, 4)
        panel_layout.setSpacing(8)
        panel_layout.addWidget(QLabel("Level"))
        panel_layout.addWidget(self.level_slider)
        panel_layout.addWidget(self.level_value)
        panel_layout.addWidget(QLabel("Window"))
        panel_layout.addWidget(self.window_slider)
        panel_layout.addWidget(self.window_value)
        panel_layout.addWidget(self.equalize_box)
        panel_layout.addWidget(self.auto_window_btn)
        panel_layout.addStretch(1)
        self.analyzed_caption = QLabel("Analyzed image")
        self.analyzed_caption.setStyleSheet("color: #64748b;")
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.pass_fail = QLabel()
        self.pass_fail.setWordWrap(True)
        self.pass_fail.setTextFormat(Qt.RichText)
        self.pass_fail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.pass_fail.hide()
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setMinimumHeight(160)

        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(self.tags)
        host_layout.addLayout(moments_row)
        host_layout.addWidget(self.moments_result)
        host_layout.addWidget(self.source_caption)
        host_layout.addWidget(self.window_panel)
        host_layout.addWidget(self.source_image)
        host_layout.addWidget(self.analyzed_caption)
        host_layout.addWidget(self.image)
        host_layout.addWidget(self.pass_fail)
        host_layout.addWidget(self.result)
        host_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(host)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)
        root.addLayout(buttons)
        root.addWidget(self.progress)
        root.addLayout(meta)
        root.addWidget(self.path_hint)
        root.addLayout(phantom_row)
        root.addWidget(scroll, 1)
        self.reload()

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._sync_buttons()
        self.progress.setVisible(busy)

    def _sync_buttons(self) -> None:
        ready = not self._busy
        self.run_btn.setEnabled(ready)
        self.docuforms_btn.setEnabled(ready)
        self.view_btn.setEnabled(ready)
        self.baseline_btn.setEnabled(ready)
        self.phantom_combo.setEnabled(ready)
        known = bool(self.case.site and self.case.device and self.selected_phantom())
        self.analysis_btn.setEnabled(ready and known)

    def edit_analysis_settings(self) -> None:
        self.sync_phantom()
        if not (self.case.site and self.case.device and self.case.phantom):
            return
        machine = self.case.device_name or self.case.device
        phantom = self.phantom_combo.currentText() or self.case.phantom
        edit_analysis_params(
            self,
            self.case.site,
            self.case.device,
            self.case.phantom,
            f"{self.case.site}   {machine}   {phantom}",
        )

    def apply_case(self, case: ImageCase) -> None:
        self.case = case
        self.reload()

    def selected_phantom(self) -> str:
        return str(self.phantom_combo.currentData() or "")

    def sync_phantom(self) -> None:
        self.case.phantom = self.selected_phantom()

    def title(self) -> str:
        return case_title(self.case)

    def _fill_phantoms(self) -> None:
        self.phantom_combo.blockSignals(True)
        self.phantom_combo.clear()
        selected = self.case.phantom
        options = [
            item
            for item in self.settings.get("Phantoms") or []
            if int(item.get("dim") or 2) == int(self.case.dim)
        ]
        if selected and not any(str(item.get("id")) == selected for item in options):
            options.append({"id": selected, "name": selected, "dim": self.case.dim})
        self.phantom_combo.addItem("(choose)", "")
        pick = 0
        for index, item in enumerate(options, start=1):
            self.phantom_combo.addItem(str(item.get("name") or item.get("id")), item.get("id"))
            if str(item.get("id")) == selected:
                pick = index
        if pick == 0 and len(options) == 1:
            pick = 1
            self.case.phantom = str(options[0].get("id") or "")
        self.phantom_combo.setCurrentIndex(pick)
        self.phantom_combo.blockSignals(False)

    def _on_phantom_changed(self, _index: int) -> None:
        self.case.phantom = self.selected_phantom()
        self.baseline_btn.setVisible(self._baseline_configured())
        self._sync_buttons()

    def reload(self) -> None:
        case = self.case
        when = " ".join(part for part in (case.performed_date, case.performed_time) if part) or "-"
        self.header_when.setText(f"Date/Time   {when}")
        self.header_user.setText(f"Performed by   {case.performed_by or '-'}")
        machine = case.device_name or case.device
        self.header_machine.setText(f"Machine   {machine}" if machine else "")
        self.header_site.setText(f"Site   {case.site}" if case.site else "")
        status = "Analyzed" if case.status == "analyzed" else "New"
        color = _PASS if case.status == "analyzed" else _MUTED
        self.header_status.setText(status)
        self.header_status.setStyleSheet(f"font-weight: 700; color: {color};")
        if case.folder is not None:
            self.path_hint.setText(str(case.folder))
        else:
            self.path_hint.setText(
                "Not copied yet. Run Analysis copies this image into the output folder."
            )
        self._fill_phantoms()
        self.view_btn.setVisible(True)
        self.baseline_btn.setVisible(self._baseline_configured())
        kind = "3D" if int(case.dim) == 3 else "2D"
        details = [
            TechniqueItem("Kind", kind),
            TechniqueItem("Modality", case.modality or "-"),
            TechniqueItem("Description", case.description or "-"),
            TechniqueItem("Station", case.station or "-"),
            TechniqueItem("Serial", case.serial or "-"),
            TechniqueItem("Images", str(len(case.files))),
            TechniqueItem("Source", case.source_folder or "-"),
            TechniqueItem("Imaging technique", heading=True),
        ]
        details.extend(self._technique_lines())
        self.tags.setTextFormat(Qt.RichText)
        self.tags.setText(render_detail_html(details))
        self._moment_gen += 1
        self._set_moment_busy(False)
        self.moments_result.clear()
        self.moments_result.hide()
        self._show_source_image()
        self._show_image()
        self._show_result()
        self.report_btn.setEnabled(self._report_path() is not None)
        self._sync_buttons()

    def _calculate_moments(self) -> None:
        if self._moment_busy:
            return
        files = self._dicom_files()
        if not files:
            self._show_moments("No DICOM image is available.")
            return
        if int(self.case.dim) == 3:
            self._start_volume_moments(files)
            return
        loaded = load_preview(files[0])
        if loaded is None:
            self._show_moments("Could not read the image pixels.")
            return
        pixels, _invert = loaded
        try:
            text = format_image_moments(pixels)
        except Exception as exc:
            self._show_moments(f"Could not calculate image moments.\n{exc}")
            return
        self._show_moments(text)

    def _start_volume_moments(self, files: list[str]) -> None:
        self._moment_gen += 1
        generation = self._moment_gen
        self._set_moment_busy(True)
        self._show_moments("Calculating…")
        worker = _VolumeMoments(files)
        _LIVE_MOMENT_WORKERS.add(worker)
        worker.done.connect(lambda text, generation=generation: self._moments_ready(generation, text))
        worker.finished.connect(lambda worker=worker: _LIVE_MOMENT_WORKERS.discard(worker))
        self._moment_worker = worker
        worker.start()

    def _moments_ready(self, generation: int, text: str) -> None:
        if generation != self._moment_gen:
            return
        self._set_moment_busy(False)
        self._show_moments(text)

    def _set_moment_busy(self, busy: bool) -> None:
        if busy and not self._moment_busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        elif self._moment_busy and not busy:
            QApplication.restoreOverrideCursor()
        self._moment_busy = busy
        self.moments_btn.setEnabled(not busy)

    def _release_moment_cursor(self) -> None:
        self._moment_gen += 1
        if self._moment_busy:
            QApplication.restoreOverrideCursor()
            self._moment_busy = False

    def _show_moments(self, text: str) -> None:
        self.moments_result.setText(text)
        self.moments_result.show()

    def _technique_lines(self) -> list[TechniqueItem]:
        path = self._first_dicom()
        if path is None:
            return [TechniqueItem("Note", "No DICOM file is available.")]
        try:
            lines = technique_lines(path, self.case.dim, slices=self._slice_count())
        except Exception:
            return [TechniqueItem("Note", "Could not read the DICOM header.")]
        return lines or [TechniqueItem("Note", "No technique tags in the header.")]

    def _slice_count(self) -> int | None:
        if int(self.case.dim) != 3:
            return None
        return len(self._dicom_files()) or None

    def _dicom_files(self) -> list[str]:
        files = list(self.case.files)
        if not files and self.case.folder is not None:
            files = dicom_files_in_case(self.case.folder)
        return files

    def _first_dicom(self) -> Path | None:
        return first_dicom_file(self._dicom_files())

    def _report_path(self) -> Path | None:
        if self.case.folder is None:
            return None
        path = self.case.folder / "result.pdf"
        return path if path.is_file() else None

    def _preview_file(self) -> Path | None:
        return source_preview_file(self._dicom_files(), self.case.dim)

    def _set_pixmap(self, label: QLabel, pixmap: QPixmap) -> None:
        if pixmap.width() > 720:
            pixmap = pixmap.scaledToWidth(720, Qt.SmoothTransformation)
        label.setPixmap(pixmap)

    def _show_source_image(self) -> None:
        self.source_image.clear()
        self._source_pixels = None
        path = self._preview_file()
        kind = "middle slice" if int(self.case.dim) == 3 else "acquired image"
        if path is None:
            self._hide_source()
            return
        loaded = load_preview(path)
        if loaded is None:
            self.source_caption.setText("Could not display the source image.")
            self.source_caption.show()
            self.source_image.hide()
            self.window_panel.hide()
            return
        pixels, invert = loaded
        self._source_pixels = pixels
        self._source_invert = invert
        self._pix_min = float(pixels.min())
        self._pix_max = float(pixels.max())
        if self._pix_max <= self._pix_min:
            self._pix_max = self._pix_min + 1.0
        self.source_caption.setText(f"Source image ({kind})")
        self.source_caption.show()
        self.source_image.show()
        self.window_panel.show()
        self.equalize_box.setChecked(True)
        self._apply_auto_window()

    def _hide_source(self) -> None:
        self.source_caption.hide()
        self.source_image.hide()
        self.window_panel.hide()

    def _slider_level(self) -> float:
        span = self._pix_max - self._pix_min
        return self._pix_min + self.level_slider.value() / 1000.0 * span

    def _slider_width(self) -> float:
        span = max(self._pix_max - self._pix_min, 1.0)
        return max(self.window_slider.value() / 1000.0 * span, 1.0)

    def _set_sliders(self, center: float, width: float) -> None:
        span = max(self._pix_max - self._pix_min, 1.0)
        level = int(round((center - self._pix_min) / span * 1000))
        window = int(round(width / span * 1000))
        self.level_slider.blockSignals(True)
        self.window_slider.blockSignals(True)
        self.level_slider.setValue(min(max(level, 0), 1000))
        self.window_slider.setValue(min(max(window, 1), 1000))
        self.level_slider.blockSignals(False)
        self.window_slider.blockSignals(False)

    def _apply_auto_window(self) -> None:
        if self._source_pixels is None:
            return
        center, width = auto_window(self._source_pixels)
        self._set_sliders(center, width)
        self._render_source()

    def _render_source(self, *_args) -> None:
        if self._source_pixels is None:
            return
        center = self._slider_level()
        width = self._slider_width()
        self.level_value.setText(f"{center:.0f}")
        self.window_value.setText(f"{width:.0f}")
        array = to_uint8(self._source_pixels, center, width)
        if array is None:
            return
        if self._source_invert:
            array = np.ascontiguousarray(255 - array)
        if self.equalize_box.isChecked():
            array = equalize(array)
        height, width_px = array.shape
        qimage = QImage(array.data, width_px, height, width_px, QImage.Format_Grayscale8).copy()
        self._set_pixmap(self.source_image, QPixmap.fromImage(qimage))

    def _show_image(self) -> None:
        self.image.clear()
        if self.case.folder is None:
            self.analyzed_caption.hide()
            self.image.hide()
            return
        path = self.case.folder / "analyzed_image.png"
        if not path.is_file():
            self.analyzed_caption.hide()
            self.image.hide()
            return
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            self.analyzed_caption.hide()
            self.image.hide()
            return
        self.analyzed_caption.show()
        self.image.show()
        self._set_pixmap(self.image, pixmap)

    def _show_result(self) -> None:
        text = ""
        folder = self.case.folder
        if folder is not None:
            for name in ("result.txt", "analysis.log"):
                path = folder / name
                if path.is_file():
                    text = path.read_text(encoding="utf-8", errors="replace")
                    break
        self.result.setPlainText(text)
        self.result.setVisible(bool(text))
        self._show_pass_fail()

    def _read_result(self) -> dict | None:
        folder = self.case.folder
        if folder is None:
            return None
        path = folder / "result.json"
        if not path.is_file():
            return None
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return result if isinstance(result, dict) else None

    def _show_pass_fail(self) -> None:
        self.pass_fail.hide()
        self.pass_fail.clear()
        result = self._read_result()
        if result is None:
            return
        config = load_phantom_config(self.case)
        if not isinstance(config.get("pass_fail"), dict) and isinstance(result.get("config"), dict):
            config = result["config"]
        rows = phantom_pass_fail(result, config)
        if not rows:
            return
        lines = ["<b>Pass/fail</b>"]
        for row in rows:
            status = "PASS" if row["passed"] else "FAIL"
            color = _PASS if row["passed"] else _FAIL
            limit = row["limit"] if "limit" in row else f"minimum {row['minimum']}"
            lines.append(
                f"{row['label']}: {row['value']}&nbsp;&nbsp;{limit}"
                f"&nbsp;&nbsp;<span style='color:{color};font-weight:600'>{status}</span>"
            )
        overall = all(row["passed"] for row in rows)
        color = _PASS if overall else _FAIL
        status = "PASS" if overall else "FAIL"
        lines.append(f"Overall:&nbsp;&nbsp;<span style='color:{color};font-weight:600'>{status}</span>")
        self.pass_fail.setText("<br>".join(lines))
        self.pass_fail.show()

    def show_dicom_tags(self) -> None:
        path = self._first_dicom()
        if path is None:
            QMessageBox.information(self, "Dicom Tags", "No DICOM file is available for this case.")
            return
        note = ""
        file_count = len(self._dicom_files())
        if int(self.case.dim) == 3 and file_count > 1:
            note = f"First image of {file_count}."
        show_dicom_tags(path, self, note)

    def _baseline_workspace(self) -> Path | None:
        phantom = self.selected_phantom() or self.case.phantom
        if not (self.case.site and self.case.device and phantom):
            return None
        from .analysis import phantom_config_file
        from .phantoms.jawcalbbmvopen import reference_workspace_path

        config = phantom_config_file(self.case.site, self.case.device, phantom)
        if not config.is_file():
            return None
        try:
            return reference_workspace_path(config)
        except (OSError, ValueError, json.JSONDecodeError):
            return None

    def _baseline_configured(self) -> bool:
        return self._baseline_workspace() is not None

    def view_baseline_case(self) -> None:
        path = self._baseline_workspace()
        if path is None or not path.is_file():
            QMessageBox.information(
                self,
                "View Baseline Case",
                "This phantom config has no baseline case workspace.",
            )
            return
        settings = settings_with_labeler(self, self.settings, 2)
        if settings is None:
            return
        self.settings = settings
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            from .viewer_2d import launch_workspace

            launch_workspace(settings, path)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            QMessageBox.critical(self, "View Baseline Case", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def view_image(self) -> None:
        files = self._dicom_files()
        if not files:
            QMessageBox.information(self, "View Image", "No DICOM file is available for this case.")
            return
        dim = 3 if int(self.case.dim) == 3 else 2
        settings = settings_with_labeler(self, self.settings, dim)
        if settings is None:
            return
        self.settings = settings
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if dim == 3:
                launch_viewer_3d(settings, files, self.case.folder)
                return
            result = self._read_result()
            centers = result.get("centers_mm") if isinstance(result, dict) else None
            kind = result.get("analysis_type") if isinstance(result, dict) else None
            if (
                kind in ("JawCalBBMVOpen", "JawCalBBkV", "JawCalBBMV10x10")
                and isinstance(centers, dict)
                and self.case.folder is not None
            ):
                path = self._first_dicom()
                if path is None:
                    raise FileNotFoundError("No DICOM file is available for this case.")
                if kind == "JawCalBBMV10x10":
                    from .phantoms.jawcalbbmv10x10 import open_result_in_labeler
                else:
                    from .phantoms.jawcalbbmvopen import open_result_in_labeler

                open_result_in_labeler(settings, path, result, self.case.folder)
                return
            launch_viewer_2d(settings, files, self.case.folder)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            QMessageBox.critical(self, "View Image", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def view_report(self) -> None:
        path = self._report_path()
        if path is None:
            QMessageBox.information(self, "Pylinac-ImageQA", "No result.pdf for this case yet.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
