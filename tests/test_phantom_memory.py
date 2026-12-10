from pylinac_imageqa.match import resolve_case
from pathlib import Path

import json

from pylinac_imageqa.phantom_memory import (
    PhantomMemory,
    acquisition_signature,
    dump_selections,
    load_selections,
    read_selection_file,
    remember_in_file,
    selection_file,
)
from pylinac_imageqa.settings import DEFAULT_PHANTOMS


def _series(**kwargs):
    base = {
        "dim": 2,
        "patient": "Phantom",
        "modality": "RTIMAGE",
        "description": "MV_0_1a",
        "date": "2026-11-12",
        "time": "12:26:35",
        "plan_file": "RP.Imaging1.dcm",
        "plan_name": "Imaging1",
        "beam_name": "MV Quality 1",
        "beam_number": "5",
        "operator": "jkim20",
        "station": "TrueBeamSH",
        "files": ["a.dcm"],
        "serial": "H193707",
    }
    base.update(kwargs)
    return base


def test_signature_ignores_date_time_operator_and_description():
    first = _series()
    later = _series(
        date="2026-12-01",
        time="08:00:00",
        operator="someoneelse",
        description="MV_0_1b",
        files=["other.dcm"],
    )
    assert acquisition_signature(first) == acquisition_signature(later)


def test_signature_ignores_the_plan_file_name():
    renamed = _series(plan_file="RP.renamed.dcm")
    assert acquisition_signature(_series()) == acquisition_signature(renamed)
    memory = PhantomMemory()
    memory.remember(_series(), "LasVegas")
    assert memory.phantom_for(renamed) == "LasVegas"


def test_signature_changes_with_beam_name():
    assert acquisition_signature(_series()) != acquisition_signature(_series(beam_name="Light-RadScaleMV"))


def test_memory_returns_blank_until_a_choice_is_recorded():
    memory = PhantomMemory()
    series = _series()
    assert memory.phantom_for(series) == ""
    memory.remember(series, "LasVegas")
    assert memory.phantom_for(_series(date="2027-01-01", operator="")) == "LasVegas"
    memory.remember(series, "")
    assert memory.phantom_for(series) == ""


def test_shared_file_keeps_choices_from_both_saves(tmp_path: Path):
    path = selection_file(tmp_path)
    remember_in_file(path, _series(), "LasVegas")
    remember_in_file(path, _series(beam_name="Light-RadScaleMV", beam_number="7"), "FC2MV")
    stored = read_selection_file(path)
    assert stored[acquisition_signature(_series())] == "LasVegas"
    assert stored[acquisition_signature(_series(beam_name="Light-RadScaleMV", beam_number="7"))] == "FC2MV"
    assert path.name == "phantom_selections.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert [item["phantom"] for item in saved["selections"]] == ["FC2MV", "LasVegas"]
    assert saved["selections"][1]["beam_name"] == "MV Quality 1"
    assert saved["selections"][1]["plan_name"] == "Imaging1"
    assert saved["selections"][1]["file_count"] == 1
    assert "plan_file" not in saved["selections"][1]
    assert "date" not in saved["selections"][1]


def test_a_setup_key_that_contains_a_line_break_is_preserved():
    series = _series(beam_name="Imaging1\n")
    signature = acquisition_signature(series)
    stored = load_selections(json.dumps({signature: "CatPhan"}))
    assert stored[signature] == "CatPhan"
    saved = json.loads(dump_selections(stored))
    record = saved["selections"][0]
    assert record["beam_name"] == "Imaging1\n"
    assert record["station"] == "TrueBeamSH"
    assert record["file_count"] == 1
    assert record["phantom"] == "CatPhan"
    assert "signature" not in record
    assert load_selections(json.dumps(saved))[signature] == "CatPhan"


def test_a_saved_plan_file_is_ignored():
    record = {
        "dim": 2,
        "patient": "Phantom",
        "modality": "RTIMAGE",
        "plan_file": "RP.old-name.dcm",
        "plan_name": "Imaging1",
        "beam_name": "MV Quality 1",
        "beam_number": "5",
        "station": "TrueBeamSH",
        "file_count": 1,
        "phantom": "LasVegas",
    }
    stored = load_selections(json.dumps({"selections": [record]}))
    assert stored[acquisition_signature(_series(plan_file="RP.new-name.dcm"))] == "LasVegas"
    saved = json.loads(dump_selections(stored))
    assert "plan_file" not in saved["selections"][0]


def test_old_signature_file_still_loads():
    raw = json.dumps({acquisition_signature(_series()): "LasVegas"})
    stored = load_selections(raw)
    assert stored[acquisition_signature(_series())] == "LasVegas"


def test_recorded_phantom_is_used_for_the_case():
    settings = {
        "Machines": [
            {
                "id": "TruebeamSH",
                "name": "TrueBeamSH",
                "site": "PFCC",
                "serial": "H193707",
                "station_names": ["TrueBeamSH"],
            }
        ],
        "Phantoms": DEFAULT_PHANTOMS,
    }
    case = resolve_case(_series(phantom="LasVegas"), settings)
    assert case.phantom == "LasVegas"


def test_phantom_from_another_dimension_is_ignored():
    settings = {
        "Machines": [
            {
                "id": "TruebeamSH",
                "name": "TrueBeamSH",
                "site": "PFCC",
                "serial": "H193707",
                "station_names": ["TrueBeamSH"],
            }
        ],
        "Phantoms": DEFAULT_PHANTOMS,
    }
    case = resolve_case(_series(dim=2, description="daily", phantom="CatPhan"), settings)
    assert case.phantom == ""
