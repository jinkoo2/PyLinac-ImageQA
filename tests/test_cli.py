from pylinac_imageqa.cli import prepare_argv


def test_mode_selects_gui_or_service():
    assert prepare_argv([]) == ["gui"]
    assert prepare_argv(["--mode", "service"]) == ["watch"]
    assert prepare_argv(["--mode=gui"]) == ["gui"]
    assert prepare_argv(["service"]) == ["watch"]
    assert prepare_argv(["--mode", "service", "gui"]) == ["watch"]
