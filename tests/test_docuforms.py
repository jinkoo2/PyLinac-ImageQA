import json
from pathlib import Path

from pylinac_imageqa.cases import ImageCase
from pylinac_imageqa.docuforms import (
    analysis_images,
    form_html,
    form_id,
    form_title,
    overall_result,
    submission_values,
    submit_case,
)


def _case(**kwargs) -> ImageCase:
    base = dict(
        site="PFCC",
        device="TruebeamSH",
        device_name="TrueBeamSH",
        phantom="LeedsTOR",
        performed_by="jkim20",
        performed_date="2026-11-12",
        performed_time="12:34:29",
    )
    base.update(kwargs)
    return ImageCase(**base)


def test_form_id_uses_site_device_and_phantom():
    assert form_id("PFCC", "TruebeamSH", "LeedsTOR") == "pylinac_imageqa_pfcc_truebeamsh_leedstor"
    assert form_id("SBUH", "Edge", "CatPhan") == "pylinac_imageqa_sbuh_edge_catphan"


def test_catphan_form_matches_the_review_layout_and_omits_warnings():
    result = {
        "catphan_model": "604",
        "catphan_roll_deg": 0.2,
        "warnings": [{"message": "5 roi items", "category": "UserWarning"}],
        "config": {"logo": "logo.jpg", "analysis_params": {"scaling_tolerance": 1}},
        "ctp404": {
            "hu_tolerance": 40,
            "hu_linearity_passed": True,
            "geometry_passed": True,
            "avg_line_distance_mm": 50.1,
            "line_distances_mm": [50.2, 49.8, 50.0, 49.9],
            "measured_slice_thickness_mm": 2.49,
            "thickness_passed": True,
            "low_contrast_visibility": 3.2,
            "hu_rois": {
                "Air": {"value": -998.2, "nominal_value": -1000, "difference": 1.8, "passed": True},
                "50% Bone": {"value": 800, "nominal_value": 848, "difference": -48, "passed": False},
            },
        },
        "ctp486": {
            "passed": True,
            "uniformity_index": 1.2,
            "integral_non_uniformity": 0.004,
            "rois": {"Center": {"value": 2.0, "nominal_value": 0, "difference": 2.0, "passed": True}},
        },
        "ctp528": {"mtf_lp_mm": {"50": 0.42, "10": None}, "roi_settings": {"region_1": {"angle": 1}}},
    }
    values = submission_values(_case(phantom="CatPhan"), result)
    assert values["hu_air"] == -998.2
    assert values["hu_air_expected"] == -1000
    assert values["hu_air_difference"] == 1.8
    assert values["hu_tolerance"] == 40
    assert values["hu_air_passed"] == "PASS"
    assert values["hu_50_bone_passed"] == "FAIL"
    assert values["geo_1"] == 50.2
    assert values["geo_1_expected"] == 50
    assert "warnings" not in " ".join(values)
    assert "roi_settings" not in " ".join(values)
    assert "logo" not in values
    html = form_html("ImageQA", values, result)
    assert "HU Consistency" in html
    assert "Geometric Accuracy" in html
    assert "Uniformity (HU)" in html
    assert 'name="hu_air"' in html
    assert "Expected" in html
    assert "Difference" in html
    assert "input-group" in html
    assert "warnings" not in html.lower()
    assert "#15803d" in html and "#dc2626" in html
    assert 'id="hu_tolerance" name="hu_tolerance" type="number"' in html
    assert "data-pass-range" not in html
    assert overall_result(values) == "FAIL"


def test_forms_include_imaging_technique_numbers(tmp_path: Path):
    image = tmp_path / "input_000.dcm"
    _write_ct(image)
    case = _case(phantom="CatPhan", dim=3, folder=tmp_path, files=[str(image)])
    result = {"catphan_model": "604", "ctp404": {"hu_linearity_passed": True, "hu_rois": {}}}
    values = submission_values(case, result)
    assert values["tech_kvp"] == 120
    assert values["tech_slices"] == 1
    assert values["tech_sid_cm"] == 150.0
    assert isinstance(values["tech_tube_current_ma"], (int, float))
    html = form_html("ImageQA", values, result)
    assert "Imaging technique" in html
    assert 'id="tech_kvp" name="tech_kvp" type="number"' in html
    assert 'id="tech_kernel" name="tech_kernel" type="text"' in html

    planar = _case(phantom="LasVegas", dim=2, folder=tmp_path, files=[str(image)])
    planar_result = {"analysis_type": "Las Vegas", "low_contrast_rois": [], "median_contrast": 0.1}
    planar_values = submission_values(planar, planar_result)
    planar_html = form_html("ImageQA", planar_values, planar_result)
    assert "Imaging technique" in planar_html
    assert 'type="number"' in planar_html


