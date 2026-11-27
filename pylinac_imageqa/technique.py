"""Imaging technique read from one DICOM header for the case tab."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from pathlib import Path

import pydicom
from pydicom.multival import MultiValue

# Portal and CT images are expected at 150 cm. A few millimetres of readout
# noise (1500.02 mm) still counts as that distance.
EXPECTED_SID_MM = 1500.0
SID_TOLERANCE_MM = 5.0


@dataclass(frozen=True)
class TechniqueItem:
    label: str
    value: str = ""
    warning: bool = False
    heading: bool = False


TECHNIQUE_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("tech_rows", "Image rows", "number"),
    ("tech_columns", "Image columns", "number"),
    ("tech_pixel_spacing_row_mm", "Pixel spacing, row (mm)", "number"),
    ("tech_pixel_spacing_col_mm", "Pixel spacing, column (mm)", "number"),
    ("tech_slices", "Slices", "number"),
    ("tech_slice_thickness_mm", "Slice thickness (mm)", "number"),
    ("tech_detector_height_cm", "Detector height (cm)", "number"),
    ("tech_detector_width_cm", "Detector width (cm)", "number"),
    ("tech_data_collection_diameter_cm", "Data collection diameter (cm)", "number"),
    ("tech_reconstruction_diameter_cm", "Reconstruction diameter (cm)", "number"),
    ("tech_sid_cm", "Source to imager (cm)", "number"),
    ("tech_source_to_patient_cm", "Source to patient (cm)", "number"),
    ("tech_sad_cm", "Source to axis (cm)", "number"),
    ("tech_kvp", "kVp", "number"),
    ("tech_kv", "kV", "number"),
    ("tech_tube_current_ma", "Tube current (mA)", "number"),
    ("tech_exposure_time_ms", "Exposure time (ms)", "number"),
    ("tech_exposure_mas", "Exposure (mAs)", "number"),
    ("tech_meterset_mu", "Meterset (MU)", "number"),
    ("tech_focal_spot_mm", "Focal spot (mm)", "number"),
    ("tech_gantry_tilt_deg", "Gantry tilt (deg)", "number"),
    ("tech_table_height_cm", "Table height (cm)", "number"),
    ("tech_ctdi_vol_mgy", "CTDIvol (mGy)", "number"),
    ("tech_filter", "Filter", "text"),
    ("tech_kernel", "Convolution kernel", "text"),
    ("tech_rotation", "Rotation", "text"),
    ("tech_beam", "Beam", "text"),
    ("tech_imager_mode", "Imager mode", "text"),
    ("tech_software", "Software", "text"),
)


def technique_values(path: str | Path, dim: int = 2, slices: int | None = None) -> dict:
    """Numeric and text technique values for DocuForms. Distances that are SID are in cm."""
    dataset = pydicom.dcmread(str(path), stop_before_pixels=True)
    modality = str(getattr(dataset, "Modality", "") or "").upper()
    if modality == "CT" or (int(dim) == 3 and modality != "RTIMAGE"):
        return _ct_values(dataset, slices)
    return _planar_values(dataset)


def technique_lines(path: str | Path, dim: int = 2, slices: int | None = None) -> list[TechniqueItem]:
    """Return size and technique rows for one image. Distances that are SID are in cm.

    ``slices`` is the number of images in a 3D series. One slice header does not
    carry that count, so the caller passes the series length.
    """
    dataset = pydicom.dcmread(str(path), stop_before_pixels=True)
    modality = str(getattr(dataset, "Modality", "") or "").upper()
    if modality == "CT" or (int(dim) == 3 and modality != "RTIMAGE"):
        return _ct_lines(dataset, slices)
    return _planar_lines(dataset)


def render_detail_html(items: list[TechniqueItem]) -> str:
    """Qt rich text for the case detail. A warning value is shown in red."""
    lines: list[str] = []
    for item in items:
        if item.heading:
            lines.append(f"<b>{escape(item.label)}</b>")
            continue
        value = escape(item.value)
        if item.warning:
            value = f'<span style="color:#b91c1c; font-weight:700;">{value}</span>'
        lines.append(f"{escape(item.label)}: {value}")
    return "<br>".join(lines)


def _put_number(values: dict, key: str, value: float | None, digits: int) -> None:
    if value is None:
        return
    rounded = round(float(value), digits)
    values[key] = int(rounded) if digits == 0 else rounded


def _put_cm(values: dict, key: str, millimeters: float | None, digits: int = 1) -> None:
    if millimeters is None:
        return
    _put_number(values, key, millimeters / 10.0, digits)


def _put_text(values: dict, key: str, text: str) -> None:
    if text:
        values[key] = text


def _ct_values(dataset, slices: int | None = None) -> dict:
    values: dict = {}
    _put_size(values, dataset, spacing_name="PixelSpacing")
    count = _slice_count(dataset, slices)
    if count is not None:
        values["tech_slices"] = int(count)
    _put_number(values, "tech_slice_thickness_mm", _number(dataset, "SliceThickness"), 3)
    _put_cm(values, "tech_data_collection_diameter_cm", _number(dataset, "DataCollectionDiameter"))
    _put_cm(values, "tech_reconstruction_diameter_cm", _number(dataset, "ReconstructionDiameter"))
    _put_cm(values, "tech_sid_cm", _number(dataset, "DistanceSourceToDetector"))
    _put_cm(values, "tech_source_to_patient_cm", _number(dataset, "DistanceSourceToPatient"))
    _put_number(values, "tech_kvp", _number(dataset, "KVP"), 1)
    _put_number(values, "tech_tube_current_ma", _number(dataset, "XRayTubeCurrent"), 1)
    _put_number(values, "tech_exposure_time_ms", _number(dataset, "ExposureTime"), 0)
    _put_number(values, "tech_exposure_mas", _number(dataset, "Exposure"), 1)
    _put_text(values, "tech_filter", _text(dataset, "FilterType"))
    _put_number(values, "tech_focal_spot_mm", _number(dataset, "FocalSpots"), 2)
    _put_text(values, "tech_kernel", _text(dataset, "ConvolutionKernel"))
    _put_number(values, "tech_gantry_tilt_deg", _number(dataset, "GantryDetectorTilt"), 1)
    _put_text(values, "tech_rotation", _text(dataset, "RotationDirection"))
    _put_cm(values, "tech_table_height_cm", _number(dataset, "TableHeight"))
    _put_number(values, "tech_ctdi_vol_mgy", _number(dataset, "CTDIvol"), 2)
    _put_text(values, "tech_software", _text(dataset, "SoftwareVersions"))
    return values


def _planar_values(dataset) -> dict:
    values: dict = {}
    spacing = _pair(dataset, "ImagePlanePixelSpacing") or _pair(dataset, "PixelSpacing")
    _put_size(values, dataset, spacing=spacing)
    rows = _int(getattr(dataset, "Rows", None))
    cols = _int(getattr(dataset, "Columns", None))
    if rows and cols and spacing is not None:
        row_spacing, col_spacing = spacing
        _put_number(values, "tech_detector_height_cm", rows * row_spacing / 10.0, 1)
        _put_number(values, "tech_detector_width_cm", cols * col_spacing / 10.0, 1)
    sid = _number(dataset, "RTImageSID")
    if sid is None:
        sid = _number(dataset, "DistanceSourceToDetector")
    _put_cm(values, "tech_sid_cm", sid)
    sad = _number(dataset, "RadiationMachineSAD")
    if sad is None:
        _put_cm(values, "tech_source_to_patient_cm", _number(dataset, "DistanceSourceToPatient"))
    else:
        _put_cm(values, "tech_sad_cm", sad)
    description = _description_lines(dataset)
    if description:
        values["tech_beam"] = description[0]
    mode = _mode_id(description)
    if mode:
        values["tech_imager_mode"] = mode
    exposure = _exposure_dataset(dataset)
    kvp = _number(exposure, "KVP")
    beam = description[0].casefold() if description else ""
    if kvp is not None and kvp < 400 and "[mv]" not in beam:
        _put_number(values, "tech_kv", kvp, 1)
    _put_number(values, "tech_tube_current_ma", _number(exposure, "XRayTubeCurrent"), 1)
    _put_number(values, "tech_exposure_time_ms", _number(exposure, "ExposureTime"), 0)
    _put_number(values, "tech_exposure_mas", _number(exposure, "Exposure"), 1)
    meterset = _number(exposure, "MetersetExposure")
    if meterset is not None:
        digits = 6 if abs(meterset) < 1 else 3
        _put_number(values, "tech_meterset_mu", meterset, digits)
    _put_cm(values, "tech_table_height_cm", _planar_table_height_mm(dataset))
    _put_text(values, "tech_software", _text(dataset, "SoftwareVersions"))
    return values


def _put_size(values: dict, dataset, spacing_name: str = "", spacing=None) -> None:
    rows = _int(getattr(dataset, "Rows", None))
    cols = _int(getattr(dataset, "Columns", None))
    if rows:
        values["tech_rows"] = rows
    if cols:
        values["tech_columns"] = cols
    if spacing is None and spacing_name:
        spacing = _pair(dataset, spacing_name)
    if spacing is None:
        return
    row_spacing, col_spacing = spacing
    _put_number(values, "tech_pixel_spacing_row_mm", row_spacing, 3)
    _put_number(values, "tech_pixel_spacing_col_mm", col_spacing, 3)


def _ct_lines(dataset, slices: int | None = None) -> list[TechniqueItem]:
    items: list[TechniqueItem] = []
    _add_size(items, dataset, spacing_name="PixelSpacing")
    count = _slice_count(dataset, slices)
    if count is not None:
        items.append(TechniqueItem("Slices", str(count)))
    _add_mm(items, "Slice thickness", _number(dataset, "SliceThickness"), digits=3)
    _add_cm(items, "Data collection diameter", _number(dataset, "DataCollectionDiameter"))
    _add_cm(items, "Reconstruction diameter", _number(dataset, "ReconstructionDiameter"))
    _add_sid(items, _number(dataset, "DistanceSourceToDetector"))
    _add_cm(items, "Source to patient", _number(dataset, "DistanceSourceToPatient"))
    _add_unit(items, "kVp", _number(dataset, "KVP"), "kV", digits=1)
    _add_unit(items, "Tube current", _number(dataset, "XRayTubeCurrent"), "mA", digits=1)
    _add_unit(items, "Exposure time", _number(dataset, "ExposureTime"), "ms", digits=0)
    _add_unit(items, "Exposure", _number(dataset, "Exposure"), "mAs", digits=1)
    _add_text(items, "Filter", _text(dataset, "FilterType"))
    _add_unit(items, "Focal spot", _number(dataset, "FocalSpots"), "mm", digits=2)
    _add_text(items, "Convolution kernel", _text(dataset, "ConvolutionKernel"))
    tilt = _number(dataset, "GantryDetectorTilt")
    if tilt is not None:
        items.append(TechniqueItem("Gantry tilt", f"{_trim(tilt, 1)}°"))
    _add_text(items, "Rotation", _text(dataset, "RotationDirection"))
    _add_cm(items, "Table height", _number(dataset, "TableHeight"))
    _add_unit(items, "CTDIvol", _number(dataset, "CTDIvol"), "mGy", digits=2)
    _add_text(items, "Software", _text(dataset, "SoftwareVersions"))
    return items


def _planar_lines(dataset) -> list[TechniqueItem]:
    items: list[TechniqueItem] = []
    spacing = _pair(dataset, "ImagePlanePixelSpacing") or _pair(dataset, "PixelSpacing")
    _add_size(items, dataset, spacing=spacing)
    rows = _int(getattr(dataset, "Rows", None))
    cols = _int(getattr(dataset, "Columns", None))
    if rows and cols and spacing is not None:
        row_spacing, col_spacing = spacing
        height_cm = rows * row_spacing / 10.0
        width_cm = cols * col_spacing / 10.0
        items.append(TechniqueItem("Detector size", f"{height_cm:.1f} × {width_cm:.1f} cm"))
    sid = _number(dataset, "RTImageSID")
    if sid is None:
        sid = _number(dataset, "DistanceSourceToDetector")
    _add_sid(items, sid)
    sad = _number(dataset, "RadiationMachineSAD")
    if sad is None:
        _add_cm(items, "Source to patient", _number(dataset, "DistanceSourceToPatient"))
    else:
        _add_cm(items, "Source to axis", sad)
    description = _description_lines(dataset)
    if description:
        items.append(TechniqueItem("Beam", description[0]))
    mode = _mode_id(description)
    if mode:
        items.append(TechniqueItem("Imager mode", mode))
    exposure = _exposure_dataset(dataset)
    kvp = _number(exposure, "KVP")
    beam = description[0].casefold() if description else ""
    if kvp is not None and kvp < 400 and "[mv]" not in beam:
        _add_unit(items, "kV", kvp, "kV", digits=1)
    _add_unit(items, "Tube current", _number(exposure, "XRayTubeCurrent"), "mA", digits=1)
    _add_unit(items, "Exposure time", _number(exposure, "ExposureTime"), "ms", digits=0)
    _add_unit(items, "Exposure", _number(exposure, "Exposure"), "mAs", digits=1)
    meterset = _number(exposure, "MetersetExposure")
    if meterset is not None:
        digits = 6 if abs(meterset) < 1 else 3
        items.append(TechniqueItem("Meterset", f"{_trim(meterset, digits)} MU"))
    _add_cm(items, "Table height", _planar_table_height_mm(dataset))
    _add_text(items, "Software", _text(dataset, "SoftwareVersions"))
    return items


def _slice_count(dataset, slices: int | None) -> int | None:
    if slices is not None and int(slices) > 0:
        return int(slices)
    for name in ("NumberOfFrames", "NumberOfSlices"):
        found = _int(getattr(dataset, name, None))
        if found and found > 0:
            return found
    return None


def _add_size(items: list[TechniqueItem], dataset, spacing_name: str = "", spacing=None) -> None:
    rows = _int(getattr(dataset, "Rows", None))
    cols = _int(getattr(dataset, "Columns", None))
    if rows and cols:
        items.append(TechniqueItem("Image size", f"{rows} × {cols} (rows × columns)"))
    if spacing is None and spacing_name:
        spacing = _pair(dataset, spacing_name)
    if spacing is None:
        return
    row_spacing, col_spacing = spacing
    if abs(row_spacing - col_spacing) < 1e-4:
        text = f"{_trim(row_spacing, 3)} mm"
    else:
        text = f"{_trim(row_spacing, 3)} × {_trim(col_spacing, 3)} mm (row × column)"
    items.append(TechniqueItem("Pixel spacing", text))


def _add_sid(items: list[TechniqueItem], millimeters: float | None) -> None:
    if millimeters is None:
        return
    text = f"{millimeters / 10.0:.1f} cm"
    warning = abs(millimeters - EXPECTED_SID_MM) > SID_TOLERANCE_MM
    if warning:
        text += " (expected 150 cm)"
    items.append(TechniqueItem("Source to imager", text, warning=warning))


def _add_cm(items: list[TechniqueItem], label: str, millimeters: float | None) -> None:
    if millimeters is None:
        return
    items.append(TechniqueItem(label, f"{millimeters / 10.0:.1f} cm"))


def _add_mm(items: list[TechniqueItem], label: str, millimeters: float | None, digits: int) -> None:
    if millimeters is None:
        return
    items.append(TechniqueItem(label, f"{_trim(millimeters, digits)} mm"))


def _add_unit(items: list[TechniqueItem], label: str, value: float | None, unit: str, digits: int) -> None:
    if value is None:
        return
    items.append(TechniqueItem(label, f"{_trim(value, digits)} {unit}"))


def _add_text(items: list[TechniqueItem], label: str, value: str) -> None:
    if value:
        items.append(TechniqueItem(label, value))


def _planar_table_height_mm(dataset) -> float | None:
    """RT Image stores couch height as Table Top Vertical Position, in mm."""
    exposure = _exposure_dataset(dataset)
    height = _number(exposure, "TableTopVerticalPosition")
    if height is None and exposure is not dataset:
        height = _number(dataset, "TableTopVerticalPosition")
    if height is None:
        height = _number(dataset, "TableHeight")
    return height


def _exposure_dataset(dataset):
    sequence = getattr(dataset, "ExposureSequence", None)
    if sequence:
        return sequence[0]
    return dataset


def _description_lines(dataset) -> list[str]:
    raw = str(getattr(dataset, "RTImageDescription", "") or "")
    return [line.strip() for line in raw.replace("\r", "\n").split("\n") if line.strip()]


def _mode_id(lines: list[str]) -> str:
    for line in lines:
        name, sep, value = line.partition(":")
        if sep and name.strip().casefold() == "modeid":
            return value.strip()
    return ""


def _pair(dataset, name: str) -> tuple[float, float] | None:
    values = _floats(getattr(dataset, name, None))
    if len(values) >= 2:
        return values[0], values[1]
    if len(values) == 1:
        return values[0], values[0]
    return None


def _number(dataset, name: str) -> float | None:
    values = _floats(getattr(dataset, name, None))
    return values[0] if values else None


def _floats(value) -> list[float]:
    if value is None or value == "":
        return []
    items = value if isinstance(value, (list, tuple, MultiValue)) else [value]
    found: list[float] = []
    for item in items:
        try:
            found.append(float(item))
        except (TypeError, ValueError):
            continue
    return found


def _text(dataset, name: str) -> str:
    value = getattr(dataset, name, None)
    if value is None:
        return ""
    if isinstance(value, (list, tuple, MultiValue)):
        return " ".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _trim(value: float, digits: int) -> str:
    text = f"{value:.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
