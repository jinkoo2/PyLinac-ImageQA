"""Submit one analyzed case to DocuForms2.

The form id is pylinac_imageqa_{site}_{device}_{phantom}. The form is created
the first time that combination is pushed, and its layout is updated when the
HTML changes. CatPhan results are grouped into sections and tables. Analysis
warnings are not submitted. The submission includes the pylinac version
for analyses that use Pylinac. Jaw calibration analyses leave that version
out of the form and the PDF. result.pdf is attached when it exists, along
with the analyzed PNG images.
"""

from __future__ import annotations

import base64
import json
import math
import mimetypes
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

import pylinac

from .analysis import load_phantom_config, phantom_pass_fail
from .cases import ImageCase, dicom_files_in_case
from .dicom_dump import first_dicom_file
from .settings import DEFAULT_DOCUFORMS_URL
from .technique import TECHNIQUE_FIELDS, technique_values
_SAFE = re.compile(r"[^a-z0-9_-]+")
_HEADER = ("performed_at", "performed_by", "site", "device", "phantom", "pylinac_version")
_SKIP = {"config", "warnings", "roi_settings"}
_HU_ORDER = (
    "Air",
    "PMP",
    "50% Bone",
    "Bone50",
    "LDPE",
    "Poly",
    "Polystyrene",
    "Acrylic",
    "20% Bone",
    "Bone20",
    "Delrin",
    "Teflon",
)
_LINE_LABELS = ("pt1→pt2", "pt2→pt3", "pt3→pt4", "pt4→pt1")
_UNIFORMITY_ORDER = ("Center", "Top", "Right", "Bottom", "Left")
_GEOMETRY_MM = 50.0
MARKER_NAME = ".docuforms2.json"


def form_id(site: str, device: str, phantom: str) -> str:
    """pylinac_imageqa_{site}_{device}_{phantom}, lower case."""

    def piece(value: str) -> str:
        cleaned = _SAFE.sub("", str(value or "").strip().lower())
        return cleaned or "unknown"

    return f"pylinac_imageqa_{piece(site)}_{piece(device)}_{piece(phantom)}"


# Form titles that describe the test, keyed by lower-case phantom name.
_PHANTOM_TITLES = {
    "jawcalbbmvopen": "MV Image Geometry Check (JawCalBBMVOpen)",
    "jawcalbbkv": "kV Image Geometry Check (JawCalBBkV)",
    "jawcalbbmv10x10": "Light/Radiation Field Congruence (JawCalBBMV10x10)",
}


def form_title(case: ImageCase) -> str:
    """"ImageQA {site} {device} {phantom}", with a descriptive name for some phantoms."""
    phantom = str(case.phantom or "").strip()
    name = _PHANTOM_TITLES.get(phantom.lower(), phantom)
    return f"ImageQA {case.site} {case.device_name or case.device} {name}"


def pylinac_version() -> str:
    return str(getattr(pylinac, "__version__", "") or "")


def api_root(url: str) -> str:
    """API origin. The website port 9002 is sent to the form API on 9001."""
    parsed = urllib.parse.urlsplit(str(url or "").strip() or DEFAULT_DOCUFORMS_URL)
    if not parsed.scheme or not parsed.hostname:
        raise ValueError("DocuForms URL is not valid.")
    port = 9001 if parsed.port == 9002 else parsed.port
    netloc = f"{parsed.hostname}:{port}" if port else parsed.hostname
    return urllib.parse.urlunsplit((parsed.scheme, netloc, "", "", ""))


def _field_name(key: str) -> str:
    return _SAFE.sub("_", str(key or "").strip().lower()).strip("_") or "field"


def _performed_at(case: ImageCase) -> str:
    day = str(case.performed_date or "").strip()
    clock = str(case.performed_time or "").strip()
    if len(day) == 8 and day.isdigit():
        day = f"{day[0:4]}-{day[4:6]}-{day[6:8]}"
    if len(clock) == 6 and clock.isdigit():
        clock = f"{clock[0:2]}:{clock[2:4]}:{clock[4:6]}"
    if day and clock:
        return f"{day}T{clock}"
    return day


def flatten_result(value, prefix: str = ""):
    """Scalar leaves of a result.json object. Config, warnings, and ROI setup are omitted."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _SKIP:
                continue
            name = _field_name(f"{prefix}_{key}" if prefix else key)
            yield from flatten_result(item, name)
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            yield from flatten_result(item, f"{prefix}_{index}" if prefix else str(index))
        return
    if isinstance(value, bool):
        yield prefix, "true" if value else "false"
        return
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if math.isfinite(number):
            yield prefix, int(value) if isinstance(value, int) else number
        return
    if isinstance(value, str) and value.strip() and prefix:
        yield prefix, value.strip()


def _round(value, places: int):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, places)


def _pass_text(value) -> str:
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "pass", "passed", "yes"):
            return "PASS"
        if text in ("false", "fail", "failed", "no"):
            return "FAIL"
        return ""
    if isinstance(value, bool):
        return "PASS" if value else "FAIL"
    return ""


def _is_pass_flag(value) -> bool | None:
    text = _pass_text(value)
    if text == "PASS":
        return True
    if text == "FAIL":
        return False
    return None


def _visibility_text(value) -> str:
    flag = _is_pass_flag(value)
    if flag is True:
        return "Visible"
    if flag is False:
        return "Not Visible"
    return ""


def _is_catphan(result: dict | None) -> bool:
    module = result.get("ctp404") if isinstance(result, dict) else None
    return isinstance(module, dict) and isinstance(module.get("hu_rois"), dict)


_PLANAR_TYPES = {
    "leeds",
    "las vegas",
    "leeds (blue)",
    "elekta las vegas",
    "si qc-3",
    "si qc-kv",
}


def _is_planar(result: dict | None) -> bool:
    """Leeds TOR, Las Vegas, QC-3, and QC-kV share pylinac's planar result."""
    if not isinstance(result, dict) or _is_catphan(result):
        return False
    kind = str(result.get("analysis_type") or "").strip().lower()
    return kind in _PLANAR_TYPES and isinstance(result.get("low_contrast_rois"), list)


def _is_fc2(result: dict | None) -> bool:
    """Standard Imaging FC-2 reports field size and BB offsets, not contrast ROIs."""
    if not isinstance(result, dict) or _is_catphan(result):
        return False
    return "field_size_x_mm" in result and "field_bb_offset_x_mm" in result


def _is_jawcal(result: dict | None) -> bool:
    """Jaw calibration BBs on an MV open field or a kV image (custom ImageQA analyses)."""
    if not isinstance(result, dict):
        return False
    return str(result.get("analysis_type") or "").strip().lower() in ("jawcalbbmvopen", "jawcalbbkv")


def _is_jawcal_10x10(result: dict | None) -> bool:
    """Light / radiation field congruence on the jaw calibration phantom, 10x10 field."""
    if not isinstance(result, dict):
        return False
    return str(result.get("analysis_type") or "").strip().lower() == "jawcalbbmv10x10"


_JAWS = ("X1", "X2", "Y1", "Y2")
_JAWCAL_BBS = ("TL", "TR", "BL", "BR", "CTR")
_JAWCAL_BB_LABELS = {
    "TL": "Top-left",
    "TR": "Top-right",
    "BL": "Bottom-left",
    "BR": "Bottom-right",
    "CTR": "Center",
}
_JAWCAL_SIDES = ("TL-TR", "TR-BR", "BR-BL", "BL-TL")
_JAWCAL_DIAGONALS = ("TL-BR", "TR-BL")


