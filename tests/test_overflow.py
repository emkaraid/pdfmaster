"""Проверка итоговой геометрии и подтверждения правки PDF-текста."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from pdfmaster.core.bake import edit_overflow
from pdfmaster.core.textlines import extract_lines
from tests.test_ui import open_copy, pump, ui  # noqa: F401


@pytest.fixture
def page():
    with fitz.open() as doc:
        page = doc.new_page(width=320, height=180)
        page.insert_text((20, 40), "First", fontsize=12)
        page.insert_text((20, 69), "Next paragraph", fontsize=12)
        page.insert_text((220, 54), "Column", fontsize=12)
        yield page


def test_reflow_checks_actual_neighbours(page):
    lines = extract_lines(page)
    obj = dict(lines=lines[:1], para=True, text="Short\nStill safe")
    assert edit_overflow(page, obj, lines) == (False, False)
    obj["text"] += "\nCollision"
    assert edit_overflow(page, obj, lines) == (False, True)
    obj["lines"] = lines[:2]
    assert edit_overflow(page, obj, lines) == (False, False)


def test_cell_limit_and_unbreakable_word(page):
    page.draw_line((90, 15), (90, 50))
    lines = extract_lines(page)
    obj = dict(lines=lines[:1], text="W" * 10)
    assert edit_overflow(page, obj, lines) == (True, False)
    obj["para"] = True
    assert edit_overflow(page, obj, lines) == (True, False)
    obj["text"] = "Fine"
    assert edit_overflow(page, obj, lines) == (False, False)


def test_neighbour_already_edited_or_deleted(page):
    lines = extract_lines(page)
    obj = dict(lines=lines[:1], text="A\nB\nC", para=True)
    other = dict(t="edit", lines=lines[1:2], text="")
    assert edit_overflow(page, obj, None, [other]) == (False, False)
    other["text"] = "Replaced"
    assert edit_overflow(page, obj, lines, [other]) == (False, True)


def test_fit_prevents_overlap(page):
    page.insert_text((20, 54), "Below", fontsize=12)
    lines = extract_lines(page)
    lines[0]["limit"] = 60
    obj = dict(lines=lines[:1], text="WWWW WW", para=True)
    assert edit_overflow(page, obj, lines) == (False, True)
    obj["style"] = {"fit": True}
    assert edit_overflow(page, obj, lines) == (False, False)


def test_page_edge_and_rotated_text(page):
    page.insert_text((160, 140), "Vertical", fontsize=12, rotate=90)
    page.set_rotation(90)
    lines = extract_lines(page)
    obj = dict(lines=[lines[-1]], text="Short")
    assert edit_overflow(page, obj, lines) == (False, False)
    obj["text"] = "W" * 18
    assert edit_overflow(page, obj, lines) == (True, False)
    obj = dict(lines=lines[:1], text="Top" + "\n" * 11 + "Bottom", para=True)
    assert edit_overflow(page, obj, lines) == (True, False)


def test_cancel_keeps_editor_and_retry_commits_once(ui, fx, tmp_path, monkeypatch):  # noqa: F811
    app, _, win = ui
    tab, _ = open_copy(app, win, fx["act"], tmp_path)
    win.set_mode("edit")
    view = tab.view
    page = view.page_item_at_index(0)
    assert pump(app, until=lambda: tab.lines_cached(page.pid) is not None)
    line = next(l for l in tab.lines_cached(page.pid) if l["text"].startswith("Общая стоимость"))
    calls = []

    def warning(parent, title, message, buttons, default):
        calls.append(message)
        assert default == QMessageBox.Cancel
        return QMessageBox.Cancel if len(calls) == 1 else QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "warning", warning)
    view.start_line_edit(page, line)
    view.editing.editor.setPlainText(line["text"].replace("250", "260"))
    assert view.finish_edit() and not calls
    original = tab.model.page_objs(page.pid).copy()
    view.start_line_edit(page, line)
    view.toggle_paragraph()
    editor = view.editing.editor
    text = "Первая\nВторая\nТретья\nЧетвёртая\nПятая"
    editor.setPlainText(text)
    cursor = editor.textCursor()
    cursor.setPosition(3)
    editor.setTextCursor(cursor)
    assert not view.finish_edit()
    pump(app, 0.05)
    assert len(calls) == 1 and "перекрыть" in calls[0]
    assert view.editing.editor is editor and editor.toPlainText() == text
    assert view.scene().focusItem() is editor
    assert editor.textInteractionFlags() & Qt.TextEditable
    assert editor.textCursor().position() == 3
    assert tab.model.page_objs(page.pid) == original
    assert view.finish_edit() and len(calls) == 2
    assert view.editing is None
    assert [o["text"] for o in tab.model.page_objs(page.pid)] == [text]
    view.start_line_edit(page, line)
    assert view.finish_edit() and len(calls) == 2
    tab.undo()
    assert tab.model.page_objs(page.pid) == original
