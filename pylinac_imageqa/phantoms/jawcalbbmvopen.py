"""Jaw-calibration BB centers on an MV open field.

The phantom is rigid. The reference image and five BB positions are the
workspace named by baseline_case_file, in the config's .data folder. A new
image is registered
to that reference with a rigid transform, using normalized cross-correlation
of the central 4 cm square. The same transform carries the reference BBs onto
the new image. The four outer BBs form a 20 cm square in the image coordinate
system. Pixel spacing is already in that plane, so the source distances are
not used to scale the sides again.
"""

from __future__ import annotations

import json
import zlib
from pathlib import Path

import numpy as np

BB_NAMES = ("TL", "TR", "BL", "BR", "CTR")
OUTER_SIDES = (("TL", "TR"), ("TR", "BR"), ("BR", "BL"), ("BL", "TL"))
OUTER_DIAGONALS = (("TL", "BR"), ("TR", "BL"))

DEFAULT_SPD_MM = 1000.0
DEFAULT_SID_MM = 1500.0
DEFAULT_SIDE_MM = 200.0
CENTRAL_MM = 40.0
SEARCH_MARGIN_MM = 20.0
MAX_ANGLE_DEG = 5.0
_WORKSPACE_FILE_KEY = "baseline_case_file"
_REFERENCE: dict = {}

_COLORS = {
    "TL": "#ff2a2a",
    "TR": "#3ddc3d",
    "BL": "#3d7dff",
    "BR": "#e0b000",
    "CTR": "#c000ff",
}

# Colors stored in a labeler workspace, 0-255.
_LABELER_COLORS = {
    "TL": [255, 0, 0],
    "TR": [0, 255, 0],
    "BL": [0, 0, 255],
    "BR": [255, 255, 0],
    "CTR": [170, 0, 255],
}