def _ordered(mapping: dict, preferred: tuple[str, ...]) -> list[tuple[str, dict]]:
    rows = []
    seen = set()
    for name in preferred:
        item = mapping.get(name)
        if isinstance(item, dict):
            rows.append((name, item))
            seen.add(name)
    for name, item in mapping.items():
        if name not in seen and isinstance(item, dict):
            rows.append((str(name), item))
    return rows


def _roi_fields(prefix: str, name: str, roi: dict, places: int) -> dict:
    stem = _field_name(f"{prefix}_{name}")
    fields = {}
    value = _round(roi.get("value"), places)
    expected = _round(roi.get("nominal_value"), places)
    if value is not None:
        fields[stem] = value
    if expected is not None:
        fields[f"{stem}_expected"] = expected
    difference = _round(roi.get("difference"), places)
    if difference is None and value is not None and expected is not None:
        difference = round(value - expected, places)
    if difference is not None:
        fields[f"{stem}_difference"] = difference
    passed = _pass_text(roi.get("passed"))
    if passed:
        fields[f"{stem}_passed"] = passed
    return fields


def _scaling_tolerance(result: dict) -> float:
    config = result.get("config") if isinstance(result.get("config"), dict) else {}
    params = config.get("analysis_params") if isinstance(config.get("analysis_params"), dict) else {}
    tolerance = _round(params.get("scaling_tolerance"), 3)
    return 1.0 if tolerance is None else float(tolerance)


def _put(values: dict, key: str, value) -> None:
    if value is None or value == "":
        return
    values[key] = value


def catphan_values(result: dict) -> dict:
    """CatPhan measurements for the section tables. Warnings are left out."""
    values: dict = {}
    _put(values, "catphan_model", str(result.get("catphan_model") or "").strip())
    _put(values, "catphan_roll_deg", _round(result.get("catphan_roll_deg"), 2))
    _put(values, "origin_slice", _round(result.get("origin_slice"), 0))
    _put(values, "num_images", _round(result.get("num_images"), 0))
    _put(values, "date_of_analysis", str(result.get("date_of_analysis") or "").strip())

    ctp404 = result.get("ctp404") if isinstance(result.get("ctp404"), dict) else {}
    _put(values, "hu_tolerance", _round(ctp404.get("hu_tolerance"), 1))
    _put(values, "scaling_tolerance", _round(_scaling_tolerance(result), 3))
    _put(values, "hu_linearity_passed", _pass_text(ctp404.get("hu_linearity_passed")))
    for name, roi in _ordered(ctp404.get("hu_rois") or {}, _HU_ORDER):
        values.update(_roi_fields("hu", name, roi, 1))
    tolerance = _scaling_tolerance(result)
    distances = ctp404.get("line_distances_mm")
    if isinstance(distances, list):
        for index, item in enumerate(distances, start=1):
            measured = _round(item, 2)
            if measured is None:
                continue
            difference = round(measured - _GEOMETRY_MM, 2)
            values[f"geo_{index}"] = measured
            values[f"geo_{index}_expected"] = _GEOMETRY_MM
            values[f"geo_{index}_difference"] = difference
            values[f"geo_{index}_passed"] = "PASS" if abs(difference) <= tolerance else "FAIL"
    average = _round(ctp404.get("avg_line_distance_mm"), 2)
    if average is not None:
        values["geo_average"] = average
        values["geo_average_expected"] = _GEOMETRY_MM
        values["geo_average_difference"] = round(average - _GEOMETRY_MM, 2)
    _put(values, "geo_average_passed", _pass_text(ctp404.get("geometry_passed")))
    _put(values, "slice_thickness", _round(ctp404.get("measured_slice_thickness_mm"), 3))
    _put(values, "slice_thickness_passed", _pass_text(ctp404.get("thickness_passed")))
    _put(values, "low_contrast_visibility", _round(ctp404.get("low_contrast_visibility"), 2))

    ctp486 = result.get("ctp486") if isinstance(result.get("ctp486"), dict) else None
    if ctp486:
        for name, roi in _ordered(ctp486.get("rois") or {}, _UNIFORMITY_ORDER):
            values.update(_roi_fields("uniformity", name, roi, 1))
        _put(values, "uniformity_index", _round(ctp486.get("uniformity_index"), 3))
        _put(values, "integral_non_uniformity", _round(ctp486.get("integral_non_uniformity"), 4))
        _put(values, "uniformity_passed", _pass_text(ctp486.get("passed")))
        _put(values, "nps_avg_power", _round(ctp486.get("nps_avg_power"), 4))
        _put(values, "nps_max_freq", _round(ctp486.get("nps_max_freq"), 4))

    ctp528 = result.get("ctp528") if isinstance(result.get("ctp528"), dict) else None
    if ctp528 and isinstance(ctp528.get("mtf_lp_mm"), dict):
        for key, item in ctp528["mtf_lp_mm"].items():
            measured = _round(item, 3)
            if measured is None:
                continue
            values[f"mtf_{_field_name(str(key))}_lp_mm"] = measured

    ctp515 = result.get("ctp515") if isinstance(result.get("ctp515"), dict) else None
    if ctp515:
        _put(values, "low_contrast_rois_seen", _round(ctp515.get("num_rois_seen"), 0))
        _put(values, "cnr_threshold", _round(ctp515.get("cnr_threshold"), 2))
        results = ctp515.get("roi_results") if isinstance(ctp515.get("roi_results"), dict) else {}
        for name, roi in results.items():
            if not isinstance(roi, dict):
                continue
            stem = _field_name(f"lc_{name}")
            _put(values, stem, _round(roi.get("visibility"), 3))
            _put(values, f"{stem}_visible", _visibility_text(roi.get("passed visibility")))
    return values


def _mtf_pairs(raw) -> list[tuple[str, object]]:
    pairs: list[tuple[str, object]] = []
    if isinstance(raw, dict):
        pairs.extend((str(key), item) for key, item in raw.items())
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                pairs.extend((str(key), value) for key, value in item.items())

    def sort_key(pair: tuple[str, object]) -> float:
        try:
            return float(pair[0])
        except (TypeError, ValueError):
            return 0.0

    return sorted(pairs, key=sort_key)


def planar_values(result: dict) -> dict:
    """Planar measurements. Warnings and phantom setup are left out."""
    values: dict = {}
    _put(values, "median_contrast", _round(result.get("median_contrast"), 3))
    _put(values, "median_cnr", _round(result.get("median_cnr"), 2))
    _put(values, "percent_integral_uniformity", _round(result.get("percent_integral_uniformity"), 2))
    kind = str(result.get("analysis_type") or "").strip().lower()
    if kind.startswith("si qc"):
        _put(values, "phantom_area_mm2", _round(result.get("phantom_area"), 2))
    rois = [item for item in result.get("low_contrast_rois") or [] if isinstance(item, dict)]
    seen = _round(result.get("num_contrast_rois_seen"), 0)
    if seen is not None:
        values["rois_seen"] = int(seen)
    for index, roi in enumerate(rois, start=1):
        stem = f"lc_{index}"
        _put(values, stem, _round(roi.get("visibility"), 3))
        _put(values, f"{stem}_threshold", _round(roi.get("visibility threshold"), 3))
        _put(values, f"{stem}_contrast", _round(roi.get("contrast"), 3))
        _put(values, f"{stem}_cnr", _round(roi.get("cnr"), 2))
        seen_text = _visibility_text(roi.get("passed visibility"))
        if seen_text:
            values[f"{stem}_seen"] = seen_text
    for key, item in _mtf_pairs(result.get("mtf_lp_mm")):
        measured = _round(item, 3)
        if measured is not None:
            values[f"mtf_{_field_name(key)}_lp_mm"] = measured
    return values


