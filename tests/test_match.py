"""Machine, site, date, and phantom are filled from the DICOM header."""

from pylinac_imageqa.match import MatchError, guess_phantom, resolve_case
from pylinac_imageqa.settings import DEFAULT_PHANTOMS


MACHINES = [
    {
        "id": "Truebeam",
        "name": "TrueBeam",
        "site": "SBUH",
        "serial": "H192878",
        "station_names": ["TrueBeam"],
    },
    {
        "id": "TruebeamSH",
        "name": "TrueBeamSH",
        "site": "PFCC",
        "serial": "H193707",
        "station_names": ["TrueBeamSH"],
    },
]


def _settings():
    return {"Machines": MACHINES, "Phantoms": DEFAULT_PHANTOMS}


def _series(**kwargs):
    base = {
        "station": "",
        "serial": "",
        "operator": "Kim^Jinkoo",
        "date": "2026-07-29",
        "time": "12:17:48",
        "dim": 3,
        "description": "CatPhan",
        "protocol": "",
        "study_description": "",
        "modality": "CT",
        "source_folder": "C:/in",
        "files": ["a.dcm", "b.dcm"],
    }
    base.update(kwargs)
    return base


def test_serial_sets_machine_and_site():
    case = resolve_case(_series(serial="H193707", station="something-else"), _settings())
    assert case.device == "TruebeamSH"
    assert case.site == "PFCC"
    assert case.device_name == "TrueBeamSH"
    assert case.performed_by == "Kim Jinkoo"
    assert case.performed_date == "2026-07-29"
    assert case.phantom == "CatPhan"


def test_station_name_is_used_when_serial_is_absent():
    case = resolve_case(_series(station="TrueBeam", serial="", dim=2, description="QC-kV"), _settings())
    assert case.device == "Truebeam"
    assert case.site == "SBUH"
    assert case.phantom == "QCkV"


def test_unknown_machine_names_the_dicom_tags():
    try:
        resolve_case(_series(station="NO-SUCH", serial="NO-SUCH"), _settings())
    except MatchError as exc:
        text = str(exc)
    else:
        raise AssertionError("expected MatchError")
    assert "NO-SUCH" in text
    assert "StationName" in text


def test_fc2_description_selects_fc2mv():
    assert guess_phantom("FC-2", 2, DEFAULT_PHANTOMS) == "FC2MV"
    assert guess_phantom("Light Rad FC2", 2, DEFAULT_PHANTOMS) == "FC2MV"


def test_two_dimensional_without_a_name_stays_unset():
    assert guess_phantom("daily qa", 2, DEFAULT_PHANTOMS) == ""


def test_only_3d_phantom_is_selected_for_a_volume():
    assert guess_phantom("", 3, DEFAULT_PHANTOMS) == "CatPhan"
