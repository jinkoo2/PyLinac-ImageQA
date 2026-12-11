"""Settings file next to the project."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

DEFAULT_IMPORT_REGEX = (
    r"^\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])_([01]\d|2[0-3])-[0-5]\d-[0-5]\d$"
)
STAMP_IMPORT_REGEX = (
    r"^\d{4}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])_([01]\d|2[0-3])[0-5]\d[0-5]\d$"
)
DEFAULT_IMPORT_PATTERNS = [DEFAULT_IMPORT_REGEX, STAMP_IMPORT_REGEX]
DEFAULT_DOCUFORMS_URL = "https://roweb3.uhmc.sbuh.stonybrook.edu:9001"
LABELER_2D = "ImageLabeler2D"
LABELER_3D = "ImageLabeler3D"
_LABELER_FILES = {LABELER_2D: "ImageLabeler2D.exe", LABELER_3D: "ImageLabeler3D.exe"}
DEFAULT_IMPORT_KEEP_MONTHS = 6

DEFAULT_PHANTOMS = [
    {"id": "CatPhan", "name": "CatPhan", "dim": 3},
    {"id": "QCkV", "name": "Standard Imaging QC-kV", "dim": 2},
    {"id": "QC3", "name": "Standard Imaging QC-3 (MV)", "dim": 2},
    {"id": "FC2MV", "name": "Standard Imaging FC-2 (MV)", "dim": 2},
    {"id": "LeedsTOR", "name": "Leeds TOR (kV)", "dim": 2},
    {"id": "LasVegas", "name": "Las Vegas (MV)", "dim": 2},
]
# Folder names and case files written before the id change.
PHANTOM_ID_ALIASES = {"fc2": "FC2MV"}


def canonical_phantom_id(phantom: str) -> str:
    """Current phantom id. Older FC-2 cases were stored as FC2."""
    text = str(phantom or "").strip()
    return PHANTOM_ID_ALIASES.get(text.lower(), text)


def folder_phantom_ids(phantom_ids: list[str]) -> list[str]:
    """Ids plus retired ids, so existing output folders still parse."""
    ids = [str(item) for item in phantom_ids if str(item)]
    known = {item.lower() for item in ids}
    for old, new in PHANTOM_ID_ALIASES.items():
        if new.lower() in known and old not in known:
            ids.append(old)
    return ids


ENV_SETTINGS = "PYLINAC_IMAGEQA_SETTINGS"


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def settings_path() -> Path:
    """settings.json from --settings or PYLINAC_IMAGEQA_SETTINGS, or beside the packaged exe.

    A source checkout still uses the project folder. The command-line path is stored in
    the environment variable, which wins over the exe folder and the project folder.
    """
    override = str(os.environ.get(ENV_SETTINGS) or "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "settings.json"
    return project_root() / "settings.json"


def sample_path() -> Path:
    return project_root() / "settings.sample.json"


def app_directory() -> Path:
    """Folder that holds this installation: beside the exe, or the project folder."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return project_root()


def local_settings_path() -> Path:
    """Machine-specific paths, kept out of the shared settings.json."""
    return app_directory() / "local.json"


def load_local_settings() -> dict:
    path = local_settings_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_local_settings(data: dict) -> None:
    path = local_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def remember_labeler(key: str, path: str) -> None:
    """Store one Image Labeler executable in local.json."""
    data = load_local_settings()
    data[key] = str(path)
    save_local_settings(data)


def labeler_executable(key: str) -> str:
    """Image Labeler path from local.json, or tools/<exe> beside the program.

    A saved path that does not exist is ignored so the user can choose again.
    """
    saved = str(load_local_settings().get(key) or "").strip()
    if saved and Path(saved).is_file():
        return saved
    name = _LABELER_FILES.get(key)
    if not name:
        return ""
    bundled = app_directory() / "tools" / name
    if bundled.is_file():
        return str(bundled)
    return ""


def import_patterns(value) -> list[str]:
    """Folder-name patterns for one machine. A string or a list of strings."""
    if isinstance(value, str):
        items = value.splitlines()
    elif isinstance(value, list):
        items = []
        for item in value:
            items.extend(str(item or "").splitlines())
    else:
        items = []
    return [item.strip() for item in items if str(item).strip()]


def compile_import_patterns(value) -> tuple[list[re.Pattern], list[str]]:
    """Compiled patterns, and any patterns that are not valid regular expressions."""
    compiled: list[re.Pattern] = []
    errors: list[str] = []
    for text in import_patterns(value):
        try:
            compiled.append(re.compile(text))
        except re.error as exc:
            errors.append(f"{text}: {exc}")
    return compiled, errors


