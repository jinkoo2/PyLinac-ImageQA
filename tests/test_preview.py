import numpy as np

from pylinac_imageqa.preview import auto_window, equalize, source_preview_file, to_uint8


def test_window_centers_the_ramp():
    ramp = np.arange(10, dtype=np.float32).reshape(2, 5)
    image = to_uint8(ramp, center=4.5, width=5)
    assert image is not None
    assert image.shape == (2, 5)
    assert image[0, 0] == 0
    assert image[1, -1] == 255


def test_middle_slice_is_used_for_a_stack():
    stack = np.zeros((3, 2, 2), dtype=np.float32)
    stack[1] = [[0, 10], [0, 10]]
    image = to_uint8(stack)
    assert image is not None
    assert image.shape == (2, 2)
    assert int(image[0, 0]) == 0
    assert int(image[0, 1]) == 255


def test_auto_window_ignores_a_few_extreme_pixels():
    image = np.full((20, 20), 100.0, dtype=np.float32)
    image[0, 0] = 0
    image[0, 1] = 10000
    center, width = auto_window(image)
    assert width < 1000
    assert 50 < center < 150


def test_equalize_spreads_a_narrow_ramp():
    ramp = np.linspace(100, 140, 64 * 64, dtype=np.float32).reshape(64, 64)
    windowed = to_uint8(ramp, center=120, width=40)
    assert windowed is not None
    spread = equalize(windowed)
    assert spread.shape == windowed.shape
    assert int(spread.min()) < 30
    assert int(spread.max()) > 220


def test_source_preview_picks_the_middle_file_for_3d(tmp_path):
    paths = []
    for name in ("a.dcm", "b.dcm", "c.dcm"):
        path = tmp_path / name
        path.write_bytes(b"x")
        paths.append(str(path))
    assert source_preview_file(paths, 3).name == "b.dcm"
    assert source_preview_file(paths, 2).name == "a.dcm"
