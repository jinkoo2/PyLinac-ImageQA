"""Watch each machine import folder, then import, analyze, and push new cases."""

from __future__ import annotations

import calendar
import json
import logging
import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from .cases import ImageCase, case_output_dir, files_indicate_analyzed, store_imported_case
from .folders import ARCHIVE_DIR, _is_reparse_point
from .dicom_scan import is_image_series, load_plan_index, parse_dicom_directory
from .match import MatchError, resolve_case
from .phantom_memory import PhantomMemory, read_selection_file, selection_file
from .settings import (
    canonical_phantom_id,
    compile_import_patterns,
    load_settings,
    machine_import_folder,
    output_dir,
    project_root,
)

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
    loaded = {
        "seeded": [str(item) for item in (data.get("seeded") or [])],
        "done": [str(item) for item in (data.get("done") or [])],
        "pending": {str(key): int(value) for key, value in pending.items()},
    }
    if isinstance(data.get("present"), list):
        loaded["present"] = [str(item) for item in data["present"]]
    return loaded


def save_watch_state(state: dict, path: Path | None = None) -> None:
    file = Path(path) if path else watch_state_path()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def watched_roots(settings: dict) -> list[tuple[Path, str | list[str]]]:
    """Import folders for machines whose watch switch is on. One entry per folder."""
    found: list[tuple[Path, str | list[str]]] = []
    seen: set[str] = set()
    for machine in settings.get("Machines") or []:
        if not isinstance(machine, dict) or not machine.get("watch"):
            continue
        folder = machine_import_folder(settings, machine)
        if not folder:
            continue
        key = _root_key(Path(folder))
        if key in seen:
            continue
        seen.add(key)
        found.append((Path(folder), machine.get("import_folder_regex") or []))
    return found


def matching_children(root: Path, pattern: str | list[str]) -> list[Path]:
    if not root.is_dir():
        return []
    compiled, errors = compile_import_patterns(pattern)
    for message in errors:
        logger.warning("import folder pattern is not valid: %s", message)
    if not compiled:
        return []
    children = []
    try:
        entries = list(root.iterdir())
    except OSError as exc:
        logger.warning("could not list %s: %s", root, exc)
        return []
    for path in entries:
        if path.is_dir() and any(regex.fullmatch(path.name) for regex in compiled):
            children.append(path)
    children.sort(key=lambda item: item.name)
    return children


def _file_count(folder: Path) -> int:
    try:
        return sum(1 for path in folder.iterdir() if path.is_file())
    except OSError:
        return 0


_ACTIVE_SERVICE_LOGS = {"watch_stdout.log", "watch_stderr.log"}


def log_keep_days(settings: dict) -> int:
    watcher = settings.get("Watcher") if isinstance(settings.get("Watcher"), dict) else {}
    try:
        value = int(watcher.get("log_keep_days") if watcher.get("log_keep_days") is not None else 365)
    except (TypeError, ValueError):
        value = 365
    return value if value >= 0 else 365


def prune_service_logs(directory: Path, keep_days: int, now: float | None = None) -> list[Path]:
    """Delete rotated service logs older than ``keep_days``. The active logs stay.

    NSSM renames a log to ``watch_stdout.log.YYYYMMDDHHMMSS`` when the service
    starts. ``keep_days`` of 0 keeps every file.
    """
    if keep_days <= 0 or not directory.is_dir():
        return []
    cutoff = (time.time() if now is None else now) - keep_days * 86400
    removed: list[Path] = []
    try:
        entries = list(directory.iterdir())
    except OSError as exc:
        logger.warning("could not list service logs in %s: %s", directory, exc)
        return []
    for path in entries:
        name = path.name
        if name in _ACTIVE_SERVICE_LOGS or not path.is_file():
            continue
        if not (name.startswith("watch_stdout.log.") or name.startswith("watch_stderr.log.")):
            continue
        try:
            if path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
        except OSError:
            logger.warning("could not remove old service log %s", path, exc_info=True)
            continue
        removed.append(path)
    return removed


def import_keep_months(settings: dict) -> int:
    """How long a case folder stays in the import folder. 0 keeps every folder."""
    watcher = settings.get("Watcher") if isinstance(settings.get("Watcher"), dict) else {}
    try:
        value = int(watcher.get("import_keep_months") if watcher.get("import_keep_months") is not None else 6)
    except (TypeError, ValueError):
        value = 6
    return value if value >= 0 else 6