def machine_import_folder(settings: dict, machine: dict) -> str:
    """Folder parsed and imported for one machine: ``{import_root_folder}/{machine id}``."""
    root = str((settings or {}).get("import_root_folder") or "").strip().rstrip("\\/")
    machine_id = str((machine or {}).get("id") or "").strip()
    if not root or not machine_id:
        return ""
    # Keep the root's separator. os.path.join would insert "/" on Linux and macOS.
    separator = "\\" if "\\" in root else "/"
    return root + separator + machine_id


def as_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    return default


def _email_settings(raw: dict) -> dict:
    block = raw.get("Email") if isinstance(raw.get("Email"), dict) else {}
    try:
        port = int(block.get("port") or 25)
    except (TypeError, ValueError):
        port = 25
    return {
        "from_user": str(block.get("from_user") or "").strip(),
        "domain": str(block.get("domain") or "").strip(),
        "host": str(block.get("host") or "").strip(),
        "port": port,
        "enable_ssl": as_bool(block.get("enable_ssl"), False),
    }


def _event_settings(raw: dict) -> dict:
    """Which app events are sent, and where. SMTP itself stays under Email."""
    block = raw.get("Events") if isinstance(raw.get("Events"), dict) else {}
    return {
        "email": str(block.get("email") or "").strip(),
        "webhook_url": str(block.get("webhook_url") or "").strip(),
        "error": as_bool(block.get("error"), False),
        "service_start": as_bool(block.get("service_start"), False),
        "service_stop": as_bool(block.get("service_stop"), False),
        "service_crash": as_bool(block.get("service_crash"), False),
    }


def _watcher_settings(raw: dict) -> dict:
    block = raw.get("Watcher") if isinstance(raw.get("Watcher"), dict) else {}
    try:
        poll = float(block.get("poll_sec") or 15)
    except (TypeError, ValueError):
        poll = 15.0
    try:
        keep_days = int(block.get("log_keep_days") if block.get("log_keep_days") is not None else 365)
    except (TypeError, ValueError):
        keep_days = 365
    if keep_days < 0:
        keep_days = 365
    try:
        keep_months = int(
            block.get("import_keep_months")
            if block.get("import_keep_months") is not None
            else DEFAULT_IMPORT_KEEP_MONTHS
        )
    except (TypeError, ValueError):
        keep_months = DEFAULT_IMPORT_KEEP_MONTHS
    if keep_months < 0:
        keep_months = DEFAULT_IMPORT_KEEP_MONTHS
    return {
        "poll_sec": poll if poll > 0 else 15.0,
        "log_keep_days": keep_days,
        "import_keep_months": keep_months,
    }


def _auto_process_list(value, phantom_ids: list[str]) -> list[str]:
    """Phantom ids this machine may analyze automatically."""
    known = {}
    for phantom_id in phantom_ids:
        known[canonical_phantom_id(phantom_id).casefold()] = phantom_id
    if isinstance(value, dict):
        raw_ids = [key for key, flag in value.items() if as_bool(flag)]
    elif isinstance(value, list):
        raw_ids = value
    else:
        raw_ids = []
    chosen: list[str] = []
    seen: set[str] = set()
    for item in raw_ids:
        phantom_id = known.get(canonical_phantom_id(str(item or "").strip()).casefold())
        if phantom_id is None or phantom_id.casefold() in seen:
            continue
        seen.add(phantom_id.casefold())
        chosen.append(phantom_id)
    return chosen


def _string_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    return [str(item).strip() for item in value if str(item).strip()]


def _sites(raw: dict) -> list[dict]:
    sites = []
    seen: set[str] = set()
    for item in raw.get("Sites") or []:
        if not isinstance(item, dict):
            continue
        site_id = str(item.get("id") or "").strip()
        key = site_id.lower()
        if not site_id or key in seen:
            continue
        seen.add(key)
        sites.append({"id": site_id, "logo_file": str(item.get("logo_file") or "").strip()})
    return sites


def site_logo_file(settings: dict | None, site: str) -> str:
    """Logo path for this site when that file exists. Blank when the site has none."""
    key = str(site or "").strip().lower()
    if not key:
        return ""
    for item in (settings or {}).get("Sites") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("id") or "").strip().lower() != key:
            continue
        path = str(item.get("logo_file") or "").strip()
        if path and Path(path).is_file():
            return path
        return ""
    return ""


