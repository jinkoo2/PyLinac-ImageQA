"""Run a pylinac phantom analysis with the modules and configs in this project."""

from __future__ import annotations

import importlib
import json
import logging
import os
import shutil
import sys
from pathlib import Path

from .case_index import remember_case
from .cases import ImageCase, dicom_files_in_case, files_indicate_analyzed, prepare_inputs, write_case
from .dicom_scan import acquisition_date, replace_performed_year
from .settings import canonical_phantom_id, load_settings, output_dir, site_logo_file

logger = logging.getLogger(__name__)
ENV_CONFIG = "PYLINAC_IMAGEQA_CONFIG_DIR"
_SEEDED_CONFIGS: set[str] = set()


def bundled_configs_dir() -> Path:
    return Path(__file__).resolve().parent / "configs"


def _seed_bundled_configs(dest: Path) -> None:
    """Copy shipped config files that are not already in ``dest``. Existing files stay."""
    key = os.path.normcase(os.path.abspath(os.fspath(dest)))
    if key in _SEEDED_CONFIGS:
        return
    source = bundled_configs_dir()
    if source.is_dir():
        for item in source.rglob("*"):
            if not item.is_file():
                continue
            target = dest / item.relative_to(source)
            if target.exists():
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, target)
            except OSError:
                logger.warning("could not copy config %s", item.name, exc_info=True)
    _SEEDED_CONFIGS.add(key)


