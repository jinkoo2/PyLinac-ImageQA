"""Jaw-calibration BB phantom on a kV image: image geometry check.

Same algorithm as JawCalBBMVOpen (see that module and ALGORITHMS.md):

1. Rigid registration to the baseline case over its REG segmentation.
2. Per-BB translation-only adjustment over each corner BB's own segmentation
   (TL, TR, BL, BR). CTR keeps its rigid position.
3. The four sides of the outer BB square are compared with 100 mm, and the
   CTR offset from the image center is reported, each with a 2 mm tolerance.
"""

from __future__ import annotations

from pathlib import Path

from . import jawcalbbmvopen as _base
from .jawcalbbmvopen import (  # noqa: F401  (re-exported for the case page and tests)
    BB_NAMES,
    display_image,
    labeler_annotations,
    open_result_in_labeler,
    pass_fail_rows,
    reference_workspace_path,
    result_labeler_workspace,
    result_lines,
)

ANALYSIS_TYPE = "JawCalBBkV"
PHANTOM_ID = "JawCalBBkV"
DEFAULT_SIDE_MM = 100.0
REFINE_NAMES = ("TL", "TR", "BL", "BR")


def default_config() -> dict:
    return _base.default_config(DEFAULT_SIDE_MM)


def reference_config_path(device_id: str | None = None) -> Path:
    return _base.reference_config_path(device_id, PHANTOM_ID)


def reference_case(config_path: Path | None = None):
    return _base.reference_case(config_path or reference_config_path())


def analyze_image(image, spacing, params: dict | None = None, origin=(0.0, 0.0), config_path: Path | None = None) -> dict:
    return _base.analyze_image(
        image,
        spacing,
        params,
        origin=origin,
        config_path=config_path or reference_config_path(),
        analysis_type=ANALYSIS_TYPE,
        default_side_mm=DEFAULT_SIDE_MM,
        refine_names=REFINE_NAMES,
    )


def run_analysis(device_id, input_file, output_dir, config, notes, metadata, log_message):
    return _base.run_jawcal_analysis(
        device_id,
        input_file,
        output_dir,
        config,
        notes,
        metadata,
        log_message,
        analysis_type=ANALYSIS_TYPE,
        default_side_mm=DEFAULT_SIDE_MM,
        refine_names=REFINE_NAMES,
    )
