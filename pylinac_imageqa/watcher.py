"""Watch each machine import folder, then import, analyze, and push new cases."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path

from .cases import ImageCase, case_output_dir, files_indicate_analyzed, store_imported_case
from .dicom_scan import load_plan_index, parse_dicom_directory
from .match import MatchError, resolve_case
from .settings import canonical_phantom_id, load_settings, output_dir, project_root

logger = logging.getLogger(__name__)

ENV_STATE = "PYLINAC_IMAGEQA_WATCH_STATE"


def watch_state_path() -> Path:
    override = str(os.environ.get(ENV_STATE) or "").strip()
    if override:
        return Path(override)
    return project_root() / "_watch_state.json"


def _root_key(folder: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(folder)))


def _folder_key(root: Path, name: str) -> str:
    return f"{_root_key(root)}|{name}"


def load_watch_state(path: Path | None = None) -> dict:
    file = Path(path) if path else watch_state_path()
    if not file.is_file():
        return {"seeded": [], "done": [], "pending": {}}
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"seeded": [], "done": [], "pending": {}}
    if not isinstance(data, dict):
        return {"seeded": [], "done": [], "pending": {}}
    pending = data.get("pending") if isinstance(data.get("pending"), dict) else {}
    return {
        "seeded": [str(item) for item in (data.get("seeded") or [])],
        "done": [str(item) for item in (data.get("done") or [])],
        "pending": {str(key): int(value) for key, value in pending.items()},
    }


def save_watch_state(state: dict, path: Path | None = None) -> None:
    file = Path(path) if path else watch_state_path()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def watched_roots(settings: dict) -> list[tuple[Path, str]]:
    """Import folders for machines whose watch switch is on. One entry per folder."""
    found: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for machine in settings.get("Machines") or []:
        if not isinstance(machine, dict) or not machine.get("watch"):
            continue
        folder = str(machine.get("import_base_folder") or "").strip()
        if not folder:
            continue
        key = _root_key(Path(folder))
        if key in seen:
            continue
        seen.add(key)
        pattern = str(machine.get("import_folder_regex") or "").strip()
        found.append((Path(folder), pattern))
    return found


def matching_children(root: Path, pattern: str) -> list[Path]:
    if not root.is_dir():
        return []
    try:
        regex = re.compile(pattern)
    except re.error:
        logger.warning("import folder pattern is not valid: %s", pattern)
        return []
    children = []
    try:
        entries = list(root.iterdir())
    except OSError as exc:
        logger.warning("could not list %s: %s", root, exc)
        return []
    for path in entries:
        if path.is_dir() and regex.fullmatch(path.name):
            children.append(path)
    children.sort(key=lambda item: item.name)
    return children


def _file_count(folder: Path) -> int:
    try:
        return sum(1 for path in folder.iterdir() if path.is_file())
    except OSError:
        return 0


def poll_sec(settings: dict) -> float:
    watcher = settings.get("Watcher") if isinstance(settings.get("Watcher"), dict) else {}
    try:
        value = float(watcher.get("poll_sec") or 15)
    except (TypeError, ValueError):
        value = 15.0
    return value if value > 0 else 15.0


def auto_process_enabled(settings: dict, device: str, phantom: str) -> bool:
    """True when this machine is allowed to analyze this phantom automatically."""
    want = canonical_phantom_id(phantom).casefold()
    device_key = str(device or "").strip().casefold()
    if not want or not device_key:
        return False
    for item in settings.get("Machines") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("id") or "").strip().casefold() != device_key:
            continue
        enabled = {
            canonical_phantom_id(str(phantom_id)).casefold()
            for phantom_id in (item.get("auto_process") or [])
        }
        return want in enabled
    return False


def machine_watch_enabled(settings: dict, device: str) -> bool:
    key = str(device or "").strip().casefold()
    for item in settings.get("Machines") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("id") or "").strip().casefold() == key:
            return bool(item.get("watch"))
    return False


def plan_series(series: dict, settings: dict) -> tuple[ImageCase | None, str]:
    """Decide whether this parsed series should be imported and analyzed."""
    try:
        case = resolve_case(series, settings)
    except MatchError as exc:
        return None, str(exc)
    if not machine_watch_enabled(settings, case.device):
        return None, f"{case.device_name or case.device} watch is off."
    if not case.phantom:
        return None, "Phantom was not recognized."
    if not auto_process_enabled(settings, case.device, case.phantom):
        machine = case.device_name or case.device
        return None, f"{case.phantom} automatic processing is off for {machine}."
    destination = output_dir(settings)
    if not str(destination):
        return None, "Output folder is not set."
    folder = case_output_dir(destination, case)
    if files_indicate_analyzed(folder):
        return None, f"Already analyzed in {folder.name}."
    return case, ""


def parse_case_folder(child: Path) -> list[dict]:
    names = sorted(path.name for path in child.iterdir() if path.is_file())
    if not names:
        return []
    return parse_dicom_directory(
        child.parent,
        directories=[(str(child), [], names)],
        plans=load_plan_index(child.parent),
    )


def process_import_folder(child: Path, settings: dict) -> None:
    """Import each ready series in one new case folder, then analyze and push it."""
    from .analysis import run_case
    from .case_index import remember_case
    from .docuforms import submit_case
    from .emailer import send_analysis_report

    series_list = parse_case_folder(child)
    if not series_list:
        logger.info("no DICOM files in %s", child)
        return
    destination = output_dir(settings)
    for series in series_list:
        series["source_folder"] = str(child)
        case, reason = plan_series(series, settings)
        if case is None:
            logger.info("skip %s: %s", child.name, reason)
            continue
        logger.info("importing %s %s from %s", case.device, case.phantom, child.name)
        store_imported_case(case, destination)
        try:
            remember_case(case, destination)
        except OSError:
            logger.warning("could not update the case index for %s", case.folder, exc_info=True)
        run_case(case, settings, logger.info)
        try:
            submit_case(case, settings)
            logger.info("pushed %s to DocuForms", case.folder)
        except Exception:
            logger.exception("DocuForms push failed for %s", case.folder)
        try:
            mailed = send_analysis_report(case, settings)
        except Exception:
            logger.exception("report email failed for %s", case.folder)
        else:
            if mailed.reason:
                logger.info("report email skipped for %s: %s", case.folder, mailed.reason)


def scan_once(settings: dict, state: dict, process=None) -> list[Path]:
    """Seed existing folders once, then process a child after its file count settles.

    Returns the folders passed to ``process`` on this pass.
    """
    runner = process or process_import_folder
    handled: list[Path] = []
    seeded = set(state.get("seeded") or [])
    done = set(state.get("done") or [])
    pending = dict(state.get("pending") or {})
    for root, pattern in watched_roots(settings):
        key = _root_key(root)
        if not root.is_dir():
            logger.warning("import folder is not available: %s", root)
            continue
        children = matching_children(root, pattern)
        if key not in seeded:
            for child in children:
                done.add(_folder_key(root, child.name))
            seeded.add(key)
            logger.info("seeded %s existing folder(s) in %s", len(children), root)
            continue
        for child in children:
            token = _folder_key(root, child.name)
            if token in done:
                continue
            count = _file_count(child)
            if pending.get(token) == count and count > 0:
                try:
                    runner(child, settings)
                except Exception:
                    logger.exception("failed processing %s", child)
                done.add(token)
                pending.pop(token, None)
                handled.append(child)
                continue
            pending[token] = count
    state["seeded"] = sorted(seeded)
    state["done"] = sorted(done)
    state["pending"] = pending
    return handled


def watch(settings: dict | None = None, *, once: bool = False, state_path: Path | None = None, process=None) -> None:
    """Poll watched import folders until interrupted."""
    data = settings if settings is not None else load_settings()
    path = Path(state_path) if state_path else watch_state_path()
    state = load_watch_state(path)
    logger.info("watching import folders (poll %ss)", poll_sec(data))
    while True:
        scan_once(data, state, process=process)
        save_watch_state(state, path)
        if once:
            return
        time.sleep(poll_sec(data))
