import json
import zlib
from pathlib import Path

import numpy as np
import pytest

from pylinac_imageqa.analysis import default_phantom_config, phantom_pass_fail
from pylinac_imageqa.phantoms.jawcalbbmv10x10 import (
    JAWS,
    analyze_image,
    default_config,
    detect_edges,
    labeler_annotations,
    result_labeler_workspace,
    result_lines,
)

ROOT = Path(__file__).resolve().parents[1] / "ref_cases" / "JawCalBBMV10x10"
CONFIG = (
    Path(__file__).resolve().parents[1]
    / "pylinac_imageqa"
    / "configs"
    / "config.pfcc.truebeamsh.jawcalbbmv10x10.json"
)
SPACING = 0.44800196686750621


def _image(case: str) -> np.ndarray:
    raw = zlib.decompress((ROOT / f"{case}.json.data" / "input_image.zraw").read_bytes())
    return np.frombuffer(raw, dtype="<u2").reshape(640, 640).astype(np.float64)


def _manual_ctr(case: str) -> tuple[float, float]:
    data = json.loads((ROOT / f"{case}.json").read_text(encoding="utf-8"))
    point = next(item for item in data["points"] if item.get("name") == "CTR")
    return point["coordinates"][0], point["coordinates"][1]


def _params() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))["analysis_params"]


def test_config_has_the_baseline_and_tolerances():
    params = _params()
    assert params["baseline_case_file"] == "baseline_case.json"
    assert params["field_size_mm"] == 100
    assert params["jaw_tolerance_mm"] == 2
    assert params["center_tolerance_mm"] == 2
    assert params["edge_level"] == 0.5
    assert params["jaw_sides"] == {"X1": "-x", "X2": "+x", "Y1": "+y", "Y2": "-y"}
    assert default_phantom_config("JawCalBBMV10x10") == default_config()


def test_registration_moves_ctr_onto_the_manual_point():
    for case in ("case1", "case2", "case3"):
        result = analyze_image(_image(case), SPACING, _params())
        assert result["registration_roi"] == "REG segmentation"
        ctr = result["centers_mm"]["CTR"]
        x, y = _manual_ctr(case)
        assert np.hypot(ctr["x"] - x, ctr["y"] - y) < 1.0, case


def test_jaw_distances_and_field_size_are_consistent_across_cases():
    results = [analyze_image(_image(case), SPACING, _params()) for case in ("case1", "case2", "case3")]
    for result in results:
        for jaw in JAWS:
            assert abs(result["jaw_distances_mm"][jaw] - 50) < 2, jaw
            assert result["jaw_passed"][jaw] == "PASS"
        assert result["center_offset_passed"] == "PASS"
        assert result["passed"] == "PASS"
        edges = result["field_edges_mm"]
        assert result["field_size_mm"]["x"] == pytest.approx(edges["X2"]["x"] - edges["X1"]["x"])
        assert result["field_size_mm"]["y"] == pytest.approx(edges["Y1"]["y"] - edges["Y2"]["y"])
    sizes = np.array([[r["field_size_mm"]["x"], r["field_size_mm"]["y"]] for r in results])
    assert np.ptp(sizes, axis=0).max() < 0.2


def test_a_whole_image_shift_moves_ctr_and_keeps_the_jaw_distances():
    from scipy.ndimage import shift

    image = _image("case1")
    before = analyze_image(image, SPACING, _params())
    after = analyze_image(shift(image, (6.0, -9.0), order=1, mode="nearest"), SPACING, _params())
    moved = after["centers_mm"]["CTR"]
    start = before["centers_mm"]["CTR"]
    assert moved["x"] - start["x"] == pytest.approx(-9.0 * SPACING, abs=0.1)
    assert moved["y"] - start["y"] == pytest.approx(6.0 * SPACING, abs=0.1)
    for jaw in JAWS:
        assert after["jaw_distances_mm"][jaw] == pytest.approx(before["jaw_distances_mm"][jaw], abs=0.1)


