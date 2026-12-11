"""Jaw-calibration BB centers on an MV open field.

The phantom is rigid. The reference image and five BB positions are the
workspace named by baseline_case_file, in the config's .data folder. A new
image is registered to that reference with a rigid transform, using
normalized cross-correlation over the pixels of the workspace's REG
segmentation (the central 4 cm square if the workspace has no REG layer).

A rigid transform keeps every distance between the reference BBs, so on its
own it could never show a side length change. Each BB is therefore refined
on its own: starting from the rigid fusion, a translation-only match over the
pixels of that BB's segmentation (TL, TR, BL, BR, CTR in the baseline case)
moves the BB to where it is in this image. A BB without a segmentation keeps
its rigid position. The four outer BBs form a 20 cm square in the image coordinate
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
DEFAULT_SIDE_TOLERANCE_MM = 2.0
DEFAULT_CENTER_TOLERANCE_MM = 2.0
CENTRAL_MM = 40.0  # fallback registration square when the baseline has no REG layer
SEARCH_MARGIN_MM = 20.0
DEFAULT_LOCAL_SEARCH_MM = 4.0  # per-BB translation search, each way, after the rigid fusion
MAX_ANGLE_DEG = 5.0
REGISTRATION_LAYER = "REG"
_WORKSPACE_FILE_KEY = "baseline_case_file"
_REFERENCE: dict = {}
ANALYSIS_TYPE = "JawCalBBMVOpen"
# Report heading and PDF/CSV name per analysis type. JawCalBBkV reuses this module.
_TITLES = {
    "JawCalBBMVOpen": ("Jaw Calibration BB, MV open field", "Jaw Calibration BB MV Open"),
    "JawCalBBkV": ("Jaw Calibration BB, kV image", "Jaw Calibration BB kV"),
}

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


def default_config(nominal_side_mm: float = DEFAULT_SIDE_MM) -> dict:
    """Config for a new JawCalBBMVOpen file (JawCalBBkV passes its own side)."""
    return {
        "analysis_params": {
            "spd_mm": DEFAULT_SPD_MM,
            "sid_mm": DEFAULT_SID_MM,
            "nominal_side_mm": float(nominal_side_mm),
            "side_tolerance_mm": DEFAULT_SIDE_TOLERANCE_MM,
            "center_tolerance_mm": DEFAULT_CENTER_TOLERANCE_MM,
            "local_search_mm": DEFAULT_LOCAL_SEARCH_MM,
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


def reference_config_path(device_id: str | None = None, phantom: str = ANALYSIS_TYPE) -> Path:
    """Phantom config whose ``.data`` folder holds the registration reference."""
    if device_id:
        site, separator, device = str(device_id).partition("|")
        if separator and site and device:
            from ..analysis import phantom_config_file

            return phantom_config_file(site, device, phantom)
    return Path(__file__).resolve().parent.parent / "configs" / f"config.pfcc.truebeamsh.{phantom.lower()}.json"


def _is_plain_file_name(name: str) -> bool:
    """True when ``name`` has no directory part on Windows or on Linux and macOS."""
    return bool(name) and name not in {".", ".."} and "/" not in name and "\\" not in name


def workspace_filename(config: dict) -> str:
    """File name from baseline_case_file. No directory parts."""
    params = config.get("analysis_params") if isinstance(config, dict) else None
    raw = params.get(_WORKSPACE_FILE_KEY) if isinstance(params, dict) else None
    name = str(raw or "").strip()
    if not name:
        raise ValueError(f"{_WORKSPACE_FILE_KEY} is missing from the phantom config.")
    if not _is_plain_file_name(name):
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


_MET_TYPES = {
    "MET_UCHAR": "u1",
    "MET_CHAR": "i1",
    "MET_USHORT": "<u2",
    "MET_SHORT": "<i2",
    "MET_UINT": "<u4",
    "MET_INT": "<i4",
    "MET_FLOAT": "<f4",
    "MET_DOUBLE": "<f8",
}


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
    element = _mhd_value(header, "ElementType")
    if element not in _MET_TYPES:
        raise ValueError(f"Reference image has an unsupported ElementType {element}.")
    image = np.frombuffer(blob, dtype=_MET_TYPES[element]).reshape(height, width).astype(np.float64)
    if abs(sx - sy) > 1e-6:
        raise ValueError("The reference image pixel spacing is not square.")
    return image, sx, (ox, oy)


def _read_mha_mask(path: Path, shape: tuple[int, int]) -> np.ndarray:
    """Boolean 2D mask from a segmentation .mha (or .mhd) saved by the labeler."""
    raw = path.read_bytes()
    marker = b"ElementDataFile"
    start = raw.find(marker)
    if start < 0:
        raise ValueError(f"{path.name} has no ElementDataFile entry.")
    line_end = raw.find(b"\n", start)
    if line_end < 0:
        raise ValueError(f"{path.name} header is incomplete.")
    header = raw[:line_end].decode("utf-8", errors="replace")
    data_file = _mhd_value(header, "ElementDataFile")
    if data_file.upper() == "LOCAL":
        blob = raw[line_end + 1 :]
    else:
        blob = (path.parent / data_file).read_bytes()
    try:
        compressed = _mhd_value(header, "CompressedData").lower() == "true"
    except ValueError:
        compressed = False
    if compressed:
        blob = zlib.decompress(blob)
    types = _MET_TYPES
    element = _mhd_value(header, "ElementType")
    if element not in types:
        raise ValueError(f"{path.name} has an unsupported ElementType {element}.")
    dims = [int(part) for part in _mhd_value(header, "DimSize").split()]
    width, height = dims[0], dims[1]
    if (height, width) != tuple(shape):
        raise ValueError(
            f"{path.name} is {width}x{height} pixels but the reference image is {shape[1]}x{shape[0]}."
        )
    values = np.frombuffer(blob, dtype=types[element])
    if values.size < width * height:
        raise ValueError(f"{path.name} has fewer pixels than its DimSize.")
    return values[: width * height].reshape(height, width) != 0


def _registration_mask(workspace: Path, document: dict, shape: tuple[int, int]) -> np.ndarray | None:
    """The REG segmentation of the baseline workspace, or None if it has none."""
    layers = document.get("segmentations")
    layer = layers.get(REGISTRATION_LAYER) if isinstance(layers, dict) else None
    if not isinstance(layer, dict) or not layer.get("file"):
        return None
    name = str(layer["file"])
    if not _is_plain_file_name(name):
        raise ValueError(f"The {REGISTRATION_LAYER} segmentation file must be a file name, not a path.")
    path = Path(str(workspace) + ".data") / name
    if not path.is_file():
        raise FileNotFoundError(f"The {REGISTRATION_LAYER} segmentation file was not found.\n{path}")
    mask = _read_mha_mask(path, shape)
    if not mask.any():
        raise ValueError(f"The {REGISTRATION_LAYER} segmentation of the baseline case is empty.")
    return mask


def _point_masks(workspace: Path, document: dict, shape: tuple[int, int], names) -> dict:
    """The baseline segmentation named after each point (e.g. TL.mha), where there is one."""
    layers = document.get("segmentations")
    if not isinstance(layers, dict):
        return {}
    masks = {}
    for name in names:
        layer = layers.get(name)
        if not isinstance(layer, dict) or not layer.get("file"):
            continue
        file_name = str(layer["file"])
        if not _is_plain_file_name(file_name):
            raise ValueError(f"The {name} segmentation file must be a file name, not a path.")
        path = Path(str(workspace) + ".data") / file_name
        if not path.is_file():
            raise FileNotFoundError(f"The {name} segmentation file was not found.\n{path}")
        mask = _read_mha_mask(path, shape)
        if mask.any():
            masks[name] = mask
    return masks


def _registration_template(image, spacing: float, origin, mask: np.ndarray | None) -> dict:
    """Reference patch and its ROI weights, centered on the reference image center.

    The patch is centered on the image center (the rotation center used when
    the BBs are transferred) and is just large enough to hold the ROI at any
    rotation, so rotating the patch never clips the ROI.
    """
    spacing_xy = (spacing, spacing)
    if mask is None:
        half = float(np.round(CENTRAL_MM / 2.0 / spacing)) * spacing
        template = _sample(image, spacing_xy, origin, half, spacing)
        return {
            "template": template,
            "weights": np.ones_like(template),
            "half_mm": half,
            "roi": f"central {CENTRAL_MM / 10:g} cm square",
        }
    rows, cols = np.nonzero(mask)
    ox, oy = origin
    cx, cy = image_center(image.shape, origin, spacing_xy)
    # Farthest ROI pixel corner from the image center.
    xs = ox + cols * spacing - cx
    ys = oy + rows * spacing - cy
    half = float(np.max(np.hypot(np.abs(xs) + spacing / 2.0, np.abs(ys) + spacing / 2.0))) + spacing
    # Whole number of steps, so the patch and the search area share one grid
    # (see _register); a half-step offset biases the angle search.
    half = float(np.ceil(half / spacing)) * spacing
    template = _sample(image, spacing_xy, origin, half, spacing)
    weights = _sample(mask.astype(np.float64), spacing_xy, origin, half, spacing, cval=0.0)
    weights = (weights >= 0.5).astype(np.float64)
    return {"template": template, "weights": weights, "half_mm": half, "roi": f"{REGISTRATION_LAYER} segmentation"}


def _reference_points(workspace: dict, required: tuple[str, ...] = BB_NAMES) -> dict:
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
        if name not in required:
            hits = [
                rect_name
                for rect_name, rect in rects.items()
                if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]
            ]
            name = hits[0] if len(hits) == 1 else ""
        if name in required:
            points[name] = {"x": float(x), "y": float(y)}
    missing = [name for name in required if name not in points]
    if missing:
        raise ValueError("The reference workspace is missing BB positions: " + ", ".join(missing))
    return points


def _highpass(image, spacing, highpass_mm: float | None) -> np.ndarray:
    """Image minus its Gaussian-smoothed copy (sigma ``highpass_mm``), or the
    image unchanged when ``highpass_mm`` is not set."""
    values = np.asarray(image, dtype=np.float64)
    if not highpass_mm:
        return values
    from scipy.ndimage import gaussian_filter

    sx, sy = spacing
    return values - gaussian_filter(values, sigma=(highpass_mm / sy, highpass_mm / sx), mode="nearest")


def _load_reference(
    config_path: Path,
    required: tuple[str, ...] = BB_NAMES,
    highpass_mm: float | None = None,
) -> dict:
    """Baseline image, REG template, and the marked points named in ``required``.

    Shared with other phantoms that register to a baseline case (for example
    JawCalBBMV10x10, which only needs CTR). With ``highpass_mm`` the
    registration compares high-pass filtered images, so smooth dose gradients
    and nearby field edges do not drive the match.
    """
    workspace = reference_workspace_path(config_path)
    if not workspace.is_file():
        raise FileNotFoundError(
            "Jaw calibration reference was not found.\n"
            f"Expected {workspace} next to {config_path.name}."
        )
    data_dir = Path(str(workspace) + ".data")
    signature = (workspace.stat().st_mtime_ns,) + tuple(
        (item.name, item.stat().st_mtime_ns) for item in sorted(data_dir.glob("*")) if item.is_file()
    ) if data_dir.is_dir() else (workspace.stat().st_mtime_ns,)
    key = (str(workspace), tuple(required), highpass_mm)
    cached = _REFERENCE.get(key)
    if cached is not None and cached["signature"] == signature:
        return cached
    document = json.loads(workspace.read_text(encoding="utf-8"))
    image, spacing, origin = _read_reference_image(workspace)
    mask = _registration_mask(workspace, document, image.shape)
    record = {
        "image": image,
        "point_masks": _point_masks(workspace, document, image.shape, required),
        "spacing": spacing,
        "origin": origin,
        "points": _reference_points(document, required),
        **_registration_template(_highpass(image, (spacing, spacing), highpass_mm), spacing, origin, mask),
        "highpass_mm": highpass_mm,
        "signature": signature,
    }
    _REFERENCE[key] = record
    return record


def _sample(image, spacing, origin, half_mm: float, step: float, cval: float | None = None) -> np.ndarray:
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
        cval=float(np.median(image)) if cval is None else float(cval),
    )


def _masked_ncc(search: np.ndarray, template: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Normalized cross-correlation of ``template`` over ``search``, counting
    only the template pixels where ``weights`` is 1. Same output shape as
    ``skimage.feature.match_template`` (valid positions only)."""
    from scipy.signal import fftconvolve

    count = float(weights.sum())
    if count < 2:
        raise ValueError("The registration ROI has too few pixels.")
    mean_t = float((template * weights).sum() / count)
    centered = (template - mean_t) * weights
    norm_t = float(np.sqrt((centered**2).sum()))

    def correlate(a, kernel):
        return fftconvolve(a, kernel[::-1, ::-1], mode="valid")

    # Remove the search mean first so the sums of squares stay well conditioned.
    search = search - float(np.mean(search))
    numerator = correlate(search, centered)
    window_sum = correlate(search, weights)
    window_sq = correlate(search**2, weights)
    variance = np.maximum(window_sq - window_sum**2 / count, 0.0)
    denominator = norm_t * np.sqrt(variance)
    score = np.full(numerator.shape, -1.0)
    ok = denominator > 1e-9 * max(norm_t, 1.0)
    score[ok] = numerator[ok] / denominator[ok]
    return score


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


