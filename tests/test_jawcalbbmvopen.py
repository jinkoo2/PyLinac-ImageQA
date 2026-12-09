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
    assert saved["analysis_params"]["side_tolerance_mm"] == 2
    assert saved["analysis_params"]["center_tolerance_mm"] == 2
    assert default_config()["analysis_params"]["side_tolerance_mm"] == 2
    assert default_config()["analysis_params"]["center_tolerance_mm"] == 2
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
            limit = 0.15 if case == "case1" else 0.75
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


def test_registration_uses_the_reg_segmentation_of_the_baseline():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    result = analyze_image(_image("case1"), SPACING, config["analysis_params"])
    assert result["registration_roi"] == "REG segmentation"
    assert abs(result["registration"]["angle_deg"]) < 0.01


def test_a_rotation_and_shift_transfer_the_reference_bbs():
    from scipy.ndimage import rotate, shift

    image = _image("case1")
    _, manual = _workspace("case1")
    background = float(np.median(image))
    moved = rotate(image, 2.0, reshape=False, order=1, cval=background)
    moved = shift(moved, shift=(5.0, -7.0), order=1, cval=background)
    result = analyze_image(moved, SPACING, {"spd_mm": 1000, "sid_mm": 1500, "nominal_side_mm": 200})
    center = 639 / 2.0 * SPACING
    angle = np.deg2rad(-2.0)
    for name in BB_NAMES:
        dx = manual[name][0] - center
        dy = manual[name][1] - center
        expected_x = center + np.cos(angle) * dx - np.sin(angle) * dy - 7.0 * SPACING
        expected_y = center + np.sin(angle) * dx + np.cos(angle) * dy + 5.0 * SPACING
        got = result["centers_mm"][name]
        assert np.hypot(got["x"] - expected_x, got["y"] - expected_y) < 0.15, name


def test_sides_and_center_offset_pass_within_tolerance():
    from pylinac_imageqa.analysis import phantom_pass_fail

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    result = analyze_image(_image("case1"), SPACING, config["analysis_params"])
    assert result["side_tolerance_mm"] == 2
    assert result["center_tolerance_mm"] == 2
    for key, difference in result["side_differences_mm"].items():
        assert result["side_passed"][key] == ("PASS" if abs(difference) <= 2 else "FAIL")
    magnitude = result["center_offset_mm"]["magnitude"]
    assert result["center_offset_passed"] == ("PASS" if magnitude <= 2 else "FAIL")
    rows = phantom_pass_fail(result, config)
    assert [row["field"] for row in rows] == [
        "side_tl_tr", "side_tr_br", "side_br_bl", "side_bl_tl", "center_offset"
    ]
    for row in rows[:-1]:
        assert row["passed"] == (abs(row["value"] - 200) <= 2)
    assert rows[-1]["passed"] == (rows[-1]["value"] <= 2)
    assert rows[0]["limit"] == "200 \u00b1 2"
    assert rows[-1]["limit"] == "\u2264 2"
    overall = all(row["passed"] for row in rows)
    assert result["passed"] == ("PASS" if overall else "FAIL")
    report = "\n".join(result_lines(result))
    assert f"Overall: {result['passed']}" in report


def test_tight_tolerances_fail():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    params = dict(config["analysis_params"], side_tolerance_mm=0.0, center_tolerance_mm=0.0)
    result = analyze_image(_image("case3"), SPACING, params)
    assert result["center_offset_passed"] == "FAIL"
    assert "FAIL" in result["side_passed"].values()
    assert result["passed"] == "FAIL"
    assert "Overall: FAIL" in "\n".join(result_lines(result))


def test_negative_tolerance_is_rejected():
    with pytest.raises(ValueError):
        analyze_image(_image("case1"), SPACING, {"side_tolerance_mm": -1})


def test_each_bb_is_refined_from_its_own_segmentation():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert config["analysis_params"]["local_search_mm"] == 4
    result = analyze_image(_image("case3"), SPACING, config["analysis_params"])
    assert sorted(result["local_shifts_mm"]) == sorted(BB_NAMES)
    # case3 does not match the baseline rigidly: the BBs move by different amounts.
    shifts = np.array([[item["x"], item["y"]] for item in result["local_shifts_mm"].values()])
    assert np.abs(shifts).max() > 0.5
    report = "\n".join(result_lines(result))
    assert "Per-BB adjustment from the rigid fusion" in report


def test_side_lengths_follow_a_magnified_image():
    """A rigid fusion alone would keep the baseline side lengths; the per-BB
    refinement must see a 1 % larger square."""
    from scipy.ndimage import affine_transform

    image = _image("case1")
    scale = 1.01
    center = (np.array(image.shape) - 1) / 2.0
    zoomed = affine_transform(image, np.eye(2) / scale, offset=center - center / scale, order=1, mode="nearest")
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    before = analyze_image(image, SPACING, config["analysis_params"])
    after = analyze_image(zoomed, SPACING, config["analysis_params"])
    for key, length in before["outer_distances_mm"].items():
        assert after["outer_distances_mm"][key] == pytest.approx(length * scale, abs=0.15), key


def test_one_moved_bb_changes_only_its_sides():
    from scipy.ndimage import shift

    image = _image("case1")
    _, manual = _workspace("case1")
    x, y = manual["TL"]
    row, col = int(round(y / SPACING)), int(round(x / SPACING))
    half = 20
    moved = image.copy()
    patch = shift(image, (0.0, 3.0), order=1, mode="nearest")  # TL 3 px (1.34 mm) to +x
    moved[row - half : row + half, col - half : col + half] = patch[row - half : row + half, col - half : col + half]
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    before = analyze_image(image, SPACING, config["analysis_params"])
    after = analyze_image(moved, SPACING, config["analysis_params"])
    step = 3.0 * SPACING
    assert after["centers_mm"]["TL"]["x"] - before["centers_mm"]["TL"]["x"] == pytest.approx(step, abs=0.15)
    assert after["outer_distances_mm"]["TL-TR"] == pytest.approx(before["outer_distances_mm"]["TL-TR"] - step, abs=0.15)
    assert after["outer_distances_mm"]["TR-BR"] == pytest.approx(before["outer_distances_mm"]["TR-BR"], abs=0.05)
    assert after["outer_distances_mm"]["BR-BL"] == pytest.approx(before["outer_distances_mm"]["BR-BL"], abs=0.05)
