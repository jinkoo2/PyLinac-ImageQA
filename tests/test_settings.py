import json

from pylinac_imageqa.settings import (
    EDGE_MONTHLY_IMPORT_FOLDER,
    TBSH_IMPORT_FOLDER,
    normalize,
)


def test_import_folders_default_by_machine():
    data = normalize(
        {
            "Machines": [
                {"id": "TruebeamSH", "site": "PFCC"},
                {"id": "Edge", "site": "SBUH"},
            ]
        }
    )
    by_id = {machine["id"]: machine for machine in data["Machines"]}

    assert by_id["TruebeamSH"]["import_base_folder"] == TBSH_IMPORT_FOLDER
    assert by_id["Edge"]["import_base_folder"] == EDGE_MONTHLY_IMPORT_FOLDER
    assert "\\d{2}" in by_id["Edge"]["import_folder_regex"]
    assert data["ConfigFolder"] == ""


def test_config_folder_is_kept():
    data = normalize({"ConfigFolder": r"W:\RadOnc\Planning\Physics QA\ImageQA\configs"})
    assert data["ConfigFolder"] == r"W:\RadOnc\Planning\Physics QA\ImageQA\configs"


def test_users_folder_is_kept():
    data = normalize({"UsersFolder": r"W:\RadOnc\Planning\Physics QA\ImageQA\users"})
    assert data["UsersFolder"] == r"W:\RadOnc\Planning\Physics QA\ImageQA\users"


def test_users_folder_selects_where_profiles_are_stored(tmp_path, monkeypatch):
    people = tmp_path / "people"
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"UsersFolder": str(people)}), encoding="utf-8")
    monkeypatch.setenv("PYLINAC_IMAGEQA_SETTINGS", str(settings))
    monkeypatch.delenv("PYLINAC_IMAGEQA_USERS_DIR", raising=False)
    from pylinac_imageqa.users import users_dir

    assert users_dir() == people


def test_config_folder_selects_the_config_file(tmp_path, monkeypatch):
    central = tmp_path / "central"
    central.mkdir()
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"ConfigFolder": str(central)}), encoding="utf-8")
    monkeypatch.setenv("PYLINAC_IMAGEQA_SETTINGS", str(settings))
    from pylinac_imageqa.analysis import configs_dir, phantom_config_file

    assert configs_dir() == central
    assert phantom_config_file("SBUH", "Truebeam", "QC3") == central / "config.sbuh.truebeam.qc3.json"