def fc2_values(result: dict) -> dict:
    """Field size and center offsets. Warnings and the config are left out."""
    values: dict = {}
    _put(values, "field_size_x_mm", _round(result.get("field_size_x_mm"), 1))
    _put(values, "field_size_y_mm", _round(result.get("field_size_y_mm"), 1))
    _put(values, "field_epid_offset_x_mm", _round(result.get("field_epid_offset_x_mm"), 1))
    _put(values, "field_epid_offset_y_mm", _round(result.get("field_epid_offset_y_mm"), 1))
    _put(values, "field_bb_offset_x_mm", _round(result.get("field_bb_offset_x_mm"), 1))
    _put(values, "field_bb_offset_y_mm", _round(result.get("field_bb_offset_y_mm"), 1))
    method = str(result.get("bb_detection_method") or "").strip()
    if method:
        values["bb_detection_method"] = method.capitalize()
    return values


def _jawcal_stem(prefix: str, key: str) -> str:
    return f"{prefix}_{_field_name(key.replace('-', '_'))}"


def jawcal_values(result: dict) -> dict:
    """Jaw calibration BB results, rounded, named like the CatPhan rows
    (value, ``_expected``, ``_difference``, ``_passed``)."""
    values: dict = {}
    _put(values, "overall_passed", _pass_text(result.get("passed")))
    _put(values, "spd_mm", _round(result.get("spd_mm"), 1))
    _put(values, "sid_mm", _round(result.get("sid_mm"), 1))
    _put(values, "registration_roi", str(result.get("registration_roi") or "").strip())
    registration = result.get("registration") if isinstance(result.get("registration"), dict) else {}
    _put(values, "registration_angle_deg", _round(registration.get("angle_deg"), 3))
    _put(values, "registration_shift_x_mm", _round(registration.get("shift_x_mm"), 2))
    _put(values, "registration_shift_y_mm", _round(registration.get("shift_y_mm"), 2))

    centers = result.get("centers_mm") if isinstance(result.get("centers_mm"), dict) else {}
    for name in _JAWCAL_BBS:
        point = centers.get(name)
        if isinstance(point, dict):
            _put(values, f"bb_{name.lower()}_x", _round(point.get("x"), 2))
            _put(values, f"bb_{name.lower()}_y", _round(point.get("y"), 2))

    nominal = _round(result.get("nominal_side_mm"), 2)
    _put(values, "side_tolerance", _round(result.get("side_tolerance_mm"), 2))
    lengths = result.get("outer_distances_mm") if isinstance(result.get("outer_distances_mm"), dict) else {}
    differences = result.get("side_differences_mm") if isinstance(result.get("side_differences_mm"), dict) else {}
    statuses = result.get("side_passed") if isinstance(result.get("side_passed"), dict) else {}
    for key in _JAWCAL_SIDES:
        stem = _jawcal_stem("side", key)
        measured = _round(lengths.get(key), 2)
        if measured is None:
            continue
        values[stem] = measured
        _put(values, f"{stem}_expected", nominal)
        _put(values, f"{stem}_difference", _round(differences.get(key), 2))
        _put(values, f"{stem}_passed", _pass_text(statuses.get(key)))

    diagonal_nominal = _round(result.get("nominal_diagonal_mm"), 2)
    diagonals = result.get("diagonals_mm") if isinstance(result.get("diagonals_mm"), dict) else {}
    diagonal_differences = (
        result.get("diagonal_differences_mm") if isinstance(result.get("diagonal_differences_mm"), dict) else {}
    )
    for key in _JAWCAL_DIAGONALS:
        stem = _jawcal_stem("diagonal", key)
        measured = _round(diagonals.get(key), 2)
        if measured is None:
            continue
        values[stem] = measured
        _put(values, f"{stem}_expected", diagonal_nominal)
        _put(values, f"{stem}_difference", _round(diagonal_differences.get(key), 2))

    hub = result.get("image_center_mm") if isinstance(result.get("image_center_mm"), dict) else {}
    _put(values, "image_center_x", _round(hub.get("x"), 2))
    _put(values, "image_center_y", _round(hub.get("y"), 2))
    offset = result.get("center_offset_mm") if isinstance(result.get("center_offset_mm"), dict) else {}
    _put(values, "center_offset_x", _round(offset.get("x"), 2))
    _put(values, "center_offset_y", _round(offset.get("y"), 2))
    _put(values, "center_offset", _round(offset.get("magnitude"), 2))
    _put(values, "center_offset_tolerance", _round(result.get("center_tolerance_mm"), 2))
    _put(values, "center_offset_passed", _pass_text(result.get("center_offset_passed")))
    return values


def jawcal_10x10_values(result: dict) -> dict:
    """Field congruence results, rounded, named like the CatPhan rows."""
    values: dict = {}
    _put(values, "overall_passed", _pass_text(result.get("passed")))
    _put(values, "spd_mm", _round(result.get("spd_mm"), 1))
    _put(values, "sid_mm", _round(result.get("sid_mm"), 1))
    _put(values, "registration_roi", str(result.get("registration_roi") or "").strip())
    registration = result.get("registration") if isinstance(result.get("registration"), dict) else {}
    _put(values, "registration_angle_deg", _round(registration.get("angle_deg"), 3))
    _put(values, "registration_shift_x_mm", _round(registration.get("shift_x_mm"), 2))
    _put(values, "registration_shift_y_mm", _round(registration.get("shift_y_mm"), 2))
    level = _round(result.get("edge_level"), 3)
    if level is not None:
        values["edge_level_percent"] = _round(level * 100, 1)

    centers = result.get("centers_mm") if isinstance(result.get("centers_mm"), dict) else {}
    ctr = centers.get("CTR") if isinstance(centers.get("CTR"), dict) else {}
    _put(values, "bb_ctr_x", _round(ctr.get("x"), 2))
    _put(values, "bb_ctr_y", _round(ctr.get("y"), 2))

    nominal = _round(result.get("jaw_nominal_mm"), 2)
    _put(values, "jaw_tolerance", _round(result.get("jaw_tolerance_mm"), 2))
    distances = result.get("jaw_distances_mm") if isinstance(result.get("jaw_distances_mm"), dict) else {}
    differences = result.get("jaw_differences_mm") if isinstance(result.get("jaw_differences_mm"), dict) else {}
    statuses = result.get("jaw_passed") if isinstance(result.get("jaw_passed"), dict) else {}
    for jaw in _JAWS:
        measured = _round(distances.get(jaw), 2)
        if measured is None:
            continue
        stem = f"jaw_{jaw.lower()}"
        values[stem] = measured
        _put(values, f"{stem}_expected", nominal)
        _put(values, f"{stem}_difference", _round(differences.get(jaw), 2))
        _put(values, f"{stem}_passed", _pass_text(statuses.get(jaw)))

    size = result.get("field_size_mm") if isinstance(result.get("field_size_mm"), dict) else {}
    field_nominal = _round(result.get("field_size_nominal_mm"), 2)
    for axis in ("x", "y"):
        measured = _round(size.get(axis), 2)
        if measured is None:
            continue
        values[f"field_size_{axis}"] = measured
        _put(values, f"field_size_{axis}_expected", field_nominal)
        if field_nominal is not None:
            values[f"field_size_{axis}_difference"] = round(measured - field_nominal, 2)
    shift = result.get("field_center_from_ctr_mm") if isinstance(result.get("field_center_from_ctr_mm"), dict) else {}
    _put(values, "field_center_from_ctr_x", _round(shift.get("x"), 2))
    _put(values, "field_center_from_ctr_y", _round(shift.get("y"), 2))

    hub = result.get("image_center_mm") if isinstance(result.get("image_center_mm"), dict) else {}
    _put(values, "image_center_x", _round(hub.get("x"), 2))
    _put(values, "image_center_y", _round(hub.get("y"), 2))
    offset = result.get("center_offset_mm") if isinstance(result.get("center_offset_mm"), dict) else {}
    _put(values, "center_offset_x", _round(offset.get("x"), 2))
    _put(values, "center_offset_y", _round(offset.get("y"), 2))
    _put(values, "center_offset", _round(offset.get("magnitude"), 2))
    _put(values, "center_offset_tolerance", _round(result.get("center_tolerance_mm"), 2))
    _put(values, "center_offset_passed", _pass_text(result.get("center_offset_passed")))
    return values