def configs_dir() -> Path:
    """Folder of config.{site}.{device}.{phantom}.json files.

    ConfigFolder in settings.json overrides the configs shipped with the app.
    When that is blank, PYLINAC_IMAGEQA_CONFIG_DIR is used. A packaged program
    then uses ``_configs`` beside the exe. A source checkout uses the configs
    shipped inside the app.
    """
    folder = str(load_settings().get("ConfigFolder") or "").strip()
    if folder:
        return Path(folder)
    override = str(os.environ.get(ENV_CONFIG) or "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        path = Path(sys.executable).resolve().parent / "_configs"
        path.mkdir(parents=True, exist_ok=True)
        _seed_bundled_configs(path)
        return path
    return bundled_configs_dir()


def phantom_config_file(site: str, device: str, phantom: str, folder: str | None = None) -> Path:
    phantom = canonical_phantom_id(phantom)
    name = f"config.{site.lower()}.{device.lower()}.{phantom.lower()}.json"
    if folder is None:
        base = configs_dir()
    else:
        text = str(folder).strip()
        base = Path(text) if text else bundled_configs_dir()
    return base / name


def phantom_config_path(case: ImageCase) -> Path:
    return phantom_config_file(case.site, case.device, case.phantom)


def load_analysis_params(path: Path) -> dict:
    """Return the analysis_params object from a phantom config file."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    params = data.get("analysis_params") if isinstance(data, dict) else None
    if not isinstance(params, dict):
        raise ValueError(f"No analysis parameters in {path.name}.")
    return params


def _pdf_params() -> dict:
    return {
        "filename": "result.pdf",
        "notes": "",
        "open_file": False,
        "metadata": {},
        "logo": "logo.jpg",
        "results_font_size": 9,
    }


def _planar_params(ssd="auto") -> dict:
    return {
        "low_contrast_threshold": 0.05,
        "high_contrast_threshold": 0.5,
        "invert": False,
        "ssd": ssd,
        "low_contrast_method": "Michelson",
        "visibility_threshold": 100,
        "x_adjustment": 0,
        "y_adjustment": 0,
        "angle_adjustment": 0,
        "roi_size_factor": 1,
        "scaling_factor": 1,
    }


def missing_default_message(name: str) -> str:
    label = str(name or "").strip() or "this phantom"
    return (
        f"No default values are known for {label}. "
        "A config file cannot be created for this phantom."
    )


# Minimums from 53 TrueBeamSH Las Vegas cases. One failed detection
# (contrast 0.047, 10 of 18 ROIs) was left out of the limits.
LAS_VEGAS_PASS_FAIL = {
    "median_contrast_min": 0.1,
    "median_cnr_min": 25,
    "low_contrast_rois_seen_min": 15,
    "integral_uniformity_min": 87,
}

# Minimums from 53 TrueBeamSH Leeds TOR cases. Every case saw all 18 ROIs.
LEEDS_PASS_FAIL = {
    "median_contrast_min": 0.04,
    "median_cnr_min": 11,
    "low_contrast_rois_seen_min": 18,
    "integral_uniformity_min": 98,
    "relative_mtf_50_min": 1.05,
}

_SUMMARY_CHECKS = (
    ("median_contrast", "median_contrast", "Median contrast", "median_contrast_min", 3),
    ("median_cnr", "median_cnr", "Median CNR", "median_cnr_min", 2),
    ("rois_seen", "num_contrast_rois_seen", "Low-contrast ROIs seen", "low_contrast_rois_seen_min", 0),
    (
        "percent_integral_uniformity",
        "percent_integral_uniformity",
        "Integral uniformity (%)",
        "integral_uniformity_min",
        2,
    ),
)
_LAS_VEGAS_CHECKS = _SUMMARY_CHECKS
_LEEDS_CHECKS = _SUMMARY_CHECKS + (
    ("mtf_50_lp_mm", "mtf_50", "Relative MTF 50% (lp/mm)", "relative_mtf_50_min", 3),
)


def _finite(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _rounded(value: float, places: int):
    number = round(value, places)
    if places == 0 or number.is_integer():
        return int(number)
    return number


def _mtf_percent(result: dict, percent: str):
    raw = (result or {}).get("mtf_lp_mm")
    pairs: list[tuple[object, object]] = []
    if isinstance(raw, dict):
        pairs.extend(raw.items())
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                pairs.extend(item.items())
    for key, value in pairs:
        if str(key).strip() == percent:
            return _finite(value)
    return None


def _measured(result: dict, source: str):
    if source == "mtf_50":
        return _mtf_percent(result, "50")
    return _finite((result or {}).get(source))


def phantom_pass_fail(result: dict, config: dict | None) -> list[dict]:
    """Compare Las Vegas or Leeds TOR with its config minimums. Higher values pass.

    JawCalBBMVOpen rows come from the result itself (its tolerances are in
    analysis_params) and carry a ``limit`` text instead of a minimum.
    """
    kind = str((result or {}).get("analysis_type") or "").strip().lower()
    if kind in ("jawcalbbmvopen", "jawcalbbkv"):
        from .phantoms.jawcalbbmvopen import pass_fail_rows

        return pass_fail_rows(result)
    if kind == "jawcalbbmv10x10":
        from .phantoms.jawcalbbmv10x10 import pass_fail_rows

        return pass_fail_rows(result)
    if kind == "las vegas":
        checks = _LAS_VEGAS_CHECKS
    elif kind.startswith("leeds"):
        checks = _LEEDS_CHECKS
    else:
        return []
    limits = config.get("pass_fail") if isinstance(config, dict) else None
    if not isinstance(limits, dict):
        return []
    rows = []
    for field, source, label, key, places in checks:
        if key not in limits:
            continue
        minimum = _finite(limits.get(key))
        measured = _measured(result, source)
        if minimum is None or measured is None:
            continue
        shown = _rounded(measured, places)
        limit = _rounded(minimum, places)
        rows.append(
            {
                "field": field,
                "label": label,
                "value": shown,
                "minimum": limit,
                "passed": shown >= limit,
            }
        )
    return rows


def lasvegas_pass_fail(result: dict, config: dict | None) -> list[dict]:
    """Las Vegas pass/fail. Leeds results are included when their limits are present."""
    return phantom_pass_fail(result, config)


def load_phantom_config(case: ImageCase) -> dict:
    """The machine config for this case, or an empty object when the file is missing."""
    path = phantom_config_path(case)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def default_phantom_config(phantom: str) -> dict | None:
    """A new config file for this phantom, using pylinac's default analysis values."""
    key = str(phantom or "").strip().lower()
    if key == "catphan":
        return {
            "catphan_model": "604",
            "analysis_params": {
                "hu_tolerance": 40,
                "scaling_tolerance": 1,
                "thickness_tolerance": 0.2,
                "low_contrast_tolerance": 1,
                "cnr_threshold": 15,
                "zip_after": False,
                "contrast_method": "Michelson",
                "visibility_threshold": 0.15,
                "thickness_slice_straddle": "auto",
                "expected_hu_values": {
                    "Air": -1016,
                    "PMP": -196,
                    "50% Bone": 725,
                    "LDPE": -104,
                    "Poly": -47,
                    "Acrylic": 114.5,
                    "20% Bone": 237,
                    "Delrin": 365.5,
                    "Teflon": 1000.5,
                },
            },
            "publish_pdf_params": _pdf_params(),
        }
    if key == "lasvegas":
        return {
            "analysis_params": _planar_params(),
            "pass_fail": dict(LAS_VEGAS_PASS_FAIL),
            "publish_pdf_params": _pdf_params(),
        }
    if key == "leedstor":
        return {
            "analysis_params": _planar_params(),
            "pass_fail": dict(LEEDS_PASS_FAIL),
            "publish_pdf_params": _pdf_params(),
        }
    if key in {"qc3", "qckv"}:
        return {"analysis_params": _planar_params(), "publish_pdf_params": _pdf_params()}
    if key in {"fc2", "fc2mv"}:
        return {
            "analysis_params": {
                "invert": False,
                "fwxm": 50,
                "bb_edge_threshold_mm": 10.0,
            },
            "publish_pdf_params": _pdf_params(),
        }
    if key == "jawcalbbmvopen":
        from .phantoms.jawcalbbmvopen import default_config

        return default_config()
    if key == "jawcalbbkv":
        from .phantoms.jawcalbbkv import default_config as default_kv_config

        return default_kv_config()
    if key == "jawcalbbmv10x10":
        from .phantoms.jawcalbbmv10x10 import default_config as default_10x10_config

        return default_10x10_config()
    return None


def write_phantom_config(path: Path, document: dict) -> None:
    """Create a phantom config file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def save_analysis_params(path: Path, params: dict) -> None:
    """Replace analysis_params and leave the rest of the config file in place."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not a config object.")
    data["analysis_params"] = params
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def coerce_number(text: str, original):
    """Parse a settings field, keeping whole numbers as integers when the file used integers."""
    raw = str(text).strip()
    if not raw:
        raise ValueError("Enter a number.")
    try:
        number = float(raw)
    except ValueError as exc:
        raise ValueError(f"Enter a number, not {raw}.") from exc
    if (
        isinstance(original, int)
        and not isinstance(original, bool)
        and number.is_integer()
        and "." not in raw
        and "e" not in raw.lower()
    ):
        return int(number)
    return number


