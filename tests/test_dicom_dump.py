from pathlib import Path

import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from pylinac_imageqa.dicom_dump import filter_dump_lines, first_dicom_file, format_dicom_dump


def _write(path: Path) -> None:
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = CTImageStorage
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    dataset.is_little_endian = True
    dataset.is_implicit_VR = False
    dataset.SOPClassUID = CTImageStorage
    dataset.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    dataset.PatientName = "Kim^Jinkoo"
    dataset.Modality = "CT"
    dataset.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    referenced = Dataset()
    referenced.ReferencedSOPClassUID = CTImageStorage
    referenced.ReferencedSOPInstanceUID = "1.2.3.4.5"
    dataset.ReferencedImageSequence = [referenced]
    dataset.Rows = 1
    dataset.Columns = 1
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.PixelData = b"\x00\x01"
    dataset.save_as(str(path), write_like_original=False)


def test_format_dicom_dump_lists_tags_and_skips_pixel_data(tmp_path: Path):
    path = tmp_path / "slice.dcm"
    _write(path)

    text = format_dicom_dump(path)

    assert "(0008,0060) CS [CT]" in text
    assert "Modality" in text
    assert "(0010,0010) PN [Kim^Jinkoo]" in text
    assert "(0008,0008) CS [ORIGINAL\\PRIMARY\\AXIAL]" in text
    assert "ImageType" in text
    assert "(0008,1140) SQ (Sequence with 1 item(s))" in text
    assert "(fffe,e000) na (Item)" in text
    assert "(0008,1155) UI [1.2.3.4.5]" in text
    assert "# Pixel Data was not printed." in text
    assert "PixelData" not in text


def test_filter_dump_lines_matches_case_insensitively():
    lines = [
        "(0010,0010) PN [Kim^Jinkoo] # 1, PatientName",
        "(0008,0060) CS [CT] # 1, Modality",
        "(0010,0020) LO [1] # 1, PatientID",
    ]

    assert filter_dump_lines(lines, "patient") == [lines[0], lines[2]]
    assert filter_dump_lines(lines, "  CT ") == [lines[1]]
    assert filter_dump_lines(lines, "   ") == lines


def test_first_dicom_file_uses_the_first_existing_image(tmp_path: Path):
    first = tmp_path / "000.dcm"
    second = tmp_path / "001.dcm"
    first.write_bytes(b"a")
    second.write_bytes(b"b")

    assert first_dicom_file([str(tmp_path / "missing.dcm"), str(first), str(second)]) == first