def _is_custom_jawcal(case: ImageCase, result: dict | None) -> bool:
    """Jaw calibration analyses are not Pylinac algorithms."""
    names = (
        str(case.phantom or "").strip().lower(),
        str((result or {}).get("analysis_type") or "").strip().lower(),
    )
    return any(name.startswith("jawcalbb") for name in names)


def submission_values(case: ImageCase, result: dict) -> dict:
    values = {
        "performed_at": _performed_at(case),
        "performed_by": case.performed_by or "",
        "site": case.site or "",
        "device": case.device_name or case.device or "",
        "phantom": case.phantom or "",
    }
    if not _is_custom_jawcal(case, result):
        values["pylinac_version"] = pylinac_version()
    if _is_catphan(result):
        extra = catphan_values(result)
    elif _is_planar(result):
        extra = planar_values(result)
        for row in phantom_pass_fail(result, _pass_fail_config(case, result)):
            extra[f"{row['field']}_minimum"] = row["minimum"]
            extra[f"{row['field']}_passed"] = "PASS" if row["passed"] else "FAIL"
    elif _is_fc2(result):
        extra = fc2_values(result)
    elif _is_jawcal(result):
        extra = jawcal_values(result)
    elif _is_jawcal_10x10(result):
        extra = jawcal_10x10_values(result)
    else:
        extra = dict(flatten_result(result))
    for key, item in extra.items():
        if key not in values and key not in _HEADER:
            values[key] = item
    for key, item in _case_technique(case).items():
        if key not in values and key not in _HEADER:
            values[key] = item
    return {key: item for key, item in values.items() if item is not None and item != ""}


def _pass_fail_config(case: ImageCase, result: dict) -> dict:
    """Current Las Vegas or Leeds config. The result copy is used when the file is missing."""
    kind = str(result.get("analysis_type") or "").strip().lower()
    if kind != "las vegas" and not kind.startswith("leeds"):
        return {}
    config = load_phantom_config(case)
    if isinstance(config.get("pass_fail"), dict):
        return config
    stored = result.get("config")
    return stored if isinstance(stored, dict) else {}


def _case_technique(case: ImageCase) -> dict:
    files = [str(item) for item in (case.files or [])]
    if not files and case.folder is not None:
        files = dicom_files_in_case(Path(case.folder))
    path = first_dicom_file(files)
    if path is None:
        return {}
    slices = len(files) if int(case.dim) == 3 and files else None
    try:
        return technique_values(path, case.dim, slices)
    except Exception:
        return {}


def overall_result(values: dict) -> str:
    flags = [
        flag
        for key, item in values.items()
        if (key == "passed" or key.endswith("_passed")) and (flag := _is_pass_flag(item)) is not None
    ]
    if not flags:
        return ""
    return "PASS" if all(flags) else "FAIL"


def _esc(text) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _control(field_id: str, label: str, kind: str) -> str:
    step = ' step="any"' if kind == "number" else ""
    return (
        f'<div class="col-md-3 mb-3"><label for="{field_id}" class="form-label">{_esc(label)}</label>'
        f'<input id="{field_id}" name="{field_id}" type="{kind}" class="form-control"{step}></div>'
    )


def _card(heading: str, body: str, *, primary: bool = False) -> str:
    color = "bg-primary" if primary else "bg-secondary"
    return (
        '<div class="card mb-3">'
        f'<div class="card-header {color} text-white"><h5 class="mb-0">{_esc(heading)}</h5></div>'
        f'<div class="card-body">{body}</div></div>'
    )


def _present(values: dict, field_id: str) -> bool:
    return field_id in values


def _input(
    field_id: str,
    kind: str,
    *,
    readonly: bool = False,
    pass_fail: bool = False,
    wide: bool = False,
    grow: bool = False,
) -> str:
    step = ' step="any"' if kind == "number" else ""
    classes = "form-control"
    style = ""
    if kind == "text" and readonly and not grow:
        classes += " fw-bold text-center"
        width = "9.5rem" if wide else "6.5rem"
        style = f' style="max-width: {width}; flex: 0 0 {width};"'
    extra = " readonly" if readonly else ""
    if pass_fail:
        extra += ' data-pass-fail="1" data-script="colorImageQaPassFail(self)"'
    return f'<input id="{field_id}" name="{field_id}" type="{kind}" class="{classes}"{step}{style}{extra}>'


def _measure_row(label: str, stem: str, values: dict) -> str:
    """One result row: value, expected, difference, and pass/fail."""
    if stem not in values:
        return ""
    parts = [
        '<div class="mb-3"><div class="input-group mb-1">',
        f'<span class="input-group-text">{_esc(label)}</span>',
        _input(stem, "number"),
    ]
    if f"{stem}_expected" in values:
        parts.append('<span class="input-group-text">Expected</span>')
        parts.append(_input(f"{stem}_expected", "number"))
    if f"{stem}_difference" in values:
        parts.append('<span class="input-group-text">Difference</span>')
        parts.append(_input(f"{stem}_difference", "number", readonly=True))
    if f"{stem}_passed" in values:
        parts.append(_input(f"{stem}_passed", "text", readonly=True, pass_fail=True))
    if f"{stem}_visible" in values:
        parts.append(_input(f"{stem}_visible", "text", readonly=True, pass_fail=True, wide=True))
    parts.append("</div></div>")
    return "".join(parts)


def _limit_row(label: str, field_id: str, values: dict) -> str:
    """A measurement with its minimum and pass/fail, when a minimum was submitted."""
    if field_id not in values:
        return ""
    if f"{field_id}_passed" not in values:
        return _value_row(label, field_id)
    parts = [
        '<div class="mb-3"><div class="input-group mb-1">',
        f'<span class="input-group-text">{_esc(label)}</span>',
        _input(field_id, "number"),
    ]
    minimum = f"{field_id}_minimum"
    if minimum in values:
        parts.append('<span class="input-group-text">Minimum</span>')
        parts.append(_input(minimum, "number"))
    parts.append(_input(f"{field_id}_passed", "text", readonly=True, pass_fail=True))
    parts.append("</div></div>")
    return "".join(parts)


def _value_row(label: str, field_id: str, kind: str = "number", *, grow: bool = False) -> str:
    return (
        '<div class="mb-3"><div class="input-group mb-1">'
        f'<span class="input-group-text">{_esc(label)}</span>'
        f"{_input(field_id, kind, readonly=kind == 'text', pass_fail=kind == 'text' and (field_id.endswith('_passed') or field_id.endswith('_seen')), grow=grow)}"
        "</div></div>"
    )


def _technique_section(values: dict) -> str:
    body = "".join(
        _value_row(label, field_id, kind, grow=kind == "text")
        for field_id, label, kind in TECHNIQUE_FIELDS
        if field_id in values
    )
    return _card("Imaging technique", body) if body else ""


def _note(text: str) -> str:
    return f'<div class="form-text">{_esc(text)}</div>' if text else ""


