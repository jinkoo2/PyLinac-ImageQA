"""Saved parse results for case folders whose DICOM files do not change."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

def parse_cache_file(folder: str | Path, machine_id: str) -> Path:
    """One cache file per machine, stored beside the output folder."""
    return Path(folder) / f"parse_cache.{_machine_key(machine_id)}.json"


def _machine_key(machine_id: str) -> str:
    text = str(machine_id or "").strip().lower()
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in text).strip("_")
    return cleaned or "device"


def _key(import_root: str | Path, folder_name: str) -> str:
    root = os.path.normcase(os.path.normpath(str(import_root)))
    return f"{root}|{folder_name}"


class ParseCache:
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self._records: dict[str, dict] = {}
        self._changed: dict[str, dict] = {}

    def load(self) -> None:
        self._records = {}
        self._changed = {}
        if self.path is None or not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict):
            self._records = {str(key): value for key, value in data.items() if isinstance(value, dict)}

    def lookup(self, import_root: str | Path, folder_name: str, names: list[str]) -> list[dict] | None:
        record = self._records.get(_key(import_root, folder_name))
        if not record or list(record.get("files") or []) != list(names):
            return None
        series = record.get("series")
        if not isinstance(series, list):
            return None
        return copy.deepcopy(series)

    def put(self, import_root: str | Path, folder_name: str, names: list[str], series: list[dict]) -> None:
        record = {"files": list(names), "series": copy.deepcopy(series)}
        key = _key(import_root, folder_name)
        self._records[key] = record
        self._changed[key] = record

    def clear(self) -> bool:
        """Delete the saved parse results. The next parse reads every case folder."""
        self._records = {}
        self._changed = {}
        if self.path is None or not self.path.is_file():
            return False
        self.path.unlink()
        return True

    def save(self) -> None:
        if self.path is None or not self._changed:
            return
        current: dict = {}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                loaded = {}
            if isinstance(loaded, dict):
                current = loaded
        current.update(self._changed)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)
        self._changed = {}
