from pathlib import Path

import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, RTPlanStorage, generate_uid

from pylinac_imageqa.dicom_scan import (
    NoMatchingFolders,
    dicom_date,
    dicom_time,
    image_dim,
    parse_dicom_directory,
    parse_named_child_folders,
)
from pylinac_imageqa.parse_cache import ParseCache, parse_cache_file
from pylinac_imageqa.settings import DEFAULT_IMPORT_REGEX


def test_image_dim():
    assert image_dim(1, 1) == 2
    assert image_dim(40, 1) == 3
    assert image_dim(1, 20) == 3
    assert image_dim(5, 1, "RTIMAGE") == 2


def test_dicom_date_and_time():
    assert dicom_date("20260729") == "2026-07-29"
    assert dicom_time("121748.123") == "12:17:48"
    assert dicom_date("") == ""


def test_replace_performed_year_keeps_the_month_and_day():
    from pylinac_imageqa.dicom_scan import replace_performed_year

    assert replace_performed_year("2026-12-31", "2025") == "2025-12-31"
    assert replace_performed_year("2025-12-15", "2024") == "2024-12-15"
    assert replace_performed_year("2026-1-27", "2026") == "2026-1-27"
    assert replace_performed_year("", "2025") == ""


def _write(path: Path, **tags):
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = CTImageStorage
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    ds.is_little_endian = True
    ds.is_implicit_VR = False
    ds.SOPClassUID = CTImageStorage
    ds.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    ds.PatientName = tags.get("PatientName", "Phantom")
    ds.PatientID = "1"
    ds.StudyInstanceUID = tags.get("StudyInstanceUID", "1.2.3")
    ds.SeriesInstanceUID = tags.get("SeriesInstanceUID", "1.2.3.4")
    ds.Modality = tags.get("Modality", "CT")
    if tags.get("RTImageLabel"):
        ds.RTImageLabel = tags["RTImageLabel"]
    ds.SeriesDescription = tags.get("SeriesDescription", "CatPhan")
    ds.SeriesDate = tags.get("SeriesDate", "20260729")
    ds.SeriesTime = tags.get("SeriesTime", "121748")
    ds.StationName = tags.get("StationName", "TrueBeamSH")
    ds.DeviceSerialNumber = tags.get("DeviceSerialNumber", "H193707")
    ds.OperatorsName = tags.get("OperatorsName", "Kim^Jinkoo")
    ds.InstanceNumber = tags.get("InstanceNumber", 1)
    ds.Rows = 1
    ds.Columns = 1
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 0
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.PixelData = b"\x00\x00"
    path.parent.mkdir(parents=True, exist_ok=True)
    ds.save_as(str(path), write_like_original=False)


def test_parse_splits_2d_and_3d(tmp_path: Path):
    _write(tmp_path / "a" / "1.dcm", InstanceNumber=2, SeriesInstanceUID="1.2.9")
    _write(tmp_path / "a" / "0.dcm", InstanceNumber=1, SeriesInstanceUID="1.2.9")
    _write(
        tmp_path / "planar.dcm",
        SeriesInstanceUID="1.2.8",
        Modality="RTIMAGE",
        SeriesDescription="QC-kV",
        InstanceNumber=1,
    )
    series = parse_dicom_directory(tmp_path)
    by_uid = {item["series_uid"]: item for item in series}
    volume = by_uid["1.2.9"]
    planar = by_uid["1.2.8"]
    assert volume["dim"] == 3
    assert [Path(path).name for path in volume["files"]] == ["0.dcm", "1.dcm"]
    assert volume["operator"] == "Kim Jinkoo"
    assert volume["date"] == "2026-07-29"
    assert planar["dim"] == 2
    assert planar["description"] == "QC-kV"


def test_subfolders_are_optional(tmp_path: Path):
    _write(tmp_path / "here.dcm", SeriesInstanceUID="1.2.1", Modality="RTIMAGE", RTImageLabel="here")
    _write(tmp_path / "nested" / "there.dcm", SeriesInstanceUID="1.2.2", Modality="RTIMAGE", RTImageLabel="there")
    top_only = parse_dicom_directory(tmp_path, include_subfolders=False)
    assert [item["description"] for item in top_only] == ["here"]
    both = parse_dicom_directory(tmp_path, include_subfolders=True)
    assert {item["description"] for item in both} == {"here", "there"}
    seen: list[int] = []
    parse_dicom_directory(tmp_path, include_subfolders=False, progress=seen.append)
    assert seen[-1] == 1