def _pass_fail_style() -> str:
    """Color PASS dark green and FAIL red, including disabled submission fields."""
    return """<style>
input.iq-pass, input.iq-pass:disabled { color: #15803d !important; -webkit-text-fill-color: #15803d !important; opacity: 1; font-weight: 700; }
input.iq-fail, input.iq-fail:disabled { color: #dc2626 !important; -webkit-text-fill-color: #dc2626 !important; opacity: 1; font-weight: 700; }
</style>
<script>
function colorImageQaPassFail(el) {
  var nodes = el ? [el] : Array.prototype.slice.call(document.querySelectorAll("input[data-pass-fail]"));
  nodes.forEach(function (node) {
    var v = String(node.value || "").trim().toUpperCase();
    node.classList.remove("iq-pass", "iq-fail");
    if (v === "PASS" || v === "VISIBLE") node.classList.add("iq-pass");
    else if (v === "FAIL" || v === "NOT VISIBLE") node.classList.add("iq-fail");
  });
}
colorImageQaPassFail();
setTimeout(colorImageQaPassFail, 0);
setTimeout(colorImageQaPassFail, 150);
</script>"""


_IMAGE_FILES = (
    ("image_analyzed", "Analyzed image", "analyzed_image.png"),
    ("image_hu", "HU linearity", "analyzed_subimage.hu.png"),
    ("image_un", "Uniformity", "analyzed_subimage.un.png"),
    ("image_sp", "Spatial resolution", "analyzed_subimage.sp.png"),
    ("image_lc", "Low contrast", "analyzed_subimage.lc.png"),
    ("image_mtf", "MTF", "analyzed_subimage.mtf.png"),
    ("image_lin", "Linearity", "analyzed_subimage.lin.png"),
    ("image_prof", "Profiles", "analyzed_subimage.prof.png"),
    ("image_side", "Side view", "analyzed_subimage.side.png"),
)


def analysis_images(folder: Path) -> list[tuple[str, str, Path]]:
    """PNG files written by analysis, in display order."""
    found = []
    for field, label, name in _IMAGE_FILES:
        path = Path(folder) / name
        if path.is_file():
            found.append((field, label, path))
    return found


REPORT_PDF_NAME = "reports.pdf"


def _png_data_url(path: Path) -> str:
    encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _pdf_file_value(path: Path) -> str:
    encoded = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    return json.dumps(
        {"url": f"data:application/pdf;base64,{encoded}", "originalName": REPORT_PDF_NAME},
        separators=(",", ":"),
    )


def _image_field(field: str, label: str) -> str:
    preview = f"{field}_img"
    return (
        '<div class="mb-3">'
        f'<label for="{field}" class="form-label">{_esc(label)}</label>'
        f'<input type="file" id="{field}" name="{field}" accept="image/*" '
        f'data-file-type="image" data-file-target-element-id="{preview}">'
        "<br>"
        f'<img id="{preview}" alt="{_esc(label)}" style="display:block; max-width:100%; height:auto;">'
        "</div>"
    )


def _report_section(values: dict) -> str:
    if "result_pdf" not in values:
        return ""
    return _card(
        "Report",
        '<div class="mb-3">'
        '<label for="result_pdf" class="form-label">Results PDF</label>'
        '<input type="file" id="result_pdf" name="result_pdf" class="form-control" accept="application/pdf" '
        'data-file-type="pdf" data-download-link="result_pdf_download">'
        '<div class="mt-1"><a id="result_pdf_download" download="reports.pdf" style="display:none"></a></div>'
        "</div>",
    )


def _image_section(values: dict) -> str:
    blocks = [
        _image_field(field, label)
        for field, label, _name in _IMAGE_FILES
        if field in values
    ]
    if not blocks:
        return ""
    return _card("Images", "".join(blocks))


def _close_form(parts: list[str]) -> str:
    parts.append(_pass_fail_style())
    parts.append("</div></body>")
    return "\n".join(parts)


def _labeled(field_id: str, label: str, kind: str, col: str) -> str:
    step = ' step="any"' if kind == "number" else ""
    required = " required" if field_id in ("performed_at", "performed_by") else ""
    return (
        f'<div class="{col}">'
        f'<label for="{field_id}" class="form-label">{_esc(label)}</label>'
        f'<input id="{field_id}" name="{field_id}" type="{kind}" class="form-control"{step}{required}>'
        "</div>"
    )


def catphan_form_html(title: str, values: dict, result: dict) -> str:
    """CatPhan layout matching the CTQA review form: cards and value / expected / difference rows."""
    parts = ["<body>", '<div class="container-fluid">', f'<h2 class="mb-4">{_esc(title)}</h2>']
    case_fields = [
        ("performed_at", "Performed At", "datetime-local", "col-md-6"),
        ("performed_by", "Performed By", "text", "col-md-6"),
        ("site", "Site", "text", "col-md-4"),
        ("device", "Device", "text", "col-md-4"),
        ("phantom", "Phantom", "text", "col-md-4"),
        ("pylinac_version", "Pylinac version", "text", "col-md-4"),
        ("catphan_model", "CatPhan model", "text", "col-md-4"),
        ("catphan_roll_deg", "Roll (deg)", "number", "col-md-4"),
    ]
    case = "".join(
        _labeled(field_id, label, kind, col)
        for field_id, label, kind, col in case_fields
        if _present(values, field_id)
    )
    if case:
        parts.append(_card("Case Information", f'<div class="row g-3">{case}</div>', primary=True))
    technique = _technique_section(values)
    if technique:
        parts.append(technique)

    ctp404 = result.get("ctp404") if isinstance(result.get("ctp404"), dict) else {}
    hu_body = ""
    if _present(values, "hu_tolerance"):
        hu_body += _value_row("HU tolerance", "hu_tolerance")
    hu_body += "".join(
        _measure_row(name, _field_name(f"hu_{name}"), values)
        for name, _roi in _ordered(ctp404.get("hu_rois") or {}, _HU_ORDER)
    )
    if hu_body:
        parts.append(_card("HU Consistency", hu_body))

    geo_body = ""
    if _present(values, "scaling_tolerance"):
        geo_body += _value_row("Scaling tolerance (mm)", "scaling_tolerance")
    index = 1
    while f"geo_{index}" in values:
        label = _LINE_LABELS[index - 1] if index <= len(_LINE_LABELS) else f"Line {index}"
        geo_body += _measure_row(label, f"geo_{index}", values)
        index += 1
    geo_body += _measure_row("Average", "geo_average", values)
    if geo_body:
        parts.append(_card("Geometric Accuracy", geo_body))

    slice_body = _measure_row("Slice thickness (mm)", "slice_thickness", values)
    if _present(values, "low_contrast_visibility"):
        slice_body += _value_row("Low contrast visibility", "low_contrast_visibility")
    if slice_body:
        parts.append(_card("Slice thickness", slice_body))

    ctp486 = result.get("ctp486") if isinstance(result.get("ctp486"), dict) else {}
    uni_body = "".join(
        _measure_row(name, _field_name(f"uniformity_{name}"), values)
        for name, _roi in _ordered((ctp486 or {}).get("rois") or {}, _UNIFORMITY_ORDER)
    )
    if uni_body:
        parts.append(_card("Uniformity (HU)", uni_body))
    summary = "".join(
        _value_row(label, field_id, kind)
        for label, field_id, kind in (
            ("Uniformity index", "uniformity_index", "number"),
            ("Integral uniformity", "integral_non_uniformity", "number"),
            ("Uniformity", "uniformity_passed", "text"),
            ("Noise power, average", "nps_avg_power", "number"),
            ("Noise power, peak frequency", "nps_max_freq", "number"),
        )
        if _present(values, field_id)
    )
    if summary:
        parts.append(_card("Uniformity (Integral)", summary))

    ctp528 = result.get("ctp528") if isinstance(result.get("ctp528"), dict) else {}
    mtf = ctp528.get("mtf_lp_mm") if isinstance(ctp528.get("mtf_lp_mm"), dict) else {}
    mtf_keys = []
    for key in mtf:
        try:
            mtf_keys.append((float(key), str(key)))
        except (TypeError, ValueError):
            mtf_keys.append((0.0, str(key)))
    mtf_body = ""
    for _number, key in sorted(mtf_keys):
        field_id = f"mtf_{_field_name(key)}_lp_mm"
        if field_id in values:
            mtf_body += _value_row(f"MTF {key}%", field_id)
    if mtf_body:
        parts.append(_card("Spatial Resolution (MTF)", mtf_body))

    ctp515 = result.get("ctp515") if isinstance(result.get("ctp515"), dict) else {}
    lc_results = ctp515.get("roi_results") if isinstance(ctp515.get("roi_results"), dict) else {}

    def _size_key(name: str):
        try:
            return -float(name)
        except (TypeError, ValueError):
            return 0.0

    lc_body = ""
    if _present(values, "low_contrast_rois_seen"):
        lc_body += _value_row("ROIs seen", "low_contrast_rois_seen")
    if _present(values, "cnr_threshold"):
        lc_body += _value_row("CNR threshold", "cnr_threshold")
    for name in sorted(lc_results, key=_size_key):
        stem = _field_name(f"lc_{name}")
        if stem in values:
            lc_body += _measure_row(f"{name} mm", stem, values)
    if lc_body:
        parts.append(_card("Low Contrast", lc_body))
    report = _report_section(values)
    if report:
        parts.append(report)
    images = _image_section(values)
    if images:
        parts.append(images)

    return _close_form(parts)


