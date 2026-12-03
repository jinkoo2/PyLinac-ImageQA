"""Case folders under the output directory."""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .settings import canonical_phantom_id, folder_phantom_ids


@dataclass
class ImageCase:
    site: str = ""
    device: str = ""
    device_name: str = ""
    phantom: str = ""
    dim: int = 2
    performed_by: str = ""
    performed_date: str = ""
    performed_time: str = ""
    station: str = ""
    serial: str = ""
    modality: str = ""
    description: str = ""
    source_folder: str = ""
    files: list[str] = field(default_factory=list)
    folder: Path | None = None
    status: str = "new"

    def to_dict(self) -> dict:
        return {
            "site": self.site,
            "device": self.device,
            "device_name": self.device_name,
            "phantom": self.phantom,
            "dim": self.dim,
            "performed_by": self.performed_by,
            "performed_date": self.performed_date,
            "performed_time": self.performed_time,
            "station": self.station,
            "serial": self.serial,
            "modality": self.modality,
            "description": self.description,
            "source_folder": self.source_folder,
            "files": list(self.files),
            "status": self.status,
        }


def case_title(case: ImageCase) -> str:
    when = " ".join(part for part in (case.performed_date, case.performed_time) if part)
    parts = [when or "Case", case.device_name or case.device, case.phantom]
    return "  ".join(part for part in parts if part)


def folder_stamp(case: ImageCase) -> str:
    day = (case.performed_date or "").replace("-", "")
    clock = re.sub(r"\D", "", case.performed_time or "")
    if len(day) == 8 and day.isdigit():
        clock = (clock + "000000")[:6]
        return f"{day}_{clock}"
    from datetime import datetime

    return datetime.now().strftime("%Y%m%d_%H%M%S")


def group_dir_name(case: ImageCase) -> str:
    return f"{case.site.lower()}_{case.device.lower()}_{case.phantom.lower()}"


def case_output_dir(output: Path, case: ImageCase) -> Path:
    return Path(output) / group_dir_name(case) / folder_stamp(case)


def _stamp_to_when(name: str) -> tuple[str, str]:
    match = re.fullmatch(r"(\d{8})_(\d{6})", name)
    if not match:
        return "", ""
    day, clock = match.group(1), match.group(2)
    return f"{day[0:4]}-{day[4:6]}-{day[6:8]}", f"{clock[0:2]}:{clock[2:4]}:{clock[4:6]}"


def parse_group_dir(name: str, phantom_ids: list[str]) -> tuple[str, str, str] | None:
    lower = name.lower()
    for phantom_id in sorted(phantom_ids, key=len, reverse=True):
        suffix = "_" + phantom_id.lower()
        if not lower.endswith(suffix):
            continue
        head = name[: -len(suffix)]
        site, sep, device = head.partition("_")
        if sep and site and device:
            return site, device, phantom_id
    return None


def _phantom_dim(phantom_id: str, phantoms: list[dict]) -> int:
    for phantom in phantoms:
        if str(phantom.get("id") or "").lower() == phantom_id.lower():
            return 3 if int(phantom.get("dim") or 2) == 3 else 2
    return 2


def _device_name(device_id: str, machines: list[dict]) -> str:
    for machine in machines:
        if str(machine.get("id") or "").lower() == device_id.lower():
            return str(machine.get("name") or device_id)
    return device_id


def dicom_files_in_case(folder: Path) -> list[str]:
    series = sorted(path for path in folder.glob("input_*.dcm") if path.is_file())
    if series:
        return [str(path) for path in series]
    single = folder / "input.dcm"
    if single.is_file():
        return [str(single)]
    return []


def files_indicate_analyzed(folder: Path) -> bool:
    return any((folder / name).is_file() for name in ("result.pdf", "result.txt", "result.json"))


def write_case(case: ImageCase) -> None:
    if case.folder is None:
        raise ValueError("Case folder is not set.")
    case.folder.mkdir(parents=True, exist_ok=True)
    path = case.folder / "case.json"
    path.write_text(json.dumps(case.to_dict(), indent=2) + "\n", encoding="utf-8")