def _write_ct(path: Path) -> None:
    import pydicom
    from pydicom.dataset import FileDataset, FileMetaDataset
    from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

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
    dataset.Rows = 4
    dataset.Columns = 4
    dataset.BitsAllocated = 16
    dataset.BitsStored = 16
    dataset.HighBit = 15
    dataset.PixelRepresentation = 0
    dataset.SamplesPerPixel = 1
    dataset.PhotometricInterpretation = "MONOCHROME2"
    dataset.PixelData = b"\x00\x00" * 16
    dataset.KVP = "120"
    dataset.XRayTubeCurrent = "200"
    dataset.DistanceSourceToDetector = "1500"
    dataset.ConvolutionKernel = "Ram-Lak"
    dataset.save_as(str(path), write_like_original=False)
    del pydicom


def test_catphan_low_contrast_rois_do_not_fail_the_case():
    result = {
        "catphan_model": "604",
        "ctp404": {
            "hu_linearity_passed": True,
            "geometry_passed": True,
            "thickness_passed": True,
            "hu_rois": {"Air": {"value": -1000, "nominal_value": -1000, "difference": 0, "passed": True}},
        },
        "ctp486": {"passed": True},
        "ctp515": {
            "num_rois_seen": 1,
            "roi_results": {
                "15": {"visibility": 2.4, "passed visibility": True},
                "3": {"visibility": 0.2, "passed visibility": False},
            },
        },
    }
    values = submission_values(_case(phantom="CatPhan"), result)
    assert values["lc_15_visible"] == "Visible"
    assert values["lc_3_visible"] == "Not Visible"
    assert "lc_15_passed" not in values
    assert "lc_3_passed" not in values
    assert overall_result(values) == "PASS"
    html = form_html("ImageQA", values, result)
    assert 'name="lc_3_visible"' in html
    assert 'name="lc_3_passed"' not in html
    assert 'v === "VISIBLE"' in html


def _planar_result(**kwargs):
    result = {
        "analysis_type": "Leeds",
        "median_contrast": 0.052,
        "median_cnr": 1.8,
        "num_contrast_rois_seen": 1,
        "percent_integral_uniformity": 98.2,
        "phantom_center_x_y": [100.2, 200.4],
        "phantom_area": 12345.6,
        "warnings": [{"message": "12 roi items", "category": "UserWarning"}],
        "config": {"logo": "logo.jpg"},
        "low_contrast_rois": [
            {
                "contrast method": "Michelson",
                "visibility": 120.0,
                "visibility threshold": 100.0,
                "passed visibility": True,
                "contrast": 0.06,
                "cnr": 2.1,
                "signal to noise": 4.0,
            },
            {
                "visibility": 40.0,
                "visibility threshold": 100.0,
                "passed visibility": False,
                "contrast": 0.02,
                "cnr": 0.4,
            },
        ],
        "mtf_lp_mm": [{"80": 0.71}, {"50": 0.45}, {"30": None}],
    }
    result.update(kwargs)
    return result


