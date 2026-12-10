"""Read a folder of DICOM files into 2D and 3D series."""

from __future__ import annotations

import copy
import os
import re
from pathlib import Path

import pydicom

from .parse_cache import ParseCache
from .settings import compile_import_patterns

_SKIP_SUFFIXES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".txt",
    ".json",
    ".pdf",
    ".xml",
    ".html",
    ".htm",
    ".exe",
    ".dll",
    ".zip",
    ".7z",
    ".mha",
    ".nrrd",
    ".csv",
    ".log",
    ".py",
    ".md",
    ".ini",
    ".lnk",
}


# Structure sets, plans, and registrations are not images.
_NOT_AN_IMAGE = {"RTSTRUCT", "RTPLAN", "REG", "PR", "SR", "KO", "DOC"}
_NONIMAGE_PREFIXES = ("RS.", "RP.", "RD.")


def is_image_series(series: dict) -> bool:
    """True for an acquired 2D or 3D image.

    RT plans (RP), structure sets (RS), dose (RD), and non-DICOM files are not images.
    """
    modality = str((series or {}).get("modality") or "").strip().upper()
    if not modality or modality in _NOT_AN_IMAGE or modality == "RTDOSE":
        return False
    files = [Path(str(path)) for path in ((series or {}).get("files") or [])]
    if files and all(_nonimage_file(path) for path in files):
        return False
    return True


def _nonimage_file(path: Path) -> bool:
    name = path.name.upper()
    if name.startswith(_NONIMAGE_PREFIXES):
        return True
    return path.suffix.lower() in _SKIP_SUFFIXES


def image_dim(file_count: int, number_of_frames: int, modality: str = "") -> int:
    # Each RTIMAGE file is one acquired 2D image, even when several share a series.
    if str(modality or "").upper() == "RTIMAGE":
        return 2
    if file_count > 1 or number_of_frames > 1:
        return 3
    return 2


def dicom_date(value) -> str:
    digits = re.sub(r"\D", "", str(value or ""))[:8]
    if len(digits) != 8:
        return ""
    return f"{digits[0:4]}-{digits[4:6]}-{digits[6:8]}"


def replace_performed_year(performed_date: str, year: str) -> str:
    """Keep the saved month, day, and any extra parts. Use the DICOM year."""
    stored = str(performed_date or "").strip()
    digits = str(year or "").strip()
    parts = stored.split("-")
    if len(digits) != 4 or not digits.isdigit() or len(parts) < 3 or not parts[0].isdigit():
        return stored
    if parts[0] == digits:
        return stored
    return "-".join([digits, *parts[1:]])


def acquisition_date(path: Path) -> str:
    """Acquisition date from one DICOM file, as YYYY-MM-DD."""
    dataset = pydicom.dcmread(str(path), stop_before_pixels=True, force=True)
    day, _time = acquisition_stamp(dataset)
    return day


def dicom_time(value) -> str:
    digits = re.sub(r"\D", "", str(value or ""))[:6]
    if len(digits) < 2:
        return ""
    digits = digits.ljust(6, "0")
    return f"{digits[0:2]}:{digits[2:4]}:{digits[4:6]}"


def person_name(value) -> str:
    text = str(value or "").replace("^", " ")
    return " ".join(text.split())


def frame_count(ds) -> int:
    raw = getattr(ds, "NumberOfFrames", 1) or 1
    try:
        return max(int(str(raw).split("\\")[0]), 1)
    except ValueError:
        return 1


def acquisition_stamp(ds) -> tuple[str, str]:
    pairs = (
        ("AcquisitionDate", "AcquisitionTime"),
        ("ContentDate", "ContentTime"),
        ("SeriesDate", "SeriesTime"),
        ("StudyDate", "StudyTime"),
        ("InstanceCreationDate", "InstanceCreationTime"),
    )
    for date_key, time_key in pairs:
        found = dicom_date(getattr(ds, date_key, ""))
        if found:
            return found, dicom_time(getattr(ds, time_key, ""))
    return "", ""


def _header_text(ds, name: str) -> str:
    return str(getattr(ds, name, "") or "").strip()


def _beam_number(value) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return str(int(text))
    except ValueError:
        return text


def load_plan_index(folder: str | Path) -> dict[str, dict]:
    """Index RT Plan files (RP*) that sit directly in ``folder``, by SOP Instance UID."""
    root = Path(folder)
    plans: dict[str, dict] = {}
    if not root.is_dir():
        return plans
    for path in root.iterdir():
        if not path.is_file() or not path.name.upper().startswith("RP"):
            continue
        if path.suffix.lower() in _SKIP_SUFFIXES:
            continue
        try:
            dataset = pydicom.dcmread(str(path), stop_before_pixels=True)
        except Exception:
            continue
        if _header_text(dataset, "Modality").upper() not in {"", "RTPLAN"}:
            continue
        uid = _header_text(dataset, "SOPInstanceUID")
        if not uid:
            continue
        beams: dict[str, str] = {}
        for beam in getattr(dataset, "BeamSequence", None) or []:
            number = _beam_number(getattr(beam, "BeamNumber", ""))
            if number:
                beams[number] = _header_text(beam, "BeamName")
        plans[uid] = {
            "file": path.name,
            "name": _header_text(dataset, "RTPlanName") or _header_text(dataset, "RTPlanLabel"),
            "beams": beams,
        }
    return plans


