"""Проверки геометрии, доступности команд и навигации без системных диалогов."""
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QInputDialog, QPushButton

from pdfmaster.ui import theme
from pdfmaster.ui.dialogs import SignatureDialog, SplitDialog, StampImportDialog
from pdfmaster.ui.main_window import AppContext, MainWindow
from pdfmaster.ui.measure_tool import MeasurePanel
from pdfmaster.ui.optimize_dialog import OptimizeDialog
from pdfmaster.ui.side_panel import SidePanel
from tests.test_ui import pump


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    old_style = application.styleSheet()
    theme.apply(application)
    yield application
    application.setStyleSheet(old_style)


@pytest.fixture(autouse=True)
def release_windows(app):
    # Отдельные виджеты в тестах не имеют родительского окна.
    before = set(app.topLevelWidgets())
    yield
    for widget in set(app.topLevelWidgets()) - before:
        if widget.parent() is None and isinstance(widget, (SignatureDialog, MeasurePanel,
                                                           SidePanel, SplitDialog, StampImportDialog)):
            widget.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setenv("PDFM_SETTINGS", str(tmp_path / "settings.ini"))
    ctx = AppContext()
    win = MainWindow(ctx)
    win.resize(1093, 550)
    win.show()
    pump(app, 0.05)
    try:
        yield win
    finally:
        for tab in win.tabs_list():
            tab.model.mark_saved()
            win.close_tab(win.tabs.indexOf(tab))
        win.hide()
        win.deleteLater()
        ctx.service.shutdown()
        pump(app, 0.05)


@pytest.mark.parametrize("workspace", ["plan", "studio"])
def test_laptop_start_toolbar_and_search(app, window, fx, workspace):
    win = window
    win.set_workspace(workspace)
    assert win.empty.isVisible() and win.a_open.isEnabled() and not win.a_optimize.isEnabled()
    for b in win.empty.findChildren(QPushButton):
        assert not b.visibleRegion().isEmpty()
    win.open_paths([fx["pages"]])
    tab = win.tab()
    for width in (1366, 1280, 1093, 1024):
        win.resize(width, 550)
        pump(app, 0.05)
        for action in (*win.a_modes.values(), win.a_organize, win.a_find, win.a_print, win.a_optimize):
            rail_action = action in (*win.a_modes.values(), win.a_organize)
            bar = win.tools_rail if workspace == "plan" and rail_action else win.toolbar
            button = bar.widgetForAction(action)
            assert button.isVisible() and button.isEnabled(), (width, action.text())
            assert bar.rect().contains(button.geometry())
        assert win.zoom_lbl.isVisible()
    tab.view.setFocus()
    QTest.keyClick(tab.view, Qt.Key_F, Qt.ControlModifier)
    assert tab.searchbar.edit.hasFocus()
    QTest.keyClick(tab.searchbar.edit, Qt.Key_Escape)
    assert tab.searchbar.isHidden() and tab.view.hasFocus()


def test_thumbnail_keys_and_organizer(app, window, fx):
    window.a_thumbs.trigger()
    window.open_paths([fx["pages"]])
    tab = window.tab()
    pump(app, 0.1)
    tab.view.go_to_page(1)
    thumbs = tab.thumbs
    thumbs.setFocus()
    QTest.keyClick(thumbs, Qt.Key_Down)
    assert tab.view.current_page() == thumbs.currentRow() == 2
    assert window.page_spin.value() == 3
    QTest.keyClick(thumbs, Qt.Key_Down, Qt.ShiftModifier)
    assert len(thumbs.selected_pids()) == 2
    QTest.keyClick(thumbs, Qt.Key_Return)
    assert tab.view.current_page() == 3
    thumbs.clearSelection()
    tab.view.go_to_page(4)
    QTest.keyClick(thumbs, Qt.Key_P, Qt.ControlModifier | Qt.ShiftModifier)
    grid = tab.organizer.grid
    pump(app, 0.1)
    assert grid.hasFocus() and grid.currentRow() == 4 and not grid.selected_pids()
    assert grid.viewport().rect().intersects(grid.visualItemRect(grid.currentItem()))
    QTest.keyClick(grid, Qt.Key_Right)
    assert grid.currentRow() == 5
    window.a_rot.trigger()
    assert grid.currentRow() == 5 and tab.model.pages[5]["rot"] == 90
    QTest.keyClick(grid, Qt.Key_Enter)
    assert not tab.organizer_shown() and tab.view.hasFocus()
    assert tab.view.current_page() == thumbs.currentRow() == 5
    window.show_organizer(True)
    QTest.keyClick(grid, Qt.Key_Escape)
    assert not tab.organizer_shown() and tab.view.hasFocus()