def test_leeds_form_uses_sections_and_drops_warnings():
    result = _planar_result()
    values = submission_values(_case(phantom="LeedsTOR"), result)
    assert values["median_contrast"] == 0.052
    assert values["rois_seen"] == 1
    assert isinstance(values["rois_seen"], int)
    assert values["lc_1"] == 120.0
    assert values["lc_1_threshold"] == 100.0
    assert values["lc_1_contrast"] == 0.06
    assert values["lc_1_cnr"] == 2.1
    assert values["lc_1_seen"] == "Visible"
    assert values["lc_2_seen"] == "Not Visible"
    assert values["mtf_80_lp_mm"] == 0.71
    assert values["mtf_50_lp_mm"] == 0.45
    assert "mtf_30_lp_mm" not in values
    assert "warnings" not in " ".join(values)
    assert "logo" not in values
    assert "phantom_center" not in " ".join(values)
    assert "signal_to_noise" not in " ".join(values)
    html = form_html("ImageQA", values, result)
    assert "Low Contrast" in html
    assert "Spatial Resolution (MTF)" in html
    assert "ROI 1" in html
    assert "Visibility" in html
    assert "Threshold" in html
    assert "input-group" in html
    assert "warnings" not in html.lower()
    assert 'data-pass-fail="1"' in html
    assert "lc_1_passed" not in values
    assert values["median_contrast_minimum"] == 0.04
    assert values["median_cnr_minimum"] == 11
    assert values["rois_seen_minimum"] == 18
    assert values["percent_integral_uniformity_minimum"] == 98
    assert values["mtf_50_lp_mm_minimum"] == 1.05
    assert values["mtf_50_lp_mm_passed"] == "FAIL"
    assert "mtf_80_lp_mm_passed" not in values
    assert "Relative MTF 50%" in html
    assert 'name="mtf_50_lp_mm_passed"' in html
    assert overall_result(values) == "FAIL"
    rois = [
        {"visibility": 1, "visibility threshold": 1, "passed visibility": index < 12, "contrast": 0.1, "cnr": 1}
        for index in range(18)
    ]
    full = _planar_result(num_contrast_rois_seen=12, low_contrast_rois=rois)
    full_values = submission_values(_case(phantom="LeedsTOR"), full)
    full_html = form_html("ImageQA", full_values, full)
    assert full_values["rois_seen"] == 12
    assert isinstance(full_values["rois_seen"], int)
    assert "Low-contrast ROIs seen (of 18)" in full_html
    assert 'id="rois_seen" name="rois_seen" type="number"' in full_html


def test_las_vegas_form_has_low_contrast_rows_and_no_mtf_section():
    result = _planar_result(analysis_type="Las Vegas", mtf_lp_mm=None)
    values = submission_values(_case(phantom="LasVegas"), result)
    html = form_html("ImageQA", values, result)
    assert "Low Contrast" in html
    assert "Spatial Resolution" not in html
    assert "warnings" not in html.lower()
    assert values["lc_2_seen"] == "Not Visible"
    rois = [
        {"visibility": 1, "visibility threshold": 1, "passed visibility": index < 16, "contrast": 0.1, "cnr": 1}
        for index in range(20)
    ]
    full = _planar_result(
        analysis_type="Las Vegas",
        mtf_lp_mm=None,
        num_contrast_rois_seen=16,
        low_contrast_rois=rois,
    )
    full_values = submission_values(_case(phantom="LasVegas"), full)
    full_html = form_html("ImageQA", full_values, full)
    assert full_values["rois_seen"] == 16
    assert isinstance(full_values["rois_seen"], int)
    assert "Low-contrast ROIs seen (of 20)" in full_html
    assert 'id="rois_seen" name="rois_seen" type="number"' in full_html
    assert "phantom_area_mm2" not in values
    assert values["median_contrast_minimum"] == 0.1
    assert values["median_cnr_minimum"] == 25
    assert values["rois_seen_minimum"] == 15
    assert values["percent_integral_uniformity_minimum"] == 87
    assert values["median_contrast_passed"] == "FAIL"
    assert values["rois_seen_passed"] == "FAIL"
    assert full_values["rois_seen_passed"] == "PASS"
    assert "Minimum" in full_html
    assert 'name="rois_seen_passed"' in full_html
    assert overall_result(full_values) == "FAIL"


def test_qc_forms_use_the_planar_sections():
    result = _planar_result(
        analysis_type="SI QC-3",
        phantom_area=5363.8167,
        num_contrast_rois_seen=5,
    )
    values = submission_values(_case(phantom="QC3"), result)
    assert values["median_contrast"] == 0.052
    assert values["rois_seen"] == 5
    assert values["phantom_area_mm2"] == 5363.82
    assert values["mtf_80_lp_mm"] == 0.71
    assert values["mtf_50_lp_mm"] == 0.45
    assert "mtf_30_lp_mm" not in values
    assert "median_contrast_passed" not in values
    assert "warnings" not in " ".join(values)
    html = form_html("ImageQA", values, result)
    assert "Case Information" in html
    assert "Summary" in html
    assert "Low Contrast" in html
    assert "Spatial Resolution (MTF)" in html
    assert "Area (mm^2)" in html
    assert "ROI 1" in html
    assert "MTF 80%" in html
    assert "warnings" not in html.lower()
    assert "Minimum" not in html

    qckv = _planar_result(analysis_type="SI QC-kV", phantom_area=4100.126)
    qckv_values = submission_values(_case(phantom="QCkV"), qckv)
    qckv_html = form_html("ImageQA", qckv_values, qckv)
    assert qckv_values["phantom_area_mm2"] == 4100.13
    assert "Low Contrast" in qckv_html
    assert "Area (mm^2)" in qckv_html