def normalize(data: dict | None) -> dict:
    raw = dict(data or {})
    phantoms = []
    source = raw.get("Phantoms") if raw.get("Phantoms") else DEFAULT_PHANTOMS
    for item in source:
        if not isinstance(item, dict):
            continue
        phantom_id = str(item.get("id") or "").strip()
        if not phantom_id:
            continue
        try:
            dim = int(item.get("dim") or 2)
        except (TypeError, ValueError):
            dim = 2
        phantoms.append(
            {
                "id": phantom_id,
                "name": str(item.get("name") or phantom_id).strip(),
                "dim": 3 if dim == 3 else 2,
            }
        )
    phantom_ids = [str(item["id"]) for item in phantoms]
    machines = []
    for item in raw.get("Machines") or []:
        if not isinstance(item, dict):
            continue
        machine_id = str(item.get("id") or "").strip()
        if not machine_id:
            continue
        machines.append(
            {
                "id": machine_id,
                "name": str(item.get("name") or machine_id).strip(),
                "site": str(item.get("site") or "").strip(),
                "serial": str(item.get("serial") or "").strip(),
                "station_names": _string_list(item.get("station_names")),
                "import_folder_regex": import_patterns(item.get("import_folder_regex")) or list(DEFAULT_IMPORT_PATTERNS),
                "watch": as_bool(item.get("watch"), False),
                "auto_process": _auto_process_list(item.get("auto_process"), phantom_ids),
            }
        )
    raw["Institution"] = str(raw.get("Institution") or "").strip()
    raw["import_root_folder"] = str(raw.get("import_root_folder") or "").strip()
    raw["OutputFolder"] = str(raw.get("OutputFolder") or "").strip()
    raw["ConfigFolder"] = str(raw.get("ConfigFolder") or "").strip()
    raw["UsersFolder"] = str(raw.get("UsersFolder") or "").strip()
    raw["DocuFormsUrl"] = str(raw.get("DocuFormsUrl") or DEFAULT_DOCUFORMS_URL).strip()
    raw.pop("ImageLabeler3D", None)
    raw.pop("ImageLabeler2D", None)
    raw.pop("PylinacGuiDir", None)
    raw["Sites"] = _sites(raw)
    raw["Machines"] = machines
    raw["Phantoms"] = phantoms
    raw["Email"] = _email_settings(raw)
    raw["Events"] = _event_settings(raw)
    raw["Watcher"] = _watcher_settings(raw)
    return raw


class SettingsError(Exception):
    """settings.json could not be read."""


def read_settings_json(path: Path) -> dict:
    """Load a settings file, or raise SettingsError with the file and the JSON problem."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SettingsError(f"Could not read settings file:\n{path}\n\n{exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SettingsError(
            "settings.json is not valid JSON.\n"
            f"{path}\n\n"
            f"Line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise SettingsError(f"settings.json must be a JSON object.\n{path}")
    return data


def load_settings(path: Path | None = None) -> dict:
    path = Path(path) if path else settings_path()
    if path.is_file():
        return normalize(read_settings_json(path))
    sample = sample_path()
    if sample.is_file() and path == settings_path():
        return normalize(read_settings_json(sample))
    return normalize({})


def save_settings(data: dict, path: Path | None = None) -> None:
    path = Path(path) if path else settings_path()
    existing: dict = {}
    if path.is_file():
        existing = read_settings_json(path)
    cleaned = normalize(data)
    existing["Institution"] = cleaned["Institution"]
    existing["import_root_folder"] = cleaned["import_root_folder"]
    existing["OutputFolder"] = cleaned["OutputFolder"]
    existing["ConfigFolder"] = cleaned["ConfigFolder"]
    existing["UsersFolder"] = cleaned["UsersFolder"]
    existing["Sites"] = cleaned["Sites"]
    if "DocuFormsUrl" in (data or {}):
        existing["DocuFormsUrl"] = cleaned["DocuFormsUrl"]
    elif not str(existing.get("DocuFormsUrl") or "").strip():
        existing["DocuFormsUrl"] = cleaned["DocuFormsUrl"]
    existing.pop("ImageLabeler3D", None)
    existing.pop("ImageLabeler2D", None)
    existing.pop("PylinacGuiDir", None)
    existing["Machines"] = cleaned["Machines"]
    existing["Phantoms"] = cleaned["Phantoms"]
    existing["Email"] = cleaned["Email"]
    existing["Events"] = cleaned["Events"]
    existing["Watcher"] = cleaned["Watcher"]
    path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")


def output_dir(settings: dict) -> Path:
    return Path(str(settings.get("OutputFolder") or "").strip())
