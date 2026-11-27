from pathlib import Path

from pylinac_imageqa.watch_service import (
    FROZEN_APP_PARAMETERS,
    SOURCE_APP_PARAMETERS,
    WatchServicePlan,
    app_environment_extra,
    default_app_parameters,
    find_packaged_exe,
    format_nssm_commands,
    nssm_commands,
)


def test_nssm_commands_hide_password_and_replace():
    plan = WatchServicePlan(
        service_name="PylinacImageQA",
        nssm_exe=r"C:\nssm\nssm.exe",
        program_exe=r"C:\py\python.exe",
        app_parameters=SOURCE_APP_PARAMETERS,
        app_directory=r"D:\MachineQA\projects\pylinac-apps\Pylinac-ImageQA",
        settings_file=r"D:\MachineQA\projects\pylinac-apps\Pylinac-ImageQA\settings.json",
        users_folder=r"D:\MachineQA\projects\pylinac-apps\Pylinac-ImageQA\_users",
        account=r"CLINIC\physicssvc",
        password="secret",
        start_after=True,
        replace_existing=True,
    )
    commands = nssm_commands(plan)
    assert commands[0][1] == "stop"
    assert commands[1][1:] == ["remove", "PylinacImageQA", "confirm"]
    assert commands[2] == [r"C:\nssm\nssm.exe", "install", "PylinacImageQA", r"C:\py\python.exe"]
    assert any(
        len(args) > 4 and args[3] == "AppParameters" and args[4] == SOURCE_APP_PARAMETERS
        for args in commands
    )
    object_name = [args for args in commands if args[3:4] == ["ObjectName"]][0]
    assert object_name[-2:] == [r"CLINIC\physicssvc", "secret"]
    text = format_nssm_commands(plan)
    assert "secret" not in text
    assert "<password>" in text
    assert commands[-1] == [r"C:\nssm\nssm.exe", "start", "PylinacImageQA"]


def test_nssm_commands_local_system_skips_account():
    plan = WatchServicePlan(
        nssm_exe="nssm",
        program_exe="python.exe",
        app_directory="D:\\app",
        settings_file="D:\\app\\settings.json",
        users_folder="D:\\app\\_users",
        account="",
        replace_existing=False,
        start_after=False,
    )
    commands = nssm_commands(plan)
    assert commands[0][1] == "install"
    assert not any("ObjectName" in args for args in commands)
    assert commands[-1][1] != "start"
    assert any(
        len(args) > 4 and args[3] == "AppParameters" and args[4] == SOURCE_APP_PARAMETERS
        for args in commands
    )


def test_nssm_commands_packaged_exe_uses_service_mode():
    plan = WatchServicePlan(
        nssm_exe=r"C:\nssm\nssm.exe",
        program_exe=r"C:\Apps\PylinacImageQA.exe",
        app_parameters="",
        app_directory=r"C:\Apps",
        settings_file=r"C:\Apps\settings.json",
        users_folder=r"C:\Apps\_users",
        replace_existing=False,
        start_after=False,
    )
    commands = nssm_commands(plan)
    assert commands[0] == [
        r"C:\nssm\nssm.exe",
        "install",
        "PylinacImageQA",
        r"C:\Apps\PylinacImageQA.exe",
    ]
    assert any(
        len(args) > 4 and args[3] == "AppParameters" and args[4] == FROZEN_APP_PARAMETERS
        for args in commands
    )
    extra = app_environment_extra(plan)
    assert "PYLINAC_IMAGEQA_SETTINGS=C:\\Apps\\settings.json" in extra
    assert "PYLINAC_IMAGEQA_USERS_DIR=C:\\Apps\\_users" in extra


def test_default_app_parameters_from_program_name():
    assert default_app_parameters(r"C:\py\python.exe") == SOURCE_APP_PARAMETERS
    assert default_app_parameters(r"C:\Apps\PylinacImageQA.exe") == FROZEN_APP_PARAMETERS
    assert default_app_parameters(r"C:\Apps\Pylinac-ImageQA-0.1.0-windows-x64.exe") == FROZEN_APP_PARAMETERS


def test_find_packaged_exe(tmp_path):
    assert find_packaged_exe(tmp_path) == ""
    packaged = tmp_path / "PylinacImageQA.exe"
    packaged.write_bytes(b"")
    assert Path(find_packaged_exe(tmp_path)) == packaged
