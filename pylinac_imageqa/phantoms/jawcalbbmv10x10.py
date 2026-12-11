"""Light field / radiation field congruence: jaw calibration BB phantom, 10x10 field.

The phantom's center BB (CTR) is set up on the light-field crosshair. Each
new MV image is registered to the baseline case named by baseline_case_file
(in the config's .data folder) with the same rigid registration as
JawCalBBMVOpen, using the baseline's REG segmentation as the similarity ROI.
The registration carries the baseline CTR point onto the new image.

The radiation field edges are the 50 % (half-max) crossings of band-averaged
profiles through CTR, along X and along Y. The jaw distances are the
distances from CTR to each edge, compared with half the nominal field size.
The center BB offset from the image center is reported like JawCalBBMVOpen.

Which image side belongs to which jaw is set by ``jaw_sides`` in the config.
``-x`` / ``+x`` are smaller / larger X (columns); ``-y`` / ``+y`` are smaller
/ larger Y (rows, row 0 first) in the same millimeter coordinates as the BB
positions in the report. Row 0 is the gantry (head, for a head-first supine
patient) side, so Y2 is ``-y`` and Y1 is ``+y``. Result images are drawn with
row 0 on top, the usual clinical orientation (head up, feet down).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .jawcalbbmvopen import (
    DEFAULT_CENTER_TOLERANCE_MM,
    DEFAULT_SID_MM,
    DEFAULT_SPD_MM,
    _load_reference,
    _number,
    _register,
    _spacing,
    _transfer_points,
    image_center,
    load_dicom_image,
    workspace_filename,
)

ANALYSIS_TYPE = "JawCalBBMV10x10"
PHANTOM_ID = "JawCalBBMV10x10"
JAWS = ("X1", "X2", "Y1", "Y2")
REQUIRED_POINTS = ("CTR",)

DEFAULT_FIELD_SIZE_MM = 100.0
DEFAULT_JAW_TOLERANCE_MM = 2.0
DEFAULT_JAW_SIDES = {"X1": "-x", "X2": "+x", "Y1": "+y", "Y2": "-y"}
# Shown wherever a jaw is named for people (images, reports, forms), so the
# orientation is clear. Config keys and result fields keep the bare names.
JAW_LABELS = {"X1": "X1", "X2": "X2", "Y1": "Y1", "Y2": "Y2 (Gantry)"}


def jaw_label(jaw: str) -> str:
    return JAW_LABELS.get(jaw, jaw)
DEFAULT_EDGE_LEVEL = 0.5

# Profiles average the lines within this half-width (mm) of the line through CTR.
PROFILE_HALF_WIDTH_MM = 2.5
# Registration compares images after removing their smooth background
# (Gaussian sigma, mm). Without it the in-field dose gradient and the nearby
# field edges pull the match tens of millimeters off.
REGISTRATION_HIGHPASS_MM = 3.0
# The field plateau is the median signal within this fraction of the nominal
# half field around CTR.
PLATEAU_FRACTION = 0.5

_COLORS = {"X1": "#ff2a2a", "X2": "#3ddc3d", "Y1": "#3d7dff", "Y2": "#e0b000", "CTR": "#c000ff"}
_LABELER_COLORS = {
    "X1": [255, 0, 0],
    "X2": [0, 255, 0],
    "Y1": [0, 0, 255],
    "Y2": [255, 255, 0],
    "CTR": [170, 0, 255],
    "FIELD": [0, 255, 255],
}


def default_config() -> dict:
    """Config for a new JawCalBBMV10x10 file."""
    return {
        "analysis_params": {
            "spd_mm": DEFAULT_SPD_MM,
            "sid_mm": DEFAULT_SID_MM,
            "field_size_mm": DEFAULT_FIELD_SIZE_MM,
            "jaw_tolerance_mm": DEFAULT_JAW_TOLERANCE_MM,
            "center_tolerance_mm": DEFAULT_CENTER_TOLERANCE_MM,
            "edge_level": DEFAULT_EDGE_LEVEL,
            "jaw_sides": dict(DEFAULT_JAW_SIDES),
            "baseline_case_file": "baseline_case.json",
        },
        "publish_pdf_params": {
            "filename": "result.pdf",
            "notes": "",
            "open_file": False,
            "metadata": {},
            "logo": "logo.jpg",
            "results_font_size": 9,
        },
    }


def reference_config_path(device_id: str | None = None) -> Path:
    """Phantom config whose ``.data`` folder holds the baseline case."""
    if device_id:
        site, separator, device = str(device_id).partition("|")
        if separator and site and device:
            from ..analysis import phantom_config_file

            return phantom_config_file(site, device, PHANTOM_ID)
    return Path(__file__).resolve().parent.parent / "configs" / "config.pfcc.truebeamsh.jawcalbbmv10x10.json"


def _jaw_sides(params: dict) -> dict:
    raw = params.get("jaw_sides") if isinstance(params, dict) else None
    sides = dict(DEFAULT_JAW_SIDES)
    if isinstance(raw, dict):
        for jaw, side in raw.items():
            sides[str(jaw).strip().upper()] = str(side).strip().lower()
    unknown = [jaw for jaw in sides if jaw not in JAWS]
    if unknown:
        raise ValueError("jaw_sides has unknown jaws: " + ", ".join(sorted(unknown)))
    values = [sides[jaw] for jaw in JAWS]
    if sorted(values) != sorted(["-x", "+x", "-y", "+y"]):
        raise ValueError('jaw_sides must give each of "-x", "+x", "-y", "+y" to exactly one jaw.')
    if {sides["X1"][1], sides["X2"][1]} != {"x"}:
        raise ValueError("jaw_sides must put X1 and X2 on the x axis.")
    return sides


def _line_profile(image, spacing, origin, center, axis: str) -> tuple[np.ndarray, np.ndarray]:
    """Band-averaged profile through ``center`` along ``axis`` ("x" or "y").

    Returns (positions_mm, values) with one sample per pixel along the axis.
    """
    from scipy.ndimage import map_coordinates

    sx, sy = spacing
    ox, oy = origin
    height, width = image.shape
    cx, cy = center
    if axis == "x":
        cols = np.arange(width, dtype=np.float64)
        positions = ox + cols * sx
        step = sy
        offsets = np.arange(-PROFILE_HALF_WIDTH_MM, PROFILE_HALF_WIDTH_MM + 1e-9, step)
        rows = (cy + offsets - oy) / sy
        grid_rows, grid_cols = np.meshgrid(rows, cols, indexing="ij")
    else:
        rows = np.arange(height, dtype=np.float64)
        positions = oy + rows * sy
        step = sx
        offsets = np.arange(-PROFILE_HALF_WIDTH_MM, PROFILE_HALF_WIDTH_MM + 1e-9, step)
        cols = (cx + offsets - ox) / sx
        grid_cols, grid_rows = np.meshgrid(cols, rows, indexing="ij")
    samples = map_coordinates(
        np.asarray(image, dtype=np.float64),
        np.stack([grid_rows, grid_cols]),
        order=1,
        mode="nearest",
    )
    return positions, samples.mean(axis=0)


def _crossing(positions, signal, start: int, direction: int, level: float) -> float | None:
    """First place, walking from ``start`` in ``direction``, where ``signal``
    drops below ``level``; linear interpolation between the two samples."""
    index = start
    last = len(signal) - 1
    while 0 <= index + direction <= last:
        here = signal[index]
        there = signal[index + direction]
        if here >= level > there:
            fraction = (here - level) / (here - there)
            return float(positions[index] + fraction * (positions[index + direction] - positions[index]))
        index += direction
    return None


def detect_edges(image, spacing, origin, center, half_field_mm: float, level: float = DEFAULT_EDGE_LEVEL) -> dict:
    """Radiation field edges along X and Y through ``center``.

    The profile is turned into a signal that is high inside the field (MV
    portal images are often inverted, with the field darker). The edge is
    where the signal falls to ``level`` between the background and the field
    plateau, 0.5 for the half-max (50 %) edge.
    """
    edges = {}
    for axis, coordinate in (("x", center[0]), ("y", center[1])):
        positions, values = _line_profile(image, spacing, origin, center, axis)
        near = np.abs(positions - coordinate) <= max(PLATEAU_FRACTION * half_field_mm, 2.0)
        far = np.abs(positions - coordinate) >= half_field_mm * 1.3
        if near.sum() < 3 or far.sum() < 3:
            raise ValueError(f"The image is too small to see the field edges along {axis.upper()}.")
        inside = float(np.median(values[near]))
        outside = float(np.median(values[far]))
        if abs(inside - outside) < 1e-6:
            raise ValueError(f"No radiation field edge was found along {axis.upper()}.")
        signal = values if inside > outside else -values
        plateau = float(np.median(signal[near]))
        background = float(np.percentile(signal[far], 5))
        threshold = background + level * (plateau - background)
        start = int(np.argmin(np.abs(positions - coordinate)))
        low = _crossing(positions, signal, start, -1, threshold)
        high = _crossing(positions, signal, start, +1, threshold)
        if low is None or high is None:
            raise ValueError(f"The radiation field edge along {axis.upper()} runs off the image.")
        edges[axis] = {
            "low": low,
            "high": high,
            "plateau": plateau if inside > outside else -plateau,
            "background": background if inside > outside else -background,
            "threshold": threshold if inside > outside else -threshold,
            "inverted": inside < outside,
        }
    return edges


def analyze_image(
    image: np.ndarray,
    spacing,
    params: dict | None = None,
    origin=(0.0, 0.0),
    config_path: Path | None = None,
) -> dict:
    """Register to the baseline, move CTR, find the 50 % field edges and jaw distances."""
    image = np.asarray(image, dtype=np.float64)
    if image.ndim != 2:
        raise ValueError(f"Expected one 2D image, got shape {image.shape}.")
    sx, sy = _spacing(spacing)
    if sx <= 0 or sy <= 0:
        raise ValueError("Pixel spacing must be positive.")
    origin = (float(origin[0]), float(origin[1]))
    settings = params or {}
    spd = _number(settings, "spd_mm", DEFAULT_SPD_MM)
    sid = _number(settings, "sid_mm", DEFAULT_SID_MM)
    if spd <= 0 or sid <= 0:
        raise ValueError("Source distances must be positive.")
    field_size = _number(settings, "field_size_mm", DEFAULT_FIELD_SIZE_MM)
    if field_size <= 0:
        raise ValueError("field_size_mm must be positive.")
    jaw_tolerance = _number(settings, "jaw_tolerance_mm", DEFAULT_JAW_TOLERANCE_MM)
    center_tolerance = _number(settings, "center_tolerance_mm", DEFAULT_CENTER_TOLERANCE_MM)
    if jaw_tolerance < 0 or center_tolerance < 0:
        raise ValueError("Tolerances must not be negative.")
    level = _number(settings, "edge_level", DEFAULT_EDGE_LEVEL)
    if not 0 < level < 1:
        raise ValueError("edge_level must be between 0 and 1 (0.5 is the 50 % edge).")
    sides = _jaw_sides(settings)
    spacing_xy = (sx, sy)

    reference = _load_reference(config_path or reference_config_path(), REQUIRED_POINTS, REGISTRATION_HIGHPASS_MM)
    angle, tx, ty = _register(image, spacing_xy, origin, reference)
    ref_center = image_center(
        reference["image"].shape,
        reference["origin"],
        (reference["spacing"], reference["spacing"]),
    )
    hub_x, hub_y = image_center(image.shape, origin, spacing_xy)
    ctr = _transfer_points(reference["points"], angle, tx, ty, ref_center, (hub_x, hub_y))["CTR"]

    half = field_size / 2.0
    found = detect_edges(image, spacing_xy, origin, (ctr["x"], ctr["y"]), half, level)
    side_position = {
        "-x": found["x"]["low"],
        "+x": found["x"]["high"],
        "-y": found["y"]["low"],
        "+y": found["y"]["high"],
    }
    edges = {}
    distances = {}
    differences = {}
    statuses = {}
    for jaw in JAWS:
        side = sides[jaw]
        position = side_position[side]
        along_x = side[1] == "x"
        edges[jaw] = {
            "axis": "x" if along_x else "y",
            "side": side,
            "x": position if along_x else ctr["x"],
            "y": ctr["y"] if along_x else position,
        }
        distance = abs(position - (ctr["x"] if along_x else ctr["y"]))
        distances[jaw] = distance
        differences[jaw] = distance - half
        statuses[jaw] = _status(abs(differences[jaw]) <= jaw_tolerance)

    field = {
        "x": found["x"]["high"] - found["x"]["low"],
        "y": found["y"]["high"] - found["y"]["low"],
    }
    field_center = {
        "x": (found["x"]["high"] + found["x"]["low"]) / 2.0,
        "y": (found["y"]["high"] + found["y"]["low"]) / 2.0,
    }
    offset = {"x": ctr["x"] - hub_x, "y": ctr["y"] - hub_y}
    offset["magnitude"] = float(np.hypot(offset["x"], offset["y"]))
    center_status = _status(offset["magnitude"] <= center_tolerance)
    overall = _status(all(value == "PASS" for value in statuses.values()) and center_status == "PASS")
    return {
        "analysis_type": ANALYSIS_TYPE,
        "registration_roi": reference["roi"],
        "registration": {"angle_deg": -angle, "shift_x_mm": tx, "shift_y_mm": ty},
        "spd_mm": spd,
        "sid_mm": sid,
        "field_size_nominal_mm": field_size,
        "jaw_nominal_mm": half,
        "edge_level": level,
        "jaw_sides": sides,
        "image_center_mm": {"x": hub_x, "y": hub_y},
        "centers_mm": {"CTR": {"x": float(ctr["x"]), "y": float(ctr["y"])}},
        "field_edges_mm": edges,
        "jaw_distances_mm": distances,
        "jaw_differences_mm": differences,
        "field_size_mm": field,
        "field_center_mm": field_center,
        "field_center_from_ctr_mm": {
            "x": field_center["x"] - ctr["x"],
            "y": field_center["y"] - ctr["y"],
        },
        "profile_levels": {
            axis: {key: found[axis][key] for key in ("plateau", "background", "threshold", "inverted")}
            for axis in ("x", "y")
        },
        "center_offset_x_mm": offset["x"],
        "center_offset_y_mm": offset["y"],
        "center_offset_mm": offset,
        "jaw_tolerance_mm": jaw_tolerance,
        "center_tolerance_mm": center_tolerance,
        "jaw_passed": statuses,
        "center_offset_passed": center_status,
        "passed": overall,
    }


def _status(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def pass_fail_rows(result: dict) -> list[dict]:
    """Pass/fail checks for the case page: each jaw distance and the center BB offset."""
    rows = []
    distances = result.get("jaw_distances_mm") or {}
    statuses = result.get("jaw_passed") or {}
    nominal = result.get("jaw_nominal_mm")
    jaw_tol = result.get("jaw_tolerance_mm")
    center_tol = result.get("center_tolerance_mm")
    if nominal is None or jaw_tol is None or center_tol is None:
        return []
    for jaw in JAWS:
        if jaw not in distances or jaw not in statuses:
            continue
        rows.append(
            {
                "field": f"jaw_{jaw.lower()}",
                "label": f"{jaw_label(jaw)} distance from CTR (mm)",
                "value": round(float(distances[jaw]), 2),
                "limit": f"{float(nominal):g} ± {float(jaw_tol):g}",
                "passed": statuses[jaw] == "PASS",
            }
        )
    offset = result.get("center_offset_mm") or {}
    if "magnitude" in offset and "center_offset_passed" in result:
        rows.append(
            {
                "field": "center_offset",
                "label": "Center BB offset (mm)",
                "value": round(float(offset["magnitude"]), 2),
                "limit": f"≤ {float(center_tol):g}",
                "passed": result["center_offset_passed"] == "PASS",
            }
        )
    return rows


def result_lines(result: dict, source: str = "") -> list[str]:
    """Text report."""
    lines = ["Light Field / Radiation Field Congruence, Jaw Calibration BB, 10x10 MV"]
    if source:
        lines.append(f"File: {source}")
    lines.append(f"Source to phantom: {result['spd_mm']:.0f} mm")
    lines.append(f"Source to imager: {result['sid_mm']:.0f} mm")
    ctr = result["centers_mm"]["CTR"]
    lines.append(f"Center BB (CTR, from the baseline by registration) (mm): ({ctr['x']:.2f}, {ctr['y']:.2f})")
    level = float(result.get("edge_level", DEFAULT_EDGE_LEVEL)) * 100
    nominal = result["jaw_nominal_mm"]
    tolerance = result.get("jaw_tolerance_mm")
    tol_text = f", tolerance ±{tolerance:.2f} mm" if tolerance is not None else ""
    lines.append(f"Radiation field edges ({level:.0f} %) and distance from CTR, nominal {nominal:.2f} mm{tol_text}:")
    statuses = result.get("jaw_passed") or {}
    for jaw in JAWS:
        edge = result["field_edges_mm"][jaw]
        distance = result["jaw_distances_mm"][jaw]
        difference = result["jaw_differences_mm"][jaw]
        status = f"    {statuses[jaw]}" if jaw in statuses else ""
        lines.append(
            f"  {jaw_label(jaw)}: edge ({edge['x']:.2f}, {edge['y']:.2f})    distance {distance:.2f}    "
            f"difference {difference:+.2f}{status}"
        )
    size = result["field_size_mm"]
    lines.append(
        f"Field size (mm): X {size['x']:.2f}    Y {size['y']:.2f}    "
        f"(nominal {result['field_size_nominal_mm']:.2f})"
    )
    shift = result["field_center_from_ctr_mm"]
    lines.append(f"Field center from CTR (mm): X {shift['x']:+.2f}    Y {shift['y']:+.2f}")
    offset = result["center_offset_mm"]
    lines.append("Center BB offset from image center:")
    lines.append(f"  X: {offset['x']:+.2f} mm")
    lines.append(f"  Y: {offset['y']:+.2f} mm")
    hub = result["image_center_mm"]
    lines.append(f"Image center (mm): ({hub['x']:.2f}, {hub['y']:.2f})")
    if "center_offset_passed" in result:
        lines.append(
            f"Center BB offset {offset['magnitude']:.2f} mm, tolerance "
            f"{result.get('center_tolerance_mm', 0):.2f} mm: {result['center_offset_passed']}"
        )
    if "passed" in result:
        lines.append(f"Overall: {result['passed']}")
    return lines


def display_image(image: np.ndarray) -> np.ndarray:
    """8-bit picture of the field for the result image. Measurements use the raw pixels."""
    from ..preview import to_uint8

    values = np.asarray(image, dtype=np.float64)
    low, high = np.percentile(values, [0.5, 99.5])
    if high <= low:
        high = low + 1.0
    shown = to_uint8(values, (low + high) / 2.0, high - low)
    if shown is None:
        return np.zeros(values.shape, dtype=np.uint8)
    return shown


def _field_corners(result: dict) -> tuple[float, float, float, float]:
    edges = result["field_edges_mm"]
    xs = [edges[jaw]["x"] for jaw in JAWS if edges[jaw]["axis"] == "x"]
    ys = [edges[jaw]["y"] for jaw in JAWS if edges[jaw]["axis"] == "y"]
    return min(xs), min(ys), max(xs), max(ys)


def _render_png(image, spacing, result) -> bytes:
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt

    sx, sy = spacing
    height, width = image.shape
    shown = display_image(image)
    fig, ax = plt.subplots(figsize=(7.2, 7.2))
    ax.imshow(
        shown,
        cmap="gray",
        origin="upper",
        vmin=0,
        vmax=255,
        extent=(-sx / 2, (width - 0.5) * sx, (height - 0.5) * sy, -sy / 2),
    )
    x0, y0, x1, y1 = _field_corners(result)
    ctr = result["centers_mm"]["CTR"]
    edges = result["field_edges_mm"]
    for jaw in JAWS:
        edge = edges[jaw]
        color = _COLORS[jaw]
        if edge["axis"] == "x":
            ax.plot([edge["x"], edge["x"]], [y0, y1], color=color, linewidth=1.4)
            ax.plot([ctr["x"], edge["x"]], [ctr["y"], ctr["y"]], color=color, linewidth=0.7, linestyle="--")
            dx = 3.0 if edge["side"] == "+x" else -3.0
            ax.text(
                edge["x"] + dx,
                (y0 + y1) / 2.0,
                f"{jaw_label(jaw)}\n{result['jaw_distances_mm'][jaw]:.2f}",
                color=color,
                fontsize=9,
                fontweight="bold",
                ha="left" if dx > 0 else "right",
                va="center",
            )
        else:
            ax.plot([x0, x1], [edge["y"], edge["y"]], color=color, linewidth=1.4)
            ax.plot([ctr["x"], ctr["x"]], [ctr["y"], edge["y"]], color=color, linewidth=0.7, linestyle="--")
            dy = 3.0 if edge["side"] == "+y" else -3.0
            ax.text(
                (x0 + x1) / 2.0,
                edge["y"] + dy,
                f"{jaw_label(jaw)}  {result['jaw_distances_mm'][jaw]:.2f}",
                color=color,
                fontsize=9,
                fontweight="bold",
                ha="center",
                # Row 0 is drawn on top, so larger y is further down the page.
                va="top" if dy > 0 else "bottom",
            )
    ax.plot(ctr["x"], ctr["y"], marker="+", color=_COLORS["CTR"], markersize=12, markeredgewidth=1.6)
    hub = result["image_center_mm"]
    ax.plot(hub["x"], hub["y"], marker="x", color="white", markersize=8, markeredgewidth=1.2)
    margin = 25.0
    ax.set_xlim(max(-sx / 2, x0 - margin), min((width - 0.5) * sx, x1 + margin))
    ax.set_ylim(min((height - 0.5) * sy, y1 + margin), max(-sy / 2, y0 - margin))
    ax.set_xlabel("x (mm)")
    ax.set_ylabel("y (mm)")
    offset = result["center_offset_mm"]
    title = f"Jaw distances from CTR (mm)    CTR offset X {offset['x']:+.2f}  Y {offset['y']:+.2f}"
    if "passed" in result:
        title += f"    {result['passed']}"
    ax.set_title(title, fontsize=10, color="black" if result.get("passed", "PASS") == "PASS" else "#c00000")
    fig.tight_layout()
    from io import BytesIO

    buffer = BytesIO()
    fig.savefig(buffer, format="png", dpi=110)
    plt.close(fig)
    return buffer.getvalue()


def labeler_annotations(result: dict) -> tuple[list[dict], list[dict]]:
    """CTR and the four edge points, and the field rectangle, for Image Labeler 2D."""
    centers = result.get("centers_mm")
    edges = result.get("field_edges_mm")
    if not isinstance(centers, dict) or not isinstance(edges, dict):
        raise ValueError("The result has no detected center or field edges.")
    ctr = centers.get("CTR")
    if not isinstance(ctr, dict):
        raise ValueError("Detected CTR is missing.")
    points = [
        {
            "name": "CTR",
            "coordinates": [float(ctr["x"]), float(ctr["y"]), 1.0],
            "color": list(_LABELER_COLORS["CTR"]),
        }
    ]
    for jaw in JAWS:
        edge = edges.get(jaw)
        if not isinstance(edge, dict):
            raise ValueError(f"Detected {jaw} edge is missing.")
        points.append(
            {
                "name": jaw_label(jaw),
                "coordinates": [float(edge["x"]), float(edge["y"]), 1.0],
                "color": list(_LABELER_COLORS[jaw]),
            }
        )
    x0, y0, x1, y1 = _field_corners(result)
    rects = [
        {
            "name": "FIELD",
            "corner1": [float(x0), float(y0), 0.1],
            "corner2": [float(x1), float(y1), 0.1],
            "color": list(_LABELER_COLORS["FIELD"]),
        }
    ]
    return points, rects


def result_labeler_workspace(image, spacing, result: dict, folder: Path) -> Path:
    """Workspace JSON with the input image, CTR, the edge points and the field rectangle."""
    from ..viewer_2d import prepare_result_workspace

    points, rects = labeler_annotations(result)
    values = np.asarray(image, dtype=np.float64)
    low, high = np.percentile(values, [0.5, 99.5])
    if high <= low:
        high = low + 1.0
    window = {
        "level": float((low + high) / 2.0),
        "width": float(high - low),
        "range_min": float(np.min(values)),
        "range_max": float(np.max(values)),
    }
    return prepare_result_workspace(values, spacing, points, rects, Path(folder), window)


def open_result_in_labeler(settings: dict, dicom_path, result: dict, folder):
    """Start Image Labeler 2D on the input image with the detected CTR and field edges."""
    from ..viewer_2d import launch_workspace

    spd = float(result.get("spd_mm") or DEFAULT_SPD_MM)
    sid = float(result.get("sid_mm") or DEFAULT_SID_MM)
    image, spacing = load_dicom_image(dicom_path, spd, sid)
    workspace = result_labeler_workspace(image, spacing, result, folder)
    return launch_workspace(settings, workspace)


class _Report:
    common_name = "Light/Radiation Field Congruence (Jaw Cal BB 10x10)"

    def __init__(self, lines: list[str], png: bytes, source: str):
        self._lines = lines
        self._png = png
        self.image = type("ImagePath", (), {"path": source})()

    def results(self, as_list: bool = False):
        if as_list:
            return list(self._lines)
        return "\n".join(self._lines)

    def save_analyzed_image(self, target) -> None:
        if hasattr(target, "write"):
            target.write(self._png)
            if hasattr(target, "seek"):
                target.seek(0)
            return
        Path(target).write_bytes(self._png)


def run_analysis(device_id, input_file, output_dir, config, notes, metadata, log_message):
    from . import helper

    if not input_file or not Path(input_file).is_file():
        raise FileNotFoundError(f"input_file not found - {input_file}")
    if not output_dir:
        raise ValueError("output_dir not valid")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    log_message(f"Input File: {input_file}")
    log_message(f"Output directory: {output_dir}")
    params = config.get("analysis_params") if isinstance(config, dict) else {}
    if isinstance(config, dict):
        workspace_filename(config)
    spd_mm = float((params or {}).get("spd_mm", DEFAULT_SPD_MM) or DEFAULT_SPD_MM)
    sid_mm = float((params or {}).get("sid_mm", DEFAULT_SID_MM) or DEFAULT_SID_MM)
    image, spacing = load_dicom_image(input_file, spd_mm, sid_mm)
    config_path = reference_config_path(device_id)
    log_message("Running analysis...")
    result = analyze_image(image, spacing, params, config_path=config_path)
    lines = result_lines(result, source=str(input_file))
    for line in lines:
        log_message(line)
    png = _render_png(image, _spacing(spacing), result)
    png_path = output / "analyzed_image.png"
    png_path.write_bytes(png)
    log_message(f"saving image: {png_path}")
    report = _Report(lines, png, str(input_file))
    helper.copy_logo(config=config, output_dir=str(output), log_message=log_message)
    helper.publish_planar_pdf(
        phantom=report,
        output_dir=str(output),
        config=config,
        notes=notes,
        metadata=metadata,
        log_message=log_message,
        credit_pylinac=False,
    )
    text_path = output / "result.txt"
    log_message(f"Saving result TXT: {text_path}")
    text_path.write_text(report.results() + "\n", encoding="utf-8")
    document = dict(result)
    document["device_id"] = device_id
    document["performed_by"] = (metadata or {}).get("Performed By", "")
    document["performed_on"] = (metadata or {}).get("Performed Date", "")
    document["notes"] = notes
    document["config"] = config
    json_path = output / "result.json"
    log_message(f"Saving result JSON: {json_path}")
    json_path.write_text(json.dumps(document, indent=4) + "\n", encoding="utf-8")
    helper.append_result_to_phantom_csv(
        phantom=report,
        output_dir=str(output),
        device_id=device_id,
        notes=notes,
        metadata=metadata,
        log_message=log_message,
    )
    log_message("Analysis completed.")