def test_fc2_form_uses_field_and_offset_sections():
    result = {
        "field_size_x_mm": 149.3404,
        "field_size_y_mm": 148.2197,
        "field_epid_offset_x_mm": 0.231,
        "field_epid_offset_y_mm": 0.452,
        "field_bb_offset_x_mm": 0.567,
        "field_bb_offset_y_mm": -0.483,
        "bb_detection_method": "automatic",
        "warnings": [{"message": "ignored", "category": "UserWarning"}],
        "config": {"logo": "logo.jpg"},
    }
    values = submission_values(_case(phantom="FC2MV"), result)
    assert values["field_size_x_mm"] == 149.3
    assert values["field_size_y_mm"] == 148.2
    assert values["field_epid_offset_x_mm"] == 0.2
    assert values["field_bb_offset_y_mm"] == -0.5
    assert values["bb_detection_method"] == "Automatic"
    assert "warnings" not in " ".join(values)
    assert "logo" not in "".join(values)
    html = form_html("ImageQA", values, result)
    assert "Case Information" in html
    assert "Field size" in html
    assert "Field center from EPID" in html
    assert "Field center from BB" in html
    assert "Crossplane (mm)" in html
    assert "BB detection" in html
    assert "input-group" in html
    assert "warnings" not in html.lower()


def _pdf_text(path: Path) -> str:
    import base64
    import re
    import zlib

    data = path.read_bytes()
    chunks: list[bytes] = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = match.group(1).strip()
        if raw.endswith(b"~>"):
            raw = base64.a85decode(raw, adobe=True)
        try:
            raw = zlib.decompress(raw)
        except zlib.error:
            pass
        chunks.append(raw)
    return b"\n".join(chunks).decode("latin1", errors="ignore")


def test_jawcal_pdf_footer_does_not_name_pylinac(tmp_path: Path):
    from PIL import Image

    from pylinac_imageqa.phantoms.helper import publish_planar_pdf

    logo = tmp_path / "logo.png"
    Image.new("RGB", (8, 8), "white").save(logo)

    class Report:
        common_name = "Jaw Calibration"

        def results(self, as_list=False):
            lines = ["Outer side"]
            return lines if as_list else "\n".join(lines)

        def save_analyzed_image(self, target):
            data = logo.read_bytes()
            target.write(data)
            target.seek(0)

    publish_planar_pdf(
        Report(),
        tmp_path,
        {"publish_pdf_params": {"logo": str(logo)}},
        "",
        {"Performed By": "jkim20"},
        lambda _message: None,
        credit_pylinac=False,
    )
    text = _pdf_text(tmp_path / "result.pdf")
    assert "Generated on " in text
    assert "Pylinac v" not in text


def test_submission_includes_pylinac_version_and_skips_the_config():
    values = submission_values(
        _case(),
        {"median_contrast": 0.05, "config": {"logo": "logo.jpg"}, "passed": True},
    )
    assert values["pylinac_version"]
    assert values["median_contrast"] == 0.05
    assert values["passed"] == "true"
    assert values["performed_at"] == "2026-11-12T12:34:29"
    assert "logo" not in "".join(values)
    assert "pylinac_version" in form_html("ImageQA", values)


