import json
import zlib
from pathlib import Path

import numpy as np
import pytest

from pylinac_imageqa.analysis import default_phantom_config, phantom_pass_fail
from pylinac_imageqa.phantoms.jawcalbbkv import (
    BB_NAMES,
    REFINE_NAMES,
    analyze_image,
    default_config,
    reference_case,
    reference_config_path,
    result_lines,
)

ROOT = Path(__file__).resolve().parents[1] / "ref_cases" / "JawCalBBkV"
CONFIG = (
    Path(__file__).resolve().parents[1]
    / "pylinac_imageqa"
    / "configs"
    / "config.pfcc.truebeamsh.jawcalbbkv.json"
)
CASES = ("case1", "case2", "case2.wire")


def _case(case: str) -> tuple[np.ndarray, float]:
    data = ROOT / f"{case}.json.data"
    header = (data / "input_image.mhd").read_text(encoding="utf-8")
    line = next(item for item in header.splitlines() if item.startswith("ElementSpacing"))
    spacing = float(line.split("=")[1].split()[0])
    raw = zlib.decompress((data / "input_image.zraw").read_bytes())
    return np.frombuffer(raw, dtype="<u4").reshape(768, 1024).astype(np.float64), spacing


def _manual(case: str) -> dict:
    data = json.loads((ROOT / f"{case}.json").read_text(encoding="utf-8"))
    return {item["name"]: item["coordinates"][:2] for item in data["points"]}


def _params() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))["analysis_params"]


def test_config_and_baseline():
    params = _params()
    assert params["nominal_side_mm"] == 100
    assert params["side_tolerance_mm"] == 2
    assert params["center_tolerance_mm"] == 2
    assert params["baseline_case_file"] == "baseline_case.json"
    assert default_phantom_config("JawCalBBkV") == default_config()
    assert reference_config_path("PFCC|TruebeamSH").name == "config.pfcc.truebeamsh.jawcalbbkv.json"
    image, spacing, points = reference_case(CONFIG)
    assert image.shape == (768, 1024)  # 32-bit baseline image
    assert spacing == pytest.approx(0.2587, abs=1e-4)
    assert sorted(points) == sorted(BB_NAMES)


@pytest.mark.parametrize("case", CASES)
def test_reference_cases_find_the_bbs_and_pass(case):
    image, spacing = _case(case)
    manual = _manual(case)
    result = analyze_image(image, spacing, _params())
    assert result["analysis_type"] == "JawCalBBkV"
    assert result["registration_roi"] == "REG segmentation"
    for name in BB_NAMES:
        center = result["centers_mm"][name]
        x, y = manual[name]
        assert np.hypot(center["x"] - x, center["y"] - y) < 0.3, (case, name)
    for key, length in result["outer_distances_mm"].items():
        assert abs(length - 100) < 0.5, key
        assert result["side_passed"][key] == "PASS"
    assert result["center_offset_mm"]["magnitude"] < 0.5
    assert result["passed"] == "PASS"


def test_only_the_corner_bbs_are_adjusted():
    image, spacing = _case("case2")
    result = analyze_image(image, spacing, _params())
    assert sorted(result["local_shifts_mm"]) == sorted(REFINE_NAMES)
    assert result["centers_mm"]["CTR"] == pytest.approx(result["rigid_centers_mm"]["CTR"])
    report = "\n".join(result_lines(result))
    assert report.startswith("Jaw Calibration BB, kV image")
    assert "CTR: none (rigid fusion only)" in report


def test_the_wire_over_tr_lowers_the_match_but_not_the_position():
    image, spacing = _case("case2.wire")
    result = analyze_image(image, spacing, _params())
    ncc = {name: item["ncc"] for name, item in result["local_shifts_mm"].items()}
    assert ncc["TR"] < 0.6 < min(ncc["TL"], ncc["BL"], ncc["BR"])
    x, y = _manual("case2.wire")["TR"]
    tr = result["centers_mm"]["TR"]
    assert np.hypot(tr["x"] - x, tr["y"] - y) < 0.2


def test_side_lengths_follow_a_magnified_image():
    from scipy.ndimage import affine_transform

    image, spacing = _case("case1")
    scale = 1.01
    center = (np.array(image.shape) - 1) / 2.0
    zoomed = affine_transform(image, np.eye(2) / scale, offset=center - center / scale, order=1, mode="nearest")
    before = analyze_image(image, spacing, _params())
    after = analyze_image(zoomed, spacing, _params())
    for key, length in before["outer_distances_mm"].items():
        assert after["outer_distances_mm"][key] == pytest.approx(length * scale, abs=0.1), key


def test_pass_fail_rows_and_tight_tolerances():
    image, spacing = _case("case2")
    result = analyze_image(image, spacing, _params())
    rows = phantom_pass_fail(result, {})
    assert [row["field"] for row in rows] == ["side_tl_tr", "side_tr_br", "side_br_bl", "side_bl_tl", "center_offset"]
    assert rows[0]["limit"] == "100 ± 2"
    tight = analyze_image(image, spacing, dict(_params(), side_tolerance_mm=0.0, center_tolerance_mm=0.0))
    assert tight["passed"] == "FAIL"


def test_docuforms_values_and_title():
    from pylinac_imageqa.docuforms import _PHANTOM_TITLES, form_html, jawcal_values

    image, spacing = _case("case1")
    result = analyze_image(image, spacing, _params())
    values = jawcal_values(result)
    assert values["side_tl_tr_expected"] == 100
    assert values["overall_passed"] == "PASS"
    assert _PHANTOM_TITLES["jawcalbbkv"] == "kV Image Geometry Check (JawCalBBkV)"
    html = form_html("ImageQA PFCC TrueBeamSH kV Image Geometry Check (JawCalBBkV)", values, result)
    assert "Outer BB Square Sides (mm)" in html
    from pylinac_imageqa.cases import ImageCase
    from pylinac_imageqa.docuforms import submission_values

    submitted = submission_values(ImageCase(phantom="JawCalBBkV"), result)
    assert "pylinac_version" not in submitted
    assert "Pylinac version" not in form_html("ImageQA", submitted, result)