def _planar_roi_row(index: int, values: dict) -> str:
    stem = f"lc_{index}"
    if stem not in values:
        return ""
    parts = [
        '<div class="mb-3"><div class="input-group mb-1">',
        f'<span class="input-group-text">ROI {index}</span>',
        '<span class="input-group-text">Visibility</span>',
        _input(stem, "number"),
    ]
    for caption, suffix in (("Threshold", "threshold"), ("Contrast", "contrast"), ("CNR", "cnr")):
        field_id = f"{stem}_{suffix}"
        if field_id in values:
            parts.append(f'<span class="input-group-text">{caption}</span>')
            parts.append(_input(field_id, "number"))
    if f"{stem}_seen" in values:
        parts.append(_input(f"{stem}_seen", "text", readonly=True, pass_fail=True, wide=True))
    parts.append("</div></div>")
    return "".join(parts)


def planar_form_html(title: str, values: dict, result: dict) -> str:
    """Planar layout: summary, one row per low-contrast ROI, and MTF when present."""
    parts = ["<body>", '<div class="container-fluid">', f'<h2 class="mb-4">{_esc(title)}</h2>']
    case_fields = [
        ("performed_at", "Performed At", "datetime-local", "col-md-6"),
        ("performed_by", "Performed By", "text", "col-md-6"),
        ("site", "Site", "text", "col-md-4"),
        ("device", "Device", "text", "col-md-4"),
        ("phantom", "Phantom", "text", "col-md-4"),
        ("pylinac_version", "Pylinac version", "text", "col-md-4"),
    ]
    case = "".join(
        _labeled(field_id, label, kind, col)
        for field_id, label, kind, col in case_fields
        if _present(values, field_id)
    )
    if case:
        parts.append(_card("Case Information", f'<div class="row g-3">{case}</div>', primary=True))
    technique = _technique_section(values)
    if technique:
        parts.append(technique)

    roi_total = sum(1 for item in (result.get("low_contrast_rois") or []) if isinstance(item, dict))
    seen_label = f"Low-contrast ROIs seen (of {roi_total})" if roi_total else "Low-contrast ROIs seen"
    summary = "".join(
        _limit_row(label, field_id, values)
        for label, field_id in (
            ("Median contrast", "median_contrast"),
            ("Median CNR", "median_cnr"),
            (seen_label, "rois_seen"),
            ("Area (mm^2)", "phantom_area_mm2"),
            ("Integral uniformity (%)", "percent_integral_uniformity"),
        )
        if _present(values, field_id)
    )
    if summary:
        parts.append(_card("Summary", summary))

    roi_body = ""
    index = 1
    while f"lc_{index}" in values:
        roi_body += _planar_roi_row(index, values)
        index += 1
    if roi_body:
        roi_body += _note("Visible when the visibility is at least the threshold.")
        parts.append(_card("Low Contrast", roi_body))

    mtf_body = ""
    for key, _item in _mtf_pairs(result.get("mtf_lp_mm")):
        field_id = f"mtf_{_field_name(key)}_lp_mm"
        if field_id not in values:
            continue
        if str(key) == "50" and f"{field_id}_passed" in values:
            mtf_body += _limit_row("Relative MTF 50% (lp/mm)", field_id, values)
        else:
            mtf_body += _value_row(f"MTF {key}%", field_id)
    if mtf_body:
        parts.append(_card("Spatial Resolution (MTF)", mtf_body))
    report = _report_section(values)
    if report:
        parts.append(report)
    images = _image_section(values)
    if images:
        parts.append(images)

    return _close_form(parts)


def fc2_form_html(title: str, values: dict, result: dict) -> str:
    """FC-2 layout: field size, offset from the EPID, and offset from the BB center."""
    parts = ["<body>", '<div class="container-fluid">', f'<h2 class="mb-4">{_esc(title)}</h2>']
    case_fields = [
        ("performed_at", "Performed At", "datetime-local", "col-md-6"),
        ("performed_by", "Performed By", "text", "col-md-6"),
        ("site", "Site", "text", "col-md-4"),
        ("device", "Device", "text", "col-md-4"),
        ("phantom", "Phantom", "text", "col-md-4"),
        ("pylinac_version", "Pylinac version", "text", "col-md-4"),
    ]
    case = "".join(
        _labeled(field_id, label, kind, col)
        for field_id, label, kind, col in case_fields
        if _present(values, field_id)
    )
    if case:
        parts.append(_card("Case Information", f'<div class="row g-3">{case}</div>', primary=True))
    technique = _technique_section(values)
    if technique:
        parts.append(technique)

    size = "".join(
        _value_row(label, field_id)
        for label, field_id in (
            ("Crossplane (mm)", "field_size_x_mm"),
            ("Inplane (mm)", "field_size_y_mm"),
        )
        if _present(values, field_id)
    )
    if _present(values, "bb_detection_method"):
        size += _value_row("BB detection", "bb_detection_method", "text")
    if size:
        parts.append(_card("Field size", size))

    epid = "".join(
        _value_row(label, field_id)
        for label, field_id in (
            ("Crossplane (mm)", "field_epid_offset_x_mm"),
            ("Inplane (mm)", "field_epid_offset_y_mm"),
        )
        if _present(values, field_id)
    )
    if epid:
        parts.append(_card("Field center from EPID", epid))

    bb = "".join(
        _value_row(label, field_id)
        for label, field_id in (
            ("Crossplane (mm)", "field_bb_offset_x_mm"),
            ("Inplane (mm)", "field_bb_offset_y_mm"),
        )
        if _present(values, field_id)
    )
    if bb:
        parts.append(_card("Field center from BB", bb))

    report = _report_section(values)
    if report:
        parts.append(report)
    images = _image_section(values)
    if images:
        parts.append(images)
    return _close_form(parts)


def _xy_row(label: str, stem: str, values: dict) -> str:
    """One point: X and Y on one input row."""
    if f"{stem}_x" not in values:
        return ""
    parts = [
        '<div class="mb-3"><div class="input-group mb-1">',
        f'<span class="input-group-text">{_esc(label)}</span>',
        '<span class="input-group-text">X</span>',
        _input(f"{stem}_x", "number"),
    ]
    if f"{stem}_y" in values:
        parts.append('<span class="input-group-text">Y</span>')
        parts.append(_input(f"{stem}_y", "number"))
    parts.append("</div></div>")
    return "".join(parts)