def test_document_navigation_drops_stale_single_target_only(app, window, fx):
    window.a_thumbs.trigger()
    window.open_paths([fx["pages"]])
    tab = window.tab()
    pump(app, 0.1)
    window.a_fit_p.trigger()
    thumbs = tab.thumbs
    thumbs.setFocus()
    QTest.keyClick(thumbs, Qt.Key_Down)
    assert thumbs.selected_pids() == [tab.model.pages[1]["id"]]
    tab.view.setFocus()
    QTest.keyClick(tab.view, Qt.Key_PageDown)
    pump(app, 0.1)
    assert tab.view.current_page() == thumbs.currentRow() == 2
    assert tab.target_pids() == [tab.model.pages[2]["id"]]
    group = [tab.model.pages[i]["id"] for i in (1, 2)]
    thumbs.select_pids(group)
    tab.view.go_to_page(4)
    assert tab.target_pids() == group


def test_panel_scroll_and_narrow_text_controls(app):
    panel = SidePanel()
    font = panel.font()
    font.setPixelSize(16)
    panel.setFont(font)
    panel.resize(300, 390)
    panel.show()
    try:
        pump(app, 0.1)
        bar = panel.verticalScrollBar()
        assert bar.maximum() > 0
        bar.setValue(bar.maximum())
        panel.show_page("pages")
        assert bar.value() == bar.maximum()
        assert not panel.pages.findChildren(QPushButton)[-1].visibleRegion().isEmpty()
        panel.show_page("erase")
        pump(app, 0.1)
        assert bar.value() == bar.maximum() == 0
        assert not panel.erase.white.visibleRegion().isEmpty()
        text = panel.text
        text.load(kind="para", family="orig", size=12, bold=False, italic=False, color="#336699")
        panel.show_page("text")
        pump(app, 0.1)
        assert text.custom_btn.visibleRegion().contains(text.custom_btn.rect())
        assert text.custom_btn.size() == text.custom_btn.iconSize()
        for control in (text.fit, text.more):
            assert control.isVisible() and control.width() >= control.sizeHint().width()
        panel.show_page("measure")
        panel.measure.set_has(True)
        pump(app, 0.1)
        for button in panel.measure.kind.buttons():
            assert button.width() >= button.sizeHint().width()
    finally:
        panel.close()


def test_advanced_optimizer_fits_and_scrolls(app, window, fx):
    window.open_paths([fx["pages"]])
    dlg = OptimizeDialog(window.tab(), window)
    font = dlg.font()
    font.setPixelSize(16)
    dlg.setFont(font)
    dlg.show()
    try:
        assert pump(app, until=dlg.save_button.isEnabled)
        dlg.more.click()
        assert pump(app, until=lambda: dlg.audit.rowCount() > 0)
        assert dlg.scroll.horizontalScrollBar().maximum() == 0
        assert dlg.description.height() >= dlg.description.heightForWidth(dlg.description.width())
        assert dlg.screen().availableGeometry().contains(dlg.frameGeometry())
        dlg.scroll.verticalScrollBar().setValue(dlg.scroll.verticalScrollBar().maximum())
        assert not dlg.audit.visibleRegion().isEmpty()
        assert not dlg.save_button.visibleRegion().isEmpty()
        dlg.more.click()
        dlg.more.click()
        assert dlg.scroll.verticalScrollBar().value() == 0
        dlg.preset.setCurrentIndex(dlg.preset.findData("target"))
        assert dlg.scroll.isHidden() and dlg.limit.isVisible()
        QTest.keyClick(dlg.limit, Qt.Key_Escape)
        assert not dlg.isVisible()
    finally:
        dlg.reject()


