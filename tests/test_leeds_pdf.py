from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.lib.units import cm

from pylinac_imageqa.phantoms.helper import (
    RESULTS_FONT_SIZE,
    TEXT_WIDTH_CM,
    planar_result_lines,
    results_origin_cm,
    wrap_pdf_line,
)


class _Image:
    path = r"W:\RadOnc\Planning\Physics QA\ImageQA\pfcc_truebeamsh_leedstor\20261112_123429\input.dcm"


class _Phantom:
    image = _Image()

    def results(self, as_list=False):
        lines = [
            "Leeds results:",
            r"File: W:\RadOnc\Planning\Physics QA\ImageQA\pf...eamsh_leedstor\20261112_123429\input.dcm",
            "Median Contrast: 0.05",
        ]
        if as_list:
            return lines
        return "\n".join(lines)


def test_long_file_path_wraps_inside_the_page():
    path = "File: " + _Image.path
    rows = wrap_pdf_line(path, font_size=RESULTS_FONT_SIZE, width_cm=TEXT_WIDTH_CM)
    assert rows
    limit = TEXT_WIDTH_CM * cm
    for row in rows:
        assert stringWidth(row, "Helvetica", RESULTS_FONT_SIZE) <= limit + 0.1


def test_result_lines_use_the_full_path():
    lines = planar_result_lines(_Phantom())
    assert any(_Image.path in line for line in lines)
    assert not any("pf..." in line for line in lines)


def test_results_start_below_the_metadata():
    metadata = {"Performed By": "jkim20", "Performed Date": "2026-11-12"}
    origin = results_origin_cm(metadata, RESULTS_FONT_SIZE)
    leading = (RESULTS_FONT_SIZE * 1.2) / cm
    first_baseline = origin - leading
    metadata_leading = (10 * 1.2) / cm
    metadata_last = 25.5 - 3 * metadata_leading
    assert first_baseline < metadata_last - 0.3