def _tolerance_row(label: str, field_id: str, values: dict) -> str:
    """A measurement with its tolerance and pass/fail."""
    if field_id not in values:
        return ""
    parts = [
        '<div class="mb-3"><div class="input-group mb-1">',
        f'<span class="input-group-text">{_esc(label)}</span>',
        _input(field_id, "number"),
    ]
    if f"{field_id}_tolerance" in values:
        parts.append('<span class="input-group-text">Tolerance</span>')
        parts.append(_input(f"{field_id}_tolerance", "number"))
    if f"{field_id}_passed" in values:
        parts.append(_input(f"{field_id}_passed", "text", readonly=True, pass_fail=True))
    parts.append("</div></div>")
    return "".join(parts)


def jawcal_form_html(title: str, values: dict, result: dict) -> str:
    """Jaw calibration layout in the CatPhan / Las Vegas / Leeds style: cards of
    value / expected / difference / pass rows."""
    parts = ["<body>", '<div class="container-fluid">', f'<h2 class="mb-4">{_esc(title)}</h2>']
    case_fields = [
        ("performed_at", "Performed At", "datetime-local", "col-md-6"),
        ("performed_by", "Performed By", "text", "col-md-6"),
        ("site", "Site", "text", "col-md-4"),
        ("device", "Device", "text", "col-md-4"),
        ("phantom", "Phantom", "text", "col-md-4"),
    ]
    case = "".join(
        _labeled(field_id, label, kind, col)
        for field_id, label, kind, col in case_fields
        if _present(values, field_id)
    )
    if case:
        parts.append(_card("Case Information", f'<div class="row g-3">{case}</div>', primary=True))
    technique = _technique_section(values)
    if technique:
        parts.append(technique)

    if _present(values, "overall_passed"):
        parts.append(_card("Summary", _value_row("Overall", "overall_passed", "text")))

    setup = "".join(
        _value_row(label, field_id, kind, grow=kind == "text")
        for label, field_id, kind in (
            ("Source to phantom (mm)", "spd_mm", "number"),
            ("Source to imager (mm)", "sid_mm", "number"),
            ("Registration ROI", "registration_roi", "text"),
            ("Rotation (deg)", "registration_angle_deg", "number"),
            ("Shift X (mm)", "registration_shift_x_mm", "number"),
            ("Shift Y (mm)", "registration_shift_y_mm", "number"),
        )
        if _present(values, field_id)
    )
    if setup:
        parts.append(_card("Setup and Registration", setup))

    bbs = "".join(
        _xy_row(f"{name} ({_JAWCAL_BB_LABELS[name]})", f"bb_{name.lower()}", values)
        for name in _JAWCAL_BBS
    )
    if bbs:
        parts.append(_card("BB Centers (mm)", bbs))

    sides = ""
    if _present(values, "side_tolerance"):
        sides += _value_row("Tolerance (\u00b1 mm)", "side_tolerance")
    sides += "".join(_measure_row(key, _jawcal_stem("side", key), values) for key in _JAWCAL_SIDES)
    if sides:
        sides += _note("A side passes when |measured - expected| is within the tolerance.")
        parts.append(_card("Outer BB Square Sides (mm)", sides))

    diagonals = "".join(
        _measure_row(key, _jawcal_stem("diagonal", key), values) for key in _JAWCAL_DIAGONALS
    )
    if diagonals:
        diagonals += _note("For information only; diagonals are not part of pass/fail.")
        parts.append(_card("Diagonals (mm)", diagonals))

    offset = _xy_row("Image center", "image_center", values)
    offset += _xy_row("Offset (center BB - image center)", "center_offset", values)
    offset += _tolerance_row("Offset distance", "center_offset", values)
    if offset:
        offset += _note("Passes when the offset distance is at most the tolerance.")
        parts.append(_card("Center BB Offset (mm)", offset))

    report = _report_section(values)
    if report:
        parts.append(report)
    images = _image_section(values)
    if images:
        parts.append(images)
    return _close_form(parts)


def jawcal_10x10_form_html(title: str, values: dict, result: dict) -> str:
    """Light / radiation field congruence layout, same style as the other ImageQA forms."""
    parts = ["<body>", '<div class="container-fluid">', f'<h2 class="mb-4">{_esc(title)}</h2>']
    case_fields = [
        ("performed_at", "Performed At", "datetime-local", "col-md-6"),
        ("performed_by", "Performed By", "text", "col-md-6"),
        ("site", "Site", "text", "col-md-4"),
        ("device", "Device", "text", "col-md-4"),
        ("phantom", "Phantom", "text", "col-md-4"),
    ]
    case = "".join(
        _labeled(field_id, label, kind, col)
        for field_id, label, kind, col in case_fields
        if _present(values, field_id)
    )
    if case:
        parts.append(_card("Case Information", f'<div class="row g-3">{case}</div>', primary=True))
    technique = _technique_section(values)
    if technique:
        parts.append(technique)

    if _present(values, "overall_passed"):
        parts.append(_card("Summary", _value_row("Overall", "overall_passed", "text")))

    setup = "".join(
        _value_row(label, field_id, kind, grow=kind == "text")
        for label, field_id, kind in (
            ("Source to phantom (mm)", "spd_mm", "number"),
            ("Source to imager (mm)", "sid_mm", "number"),
            ("Field edge level (%)", "edge_level_percent", "number"),
            ("Registration ROI", "registration_roi", "text"),
            ("Rotation (deg)", "registration_angle_deg", "number"),
            ("Shift X (mm)", "registration_shift_x_mm", "number"),
            ("Shift Y (mm)", "registration_shift_y_mm", "number"),
        )
        if _present(values, field_id)
    )
    if setup:
        parts.append(_card("Setup and Registration", setup))

    jaws = ""
    if _present(values, "jaw_tolerance"):
        jaws += _value_row("Tolerance (\u00b1 mm)", "jaw_tolerance")
    from .phantoms.jawcalbbmv10x10 import jaw_label

    jaws += "".join(_measure_row(jaw_label(jaw), f"jaw_{jaw.lower()}", values) for jaw in _JAWS)
    if jaws:
        jaws += _note(
            "Distance from the center BB (CTR, on the light-field crosshair) to the radiation "
            "field edge. A jaw passes when |measured - expected| is within the tolerance."
        )
        parts.append(_card("Radiation Field Edges from CTR (mm)", jaws))

    field = "".join(
        _measure_row(label, field_id, values)
        for label, field_id in (("X", "field_size_x"), ("Y", "field_size_y"))
    )
    field += _xy_row("Field center from CTR", "field_center_from_ctr", values)
    if field:
        field += _note("For information only; not part of pass/fail.")
        parts.append(_card("Radiation Field Size (mm)", field))

    offset = _xy_row("Center BB (CTR)", "bb_ctr", values)
    offset += _xy_row("Image center", "image_center", values)
    offset += _xy_row("Offset (center BB - image center)", "center_offset", values)
    offset += _tolerance_row("Offset distance", "center_offset", values)
    if offset:
        offset += _note("Passes when the offset distance is at most the tolerance.")
        parts.append(_card("Center BB Offset (mm)", offset))

    report = _report_section(values)
    if report:
        parts.append(report)
    images = _image_section(values)
    if images:
        parts.append(images)
    return _close_form(parts)


