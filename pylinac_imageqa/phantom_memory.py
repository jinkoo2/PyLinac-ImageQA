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


def load_selections(raw: str) -> dict[str, str]:
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items() if value}


def dump_selections(store: dict[str, str]) -> str:
    return json.dumps(store, sort_keys=True)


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
    temporary.write_text(json.dumps(store, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(file_path)


def remember_in_file(path: str | Path, series: dict, phantom_id: str) -> PhantomMemory:
    """Reload the shared file, apply one choice, and write it back."""
    memory = PhantomMemory(read_selection_file(path))
    memory.remember(series, phantom_id)
    write_selection_file(path, memory.to_dict())
    return memory