def apply_dicom_year(case: ImageCase) -> None:
    """Set the performed-date year from the DICOM acquisition date."""
    folder = case.folder
    files = dicom_files_in_case(folder) if folder is not None else []
    if not files:
        files = [str(path) for path in (case.files or []) if str(path).lower().endswith(".dcm")]
    if not files:
        return
    try:
        day = acquisition_date(Path(files[0]))
    except (OSError, ValueError):
        return
    if len(day) < 4:
        return
    case.performed_date = replace_performed_year(case.performed_date, day[:4])


def run_case(case: ImageCase, settings: dict, log) -> None:
    if case.folder is None:
        raise ValueError("Case folder is not set.")
    if not case.phantom:
        raise ValueError("Choose a phantom before running analysis.")
    apply_dicom_year(case)
    config_path = phantom_config_path(case)
    if not config_path.is_file():
        raise FileNotFoundError(f"Phantom config not found: {config_path}")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    pdf = config.setdefault("publish_pdf_params", {})
    pdf["open_file"] = False
    logo = site_logo_file(settings, case.site)
    if logo:
        pdf["logo"] = logo
    metadata = pdf.setdefault("metadata", {})
    metadata["Performed By"] = case.performed_by
    metadata["Performed Date"] = case.performed_date
    target = prepare_inputs(case, log)
    log_path = case.folder / "analysis.log"
    log_path.write_text("", encoding="utf-8")

    def log_message(message: str) -> None:
        text = str(message)
        log(text)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(text + "\n")

    module_name = canonical_phantom_id(case.phantom).lower()
    module = importlib.import_module(f"pylinac_imageqa.phantoms.{module_name}")
    device_id = f"{case.site}|{case.device}"
    notes = ""
    log_message(f"Running {case.phantom} for {case.device_name or case.device}")
    if case.dim == 3:
        module.run_analysis(
            device_id=device_id,
            input_dir=str(target),
            output_dir=str(case.folder),
            config=config,
            notes=notes,
            metadata=metadata,
            log_message=log_message,
        )
    else:
        module.run_analysis(
            device_id=device_id,
            input_file=str(target),
            output_dir=str(case.folder),
            config=config,
            notes=notes,
            metadata=metadata,
            log_message=log_message,
        )
    if not files_indicate_analyzed(case.folder):
        raise RuntimeError("Analysis finished without writing result.pdf, result.txt, or result.json.")
    case.status = "analyzed"
    write_case(case)
    try:
        remember_case(case, output_dir(settings))
    except OSError:
        pass
