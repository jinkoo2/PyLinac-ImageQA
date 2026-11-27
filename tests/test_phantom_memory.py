from pylinac_imageqa.match import resolve_case
from pathlib import Path

from pylinac_imageqa.phantom_memory import (
    PhantomMemory,
    acquisition_signature,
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
