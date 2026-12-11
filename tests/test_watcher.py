import json
import logging
import os
import time
from pathlib import Path

from pylinac_imageqa.phantom_memory import remember_in_file, selection_file
from pylinac_imageqa.watcher import (
    notify_processing_error,
    notify_unknown_image,
    plan_series,
    process_import_folder,
    prune_service_logs,
    scan_once,
    watch,
)


def _settings(folder: Path, *, watch: bool = True, auto: bool = True) -> dict:
    return {
        "import_root_folder": str(folder),
        "OutputFolder": str(folder / "out"),
        "Machines": [
            {
                "id": "Truebeam",
                "name": "TrueBeam",
                "site": "SBUH",
                "serial": "H192878",
                "station_names": ["TrueBeam"],
                "import_folder_regex": ".*",
                "watch": watch,
                "auto_process": ["QC3"] if auto else [],
            }
        ],
        "Phantoms": [
            {"id": "QC3", "name": "Standard Imaging QC-3 (MV)", "dim": 2},
        ],
        "Watcher": {"poll_sec": 15},
    }


def _series(**kwargs):
    base = {
        "station": "TrueBeam",
        "serial": "H192878",
        "operator": "Kim^Jinkoo",
        "date": "2026-11-27",
        "time": "09:00:00",
        "dim": 2,
        "description": "QC-3",
        "protocol": "",
        "study_description": "",
        "modality": "RTIMAGE",
        "source_folder": "C:/in",
        "files": ["a.dcm"],
    }
    base.update(kwargs)
    return base


def test_an_already_analyzed_case_is_planned_again(tmp_path: Path):
    settings = _settings(tmp_path)
    folder = tmp_path / "out" / "sbuh_truebeam_qc3" / "20261127_090000"
    folder.mkdir(parents=True)
    (folder / "result.pdf").write_bytes(b"%PDF")

    case, reason = plan_series(_series(), settings)

    assert reason == ""
    assert case is not None
    assert case.phantom == "QC3"


def test_plan_requires_watch_and_auto_process(tmp_path: Path):
    case, reason = plan_series(_series(), _settings(tmp_path))
    assert reason == ""
    assert case is not None
    assert case.phantom == "QC3"

    skipped, reason = plan_series(_series(), _settings(tmp_path, watch=False))
    assert skipped is None
    assert "watch is off" in reason

    skipped, reason = plan_series(_series(), _settings(tmp_path, auto=False))
    assert skipped is None
    assert "automatic processing is off for" in reason


def test_an_unknown_image_is_emailed_for_2d_and_3d(tmp_path: Path, monkeypatch):
    sent = []

    def fake_send(settings, recipients, subject, body, attachment=None):
        sent.append((recipients, subject, body, attachment))

    monkeypatch.setattr("pylinac_imageqa.emailer.send_message", fake_send)
    monkeypatch.setattr(
        "pylinac_imageqa.emailer.report_recipients",
        lambda settings, device, root=None: ["physicist@hospital.edu"],
    )
    settings = _settings(tmp_path)
    settings["Email"] = {"from_user": "qa", "domain": "hospital.edu", "host": "smtp.local", "port": 25}
    settings["Phantoms"].append({"id": "LasVegas", "name": "Las Vegas (MV)", "dim": 2})
    settings["Phantoms"].append({"id": "CatPhan", "name": "CatPhan", "dim": 3})
    flat = _series(description="open field", patient="QA Phantom")
    case, reason = plan_series(flat, settings)
    assert case is None
    notify_unknown_image(flat, settings, skipped_reason=reason)
    volume = _series(dim=3, modality="CT", description="open field", patient="QA Phantom", files=["a.dcm"] * 4)
    notify_unknown_image(volume, settings, analyzed_as="CatPhan")

    assert len(sent) == 2
    assert sent[0][0] == ["physicist@hospital.edu"]
    assert "unknown 2D" in sent[0][1]
    assert "phantom_selections.json" in sent[0][2]
    assert "QA Phantom" in sent[0][2]
    assert "was not imported" in sent[0][2]
    assert sent[0][3] is None
    assert "unknown 3D" in sent[1][1]
    assert "CatPhan" in sent[1][2]


def test_plans_structure_sets_and_nondicom_files_are_not_emailed(tmp_path: Path, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "pylinac_imageqa.emailer.send_message",
        lambda *args, **kwargs: sent.append(args),
    )
    settings = _settings(tmp_path)
    settings["Email"] = {"from_user": "qa", "domain": "hospital.edu", "host": "smtp.local", "port": 25}
    for modality, filename in (
        ("RTPLAN", "RP.plan.dcm"),
        ("RTSTRUCT", "RS.struct.dcm"),
        ("RTDOSE", "RD.dose.dcm"),
        ("", "photo.jpg"),
    ):
        notify_unknown_image(_series(modality=modality, files=[filename], description=""), settings)

    assert sent == []