def test_cancel_custom_scale_keeps_previous_choice(app, monkeypatch):
    panel = MeasurePanel()
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *args: (0, False))
    panel.scale.setCurrentIndex(panel.scale.findData(200))
    panel.scale.setCurrentIndex(panel.scale.findData(-1))
    assert panel.chosen_scale() == 200
    panel.set_custom(125)
    panel.scale.setCurrentIndex(panel.scale.findData(-1))
    assert panel.chosen_scale() == 125


def test_split_uses_edited_field_and_bounds_error(app):
    dlg = SplitDialog(6)
    dlg.show()
    pump(app, 0.05)
    try:
        assert dlg.ranges.hasFocus()
        dlg.ranges.setText("x" * 300)
        QTest.keyClick(dlg.ranges, Qt.Key_Return)
        pump(app, 0.05)
        assert dlg.err.text() and dlg.width() < 800
        QTest.keyClick(dlg.n, Qt.Key_Up)
        assert dlg.by_n.isChecked() and not dlg.err.text()
        dlg.ranges.selectAll()
        QTest.keyClicks(dlg.ranges, "1-3,4-6")
        assert dlg.by_ranges.isChecked()
        QTest.keyClick(dlg.ranges, Qt.Key_Return)
        assert dlg.parts == [[0, 1, 2], [3, 4, 5]]
    finally:
        dlg.close()


def test_empty_signature_cannot_be_added(app):
    dlg = SignatureDialog()
    ok = dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok)
    assert not ok.isEnabled()
    QTest.mouseClick(dlg.pad, Qt.LeftButton)
    assert ok.isEnabled()
    dlg.pad.clear()
    assert not ok.isEnabled()


def test_stamp_accept_flushes_pending_preview(app, fx):
    dlg = StampImportDialog(Path(fx["stamp"]).read_bytes(), "test")
    dlg.remove_bg.click()
    dlg.accept()
    assert not dlg.slider.isEnabled()
    assert dlg.result.size == dlg.src.size
    assert dlg.result.getchannel("A").getextrema() == (255, 255)


def test_recent_documents_fit_small_screen_and_page_focus(app, window, fx, monkeypatch):
    monkeypatch.setattr(window.ctx, "recent", lambda: [fx["pages"]]*5)
    window.empty.refresh()
    window.resize(1093, 550)
    pump(app, .08)
    assert window.height() <= 550
    scroll = window.empty.verticalScrollBar()
    scroll.setValue(scroll.maximum())
    assert not window.empty.recent_box.itemAt(4).widget().visibleRegion().isEmpty()
    window.open_paths([fx["pages"]])
    pump(app, .12)
    assert window.height() <= 550
    for mode in ("scan", "edit", "addtext"):
        action = window.a_modes[mode]
        assert action.text() in action.toolTip()
    spin = window.page_spin
    spin.setFocus()
    spin.selectAll()
    QTest.keyClick(spin, Qt.Key_5)
    QTest.keyClick(spin, Qt.Key_Return)
    pump(app, .08)
    assert window.tab().view.current_page() == 4 and window.tab().view.hasFocus()


def test_resize_does_not_hide_print_or_search(app, window, fx):
    win = window
    win.set_workspace("studio")
    win.open_paths([fx["pages"]])
    seen = {}
    for width in (1100, 900, 960, 850, 845, 900, 1093, 1040):
        win.resize(width, 600)
        pump(app, .08)
        for action in (win.a_print, win.a_find, win.a_optimize):
            b = win.toolbar.widgetForAction(action)
            assert b.isVisible() and win.toolbar.rect().contains(b.geometry()), (width, action.text())
        state = (win.toolbar.widgetForAction(win.a_modes["edit"]).toolButtonStyle(), win.tab().thumbs.isVisible())
        assert state == seen.setdefault(width, state)
        assert state[1] == (win.width() >= 1050)


def test_search_changed_query_and_clear(app, window, fx):
    tab = window.open_paths([fx["pages"]])
    tab.open_search()
    bar = tab.searchbar
    bar.edit.setText("Лист")
    bar._enter()
    assert pump(app, until=lambda: len(tab._search["flat"]) == 6)
    bar.edit.setText("ABCDXYZ")
    assert not bar.count.text() and not tab._search["flat"]
    tab.search_step(1)
    assert pump(app, until=lambda: bar.count.text() == "не найдено")
    bar.edit.setText("Лист")
    tab.search_step(-1)
    bar.edit.clear()
    pump(app)
    assert not bar.count.text() and not tab._search["results"] and not bar.isHidden()


