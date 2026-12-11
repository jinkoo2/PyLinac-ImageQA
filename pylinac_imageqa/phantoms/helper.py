import inspect
import io
import json
import os
import shutil
from datetime import datetime
from pathlib import Path

from pylinac import __version__ as PYLINAC_VERSION
from pylinac.core import pdf
from reportlab.lib.units import cm
from reportlab.pdfbase.pdfmetrics import stringWidth

from ..utils.helper import obj_serializer
from ..utils import object as object

RESULTS_FONT_SIZE = 9
TEXT_WIDTH_CM = 18.0
METADATA_TOP_CM = 25.5
METADATA_FONT_SIZE = 10


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def resolve_logo(logo) -> str | None:
    """Return a logo file that exists.

    A full path is used when that file exists. A bare name is looked up beside
    the program, then in this project.
    """
    text = str(logo or "").strip()
    if not text:
        return None
    path = Path(text)
    if path.is_file():
        return str(path)
    from ..settings import app_directory, project_root

    seen: set[Path] = set()
    for root in (app_directory(), project_root(), _project_root()):
        folder = root.resolve()
        if folder in seen:
            continue
        seen.add(folder)
        candidate = folder / text
        if candidate.is_file():
            return str(candidate)
    return None


def _leading_cm(font_size: int) -> float:
    return (font_size * 1.2) / cm


def wrap_pdf_line(line: str, font_size: int = RESULTS_FONT_SIZE, width_cm: float = TEXT_WIDTH_CM) -> list[str]:
    """Split one results line so it stays inside the page width."""
    text = str(line)
    limit = width_cm * cm
    if stringWidth(text, "Helvetica", font_size) <= limit:
        return [text]
    rows: list[str] = []
    current = ""
    for character in text:
        trial = current + character
        if current and stringWidth(trial, "Helvetica", font_size) > limit:
            rows.append(current)
            current = character
        else:
            current = trial
    if current:
        rows.append(current)
    return rows


def planar_result_lines(phantom, font_size: int = RESULTS_FONT_SIZE, width_cm: float = TEXT_WIDTH_CM) -> list[str]:
    """Result lines with the full file path, wrapped to the page."""
    lines = [str(line) for line in phantom.results(as_list=True)]
    path = str(getattr(getattr(phantom, "image", None), "path", "") or "")
    if path:
        lines = [f"File: {path}" if line.startswith("File:") else line for line in lines]
    wrapped: list[str] = []
    for line in lines:
        wrapped.extend(wrap_pdf_line(line, font_size=font_size, width_cm=width_cm))
    return wrapped


def results_origin_cm(metadata: dict | None, font_size: int = RESULTS_FONT_SIZE) -> float:
    """Place the results below the performed-by metadata block."""
    meta_lines = 1 + len(metadata or {})
    metadata_bottom = METADATA_TOP_CM - meta_lines * _leading_cm(METADATA_FONT_SIZE)
    return metadata_bottom - _leading_cm(METADATA_FONT_SIZE) + _leading_cm(font_size)


def _save_main_image(phantom, data: io.BytesIO) -> None:
    """Save the analyzed image. QC phantoms take plot flags; FC-2 does not."""
    parameters = inspect.signature(phantom.save_analyzed_image).parameters
    if "image" in parameters:
        phantom.save_analyzed_image(data, image=True, low_contrast=False, high_contrast=False)
        return
    phantom.save_analyzed_image(data)


class ReportCanvas(pdf.PylinacCanvas):
    """Pylinac's report page. Custom analyses can leave the Pylinac version off the footer."""

    def __init__(self, *args, credit_pylinac: bool = True, **kwargs):
        self._credit_pylinac = credit_pylinac
        super().__init__(*args, **kwargs)

    def _generate_pylinac_template_theme(self) -> None:
        self.canvas.drawImage(
            self._logo,
            1 * cm,
            26.5 * cm,
            width=5 * cm,
            height=3 * cm,
            mask="auto",
            preserveAspectRatio=True,
        )
        self.canvas.line(1 * cm, 26.5 * cm, 20 * cm, 26.5 * cm)
        self.add_text(text=self._title, location=(7, 28), font_size=24)
        date = datetime.now().strftime("%B %d, %Y, %H:%M")
        if self._credit_pylinac:
            footer = f"Generated with Pylinac v{PYLINAC_VERSION} on {date}"
        else:
            footer = f"Generated on {date}"
        self.add_text(footer, location=(0.5, 0.5), font_size=8)