def test_missing_form_is_created_then_the_results_are_submitted(tmp_path: Path, monkeypatch):
    folder = tmp_path / "case"
    folder.mkdir()
    (folder / "result.json").write_text(
        json.dumps({"median_contrast": 0.05, "config": {"logo": "logo.jpg"}}),
        encoding="utf-8",
    )
    (folder / "result.pdf").write_bytes(b"%PDF-1.4")
    calls = []

    def fake_request(url, method, payload, timeout=120):
        calls.append((method, url, payload))
        if method == "GET":
            return 404, {}
        if url.endswith("/api/forms"):
            return 201, {"status": "ok"}
        return 201, {"_id": "sub1"}

    monkeypatch.setattr("pylinac_imageqa.docuforms._request", fake_request)
    monkeypatch.setattr(
        "pylinac_imageqa.docuforms.upload_file",
        lambda root, path, name, timeout=120: {"url": "http://files/" + name, "originalName": name},
    )
    case = _case(folder=folder)
    result = submit_case(case, {"DocuFormsUrl": "https://roweb3.uhmc.sbuh.stonybrook.edu:9002"})
    assert result["created"] is True
    assert result["form_id"] == "pylinac_imageqa_pfcc_truebeamsh_leedstor"
    assert result["id"] == "sub1"
    created = next(payload for method, url, payload in calls if method == "POST" and url.endswith("/api/forms"))
    assert created["id"] == "pylinac_imageqa_pfcc_truebeamsh_leedstor"
    assert "pylinac_version" in created["html"]
    submitted = next(payload for method, url, payload in calls if str(url).endswith("/submit"))
    assert submitted["values"]["pylinac_version"]
    assert submitted["values"]["median_contrast"] == 0.05
    assert "logo" not in submitted["values"]
    report = json.loads(submitted["values"]["result_pdf"])
    assert report["originalName"] == "reports.pdf"
    assert report["url"].startswith("data:application/pdf;base64,")
    assert {item["originalName"] for item in submitted["attachments"]} == {"reports.pdf"}
    assert "9001" in calls[0][1]


def test_a_previous_submission_is_replaced(tmp_path: Path, monkeypatch):
    folder = tmp_path / "case"
    folder.mkdir()
    (folder / "result.json").write_text(json.dumps({"median_contrast": 0.05}), encoding="utf-8")
    (folder / ".docuforms2.json").write_text(json.dumps({"submission_id": "old-sub"}), encoding="utf-8")
    calls = []

    def fake_request(url, method, payload, timeout=120):
        calls.append((method, url, payload))
        if method == "DELETE":
            return 200, {"status": "ok"}
        if method == "GET" and "/submissions" in url:
            return 200, [{"id": "old-sub"}, {"id": "same-time"}, {"id": "sub-new"}]
        if method == "GET":
            return 200, {"html": "same"}
        if url.endswith("/api/forms"):
            return 200, {"status": "ok"}
        return 201, {"_id": "sub-new"}

    monkeypatch.setattr("pylinac_imageqa.docuforms._request", fake_request)
    monkeypatch.setattr(
        "pylinac_imageqa.docuforms.upload_file",
        lambda root, path, name, timeout=120: {"url": "http://files/" + name, "originalName": name},
    )
    result = submit_case(_case(folder=folder), {"DocuFormsUrl": "https://roweb3.uhmc.sbuh.stonybrook.edu:9001"})

    assert result["id"] == "sub-new"
    assert result["replaced"] == ["old-sub", "same-time"]
    deleted = [url for method, url, _payload in calls if method == "DELETE"]
    assert deleted[0].endswith("/submissions/old-sub")
    assert deleted[1].endswith("/submissions/same-time")
    saved = json.loads((folder / ".docuforms2.json").read_text(encoding="utf-8"))
    assert saved["submission_id"] == "sub-new"


def test_form_has_image_fields_for_analysis_pngs(tmp_path: Path):
    folder = tmp_path / "case"
    folder.mkdir()
    (folder / "analyzed_image.png").write_bytes(b"png")
    (folder / "analyzed_subimage.hu.png").write_bytes(b"png")
    (folder / "logo.jpg").write_bytes(b"jpg")
    found = analysis_images(folder)
    assert [item[0] for item in found] == ["image_analyzed", "image_hu"]
    values = {
        "image_analyzed": "data:image/png;base64,abc",
        "image_analyzed_img": "data:image/png;base64,abc",
        "result_pdf": "/uploads/result.pdf",
    }
    html = form_html("ImageQA", values)
    assert 'id="image_analyzed"' in html
    assert 'data-file-type="image"' in html
    assert 'data-file-target-element-id="image_analyzed_img"' in html
    assert 'id="image_analyzed_img"' in html
    assert "display:block" in html
    assert "data-download-link" not in html.split("Images", 1)[-1]
    assert 'id="result_pdf_download"' in html
    assert 'download="reports.pdf"' in html