_STAMP_NAME = re.compile(r"^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})$")
_DASH_NAME = re.compile(r"^(\d{2})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})$")


def _parse_case_name(name: str) -> datetime | None:
    """Case time from YYYYMMDD_hhmmss or yy-MM-dd_hh-mm-ss. A two-digit year is 20xx."""
    match = _STAMP_NAME.fullmatch(name)
    if match:
        parts = [int(item) for item in match.groups()]
    else:
        match = _DASH_NAME.fullmatch(name)
        if not match:
            return None
        year, month, day, hour, minute, second = (int(item) for item in match.groups())
        parts = [2000 + year, month, day, hour, minute, second]
    try:
        return datetime(*parts)
    except ValueError:
        return None


def case_folder_time(path: Path) -> datetime | None:
    """When the case was acquired, from its folder name, or the folder's modified time."""
    parsed = _parse_case_name(path.name)
    if parsed is not None:
        return parsed
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


def _months_before(moment: datetime, months: int) -> datetime:
    month = moment.month - months
    year = moment.year
    while month <= 0:
        month += 12
        year -= 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def remove_old_import_cases(
    root: Path,
    pattern: str | list[str],
    keep_months: int,
    *,
    skip: set[str] | None = None,
    now: datetime | None = None,
) -> list[Path]:
    """Delete immediate case folders older than ``keep_months``.

    ``keep_months`` of 0 keeps every folder. The case time is the folder name
    when it is YYYYMMDD_hhmmss or yy-MM-dd_hh-mm-ss, and the folder's modified
    time otherwise. ``_archived`` is never removed. Names in ``skip`` stay, so
    a folder whose file count has not settled is left alone.
    """
    if keep_months <= 0 or not root.is_dir():
        return []
    cutoff = _months_before(now or datetime.now(), keep_months)
    skipped = skip or set()
    removed: list[Path] = []
    for child in matching_children(root, pattern):
        if child.name == ARCHIVE_DIR or child.name in skipped:
            continue
        if _is_reparse_point(child):
            logger.warning("skipped a link while removing old cases: %s", child)
            continue
        when = case_folder_time(child)
        if when is None or when >= cutoff:
            continue
        try:
            shutil.rmtree(child)
        except OSError:
            logger.warning("could not remove old case folder %s", child, exc_info=True)
            continue
        removed.append(child)
    return removed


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


def _saved_phantom(series: dict, settings: dict) -> str:
    """Phantom recorded for this acquisition setup, when it still applies to this image."""
    folder = output_dir(settings)
    path = selection_file(folder if str(folder) else project_root())
    recorded = PhantomMemory(read_selection_file(path)).phantom_for(series)
    if not recorded:
        return ""
    dim = 3 if int(series.get("dim") or 2) == 3 else 2
    valid = {
        str(item.get("id") or "")
        for item in (settings.get("Phantoms") or [])
        if int(item.get("dim") or 2) == dim and item.get("id")
    }
    return recorded if recorded in valid else ""


def plan_series(series: dict, settings: dict) -> tuple[ImageCase | None, str]:
    """Decide whether this parsed series should be imported and analyzed."""
    series = dict(series)
    if not str(series.get("phantom") or ""):
        series["phantom"] = _saved_phantom(series, settings)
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


def notify_unknown_image(series: dict, settings: dict, *, analyzed_as: str = "", skipped_reason: str = "") -> None:
    """Email the machine's users when an acquired image is not in phantom_selections.json.

    Plans, structure sets, dose, and non-DICOM files are not mailed.
    """
    if not is_image_series(series):
        return
    if _saved_phantom(series, settings):
        return
    if "Already analyzed" in skipped_reason:
        return
    from .emailer import send_unknown_image

    try:
        identified = resolve_case(dict(series, phantom=""), settings)
    except MatchError as exc:
        logger.info("unknown image not emailed: %s", exc)
        return
    if not machine_watch_enabled(settings, identified.device):
        return
    try:
        mailed = send_unknown_image(
            series,
            settings,
            identified.device,
            identified.device_name or identified.device,
            analyzed_as=analyzed_as,
        )
    except Exception:
        logger.exception("unknown-image email failed")
        return
    if mailed.reason:
        logger.info("unknown-image email skipped: %s", mailed.reason)


