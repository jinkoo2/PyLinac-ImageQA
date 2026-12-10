from pylinac_imageqa.cli import prepare_argv


def test_mode_selects_gui_or_service():
    assert prepare_argv([]) == ["gui"]
    assert prepare_argv(["--mode", "service"]) == ["watch"]
    assert prepare_argv(["--mode=gui"]) == ["gui"]
    assert prepare_argv(["service"]) == ["watch"]
    assert prepare_argv(["--mode", "service", "gui"]) == ["watch"]
    assert prepare_argv(["--settings", r"D:\qa\settings.json"]) == [
        "--settings",
        r"D:\qa\settings.json",
        "gui",
    ]
    assert prepare_argv(["watch", "--settings", r"D:\qa\settings.json"]) == [
        "--settings",
        r"D:\qa\settings.json",
        "watch",
    ]
    assert prepare_argv([r"--settings=D:\qa\settings.json", "--mode", "service"]) == [
        "--settings",
        r"D:\qa\settings.json",
        "watch",
    ]
