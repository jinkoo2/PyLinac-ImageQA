from pathlib import Path

import numpy as np
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

from pylinac_imageqa.moments import format_image_moments, image_moments
from pylinac_imageqa.preview import load_volume


def _sample():
    image = np.zeros((40, 50), dtype=np.float64)
    image[5:12, 6:15] = np.arange(7 * 9, dtype=np.float64).reshape(7, 9) + 1
    return image


def test_moments_include_mean_and_seven_hu_values():
    found = image_moments(_sample())
    assert found["mean"] == float(_sample().mean())
    assert found["hu"].shape == (7,)
    assert found["central"].shape == (4, 4)
    text = format_image_moments(_sample())
    assert "Mean pixel value:" in text
    assert "mu00:" in text
    assert "mu30:" in text
    assert "phi1:" in text
    assert "phi7:" in text
    assert "40 × 50 pixels" in text


def test_central_and_hu_moments_ignore_translation():
    image = _sample()
    shifted = np.roll(np.roll(image, 8, axis=0), 11, axis=1)
    original = image_moments(image)
    moved = image_moments(shifted)
    assert moved["mean"] == original["mean"]
    np.testing.assert_allclose(moved["central"], original["central"], rtol=1e-8, atol=1e-6)
    np.testing.assert_allclose(moved["hu"], original["hu"], rtol=1e-6, atol=1e-8)


def test_constant_image_mean_and_first_order_moments():
    found = image_moments(np.full((8, 6), 5.0))
    assert found["mean"] == 5.0
    assert found["central"][1, 0] == 0.0
    assert found["central"][0, 1] == 0.0


def _volume():
    image = np.zeros((12, 16, 18), dtype=np.float64)
    image[2:6, 3:8, 4:9] = np.arange(4 * 5 * 5, dtype=np.float64).reshape(4, 5, 5) + 1
    return image


def test_volume_uses_every_voxel_and_skips_hu_moments():
    image = _volume()
    shifted = np.roll(np.roll(np.roll(image, 3, axis=0), 4, axis=1), 5, axis=2)
    original = image_moments(image)
    moved = image_moments(shifted)
    assert original["hu"] is None
    assert original["mean"] == float(image.mean())
    assert original["shape"] == (12, 16, 18)
    assert moved["mean"] == original["mean"]
    np.testing.assert_allclose(moved["central"], original["central"], rtol=1e-8, atol=1e-6)
    text = format_image_moments(image)
    assert "12 × 16 × 18 voxels" in text
    assert "mu000:" in text
    assert "mu111:" in text
    assert "phi1:" not in text
    constant = image_moments(np.full((4, 6, 8), 5.0))
    assert constant["central"][1, 0, 0] == 0.0
    assert constant["central"][0, 1, 0] == 0.0
    assert constant["central"][0, 0, 1] == 0.0


def _write_slice(path: Path, pixel: int, intercept: int = 0):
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
    dataset.Rows = 2
    dataset.Columns = 2
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.RescaleSlope = 1
    dataset.RescaleIntercept = intercept
    dataset.PixelData = np.full((2, 2), pixel, dtype=np.uint16).tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    dataset.save_as(str(path), write_like_original=False)


def test_load_volume_stacks_slices_in_order(tmp_path: Path):
    first = tmp_path / "a.dcm"
    second = tmp_path / "b.dcm"
    _write_slice(first, 10, intercept=-1000)
    _write_slice(second, 20, intercept=-1000)
    volume = load_volume([str(first), str(second)])
    assert volume is not None
    assert volume.shape == (2, 2, 2)
    assert float(volume[0, 0, 0]) == -990
    assert float(volume[1, 0, 0]) == -980