def form_html(title: str, values: dict, result: dict | None = None) -> str:
    if _is_catphan(result):
        return catphan_form_html(title, values, result)
    if _is_fc2(result):
        return fc2_form_html(title, values, result)
    if _is_jawcal(result):
        return jawcal_form_html(title, values, result)
    if _is_jawcal_10x10(result):
        return jawcal_10x10_form_html(title, values, result)
    if _is_planar(result):
        return planar_form_html(title, values, result)

    def control(field_id: str) -> str:
        value = values.get(field_id)
        if field_id == "performed_at":
            kind = "datetime-local"
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            kind = "number"
        else:
            kind = "text"
        label = field_id.replace("_", " ")
        return _control(field_id, label, kind)

    ordered = [key for key in _HEADER if key in values]
    ordered.extend(
        key
        for key in values
        if key not in _HEADER
        and key != "result_pdf"
        and not key.startswith("warnings")
        and not key.startswith("image_")
    )
    parts = ["<body>", '<div class="container-fluid">', f"<h2>{_esc(title)}</h2>"]
    parts.append(_card("Results", '<div class="row">' + "".join(control(key) for key in ordered) + "</div>"))
    report = _report_section(values)
    if report:
        parts.append(report)
    images = _image_section(values)
    if images:
        parts.append(images)
    parts.append("</div></body>")
    return "\n".join(parts)


def _request(url: str, method: str, payload: dict | None, timeout: float = 120):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    context = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(body) if body.strip() else {}
            return resp.status, parsed
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and method == "GET":
            return 404, {}
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"DocuForms returned HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach DocuForms: {exc.reason}") from exc


def ensure_form(root: str, identifier: str, title: str, values: dict, result: dict | None = None) -> bool:
    """Create the form, or replace its HTML when the layout changed. Return True if created."""
    status, existing = _request(f"{root}/api/forms/{identifier}", "GET", None)
    html = form_html(title, values, result)
    if status != 404 and isinstance(existing, dict) and existing.get("html") == html:
        return False
    parent = ""
    visible = True
    if status != 404 and isinstance(existing, dict):
        parent = existing.get("parentId") or ""
        visible = existing.get("visible", True)
    created, saved = _request(
        f"{root}/api/forms",
        "POST",
        {
            "id": identifier,
            "name": title,
            "html": html,
            "fields": [],
            "type": "form",
            "parentId": parent,
            "visible": visible,
            "modifiedBy": "PylinacImageQA",
        },
    )
    if created not in (200, 201):
        raise RuntimeError(f"DocuForms could not create {identifier}.")
    if isinstance(saved, dict) and saved.get("status") not in (None, "ok"):
        raise RuntimeError(f"DocuForms could not create {identifier}.")
    return status == 404


def upload_file(root: str, path: Path, original_name: str, timeout: float = 120) -> dict:
    raw = path.read_bytes()
    boundary = "----PylinacImageQA" + uuid.uuid4().hex
    ctype = mimetypes.guess_type(original_name)[0] or "application/octet-stream"
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{original_name}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{root}/api/upload",
        data=header + raw + footer,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    context = ssl._create_unverified_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as resp:
            parsed = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"DocuForms could not upload {original_name}: HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach DocuForms: {exc.reason}") from exc
    url = str((parsed or {}).get("url") or "")
    if not url:
        raise RuntimeError(f"DocuForms did not accept {original_name}.")
    return {"url": url, "originalName": original_name}


def _zip_dicoms(folder: Path, dest: Path) -> bool:
    files = sorted(path for path in folder.glob("input*.dcm") if path.is_file())
    if not files:
        return False
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, path.name)
    return True


def _saved_submission_id(folder: Path) -> str:
    path = folder / MARKER_NAME
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    return str(data.get("submission_id") or "")


def _delete_submission(root: str, form: str, submission_id: str) -> None:
    """Remove one submission. A missing id is already gone."""
    if not submission_id:
        return
    try:
        _request(f"{root}/api/forms/{form}/submissions/{submission_id}", "DELETE", None)
    except RuntimeError as exc:
        if "HTTP 404" not in str(exc):
            raise


def _submission_ids_at(root: str, form: str, performed_at: str) -> list[str]:
    """Submission ids on this form with the same performed time."""
    when = str(performed_at or "").strip()
    if not when:
        return []
    query = urllib.parse.urlencode({"lightweight": "true", "startDate": when, "endDate": when})
    status, listed = _request(f"{root}/api/forms/{form}/submissions?{query}", "GET", None)
    if status == 404 or not isinstance(listed, list):
        return []
    found = []
    for item in listed:
        if isinstance(item, dict) and item.get("id"):
            found.append(str(item["id"]))
    return found


def _replace_previous_submissions(root: str, form: str, folder: Path, performed_at: str, keep: str) -> list[str]:
    """Delete this case's earlier submissions, including the one recorded in the case folder."""
    removed = []
    seen = [_saved_submission_id(folder), *_submission_ids_at(root, form, performed_at)]
    for submission_id in dict.fromkeys(seen):
        if submission_id and submission_id != keep:
            _delete_submission(root, form, submission_id)
            removed.append(submission_id)
    return removed


def submit_case(case: ImageCase, settings: dict) -> dict:
    """Create the form if needed, then post this case's results.

    A submission already stored for this case is deleted after the new one is saved.
    """
    if case.folder is None:
        raise RuntimeError("This case has not been analyzed.")
    folder = Path(case.folder)
    result_path = folder / "result.json"
    if not result_path.is_file():
        raise RuntimeError("Run Analysis before pushing to DocuForms.")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise RuntimeError("result.json is not a result object.")
    identifier = form_id(case.site, case.device, case.phantom)
    title = form_title(case)
    values = submission_values(case, result)
    root = api_root(str(settings.get("DocuFormsUrl") or DEFAULT_DOCUFORMS_URL))
    images = analysis_images(folder)
    image_data: dict[str, str] = {}
    for field, _label, path in images:
        image_data[field] = _png_data_url(path)
        values[field] = image_data[field]
        values[f"{field}_img"] = image_data[field]
    pdf = folder / "result.pdf"
    pdf_upload = None
    if pdf.is_file():
        pdf_upload = upload_file(root, pdf, REPORT_PDF_NAME)
        values["result_pdf"] = _pdf_file_value(pdf)
    created = ensure_form(root, identifier, title, values, result)
    attachments: list[dict] = []
    if pdf_upload:
        attachments.append(pdf_upload)
    zip_path = folder / ".docuforms2_input.zip"
    try:
        if _zip_dicoms(folder, zip_path):
            attachments.append(upload_file(root, zip_path, "input_dcm.zip"))
    finally:
        if zip_path.is_file():
            zip_path.unlink()
    metadata = {key: {"result": ""} for key in values if not key.startswith("image_")}
    if "performed_at" in metadata:
        metadata["performed_at"]["type"] = "datetime-local"
    for field, data_url in image_data.items():
        metadata[field] = {
            "type": "file",
            "fileType": "image",
            "fileData": data_url,
            "fileTargetElementId": f"{field}_img",
        }
    posted, saved = _request(
        f"{root}/api/forms/{identifier}/submit",
        "POST",
        {
            "values": values,
            "metadata": metadata,
            "result": overall_result(values),
            "comments": "",
            "submissionHtml": "",
            "attachments": attachments or None,
        },
    )
    if posted not in (200, 201) or not isinstance(saved, dict):
        raise RuntimeError(f"DocuForms could not save the case on {identifier}.")
    submission_id = str(saved.get("_id") or saved.get("id") or "")
    replaced = _replace_previous_submissions(
        root,
        identifier,
        folder,
        str(values.get("performed_at") or ""),
        submission_id,
    )
    marker = {
        "form_id": identifier,
        "submission_id": submission_id,
        "pylinac_version": values.get("pylinac_version") or "",
        "created_form": created,
    }
    (folder / MARKER_NAME).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
    return {"form_id": identifier, "id": submission_id, "created": created, "replaced": replaced}
