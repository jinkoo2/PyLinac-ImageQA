import json
from pathlib import Path

from pylinac_imageqa.cases import (
    ImageCase,
    case_matches_filter,
    case_output_dir,
    list_cases,
    load_case,
    parse_group_dir,
    delete_case_folder,
    prepare_inputs,
    store_imported_case,
    write_case,
)
from pylinac_imageqa.settings import DEFAULT_PHANTOMS


def test_group_name_parses_site_device_and_phantom():
    assert parse_group_dir("pfcc_truebeamsh_catphan", ["CatPhan", "LasVegas"]) == (
        "pfcc",
        "truebeamsh",
        "CatPhan",
    )
    assert parse_group_dir("pfcc_truebeamsh_lasvegas", ["CatPhan", "LasVegas"])[2] == "LasVegas"


def test_old_fc2_folder_opens_as_fc2mv(tmp_path: Path):
    folder = tmp_path / "sbuh_truebeam_fc2" / "20250528_174429"
    folder.mkdir(parents=True)
    (folder / "case.json").write_text(json.dumps({"site": "SBUH", "device": "Truebeam", "phantom": "FC2", "dim": 2}), encoding="utf-8")
    (folder / "input.dcm").write_bytes(b"")
    loaded = load_case(folder, DEFAULT_PHANTOMS)
    assert loaded is not None
    assert loaded.phantom == "FC2MV"

    legacy = tmp_path / "sbuh_edge_fc2" / "20240101_000000"
    legacy.mkdir(parents=True)
    (legacy / "input.dcm").write_bytes(b"")
    from_folder = load_case(legacy, DEFAULT_PHANTOMS)
    assert from_folder is not None
    assert from_folder.phantom == "FC2MV"


def test_output_folder_uses_site_device_phantom_and_stamp(tmp_path: Path):
    case = ImageCase(
        site="PFCC",
        device="TruebeamSH",
        phantom="CatPhan",
        performed_date="2026-07-29",
        performed_time="12:17:48",
    )
    assert case_output_dir(tmp_path, case) == tmp_path / "pfcc_truebeamsh_catphan" / "20260729_121748"


def test_round_trip_and_old_result_folder(tmp_path: Path):
    case = ImageCase(
        site="PFCC",
        device="TruebeamSH",
        device_name="TrueBeamSH",
        phantom="CatPhan",
        dim=3,
        performed_by="Jinkoo",
        performed_date="2026-07-29",
        performed_time="12:17:48",
        files=["C:/missing/a.dcm"],
        status="new",
    )
    case.folder = case_output_dir(tmp_path, case)
    write_case(case)
    loaded = load_case(case.folder, DEFAULT_PHANTOMS)
    assert loaded is not None
    assert loaded.site == "PFCC"
    assert loaded.performed_by == "Jinkoo"
    assert loaded.status == "new"

    old = tmp_path / "sbuh_truebeam_qckv" / "20240102_030405"
    old.mkdir(parents=True)
    (old / "result.json").write_text(
        json.dumps(
            {
                "device_id": "SBUH|Truebeam",
                "performed_by": "Ting",
                "performed_on": "2024-01-02",
            }
        ),
        encoding="utf-8",
    )
    (old / "input.dcm").write_bytes(b"")
    found = list_cases(tmp_path, DEFAULT_PHANTOMS)
    by_folder = {item.folder.name: item for item in found}
    assert by_folder["20260729_121748"].device == "TruebeamSH"
    legacy = by_folder["20240102_030405"]
    assert legacy.status == "analyzed"
    assert legacy.site == "SBUH"
    assert legacy.phantom.lower() == "qckv"
    assert legacy.dim == 2
    opened = load_case(old, DEFAULT_PHANTOMS)
    assert opened is not None
    assert opened.performed_by == "Ting"
    assert opened.device == "Truebeam"


def test_case_filter_matches_any_column(tmp_path: Path):
    catphan = ImageCase(
        device="TruebeamSH",
        device_name="TrueBeamSH",
        phantom="CatPhan",
        status="analyzed",
        performed_date="2026-11-12",
        folder=tmp_path / "20261112_124213",
    )
    lasvegas = ImageCase(
        device="TruebeamSH",
        device_name="TrueBeamSH",
        phantom="LasVegas",
        status="new",
        performed_date="2025-12-31",
        folder=tmp_path / "20251231_142118",
    )
    assert case_matches_filter(catphan, "cat")
    assert not case_matches_filter(lasvegas, "cat")
    assert case_matches_filter(catphan, "2026")
    assert not case_matches_filter(lasvegas, "2026")
    assert case_matches_filter(lasvegas, "NEW")
    assert not case_matches_filter(catphan, "new")
    assert case_matches_filter(catphan, "")


def test_delete_case_folder_stays_inside_the_output_folder(tmp_path: Path):
    output = tmp_path / "out"
    folder = output / "pfcc_truebeamsh_catphan" / "20261112_124213"
    folder.mkdir(parents=True)
    (folder / "input.dcm").write_text("dicom", encoding="utf-8")
    case = ImageCase(folder=folder)
    delete_case_folder(case, output)
    assert not folder.exists()
    outside = ImageCase(folder=tmp_path / "elsewhere")
    (tmp_path / "elsewhere").mkdir()
    try:
        delete_case_folder(outside, output)
    except ValueError:
        return
    raise AssertionError("delete should refuse a folder outside the output folder")


def test_import_copies_dicom_files_into_the_case_folder(tmp_path: Path):
    source = tmp_path / "share"
    source.mkdir()
    (source / "one.dcm").write_text("one", encoding="utf-8")
    (source / "two.dcm").write_text("two", encoding="utf-8")
    case = ImageCase(
        site="PFCC",
        device="TruebeamSH",
        phantom="CatPhan",
        dim=3,
        performed_date="2025-12-31",
        performed_time="14:20:48",
        files=[str(source / "one.dcm"), str(source / "two.dcm")],
    )
    store_imported_case(case, tmp_path / "out")
    folder = tmp_path / "out" / "pfcc_truebeamsh_catphan" / "20251231_142048"
    assert case.folder == folder
    assert (folder / "input_000.dcm").read_text(encoding="utf-8") == "one"
    assert (folder / "input_001.dcm").read_text(encoding="utf-8") == "two"
    assert case.files == [str(folder / "input_000.dcm"), str(folder / "input_001.dcm")]
    assert (folder / "case.json").is_file()
    copied: list[str] = []
    again = ImageCase(
        site="PFCC",
        device="TruebeamSH",
        phantom="CatPhan",
        dim=3,
        performed_date="2025-12-31",
        performed_time="14:20:49",
        files=[str(source / "one.dcm"), str(source / "two.dcm")],
    )
    store_imported_case(again, tmp_path / "out", on_file=copied.append)
    assert len(copied) == 2
    (source / "one.dcm").unlink()
    target = prepare_inputs(case, lambda _message: None)
    assert target == folder


def test_prepare_copies_a_series_and_reuses_it(tmp_path: Path):
    source = tmp_path / "in"
    source.mkdir()
    (source / "slice.dcm").write_text("dicom", encoding="utf-8")
    case = ImageCase(dim=3, files=[str(source / "slice.dcm")], folder=tmp_path / "case")
    target = prepare_inputs(case, lambda _message: None)
    assert target == case.folder
    assert (case.folder / "input_000.dcm").read_text(encoding="utf-8") == "dicom"
    case.files = []
    again = prepare_inputs(case, lambda _message: None)
    assert again == case.folder
