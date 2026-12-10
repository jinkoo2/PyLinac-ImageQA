"""Folder cleanup used by the import dialog."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

ARCHIVE_DIR = "_archived"


def _is_reparse_point(path: Path) -> bool:
    if path.is_symlink():
        return True
    if os.name != "nt":
        return False
    try:
        attributes = os.lstat(path).st_file_attributes
    except OSError:
        return True
    return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def find_empty_folders(folder: str | Path, progress=None) -> tuple[list[str], list[str]]:
    """Return empty directories under ``folder``. The folder itself is not included.

    A directory that contains only empty directories is included. Nothing is deleted.
    ``progress``, when given, is called with the number of directories examined.
    """
    root = Path(folder)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    found: list[str] = []
    errors: list[str] = []
    examined = 0

    def note() -> None:
        nonlocal examined
        examined += 1
        if progress is not None and (examined == 1 or examined % 25 == 0):
            progress(examined)

    def walk(directory: Path) -> bool:
        """Return True when ``directory`` is empty or contains only empty directories."""
        try:
            children = list(directory.iterdir())
        except OSError as exc:
            errors.append(f"{directory}: {exc}")
            return False
        empty = True
        for child in children:
            try:
                if _is_reparse_point(child) or not child.is_dir():
                    empty = False
                    continue
            except OSError as exc:
                errors.append(f"{child}: {exc}")
                empty = False
                continue
            if not walk(child):
                empty = False
        if directory == root:
            return empty
        note()
        if empty:
            found.append(str(directory))
        return empty

    walk(root)
    if progress is not None and examined and examined % 25:
        progress(examined)
    return found, errors


def delete_folders(paths: list[str]) -> tuple[int, list[str]]:
    """Delete the listed directories, deepest first. A directory that is not empty is left in place."""
    ordered = sorted((Path(path) for path in paths), key=lambda path: len(path.parts), reverse=True)
    removed = 0
    errors: list[str] = []
    for directory in ordered:
        try:
            if _is_reparse_point(directory):
                errors.append(f"{directory}: skipped a link")
                continue
            if not directory.exists():
                continue
            if not directory.is_dir():
                errors.append(f"{directory}: not a folder")
                continue
            if any(directory.iterdir()):
                errors.append(f"{directory}: folder is no longer empty")
                continue
            directory.rmdir()
            removed += 1
        except OSError as exc:
            errors.append(f"{directory}: {exc}")
    return removed, errors


def _under_root(root: Path, path: Path) -> bool:
    root_key = os.path.normcase(os.path.abspath(os.fspath(root)))
    key = os.path.normcase(os.path.abspath(os.fspath(path)))
    return key.startswith(root_key + os.sep)


def delete_import_files(root: str | Path, files: list[str]) -> tuple[list[str], list[str]]:
    """Delete image files that live inside ``root``.

    Returns the paths that are gone and any errors. A path outside ``root``, or a
    link, is reported and left in place. A file that is already missing counts as gone.
    """
    base = Path(root)
    removed: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    for name in files:
        path = Path(name)
        key = os.path.normcase(os.path.abspath(os.fspath(path)))
        if key in seen:
            continue
        seen.add(key)
        if not _under_root(base, path):
            errors.append(f"{path}: outside the import folder")
            continue
        if not path.exists():
            removed.append(str(path))
            continue
        if _is_reparse_point(path):
            errors.append(f"{path}: skipped a link")
            continue
        if not path.is_file():
            errors.append(f"{path}: not a file")
            continue
        try:
            path.unlink()
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            continue
        removed.append(str(path))
    return removed, errors


def archive_import_files(root: str | Path, files: list[str]) -> tuple[list[str], list[str]]:
    """Move image files to ``root/_archived/<case folder>/<file name>``.

    Returns the source paths that were moved and any errors. A file outside a
    direct case folder, a link, or a name already in the archive is left in place.
    An empty case folder is removed after its files move.
    """
    base = Path(root)
    root_key = os.path.normcase(os.path.abspath(os.fspath(base)))
    moved: list[str] = []
    errors: list[str] = []
    seen: set[str] = set()
    parents: set[Path] = set()
    for name in files:
        path = Path(name)
        key = os.path.normcase(os.path.abspath(os.fspath(path)))
        if key in seen:
            continue
        seen.add(key)
        parent_key = os.path.normcase(os.path.abspath(os.fspath(path.parent)))
        case_name = path.parent.name
        if os.path.dirname(parent_key) != root_key or not case_name or case_name == ARCHIVE_DIR:
            errors.append(f"{path}: outside a case folder")
            continue
        if not path.exists():
            errors.append(f"{path}: file was not found")
            continue
        if _is_reparse_point(path):
            errors.append(f"{path}: skipped a link")
            continue
        if not path.is_file():
            errors.append(f"{path}: not a file")
            continue
        dest = base / ARCHIVE_DIR / case_name / path.name
        if dest.exists():
            errors.append(f"{path.name}: already archived")
            continue
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(dest))
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            continue
        moved.append(str(path))
        parents.add(path.parent)
    for folder in parents:
        if not folder.is_dir() or _is_reparse_point(folder):
            continue
        try:
            if any(folder.iterdir()):
                continue
            folder.rmdir()
        except OSError as exc:
            errors.append(f"{folder}: {exc}")
    return moved, errors


def remove_empty_folders(folder: str | Path, progress=None) -> tuple[int, list[str]]:
    """Delete empty directories under ``folder``. The folder itself is kept."""
    found, errors = find_empty_folders(folder, progress=progress)
    removed, delete_errors = delete_folders(found)
    return removed, errors + delete_errors