def _from_mapping(data: dict, folder: Path, phantoms: list[dict], machines: list[dict]) -> ImageCase:
    device = str(data.get("device") or "")
    phantom = canonical_phantom_id(str(data.get("phantom") or ""))
    dim = data.get("dim")
    case = ImageCase(
        site=str(data.get("site") or ""),
        device=device,
        device_name=str(data.get("device_name") or _device_name(device, machines)),
        phantom=phantom,
        dim=int(dim) if dim in (2, 3, "2", "3") else _phantom_dim(phantom, phantoms),
        performed_by=str(data.get("performed_by") or ""),
        performed_date=str(data.get("performed_date") or ""),
        performed_time=str(data.get("performed_time") or ""),
        station=str(data.get("station") or ""),
        serial=str(data.get("serial") or ""),
        modality=str(data.get("modality") or ""),
        description=str(data.get("description") or ""),
        source_folder=str(data.get("source_folder") or ""),
        files=[str(item) for item in (data.get("files") or [])],
        folder=folder,
        status="analyzed" if files_indicate_analyzed(folder) else str(data.get("status") or "new"),
    )
    if not case.performed_date or not case.performed_time:
        day, clock = _stamp_to_when(folder.name)
        case.performed_date = case.performed_date or day
        case.performed_time = case.performed_time or clock
    return case


def load_case(
    folder: Path,
    phantoms: list[dict],
    machines: list[dict] | None = None,
    details: bool = True,
) -> ImageCase | None:
    folder = Path(folder)
    machines = machines or []
    phantom_ids = folder_phantom_ids([str(item.get("id") or "") for item in phantoms])
    meta_path = folder / "case.json"
    if meta_path.is_file():
        return _from_mapping(json.loads(meta_path.read_text(encoding="utf-8")), folder, phantoms, machines)
    parsed = parse_group_dir(folder.parent.name, phantom_ids)
    has_files = files_indicate_analyzed(folder) or bool(dicom_files_in_case(folder))
    if parsed is None or not has_files:
        return None
    site, device, phantom = parsed
    data = {
        "site": site.upper(),
        "device": device,
        "phantom": phantom,
        "files": dicom_files_in_case(folder),
    }
    result_path = folder / "result.json"
    if details and result_path.is_file():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            result = {}
        if isinstance(result, dict):
            data["performed_by"] = str(result.get("performed_by") or "")
            performed_on = str(result.get("performed_on") or "")
            if " " in performed_on:
                data["performed_date"], _, data["performed_time"] = performed_on.partition(" ")
            else:
                data["performed_date"] = performed_on
            device_id = str(result.get("device_id") or "")
            if "|" in device_id:
                site_id, _, machine_id = device_id.partition("|")
                data["site"] = site_id or data["site"]
                data["device"] = machine_id or data["device"]
    return _from_mapping(data, folder, phantoms, machines)


def case_matches_filter(case: ImageCase, text: str) -> bool:
    """True when the case text contains this query. Blank text matches every case."""
    query = " ".join(str(text or "").split()).casefold()
    if not query:
        return True
    parts = (
        case.folder.name if case.folder else "",
        case.site,
        case.device,
        case.device_name,
        case.phantom,
        case.status,
        case.performed_by,
        case.performed_date,
        case.performed_time,
        case.station,
        case.serial,
        case.modality,
        case.description,
    )
    return query in " ".join(parts).casefold()


def delete_case_folder(case: ImageCase, output: Path) -> None:
    """Remove a case directory that sits inside the output folder."""
    folder = case.folder
    if folder is None:
        raise ValueError("Case folder is not set.")
    root = Path(output).resolve()
    target = folder.resolve()
    if target == root:
        raise ValueError("Refusing to delete the output folder.")
    target.relative_to(root)
    if target.is_dir():
        shutil.rmtree(target)


def case_sort_key(case: ImageCase) -> tuple[str, str, str]:
    """Newest first when sorted in reverse. Prefer the YYYYMMDD_HHMMSS folder name."""
    folder_name = case.folder.name if case.folder else ""
    stamp = re.fullmatch(r"(\d{8})_(\d{6})", folder_name)
    if stamp:
        return stamp.group(1), stamp.group(2), folder_name
    day = re.sub(r"\D", "", case.performed_date or "")[:8]
    clock = re.sub(r"\D", "", case.performed_time or "")[:6]
    if len(day) == 8:
        return day, clock.ljust(6, "0"), folder_name
    return "", "", folder_name


