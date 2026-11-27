"""Local index of cases in the output folder.

Open Case reads this file immediately. A background refresh rewrites it after
checking folder timestamps, and reads case.json only when a folder changed.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .cases import ImageCase, case_sort_key, load_case
from .settings import canonical_phantom_id, project_root

INDEX_VERSION = 1
_LOCK = threading.Lock()
_RECORD_FIELDS = (
    "site",
    "device",
    "device_name",
    "phantom",
    "dim",
    "performed_by",
    "performed_date",
    "performed_time",
    "station",
    "serial",
    "modality",
    "description",
    "source_folder",
    "status",
)


def case_index_path() -> Path:
    return project_root() / "_case_index.json"


def folder_key(folder: Path | str) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(folder)))


def folder_signature(folder: Path) -> str:
    """Timestamp fingerprint. A match means the saved row is still current."""
    folder = Path(folder)
    names = ("case.json", "result.pdf", "result.txt", "result.json")
    parts = [str(_mtime_ns(folder))]
    parts.extend(str(_mtime_ns(folder / name)) for name in names)
    return ":".join(parts)


def cached_cases(output: Path | str, path: Path | None = None) -> list[ImageCase]:
    path = Path(path) if path else case_index_path()
    with _LOCK:
        data = _read(path)
    return _cases_from_entries(_entries_for(data, _output_key(output)))


def remember_case(case: ImageCase, output: Path | str, path: Path | None = None) -> None:
    if case.folder is None:
        return
    path = Path(path) if path else case_index_path()
    folder = Path(case.folder)
    record = {"signature": folder_signature(folder), "case": _record(case)}
    with _LOCK:
        data = _read(path)
        bucket = _bucket(data, output)
        bucket["entries"][folder_key(folder)] = record
        _write(path, data)


def forget_cases(output: Path | str, folders: list[Path], path: Path | None = None) -> None:
    """Drop these case folders from the saved Open Case list."""
    path = Path(path) if path else case_index_path()
    keys = {folder_key(folder) for folder in folders}
    with _LOCK:
        data = _read(path)
        bucket = _bucket(data, output)
        entries = bucket["entries"]
        for key in list(entries):
            if key in keys:
                del entries[key]
        _write(path, data)


def merge_cases(existing: list[ImageCase], updates: list[ImageCase]) -> list[ImageCase]:
    by_key: dict[str, ImageCase] = {}
    for case in existing:
        if case.folder is not None:
            by_key[folder_key(case.folder)] = case
    for case in updates:
        if case.folder is not None:
            by_key[folder_key(case.folder)] = case
    return _sorted(list(by_key.values()))


def refresh_index(
    output: Path | str,
    phantoms: list[dict],
    machines: list[dict] | None = None,
    path: Path | None = None,
    on_progress=None,
) -> list[ImageCase]:
    """Walk the output folder and update the local index. Unchanged folders are reused."""
    path = Path(path) if path else case_index_path()
    output_key = _output_key(output)
    machines = list(machines or [])
    with _LOCK:
        before = _read(path)
    entries = dict(_entries_for(before, output_key))
    found: dict[str, dict] = {}
    loaded = 0
    root = Path(output)
    if str(output).strip() and root.is_dir():
        try:
            groups = list(root.iterdir())
        except OSError:
            groups = []
        for group in groups:
            if not group.is_dir():
                continue
            try:
                children = list(group.iterdir())
            except OSError:
                continue
            for folder in children:
                if not folder.is_dir():
                    continue
                entry_key = folder_key(folder)
                try:
                    signature = folder_signature(folder)
                except OSError:
                    continue
                previous = entries.get(entry_key)
                if isinstance(previous, dict) and previous.get("signature") == signature:
                    found[entry_key] = previous
                    continue
                case = _load_listing(folder, phantoms, machines)
                found[entry_key] = {
                    "signature": signature,
                    "case": None if case is None else _record(case),
                }
                if case is None or on_progress is None:
                    continue
                loaded += 1
                if loaded == 1 or loaded % 20 == 0:
                    on_progress(_cases_from_entries(found))
    with _LOCK:
        data = _read(path)
        latest = _entries_for(data, output_key)
        for entry_key, entry in latest.items():
            if not isinstance(entry, dict):
                continue
            current = found.get(entry_key)
            if isinstance(current, dict) and current.get("signature") == entry.get("signature"):
                continue
            folder = Path(entry_key)
            try:
                if folder.is_dir() and entry.get("signature") == folder_signature(folder):
                    found[entry_key] = entry
            except OSError:
                continue
        for entry_key in list(found):
            if not Path(entry_key).is_dir():
                del found[entry_key]
        _set_entries(data, output_key, found)
        _write(path, data)
    return _cases_from_entries(found)


def _load_listing(folder: Path, phantoms: list[dict], machines: list[dict]) -> ImageCase | None:
    try:
        return load_case(folder, phantoms, machines, details=False)
    except (OSError, json.JSONDecodeError, UnicodeError, ValueError):
        return None


def _mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _output_key(output: Path | str) -> str:
    text = str(output).strip()
    if not text:
        return ""
    return os.path.normcase(os.path.abspath(text))


def _record(case: ImageCase) -> dict:
    data = case.to_dict()
    return {key: data[key] for key in _RECORD_FIELDS}


def _case_from_record(folder: str, data: dict) -> ImageCase:
    try:
        dim = int(data.get("dim") or 2)
    except (TypeError, ValueError):
        dim = 2
    return ImageCase(
        site=str(data.get("site") or ""),
        device=str(data.get("device") or ""),
        device_name=str(data.get("device_name") or ""),
        phantom=canonical_phantom_id(str(data.get("phantom") or "")),
        dim=3 if dim == 3 else 2,
        performed_by=str(data.get("performed_by") or ""),
        performed_date=str(data.get("performed_date") or ""),
        performed_time=str(data.get("performed_time") or ""),
        station=str(data.get("station") or ""),
        serial=str(data.get("serial") or ""),
        modality=str(data.get("modality") or ""),
        description=str(data.get("description") or ""),
        source_folder=str(data.get("source_folder") or ""),
        folder=Path(folder),
        status=str(data.get("status") or "new"),
    )


def _cases_from_entries(entries: dict) -> list[ImageCase]:
    cases: list[ImageCase] = []
    for folder, entry in entries.items():
        if not isinstance(entry, dict):
            continue
        data = entry.get("case")
        if not isinstance(data, dict):
            continue
        cases.append(_case_from_record(str(folder), data))
    return _sorted(cases)


def _sorted(cases: list[ImageCase]) -> list[ImageCase]:
    cases.sort(key=case_sort_key, reverse=True)
    return cases


def _empty() -> dict:
    return {"version": INDEX_VERSION, "outputs": {}}


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return _empty()
    if not isinstance(data, dict) or data.get("version") != INDEX_VERSION:
        return _empty()
    outputs = data.get("outputs")
    if not isinstance(outputs, dict):
        return _empty()
    return data


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _entries_for(data: dict, output_key: str) -> dict:
    if not output_key:
        return {}
    outputs = data.get("outputs")
    if not isinstance(outputs, dict):
        return {}
    bucket = outputs.get(output_key)
    if not isinstance(bucket, dict):
        return {}
    entries = bucket.get("entries")
    return entries if isinstance(entries, dict) else {}


def _bucket(data: dict, output: Path | str) -> dict:
    outputs = data.setdefault("outputs", {})
    key = _output_key(output)
    bucket = outputs.get(key)
    if not isinstance(bucket, dict):
        bucket = {"entries": {}}
        outputs[key] = bucket
    if not isinstance(bucket.get("entries"), dict):
        bucket["entries"] = {}
    return bucket


def _set_entries(data: dict, output_key: str, entries: dict) -> None:
    outputs = data.setdefault("outputs", {})
    outputs[output_key] = {"entries": entries}
