import json
from pathlib import Path

from pylinac_imageqa.settings import LABELER_2D, labeler_executable, normalize, remember_labeler
from pylinac_imageqa.viewer_2d import launch_viewer, launch_workspace, prepare_project


def test_prepare_project_points_at_the_dicom(tmp_path: Path):
    image = tmp_path / "input.dcm"
    image.write_bytes(b"dicom")
    project = prepare_project([str(image)], tmp_path)
    payload = json.loads(project.read_text(encoding="utf-8"))
    assert payload["kind"] == "vtk_image_labeler_2d_project"
    assert payload["image"] == "../input.dcm"
    assert project.name == "vtk_image_labeler_2d.project.json"
    again = prepare_project([str(image)], tmp_path)
    assert again == project


def test_launch_viewer_passes_the_project(tmp_path: Path, monkeypatch):
    image = tmp_path / "input.dcm"
    image.write_bytes(b"dicom")
    exe = tmp_path / "ImageLabeler2D.exe"
    exe.write_bytes(b"")
    seen = {}

    def fake_popen(cmd):
        seen["cmd"] = cmd
        return "proc"

    monkeypatch.setattr("pylinac_imageqa.viewer_2d.subprocess.Popen", fake_popen)
    assert launch_viewer({"ImageLabeler2D": str(exe)}, [str(image)], tmp_path) == "proc"
    assert seen["cmd"][0] == str(exe)
    assert seen["cmd"][1] == "--project"
    assert seen["cmd"][2].endswith("vtk_image_labeler_2d.project.json")


def test_launch_workspace_opens_the_result_file(tmp_path: Path, monkeypatch):
    workspace = tmp_path / "result_image.json"
    workspace.write_text("{}\n", encoding="utf-8")
    exe = tmp_path / "ImageLabeler2D.exe"
    exe.write_bytes(b"")
    seen = {}

    def fake_popen(cmd):
        seen["cmd"] = cmd
        return "proc"

    monkeypatch.setattr("pylinac_imageqa.viewer_2d.subprocess.Popen", fake_popen)
    assert launch_workspace({"ImageLabeler2D": str(exe)}, workspace) == "proc"
    assert seen["cmd"][0] == str(exe)
    assert seen["cmd"][1] == "--project"
    assert seen["cmd"][2] == str(workspace)


def test_launch_viewer_uses_local_json_when_settings_omit_the_path(tmp_path: Path, monkeypatch):
    image = tmp_path / "input.dcm"
    image.write_bytes(b"dicom")
    exe = tmp_path / "ImageLabeler2D.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr("pylinac_imageqa.settings.local_settings_path", lambda: tmp_path / "local.json")
    remember_labeler(LABELER_2D, str(exe))
    seen = {}

    def fake_popen(cmd):
        seen["cmd"] = cmd
        return "proc"

    monkeypatch.setattr("pylinac_imageqa.viewer_2d.subprocess.Popen", fake_popen)
    assert launch_viewer({}, [str(image)], tmp_path) == "proc"
    assert seen["cmd"][0] == str(exe)


def test_settings_leave_the_labeler_path_out():
    assert "ImageLabeler2D" not in normalize({})
    assert "ImageLabeler2D" not in normalize({"ImageLabeler2D": r"C:\apps\ImageLabeler2D.exe"})


def test_local_json_stores_the_labeler_and_ignores_a_missing_file(tmp_path: Path, monkeypatch):
    local = tmp_path / "local.json"
    monkeypatch.setattr("pylinac_imageqa.settings.local_settings_path", lambda: local)
    monkeypatch.setattr("pylinac_imageqa.settings.app_directory", lambda: tmp_path)
    missing = tmp_path / "gone.exe"
    remember_labeler(LABELER_2D, str(missing))
    assert labeler_executable(LABELER_2D) == ""

    exe = tmp_path / "tools" / "ImageLabeler2D.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    assert labeler_executable(LABELER_2D) == str(exe)

    chosen = tmp_path / "ImageLabeler2D.exe"
    chosen.write_bytes(b"")
    remember_labeler(LABELER_2D, str(chosen))
    assert labeler_executable(LABELER_2D) == str(chosen)
    saved = json.loads(local.read_text(encoding="utf-8"))
    assert saved["ImageLabeler2D"] == str(chosen)