def list_cases(output: Path, phantoms: list[dict], machines: list[dict] | None = None) -> list[ImageCase]:
    output = Path(output)
    if not output.is_dir():
        return []
    found: list[ImageCase] = []
    for group in output.iterdir():
        if not group.is_dir():
            continue
        for folder in group.iterdir():
            if not folder.is_dir():
                continue
            case = load_case(folder, phantoms, machines, details=False)
            if case is not None:
                found.append(case)
    found.sort(key=case_sort_key, reverse=True)
    return found


def _outside_sources(case: ImageCase) -> list[Path]:
    if case.folder is None:
        return []
    return [
        Path(path)
        for path in case.files
        if Path(path).is_file() and Path(path).parent != case.folder
    ]


def _copy_sources(case: ImageCase, sources: list[Path], on_file=None) -> list[str]:
    if case.folder is None:
        raise ValueError("Case folder is not set.")
    for old in case.folder.glob("input*.dcm"):
        old.unlink()
    copied: list[str] = []

    def copied_file(dest: Path) -> None:
        copied.append(str(dest))
        if on_file is not None:
            on_file(str(dest))

    if case.dim == 2:
        dest = case.folder / "input.dcm"
        shutil.copy(sources[0], dest)
        copied_file(dest)
    else:
        for index, source in enumerate(sources):
            dest = case.folder / f"input_{index:03d}.dcm"
            shutil.copy(source, dest)
            copied_file(dest)
    return copied


def _retarget_files(files: list[str], old: Path, new: Path) -> list[str]:
    updated: list[str] = []
    for path in files:
        item = Path(path)
        try:
            updated.append(str(new / item.relative_to(old)))
        except ValueError:
            updated.append(path)
    return updated


def relocate_case(case: ImageCase, output: Path) -> None:
    """Move the case folder when the site, device, or phantom changed."""
    desired = case_output_dir(Path(output), case)
    current = case.folder
    if current is None or not current.exists():
        case.folder = desired
        return
    if current.resolve() == desired.resolve() or desired.exists():
        return
    desired.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(current), str(desired))
    case.files = _retarget_files(case.files, current, desired)
    case.folder = desired


def import_copy_count(case: ImageCase) -> int:
    """How many DICOM files Import will copy for this case."""
    sources = _outside_sources(case)
    if not sources:
        return 0
    if case.dim == 2:
        return 1
    return len(sources)


def store_imported_case(case: ImageCase, output: Path, on_file=None) -> ImageCase:
    """Create the case folder and copy the source DICOM files into it.

    ``on_file`` is called with the destination path after each file is copied.
    """
    output = Path(output)
    if not str(output):
        raise ValueError("Set the output folder in Settings.")
    if not case.phantom:
        raise ValueError("Choose a phantom before importing.")
    if not case.site or not case.device:
        raise ValueError("This image has no machine, so the site is unknown.")
    case.folder = case_output_dir(output, case)
    case.folder.mkdir(parents=True, exist_ok=True)
    sources = _outside_sources(case)
    if sources:
        case.files = _copy_sources(case, sources, on_file=on_file)
    else:
        existing = dicom_files_in_case(case.folder)
        if not existing:
            raise FileNotFoundError("No DICOM files to import.")
        case.files = existing
    if files_indicate_analyzed(case.folder):
        case.status = "analyzed"
    write_case(case)
    return case


def prepare_inputs(case: ImageCase, log) -> Path:
    """Use the DICOM files already in the case folder. Copy them there only if missing."""
    if case.folder is None:
        raise ValueError("Case folder is not set.")
    case.folder.mkdir(parents=True, exist_ok=True)
    existing = dicom_files_in_case(case.folder)
    if existing:
        case.files = existing
        if case.dim == 2:
            return Path(existing[0])
        return case.folder
    sources = _outside_sources(case)
    if sources:
        log(f"Copying {len(sources)} DICOM file(s) into {case.folder}")
        case.files = _copy_sources(case, sources)
        if case.dim == 2:
            return Path(case.files[0])
        return case.folder
    raise FileNotFoundError("No DICOM files to analyze. Import the image again.")
