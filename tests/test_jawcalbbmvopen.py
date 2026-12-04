import json
import zlib
from pathlib import Path

import numpy as np
import pytest

from pylinac_imageqa.analysis import default_phantom_config
from pylinac_imageqa.phantoms.jawcalbbmvopen import (
    BB_NAMES,
    analyze_image,
    default_config,
    display_image,
    isocenter_pixel_spacing,
    reference_case,
    result_labeler_workspace,
    result_lines,
    workspace_filename,
)

ROOT = Path(__file__).resolve().parents[1] / "ref_cases" / "JawCalBBMVOpen"
CONFIG = (
    Path(__file__).resolve().parents[1]
    / "pylinac_imageqa"
    / "configs"
    / "config.pfcc.truebeamsh.jawcalbbmvopen.json"
)
SPACING = 0.44800196686750621


def _workspace(case: str) -> tuple[dict, dict]:
    data = json.loads((ROOT / f"{case}.json").read_text(encoding="utf-8"))
    rects = {}
    for item in data["rects"]:
        x0, y0 = item["corner1"][:2]
        x1, y1 = item["corner2"][:2]
        rects[item["name"]] = {
            "x0": min(x0, x1),
            "y0": min(y0, y1),
            "x1": max(x0, x1),
            "y1": max(y0, y1),
        }
    points = {}
    for item in data["points"]:
        x, y = item["coordinates"][:2]
        hits = [
            name
            for name, rect in rects.items()
            if rect["x0"] <= x <= rect["x1"] and rect["y0"] <= y <= rect["y1"]
        ]
        assert len(hits) == 1
        points[hits[0]] = (x, y)
    return rects, points


def _image(case: str) -> np.ndarray:
    raw = zlib.decompress((ROOT / f"{case}.json.data" / "input_image.zraw").read_bytes())
    return np.frombuffer(raw, dtype="<u2").reshape(640, 640).astype(np.float64)


def test_config_uses_the_baseline_case_instead_of_search_rects():
    saved = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert "search_rects" not in saved
    assert "search_rects" not in default_config()
    assert "search_rects" not in default_phantom_config("JawCalBBMVOpen")
    assert saved["analysis_params"]["spd_mm"] == 1000
    assert saved["analysis_params"]["sid_mm"] == 1500
    assert saved["analysis_params"]["nominal_side_mm"] == 200
    assert saved["analysis_params"]["baseline_case_file"] == "baseline_case.json"


def test_detected_centers_stay_near_the_manual_points():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    for case in ("case1", "case2", "case3"):
        _rects, points = _workspace(case)
        result = analyze_image(_image(case), SPACING, config["analysis_params"])
        assert "rects_mm" not in result
        for name in BB_NAMES:
            center = result["centers_mm"][name]
            error = float(np.hypot(center["x"] - points[name][0], center["y"] - points[name][1]))
            limit = 0.15 if case == "case1" else 1.5
            assert error < limit, (case, name, error)
        centers = result["centers_mm"]
        imager = float(np.hypot(centers["TL"]["x"] - centers["TR"]["x"], centers["TL"]["y"] - centers["TR"]["y"]))
        assert result["nominal_side_mm"] == 200
        assert result["outer_distances_mm"]["TL-TR"] == pytest.approx(imager)
        assert result["side_differences_mm"]["TL-TR"] == pytest.approx(imager - 200)
        for length in result["outer_distances_mm"].values():
            assert abs(length - 200) < 2
        diagonal = float(np.hypot(centers["TL"]["x"] - centers["BR"]["x"], centers["TL"]["y"] - centers["BR"]["y"]))
        assert result["diagonals_mm"]["TL-BR"] == pytest.approx(diagonal)
        assert abs(diagonal - 200 * np.sqrt(2)) < 3
        hub = result["image_center_mm"]
        offset_x = centers["CTR"]["x"] - hub["x"]
        offset_y = centers["CTR"]["y"] - hub["y"]
        assert result["center_offset_x_mm"] == pytest.approx(offset_x)
        assert result["center_offset_y_mm"] == pytest.approx(offset_y)
        report = "\n".join(result_lines(result))
        assert "Center BB offset from image center:" in report
        assert f"X: {offset_x:+.2f} mm" in report
        assert f"Y: {offset_y:+.2f} mm" in report