def test_half_max_edges_of_a_synthetic_inverted_field():
    from scipy.ndimage import gaussian_filter

    rows, cols = np.mgrid[0:640, 0:640] * SPACING
    inside = ((cols >= 90.0) & (cols <= 195.0) & (rows >= 95.0) & (rows <= 192.0)).astype(float)
    image = 65500.0 - 5000.0 * gaussian_filter(inside, 3.0 / SPACING)

    def pixel_edge(mm: float, rising: bool) -> float:
        # Midway between the last pixel center on one side and the first on the other.
        first_inside = np.ceil(mm / SPACING) if rising else np.floor(mm / SPACING)
        neighbor = first_inside - 1 if rising else first_inside + 1
        return (first_inside + neighbor) / 2.0 * SPACING

    edges = detect_edges(image, (SPACING, SPACING), (0.0, 0.0), (143.0, 143.0), 50.0)
    assert edges["x"]["inverted"] is True
    assert edges["x"]["low"] == pytest.approx(pixel_edge(90.0, True), abs=0.02)
    assert edges["x"]["high"] == pytest.approx(pixel_edge(195.0, False), abs=0.02)
    assert edges["y"]["low"] == pytest.approx(pixel_edge(95.0, True), abs=0.02)
    assert edges["y"]["high"] == pytest.approx(pixel_edge(192.0, False), abs=0.02)


def test_jaw_sides_choose_which_edge_is_which_jaw():
    params = dict(_params(), jaw_sides={"X1": "+x", "X2": "-x", "Y1": "-y", "Y2": "+y"})
    flipped = analyze_image(_image("case1"), SPACING, params)
    normal = analyze_image(_image("case1"), SPACING, _params())
    assert flipped["jaw_distances_mm"]["X1"] == pytest.approx(normal["jaw_distances_mm"]["X2"])
    assert flipped["jaw_distances_mm"]["Y2"] == pytest.approx(normal["jaw_distances_mm"]["Y1"])
    with pytest.raises(ValueError):
        analyze_image(_image("case1"), SPACING, dict(_params(), jaw_sides={"X1": "+y", "Y2": "-x"}))


def test_pass_fail_rows_report_and_tight_tolerances():
    result = analyze_image(_image("case2"), SPACING, _params())
    rows = phantom_pass_fail(result, {})
    assert [row["field"] for row in rows] == ["jaw_x1", "jaw_x2", "jaw_y1", "jaw_y2", "center_offset"]
    assert rows[0]["limit"] == "50 ± 2"
    assert rows[-1]["limit"] == "≤ 2"
    report = "\n".join(result_lines(result))
    assert "Center BB offset from image center:" in report
    assert "X1: edge (" in report
    assert "Y2 (Gantry): edge (" in report
    assert rows[3]["label"] == "Y2 (Gantry) distance from CTR (mm)"
    assert "Overall: PASS" in report

    tight = analyze_image(_image("case2"), SPACING, dict(_params(), jaw_tolerance_mm=0.0, center_tolerance_mm=0.0))
    assert tight["passed"] == "FAIL"
    assert tight["center_offset_passed"] == "FAIL"
    assert "FAIL" in tight["jaw_passed"].values()


def test_labeler_workspace_has_ctr_edges_and_field_rect(tmp_path: Path):
    result = analyze_image(_image("case1"), SPACING, _params())
    points, rects = labeler_annotations(result)
    assert [item["name"] for item in points] == ["CTR", "X1", "X2", "Y1", "Y2 (Gantry)"]
    assert rects[0]["name"] == "FIELD"
    path = result_labeler_workspace(_image("case1"), (SPACING, SPACING), result, tmp_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert [item["name"] for item in payload["points"]] == ["CTR", "X1", "X2", "Y1", "Y2 (Gantry)"]
    assert payload["rects"][0]["name"] == "FIELD"


def test_result_image_shows_row_zero_on_top():
    import matplotlib

    matplotlib.use("Agg", force=True)
    from unittest import mock

    import matplotlib.pyplot as plt

    from pylinac_imageqa.phantoms import jawcalbbmv10x10 as module

    result = analyze_image(_image("case1"), SPACING, _params())
    captured = {}
    original = plt.close

    def keep(fig):
        captured["ax"] = fig.axes[0]
        original(fig)

    with mock.patch.object(plt, "close", keep):
        module._render_png(_image("case1"), (SPACING, SPACING), result)
    ax = captured["ax"]
    bottom, top = ax.get_ylim()
    assert top < bottom  # y (row) grows downward: row 0 / gantry side on top
    labels = [text.get_text() for text in ax.texts]
    assert any(label.startswith("Y2 (Gantry)") for label in labels)
    y2 = next(t for t in ax.texts if t.get_text().startswith("Y2"))
    y1 = next(t for t in ax.texts if t.get_text().startswith("Y1"))
    assert y2.get_position()[1] < y1.get_position()[1]