@pytest.mark.parametrize("ranges", ["1-2,1-2,3", "3,3-3", "1-конец,1-6"])
def test_split_blocks_identical_output_names(app, ranges):
    dlg = SplitDialog(6)
    dlg.ranges.setText(ranges)
    dlg._ok()
    assert not dlg.result() and "повтор" in dlg.err.toolTip()
    dlg.ranges.setText("1-2,2-3")
    dlg._ok()
    assert dlg.result() and len(dlg.parts) == 2


def test_close_with_pending_fit(app, window, fx, monkeypatch):
    """После удаления вкладки отложенное масштабирование больше не вызывается."""
    errors = []
    monkeypatch.setattr("sys.excepthook", lambda typ, exc, tb: errors.append(exc))
    tab = window.open_paths([fx["pages"]])
    pump(app, 0.1)
    tab.open_search()
    tab.close_search()
    tab.view.resize(tab.view.width() - 10, tab.view.height())
    window.close_tab(window.tabs.indexOf(tab))
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    pump(app, 0.1)
    assert not errors


@pytest.mark.parametrize("workspace,px", [("plan", None), ("studio", 16), ("focus", 14)])
def test_dialog_captions_fit(app, window, tmp_path, fx, monkeypatch, workspace, px):
    """Проверяем настоящие кнопки после показа, включая текст внутри отступов QSS."""
    import json
    from PySide6.QtWidgets import QMessageBox, QStyle, QStyleOptionButton
    from pdfmaster.ui import recovery, updates

    window.set_workspace(workspace)
    tab = window.open_paths([fx["act"]])
    tab.model.rotate_pages([tab.model.pages[0]["id"]])
    checked = []
    long_name = "A" * 170 + "-42.pdf"

    def inspect(box):
        if px:
            font = box.font()
            font.setPixelSize(px)
            box.setFont(font)
        box.show()
        app.processEvents()
        captions = set()
        try:
            for button in box.findChildren(QPushButton):
                if not button.isVisibleTo(box) or not button.text():
                    continue
                text = button.text().replace("&", "")
                captions.add(text)
                option = QStyleOptionButton()
                button.initStyleOption(option)
                content = button.style().subElementRect(QStyle.SE_PushButtonContents, option, button)
                assert button.fontMetrics().horizontalAdvance(text) <= content.width() + 1, text
                position = button.mapTo(box, button.rect().topLeft())
                assert box.rect().contains(button.rect().translated(position)), text
            checked.append(captions)
            if "Сохранить копию…" in captions:
                assert box.defaultButton().text() == "Сохранить копию…"
                assert box.escapeButton().text() == "Отмена"
            if "Создать заново" in captions:
                assert box.toolTip() == long_name and long_name not in box.text()
                assert "-42.pdf" in box.text()
        finally:
            QTest.keyClick(box, Qt.Key_Escape)
            box.hide()
        return box.result()

    monkeypatch.setattr(QMessageBox, "exec", inspect)
    assert tab._conflict_choice(fx["act"]) == "cancel"
    assert {"Сохранить копию…", "Открыть с диска", "Заменить", "Отмена"} == checked[-1]
    assert tab._conflict_choice(long_name) == "cancel"
    assert {"Сохранить копию…", "Создать заново", "Отмена"} == checked[-1]
    assert not tab.can_close() and tab.model.dirty
    assert "Не сохранять" in checked[-1]
    updater = window.updater()
    updater._release_message("Повторить проверку?", updates.PAGE, "Timeout", retry=True)
    assert "Открыть выпуск на GitHub" in checked[-1]
    updater._checked(updates._release_info("v999.0.0", "Список изменений"), None)
    assert "Скачать и открыть" in checked[-1]
    draft = recovery.root() / "tab-test"
    draft.mkdir(parents=True)
    (draft / "draft.json").write_text(json.dumps({"name": "Копия.pdf"}))
    recovery.recover(window)
    assert "Удалить черновик" in checked[-1] and (draft / "draft.json").exists()
