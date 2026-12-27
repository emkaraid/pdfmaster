"""Ошибки выбора листов, ввода, панелей и извлечения форм из версии 2.1."""
# ruff: noqa: F811
import pymupdf as fitz
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QToolButton

from pdfmaster.core import saver
from pdfmaster.core.model import DocModel
from tests.test_ui import pump
from tests.test_ux import app, release_windows, window  # noqa: F401


def pages(tab):
    return [p["id"] for p in tab.model.pages]


def test_empty_grid_cannot_delete_or_rotate(app, window, fx):
    window.a_thumbs.trigger()
    tab = window.open_paths([fx["pages"]])
    original = pages(tab)
    tab.thumbs.select_pids(original[:2])
    tab.view.go_to_page(4)
    window.show_organizer(True)
    pump(app)
    tab.organizer.grid.clearSelection()
    btn = next(b for b in tab.organizer.findChildren(QToolButton) if b.text() == "Удалить")
    assert tab.target_pids_any() == tab.organizer._pids() == []
    assert not btn.isEnabled() and not window.a_delpages.isEnabled()
    btn.click()
    window.a_delpages.trigger()
    window.a_rot.trigger()
    assert pages(tab) == original and not tab.model.dirty
    tab.organizer.grid.select_pids([original[3]])
    assert btn.isEnabled() and window.a_delpages.isEnabled()
    window.a_delpages.trigger()
    assert pages(tab) == original[:3] + original[4:]


def test_hidden_selection_cannot_target_another_page(app, window, fx):
    window.set_workspace("studio")
    tab = window.open_paths([fx["pages"]])
    original = pages(tab)
    tab.thumbs.select_pids(original[:2])
    window.resize(900, 600)
    pump(app)
    tab.view.go_to_page(4)
    assert not tab.thumbs.isVisible()
    window.a_delpages.trigger()
    assert pages(tab) == original[:4] + original[5:]
    tab.undo()
    assert pages(tab) == original
    window.resize(1300, 660)
    pump(app)
    assert not tab.thumbs.selected_pids()


def test_search_target_matches_toolbar(app, window, fx):
    window.a_thumbs.trigger()
    window.resize(1280, 790)
    tab = window.open_paths([fx["pages"]])
    pump(app)
    window.a_fit_p.trigger()
    tab.open_search()
    pump(app)
    tab.thumbs.select_pids(pages(tab)[:2])
    tab.searchbar.edit.setText("Лист")
    tab.searchbar._enter()
    assert pump(app, until=lambda: len(tab._search["flat"]) == 6)
    for i in [1, 2, 3]:
        tab.search_step(1)
        pump(app, .08)
        assert tab._search["flat"][tab._search["i"]][0] == pages(tab)[i]
        assert window.page_spin.value() == i + 1
        assert tab.target_pids_any() == [pages(tab)[i]]
    window.a_rot.trigger()
    assert [p["rot"] for p in tab.model.pages] == [0, 0, 0, 90, 0, 0]


def test_manual_panels_survive_resize(app, window, fx):
    window.set_workspace("studio")
    window.resize(1280, 700)
    tab = window.open_paths([fx["pages"]])
    for a in (window.a_side, window.a_thumbs):
        if a.isChecked():
            a.trigger()
    for width in (1099, 900, 1320):
        window.resize(width, 630)
        pump(app, .06)
        assert tab.side.isHidden() and tab.thumbs.isHidden()
    window.set_mode("stamp")
    assert tab.side.isVisible()
    window.set_mode("select")
    assert tab.side.isHidden()


