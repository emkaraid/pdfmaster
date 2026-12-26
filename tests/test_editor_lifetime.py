"""Завершение правки и восстановление стиля ещё открытого редактора."""
import gc
import json
import weakref

import pymupdf as fitz
import pytest
from PySide6.QtCore import QEvent, QPointF
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QMessageBox

from pdfmaster.core.model import DocModel
from pdfmaster.core.textlines import extract_lines
from pdfmaster.ui.recovery import restore
from tests.test_ui import pump, ui  # noqa: F401


def _start(win, kind):
    with fitz.open() as doc:
        doc.new_page().insert_text((50, 90), "Line A")
        model = DocModel.from_bytes(doc.tobytes(), "editor.pdf")
    tab = win.add_tab(model)
    win.set_mode("addtext" if kind == "text" else "edit")
    page = tab.view.page_item_at_index(0)
    if kind == "text":
        tab.view.start_new_text(page, QPointF(40, 120))
    else:
        tab.view.start_line_edit(page, extract_lines(model.main_source.doc[0])[0])
        if kind == "para":
            tab.view.toggle_paragraph()
    return tab


def _edit_and_close(app, win, kind, action):
    tab = _start(win, kind)
    view = tab.view
    session = view.editing
    session.editor.setPlainText("Changed")
    refs = {name: weakref.ref(obj) for name, obj in (
        ("session", session), ("editor", session.editor), ("tab", tab),
        ("model", tab.model), ("source", tab.model.main_source),
    )}
    if action == "revert":
        view.revert_edit()
    else:
        assert view.finish_edit(action == "commit")
    assert view.editing is None
    assert pump(app, until=lambda: not session.page.ghosts)
    tab.model.mark_saved()
    win.close_tab(win.tabs.indexOf(tab))
    return refs


@pytest.mark.parametrize("kind,action", [
    ("line", "commit"), ("text", "commit"), ("para", "revert"), ("line", "discard"),
])
def test_closed_tab_releases_editor_and_document(ui, kind, action):  # noqa: F811
    app, _, win = ui
    refs = _edit_and_close(app, win, kind, action)

    def released():
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        gc.collect()
        return all(ref() is None for ref in refs.values())

    pump(app, until=released, timeout=3)
    assert not [name for name, ref in refs.items() if ref() is not None]


def test_finished_editor_disconnects_only_its_handler(ui):  # noqa: F811
    _, _, win = ui
    tab = _start(win, "line")
    try:
        view = tab.view
        old = view.editing.editor
        session = weakref.ref(view.editing)
        observer = QSignalSpy(old.document().contentsChanged)
        assert view.finish_edit(False)
        gc.collect()
        assert session() is None
        view.start_new_text(view.page_item_at_index(0), QPointF(40, 120))
        assert not tab.draft.timer.isActive()
        before = observer.count()
        old.setPlainText("Late notification")
        assert observer.count() > before
        assert not tab.draft.timer.isActive()
    finally:
        tab.view.finish_edit(False)
        win.close_tab(win.tabs.indexOf(tab))


@pytest.mark.parametrize("kind,style", [
    ("line", {"color": "#ee1122"}), ("line", {"bold": True}),
    ("para", {"fit": True}), ("text", {"color": "#1133ee"}),
])
def test_style_alone_updates_live_draft(ui, kind, style):  # noqa: F811
    app, _, win = ui
    tab = _start(win, kind)
    draft = tab.draft
    try:
        draft.timer.setInterval(30)
        if kind == "text":
            tab.view.editing.editor.setPlainText("Added")
        # Предыдущая запись уже завершилась. Дальше текст не меняем.
        assert pump(app, until=lambda: not draft.timer.isActive())
        tab._text_style_changed(style)
        assert draft.live and draft.timer.isActive()
        assert pump(app, until=lambda: not draft.timer.isActive())
        state = json.loads((draft.directory / "draft.json").read_bytes())
        recovered = restore(draft.directory, state)
        obj, = recovered.page_objs(recovered.pages[0]["id"])
        assert obj["text"] == ("Added" if kind == "text" else "Line A")
        assert style.items() <= (obj if kind == "text" else obj["style"]).items()
        assert tab.view.editing is not None and not tab.model.dirty
    finally:
        tab.view.finish_edit(False)
        win.close_tab(win.tabs.indexOf(tab))


def test_cancel_warning_keeps_change_notifications(ui, monkeypatch):  # noqa: F811
    _, _, win = ui
    tab = _start(win, "para")
    try:
        monkeypatch.setattr(QMessageBox, "warning", lambda *_: QMessageBox.Cancel)
        editor = tab.view.editing.editor
        editor.setPlainText("W" * 150)
        assert not tab.view.finish_edit()
        tab.draft.timer.stop()
        editor.setPlainText("Short")
        assert tab.draft.timer.isActive()
        assert tab.view.finish_edit()
        tab.model.mark_saved()
    finally:
        tab.view.finish_edit(False)
        win.close_tab(win.tabs.indexOf(tab))
