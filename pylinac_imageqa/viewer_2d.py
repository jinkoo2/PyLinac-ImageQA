"""Open a 2D case in Image Labeler 2D."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

PROJECT_NAME = "vtk_image_labeler_2d.project.json"
PROJECT_KIND = "vtk_image_labeler_2d_project"
VIEWER_DIR = "_viewer"


def viewer_executable(settings: dict) -> str:
    return str(settings.get("ImageLabeler2D") or "").strip()


def launch_viewer(settings: dict, files: list[str], folder: Path | None = None) -> subprocess.Popen:
    """Write a project the labeler can open, then start ImageLabeler2D."""
    exe = Path(viewer_executable(settings))
    if not exe.is_file():
        raise FileNotFoundError(
            "Image Labeler 2D was not found.\n"
            "Set ImageLabeler2D in settings.json to ImageLabeler2D.exe."
        )
    paths = [path for path in files if Path(path).is_file()]
    if not paths:
        raise FileNotFoundError("No DICOM file is available for this case.")
    project = prepare_project(paths, folder)
    return subprocess.Popen([str(exe), "--project", str(project)])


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