def test_submit_uploads_analysis_images(tmp_path: Path, monkeypatch):
    folder = tmp_path / "case"
    folder.mkdir()
    (folder / "result.json").write_text(json.dumps({"median_contrast": 0.05}), encoding="utf-8")
    (folder / "analyzed_image.png").write_bytes(b"png")
    calls = []

    def fake_request(url, method, payload, timeout=120):
        calls.append((method, url, payload))
        if method == "GET":
            return 200, {"html": "old"}
        return 201, {"_id": "sub1"}

    monkeypatch.setattr("pylinac_imageqa.docuforms._request", fake_request)
    monkeypatch.setattr(
        "pylinac_imageqa.docuforms.upload_file",
        lambda root, path, name, timeout=120: {"url": "https://files/" + name, "originalName": name},
    )
    submit_case(_case(folder=folder), {"DocuFormsUrl": "https://roweb3.uhmc.sbuh.stonybrook.edu:9001"})
    submitted = next(payload for method, url, payload in calls if str(url).endswith("/submit"))
    assert submitted["values"]["image_analyzed"].startswith("data:image/png;base64,")
    assert submitted["values"]["image_analyzed_img"] == submitted["values"]["image_analyzed"]
    assert submitted["values"]["median_contrast"] == 0.05
    assert submitted["metadata"]["image_analyzed"]["fileType"] == "image"
    assert submitted["metadata"]["image_analyzed"]["fileData"].startswith("data:image/png;base64,")
    updated = next(payload for method, url, payload in calls if method == "POST" and str(url).endswith("/api/forms"))
    assert 'data-file-type="image"' in updated["html"]
    assert 'id="image_analyzed_img"' in updated["html"]
    assert "data-download-link" not in updated["html"].split("Images", 1)[-1]


def _jawcal_result(passed: bool = True) -> dict:
    status = "PASS" if passed else "FAIL"
    return {
        "analysis_type": "JawCalBBMVOpen",
        "registration_roi": "REG segmentation",
        "registration": {"angle_deg": 0.2513, "shift_x_mm": -0.0451, "shift_y_mm": -0.0512},
        "spd_mm": 1000.0,
        "sid_mm": 1500.0,
        "nominal_side_mm": 200.0,
        "nominal_diagonal_mm": 282.8427,
        "image_center_mm": {"x": 143.1366, "y": 143.1366},
        "centers_mm": {
            "TL": {"x": 42.6683, "y": 242.9531},
            "TR": {"x": 243.5686, "y": 243.3715},
            "BL": {"x": 43.2118, "y": 42.9096},
            "BR": {"x": 243.8497, "y": 43.6595},
            "CTR": {"x": 143.4270, "y": 143.3287},
        },
        "outer_distances_mm": {"TL-TR": 200.9008, "TR-BR": 199.7121, "BR-BL": 200.6393, "BL-TL": 202.5},
        "side_differences_mm": {"TL-TR": 0.9008, "TR-BR": -0.2879, "BR-BL": 0.6393, "BL-TL": 2.5},
        "diagonals_mm": {"TL-BR": 283.1817, "TR-BL": 283.4216},
        "diagonal_differences_mm": {"TL-BR": 0.3390, "TR-BL": 0.5789},
        "center_offset_x_mm": 0.2904,
        "center_offset_y_mm": 0.1920,
        "center_offset_mm": {"x": 0.2904, "y": 0.1920, "magnitude": 0.3481},
        "side_tolerance_mm": 2.0,
        "center_tolerance_mm": 2.0,
        "side_passed": {"TL-TR": "PASS", "TR-BR": "PASS", "BR-BL": "PASS", "BL-TL": "FAIL"},
        "center_offset_passed": "PASS",
        "passed": status,
        "device_id": "PFCC|TruebeamSH",
        "config": {"analysis_params": {"side_tolerance_mm": 2.0}},
    }


def test_jawcal_values_are_rounded_and_named_like_the_catphan_rows():
    values = submission_values(_case(phantom="JawCalBBMVOpen"), _jawcal_result(passed=False))
    assert values["overall_passed"] == "FAIL"
    assert values["bb_tl_x"] == 42.67
    assert values["bb_ctr_y"] == 143.33
    assert values["side_tl_tr"] == 200.9
    assert values["side_tl_tr_expected"] == 200.0
    assert values["side_tl_tr_difference"] == 0.9
    assert values["side_tl_tr_passed"] == "PASS"
    assert values["side_bl_tl_passed"] == "FAIL"
    assert values["side_tolerance"] == 2.0
    assert values["diagonal_tl_br"] == 283.18
    assert values["diagonal_tl_br_expected"] == 282.84
    assert "diagonal_tl_br_passed" not in values
    assert values["center_offset"] == 0.35
    assert values["center_offset_tolerance"] == 2.0
    assert values["center_offset_passed"] == "PASS"
    assert values["registration_angle_deg"] == 0.251
    assert "device_id" not in values
    assert not any(key.startswith("config") for key in values)
    assert "pylinac_version" not in values
    assert overall_result(values) == "FAIL"