def _machine_for_import_folder(child: Path, settings: dict) -> tuple[str, str]:
    name = child.parent.name
    for machine in settings.get("Machines") or []:
        if not isinstance(machine, dict):
            continue
        machine_id = str(machine.get("id") or "")
        if machine_id.casefold() == name.casefold():
            return machine_id, str(machine.get("name") or machine_id)
    return "", ""


def notify_processing_error(
    settings: dict,
    device: str,
    device_name: str,
    message: str,
    *,
    phantom: str = "",
    when: str = "",
    folder: str = "",
    source: str = "",
) -> None:
    """Email the machine's users. A missing address or mail server is only logged."""
    from .events import notify_event

    detail = "\n".join(
        part
        for part in (
            f"Machine: {device_name}" if device_name else "",
            f"Phantom: {phantom}" if phantom else "",
            f"Date: {when}" if when else "",
            f"Case folder: {folder}" if folder else "",
            f"Source folder: {source}" if source else "",
            message,
        )
        if part
    )
    notify_event(settings, "error", "Processing failed", detail)
    if not device:
        logger.info("processing error not emailed: machine was not identified")
        return
    from .emailer import send_processing_error

    try:
        mailed = send_processing_error(
            settings,
            device,
            device_name,
            message,
            phantom=phantom,
            when=when,
            folder=folder,
            source=source,
        )
    except Exception:
        logger.exception("processing-error email failed")
        return
    if mailed.reason:
        logger.info("processing-error email skipped: %s", mailed.reason)


def _notify_case_error(case: ImageCase, settings: dict, message: str) -> None:
    notify_processing_error(
        settings,
        case.device,
        case.device_name or case.device,
        message,
        phantom=case.phantom,
        when=case.performed_date,
        folder="" if case.folder is None else str(case.folder),
        source=case.source_folder,
    )


def process_import_folder(child: Path, settings: dict) -> None:
    """Import each ready series in one new case folder, then analyze and push it."""
    from .analysis import run_case
    from .case_index import remember_case
    from .docuforms import submit_case
    from .emailer import send_analysis_report

    try:
        series_list = parse_case_folder(child)
    except Exception as exc:
        logger.exception("failed reading %s", child)
        device, device_name = _machine_for_import_folder(child, settings)
        notify_processing_error(settings, device, device_name, str(exc), source=str(child))
        return
    if not series_list:
        logger.info("no DICOM files in %s", child)
        return
    destination = output_dir(settings)
    for series in series_list:
        series["source_folder"] = str(child)
        saved = _saved_phantom(series, settings)
        case, reason = plan_series(series, settings)
        rerun = (
            case is not None
            and bool(str(destination))
            and files_indicate_analyzed(case_output_dir(destination, case))
        )
        if not saved and not rerun:
            notify_unknown_image(
                series,
                settings,
                analyzed_as="" if case is None else case.phantom,
                skipped_reason="" if case is not None else reason,
            )
        if case is None:
            logger.info("skip %s: %s", child.name, reason)
            continue
        action = "rerunning" if rerun else "importing"
        logger.info("%s %s %s from %s", action, case.device, case.phantom, child.name)
        try:
            store_imported_case(case, destination)
        except Exception as exc:
            logger.exception("import failed for %s", child.name)
            _notify_case_error(case, settings, str(exc))
            continue
        try:
            remember_case(case, destination)
        except OSError:
            logger.warning("could not update the case index for %s", case.folder, exc_info=True)
        try:
            run_case(case, settings, logger.info)
        except Exception as exc:
            logger.exception("analysis failed for %s", case.folder)
            _notify_case_error(case, settings, str(exc))
            continue
        try:
            submit_case(case, settings)
            logger.info("pushed %s to DocuForms", case.folder)
        except Exception as exc:
            logger.exception("DocuForms push failed for %s", case.folder)
            _notify_case_error(case, settings, str(exc))
        try:
            mailed = send_analysis_report(case, settings)
        except Exception as exc:
            logger.exception("report email failed for %s", case.folder)
            _notify_case_error(case, settings, str(exc))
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
    had_present = "present" in state
    last_present = set(state.get("present") or [])
    current_present: list[str] = []
    for root, pattern in watched_roots(settings):
        key = _root_key(root)
        if not root.is_dir():
            logger.warning("import folder is not available: %s", root)
            continue
        children = matching_children(root, pattern)
        names = {child.name for child in children}
        prefix = key + "|"
        if key in seeded:
            for token in list(done):
                if not token.startswith(prefix):
                    continue
                name = token[len(prefix):]
                if name not in names:
                    done.discard(token)
                    pending.pop(token, None)
                    logger.info("%s is no longer in %s", name, root)
        if key not in seeded:
            for child in children:
                token = _folder_key(root, child.name)
                done.add(token)
                current_present.append(token)
            seeded.add(key)
            logger.info("seeded %s existing folder(s) in %s", len(children), root)
        else:
            for child in children:
                token = _folder_key(root, child.name)
                current_present.append(token)
                returned = had_present and token in done and token not in last_present
                if token in done and not returned:
                    continue
                if returned:
                    done.discard(token)
                count = _file_count(child)
                previous = pending.get(token)
                if previous is None:
                    again = " again" if returned else ""
                    logger.info(
                        "found %s%s (%s files); waiting until the file count settles",
                        child.name,
                        again,
                        count,
                    )
                elif previous != count:
                    logger.info("%s now has %s files; waiting until the file count settles", child.name, count)
                if previous == count and count > 0:
                    try:
                        runner(child, settings)
                    except Exception as exc:
                        logger.exception("failed processing %s", child)
                        from .events import notify_event

                        notify_event(settings, "error", f"Failed processing {child.name}", str(exc))
                    done.add(token)
                    pending.pop(token, None)
                    handled.append(child)
                    continue
                pending[token] = count
        pending_names = {
            token[len(prefix):]
            for token in pending
            if token.startswith(prefix)
        }
        removed = remove_old_import_cases(
            root,
            pattern,
            import_keep_months(settings),
            skip=pending_names,
        )
        removed_tokens = set()
        for path in removed:
            token = _folder_key(root, path.name)
            removed_tokens.add(token)
            done.discard(token)
            pending.pop(token, None)
            logger.info(
                "removed %s from %s; older than %s months",
                path.name,
                root,
                import_keep_months(settings),
            )
        if removed_tokens:
            current_present = [token for token in current_present if token not in removed_tokens]
    state["seeded"] = sorted(seeded)
    state["done"] = sorted(done)
    state["pending"] = pending
    state["present"] = sorted(current_present)
    return handled