def _best_shift(search: np.ndarray, template: np.ndarray, weights: np.ndarray, angle: float, rotate):
    # Rotate the patch and its ROI together about the patch center.
    rotated = rotate(template, angle, reshape=False, order=1, cval=float(np.median(template)))
    rotated_weights = rotate(weights, angle, reshape=False, order=1, cval=0.0)
    rotated_weights = (rotated_weights >= 0.5).astype(np.float64)
    score = _masked_ncc(search, rotated, rotated_weights)
    row, col, peak = _subpixel_peak(score)
    return peak, row, col


def _register(image, spacing, origin, reference: dict) -> tuple[float, float, float]:
    """Rigid pose of the reference registration ROI on this image.

    The similarity is normalized cross-correlation over the ROI pixels only
    (the baseline's REG segmentation). The returned angle is the
    ``scipy.ndimage.rotate`` angle. A positive value is the opposite of a
    counter-clockwise point rotation.
    """
    from scipy.ndimage import rotate

    template = reference["template"]
    weights = reference["weights"]
    roi = reference["roi"]
    step = float(reference["spacing"])
    # The margin is a whole number of steps so search and template samples
    # line up exactly at zero shift.
    margin = float(np.round(SEARCH_MARGIN_MM / step)) * step
    image = _highpass(image, spacing, reference.get("highpass_mm"))
    search = _sample(image, spacing, origin, reference["half_mm"] + margin, step)
    if search.shape[0] <= template.shape[0] or search.shape[1] <= template.shape[1]:
        raise ValueError(f"The image does not cover the registration area ({roi}).")
    best = None
    for angle in np.linspace(-MAX_ANGLE_DEG, MAX_ANGLE_DEG, 21):
        peak, row, col = _best_shift(search, template, weights, float(angle), rotate)
        if best is None or peak > best[0]:
            best = (peak, float(angle), row, col)
    peak, angle, row, col = best
    for candidate in np.linspace(angle - 0.4, angle + 0.4, 17):
        trial, trial_row, trial_col = _best_shift(search, template, weights, float(candidate), rotate)
        if trial > peak:
            peak, angle, row, col = trial, float(candidate), trial_row, trial_col
    half = (search.shape[0] - template.shape[0]) / 2.0
    tx = (col - half) * step
    ty = (row - half) * step
    if abs(tx) >= margin - 0.5 or abs(ty) >= margin - 0.5:
        raise ValueError(f"The registration area ({roi}) moved outside the search range.")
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


