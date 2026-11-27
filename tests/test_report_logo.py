from pathlib import Path

from pylinac_imageqa.phantoms.helper import resolve_logo


def test_relative_logo_is_found_in_the_project():
    found = resolve_logo("logo.jpg")
    assert found is not None
    assert Path(found).is_file()
    assert Path(found).name == "logo.jpg"


def test_missing_logo_is_left_blank():
    assert resolve_logo("missing-logo.jpg") is None
    assert resolve_logo("") is None
