import json
from pathlib import Path

from pylinac_imageqa.watcher import plan_series, scan_once


def _settings(folder: Path, *, watch: bool = True, auto: bool = True) -> dict:
    return {
        "OutputFolder": str(folder / "out"),
        "Machines": [
            {
                "id": "Truebeam",
                "name": "TrueBeam",
                "site": "SBUH",
                "serial": "H192878",
                "station_names": ["TrueBeam"],
                "import_base_folder": str(folder),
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


def test_first_scan_seeds_existing_folders_and_later_scans_wait_for_files(tmp_path: Path):
    old = tmp_path / "old-case"
    old.mkdir()
    (old / "a.dcm").write_bytes(b"")
    settings = _settings(tmp_path)
    state: dict = {}
    seen: list[str] = []

    def process(child: Path, _settings_arg: dict) -> None:
        seen.append(child.name)

    assert scan_once(settings, state, process) == []
    assert seen == []
    assert any(item.endswith("|old-case") for item in state["done"])

    new = tmp_path / "new-case"
    new.mkdir()
    (new / "a.dcm").write_bytes(b"")
    assert scan_once(settings, state, process) == []
    assert seen == []
    assert scan_once(settings, state, process) == [new]
    assert seen == ["new-case"]
    assert scan_once(settings, state, process) == []


def test_watch_state_round_trip_keys_are_json(tmp_path: Path):
    state = {"seeded": ["C:\\qa"], "done": ["C:\\qa|one"], "pending": {"C:\\qa|two": 3}}
    text = json.dumps(state)
    assert "one" in text