def test_a_saved_phantom_is_not_an_unknown_image_email(tmp_path: Path, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "pylinac_imageqa.emailer.send_message",
        lambda *args, **kwargs: sent.append(args),
    )
    settings = _settings(tmp_path)
    settings["Email"] = {"from_user": "qa", "domain": "hospital.edu", "host": "smtp.local", "port": 25}
    series = _series(patient="Phantom", plan_name="Imaging1", beam_name="MV Quality 1", beam_number="5")
    remember_in_file(selection_file(tmp_path / "out"), series, "QC3")

    notify_unknown_image(series, settings)

    assert sent == []


def _capture_mail(monkeypatch):
    sent = []

    def fake_send(settings, recipients, subject, body, attachment=None):
        sent.append((recipients, subject, body, attachment))

    monkeypatch.setattr("pylinac_imageqa.emailer.send_message", fake_send)
    monkeypatch.setattr(
        "pylinac_imageqa.emailer.report_recipients",
        lambda settings, device, root=None: ["physicist@hospital.edu"],
    )
    return sent


def test_a_missing_phantom_config_is_emailed(tmp_path: Path, monkeypatch):
    sent = _capture_mail(monkeypatch)
    settings = _settings(tmp_path)
    settings["Email"] = {"from_user": "qa", "domain": "hospital.edu", "host": "smtp.local", "port": 25}
    series = _series(description="QC-3", patient="QA Phantom", plan_name="Imaging1", beam_name="MV Quality 1", beam_number="5")
    remember_in_file(selection_file(tmp_path / "out"), series, "QC3")
    child = tmp_path / "Truebeam" / "26-12-10_12-00-00"
    child.mkdir(parents=True)

    monkeypatch.setattr("pylinac_imageqa.watcher.parse_case_folder", lambda folder: [series])

    def store(case, destination, on_file=None):
        case.folder = tmp_path / "out" / "case"
        case.folder.mkdir(parents=True)
        return case

    monkeypatch.setattr("pylinac_imageqa.watcher.store_imported_case", store)

    def fail_run(case, run_settings, log):
        raise FileNotFoundError("Phantom config not found: config.sbuh.truebeam.qc3.json")

    monkeypatch.setattr("pylinac_imageqa.analysis.run_case", fail_run)
    process_import_folder(child, settings)

    assert len(sent) == 1
    assert sent[0][0] == ["physicist@hospital.edu"]
    assert sent[0][1].startswith("ImageQA error")
    assert "Phantom config not found" in sent[0][2]
    assert "QC3" in sent[0][2]
    assert sent[0][3] is None


def test_a_docuforms_failure_is_emailed(tmp_path: Path, monkeypatch):
    sent = _capture_mail(monkeypatch)
    settings = _settings(tmp_path)
    settings["Email"] = {"from_user": "qa", "domain": "hospital.edu", "host": "smtp.local", "port": 25}
    notify_processing_error(
        settings,
        "Truebeam",
        "TrueBeam",
        "DocuForms could not save the case.",
        phantom="QC3",
        when="2026-11-27",
    )
    assert sent[0][1].startswith("ImageQA error")
    assert "DocuForms could not save the case." in sent[0][2]


def test_plan_uses_a_saved_phantom_selection(tmp_path: Path):
    settings = _settings(tmp_path)
    settings["Phantoms"].append({"id": "LasVegas", "name": "Las Vegas (MV)", "dim": 2})
    settings["Machines"][0]["auto_process"] = ["LasVegas"]
    series = _series(
        description="QC-3",
        patient="Phantom",
        plan_name="Imaging1",
        beam_name="MV Quality 1",
        beam_number="5",
    )
    remember_in_file(selection_file(tmp_path / "out"), series, "LasVegas")

    case, reason = plan_series(series, settings)

    assert reason == ""
    assert case is not None
    assert case.phantom == "LasVegas"


def test_first_scan_seeds_existing_folders_and_later_scans_wait_for_files(tmp_path: Path):
    old = tmp_path / "Truebeam" / "old-case"
    old.mkdir(parents=True)
    (old / "a.dcm").write_bytes(b"")
    settings = _settings(tmp_path)
    state: dict = {}
    seen: list[str] = []

    def process(child: Path, _settings_arg: dict) -> None:
        seen.append(child.name)

    assert scan_once(settings, state, process) == []
    assert seen == []
    assert any(item.endswith("|old-case") for item in state["done"])

    new = tmp_path / "Truebeam" / "new-case"
    new.mkdir()
    (new / "a.dcm").write_bytes(b"")
    assert scan_once(settings, state, process) == []
    assert seen == []
    assert scan_once(settings, state, process) == [new]
    assert seen == ["new-case"]
    assert scan_once(settings, state, process) == []


def test_a_case_folder_dropped_again_is_processed(tmp_path: Path):
    case = tmp_path / "Truebeam" / "again"
    case.mkdir(parents=True)
    (case / "a.dcm").write_bytes(b"1")
    settings = _settings(tmp_path)
    state: dict = {}
    seen: list[str] = []

    def process(child: Path, _settings_arg: dict) -> None:
        seen.append(child.name)

    scan_once(settings, state, process)
    assert seen == []
    for path in case.iterdir():
        path.unlink()
    case.rmdir()
    scan_once(settings, state, process)
    assert not any(item.endswith("|again") for item in state["done"])

    case.mkdir()
    (case / "a.dcm").write_bytes(b"1")
    assert scan_once(settings, state, process) == []
    assert scan_once(settings, state, process) == [case]
    assert seen == ["again"]


