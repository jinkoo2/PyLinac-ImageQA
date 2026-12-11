import json
import re
import sys

import pytest

from pylinac_imageqa.settings import (
    STAMP_IMPORT_REGEX,
    SettingsError,
    load_settings,
    machine_import_folder,
    normalize,
    project_root,
    settings_path,
)
from pylinac_imageqa.watcher import matching_children


def test_import_folder_is_the_root_plus_the_machine_id():
    data = normalize(
        {
            "import_root_folder": r"\\varianfs\VA_TRANSFER\QA\3.ImagingQA\\",
            "Machines": [
                {
                    "id": "TruebeamSH",
                    "site": "PFCC",
                    "import_base_folder": r"\\varianfs\VA_TRANSFER\QA\TBSH_QA",
                },
                {"id": "Edge", "site": "SBUH"},
            ],
        }
    )
    by_id = {machine["id"]: machine for machine in data["Machines"]}

    assert "import_base_folder" not in by_id["TruebeamSH"]
    assert "import_base_folder" not in by_id["Edge"]
    assert machine_import_folder(data, by_id["TruebeamSH"]) == (
        r"\\varianfs\VA_TRANSFER\QA\3.ImagingQA\TruebeamSH"
    )
    assert machine_import_folder(data, by_id["Edge"]) == r"\\varianfs\VA_TRANSFER\QA\3.ImagingQA\Edge"
    assert machine_import_folder({"import_root_folder": ""}, by_id["Edge"]) == ""
    assert any("\\d{2}" in pattern for pattern in by_id["Edge"]["import_folder_regex"])
    assert STAMP_IMPORT_REGEX in by_id["Edge"]["import_folder_regex"]
    assert re.fullmatch(STAMP_IMPORT_REGEX, "20261210_121900")
    assert data["ConfigFolder"] == ""


def test_packaged_app_reads_settings_beside_the_exe(tmp_path, monkeypatch):
    exe = tmp_path / "PylinacImageQA.exe"
    exe.write_bytes(b"")
    monkeypatch.delenv("PYLINAC_IMAGEQA_SETTINGS", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))

    assert settings_path() == tmp_path / "settings.json"


def test_settings_env_overrides_the_folder_beside_the_exe(tmp_path, monkeypatch):
    exe = tmp_path / "app" / "PylinacImageQA.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    chosen = tmp_path / "shared" / "settings.json"
    monkeypatch.setenv("PYLINAC_IMAGEQA_SETTINGS", str(chosen))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))

    assert settings_path() == chosen


def test_source_checkout_reads_settings_from_the_project_folder(monkeypatch):
    monkeypatch.delenv("PYLINAC_IMAGEQA_SETTINGS", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)

    assert settings_path() == project_root() / "settings.json"


def test_a_machine_can_match_any_of_several_folder_patterns(tmp_path):
    data = normalize(
        {
            "Machines": [
                {
                    "id": "Truebeam",
                    "site": "SBUH",
                    "import_folder_regex": ["^QA_.*$", r"^\d{2}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$"],
                }
            ]
        }
    )
    patterns = data["Machines"][0]["import_folder_regex"]
    assert patterns == ["^QA_.*$", r"^\d{2}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}$"]
    (tmp_path / "QA_monthly").mkdir()
    (tmp_path / "26-12-10_12-00-00").mkdir()
    (tmp_path / "notes").mkdir()

    names = [path.name for path in matching_children(tmp_path, patterns)]

    assert names == ["26-12-10_12-00-00", "QA_monthly"]


