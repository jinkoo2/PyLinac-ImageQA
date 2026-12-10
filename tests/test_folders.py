from pathlib import Path

from pylinac_imageqa.folders import (
    archive_import_files,
    delete_folders,
    delete_import_files,
    find_empty_folders,
    remove_empty_folders,
)


def test_remove_empty_folders_keeps_the_selected_folder_and_files(tmp_path: Path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "nested" / "empty").mkdir(parents=True)
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "file.txt").write_text("x", encoding="utf-8")
    (keep / "empty_child").mkdir()

    removed, errors = remove_empty_folders(tmp_path)

    assert errors == []
    assert removed == 4
    assert not (tmp_path / "empty").exists()
    assert not (tmp_path / "nested").exists()
    assert (keep / "file.txt").is_file()
    assert not (keep / "empty_child").exists()
    assert tmp_path.is_dir()


def test_find_empty_folders_lists_them_without_deleting(tmp_path: Path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "nested" / "empty").mkdir(parents=True)
    (tmp_path / "keep").mkdir()
    (tmp_path / "keep" / "file.txt").write_text("x", encoding="utf-8")

    found, errors = find_empty_folders(tmp_path)

    assert errors == []
    names = {Path(path).relative_to(tmp_path).as_posix() for path in found}
    assert names == {"empty", "nested", "nested/empty"}
    assert (tmp_path / "empty").is_dir()
    assert (tmp_path / "nested" / "empty").is_dir()


def test_delete_import_files_removes_images_inside_the_folder(tmp_path: Path):
    root = tmp_path / "import"
    image = root / "case" / "a.dcm"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"a")
    other = root / "case" / "b.dcm"
    other.write_bytes(b"b")
    outside = tmp_path / "other.dcm"
    outside.write_bytes(b"no")
    missing = root / "case" / "gone.dcm"

    removed, errors = delete_import_files(root, [str(image), str(image), str(outside), str(missing)])

    assert not image.exists()
    assert other.is_file()
    assert outside.is_file()
    assert str(image) in removed
    assert str(missing) in removed
    assert any("outside" in item for item in errors)


def test_archive_import_files_moves_a_case_image_under_archived(tmp_path: Path):
    root = tmp_path / "import"
    image = root / "26-12-02_16-40-26" / "RI.1.dcm"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"image")
    kept = root / "26-12-02_16-40-26" / "other.dcm"
    kept.write_bytes(b"stay")
    outside = tmp_path / "loose.dcm"
    outside.write_bytes(b"no")

    moved, errors = archive_import_files(root, [str(image), str(outside)])

    dest = root / "_archived" / "26-12-02_16-40-26" / "RI.1.dcm"
    assert dest.read_bytes() == b"image"
    assert not image.exists()
    assert kept.is_file()
    assert outside.is_file()
    assert str(image) in moved
    assert any("outside" in item for item in errors)
    again, blocked = archive_import_files(root, [str(dest)])
    assert again == []
    assert blocked
    assert dest.is_file()


def test_archive_import_files_removes_an_empty_case_folder(tmp_path: Path):
    root = tmp_path / "import"
    image = root / "26-12-02_16-40-26" / "a.dcm"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"a")

    moved, errors = archive_import_files(root, [str(image)])

    assert errors == []
    assert moved == [str(image)]
    assert not image.parent.exists()
    assert (root / "_archived" / "26-12-02_16-40-26" / "a.dcm").is_file()


def test_delete_folders_skips_a_folder_that_is_not_empty(tmp_path: Path):
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "file.txt").write_text("x", encoding="utf-8")

    removed, errors = delete_folders([str(keep)])

    assert removed == 0
    assert keep.is_dir()
    assert errors


def test_remove_empty_folders_leaves_an_empty_selected_folder(tmp_path: Path):
    only = tmp_path / "only"
    (only / "a").mkdir(parents=True)
    seen: list[int] = []

    removed, errors = remove_empty_folders(only, progress=seen.append)

    assert errors == []
    assert removed == 1
    assert only.is_dir()
    assert list(only.iterdir()) == []
    assert seen[-1] == 1