_RTPLAN_CLASS_UID = "1.2.840.10008.5.1.4.1.1.481.5"


def _is_plan_class(value: str) -> bool:
    return value in {_RTPLAN_CLASS_UID, "RT Plan Storage"}


def _referenced_plan_uid(dataset) -> str:
    sequence = getattr(dataset, "ReferencedRTPlanSequence", None) or []
    if sequence:
        uid = _header_text(sequence[0], "ReferencedSOPInstanceUID")
        if uid:
            return uid
    return _find_referenced_plan_uid(dataset)


def _find_referenced_plan_uid(dataset) -> str:
    for element in dataset:
        if getattr(element, "VR", "") != "SQ":
            continue
        for item in element.value or []:
            class_uid = _header_text(item, "ReferencedSOPClassUID")
            uid = _header_text(item, "ReferencedSOPInstanceUID")
            if uid and _is_plan_class(class_uid):
                return uid
            found = _find_referenced_plan_uid(item)
            if found:
                return found
    return ""


def _plan_fields(dataset, plans: dict[str, dict]) -> dict[str, str]:
    blank = {"plan_file": "", "plan_name": "", "beam_name": "", "beam_number": ""}
    uid = _referenced_plan_uid(dataset)
    plan = plans.get(uid)
    if not plan:
        return blank
    sequence = getattr(dataset, "ReferencedRTPlanSequence", None) or []
    number = _beam_number(getattr(dataset, "ReferencedBeamNumber", ""))
    if not number and sequence:
        number = _beam_number(getattr(sequence[0], "ReferencedBeamNumber", ""))
    return {
        "plan_file": plan["file"],
        "plan_name": plan["name"],
        "beam_number": number,
        "beam_name": plan["beams"].get(number, "") if number else "",
    }


def _store_plan(entry: dict, dataset, plans: dict[str, dict]) -> None:
    if not plans or entry.get("plan_file"):
        return
    fields = _plan_fields(dataset, plans)
    if fields["plan_file"]:
        entry.update(fields)


class NoMatchingFolders(Exception):
    """The import folder has no direct child whose name matches the pattern."""


def case_folder_time(folder: Path) -> float:
    """Newest file creation time in a case folder. Recent folders are parsed first."""
    latest = _created(folder)
    try:
        for path in folder.iterdir():
            if path.is_file():
                latest = max(latest, _created(path))
    except OSError:
        pass
    return latest


def _created(path: Path) -> float:
    try:
        info = path.stat()
    except OSError:
        return 0.0
    birth = getattr(info, "st_birthtime", None)
    if birth:
        return float(birth)
    if os.name == "nt":
        return float(info.st_ctime)
    return float(info.st_mtime)


def parse_named_child_folders(
    folder: str | Path,
    pattern: str | list[str],
    progress=None,
    cache_path: str | Path | None = None,
    stats: dict | None = None,
    on_folder=None,
) -> list[dict]:
    """Parse DICOM files in direct child folders whose names match ``pattern``.

    ``pattern`` is one regular expression or a list of them. A folder matches when
    its name matches any pattern. Files in the selected folder itself, and folders
    nested deeper than those children, are skipped. A folder whose file names match
    the saved parse is not read again.
    """
    root = Path(folder)
    if not root.is_dir():
        return []
    compiled, errors = compile_import_patterns(pattern)
    if errors:
        raise ValueError("Import folder pattern is not valid: " + "; ".join(errors))
    children = sorted(
        (
            path
            for path in root.iterdir()
            if path.is_dir() and any(regex.fullmatch(path.name) for regex in compiled)
        ),
        key=case_folder_time,
        reverse=True,
    )
    if not children:
        raise NoMatchingFolders("No case folders matched the name pattern.")
    plans = load_plan_index(root)
    cache = ParseCache(cache_path)
    cache.load()
    combined: list[dict] = []
    reused = 0
    read = 0
    examined = 0

    def report(count: int) -> None:
        if progress is not None:
            progress(count)

    for child in children:
        names = sorted(path.name for path in child.iterdir() if path.is_file())
        cached = cache.lookup(root, child.name, names)
        if cached is not None:
            combined.extend(cached)
            reused += 1
            examined += len(names)
            report(examined)
            _publish_folder(on_folder, cached)
            continue
        base = examined

        def child_progress(count: int, start: int = base) -> None:
            report(start + count)

        rows = parse_dicom_directory(
            root,
            progress=child_progress,
            directories=[(str(child), [], names)],
            plans=plans,
        )
        cache.put(root, child.name, names, rows)
        combined.extend(rows)
        read += 1
        examined += len(names)
        report(examined)
        _publish_folder(on_folder, rows)
    _copy_study_operator(combined)
    try:
        cache.save()
    except OSError:
        pass
    if stats is not None:
        stats["reused"] = reused
        stats["read"] = read
    return combined