def test_invalid_settings_json_reports_the_line(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{\n  "Institution": "A"\n  "OutputFolder": "B"\n}\n', encoding="utf-8")
    with pytest.raises(SettingsError) as caught:
        load_settings(path)
    message = str(caught.value)
    assert "not valid JSON" in message
    assert "Line 3" in message
    assert str(path) in message


def test_config_folder_is_kept():
    data = normalize({"ConfigFolder": r"W:\RadOnc\Planning\Physics QA\ImageQA\configs"})
    assert data["ConfigFolder"] == r"W:\RadOnc\Planning\Physics QA\ImageQA\configs"


def test_users_folder_is_kept():
    data = normalize({"UsersFolder": r"W:\RadOnc\Planning\Physics QA\ImageQA\users"})
    assert data["UsersFolder"] == r"W:\RadOnc\Planning\Physics QA\ImageQA\users"


def test_sites_keep_id_and_logo_and_drop_duplicates():
    data = normalize(
        {
            "Sites": [
                {"id": " PFCC ", "logo_file": r"W:\logos\pfcc.jpg"},
                {"id": "pfcc", "logo_file": r"W:\logos\other.jpg"},
                {"id": "", "logo_file": r"W:\logos\blank.jpg"},
                "SBUH",
                {"id": "SBUH", "logo_file": ""},
            ]
        }
    )
    assert data["Sites"] == [
        {"id": "PFCC", "logo_file": r"W:\logos\pfcc.jpg"},
        {"id": "SBUH", "logo_file": ""},
    ]


def test_save_settings_writes_sites(tmp_path):
    from pylinac_imageqa.settings import save_settings

    path = tmp_path / "settings.json"
    path.write_text("{}\n", encoding="utf-8")
    save_settings(
        {"OutputFolder": str(tmp_path), "Sites": [{"id": "PFCC", "logo_file": "logo.jpg"}]},
        path,
    )
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["Sites"] == [{"id": "PFCC", "logo_file": "logo.jpg"}]


def test_site_logo_file_uses_an_existing_file(tmp_path):
    from pylinac_imageqa.settings import site_logo_file

    logo = tmp_path / "pfcc.jpg"
    logo.write_bytes(b"jpg")
    settings = {
        "Sites": [
            {"id": "PFCC", "logo_file": str(logo)},
            {"id": "SBUH", "logo_file": str(tmp_path / "missing.jpg")},
        ]
    }
    assert site_logo_file(settings, "pfcc") == str(logo)
    assert site_logo_file(settings, "SBUH") == ""
    assert site_logo_file(settings, "Other") == ""


def test_packaged_app_creates_users_beside_the_exe(tmp_path, monkeypatch):
    exe = tmp_path / "PylinacImageQA.exe"
    exe.write_bytes(b"")
    monkeypatch.delenv("PYLINAC_IMAGEQA_SETTINGS", raising=False)
    monkeypatch.delenv("PYLINAC_IMAGEQA_USERS_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    from pylinac_imageqa.users import users_dir

    folder = users_dir()

    assert folder == tmp_path / "_users"
    assert folder.is_dir()


def test_users_folder_selects_where_profiles_are_stored(tmp_path, monkeypatch):
    people = tmp_path / "people"
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"UsersFolder": str(people)}), encoding="utf-8")
    monkeypatch.setenv("PYLINAC_IMAGEQA_SETTINGS", str(settings))
    monkeypatch.delenv("PYLINAC_IMAGEQA_USERS_DIR", raising=False)
    from pylinac_imageqa.users import users_dir

    assert users_dir() == people


def test_packaged_app_creates_configs_beside_the_exe(tmp_path, monkeypatch):
    exe = tmp_path / "PylinacImageQA.exe"
    exe.write_bytes(b"")
    monkeypatch.delenv("PYLINAC_IMAGEQA_SETTINGS", raising=False)
    monkeypatch.delenv("PYLINAC_IMAGEQA_CONFIG_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    from pylinac_imageqa.analysis import bundled_configs_dir, configs_dir

    folder = configs_dir()
    shipped = next(bundled_configs_dir().glob("config.*.json"))
    kept = folder / shipped.name
    kept.write_text('{"kept": true}\n', encoding="utf-8")
    again = configs_dir()

    assert folder == tmp_path / "_configs"
    assert folder.is_dir()
    assert again == folder
    assert (folder / shipped.name).read_text(encoding="utf-8") == '{"kept": true}\n'
    assert any(path.is_file() for path in folder.rglob("*") if path != kept)


def test_config_folder_selects_the_config_file(tmp_path, monkeypatch):
    central = tmp_path / "central"
    central.mkdir()
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"ConfigFolder": str(central)}), encoding="utf-8")
    monkeypatch.setenv("PYLINAC_IMAGEQA_SETTINGS", str(settings))
    from pylinac_imageqa.analysis import configs_dir, phantom_config_file

    assert configs_dir() == central
    assert phantom_config_file("SBUH", "Truebeam", "QC3") == central / "config.sbuh.truebeam.qc3.json"