def test_old_import_case_folders_are_removed(tmp_path: Path):
    settings = _settings(tmp_path)
    settings["Machines"][0]["import_folder_regex"] = r"^\d{8}_\d{6}$|^\d{2}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$"
    settings["Watcher"]["import_keep_months"] = 6
    root = tmp_path / "Truebeam"
    old = root / "20200101_120000"
    dashed = root / "20-01-01_12-00-00"
    recent = root / "20261210_121900"
    archived = root / "_archived" / "20200101_120000"
    for path in (old, dashed, recent, archived):
        path.mkdir(parents=True)
        (path / "a.dcm").write_bytes(b"x")

    scan_once(settings, {}, lambda *_args: None)

    assert not old.exists()
    assert not dashed.exists()
    assert recent.is_dir()
    assert (archived / "a.dcm").is_file()


def test_an_old_case_stays_until_the_file_count_settles(tmp_path: Path):
    root = tmp_path / "Truebeam"
    recent = root / "20261210_121900"
    recent.mkdir(parents=True)
    (recent / "a.dcm").write_bytes(b"x")
    settings = _settings(tmp_path)
    settings["Machines"][0]["import_folder_regex"] = r"^\d{8}_\d{6}$"
    settings["Watcher"]["import_keep_months"] = 6
    state: dict = {}
    seen: list[str] = []
    scan_once(settings, state, lambda child, _settings_arg: seen.append(child.name))

    old = root / "20200101_120000"
    old.mkdir()
    (old / "a.dcm").write_bytes(b"x")
    assert scan_once(settings, state, lambda *_args: None) == []
    assert old.is_dir()

    assert scan_once(settings, state, lambda child, _settings_arg: seen.append(child.name)) == [old]
    assert seen == ["20200101_120000"]
    assert not old.exists()


def test_import_keep_months_zero_keeps_old_cases(tmp_path: Path):
    settings = _settings(tmp_path)
    settings["Machines"][0]["import_folder_regex"] = r"^\d{8}_\d{6}$"
    settings["Watcher"]["import_keep_months"] = 0
    old = tmp_path / "Truebeam" / "20200101_120000"
    old.mkdir(parents=True)
    (old / "a.dcm").write_bytes(b"x")

    scan_once(settings, {}, lambda *_args: None)

    assert old.is_dir()


def test_a_folder_without_a_date_uses_its_modified_time(tmp_path: Path):
    settings = _settings(tmp_path)
    settings["Watcher"]["import_keep_months"] = 6
    root = tmp_path / "Truebeam"
    loose = root / "loose"
    fresh = root / "fresh"
    archived = root / "_archived" / "old"
    for path in (loose, fresh, archived):
        path.mkdir(parents=True)
        (path / "a.dcm").write_bytes(b"x")
    old_time = time.time() - 400 * 86400
    os.utime(loose, (old_time, old_time))
    os.utime(archived.parent, (old_time, old_time))

    scan_once(settings, {}, lambda *_args: None)

    assert not loose.exists()
    assert fresh.is_dir()
    assert (archived / "a.dcm").is_file()


def test_rotated_service_logs_older_than_a_year_are_removed(tmp_path: Path):
    logs = tmp_path / "_logs"
    logs.mkdir()
    active = logs / "watch_stdout.log"
    recent = logs / "watch_stdout.log.20261210120000"
    old = logs / "watch_stderr.log.20200101000000"
    other = logs / "notes.txt"
    for path in (active, recent, old, other):
        path.write_text("x", encoding="utf-8")
    now = 1_800_000_000.0
    os.utime(old, (now - 400 * 86400, now - 400 * 86400))
    os.utime(recent, (now - 10 * 86400, now - 10 * 86400))

    removed = prune_service_logs(logs, 365, now=now)

    assert removed == [old]
    assert active.is_file()
    assert recent.is_file()
    assert other.is_file()
    assert not old.exists()
    assert prune_service_logs(logs, 0, now=now) == []


def test_watch_lists_case_folders_and_skips_archived(tmp_path: Path, caplog):
    settings = _settings(tmp_path)
    settings["Machines"][0]["import_folder_regex"] = r"^\d{8}_\d{6}$"
    root = tmp_path / "Truebeam"
    (root / "20261210_121900").mkdir(parents=True)
    (root / "_archived" / "20261202_165426").mkdir(parents=True)

    with caplog.at_level(logging.INFO, logger="pylinac_imageqa.watcher"):
        watch(settings, once=True, state_path=tmp_path / "state.json")

    text = caplog.text
    assert "watching import folders" in text
    assert f"watching {root}" in text
    assert "case folder 20261210_121900" in text
    assert "_archived" not in text


def test_watch_state_round_trip_keys_are_json(tmp_path: Path):
    state = {"seeded": ["C:\\qa"], "done": ["C:\\qa|one"], "pending": {"C:\\qa|two": 3}}
    text = json.dumps(state)
    assert "one" in text