def test_parse_named_child_folders_reads_only_matching_direct_children(tmp_path: Path):
    _write(
        tmp_path / "26-09-21_12-34-38" / "a.dcm",
        SeriesInstanceUID="1.2.1",
        Modality="RTIMAGE",
        RTImageLabel="inside",
    )
    _write(tmp_path / "notes.dcm", SeriesInstanceUID="1.2.2", Modality="RTIMAGE", RTImageLabel="base")
    _write(tmp_path / "other" / "b.dcm", SeriesInstanceUID="1.2.3", Modality="RTIMAGE", RTImageLabel="other")
    _write(
        tmp_path / "26-09-21_12-34-38" / "nested" / "c.dcm",
        SeriesInstanceUID="1.2.4",
        Modality="RTIMAGE",
        RTImageLabel="nested",
    )
    _write(
        tmp_path / "26-13-01_00-00-00" / "d.dcm",
        SeriesInstanceUID="1.2.5",
        Modality="RTIMAGE",
        RTImageLabel="badmonth",
    )

    rows = parse_named_child_folders(tmp_path, DEFAULT_IMPORT_REGEX)

    assert {item["description"] for item in rows} == {"inside"}


def test_parse_named_child_folders_requires_a_matching_name(tmp_path: Path):
    _write(tmp_path / "other" / "b.dcm", SeriesInstanceUID="1.2.3", Modality="RTIMAGE", RTImageLabel="other")
    try:
        parse_named_child_folders(tmp_path, DEFAULT_IMPORT_REGEX)
    except NoMatchingFolders:
        return
    raise AssertionError("expected NoMatchingFolders")


def test_rtimage_is_one_2d_row_per_file_and_rtstruct_is_omitted(tmp_path: Path):
    _write(
        tmp_path / "mv_a.dcm",
        SeriesInstanceUID="1.2.7",
        Modality="RTIMAGE",
        RTImageLabel="MV_0_1a",
        InstanceNumber=1,
    )
    _write(
        tmp_path / "kv_a.dcm",
        SeriesInstanceUID="1.2.7",
        Modality="RTIMAGE",
        RTImageLabel="kV_0_1a",
        InstanceNumber=2,
    )
    _write(tmp_path / "structs.dcm", SeriesInstanceUID="1.2.6", Modality="RTSTRUCT")
    series = parse_dicom_directory(tmp_path)
    assert [item["modality"] for item in series] == ["RTIMAGE", "RTIMAGE"]
    assert {item["dim"] for item in series} == {2}
    assert {item["description"] for item in series} == {"MV_0_1a", "kV_0_1a"}
    assert all(len(item["files"]) == 1 for item in series)


def _write_plan(path: Path, plan_uid: str) -> None:
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = RTPlanStorage
    file_meta.MediaStorageSOPInstanceUID = plan_uid
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    dataset.is_little_endian = True
    dataset.is_implicit_VR = False
    dataset.SOPClassUID = RTPlanStorage
    dataset.SOPInstanceUID = plan_uid
    dataset.Modality = "RTPLAN"
    dataset.RTPlanLabel = "Imaging1"
    beam = Dataset()
    beam.BeamNumber = "5"
    beam.BeamName = "MV Quality 1"
    dataset.BeamSequence = [beam]
    path.parent.mkdir(parents=True, exist_ok=True)
    dataset.save_as(str(path), write_like_original=False)


