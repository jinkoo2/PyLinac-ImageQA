"""Format one DICOM file as a dcmdump-style tag list."""

from __future__ import annotations

from pathlib import Path

import pydicom
from pydicom.datadict import keyword_for_tag
from pydicom.multival import MultiValue
from pydicom.tag import BaseTag, Tag
from pydicom.uid import UID

_TEXT_VR = {"AE", "AS", "CS", "DA", "DS", "DT", "IS", "LO", "LT", "PN", "SH", "ST", "TM", "UC", "UR", "UT"}
_PIXEL_DATA = Tag(0x7FE0, 0x0010)
_ITEM = Tag(0xFFFE, 0xE000)


def filter_dump_lines(lines: list[str], query: str) -> list[str]:
    """Return dump lines that contain ``query``. The match ignores case."""
    needle = query.strip().casefold()
    if not needle:
        return list(lines)
    return [line for line in lines if needle in line.casefold()]


def first_dicom_file(files: list[str]) -> Path | None:
    """Return the first existing file. A 3D series is already ordered by instance."""
    for item in files:
        path = Path(item)
        if path.is_file():
            return path
    return None


def format_dicom_dump(path: str | Path) -> str:
    """Return the header tags of one DICOM file. Pixel data is not printed."""
    dataset = pydicom.dcmread(str(path), stop_before_pixels=True)
    lines = ["# Dicom-File-Format", ""]
    file_meta = getattr(dataset, "file_meta", None)
    if file_meta:
        lines.append("# Dicom-Meta-Information-Header")
        syntax = str(getattr(file_meta, "TransferSyntaxUID", "") or "")
        if syntax:
            lines.append(f"# Used TransferSyntax: {UID(syntax).name}")
        lines.extend(_format_dataset(file_meta, 0))
        lines.append("")
    lines.append("# Dicom-Data-Set")
    syntax = str(getattr(dataset, "file_meta", None) and dataset.file_meta.TransferSyntaxUID or "")
    if syntax:
        lines.append(f"# Used TransferSyntax: {UID(syntax).name}")
    lines.extend(_format_dataset(dataset, 0))
    lines.append("# Pixel Data was not printed.")
    return "\n".join(lines) + "\n"


def _format_dataset(dataset, indent: int) -> list[str]:
    lines: list[str] = []
    for element in dataset:
        if element.VR == "SQ":
            lines.extend(_format_sequence(element, indent))
            continue
        lines.append(_format_element(element, indent))
    return lines


def _format_sequence(element, indent: int) -> list[str]:
    items = list(element.value or [])
    name = _keyword(element.tag)
    lines = [
        _line(element.tag, "SQ", f"(Sequence with {len(items)} item(s))", 1, name, indent)
    ]
    for item in items:
        lines.append(_line(_ITEM, "na", "(Item)", 1, "Item", indent + 2))
        lines.extend(_format_dataset(item, indent + 4))
    return lines


def _format_element(element, indent: int) -> str:
    if element.tag == _PIXEL_DATA:
        length = getattr(element, "length", 0) or 0
        return _line(element.tag, element.VR or "OW", f"(PixelData, {length} bytes)", 1, "PixelData", indent)
    value = element.value
    vm = _vm(value)
    shown = "(no value available)" if vm == 0 else _format_value(value, element.VR or "")
    return _line(element.tag, element.VR or "UN", shown, vm, _keyword(element.tag), indent)


def _line(tag, vr: str, value: str, vm: int, name: str, indent: int) -> str:
    prefix = " " * indent
    left = f"{prefix}({int(tag.group):04x},{int(tag.element):04x}) {vr:<2} {value}"
    if len(left) < 64:
        left = left.ljust(64)
    comment = f"# {vm}, {name}" if name else f"# {vm}"
    return f"{left} {comment}"


def _keyword(tag) -> str:
    name = keyword_for_tag(tag)
    if name:
        return name
    if int(tag.group) % 2 == 1:
        return "Private"
    return ""


def _vm(value) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, (bytes, bytearray)):
        return 1
    if isinstance(value, MultiValue):
        return len(value)
    return 1


def _format_value(value, vr: str) -> str:
    values = list(value) if isinstance(value, MultiValue) else [value]
    if vr == "UI":
        return "\\".join(_format_uid(item) for item in values)
    if vr in _TEXT_VR or all(isinstance(item, str) for item in values):
        parts = [_clip(str(item)) for item in values]
        return "[" + "\\".join(parts) + "]"
    if all(isinstance(item, (bytes, bytearray)) for item in values):
        return _format_bytes(values[0])
    if all(isinstance(item, BaseTag) for item in values):
        return "\\".join(f"({int(item.group):04x},{int(item.element):04x})" for item in values)
    return "\\".join(_clip(str(item)) for item in values)


def _format_uid(value) -> str:
    uid = UID(str(value))
    if uid.name and uid.name != str(uid):
        return f"={uid.name}"
    return f"[{uid}]"


def _format_bytes(value: bytes | bytearray) -> str:
    shown = "\\".join(f"{byte:02x}" for byte in value[:24])
    if len(value) > 24:
        shown += "..."
    return shown


def _clip(text: str) -> str:
    text = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    if len(text) > 80:
        return text[:77] + "..."
    return text
