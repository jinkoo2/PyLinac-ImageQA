"""Fill machine, site, operator, date, and phantom from a parsed series."""

from __future__ import annotations

import re

from .cases import ImageCase
from .dicom_scan import person_name

_ALIASES = (
    ("las vegas", "LasVegas"),
    ("lasvegas", "LasVegas"),
    ("leeds", "LeedsTOR"),
    ("qc-kv", "QCkV"),
    ("qc kv", "QCkV"),
    ("qckv", "QCkV"),
    ("qc-3", "QC3"),
    ("qc3", "QC3"),
    ("fc-2", "FC2MV"),
    ("fc2", "FC2MV"),
    ("catphan", "CatPhan"),
)


class MatchError(Exception):
    pass


def _norm(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _same_serial(found: str, expected: str) -> bool:
    left, right = _norm(found), _norm(expected)
    if not left or not right:
        return False
    if left == right:
        return True
    if len(right) >= 5 and left.endswith(right):
        return True
    if len(left) >= 5 and right.endswith(left):
        return True
    return False


def _station_match(station: str, machine: dict) -> bool:
    found = _norm(station)
    if not found:
        return False
    names = [machine.get("id"), machine.get("name"), *(machine.get("station_names") or [])]
    return any(_norm(name) == found for name in names)


def guess_phantom(text: str, dim: int, phantoms: list[dict]) -> str:
    choices = [item for item in phantoms if int(item.get("dim") or 2) == int(dim)]
    if len(choices) == 1:
        return str(choices[0].get("id") or "")
    lowered = str(text or "").lower()
    compact = re.sub(r"[^a-z0-9]", "", lowered)
    ids = {str(item.get("id") or "") for item in choices}
    for needle, phantom_id in _ALIASES:
        if phantom_id not in ids:
            continue
        if needle in lowered or re.sub(r"[^a-z0-9]", "", needle) in compact:
            return phantom_id
    return ""


def _names(machines: list[dict]) -> str:
    return ", ".join(str(machine.get("name") or machine.get("id")) for machine in machines)


def resolve_case(series: dict, settings: dict) -> ImageCase:
    machines = list(settings.get("Machines") or [])
    station = str(series.get("station") or "")
    serial = str(series.get("serial") or "")
    serial_hits = [machine for machine in machines if _same_serial(serial, machine.get("serial", ""))]
    station_hits = [machine for machine in machines if _station_match(station, machine)]
    if len(serial_hits) > 1:
        raise MatchError(
            "More than one machine has this serial "
            f"{serial or '(empty)'}: {_names(serial_hits)}."
        )
    if len(serial_hits) == 1:
        machine = serial_hits[0]
    elif len(station_hits) == 1:
        machine = station_hits[0]
    elif len(station_hits) > 1:
        raise MatchError(
            "More than one machine matches "
            f"StationName {station or '(empty)'}: {_names(station_hits)}."
        )
    else:
        raise MatchError(
            "No machine matches this image.\n"
            f"StationName: {station or '(empty)'}\n"
            f"DeviceSerialNumber: {serial or '(empty)'}\n"
            "Add the station name or serial in Settings."
        )
    dim = 3 if int(series.get("dim") or 2) == 3 else 2
    text = " ".join(
        str(series.get(key) or "")
        for key in ("description", "protocol", "study_description")
    )
    phantoms = list(settings.get("Phantoms") or [])
    chosen = str(series.get("phantom") or "")
    valid = {
        str(item.get("id") or "")
        for item in phantoms
        if int(item.get("dim") or 2) == dim and item.get("id")
    }
    phantom = chosen if chosen in valid else guess_phantom(text, dim, phantoms)
    return ImageCase(
        site=str(machine.get("site") or ""),
        device=str(machine.get("id") or ""),
        device_name=str(machine.get("name") or machine.get("id") or ""),
        phantom=phantom,
        dim=dim,
        performed_by=person_name(series.get("operator")),
        performed_date=str(series.get("date") or ""),
        performed_time=str(series.get("time") or ""),
        station=station,
        serial=serial,
        modality=str(series.get("modality") or ""),
        description=str(series.get("description") or ""),
        source_folder=str(series.get("source_folder") or ""),
        files=list(series.get("files") or []),
        status="new",
    )
