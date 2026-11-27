import json
from pathlib import Path

import numpy as np
import pydicom
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from pylinac_imageqa.settings import normalize
from pylinac_imageqa.viewer_3d import launch_viewer, prepare_project


def _slice(path: Path, instance: int, z: float, pixels: np.ndarray) -> None:
    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = CTImageStorage
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    dataset = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)
    dataset.is_little_endian = True
    dataset.is_implicit_VR = False
    dataset.SOPClassUID = CTImageStorage
    dataset.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    dataset.Modality = "CT"
    dataset.InstanceNumber = instance
    dataset.Rows, dataset.Columns = pixels.shape
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.PixelSpacing = [0.5, 0.25]
    dataset.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
    dataset.ImagePositionPatient = [10, 20, z]
    dataset.RescaleSlope = 1
    dataset.RescaleIntercept = -1000
    dataset.PixelData = np.ascontiguousarray(pixels, dtype=np.uint16).tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    dataset.save_as(str(path), write_like_original=False)


def test_prepare_project_stacks_slices_in_position_order(tmp_path: Path):
    later = tmp_path / "b.dcm"
    earlier = tmp_path / "a.dcm"
    _slice(later, 2, 3.0, np.array([[1000, 1000], [1000, 1000]], dtype=np.uint16))
    _slice(earlier, 1, 1.0, np.array([[1005, 1005], [1005, 1005]], dtype=np.uint16))

    project = prepare_project([str(later), str(earlier)], tmp_path)
    payload = json.loads(project.read_text(encoding="utf-8"))
    assert payload["kind"] == "vtk_image_labeler_3d_project"
    assert payload["image"] == "volume.mhd"
    header = (project.parent / "volume.mhd").read_text(encoding="utf-8")
    assert "DimSize = 2 2 2" in header
    assert "ElementSpacing = 0.25 0.5 2" in header
    raw = np.fromfile(project.parent / "volume.raw", dtype=np.float32).reshape(2, 2, 2)
    assert raw[0, 0, 0] == 5
    assert raw[1, 0, 0] == 0
    second = prepare_project([str(later), str(earlier)], tmp_path)
    assert second == project


def test_launch_viewer_passes_the_project(tmp_path: Path, monkeypatch):
    image = tmp_path / "slice.dcm"
    _slice(image, 1, 0.0, np.array([[1000, 1000], [1000, 1000]], dtype=np.uint16))
    exe = tmp_path / "ImageLabeler3D.exe"
    exe.write_bytes(b"")
    seen = {}

    def fake_popen(cmd):
        seen["cmd"] = cmd
        return "proc"

    monkeypatch.setattr("pylinac_imageqa.viewer_3d.subprocess.Popen", fake_popen)
    assert launch_viewer({"ImageLabeler3D": str(exe)}, [str(image)], tmp_path) == "proc"
    assert seen["cmd"][0] == str(exe)
    assert seen["cmd"][1] == "--project"
    assert seen["cmd"][2].endswith("vtk_image_labeler_3d.project.json")


def test_settings_keep_the_viewer_path():
    data = normalize({})
    assert data["ImageLabeler3D"].endswith("ImageLabeler3D.exe")
    custom = normalize({"ImageLabeler3D": r"C:\apps\ImageLabeler3D.exe"})
    assert custom["ImageLabeler3D"] == r"C:\apps\ImageLabeler3D.exe"
