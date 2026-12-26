from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QFileDialog

from pdfmaster.ui import preferences
from tests.test_ui import pump
from tests.test_ux import window, app  # noqa: F401


def test_restore_tabs_and_position(app, window, fx):  # noqa: F811
    win = window
    win.ctx.settings.setValue("session/restore", True)
    win.open_paths([fx["act"], fx["pages"]])
    pump(app)
    tab = win.tab()
    path = tab.model.path
    tab.view.set_zoom(1.32)
    tab.view.go_to_page(3)
    pump(app)
    entries = [preferences.position(t) for t in win.tabs_list()]
    assert entries[-1]["page"] == 3 and entries[-1]["zoom"] == 1.32
    preferences.remember(win, tab.model.path, entries)
    while win.tabs.count():
        win.close_tab(0)
    preferences.resume(win)
    assert len(win.tabs_list()) == 2
    assert win.tab().model.path == path
    # Восстановление позиции запускается после первой раскладки через два
    # события Qt. На загруженной машине один проход может занять больше 200 мс.
    assert pump(app, until=lambda: win.tab().resume_position is None, timeout=3)
    pump(app)
    assert win.tab().view.current_page() == 3
    assert win.tab().view.zoom == 1.32
    win.tabs.setCurrentIndex(0)
    assert pump(app, until=lambda: win.tab().resume_position is None, timeout=3)
    win.tabs.setCurrentIndex(1)
    pump(app)
    assert win.tab().model.path == path
    assert win.tab().view.current_page() == 3
    assert win.tab().view.zoom == 1.32


def test_preferences_and_start_actions(app, window, fx, monkeypatch):  # noqa: F811
    assert window.toolbar.isHidden()
    prefs = preferences.Preferences(window)
    assert not prefs.fields["updates/weekly"].isChecked()
    assert prefs.fields["save/backup"].isChecked()
    prefs.fields["view/layout"].setCurrentIndex(1)
    prefs.store(window.ctx.settings)
    window._fit_panels()
    assert window._compact_panels
    seen = []
    from pdfmaster.ui.doc_tab import DocTab
    monkeypatch.setattr(DocTab, "_page_action", lambda self, k: seen.append(k))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (fx["act"], ""))
    window.empty.quick("ocr")
    window.empty.quick("optimize")
    assert seen == ["ocr","optimize"] and window.tabs.count() == 1
    assert not window.toolbar.isHidden()
    window.set_mode("edit")
    assert window.tab().side.stack.currentWidget() is window.tab().side.guide
    assert not window.tab().side.isHidden()


def test_page_change_during_edit(app, window, fx):  # noqa: F811
    tab = window.open_paths([fx["pages"]])
    pump(app)
    view = tab.view
    for action in ("rotate", "delete"):
        page = view.page_item_at_index(0)
        view.start_new_text(page, QPointF(120, 310))
        view.editing.editor.setPlainText("New text")
        if action == "rotate":
            tab.rotate_pages([page.pid])
        else:
            tab.delete_pages([page.pid])
        assert view.order == [p["id"] for p in tab.model.pages]
        tab.undo()
        assert tab.model.pages[0]["rot"] == 0 and len(view.order) == 6
        assert tab.model.page_objs(page.pid)[0]["text"] == "New text"
        tab.undo()
        assert not tab.model.page_objs(page.pid)