def test_result_picture_keeps_the_field_visible_beside_a_bright_tail():
    image = np.full((80, 80), 59800.0)
    image[30:50, 30:50] = 59700.0
    image[10:18, 10:18] -= 150
    image[:4, :] = 65000.0
    shown = display_image(image)
    assert shown.mean() > 80
    assert shown[10:18, 10:18].mean() < shown[30:50, 30:50].mean()


def test_imager_pixel_spacing_is_projected_to_the_phantom():
    from pydicom.dataset import Dataset

    dataset = Dataset()
    dataset.ImagePlanePixelSpacing = [0.672, 0.672]
    dataset.RadiationMachineSAD = 1000
    dataset.RTImageSID = 1500
    column, row = isocenter_pixel_spacing(dataset)
    assert column == pytest.approx(0.448)
    assert row == pytest.approx(0.448)

    plain = Dataset()
    plain.PixelSpacing = [0.5, 0.4]
    assert isocenter_pixel_spacing(plain) == pytest.approx((0.4, 0.5))


def test_result_workspace_carries_the_image_and_points(tmp_path: Path):
    image = np.arange(12, dtype=np.float64).reshape(3, 4) + 59000.0
    centers = {name: {"x": 10.0 + index, "y": 20.0 + index} for index, name in enumerate(BB_NAMES)}
    result = {
        "analysis_type": "JawCalBBMVOpen",
        "centers_mm": centers,
    }
    path = result_labeler_workspace(image, (0.5, 0.25), result, tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert "image" not in payload
    assert "kind" not in payload
    assert payload["rects"] == []
    assert [item["name"] for item in payload["points"]] == list(BB_NAMES)
    assert payload["points"][0]["coordinates"] == [10.0, 20.0, 1.0]
    data = path.parent / "result_image.json.data"
    header = (data / "input_image.mhd").read_text(encoding="utf-8")
    assert "Offset = 0 0 0" in header
    assert "DimSize = 4 3 1" in header
    assert "ElementSpacing = 0.5 0.25 1" in header
    raw = np.fromfile(data / "input_image.raw", dtype="<f4").reshape(3, 4)
    assert raw == pytest.approx(image)
    assert payload["window_settings"]["width"] > 0


def test_workspace_file_name_stays_in_the_config_data_folder():
    params = {"analysis_params": {"baseline_case_file": "baseline_case.json"}}
    assert workspace_filename(params) == "baseline_case.json"
    with pytest.raises(ValueError):
        workspace_filename({"analysis_params": {"baseline_case_file": r"..\baseline_case.json"}})
    with pytest.raises(ValueError):
        workspace_filename({"analysis_params": {}})


def test_reference_stores_case1_image_and_bbs():
    from pylinac_imageqa.phantoms.jawcalbbmvopen import reference_config_path, reference_workspace_path

    config = reference_config_path("PFCC|TruebeamSH")
    assert config.name == "config.pfcc.truebeamsh.jawcalbbmvopen.json"
    workspace = reference_workspace_path(config)
    assert workspace == Path(str(config) + ".data") / "baseline_case.json"
    assert workspace.is_file()
    image, spacing, points = reference_case(config)
    manual_image = _image("case1")
    _, manual = _workspace("case1")
    assert image.shape == manual_image.shape
    assert np.max(np.abs(image - manual_image)) == 0
    assert spacing == pytest.approx(SPACING)
    for name in BB_NAMES:
        assert points[name]["x"] == pytest.approx(manual[name][0])
        assert points[name]["y"] == pytest.approx(manual[name][1])


def test_a_rigid_shift_transfers_the_reference_bbs():
    from scipy.ndimage import shift

    image = _image("case1")
    _, manual = _workspace("case1")
    moved = shift(image, shift=(3.0, -4.0), order=1, cval=float(np.median(image)))
    result = analyze_image(
        moved,
        SPACING,
        {"spd_mm": 1000, "sid_mm": 1500, "nominal_side_mm": 200},
    )
    for name in BB_NAMES:
        center = result["centers_mm"][name]
        assert center["x"] == pytest.approx(manual[name][0] - 4.0 * SPACING, abs=0.15)
        assert center["y"] == pytest.approx(manual[name][1] + 3.0 * SPACING, abs=0.15)
