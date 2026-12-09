import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from pylinac_imageqa.import_dialog import newest_first


def _row(date, time, name):
    return {"date": date, "time": time, "description": name, "dim": 2, "files": [], "modality": "RTIMAGE"}


def test_newest_first_orders_by_date_then_time_and_puts_undated_last():
    rows = [
        _row("2026-12-01", "08:00:00", "a"),
        _row("", "", "undated"),
        _row("2026-12-09", "07:30:00", "b"),
        _row("2026-12-09", "16:05:10", "c"),
        _row("2025-01-31", "23:59:59", "d"),
    ]
    assert [r["description"] for r in newest_first(rows)] == ["c", "b", "a", "d", "undated"]


def test_dialog_keeps_newest_on_top_as_batches_arrive(tmp_path):
    from PyQt5.QtWidgets import QApplication

    from pylinac_imageqa.import_dialog import ImportDialog
    from pylinac_imageqa.settings import load_settings

    app = QApplication.instance() or QApplication([])
    settings = dict(load_settings(), OutputFolder=str(tmp_path))
    dialog = ImportDialog(settings)
    dialog._append_parsed([_row("2026-12-01", "08:00:00", "old"), _row("2026-12-05", "09:00:00", "mid")])
    assert dialog.table.item(0, 5).text() == "mid"
    dialog.table.clearSelection()
    dialog.table.selectRow(1)  # "old"
    dialog._append_parsed([_row("2026-12-09", "10:00:00", "new"), _row("2026-11-01", "10:00:00", "older")])
    shown = [dialog.table.item(row, 5).text() for row in range(dialog.table.rowCount())]
    assert shown == ["new", "mid", "old", "older"]
    assert [item["description"] for item in dialog._series] == shown
    assert [dialog._series[row]["description"] for row in dialog._selected_indexes()] == ["old"]
    dialog._fill_table([_row("2026-01-01", "00:00:00", "x"), _row("2026-06-01", "00:00:00", "y")])
    assert [dialog.table.item(row, 5).text() for row in range(2)] == ["y", "x"]
    dialog.close()
    app.processEvents()


def test_sort_series_by_text_number_and_empty_last():
    from pylinac_imageqa.import_dialog import sort_series

    rows = [
        dict(_row("2026-12-01", "08:00:00", "beta"), beam_number="10"),
        dict(_row("2026-12-02", "08:00:00", ""), beam_number="2"),
        dict(_row("2026-12-03", "08:00:00", "Alpha"), beam_number=""),
    ]
    names = lambda items: [r["description"] for r in items]
    assert names(sort_series(rows, 5, False)) == ["Alpha", "beta", ""]
    assert names(sort_series(rows, 5, True)) == ["beta", "Alpha", ""]
    numbers = lambda items: [r["beam_number"] for r in items]
    assert numbers(sort_series(rows, 9, False)) == ["2", "10", ""]  # numeric, not text
    assert numbers(sort_series(rows, 9, True)) == ["10", "2", ""]


def test_header_clicks_sort_and_reverse_and_keep_the_selection(tmp_path):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication

    from pylinac_imageqa.import_dialog import ImportDialog
    from pylinac_imageqa.settings import load_settings

    app = QApplication.instance() or QApplication([])
    dialog = ImportDialog(dict(load_settings(), OutputFolder=str(tmp_path)))
    dialog._append_parsed(
        [
            _row("2026-12-01", "08:00:00", "beta"),
            _row("2026-12-09", "08:00:00", "alpha"),
            _row("2026-12-05", "08:00:00", "gamma"),
        ]
    )
    shown = lambda: [dialog.table.item(row, 5).text() for row in range(dialog.table.rowCount())]
    assert shown() == ["alpha", "gamma", "beta"]  # newest first
    dialog.table.clearSelection()
    dialog.table.selectRow(2)  # beta
    header = dialog.table.horizontalHeader()
    header.sectionClicked.emit(5)  # Description: A to Z first
    assert shown() == ["alpha", "beta", "gamma"]
    assert header.sortIndicatorSection() == 5 and header.sortIndicatorOrder() == Qt.AscendingOrder
    header.sectionClicked.emit(5)  # again: Z to A
    assert shown() == ["gamma", "beta", "alpha"]
    assert [dialog._series[row]["description"] for row in dialog._selected_indexes()] == ["beta"]
    header.sectionClicked.emit(3)  # Date: newest first
    assert shown() == ["alpha", "gamma", "beta"]
    # New rows sort into the order the user chose.
    header.sectionClicked.emit(5)
    dialog._append_parsed([_row("2026-12-10", "08:00:00", "delta")])
    assert shown() == ["alpha", "beta", "delta", "gamma"]
    dialog.close()
    app.processEvents()
