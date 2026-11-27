from pathlib import Path

import pydicom
from pydicom.dataset import Dataset, FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from pylinac_imageqa.technique import render_detail_html, technique_lines, technique_values


def _write(path: Path, **tags):
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = CTImageStorage
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    dataset.is_little_endian = True
    dataset.is_implicit_VR = False
    dataset.SOPClassUID = CTImageStorage
    dataset.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    dataset.Modality = tags.pop("Modality", "CT")
    dataset.Rows = tags.pop("Rows", 4)
    dataset.Columns = tags.pop("Columns", 4)
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.PixelData = b"\x00\x00" * int(dataset.Rows) * int(dataset.Columns)
    for name, value in tags.items():
        setattr(dataset, name, value)
    path.parent.mkdir(parents=True, exist_ok=True)
    dataset.save_as(str(path), write_like_original=False)


def _values(path: Path, dim: int, slices: int | None = None) -> dict[str, tuple[str, bool]]:
    return {item.label: (item.value, item.warning) for item in technique_lines(path, dim, slices=slices)}


def test_ct_technique_includes_size_and_expected_sid(tmp_path: Path):
    path = tmp_path / "ct.dcm"
    _write(
        path,
        Rows=512,
        Columns=512,
        PixelSpacing=["0.51119073851527", "0.51119073851527"],
        SliceThickness="0.9948622684036",
        KVP="100",
        DataCollectionDiameter="261.72965811982",
        ReconstructionDiameter="261.72965811982",
        DistanceSourceToDetector="1500",
        DistanceSourceToPatient="1000",
        GantryDetectorTilt="0",
        TableHeight="131.225854781387",
        RotationDirection="CW",
        ExposureTime="17880",
        XRayTubeCurrent="15",
        Exposure="268",
        FilterType="Tit V1,FF V1",
        FocalSpots="1",
        ConvolutionKernel="Ram-Lak",
        PatientPosition="HFS",
        CTDIvol=5.65902,
        SoftwareVersions="2.24.0.0",
    )
    values = _values(path, 3, slices=186)
    assert values["Image size"] == ("512 × 512 (rows × columns)", False)
    assert values["Pixel spacing"][0] == "0.511 mm"
    assert values["Slices"] == ("186", False)
    assert values["Slice thickness"][0] == "0.995 mm"
    assert values["Reconstruction diameter"][0] == "26.2 cm"
    assert values["Source to imager"] == ("150.0 cm", False)
    assert values["Source to patient"][0] == "100.0 cm"
    assert values["kVp"][0] == "100 kV"
    assert values["Tube current"][0] == "15 mA"
    assert values["Exposure"][0] == "268 mAs"
    assert "Patient position" not in values
    assert values["Convolution kernel"][0] == "Ram-Lak"
    assert values["CTDIvol"][0] == "5.66 mGy"
    assert values["Software"][0] == "2.24.0.0"
    numbers = technique_values(path, 3, slices=186)
    assert numbers["tech_rows"] == 512
    assert numbers["tech_slices"] == 186
    assert numbers["tech_slice_thickness_mm"] == 0.995
    assert numbers["tech_sid_cm"] == 150.0
    assert numbers["tech_kvp"] == 100
    assert numbers["tech_exposure_mas"] == 268
    assert numbers["tech_kernel"] == "Ram-Lak"
    assert numbers["tech_ctdi_vol_mgy"] == 5.66
    assert isinstance(numbers["tech_kvp"], (int, float))


def test_ct_sid_off_150_cm_is_a_warning(tmp_path: Path):
    path = tmp_path / "ct.dcm"
    _write(path, DistanceSourceToDetector="1400")
    value, warning = _values(path, 3)["Source to imager"]
    assert value == "140.0 cm (expected 150 cm)"
    assert warning is True


def test_mv_lowres_size_and_sid_within_tolerance(tmp_path: Path):
    path = tmp_path / "mv.dcm"
    _write(
        path,
        Modality="RTIMAGE",
        Rows=640,
        Columns=640,
        ImagePlanePixelSpacing=["0.672", "0.672"],
        RTImageSID="1500.02218303609",
        RadiationMachineSAD="1000",
        RTImageDescription="6x [MV], 600 [MU/min] \r\nModeId: Lowres",
        PatientPosition="HFS",
        SoftwareVersions="2.24.0.0",
    )
    exposure = Dataset()
    exposure.KVP = "6000"
    exposure.ExposureTime = "392"
    exposure.MetersetExposure = "1.49876410877034"
    exposure.TableTopVerticalPosition = "-337.86704220541"
    dataset = pydicom.dcmread(str(path))
    dataset.ExposureSequence = [exposure]
    dataset.save_as(str(path), write_like_original=False)

    values = _values(path, 2)
    assert "Slices" not in values
    assert values["Image size"][0] == "640 × 640 (rows × columns)"
    assert values["Pixel spacing"][0] == "0.672 mm"
    assert values["Detector size"][0] == "43.0 × 43.0 cm"
    assert values["Source to imager"] == ("150.0 cm", False)
    assert values["Source to axis"][0] == "100.0 cm"
    assert values["Beam"][0] == "6x [MV], 600 [MU/min]"
    assert values["Imager mode"][0] == "Lowres"
    assert "kV" not in values
    assert values["Exposure time"][0] == "392 ms"
    assert values["Meterset"][0] == "1.499 MU"
    assert values["Table height"][0] == "-33.8 cm"
    numbers = technique_values(path, 2)
    assert numbers["tech_sid_cm"] == 150.0
    assert numbers["tech_sad_cm"] == 100.0
    assert numbers["tech_detector_height_cm"] == 43.0
    assert numbers["tech_beam"] == "6x [MV], 600 [MU/min]"
    assert numbers["tech_imager_mode"] == "Lowres"
    assert "tech_kv" not in numbers
    assert numbers["tech_meterset_mu"] == 1.499
    assert numbers["tech_table_height_cm"] == -33.8
    assert "Patient position" not in values


def test_kv_technique_reads_exposure_sequence(tmp_path: Path):
    path = tmp_path / "kv.dcm"
    _write(
        path,
        Modality="RTIMAGE",
        Rows=768,
        Columns=1024,
        ImagePlanePixelSpacing=["0.388", "0.388"],
        RTImageSID="1000",
        RTImageDescription="65 [kV] \r\nModeId: DynamicGain",
    )
    exposure = Dataset()
    exposure.KVP = "65"
    exposure.XRayTubeCurrent = "70"
    exposure.ExposureTime = "50"
    exposure.MetersetExposure = "0.00083333333333"
    dataset = pydicom.dcmread(str(path))
    dataset.ExposureSequence = [exposure]
    dataset.save_as(str(path), write_like_original=False)

    values = _values(path, 2)
    assert values["Detector size"][0] == "29.8 × 39.7 cm"
    assert values["Source to imager"] == ("100.0 cm (expected 150 cm)", True)
    assert values["kV"][0] == "65 kV"
    assert values["Tube current"][0] == "70 mA"
    assert values["Meterset"][0] == "0.000833 MU"


def test_warning_value_is_marked_in_the_detail_html():
    from pylinac_imageqa.technique import TechniqueItem

    html = render_detail_html(
        [
            TechniqueItem("Imaging technique", heading=True),
            TechniqueItem("Source to imager", "100.0 cm (expected 150 cm)", warning=True),
        ]
    )
    assert html.startswith("<b>Imaging technique</b>")
    assert "color:#b91c1c" in html
    assert "100.0 cm (expected 150 cm)" in html