def test_jawcal_form_uses_sections_with_one_input_per_field():
    import re
    from collections import Counter

    result = _jawcal_result()
    values = submission_values(_case(phantom="JawCalBBMVOpen"), result)
    html = form_html("ImageQA", values, result)
    for heading in (
        "Case Information",
        "Summary",
        "Setup and Registration",
        "BB Centers (mm)",
        "Outer BB Square Sides (mm)",
        "Diagonals (mm)",
        "Center BB Offset (mm)",
    ):
        assert heading in html
    assert "input-group" in html
    assert "colorImageQaPassFail" in html
    assert "Pylinac version" not in html
    ids = re.findall(r'<input[^>]*\bid="([^"]+)"', html)
    assert [key for key, count in Counter(ids).items() if count > 1] == []
    assert sorted(ids) == sorted(values)


def test_jawcal_form_title_describes_the_test():
    case = _case(phantom="JawCalBBMVOpen")
    assert form_title(case) == "ImageQA PFCC TrueBeamSH MV Image Geometry Check (JawCalBBMVOpen)"
    assert form_title(_case(phantom="LeedsTOR")) == "ImageQA PFCC TrueBeamSH LeedsTOR"


def test_jawcal_10x10_form_title_values_and_layout():
    import re
    from collections import Counter

    result = {
        "analysis_type": "JawCalBBMV10x10",
        "registration_roi": "REG segmentation",
        "registration": {"angle_deg": -0.3512, "shift_x_mm": -0.081, "shift_y_mm": 0.094},
        "spd_mm": 1000.0,
        "sid_mm": 1500.0,
        "edge_level": 0.5,
        "field_size_nominal_mm": 100.0,
        "jaw_nominal_mm": 50.0,
        "centers_mm": {"CTR": {"x": 143.5412, "y": 142.9634}},
        "jaw_distances_mm": {"X1": 49.9531, "X2": 49.5612, "Y1": 49.1413, "Y2": 52.3},
        "jaw_differences_mm": {"X1": -0.0469, "X2": -0.4388, "Y1": -0.8587, "Y2": 2.3},
        "jaw_passed": {"X1": "PASS", "X2": "PASS", "Y1": "PASS", "Y2": "FAIL"},
        "jaw_tolerance_mm": 2.0,
        "field_size_mm": {"x": 99.5143, "y": 101.4413},
        "field_center_from_ctr_mm": {"x": -0.1941, "y": 1.5791},
        "image_center_mm": {"x": 143.1366, "y": 143.1366},
        "center_offset_mm": {"x": 0.4046, "y": -0.1732, "magnitude": 0.4401},
        "center_tolerance_mm": 2.0,
        "center_offset_passed": "PASS",
        "passed": "FAIL",
        "config": {"analysis_params": {}},
    }
    case = _case(phantom="JawCalBBMV10x10")
    assert form_title(case) == "ImageQA PFCC TrueBeamSH Light/Radiation Field Congruence (JawCalBBMV10x10)"
    values = submission_values(case, result)
    assert values["jaw_x1"] == 49.95
    assert values["jaw_x1_expected"] == 50.0
    assert values["jaw_y2_passed"] == "FAIL"
    assert values["field_size_y_difference"] == 1.44
    assert values["edge_level_percent"] == 50.0
    assert values["center_offset"] == 0.44
    assert "pylinac_version" not in values
    assert overall_result(values) == "FAIL"
    html = form_html(form_title(case), values, result)
    for heading in ("Summary", "Radiation Field Edges from CTR (mm)", "Radiation Field Size (mm)", "Center BB Offset (mm)"):
        assert heading in html
    ids = re.findall(r'<input[^>]*\bid="([^"]+)"', html)
    assert [key for key, count in Counter(ids).items() if count > 1] == []
    assert "Y2 (Gantry)" in html
    assert "Pylinac version" not in html
    assert sorted(ids) == sorted(values)