def log_watched_folders(settings: dict) -> None:
    """Log each watched import folder and the case folders directly inside it."""
    roots = watched_roots(settings)
    if not roots:
        logger.info("no machine has Watch turned on")
        return
    for root, pattern in roots:
        logger.info("watching %s", root)
        if not root.is_dir():
            logger.warning("import folder is not available: %s", root)
            continue
        children = matching_children(root, pattern)
        if not children:
            logger.info("no case folders in %s", root)
            continue
        for child in children:
            logger.info("case folder %s", child.name)


def watch(settings: dict | None = None, *, once: bool = False, state_path: Path | None = None, process=None) -> None:
    """Poll watched import folders until interrupted."""
    from .events import EVENT_ERROR, EVENT_SERVICE_CRASH, EVENT_SERVICE_START, EVENT_SERVICE_STOP, notify_event

    data = settings if settings is not None else load_settings()
    path = Path(state_path) if state_path else watch_state_path()
    state = load_watch_state(path)
    logger.info("watching import folders (poll %ss)", poll_sec(data))
    log_watched_folders(data)
    removed = prune_service_logs(Path.cwd() / "_logs", log_keep_days(data))
    if removed:
        logger.info("removed %s service log(s) older than %s days", len(removed), log_keep_days(data))
    notify_event(data, EVENT_SERVICE_START, "The import watcher is running.")
    outcome = "stop"
    try:
        while True:
            try:
                scan_once(data, state, process=process)
            except Exception as exc:
                logger.exception("watch scan failed")
                notify_event(data, EVENT_ERROR, "Watch scan failed", str(exc))
            save_watch_state(state, path)
            if once:
                return
            time.sleep(poll_sec(data))
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        outcome = "crash"
        logger.exception("watcher crashed")
        notify_event(data, EVENT_SERVICE_CRASH, "The import watcher stopped because of an error.", str(exc))
        raise
    finally:
        if outcome == "stop":
            notify_event(data, EVENT_SERVICE_STOP, "The import watcher has stopped.")