def publish_planar_pdf(phantom, output_dir, config, notes, metadata, log_message, *, credit_pylinac: bool = True) -> None:
    """Write a planar PDF with a smaller results font that stays on the page.

    ``credit_pylinac`` is false for analyses that do not use Pylinac, so the
    footer does not say the report was generated with Pylinac.
    """
    result_pdf = os.path.join(output_dir, "result.pdf")
    log_message(f"Saving result PDF: {result_pdf}")
    params = config.get("publish_pdf_params") or {}
    try:
        font_size = int(params.get("results_font_size") or RESULTS_FONT_SIZE)
    except (TypeError, ValueError):
        font_size = RESULTS_FONT_SIZE
    logo = resolve_logo(params.get("logo"))
    canvas = ReportCanvas(
        result_pdf,
        page_title=f"{phantom.common_name} Phantom Analysis",
        metadata=metadata,
        logo=logo,
        credit_pylinac=credit_pylinac,
    )
    lines = planar_result_lines(phantom, font_size=font_size)
    origin = results_origin_cm(metadata, font_size)
    canvas.add_text(text=lines, location=(1.5, origin), font_size=font_size)

    leading = _leading_cm(font_size)
    last_baseline = origin - len(lines) * leading
    image_top = last_baseline - 0.4
    image_bottom = 1.2
    if notes:
        image_bottom = 3.2
        canvas.add_text(text="Notes:", location=(1, 2.6), font_size=10)
        canvas.add_text(text=notes, location=(1, 2.2), font_size=10)
    image_height = max(8.0, image_top - image_bottom)
    data = io.BytesIO()
    _save_main_image(phantom, data)
    canvas.add_image(data, location=(1, image_bottom), dimensions=(19, image_height))
    accepts_plot_flags = "image" in inspect.signature(phantom.save_analyzed_image).parameters
    if accepts_plot_flags and getattr(phantom, "high_contrast_rois", None):
        canvas.add_new_page()
        data = io.BytesIO()
        phantom.save_analyzed_image(data, image=False, low_contrast=False, high_contrast=True)
        canvas.add_image(data, location=(1, 7), dimensions=(19, 19))
    if accepts_plot_flags and getattr(phantom, "low_contrast_rois", None):
        canvas.add_new_page()
        data = io.BytesIO()
        phantom.save_analyzed_image(data, image=False, low_contrast=True, high_contrast=False)
        canvas.add_image(data, location=(1, 7), dimensions=(19, 19))
    canvas.finish()


def copy_logo(config, output_dir, log_message):
    # copy logo file
    logo_file = resolve_logo(config['publish_pdf_params']['logo'])

    if logo_file:
        log_filename = os.path.basename(logo_file)
        dst = os.path.join(output_dir, log_filename)
        log_message(f'Saving logo file: {dst}')
        shutil.copy(logo_file, dst)
    else:
        log_message('logo_file not found. using default logo image.')

def save_result_as_pdf(phantom, output_dir, config, notes, metadata, log_message ):
    # Save the results as PDF, TXT, and JSON
    result_pdf = os.path.join(output_dir, 'result.pdf')
    log_message(f'Saving result PDF: {result_pdf}')
    params = config['publish_pdf_params']

    open_file = params['open_file']
    logo = resolve_logo(params.get('logo'))
    if logo is None and params.get('logo'):
        log_message('logo_file not found. using default logo image.')

    phantom.publish_pdf(
        filename=result_pdf,
        notes=notes,
        open_file=open_file,
        metadata=metadata,
        logo=logo,
    )

def save_result_as_txt(phantom, output_dir, log_message):
    result_txt = os.path.join(output_dir, 'result.txt')
    log_message(f'Saving result TXT: {result_txt}')
    with open(result_txt, 'w') as file:
        file.write(phantom.results())

def save_result_as_json(phantom, output_dir, device_id, notes, config, metadata, log_message ):
    result = phantom.results_data()
    result_json = os.path.join(output_dir, 'result.json')

    result_dict = json.loads(json.dumps(vars(result), default=obj_serializer))
    result_dict['device_id'] = device_id
    result_dict['performed_by'] = metadata['Performed By']
    result_dict['performed_on'] = metadata['Performed Date']
    result_dict['notes'] =notes 
    result_dict['config'] = config

    log_message(f'Saving result JSON: {result_json}')
    with open(result_json, 'w') as json_file:
        json.dump(result_dict, json_file, indent=4)

def write_line(file, line):
    with open(file, 'w') as file:
        file.write(f'{line}\n')

def append_line(file, line):
    with open(file, 'a') as file:
        file.write(f'{line}\n')


def append_result_to_phantom_csv(phantom, output_dir, device_id, notes, metadata, log_message ):

    # result
    result_json = os.path.join(output_dir, 'result.json')

    if not os.path.exists(result_json):
        raise Exception("The result.json file does not exist. Run the analysis first.")

    # Read the result.json file
    with open(result_json, 'r') as json_file:
        result_data = json.load(json_file)

    log_message('collecting perperties from the result file...')
    kvps = object.traverse_and_collect_numbers_strings(result_data)
    
    # header
    keys = [item['key'] for item in kvps]
    header = ','.join(keys)

    # line
    values = [str(item['value']).replace(',', '[comma]').replace('\n', '[newline]') for item in kvps]
    line = ','.join(values)

    # csv_file
    parent_dir = os.path.dirname(output_dir)
    csv_file = os.path.join(parent_dir, 'results.csv')

    log_message(f'csv_file={csv_file}')

    if not os.path.exists(csv_file):
        log_message('csv file not found. creating and adding the header...')
        write_line(csv_file, header)
    
    log_message('appending a result line to csv file')
    append_line(file=csv_file, line=line)