def test_referenced_plan_fills_plan_and_beam_columns(tmp_path: Path):
    plan_uid = "1.2.246.352.71.5.870937"
    _write_plan(tmp_path / "RP.Imaging1.dcm", plan_uid)
    image = tmp_path / "26-09-21_12-34-38" / "mv.dcm"
    _write(image, SeriesInstanceUID="1.2.8", Modality="RTIMAGE", RTImageLabel="MV_0_1a")
    dataset = pydicom.dcmread(str(image))
    reference = Dataset()
    reference.ReferencedSOPClassUID = RTPlanStorage
    reference.ReferencedSOPInstanceUID = plan_uid
    dataset.ReferencedRTPlanSequence = [reference]
    dataset.ReferencedBeamNumber = "5"
    dataset.save_as(str(image), write_like_original=False)
    _write(
        tmp_path / "26-09-21_12-34-38" / "plain.dcm",
        SeriesInstanceUID="1.2.9",
        Modality="RTIMAGE",
        RTImageLabel="no-plan",
    )

    rows = {item["description"]: item for item in parse_named_child_folders(tmp_path, DEFAULT_IMPORT_REGEX)}

    matched = rows["MV_0_1a"]
    assert matched["plan_file"] == "RP.Imaging1.dcm"
    assert matched["plan_name"] == "Imaging1"
    assert matched["beam_name"] == "MV Quality 1"
    assert matched["beam_number"] == "5"
    assert rows["no-plan"]["plan_file"] == ""
    assert rows["no-plan"]["beam_name"] == ""
    assert rows["no-plan"]["beam_number"] == ""


def test_ct_referenced_instance_sequence_finds_the_plan(tmp_path: Path):
    plan_uid = "1.2.246.352.71.5.870937"
    _write_plan(tmp_path / "RP.Imaging1.dcm", plan_uid)
    image = tmp_path / "26-09-21_12-34-38" / "ct.dcm"
    _write(image, SeriesInstanceUID="1.2.10", Modality="CT", SeriesDescription="CatPhan")
    dataset = pydicom.dcmread(str(image))
    reference = Dataset()
    reference.ReferencedSOPClassUID = RTPlanStorage
    reference.ReferencedSOPInstanceUID = plan_uid
    dataset.ReferencedInstanceSequence = [reference]
    dataset.save_as(str(image), write_like_original=False)

    rows = parse_named_child_folders(tmp_path, DEFAULT_IMPORT_REGEX)

    assert rows[0]["plan_file"] == "RP.Imaging1.dcm"
    assert rows[0]["plan_name"] == "Imaging1"
    assert rows[0]["beam_number"] == ""
    assert rows[0]["beam_name"] == ""


def test_ct_operator_comes_from_the_rtimage_in_the_same_study(tmp_path: Path):
    study = "1.2.3.99"
    _write(
        tmp_path / "26-09-21_12-34-38" / "ct.dcm",
        SeriesInstanceUID="1.2.10",
        Modality="CT",
        StudyInstanceUID=study,
        OperatorsName="",
        SeriesDescription="CatPhan",
    )
    _write(
        tmp_path / "26-09-21_12-34-38" / "mv.dcm",
        SeriesInstanceUID="1.2.11",
        Modality="RTIMAGE",
        RTImageLabel="MV_0_1a",
        StudyInstanceUID=study,
        OperatorsName="jkim20",
    )
    _write(
        tmp_path / "26-09-21_12-34-38" / "other.dcm",
        SeriesInstanceUID="1.2.12",
        Modality="CT",
        StudyInstanceUID="1.2.3.100",
        OperatorsName="",
        SeriesDescription="Other",
    )

    rows = {item["description"]: item for item in parse_named_child_folders(tmp_path, DEFAULT_IMPORT_REGEX)}

    assert rows["CatPhan"]["operator"] == "jkim20"
    assert rows["MV_0_1a"]["operator"] == "jkim20"
    assert rows["Other"]["operator"] == ""


def _count_reads(monkeypatch):
    calls = []
    real = pydicom.dcmread

    def wrapped(path, *args, **kwargs):
        calls.append(Path(str(path)).name)
        return real(path, *args, **kwargs)

    monkeypatch.setattr("pylinac_imageqa.dicom_scan.pydicom.dcmread", wrapped)
    return calls


def test_recent_case_folder_is_published_first(tmp_path: Path, monkeypatch):
    root = tmp_path / "import"
    older = root / "26-09-21_12-34-38"
    newer = root / "26-09-22_08-00-00"
    _write(older / "a.dcm", SeriesInstanceUID="1.2.1", Modality="RTIMAGE", RTImageLabel="older")
    _write(newer / "b.dcm", SeriesInstanceUID="1.2.2", Modality="RTIMAGE", RTImageLabel="newer")
    times = {older: 10.0, newer: 50.0}
    monkeypatch.setattr("pylinac_imageqa.dicom_scan.case_folder_time", lambda path: times[path])
    seen: list[str] = []
    rows = parse_named_child_folders(
        root,
        DEFAULT_IMPORT_REGEX,
        on_folder=lambda batch: seen.append(batch[0]["description"]),
    )
    assert seen == ["newer", "older"]
    assert [item["description"] for item in rows] == ["newer", "older"]