def _refine_points(
    image, spacing, origin, reference: dict, angle: float, tx: float, ty: float, search_mm: float, names=None
) -> dict:
    """Per-BB translation on top of the rigid fusion.

    For each point with a baseline segmentation, the current image is
    resampled onto the baseline grid around that segmentation through the
    rigid transform, and the translation with the best normalized
    cross-correlation over the segmentation pixels is found (whole pixels,
    then a parabolic sub-pixel peak). The point moves by that translation in
    the baseline frame and is then carried over with the rigid transform.
    Returns {name: {"x", "y", "shift_x", "shift_y", "ncc"}}; points without a
    segmentation, or not in ``names`` (all points when None), get the rigid
    position and None for the shift.
    """
    from scipy.ndimage import map_coordinates

    base = reference["image"]
    step = float(reference["spacing"])
    rox, roy = reference["origin"]
    ref_center = image_center(base.shape, reference["origin"], (step, step))
    current_center = image_center(image.shape, origin, spacing)
    rigid = _transfer_points(reference["points"], angle, tx, ty, ref_center, current_center)
    sx, sy = spacing
    ox, oy = origin
    current = np.asarray(image, dtype=np.float64)
    fill = float(np.median(current))
    margin = max(1, int(np.ceil(search_mm / step)))
    rad = np.deg2rad(-angle)
    ca, sa = np.cos(rad), np.sin(rad)
    refined = {}
    for name, point in reference["points"].items():
        mask = reference.get("point_masks", {}).get(name)
        if mask is None or (names is not None and name not in names):
            refined[name] = dict(rigid[name], shift_x=None, shift_y=None, ncc=None)
            continue
        rows, cols = np.nonzero(mask)
        r0, r1, c0, c1 = rows.min(), rows.max(), cols.min(), cols.max()
        template = base[r0 : r1 + 1, c0 : c1 + 1]
        weights = mask[r0 : r1 + 1, c0 : c1 + 1].astype(np.float64)
        grid_rows, grid_cols = np.meshgrid(
            np.arange(r0 - margin, r1 + margin + 1), np.arange(c0 - margin, c1 + margin + 1), indexing="ij"
        )
        dx = rox + grid_cols * step - ref_center[0]
        dy = roy + grid_rows * step - ref_center[1]
        qx = current_center[0] + ca * dx - sa * dy + tx
        qy = current_center[1] + sa * dx + ca * dy + ty
        search = map_coordinates(current, [(qy - oy) / sy, (qx - ox) / sx], order=1, cval=fill)
        score = _masked_ncc(search, template, weights)
        row, col, peak = _subpixel_peak(score)
        if min(row, col) < 0.5 or max(row, col) > 2 * margin - 0.5:
            raise ValueError(
                f"BB {name} moved more than {search_mm:g} mm from the rigid fusion "
                "(local_search_mm); check the setup or the baseline case."
            )
        shift_x = (col - margin) * step
        shift_y = (row - margin) * step
        moved = _transfer_points(
            {name: {"x": point["x"] + shift_x, "y": point["y"] + shift_y}},
            angle, tx, ty, ref_center, current_center,
        )[name]
        refined[name] = dict(moved, shift_x=float(shift_x), shift_y=float(shift_y), ncc=float(peak))
    return refined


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
    analysis_type: str = ANALYSIS_TYPE,
    default_side_mm: float = DEFAULT_SIDE_MM,
    refine_names=None,
) -> dict:
    """Find the five BB centers, the outer square sides, and the center offset.

    ``analysis_type``, ``default_side_mm`` and ``refine_names`` (the BBs that
    get the per-BB adjustment; all when None) let JawCalBBkV reuse this.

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
    nominal_side = _number(settings, "nominal_side_mm", default_side_mm)
    if nominal_side <= 0:
        raise ValueError("The nominal square side must be positive.")
    side_tolerance = _number(settings, "side_tolerance_mm", DEFAULT_SIDE_TOLERANCE_MM)
    center_tolerance = _number(settings, "center_tolerance_mm", DEFAULT_CENTER_TOLERANCE_MM)
    if side_tolerance < 0 or center_tolerance < 0:
        raise ValueError("Tolerances must not be negative.")
    local_search = _number(settings, "local_search_mm", DEFAULT_LOCAL_SEARCH_MM)
    if local_search <= 0:
        raise ValueError("local_search_mm must be positive.")
    spacing_xy = (sx, sy)
    reference = _load_reference(config_path or reference_config_path(phantom=analysis_type))
    angle, tx, ty = _register(image, spacing_xy, origin, reference)
    ref_origin = reference["origin"]
    ref_center = image_center(
        reference["image"].shape,
        ref_origin,
        (reference["spacing"], reference["spacing"]),
    )
    current_center = image_center(image.shape, origin, spacing_xy)
    rigid_centers = _transfer_points(reference["points"], angle, tx, ty, ref_center, current_center)
    refined = _refine_points(image, spacing_xy, origin, reference, angle, tx, ty, local_search, refine_names)
    centers = {name: {"x": item["x"], "y": item["y"]} for name, item in refined.items()}
    local = {
        name: {"x": item["shift_x"], "y": item["shift_y"], "ncc": item["ncc"]}
        for name, item in refined.items()
        if item["shift_x"] is not None
    }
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
    side_status = {key: _status(abs(value) <= side_tolerance) for key, value in differences.items()}
    center_status = _status(offset["magnitude"] <= center_tolerance)
    overall = _status(all(value == "PASS" for value in side_status.values()) and center_status == "PASS")
    return {
        "analysis_type": analysis_type,
        "registration_roi": reference["roi"],
        "registration": {"angle_deg": -angle, "shift_x_mm": tx, "shift_y_mm": ty},
        "local_search_mm": local_search,
        "local_shifts_mm": local,
        "rigid_centers_mm": rigid_centers,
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
        "side_tolerance_mm": side_tolerance,
        "center_tolerance_mm": center_tolerance,
        "side_passed": side_status,
        "center_offset_passed": center_status,
        "passed": overall,
    }


def _status(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def pass_fail_rows(result: dict) -> list[dict]:
    """Pass/fail checks for the case page: each side and the center BB offset."""
    rows = []
    differences = result.get("side_differences_mm") or {}
    lengths = result.get("outer_distances_mm") or {}
    statuses = result.get("side_passed") or {}
    nominal = result.get("nominal_side_mm", DEFAULT_SIDE_MM)
    side_tol = result.get("side_tolerance_mm")
    center_tol = result.get("center_tolerance_mm")
    if side_tol is None or center_tol is None:
        return []
    for key, length in lengths.items():
        if key not in statuses or key not in differences:
            continue
        rows.append(
            {
                "field": f"side_{key.replace('-', '_').lower()}",
                "label": f"Side {key} (mm)",
                "value": round(float(length), 2),
                "limit": f"{float(nominal):g} ± {float(side_tol):g}",
                "passed": statuses[key] == "PASS",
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
    kind = str(result.get("analysis_type") or ANALYSIS_TYPE)
    lines = [_TITLES.get(kind, _TITLES[ANALYSIS_TYPE])[0]]
    if source:
        lines.append(f"File: {source}")
    lines.append(f"Source to phantom: {result['spd_mm']:.0f} mm")
    lines.append(f"Source to imager: {result['sid_mm']:.0f} mm")
    lines.append("BB centers (mm):")
    for name in BB_NAMES:
        center = result["centers_mm"][name]
        lines.append(f"  {name}: ({center['x']:.2f}, {center['y']:.2f})")
    local = result.get("local_shifts_mm") or {}
    if local:
        lines.append("Per-BB adjustment from the rigid fusion (mm, baseline frame), NCC:")
        for name in BB_NAMES:
            if name in local:
                item = local[name]
                lines.append(f"  {name}: ({item['x']:+.2f}, {item['y']:+.2f})    NCC {item['ncc']:.3f}")
            else:
                lines.append(f"  {name}: none (rigid fusion only)")
    nominal = result["nominal_side_mm"]
    side_tol = result.get("side_tolerance_mm")
    tolerance = f", tolerance ±{side_tol:.2f} mm" if side_tol is not None else ""
    lines.append(f"Outer BB square, nominal side {nominal:.2f} mm{tolerance}:")
    differences = result["side_differences_mm"]
    statuses = result.get("side_passed") or {}
    for key, length in result["outer_distances_mm"].items():
        status = f"    {statuses[key]}" if key in statuses else ""
        lines.append(f"  {key}: {length:.2f}    difference {differences[key]:+.2f}{status}")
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
    lines.append(f"Image center (mm): ({center['x']:.2f}, {center['y']:.2f})")
    lines.append(f"Center BB (mm): ({ctr['x']:.2f}, {ctr['y']:.2f})")
    if "center_offset_passed" in result:
        center_tol = result.get("center_tolerance_mm")
        lines.append(
            f"Center BB offset {offset['magnitude']:.2f} mm, tolerance {center_tol:.2f} mm: "
            f"{result['center_offset_passed']}"
        )
    if "passed" in result:
        lines.append(f"Overall: {result['passed']}")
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
        # Row 0 (gantry / head side) on top, the usual clinical orientation.
        origin="upper",
        vmin=0,
        vmax=255,
        extent=(-sx / 2, (width - 0.5) * sx, (height - 0.5) * sy, -sy / 2),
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
    title = f"Center BB offset   X {offset['x']:+.2f} mm    Y {offset['y']:+.2f} mm"
    if "passed" in result:
        title += f"    {result['passed']}"
    ax.set_title(title, color="black" if result.get("passed", "PASS") == "PASS" else "#c00000")
    fig.tight_layout()
    from io import BytesIO

    buffer = BytesIO()
    fig.savefig(buffer, format="png", dpi=110)
    plt.close(fig)
    return buffer.getvalue()


class _Report:
    common_name = "Jaw Calibration BB MV Open"

    def __init__(self, lines: list[str], png: bytes, source: str, common_name: str | None = None):
        if common_name:
            self.common_name = common_name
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
    return run_jawcal_analysis(device_id, input_file, output_dir, config, notes, metadata, log_message)


def run_jawcal_analysis(
    device_id,
    input_file,
    output_dir,
    config,
    notes,
    metadata,
    log_message,
    analysis_type: str = ANALYSIS_TYPE,
    default_side_mm: float = DEFAULT_SIDE_MM,
    refine_names=None,
):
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
    config_path = reference_config_path(device_id, analysis_type)
    log_message("Running analysis...")
    result = analyze_image(
        image,
        spacing,
        params,
        config_path=config_path,
        analysis_type=analysis_type,
        default_side_mm=default_side_mm,
        refine_names=refine_names,
    )
    lines = result_lines(result, source=str(input_file))
    for line in lines:
        log_message(line)
    png = _render_png(image, _spacing(spacing), result)
    png_path = output / "analyzed_image.png"
    png_path.write_bytes(png)
    log_message(f"saving image: {png_path}")
    report = _Report(lines, png, str(input_file), _TITLES.get(analysis_type, _TITLES[ANALYSIS_TYPE])[1])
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
