"""Open a 3D case in Image Labeler 3D."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pydicom

PROJECT_NAME = "vtk_image_labeler_3d.project.json"
VIEWER_DIR = "_viewer"


def viewer_executable(settings: dict) -> str:
    explicit = str(settings.get("ImageLabeler3D") or "").strip()
    if explicit:
        return explicit
    from .settings import LABELER_3D, labeler_executable

    return labeler_executable(LABELER_3D)


def launch_viewer(settings: dict, files: list[str], folder: Path | None = None) -> subprocess.Popen:
    """Write a project the labeler can open, then start ImageLabeler3D."""
    exe = Path(viewer_executable(settings))
    if not exe.is_file():
        raise FileNotFoundError(
            "Image Labeler 3D was not found.\n"
            "Click View Image and select ImageLabeler3D.exe."
        )
    paths = [path for path in files if Path(path).is_file()]
    if not paths:
        raise FileNotFoundError("No DICOM file is available for this case.")
    project = prepare_project(paths, folder)
    return subprocess.Popen([str(exe), "--project", str(project)])


def prepare_project(files: list[str], folder: Path | None = None) -> Path:
    """Return a project JSON whose image is a MetaImage volume of the series."""
    dest = _viewer_dir(files, folder)
    project = dest / PROJECT_NAME
    signature = _signature(files)
    stamp = dest / "sources.txt"
    volume = dest / "volume.mhd"
    if stamp.is_file() and project.is_file() and volume.is_file() and stamp.read_text(encoding="utf-8") == signature:
        return project
    level, width = _write_volume(files, dest)
    payload = {
        "kind": "vtk_image_labeler_3d_project",
        "image": "volume.mhd",
        "window_settings": {"level": level, "width": width},
        "segmentations": [],
    }
    project.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    stamp.write_text(signature, encoding="utf-8")
    return project


def _viewer_dir(files: list[str], folder: Path | None) -> Path:
    if folder is not None:
        root = Path(folder)
    else:
        root = Path(files[0]).parent
    dest = root / VIEWER_DIR
    dest.mkdir(parents=True, exist_ok=True)
    return dest


def _signature(files: list[str]) -> str:
    lines = []
    for item in files:
        path = Path(item)
        stat = path.stat()
        lines.append(f"{stat.st_mtime_ns} {stat.st_size} {path}")
    return "\n".join(lines)


def _write_volume(files: list[str], dest: Path) -> tuple[float, float]:
    datasets = _sorted_datasets(files)
    slices = []
    for dataset in datasets:
        slices.extend(_rescaled_frames(dataset))
    if len({image.shape for image in slices}) != 1:
        raise ValueError("The slices do not all have the same size.")
    volume = np.stack(slices, axis=0).astype(np.float32, copy=False)
    spacing, origin, direction = _geometry(datasets)
    raw_name = "volume.raw"
    volume.tofile(dest / raw_name)
    header = [
        "ObjectType = Image",
        "NDims = 3",
        "BinaryData = True",
        "BinaryDataByteOrderMSB = False",
        "CompressedData = False",
        f"TransformMatrix = {' '.join(f'{value:.8g}' for value in direction)}",
        f"Offset = {' '.join(f'{value:.8g}' for value in origin)}",
        "CenterOfRotation = 0 0 0",
        f"ElementSpacing = {' '.join(f'{value:.8g}' for value in spacing)}",
        f"DimSize = {volume.shape[2]} {volume.shape[1]} {volume.shape[0]}",
        "ElementType = MET_FLOAT",
        f"ElementDataFile = {raw_name}",
        "",
    ]
    (dest / "volume.mhd").write_text("\n".join(header), encoding="utf-8")
    middle = volume[volume.shape[0] // 2]
    low, high = np.percentile(middle, [0.5, 99.5])
    low = float(low)
    high = float(high)
    if high <= low:
        high = low + 1.0
    return (low + high) / 2.0, high - low


def _sorted_datasets(files: list[str]) -> list:
    rows = []
    for item in files:
        dataset = pydicom.dcmread(str(item))
        rows.append((_slice_key(dataset), dataset))
    rows.sort(key=lambda item: item[0])
    if not rows:
        raise FileNotFoundError("No DICOM file is available for this case.")
    return [dataset for _key, dataset in rows]


def _slice_key(dataset) -> float:
    position = _floats(getattr(dataset, "ImagePositionPatient", None), 3)
    normal = _slice_normal(dataset)
    if position and normal:
        return sum(position[index] * normal[index] for index in range(3))
    try:
        return float(getattr(dataset, "InstanceNumber", 0) or 0)
    except (TypeError, ValueError):
        return 0.0


def _slice_normal(dataset) -> tuple[float, float, float] | None:
    orientation = _floats(getattr(dataset, "ImageOrientationPatient", None), 6)
    if not orientation:
        return None
    row = orientation[:3]
    column = orientation[3:]
    normal = (
        row[1] * column[2] - row[2] * column[1],
        row[2] * column[0] - row[0] * column[2],
        row[0] * column[1] - row[1] * column[0],
    )
    length = sum(value * value for value in normal) ** 0.5
    if length == 0:
        return None
    return tuple(value / length for value in normal)


def _geometry(datasets: list) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, ...]]:
    first = datasets[0]
    pixel_spacing = _floats(getattr(first, "PixelSpacing", None), 2) or [1.0, 1.0]
    column_spacing = pixel_spacing[1]
    row_spacing = pixel_spacing[0]
    origin = tuple(_floats(getattr(first, "ImagePositionPatient", None), 3) or [0.0, 0.0, 0.0])
    orientation = _floats(getattr(first, "ImageOrientationPatient", None), 6) or [1, 0, 0, 0, 1, 0]
    row = orientation[:3]
    column = orientation[3:]
    normal = _slice_normal(first) or (0.0, 0.0, 1.0)
    if len(datasets) > 1:
        start = _floats(getattr(first, "ImagePositionPatient", None), 3)
        end = _floats(getattr(datasets[1], "ImagePositionPatient", None), 3)
        if start and end:
            step = abs(sum((end[index] - start[index]) * normal[index] for index in range(3)))
        else:
            step = 0.0
    else:
        step = 0.0
    if step <= 0:
        thickness = _floats([getattr(first, "SliceThickness", None)], 1)
        step = thickness[0] if thickness and thickness[0] > 0 else 1.0
    direction = (
        row[0], column[0], normal[0],
        row[1], column[1], normal[1],
        row[2], column[2], normal[2],
    )
    return (column_spacing, row_spacing, step), origin, direction


def _rescaled_frames(dataset) -> list[np.ndarray]:
    pixels = np.asarray(dataset.pixel_array, dtype=np.float32)
    frames = [pixels] if pixels.ndim == 2 else [np.asarray(frame) for frame in pixels]
    slope = _one(getattr(dataset, "RescaleSlope", 1))
    intercept = _one(getattr(dataset, "RescaleIntercept", 0))
    scaled = []
    for frame in frames:
        if frame.ndim != 2:
            raise ValueError("A slice is not a 2D image.")
        scaled.append(frame * slope + intercept)
    return scaled


def _one(value) -> float:
    parsed = _floats([value], 1)
    return parsed[0] if parsed else 0.0


def _floats(value, count: int) -> list[float] | None:
    if value is None or value == "":
        return None
    try:
        values = [float(item) for item in value]
    except (TypeError, ValueError):
        try:
            values = [float(value)]
        except (TypeError, ValueError):
            return None
    if len(values) < count:
        return None
    return values[:count]