def test_parse_cache_file_is_separate_for_each_machine(tmp_path: Path):
    truebeam = parse_cache_file(tmp_path, "Truebeam")
    sil = parse_cache_file(tmp_path, "SIL")
    assert truebeam.name == "parse_cache.truebeam.json"
    assert sil.name == "parse_cache.sil.json"
    assert truebeam != sil


def test_another_machine_does_not_reuse_the_parse_cache(tmp_path: Path, monkeypatch):
    root = tmp_path / "import"
    _write(
        root / "26-09-21_12-34-38" / "a.dcm",
        SeriesInstanceUID="1.2.1",
        Modality="RTIMAGE",
        RTImageLabel="inside",
    )
    parse_named_child_folders(
        root, DEFAULT_IMPORT_REGEX, cache_path=parse_cache_file(tmp_path, "Truebeam")
    )
    calls = _count_reads(monkeypatch)
    parse_named_child_folders(
        root, DEFAULT_IMPORT_REGEX, cache_path=parse_cache_file(tmp_path, "SIL")
    )
    assert calls == ["a.dcm"]


def test_unchanged_case_folder_is_not_read_again(tmp_path: Path, monkeypatch):
    root = tmp_path / "import"
    _write(
        root / "26-09-21_12-34-38" / "a.dcm",
        SeriesInstanceUID="1.2.1",
        Modality="RTIMAGE",
        RTImageLabel="inside",
    )
    cache = tmp_path / "parse_cache.json"
    stats: dict = {}
    first = parse_named_child_folders(root, DEFAULT_IMPORT_REGEX, cache_path=cache, stats=stats)
    assert first[0]["description"] == "inside"
    assert stats == {"reused": 0, "read": 1}
    calls = _count_reads(monkeypatch)
    second = parse_named_child_folders(root, DEFAULT_IMPORT_REGEX, cache_path=cache, stats=stats)
    assert second[0]["description"] == "inside"
    assert calls == []
    assert stats == {"reused": 1, "read": 0}


def test_clearing_the_parse_cache_reads_the_folder_again(tmp_path: Path, monkeypatch):
    root = tmp_path / "import"
    _write(
        root / "26-09-21_12-34-38" / "a.dcm",
        SeriesInstanceUID="1.2.1",
        Modality="RTIMAGE",
        RTImageLabel="inside",
    )
    cache = tmp_path / "parse_cache.json"
    parse_named_child_folders(root, DEFAULT_IMPORT_REGEX, cache_path=cache)
    assert cache.is_file()
    assert ParseCache(cache).clear()
    assert not cache.is_file()
    calls = _count_reads(monkeypatch)
    rows = parse_named_child_folders(root, DEFAULT_IMPORT_REGEX, cache_path=cache)
    assert rows[0]["description"] == "inside"
    assert "a.dcm" in calls


def test_a_new_file_in_a_case_folder_is_parsed(tmp_path: Path, monkeypatch):
    root = tmp_path / "import"
    _write(
        root / "26-09-21_12-34-38" / "a.dcm",
        SeriesInstanceUID="1.2.1",
        Modality="RTIMAGE",
        RTImageLabel="inside",
    )
    cache = tmp_path / "parse_cache.json"
    parse_named_child_folders(root, DEFAULT_IMPORT_REGEX, cache_path=cache)
    _write(
        root / "26-09-21_12-34-38" / "b.dcm",
        SeriesInstanceUID="1.2.2",
        Modality="RTIMAGE",
        RTImageLabel="added",
    )
    calls = _count_reads(monkeypatch)
    rows = parse_named_child_folders(root, DEFAULT_IMPORT_REGEX, cache_path=cache)
    assert {item["description"] for item in rows} == {"inside", "added"}
    assert "a.dcm" in calls
    assert "b.dcm" in calls
