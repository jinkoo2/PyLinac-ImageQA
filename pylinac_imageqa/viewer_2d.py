"""Open a 2D case in Image Labeler 2D."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import numpy as np

PROJECT_NAME = "vtk_image_labeler_2d.project.json"
PROJECT_KIND = "vtk_image_labeler_2d_project"
VIEWER_DIR = "_viewer"
RESULT_DIR = "_result_view"
RESULT_NAME = "result_image.json"


def viewer_executable(settings: dict) -> str:
    explicit = str(settings.get("ImageLabeler2D") or "").strip()
    if explicit:
        return explicit
    from .settings import LABELER_2D, labeler_executable

    return labeler_executable(LABELER_2D)


def launch_viewer(settings: dict, files: list[str], folder: Path | None = None) -> subprocess.Popen:
    """Write a project the labeler can open, then start ImageLabeler2D."""
    exe = Path(viewer_executable(settings))
    if not exe.is_file():
        raise FileNotFoundError(
            "Image Labeler 2D was not found.\n"
            "Click View Image and select ImageLabeler2D.exe."
        )
    paths = [path for path in files if Path(path).is_file()]
    if not paths:
        raise FileNotFoundError("No DICOM file is available for this case.")
    project = prepare_project(paths, folder)
    return subprocess.Popen([str(exe), "--project", str(project)])


def launch_workspace(settings: dict, workspace: Path) -> subprocess.Popen:
    """Open a saved labeler workspace, including its rectangles and points."""
    exe = Path(viewer_executable(settings))
    if not exe.is_file():
        raise FileNotFoundError(
            "Image Labeler 2D was not found.\n"
            "Click View Image and select ImageLabeler2D.exe."
        )
    path = Path(workspace)
    if not path.is_file():
        raise FileNotFoundError(f"Result workspace was not found.\n{path}")
    return subprocess.Popen([str(exe), "--project", str(path)])


def prepare_result_workspace(image, spacing, points, rects, folder: Path, window: dict | None = None) -> Path:
    """Write a workspace the labeler opens with the image, rectangles, and points.

    The file is a saved workspace, not a project that only names a DICOM. A project
    loads the picture and skips the rectangles and points.
    """
    dest = Path(folder) / RESULT_DIR
    data_dir = dest / f"{RESULT_NAME}.data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _write_meta_image(image, spacing, data_dir / "input_image.mhd")
    payload = {
        "window_settings": dict(window or {"level": 0.0, "width": 1.0, "range_min": 0.0, "range_max": 1.0}),
        "segmentations": {},
        "points": list(points),
        "lines": [],
        "rects": list(rects),
    }
    project = dest / RESULT_NAME
    project.write_text(json.dumps(payload, indent=4) + "\n", encoding="utf-8")
    return project


def _write_meta_image(image, spacing, path: Path) -> None:
    """Uncompressed MetaImage. Origin is the first pixel, matching the BB coordinates."""
    values = np.asarray(image, dtype=np.float64)
    if values.ndim != 2:
        raise ValueError(f"Expected one 2D image, got shape {values.shape}.")
    height, width = values.shape
    sx = float(spacing[0])
    sy = float(spacing[1])
    raw_name = "input_image.raw"
    raw = np.ascontiguousarray(values, dtype="<f4")
    (path.parent / raw_name).write_bytes(raw.tobytes())
    header = "\n".join(
        [
            "ObjectType = Image",
            "NDims = 3",
            "BinaryData = True",
            "BinaryDataByteOrderMSB = False",
            "CompressedData = False",
            "TransformMatrix = 1 0 0 0 1 0 0 0 1",
            "Offset = 0 0 0",
            "CenterOfRotation = 0 0 0",
            "AnatomicalOrientation = RAI",
            f"ElementSpacing = {sx:.16g} {sy:.16g} 1",
            f"DimSize = {width} {height} 1",
            "ElementType = MET_FLOAT",
            f"ElementDataFile = {raw_name}",
            "",
        ]
    )
    path.write_text(header, encoding="utf-8")


def prepare_project(files: list[str], folder: Path | None = None) -> Path:
    """Return a project JSON that points at the 2D DICOM."""
    paths = [path for path in files if Path(path).is_file()]
    if not paths:
        raise FileNotFoundError("No DICOM file is available for this case.")
    image = Path(paths[0])
    dest = _viewer_dir(paths, folder)
    project = dest / PROJECT_NAME
    relative = _relative_image(image, dest)
    signature = _signature([str(image)])
    stamp = dest / "sources.txt"
    if stamp.is_file() and project.is_file() and stamp.read_text(encoding="utf-8") == signature:
        try:
            saved = json.loads(project.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved = {}
        if saved.get("kind") == PROJECT_KIND and saved.get("image") == relative:
            return project
    payload = {"kind": PROJECT_KIND, "image": relative}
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


def _relative_image(image: Path, dest: Path) -> str:
    try:
        relative = os.path.relpath(image, dest)
    except ValueError:
        return str(image)
    return Path(relative).as_posix()


def _signature(files: list[str]) -> str:
    lines = []
    for item in files:
        path = Path(item)
        stat = path.stat()
        lines.append(f"{stat.st_mtime_ns} {stat.st_size} {path}")
    return "\n".join(lines)
