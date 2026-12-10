"""Remember a phantom choice for an acquisition setup.

Date, time, description, and the person who acquired the image change from one
acquisition to the next, so they are not part of the setup. File paths are not
either. The file count is, because the same setup repeats with the same number
of images.
"""

from __future__ import annotations

import json
from pathlib import Path

SELECTION_FILE = "phantom_selections.json"

_FIELDS = (
    "dim",
    "patient",
    "modality",
    "plan_file",
    "plan_name",
    "beam_name",
    "beam_number",
    "station",
    "file_count",
)


def acquisition_signature(series: dict) -> str:
    """Stable text for one acquisition setup. Date, time, description, and operator are omitted."""
    kind = "3" if int(series.get("dim") or 2) == 3 else "2"
    parts = [
        kind,
        series.get("patient") or "",
        series.get("modality") or "",
        series.get("plan_file") or "",
        series.get("plan_name") or "",
        series.get("beam_name") or "",
        series.get("beam_number") or "",
        series.get("station") or "",
        str(len(series.get("files") or [])),
    ]
    return "\n".join(str(part) for part in parts)


class PhantomMemory:
    def __init__(self, store: dict[str, str] | None = None):
        self._store = {str(key): str(value) for key, value in (store or {}).items() if value}

    def phantom_for(self, series: dict) -> str:
        return self._store.get(acquisition_signature(series), "")

    def remember(self, series: dict, phantom_id: str) -> None:
        key = acquisition_signature(series)
        phantom_id = str(phantom_id or "")
        if phantom_id:
            self._store[key] = phantom_id
            return
        self._store.pop(key, None)

    def to_dict(self) -> dict[str, str]:
        return dict(self._store)


def _record_from_signature(signature: str, phantom: str) -> dict:
    record = _fields_from_parts(signature.split("\n"))
    if record is not None:
        record["phantom"] = phantom
        if _signature_from_record(record) == signature:
            return record
    return {"signature": signature, "phantom": phantom}


def _fields_from_parts(parts: list[str]) -> dict | None:
    """Turn a setup key back into named fields.

    A value that itself contains a line break adds an extra segment. Those extra
    segments stay in the beam name, which is the field that has carried one.
    """
    if len(parts) < len(_FIELDS) or not str(parts[-1]).isdigit():
        return None
    beam_name = "\n".join(parts[5:-3])
    values = {
        "dim": parts[0],
        "patient": parts[1],
        "modality": parts[2],
        "plan_file": parts[3],
        "plan_name": parts[4],
        "beam_name": beam_name,
        "beam_number": parts[-3],
        "station": parts[-2],
        "file_count": parts[-1],
    }
    record = {}
    for field, value in values.items():
        if field in ("dim", "file_count") and str(value).isdigit():
            record[field] = int(value)
        else:
            record[field] = value
    return record


def _signature_from_record(record: dict) -> str:
    saved = record.get("signature")
    if isinstance(saved, str) and saved:
        return saved
    parts = []
    for field in _FIELDS:
        value = record.get(field, "")
        if field == "dim":
            parts.append("3" if int(value or 2) == 3 else "2")
        elif field == "file_count":
            parts.append(str(int(value or 0)) if str(value).strip().lstrip("-").isdigit() else str(value or ""))
        else:
            parts.append(str(value or ""))
    return "\n".join(parts)


def _store_from_records(records: list) -> dict[str, str]:
    store: dict[str, str] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        phantom = str(record.get("phantom") or "")
        if not phantom:
            continue
        store[_signature_from_record(record)] = phantom
    return store


def load_selections(raw: str) -> dict[str, str]:
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    if isinstance(data, list):
        return _store_from_records(data)
    if not isinstance(data, dict):
        return {}
    records = data.get("selections")
    if isinstance(records, list):
        return _store_from_records(records)
    return {str(key): str(value) for key, value in data.items() if isinstance(value, str) and value}


def dump_selections(store: dict[str, str]) -> str:
    records = [_record_from_signature(key, phantom) for key, phantom in sorted(store.items())]
    return json.dumps({"selections": records}, indent=2) + "\n"


def selection_file(folder: str | Path) -> Path:
    """Shared phantom map. ``folder`` is the output directory every user writes to."""
    return Path(folder) / SELECTION_FILE


def read_selection_file(path: str | Path) -> dict[str, str]:
    file_path = Path(path)
    if not file_path.is_file():
        return {}
    try:
        return load_selections(file_path.read_text(encoding="utf-8"))
    except OSError:
        return {}


def write_selection_file(path: str | Path, store: dict[str, str]) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = file_path.with_suffix(file_path.suffix + ".tmp")
    temporary.write_text(dump_selections(store), encoding="utf-8")
    temporary.replace(file_path)


def remember_in_file(path: str | Path, series: dict, phantom_id: str) -> PhantomMemory:
    """Reload the shared file, apply one choice, and write it back."""
    memory = PhantomMemory(read_selection_file(path))
    memory.remember(series, phantom_id)
    write_selection_file(path, memory.to_dict())
    return memory