def test_arrow_at_sheet_edge(app, window, fx, tmp_path):
    tab = window.open_paths([fx["pages"]])
    pump(app)
    v = tab.view
    page = v.page_item_at_index(0)
    window.set_mode("addtext")
    v.start_new_text(page, QPointF(5, 160))
    v.editing.editor.setPlainText("Тест границы")
    assert v.finish_edit()
    window.set_mode("select")
    obj = tab.model.page_objs(page.pid)[0]
    v.select(obj["id"])
    v.setFocus()
    QTest.keyClick(v, Qt.Key_Left, Qt.ShiftModifier)
    assert obj["x"] == 5
    QTest.keyClick(v, Qt.Key_Right)
    assert obj["x"] == 6
    tab.undo()
    assert tab.model.page_objs(page.pid)[0]["x"] == 5
    saver.save(tab.model.sources, tab.model.job_state(), tab.model.assets, str(tmp_path / "arrow.pdf"))


def test_overflow_switch_tab_and_escape(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    pump(app)
    v = tab.view
    page = v.page_item_at_index(0)
    window.set_mode("addtext")
    v.start_new_text(page, QPointF(21, page.h - 4))
    try:
        v.editing.editor.setPlainText("Строка 1\nСтрока 2")
        assert not v.finish_edit(True)
        window.open_paths([fx["act"]])
        window.set_mode("stamp")
        window.tabs.setCurrentWidget(tab)
        pump(app)
        assert window._current_mode() == tab.mode == "addtext"
        v.setFocus()
        QTest.keyClick(v.viewport(), Qt.Key_Escape)
        assert not v.editing and not tab.model.dirty
        assert tab.can_close()
    finally:
        v.finish_edit(False)


@pytest.mark.parametrize("order", [[1], [2, 0], [0, 1, 2]])
def test_extract_fillable_pages(order, tmp_path):
    with fitz.open() as pdf:
        for i in range(3):
            pg = pdf.new_page()
            for j in range(2):
                w = fitz.Widget()
                w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
                w.field_name = f"Amount{i}_{j}"
                w.field_value = f"Data_{i}_{j}"
                w.rect = fitz.Rect(25, 30 + 50*j, 120, 55 + 50*j)
                pg.add_widget(w)
        pdf.embfile_add("example.txt", b"do not export")
        m = DocModel.from_bytes(pdf.tobytes(), "form.pdf")
    if order[0] == 2:
        m.move_pages([m.pages[-1]["id"]], 0)
    path = tmp_path / "forms.pdf"
    saver.save(m.sources, m.job_state(), m.assets, str(path),
               page_ids=[p["id"] for p in m.pages if p["idx"] in order])
    with fitz.open(path) as check:
        assert not check.embfile_count()
        assert check.is_form_pdf == 2*len(order)
        for i, original in enumerate(order):
            pg = check[i]
            assert [w.field_value for w in pg.widgets()] == [f"Data_{original}_0", f"Data_{original}_1"]
        pg = check[0]
        field = next(pg.widgets())
        field.field_value = "Edited"
        field.update()
        with fitz.open(stream=check.tobytes(), filetype="pdf") as reopened:
            assert next(reopened[0].widgets()).field_value == "Edited"


def test_extract_shared_field_drops_other_widgets(tmp_path):
    with fitz.open() as pdf:
        refs = []
        for i in range(3):
            pg = pdf.new_page()
            w = fitz.Widget()
            w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
            w.field_name = "Amount"
            w.field_value = "123"
            w.rect = fitz.Rect(25, 30, 120, 55)
            pg.add_widget(w)
            refs.append(next(pg.widgets()).xref)
        parent = pdf.get_new_xref()
        kids = " ".join(f"{n} 0 R" for n in refs)
        pdf.update_object(parent, f"<< /FT /Tx /T (Shared) /V (123) /Kids [{kids}] >>")
        for wref in refs:
            pdf.xref_set_key(wref, "Parent", f"{parent} 0 R")
            for key in ("T", "FT", "V"):
                pdf.xref_set_key(wref, key, "null")
        form = pdf.get_new_xref()
        pdf.update_object(form, f"<< /Fields [{parent} 0 R] >>")
        pdf.xref_set_key(pdf.pdf_catalog(), "AcroForm", f"{form} 0 R")
        m = DocModel.from_bytes(pdf.tobytes(), "linked.pdf")
    path = tmp_path / "linked.pdf"
    saver.save(m.sources, m.job_state(), m.assets, str(path), page_ids=[m.pages[1]["id"]])
    with fitz.open(path) as check:
        assert len(check) == check.is_form_pdf == 1
        w = next(check[0].widgets())
        parent = int(check.xref_get_key(w.xref, "Parent")[1].split()[0])
        assert check.xref_get_key(parent, "Kids")[1].split() == [f"[{w.xref}", "0", "R]"]


def test_default_workspace_plan(app, window, fx):
    window.resize(1400, 900)
    assert window.workspace == "plan" and window.a_workspaces["plan"].isChecked()
    assert window.picker.text() == "Чертёж" and window.tools_rail.isHidden()
    tab = window.open_paths([fx["pages"]])
    pump(app)
    assert window.tools_rail.isVisible() and tab.side.isVisible() and not tab.thumbs.isVisible()
    for action in (*window.a_modes.values(), window.a_organize):
        button = window.tools_rail.widgetForAction(action)
        assert button.toolButtonStyle() == Qt.ToolButtonTextBesideIcon
        assert button.text() and button.isVisible()
    window.a_thumbs.trigger()
    assert tab.thumbs.isVisible()
    window.close_tab(0)
    assert window.tools_rail.isHidden()


def test_workspaces_and_compact_bar(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    original = pages(tab)
    tab.view.set_zoom(1.25)
    for key in ("focus", "plan", "studio"):
        window.a_workspaces[key].trigger()
        assert window.ctx.settings.value("view/workspace") == key
        for width in (845, 900, 955, 1093, 1366):
            window.resize(width, 550)
            pump(app, .08)
            assert window.tools_rail.isVisible() == (key != "studio")
            modes = window.toolbar if key == "studio" else window.tools_rail
            for action in (*window.a_modes.values(), window.a_organize, window.a_print, window.a_find,
                           window.a_open, window.a_save, window.a_optimize):
                bar = modes if action in (*window.a_modes.values(), window.a_organize) else window.toolbar
                b = bar.widgetForAction(action)
                assert b and b.isVisible() and bar.rect().contains(b.geometry()), (key, width, action.text())
        assert tab.view.zoom == 1.25 and pages(tab) == original and not tab.model.dirty
        assert window.picker.text() == window.a_workspaces[key].text()


def test_reading_restore(app, window, fx):
    window.resize(1366, 735)
    tab = window.open_paths([fx["pages"]])
    window.set_workspace("focus")
    pump(app)
    assert tab.thumbs.isVisible() and not tab.side.isVisible()
    window.a_reading.trigger()
    pump(app)
    assert not any(w.isVisible() for w in (window.toolbar, window.tools_rail, tab.thumbs,
                                           tab.side, window.tabs.tabBar()))
    QTest.keyClick(tab.view, Qt.Key_Escape)
    pump(app)
    assert tab.thumbs.isVisible() and not tab.side.isVisible()
    assert window.tools_rail.isVisible() and not window.a_reading.isChecked()
    window.a_reading.trigger()
    window.set_mode("stamp")
    assert tab.side.isVisible() and not window.a_reading.isChecked()
    window.set_workspace("studio")


def test_undo_deletion_only_current_change(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    original = pages(tab)
    tab.delete_pages(original[:2])
    pump(app, .05)
    assert window.toast.undo_button.isVisible() and pages(tab) == original[2:]
    assert window.toast.rect().contains(window.toast.undo_button.geometry())
    window.toast.undo_button.click()
    assert pages(tab) == original and not tab.model.dirty
    tab.delete_pages(original[:1])
    tab.rotate_pages([original[2]])
    window.toast.undo_button.click()
    assert pages(tab) == original[1:] and tab.model.pages[1]["rot"] == 90
    assert not window.toast.undo_button.isVisible()
    tab.delete_pages([original[-1]])
    other = window.open_paths([fx["act"]])
    window.toast.undo_button.click()
    assert pages(tab) == original[1:-1] and not other.model.dirty


def test_selection_find_and_dismiss(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    v = tab.view
    pid = pages(tab)[0]
    assert pump(app, until=lambda: tab.view_lines(pid))
    v.tsel = dict(pid=pid, lines=tab.view_lines(pid), anchor=(0, 0), focus=(0, 4))
    v._draw_tsel()
    v._show_selection_bar()
    assert v.selection_bar.isVisible()
    QTest.keyClick(v, Qt.Key_Escape)
    assert not v.selection_bar.isVisible() and not v.selected_text()
    v.select_all_text()
    assert v.selection_bar.isVisible()
    text = " ".join(v.selected_text().split())
    v.selection_bar.findChildren(QToolButton)[1].click()
    assert tab.searchbar.isVisible() and tab.searchbar.edit.text() == text
    assert not v.selection_bar.isVisible() and not tab.model.dirty


def test_measure_remove_cancel_and_zero(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    pump(app)
    window.set_mode("measure")
    measure = tab.measure
    panel = measure.panel
    panel.snap.setChecked(False)
    pg = tab.view.page_item_at_index(0)
    p = QPointF(75, 120)
    measure.click(pg, p, None)
    measure.click(pg, p, None)
    assert not measure.done
    measure.cancel()
    measure.click(pg, p, None)
    measure.move(pg, QPointF(185, 190), None)
    assert panel.result.text()
    measure.cancel()
    assert not panel.result.text()
    measure.click(pg, p, None)
    measure.click(pg, QPointF(185, 120), None)
    assert panel.list.count() == 1
    tab.delete_pages([pg.pid])
    pump(app, .1)
    assert not measure.done and not panel.result.text() and not panel.list.count()
    assert not panel.empty.isHidden()


def test_selection_dismissed_on_rotation(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    v = tab.view
    pid = pages(tab)[0]
    assert pump(app, until=lambda: tab.view_lines(pid))
    v.select_all_text()
    assert v.selected_text()
    tab.rotate_pages([pid])
    assert not v.selected_text() and v.selection_bar.isHidden()


def test_scale_lazy_cache_and_close(app, window, fx, monkeypatch):
    tab = window.open_paths([fx["pages"]])
    pump(app)
    jobs = {}

    def record(kind, args, **kw):
        if kind in ("scale", "snap"):
            jobs[kind, args[1]] = kw["callback"]

    monkeypatch.setattr(tab.service, "submit", record)
    window.set_mode("measure")
    tool = tab.measure
    assert list(jobs) == [("scale", 0)]
    tab.view.go_to_page(1)
    jobs["scale", 1](("scale", 1, [], [dict(scale=200, text="М 1:200", axis=None)]))
    jobs["scale", 0](("scale", 0, [], [dict(scale=500, text="М 1:500", axis=None)]))
    assert "1:200" in tool.panel.file_scale.text()
    for i in range(5):
        tool._ensure_snap(tab.view.page_item_at_index(i))
        jobs["snap", i](("snap", i, [10, 30], []))
    assert len(tool.snaps) <= 3
    window.close_tab(0)
    pump(app)
    jobs["scale", 4](("scale", 4, [], []))
    assert not tool.snaps and not tool._pending and not tool._scale_pending


def test_last_page_after_deletion_at_small_zoom(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    pump(app)
    tab.view.set_zoom(.06)
    tab.view.go_to_page(5)
    tab.delete_pages(pages(tab)[-1:])
    pump(app)
    assert 0 <= tab.view.current_page() < len(tab.model.pages)
    assert tab.target_pids() == [pages(tab)[-1]]
    assert window.page_spin.value() == tab.view.current_page() + 1
