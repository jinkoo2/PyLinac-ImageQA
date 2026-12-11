import os
import sys

from pylinac_imageqa.cli import connect_parent_console, main, prepare_argv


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


def test_windowed_help_uses_the_parent_console(monkeypatch):
    calls = []

    class Kernel:
        def AttachConsole(self, pid):
            calls.append(("attach", pid))
            return 1

        def AllocConsole(self):
            calls.append(("alloc",))
            return 1

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr("ctypes.WinDLL", lambda *_args, **_kwargs: Kernel())
    monkeypatch.setattr("pylinac_imageqa.cli._bind_console_streams", lambda: calls.append(("bind",)))

    assert connect_parent_console(["--help"]) is True
    assert calls == [("attach", 0xFFFFFFFF), ("bind",)]


def test_windowed_help_opens_a_console_when_launched_alone(monkeypatch):
    calls = []

    class Kernel:
        def AttachConsole(self, pid):
            calls.append(("attach", pid))
            return 0

        def AllocConsole(self):
            calls.append(("alloc",))
            return 1

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr("ctypes.WinDLL", lambda *_args, **_kwargs: Kernel())
    monkeypatch.setattr("pylinac_imageqa.cli._bind_console_streams", lambda: calls.append(("bind",)))

    assert connect_parent_console(["--help"]) is True
    assert calls == [("attach", 0xFFFFFFFF), ("alloc",), ("bind",)]
    calls.clear()
    assert connect_parent_console([]) is False
    assert calls == [("attach", 0xFFFFFFFF)]


def test_help_text_is_written_for_a_windowed_exe(monkeypatch):
    import io

    text = io.StringIO()

    class Kernel:
        def AttachConsole(self, pid):
            return 1

        def AllocConsole(self):
            return 0

    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr("ctypes.WinDLL", lambda *_args, **_kwargs: Kernel())

    def bind():
        sys.stdout = text
        sys.stderr = text

    monkeypatch.setattr("pylinac_imageqa.cli._bind_console_streams", bind)
    try:
        main(["--help"])
    except SystemExit as exc:
        assert exc.code == 0
    else:
        raise AssertionError("help should exit")
    assert "--settings" in text.getvalue()
    assert "usage:" in text.getvalue()
