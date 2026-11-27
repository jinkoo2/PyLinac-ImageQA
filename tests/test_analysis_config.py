import json
from pathlib import Path

from pylinac_imageqa.analysis import (
    LAS_VEGAS_PASS_FAIL,
    LEEDS_PASS_FAIL,
    coerce_number,
    default_phantom_config,
    lasvegas_pass_fail,
    load_analysis_params,
    missing_default_message,
    phantom_pass_fail,
    save_analysis_params,
)


def test_save_analysis_params_keeps_the_rest_of_the_config(tmp_path: Path):
    path = tmp_path / "config.pfcc.truebeamsh.leedstor.json"
    path.write_text(
        json.dumps(
            {
                "analysis_params": {"ssd": 1480.0, "angle_adjustment": 0, "invert": False},
                "publish_pdf_params": {"logo": "logo.jpg", "results_font_size": 9},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    params = load_analysis_params(path)
    params["angle_adjustment"] = -3
    params["ssd"] = 1460.0
    save_analysis_params(path, params)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["analysis_params"]["angle_adjustment"] == -3
    assert saved["analysis_params"]["ssd"] == 1460.0
    assert saved["analysis_params"]["invert"] is False
    assert saved["publish_pdf_params"]["logo"] == "logo.jpg"


def test_save_analysis_params_keeps_nested_expected_hu(tmp_path: Path):
    path = tmp_path / "config.pfcc.truebeamsh.catphan.json"
    path.write_text(
        json.dumps(
            {
                "catphan_model": "604",
                "analysis_params": {
                    "hu_tolerance": 60,
                    "expected_hu_values": {"Air": -1000.0, "PMP": -186.0},
                },
            }
        ),
        encoding="utf-8",
    )
    params = load_analysis_params(path)
    params["hu_tolerance"] = 50
    params["expected_hu_values"]["Air"] = -980.0
    save_analysis_params(path, params)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["catphan_model"] == "604"
    assert saved["analysis_params"]["hu_tolerance"] == 50
    assert saved["analysis_params"]["expected_hu_values"]["Air"] == -980.0
    assert saved["analysis_params"]["expected_hu_values"]["PMP"] == -186.0


def test_unknown_phantom_has_no_default_config():
    assert default_phantom_config("JawCalBB") is None
    assert default_phantom_config("CatPhan")["analysis_params"]["hu_tolerance"] == 40
    message = missing_default_message("Jaw Calibration with BB")
    assert "Jaw Calibration with BB" in message
    assert "cannot be created" in message


def test_lasvegas_limits_come_from_the_routine_cases():
    config = {"pass_fail": LAS_VEGAS_PASS_FAIL}
    typical = {
        "analysis_type": "Las Vegas",
        "median_contrast": 0.10769608303517064,
        "median_cnr": 29.30791978584083,
        "num_contrast_rois_seen": 15,
        "percent_integral_uniformity": 87.2739786195691,
    }
    rows = {row["field"]: row for row in lasvegas_pass_fail(typical, config)}
    assert rows["median_contrast"]["value"] == 0.108
    assert rows["median_contrast"]["passed"] is True
    assert rows["median_cnr"]["passed"] is True
    assert rows["rois_seen"]["passed"] is True
    assert rows["percent_integral_uniformity"]["value"] == 87.27
    assert rows["percent_integral_uniformity"]["passed"] is True
    outlier = {
        "analysis_type": "Las Vegas",
        "median_contrast": 0.04699,
        "median_cnr": 12.78,
        "num_contrast_rois_seen": 10,
        "percent_integral_uniformity": 98.82,
    }
    failed = {row["field"]: row["passed"] for row in lasvegas_pass_fail(outlier, config)}
    assert failed == {
        "median_contrast": False,
        "median_cnr": False,
        "rois_seen": False,
        "percent_integral_uniformity": True,
    }
    assert phantom_pass_fail({"analysis_type": "QC-3", "median_contrast": 0.01}, config) == []
    assert default_phantom_config("LasVegas")["pass_fail"] == LAS_VEGAS_PASS_FAIL
    assert "pass_fail" not in default_phantom_config("QC3")


def test_leeds_limits_include_relative_mtf_50():
    config = {"pass_fail": LEEDS_PASS_FAIL}
    typical = {
        "analysis_type": "Leeds",
        "median_contrast": 0.04476,
        "median_cnr": 12.54,
        "num_contrast_rois_seen": 18,
        "percent_integral_uniformity": 98.474,
        "mtf_lp_mm": [{"80": 1.4}, {"50": 1.0970427233581594}],
    }
    rows = {row["field"]: row for row in phantom_pass_fail(typical, config)}
    assert rows["median_contrast"]["value"] == 0.045
    assert rows["median_contrast"]["passed"] is True
    assert rows["median_cnr"]["passed"] is True
    assert rows["rois_seen"]["minimum"] == 18
    assert rows["rois_seen"]["passed"] is True
    assert rows["percent_integral_uniformity"]["value"] == 98.47
    assert rows["percent_integral_uniformity"]["passed"] is True
    assert rows["mtf_50_lp_mm"]["value"] == 1.097
    assert rows["mtf_50_lp_mm"]["minimum"] == 1.05
    assert rows["mtf_50_lp_mm"]["passed"] is True
    low = dict(typical, mtf_lp_mm=[{"50": 0.9}], num_contrast_rois_seen=17)
    failed = {row["field"]: row["passed"] for row in phantom_pass_fail(low, config)}
    assert failed["mtf_50_lp_mm"] is False
    assert failed["rois_seen"] is False
    assert default_phantom_config("LeedsTOR")["pass_fail"] == LEEDS_PASS_FAIL


def test_coerce_number_keeps_integers():
    assert coerce_number("-3", -3) == -3
    assert isinstance(coerce_number("-3", -3), int)
    assert coerce_number("1480.0", 1480.0) == 1480.0
    assert isinstance(coerce_number("1480.0", 1480.0), float)
