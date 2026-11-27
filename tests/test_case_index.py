import json
from pathlib import Path

from pylinac_imageqa.case_index import cached_cases, forget_cases, merge_cases, refresh_index, remember_case
from pylinac_imageqa.cases import ImageCase, load_case, write_case
from pylinac_imageqa.settings import DEFAULT_PHANTOMS


def _case(folder: Path, **kwargs) -> ImageCase:
    case = ImageCase(
        site=kwargs.pop("site", "SBUH"),
        device=kwargs.pop("device", "Truebeam"),
        device_name=kwargs.pop("device_name", "TrueBeam"),
        phantom=kwargs.pop("phantom", "CatPhan"),
        dim=kwargs.pop("dim", 3),
        performed_date=kwargs.pop("performed_date", "2026-01-02"),
        performed_time=kwargs.pop("performed_time", "03:04:05"),
        status=kwargs.pop("status", "new"),
    )
    case.folder = folder
    return case


def test_folder_stamp_orders_newer_cases_first(tmp_path: Path):
    index = tmp_path / "index.json"
    december = _case(
        tmp_path / "a" / "20251231_142118",
        performed_date="2026-12-31",
        performed_time="14:21:18",
    )
    november = _case(
        tmp_path / "a" / "20261112_124213",
        performed_date="2026-11-12",
        performed_time="12:42:13",
    )
    for case in (december, november):
        case.folder.mkdir(parents=True)
        remember_case(case, tmp_path / "one", index)
    found = cached_cases(tmp_path / "one", index)
    assert [case.folder.name for case in found] == ["20261112_124213", "20251231_142118"]


def test_forget_cases_drops_only_the_named_folders(tmp_path: Path):
    index = tmp_path / "index.json"
    keep = _case(tmp_path / "one" / "20261112_124213")
    gone = _case(tmp_path / "one" / "20251231_142118", phantom="LasVegas", dim=2)
    for case in (keep, gone):
        case.folder.mkdir(parents=True)
        remember_case(case, tmp_path / "one", index)
    forget_cases(tmp_path / "one", [gone.folder], index)
    found = cached_cases(tmp_path / "one", index)
    assert [case.folder.name for case in found] == ["20261112_124213"]


def test_cached_list_is_newest_first_and_scoped_to_the_output_folder(tmp_path: Path):
    index = tmp_path / "index.json"
    older = _case(tmp_path / "a" / "20240101_000000", performed_date="2024-01-01")
    newer = _case(tmp_path / "a" / "20260101_000000", performed_date="2026-01-01", phantom="LasVegas", dim=2)
    other = _case(tmp_path / "b" / "20250101_000000", performed_date="2025-01-01")
    for case in (older, newer, other):
        case.folder.mkdir(parents=True)
    remember_case(older, tmp_path / "one", index)
    remember_case(newer, tmp_path / "one", index)
    remember_case(other, tmp_path / "two", index)

    found = cached_cases(tmp_path / "one", index)
    assert [case.performed_date for case in found] == ["2026-01-01", "2024-01-01"]
    assert cached_cases(tmp_path / "two", index)[0].folder == other.folder
    assert cached_cases(tmp_path / "missing", index) == []


def test_refresh_reuses_unchanged_folders_and_reloads_edits(tmp_path: Path, monkeypatch):
    output = tmp_path / "out"
    folder = output / "sbuh_truebeam_catphan" / "20260102_030405"
    case = _case(folder)
    write_case(case)
    index = tmp_path / "index.json"
    first = refresh_index(output, DEFAULT_PHANTOMS, path=index)
    assert [item.folder.name for item in first] == ["20260102_030405"]

    calls = []
    real = load_case

    def wrapped(path, *args, **kwargs):
        calls.append(Path(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr("pylinac_imageqa.case_index.load_case", wrapped)
    second = refresh_index(output, DEFAULT_PHANTOMS, path=index)
    assert calls == []
    assert second[0].status == "new"

    case.status = "analyzed"
    write_case(case)
    third = refresh_index(output, DEFAULT_PHANTOMS, path=index)
    assert calls == [folder]
    assert third[0].status == "analyzed"


def test_refresh_drops_deleted_folders_and_skips_non_cases(tmp_path: Path, monkeypatch):
    output = tmp_path / "out"
    keep = output / "sbuh_truebeam_catphan" / "20260102_030405"
    gone = output / "sbuh_truebeam_catphan" / "20240101_000000"
    write_case(_case(keep, performed_date="2026-01-02"))
    write_case(_case(gone, performed_date="2024-01-01"))
    junk = output / "notes" / "misc"
    junk.mkdir(parents=True)
    index = tmp_path / "index.json"
    refresh_index(output, DEFAULT_PHANTOMS, path=index)
    gone.joinpath("case.json").unlink()
    gone.rmdir()

    calls = []
    real = load_case

    def wrapped(path, *args, **kwargs):
        calls.append(Path(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr("pylinac_imageqa.case_index.load_case", wrapped)
    found = refresh_index(output, DEFAULT_PHANTOMS, path=index)
    assert [item.folder.name for item in found] == ["20260102_030405"]
    assert calls == []
    assert cached_cases(output, index)[0].folder.name == "20260102_030405"


def test_refresh_reports_a_new_case_before_the_walk_finishes(tmp_path: Path):
    output = tmp_path / "out"
    folder = output / "sbuh_truebeam_qckv" / "20240102_030405"
    folder.mkdir(parents=True)
    (folder / "result.json").write_text(
        json.dumps({"device_id": "SBUH|Truebeam", "performed_on": "2024-01-02 03:04:05"}),
        encoding="utf-8",
    )
    (folder / "input.dcm").write_bytes(b"")
    seen = []
    found = refresh_index(output, DEFAULT_PHANTOMS, path=tmp_path / "index.json", on_progress=seen.append)
    assert seen and seen[0][0].phantom.lower() == "qckv"
    assert found[0].status == "analyzed"


def test_merge_cases_replaces_the_same_folder_and_keeps_the_rest():
    older = _case(Path("C:/cases/20200101_000000"), performed_date="2020-01-01", status="new")
    newer = _case(Path("C:/cases/20240101_000000"), performed_date="2024-01-01")
    updated = _case(Path("C:/cases/20200101_000000"), performed_date="2020-01-01", status="analyzed")
    merged = merge_cases([older, newer], [updated])
    assert [case.performed_date for case in merged] == ["2024-01-01", "2020-01-01"]
    assert merged[1].status == "analyzed"


def test_corrupt_index_is_ignored(tmp_path: Path):
    index = tmp_path / "index.json"
    index.write_text("{", encoding="utf-8")
    assert cached_cases(tmp_path, index) == []