def parse_dicom_directory(
    folder: str | Path,
    include_subfolders: bool = True,
    progress=None,
    directories=None,
    plans: dict[str, dict] | None = None,
) -> list[dict]:
    """Return one dict per series, newest first. Each dict is 2D or 3D.

    ``progress``, when given, is called with the number of files examined.
    """
    root = Path(folder)
    grouped: dict[tuple[str, str, str], dict] = {}
    plan_index = plans or {}
    if not root.is_dir():
        return []
    if directories is None:
        if include_subfolders:
            directories = os.walk(root)
        else:
            directories = [(str(root), [], [path.name for path in root.iterdir() if path.is_file()])]
    examined = 0

    def note() -> None:
        nonlocal examined
        examined += 1
        if progress is not None and (examined == 1 or examined % 25 == 0):
            progress(examined)

    for dirpath, _dirnames, filenames in directories:
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.name.upper() == "DICOMDIR":
                continue
            if path.suffix.lower() in _SKIP_SUFFIXES:
                continue
            note()
            try:
                ds = pydicom.dcmread(str(path), stop_before_pixels=True)
            except Exception:
                continue
            if "SeriesInstanceUID" not in ds:
                continue
            modality = _header_text(ds, "Modality").upper()
            if modality in _NOT_AN_IMAGE:
                continue
            patient = person_name(getattr(ds, "PatientName", ""))
            study_uid = _header_text(ds, "StudyInstanceUID")
            series_uid = _header_text(ds, "SeriesInstanceUID")
            # Keep each portal or kV acquisition on its own row.
            file_key = str(path) if modality == "RTIMAGE" else ""
            key = (patient, study_uid, series_uid, file_key)
            try:
                instance = int(getattr(ds, "InstanceNumber", 0) or 0)
            except (TypeError, ValueError):
                instance = 0
            entry = grouped.get(key)
            if entry is None:
                date, clock = acquisition_stamp(ds)
                label = _header_text(ds, "RTImageLabel")
                entry = {
                    "patient": patient,
                    "study_uid": study_uid,
                    "series_uid": series_uid,
                    "modality": modality,
                    "description": label or _header_text(ds, "SeriesDescription"),
                    "protocol": _header_text(ds, "ProtocolName"),
                    "study_description": _header_text(ds, "StudyDescription"),
                    "station": _header_text(ds, "StationName"),
                    "serial": _header_text(ds, "DeviceSerialNumber"),
                    "operator": person_name(getattr(ds, "OperatorsName", "")),
                    "date": date,
                    "time": clock,
                    "frames": frame_count(ds),
                    "files": [],
                    "plan_file": "",
                    "plan_name": "",
                    "beam_name": "",
                    "beam_number": "",
                }
                _store_plan(entry, ds, plan_index)
                grouped[key] = entry
            else:
                entry["frames"] = max(entry["frames"], frame_count(ds))
                if not entry["description"]:
                    entry["description"] = _header_text(ds, "SeriesDescription")
                if not entry["operator"]:
                    entry["operator"] = person_name(getattr(ds, "OperatorsName", ""))
                if not entry["station"]:
                    entry["station"] = _header_text(ds, "StationName")
                if not entry["serial"]:
                    entry["serial"] = _header_text(ds, "DeviceSerialNumber")
                _store_plan(entry, ds, plan_index)
            entry["files"].append((instance, str(path)))
    if progress is not None and examined and examined % 25:
        progress(examined)
    series = []
    for entry in grouped.values():
        files = sorted(entry["files"], key=lambda item: (item[0], item[1].lower()))
        entry["files"] = [path for _instance, path in files]
        entry["dim"] = image_dim(len(entry["files"]), entry["frames"], entry["modality"])
        series.append(entry)
    _copy_study_operator(series)
    series.sort(key=lambda item: (item["date"], item["time"], item["description"]), reverse=True)
    return series


def _publish_folder(on_folder, rows: list[dict]) -> None:
    if on_folder is None or not rows:
        return
    on_folder(copy.deepcopy(rows))


def _copy_study_operator(series: list[dict]) -> None:
    """A CT often has no OperatorsName. Copy the one name recorded on another image in the study."""
    operators_by_study: dict[str, set[str]] = {}
    for entry in series:
        study = entry.get("study_uid") or ""
        operator = entry.get("operator") or ""
        if study and operator:
            operators_by_study.setdefault(study, set()).add(operator)
    for entry in series:
        if entry.get("operator"):
            continue
        names = operators_by_study.get(entry.get("study_uid") or "", set())
        if len(names) == 1:
            entry["operator"] = next(iter(names))