def default_config() -> dict:
    """Config for a new JawCalBBMVOpen file."""
    return {
        "analysis_params": {
            "spd_mm": DEFAULT_SPD_MM,
            "sid_mm": DEFAULT_SID_MM,
            "nominal_side_mm": DEFAULT_SIDE_MM,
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


def _spacing(spacing) -> tuple[float, float]:
    if isinstance(spacing, (int, float)):
        value = float(spacing)
        return value, value
    sx = float(spacing[0])
    sy = float(spacing[1])
    return sx, sy


def image_center(shape, origin, spacing) -> tuple[float, float]:
    """Center of the image, midway between the first and last pixel centers."""
    height, width = shape
    sx, sy = spacing
    ox, oy = origin
    return ox + (width - 1) / 2.0 * sx, oy + (height - 1) / 2.0 * sy


def _number(params: dict, key: str, default: float) -> float:
    try:
        value = float(params.get(key, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be a number.") from exc
    return value


def reference_config_path(device_id: str | None = None) -> Path:
    """Phantom config whose ``.data`` folder holds the registration reference."""
    if device_id:
        site, separator, device = str(device_id).partition("|")
        if separator and site and device:
            from ..analysis import phantom_config_file

            return phantom_config_file(site, device, "JawCalBBMVOpen")
    return Path(__file__).resolve().parent.parent / "configs" / "config.pfcc.truebeamsh.jawcalbbmvopen.json"


def workspace_filename(config: dict) -> str:
    """File name from baseline_case_file. No directory parts."""
    params = config.get("analysis_params") if isinstance(config, dict) else None
    raw = params.get(_WORKSPACE_FILE_KEY) if isinstance(params, dict) else None
    name = str(raw or "").strip()
    if not name:
        raise ValueError(f"{_WORKSPACE_FILE_KEY} is missing from the phantom config.")
    if name != Path(name).name:
        raise ValueError(f"{_WORKSPACE_FILE_KEY} must be a file name, not a path.")
    return name


def reference_workspace_path(config_path: Path) -> Path:
    document = json.loads(Path(config_path).read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"{config_path.name} is not a config object.")
    return Path(str(config_path) + ".data") / workspace_filename(document)


def reference_case(config_path: Path | None = None) -> tuple[np.ndarray, float, dict]:
    """Reference image, pixel spacing, and the five marked BB positions."""
    cached = _load_reference(config_path or reference_config_path())
    points = {name: dict(point) for name, point in cached["points"].items()}
    return cached["image"].copy(), float(cached["spacing"]), points


def _mhd_value(header: str, key: str) -> str:
    prefix = key + " ="
    for line in header.splitlines():
        if line.startswith(prefix):
            return line.split("=", 1)[1].strip()
    raise ValueError(f"Reference image header is missing {key}.")


def _read_reference_image(workspace: Path) -> tuple[np.ndarray, float, tuple[float, float]]:
    data_dir = Path(str(workspace) + ".data")
    header_path = data_dir / "input_image.mhd"
    if not header_path.is_file():
        raise FileNotFoundError(f"Reference image was not found.\n{header_path}")
    header = header_path.read_text(encoding="utf-8")
    width, height = (int(part) for part in _mhd_value(header, "DimSize").split()[:2])
    sx, sy = (float(part) for part in _mhd_value(header, "ElementSpacing").split()[:2])
    ox, oy = (float(part) for part in _mhd_value(header, "Offset").split()[:2])
    blob = (data_dir / _mhd_value(header, "ElementDataFile")).read_bytes()
    if _mhd_value(header, "CompressedData").lower() == "true":
        blob = zlib.decompress(blob)
    image = np.frombuffer(blob, dtype="<u2").reshape(height, width).astype(np.float64)
    if abs(sx - sy) > 1e-6:
        raise ValueError("The reference image pixel spacing is not square.")
    return image, sx, (ox, oy)


def _reference_points(workspace: dict) -> dict:
    rects = {}
    for item in workspace.get("rects") or []:
        if not isinstance(item, dict) or "name" not in item:
            continue
        x0, y0 = item["corner1"][:2]
        x1, y1 = item["corner2"][:2]
        rects[str(item["name"])] = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    points = {}
    for item in workspace.get("points") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        x, y = item["coordinates"][:2]
        if name not in BB_NAMES:
            hits = [
                rect_name
                for rect_name, rect in rects.items()
                if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]
            ]
            name = hits[0] if len(hits) == 1 else ""
        if name in BB_NAMES:
            points[name] = {"x": float(x), "y": float(y)}
    missing = [name for name in BB_NAMES if name not in points]
    if missing:
        raise ValueError("The reference workspace is missing BB positions: " + ", ".join(missing))
    return points


def _load_reference(config_path: Path) -> dict:
    workspace = reference_workspace_path(config_path)
    if not workspace.is_file():
        raise FileNotFoundError(
            "Jaw calibration reference was not found.\n"
            f"Expected {workspace} next to {config_path.name}."
        )
    image_file = Path(str(workspace) + ".data") / "input_image.zraw"
    signature = (workspace.stat().st_mtime_ns, image_file.stat().st_mtime_ns if image_file.is_file() else 0)
    cached = _REFERENCE.get(str(workspace))
    if cached is not None and cached["signature"] == signature:
        return cached
    document = json.loads(workspace.read_text(encoding="utf-8"))
    image, spacing, origin = _read_reference_image(workspace)
    record = {
        "image": image,
        "spacing": spacing,
        "origin": origin,
        "points": _reference_points(document),
        "template": _sample(image, (spacing, spacing), origin, CENTRAL_MM / 2.0, spacing),
        "signature": signature,
    }
    _REFERENCE[str(workspace)] = record
    return record


def _sample(image, spacing, origin, half_mm: float, step: float) -> np.ndarray:
    """Square patch centered on the image, sampled every ``step`` millimeters."""
    sx, sy = spacing
    ox, oy = origin
    height, width = image.shape
    cx = ox + (width - 1) / 2.0 * sx
    cy = oy + (height - 1) / 2.0 * sy
    count = int(np.round(2.0 * half_mm / step)) + 1
    offsets = (np.arange(count) - (count - 1) / 2.0) * step
    columns = (cx + offsets - ox) / sx
    rows = (cy + offsets - oy) / sy
    grid_rows, grid_cols = np.meshgrid(rows, columns, indexing="ij")
    from scipy.ndimage import map_coordinates

    return map_coordinates(
        np.asarray(image, dtype=np.float64),
        np.stack([grid_rows, grid_cols]),
        order=1,
        cval=float(np.median(image)),
    )


def _subpixel_peak(score: np.ndarray) -> tuple[float, float, float]:
    row, col = np.unravel_index(int(np.argmax(score)), score.shape)

    def axis(line, index) -> float:
        if index <= 0 or index >= line.size - 1:
            return float(index)
        left, mid, right = (float(line[index - 1]), float(line[index]), float(line[index + 1]))
        denom = left - 2.0 * mid + right
        if denom == 0:
            return float(index)
        return index + 0.5 * (left - right) / denom

    return axis(score[:, col], row), axis(score[row, :], col), float(score[row, col])


def _best_shift(search: np.ndarray, template: np.ndarray, angle: float, rotate, match_template):
    rotated = rotate(template, angle, reshape=False, order=1, cval=float(np.median(template)))
    score = match_template(search, rotated)
    row, col, peak = _subpixel_peak(score)
    return peak, row, col


def _register_central(image, spacing, origin, reference: dict) -> tuple[float, float, float]:
    """Rigid pose of the reference's central 4 cm patch on this image.

    The returned angle is the ``scipy.ndimage.rotate`` angle. A positive value
    is the opposite of a counter-clockwise point rotation.
    """
    from scipy.ndimage import rotate
    from skimage.feature import match_template

    template = reference["template"]
    step = float(reference["spacing"])
    search = _sample(image, spacing, origin, CENTRAL_MM / 2.0 + SEARCH_MARGIN_MM, step)
    if search.shape[0] <= template.shape[0] or search.shape[1] <= template.shape[1]:
        raise ValueError("The image does not cover the central 4 cm registration area.")
    best = None
    for angle in np.linspace(-MAX_ANGLE_DEG, MAX_ANGLE_DEG, 21):
        peak, row, col = _best_shift(search, template, float(angle), rotate, match_template)
        if best is None or peak > best[0]:
            best = (peak, float(angle), row, col)
    peak, angle, row, col = best
    for candidate in np.linspace(angle - 0.4, angle + 0.4, 17):
        trial, trial_row, trial_col = _best_shift(search, template, float(candidate), rotate, match_template)
        if trial > peak:
            peak, angle, row, col = trial, float(candidate), trial_row, trial_col
    half = (search.shape[0] - template.shape[0]) / 2.0
    tx = (col - half) * step
    ty = (row - half) * step
    if abs(tx) >= SEARCH_MARGIN_MM - 0.5 or abs(ty) >= SEARCH_MARGIN_MM - 0.5:
        raise ValueError("The central 4 cm patch moved outside the search range.")
    return angle, tx, ty


def _transfer_points(points: dict, angle: float, tx: float, ty: float, ref_center, image_center_xy) -> dict:
    # ndimage.rotate's positive direction is opposite a counter-clockwise point rotation.
    rad = np.deg2rad(-angle)
    ca, sa = np.cos(rad), np.sin(rad)
    rcx, rcy = ref_center
    mcx, mcy = image_center_xy
    moved = {}
    for name, point in points.items():
        dx = point["x"] - rcx
        dy = point["y"] - rcy
        moved[name] = {
            "x": mcx + ca * dx - sa * dy + tx,
            "y": mcy + sa * dx + ca * dy + ty,
        }
    return moved


def _separation(centers: dict, start: str, end: str) -> float:
    dx = centers[start]["x"] - centers[end]["x"]
    dy = centers[start]["y"] - centers[end]["y"]
    return float(np.hypot(dx, dy))


def analyze_image(
    image: np.ndarray,
    spacing,
    params: dict | None = None,
    origin=(0.0, 0.0),
    config_path: Path | None = None,
) -> dict:
    """Find the five BB centers, the 20 cm square sides, and the center offset.

    Centers come from the baseline case, moved by the rigid registration.
    """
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
    nominal_side = _number(settings, "nominal_side_mm", DEFAULT_SIDE_MM)
    if nominal_side <= 0:
        raise ValueError("The nominal square side must be positive.")
    spacing_xy = (sx, sy)
    reference = _load_reference(config_path or reference_config_path())
    angle, tx, ty = _register_central(image, spacing_xy, origin, reference)
    ref_origin = reference["origin"]
    ref_center = image_center(
        reference["image"].shape,
        ref_origin,
        (reference["spacing"], reference["spacing"]),
    )
    current_center = image_center(image.shape, origin, spacing_xy)
    centers = _transfer_points(reference["points"], angle, tx, ty, ref_center, current_center)
    distances = {}
    differences = {}
    for start, end in OUTER_SIDES:
        key = f"{start}-{end}"
        distances[key] = _separation(centers, start, end)
        differences[key] = distances[key] - nominal_side
    nominal_diagonal = nominal_side * float(np.sqrt(2.0))
    diagonals = {}
    diagonal_differences = {}
    for start, end in OUTER_DIAGONALS:
        key = f"{start}-{end}"
        diagonals[key] = _separation(centers, start, end)
        diagonal_differences[key] = diagonals[key] - nominal_diagonal
    cx, cy = image_center(image.shape, origin, spacing_xy)
    offset = {
        "x": centers["CTR"]["x"] - cx,
        "y": centers["CTR"]["y"] - cy,
    }
    offset["magnitude"] = float(np.hypot(offset["x"], offset["y"]))
    return {
        "analysis_type": "JawCalBBMVOpen",
        "spd_mm": spd,
        "sid_mm": sid,
        "nominal_side_mm": nominal_side,
        "nominal_diagonal_mm": nominal_diagonal,
        "image_center_mm": {"x": cx, "y": cy},
        "centers_mm": centers,
        "outer_distances_mm": distances,
        "side_differences_mm": differences,
        "diagonals_mm": diagonals,
        "diagonal_differences_mm": diagonal_differences,
        "center_offset_x_mm": offset["x"],
        "center_offset_y_mm": offset["y"],
        "center_offset_mm": offset,
    }


def _dicom_pair(dataset, name: str) -> tuple[float, float] | None:
    value = getattr(dataset, name, None)
    if value is None:
        return None
    try:
        return float(value[0]), float(value[1])
    except (TypeError, ValueError, IndexError):
        return None


def _dicom_number(dataset, name: str) -> float | None:
    value = getattr(dataset, name, None)
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def isocenter_pixel_spacing(dataset, spd_mm: float = DEFAULT_SPD_MM, sid_mm: float = DEFAULT_SID_MM) -> tuple[float, float]:
    """Column and row spacing in mm at the phantom.

    RT images usually store ImagePlanePixelSpacing at the imager. That size is
    scaled by SAD/SID. PixelSpacing is used as given when the imager tag is absent.
    """
    plane = _dicom_pair(dataset, "ImagePlanePixelSpacing")
    if plane is not None:
        sad = _dicom_number(dataset, "RadiationMachineSAD")
        source = _dicom_number(dataset, "RTImageSID")
        if source is None:
            source = _dicom_number(dataset, "DistanceSourceToDetector")
        if sad is None:
            sad = float(spd_mm)
        if source is None:
            source = float(sid_mm)
        if sad <= 0 or source <= 0:
            raise ValueError("Source distances must be positive to scale the imager pixel size.")
        scale = sad / source
        row_mm, col_mm = plane
        return col_mm * scale, row_mm * scale
    pixel = _dicom_pair(dataset, "PixelSpacing")
    if pixel is None:
        raise ValueError("DICOM image has no ImagePlanePixelSpacing or PixelSpacing.")
    row_mm, col_mm = pixel
    return col_mm, row_mm


def load_dicom_image(path: str | Path, spd_mm: float = DEFAULT_SPD_MM, sid_mm: float = DEFAULT_SID_MM) -> tuple[np.ndarray, tuple[float, float]]:
    """Return ``(image, (column_spacing_mm, row_spacing_mm))`` at the phantom."""
    import pydicom

    dataset = pydicom.dcmread(str(path))
    pixels = dataset.pixel_array
    if getattr(pixels, "ndim", 0) == 3:
        pixels = pixels[0]
    image = np.asarray(pixels, dtype=np.float64)
    slope = float(getattr(dataset, "RescaleSlope", 1) or 1)
    intercept = float(getattr(dataset, "RescaleIntercept", 0) or 0)
    image = image * slope + intercept
    return image, isocenter_pixel_spacing(dataset, spd_mm, sid_mm)


def result_lines(result: dict, source: str = "") -> list[str]:
    """Text report. Sides are compared with the 20 cm square."""
    lines = ["Jaw Calibration BB, MV open field"]
    if source:
        lines.append(f"File: {source}")
    lines.append(f"Source to phantom: {result['spd_mm']:.0f} mm")
    lines.append(f"Source to imager: {result['sid_mm']:.0f} mm")
    lines.append("BB centers (mm):")
    for name in BB_NAMES:
        center = result["centers_mm"][name]
        lines.append(f"  {name}: x {center['x']:.2f}    y {center['y']:.2f}")
    nominal = result["nominal_side_mm"]
    lines.append(f"Outer BB square, nominal side {nominal:.2f} mm:")
    differences = result["side_differences_mm"]
    for key, length in result["outer_distances_mm"].items():
        lines.append(f"  {key}: {length:.2f}    difference {differences[key]:+.2f}")
    lines.append(f"Diagonals, nominal {result['nominal_diagonal_mm']:.2f} mm:")
    diagonal_differences = result["diagonal_differences_mm"]
    for key, length in result["diagonals_mm"].items():
        lines.append(f"  {key}: {length:.2f}    difference {diagonal_differences[key]:+.2f}")
    offset = result["center_offset_mm"]
    lines.append("Center BB offset from image center:")
    lines.append(f"  X: {offset['x']:+.2f} mm")
    lines.append(f"  Y: {offset['y']:+.2f} mm")
    center = result["image_center_mm"]
    ctr = result["centers_mm"]["CTR"]
    lines.append(f"Image center (mm): x {center['x']:.2f}    y {center['y']:.2f}")
    lines.append(f"Center BB (mm): x {ctr['x']:.2f}    y {ctr['y']:.2f}")
    return lines


def labeler_annotations(result: dict) -> list[dict]:
    """Detected BB points for Image Labeler 2D."""
    centers = result.get("centers_mm")
    if not isinstance(centers, dict):
        raise ValueError("The result has no detected BB centers.")
    points = []
    for name in BB_NAMES:
        center = centers.get(name)
        if not isinstance(center, dict):
            raise ValueError(f"Detected {name} is missing.")
        points.append(
            {
                "name": name,
                "coordinates": [float(center["x"]), float(center["y"]), 1.0],
                "color": list(_LABELER_COLORS[name]),
            }
        )
    return points


def result_labeler_workspace(image, spacing, result: dict, folder: Path) -> Path:
    """Workspace JSON whose image and points are the analysis result."""
    from ..viewer_2d import prepare_result_workspace

    points = labeler_annotations(result)
    values = np.asarray(image, dtype=np.float64)
    low, high = np.percentile(values, [1, 80])
    if high <= low:
        high = low + 1.0
    window = {
        "level": float((low + high) / 2.0),
        "width": float(high - low),
        "range_min": float(np.min(values)),
        "range_max": float(np.max(values)),
    }
    return prepare_result_workspace(values, spacing, points, [], Path(folder), window)


def open_result_in_labeler(settings: dict, dicom_path, result: dict, folder):
    """Start Image Labeler 2D on the input image with the detected points."""
    from ..viewer_2d import launch_workspace

    spd = float(result.get("spd_mm") or DEFAULT_SPD_MM)
    sid = float(result.get("sid_mm") or DEFAULT_SID_MM)
    image, spacing = load_dicom_image(dicom_path, spd, sid)
    workspace = result_labeler_workspace(image, spacing, result, folder)
    return launch_workspace(settings, workspace)


def display_image(image: np.ndarray) -> np.ndarray:
    """Flatten the portal field for the result picture. Measurements stay on the raw pixels.

    The open field is a narrow band of pixel values. A bright tail above that band
    would otherwise map the field, and the BBs, to black.
    """
    from ..preview import equalize, to_uint8

    values = np.asarray(image, dtype=np.float64)
    low, high = np.percentile(values, [1, 80])
    if high <= low:
        high = low + 1.0
    shown = to_uint8(values, (low + high) / 2.0, high - low)
    if shown is None:
        return np.zeros(values.shape, dtype=np.uint8)
    return equalize(shown)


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
        origin="lower",
        vmin=0,
        vmax=255,
        extent=(-sx / 2, (width - 0.5) * sx, -sy / 2, (height - 0.5) * sy),
    )
    for name in BB_NAMES:
        center = result["centers_mm"][name]
        ax.plot(center["x"], center["y"], marker="+", color=_COLORS[name], markersize=10, markeredgewidth=1.4)
        ax.text(center["x"] + 1.5, center["y"] + 1.5, name, color=_COLORS[name], fontsize=8)
    hub = result["image_center_mm"]
    ctr = result["centers_mm"]["CTR"]
    ax.plot([hub["x"], ctr["x"]], [hub["y"], ctr["y"]], color="white", linewidth=0.8)
    ax.plot(hub["x"], hub["y"], marker="x", color="white", markersize=8, markeredgewidth=1.2)
    ax.set_xlabel("x (mm)")
    ax.set_ylabel("y (mm)")
    offset = result["center_offset_mm"]
    ax.set_title(f"Center BB offset   X {offset['x']:+.2f} mm    Y {offset['y']:+.2f} mm")
    fig.tight_layout()
    from io import BytesIO

    buffer = BytesIO()
    fig.savefig(buffer, format="png", dpi=110)
    plt.close(fig)
    return buffer.getvalue()


class _Report:
    common_name = "Jaw Calibration BB MV Open"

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
