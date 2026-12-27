"""Интеграционные проверки интерфейса (без окна на экране): мышь и клавиатура
симулируются, результат проверяется по сохранённому файлу."""
import os
import shutil
import time

import pymupdf as fitz
import pytest

from tests.conftest import pdftotext

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


@pytest.fixture(scope="module")
def ui(tmp_path_factory):
    # библиотека подписей — во временной папке, не в настоящей
    old = os.environ.get("PDFM_SUPPORT_DIR")
    os.environ["PDFM_SUPPORT_DIR"] = str(tmp_path_factory.mktemp("support"))
    import multiprocessing
    try:
        multiprocessing.set_start_method("spawn")
    except RuntimeError:
        pass
    from PySide6.QtWidgets import QApplication
    from pdfmaster.ui.main_window import AppContext, MainWindow
    app = QApplication.instance() or QApplication([])
    ctx = AppContext()
    win = MainWindow(ctx)
    win.resize(1400, 900)
    win.show()
    yield app, ctx, win
    for i in reversed(range(win.tabs.count())):
        t = win.tabs.widget(i)
        t.view.finish_edit(True)
        t.model.mark_saved()
        win.close_tab(i)
    ctx.service.shutdown()
    from PySide6.QtCore import QEvent
    win.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    if old is None:
        os.environ.pop("PDFM_SUPPORT_DIR", None)
    else:
        os.environ["PDFM_SUPPORT_DIR"] = old


def pump(app, sec=0.2, until=None, timeout=15.0):
    from PySide6.QtCore import QEventLoop
    end = time.time() + (timeout if until else sec)
    while time.time() < end:
        app.processEvents(QEventLoop.AllEvents, 20)
        time.sleep(0.003)
        if until and until():
            return True
    return not until


def type_text(app, w, txt):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    for ch in txt:
        for t in (QEvent.KeyPress, QEvent.KeyRelease):
            QApplication.sendEvent(w, QKeyEvent(t, 0, Qt.NoModifier, ch))


def open_copy(app, win, src, tmp_path):
    dst = tmp_path / os.path.basename(src)
    shutil.copy(src, dst)
    win.open_paths([str(dst)])
    tab = win.tab()
    assert pump(app, until=lambda: all(it.base is not None for it, _ in tab.view.visible_pages(0)))
    return tab, str(dst)


def click_char(app, view, page, line, i, frac=0.1):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    c = line["chars"][i]
    d = line["dir"]
    size = line["spans"][c[7]]["size"]
    # чуть правее начала символа вдоль строки и чуть выше базовой линии
    x = c[1] + d[0] * size * 0.12 * (1 + 4 * frac) + d[1] * size * 0.3
    y = c[2] + d[1] * size * 0.12 * (1 + 4 * frac) - d[0] * size * 0.3
    pt = page.to_disp(x, y)
    vp = view.mapFromScene(page.mapToScene(pt))
    QTest.mouseMove(view.viewport(), vp)
    pump(app, 0.05)
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, vp)
    pump(app, 0.2)


def save(app, tab, path=None):
    done = []
    tab._save_to(path or tab.model.path, done_cb=lambda ok: done.append(ok))
    assert pump(app, until=lambda: bool(done), timeout=30)
    assert done[0]


def test_ui_edit_sum_by_click_and_typing(ui, fx, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    view = tab.view
    win.set_mode("edit")
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    assert pump(app, until=lambda: tab.lines_cached(page.pid) is not None)
    for prefix in ("Общая стоимость", "Итого"):
        lines = tab.lines_cached(page.pid)
        ln = [l for l in lines if "1 250 000" in l["text"] and (prefix == "Итого" or l["text"].startswith(prefix))]
        ln = [l for l in ln if (prefix != "Итого") or l["text"] == "1 250 000"][0]
        i = ln["text"].index("1 250 000")
        view.ensureVisible(page.mapRectToScene(page.boundingRect()).adjusted(0, ln["bbox"][1] - 50, 0, 0), 0, 0)
        pump(app, 0.2)
        click_char(app, view, page, ln, i, 0.05)
        assert view.editing is not None and view.editing.kind == "line"
        assert view.editing.editor.textCursor().position() == i  # курсор там, куда кликнули
        for _ in range(9):
            QTest.keyClick(view.viewport(), Qt.Key_Right, Qt.ShiftModifier)
        type_text(app, view.viewport(), "2 480 500")
        QTest.keyClick(view.viewport(), Qt.Key_Return)
        assert view.editing is None
        pump(app, until=lambda: not page.ghosts)
    assert tab.model.dirty
    save(app, tab)
    assert not tab.model.dirty
    txt = pdftotext(path)
    assert "1 250 000" not in txt and txt.count("2 480 500") == 2
    # отмена двух правок возвращает исходное
    tab.undo()
    tab.undo()
    assert tab.model.is_pristine()


def test_ui_editor_undo_is_local(ui, fx, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    view = tab.view
    win.set_mode("edit")
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    assert pump(app, until=lambda: tab.lines_cached(page.pid) is not None)
    ln = [l for l in tab.lines_cached(page.pid) if l["text"].startswith("Иванову")][0]
    click_char(app, view, page, ln, len(ln["text"]) - 2, 0.0)
    QTest.keyClick(view.viewport(), Qt.Key_End)
    type_text(app, view.viewport(), "X")
    assert view.editing.editor.toPlainText().endswith("X")
    win.a_undo.trigger()  # ⌘Z во время набора — отменяет ввод в редакторе
    assert view.editing is not None and view.editing.editor.toPlainText() == ln["text"]
    QTest.keyClick(view.viewport(), Qt.Key_Escape)
    assert not tab.model.can_undo()  # ничего не изменилось — нечего отменять


def test_ui_vertical_text_on_drawing(ui, fx, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["drawing"], tmp_path)
    view = tab.view
    win.set_mode("edit")
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    assert pump(app, until=lambda: tab.lines_cached(page.pid) is not None)
    ln = [l for l in tab.lines_cached(page.pid) if "125.40" in l["text"]][0]
    i = ln["text"].index("125.40")
    click_char(app, view, page, ln, i + 2, 0.1)
    ed = view.editing.editor
    assert abs(ed.rotation() - 270) < 0.5  # редактор повёрнут, как надпись
    assert ed.textCursor().position() == i + 2
    QTest.keyClick(view.viewport(), Qt.Key_Delete)
    type_text(app, view.viewport(), "6")
    QTest.keyClick(view.viewport(), Qt.Key_Right)
    QTest.keyClick(view.viewport(), Qt.Key_Delete)
    type_text(app, view.viewport(), "1")
    QTest.keyClick(view.viewport(), Qt.Key_Return)
    save(app, tab)
    txt = pdftotext(path)
    assert "126.10" in txt and "125.40" not in txt


def test_ui_stamp_place_move_resize(ui, fx, tmp_path):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest
    from pdfmaster.core import images
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    view = tab.view
    png = images.to_png(images.remove_background(images.open_image(open(fx["stamp"], "rb").read())))
    it = ctx.library.add(png, "stamp", width_pt=113.4)
    ctx.libraryChanged.emit()
    win.set_mode("stamp")
    tab._pick_asset(it["id"])
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    view.ensureVisible(page.mapRectToScene(page.boundingRect()).adjusted(0, 500, 0, 0), 0, 0)
    pump(app, 0.2)
    vp = view.mapFromScene(page.mapToScene(QPointF(400, 600)))
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, vp)
    pump(app, 0.2)
    oid = view.selected
    o = tab.model.find_obj(oid)[1]
    assert o["t"] == "image" and abs(o["w"] - 113.4) < 0.1
    oi = view.obj_items[oid]
    z = view.zoom
    c0 = view.mapFromScene(oi.mapToScene(QPointF(0, 0)))
    QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, c0)
    for k in range(1, 11):
        QTest.mouseMove(view.viewport(), c0 + QPoint(4 * k, 2 * k))
        pump(app, 0.01)
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, c0 + QPoint(40, 20))
    o = tab.model.find_obj(oid)[1]
    assert abs(o["cx"] - (400 + 40 / z)) < 1.5 and abs(o["cy"] - (600 + 20 / z)) < 1.5
    br = view.mapFromScene(oi.mapToScene(oi.box.bottomRight()))
    QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, br)
    for k in range(1, 11):
        QTest.mouseMove(view.viewport(), br + QPoint(3 * k, 1 * k))
        pump(app, 0.01)
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, br + QPoint(30, 10))
    o = tab.model.find_obj(oid)[1]
    assert o["w"] > 113.4 + 30 / z - 2 and abs(o["w"] - o["h"]) < 0.01  # пропорции сохранены
    tab.stamp_to_pages("all")
    save(app, tab)
    d = fitz.open(path)
    assert d[0].get_images(full=True)[0][1] > 0  # с прозрачностью


def test_ui_pages_and_search(ui, fx, tmp_path):
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["pages"], tmp_path)
    if not win.a_thumbs.isChecked():
        win.a_thumbs.trigger()
    th = tab.thumbs
    assert th.isVisible()
    th.item(1).setSelected(True)
    th.item(2).setSelected(True)
    win.a_rot.trigger()
    assert [p["rot"] for p in tab.model.pages] == [0, 90, 90, 0, 0, 0]
    it = th.takeItem(5)
    th.insertItem(0, it)
    th._emit_order()
    tab.insert_blank(2)
    tab.delete_pages([tab.model.pages[4]["id"]])
    tab.insert_files([fx["act"]], len(tab.model.pages))
    win.a_find.trigger()
    tab.searchbar.edit.setText("Лист")
    tab.searchbar._enter()
    assert pump(app, until=lambda: "из" in tab.searchbar.count.text())
    assert tab.searchbar.count.text().endswith("из 5")
    tab.close_search()
    save(app, tab)
    d = fitz.open(path)
    got = [(" ".join(p.get_text().split()[:2]), p.rotation) for p in d]
    assert got == [("Лист 6", 0), ("Лист 1", 0), ("", 0), ("Лист 2", 90), ("Лист 4", 0), ("Лист 5", 0),
                   ("Директору ООО", 0)]


def test_ui_overflow_switches_to_paragraph(ui, fx, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    view = tab.view
    win.set_mode("edit")
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    assert pump(app, until=lambda: tab.lines_cached(page.pid) is not None)
    ln = [l for l in tab.lines_cached(page.pid) if l["text"].startswith("Общая стоимость")][0]
    click_char(app, view, page, ln, len(ln["text"]) - 2, 0.0)
    QTest.keyClick(view.viewport(), Qt.Key_End)
    type_text(app, view.viewport(), " (два миллиона четыреста восемьдесят тысяч пятьсот рублей)")
    assert pump(app, until=lambda: view.editing is not None and view.editing.kind == "para", timeout=3)
    QTest.keyClick(view.viewport(), Qt.Key_Escape)
    save(app, tab)
    d = fitz.open(path)
    right = max(l["bbox"][2] for l in tab.lines_cached(page.pid) if l["text"].startswith("Мы,"))
    lines = [l for b in d[0].get_text("dict")["blocks"] for l in b.get("lines", [])]
    assert all(l["bbox"][2] <= right + 2 for l in lines), "текст вылез за правое поле"
    txt = " ".join(pdftotext(path).split())
    assert "(два миллиона четыреста восемьдесят тысяч пятьсот рублей)" in txt
    assert "коп., НДС не облагается." in txt


def test_ui_select_text_copy_and_pan(ui, fx, tmp_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    view = tab.view
    win.set_mode("select")
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    assert pump(app, until=lambda: tab.view_lines(page.pid) is not None)
    lines = tab.view_lines(page.pid)
    a = [l for l in lines if l["text"].startswith("Заказчик")][0]
    b = [l for l in lines if l["text"].startswith("Подрядчик:")][0]

    def vp_of(l, i):
        c = l["chars"][i]
        return view.mapFromScene(page.mapToScene(page.to_disp(c[1] + 0.5, (c[4] + c[6]) / 2)))

    view.ensureVisible(page.mapRectToScene(page.boundingRect()).adjusted(0, a["bbox"][1] - 50, 0, 0), 0, 0)
    pump(app, 0.2)
    p0, p1 = vp_of(a, 0), vp_of(b, len(b["text"]) - 1)
    QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, p0)
    for k in range(1, 8):
        QTest.mouseMove(view.viewport(), p0 + (p1 - p0) * k / 7)
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, p1)
    win.a_copy.trigger()
    got = QApplication.clipboard().text()
    assert got.startswith("Заказчик") and "Подрядчик" in got and got.count("\n") == 1
    # на пустом месте — «рука»
    v0 = view.verticalScrollBar().value()
    empty = view.mapFromScene(page.mapToScene(QPointF(30, 700)))
    QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, empty)
    QTest.mouseMove(view.viewport(), empty + (empty - empty) + type(empty)(0, -60))
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, empty + type(empty)(0, -60))
    assert view.verticalScrollBar().value() != v0 or view.verticalScrollBar().maximum() == 0


def test_ui_organizer_grid(ui, fx, tmp_path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["pages"], tmp_path)
    win.a_organize.trigger()
    assert tab.organizer_shown()
    g = tab.organizer.grid
    pump(app, 0.3)
    assert g.count() == 6
    # кнопка поворота на миниатюре 2
    it = g.item(1)
    br = g.itemDelegate().buttons(g.visualItemRect(it), it.data(Qt.UserRole + 1))["rot"]
    QTest.mouseClick(g.viewport(), Qt.LeftButton, Qt.NoModifier, br.center().toPoint())
    assert tab.model.pages[1]["rot"] == 90
    # кнопка удаления на миниатюре 6
    it = g.item(5)
    br = g.itemDelegate().buttons(g.visualItemRect(it), it.data(Qt.UserRole + 1))["delete"]
    QTest.mouseClick(g.viewport(), Qt.LeftButton, Qt.NoModifier, br.center().toPoint())
    assert len(tab.model.pages) == 5 and g.count() == 5
    # «+» между листами 1 и 2
    r = g.visualItemRect(g.item(1))
    assert g._gap_at(QPointF(r.left() - g.spacing() / 2, r.center().y()).toPoint()) == 1
    tab.insert_blank(1)
    assert g.count() == 6
    win.a_organize.trigger()
    assert not tab.organizer_shown()
    save(app, tab)
    assert [p.rotation for p in fitz.open(path)] == [0, 0, 90, 90, 0, 0]


def test_ui_ruler_on_plan(ui, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from tests.test_measure import _page_with_vp
    app, ctx, win = ui
    d, p = _page_with_vp(0.17639)
    src = tmp_path / "plan.pdf"
    d.save(src)
    win.open_paths([str(src)])
    tab = win.tab()
    view = tab.view
    pump(app, until=lambda: all(it.base is not None for it, _ in view.visible_pages(0)))
    win.set_mode("measure")
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    tab.measure._ensure_snap(page)
    assert pump(app, until=lambda: page.pid in tab.measure.snaps)
    # кликаем рядом с концами линии (100,300)-(400,300) — привязка к концам
    a = view.mapFromScene(page.mapToScene(page.to_disp(102, 302)))
    b = view.mapFromScene(page.mapToScene(page.to_disp(398, 299)))
    for pnt in (a, b):
        QTest.mouseMove(view.viewport(), pnt)
        QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, pnt)
    m = tab.measure.done[-1]
    assert m["pts"] == [(100.0, 300.0), (400.0, 300.0)]
    expect = M_len = 300 * 25.4 / 72 * 0.5  # 1:500, м
    assert tab.side.measure.result.text() == f"{M_len:.2f} м".replace(".", ",")
    tab.measure.to_document()
    out = tmp_path / "plan_out.pdf"
    save(app, tab, str(out))
    assert f"{expect:.2f}".replace(".", ",") in fitz.open(out)[0].get_text()


def test_ui_ruler_relabels_when_scale_arrives(ui, tmp_path, monkeypatch):
    """Измерение, сделанное до прихода масштаба листа, пересчитывается в метры
    (14.10.2026: на большом чертеже подписи оставались «155,6 мм»)."""
    from PySide6.QtWidgets import QGraphicsSimpleTextItem
    from tests.test_measure import _page_with_vp
    app, ctx, win = ui
    d, p = _page_with_vp(0.17639)
    src = tmp_path / "plan2.pdf"
    d.save(src)
    # Масштаб запрашивается уже при входе в режим. Задерживаем ответ
    # реального обработчика до первого замера независимо от скорости машины.
    original_submit = ctx.service.submit
    pending = []

    def delayed_submit(kind, args, **kw):
        if kind == "scale":
            deliver = kw["callback"]
            kw["callback"] = lambda data: pending.append((deliver, data))
        return original_submit(kind, args, **kw)

    monkeypatch.setattr(ctx.service, "submit", delayed_submit)
    win.open_paths([str(src)])
    tab = win.tab()
    view = tab.view
    pump(app, until=lambda: all(it.base is not None for it, _ in view.visible_pages(0)))
    win.set_mode("measure")
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    tool = tab.measure
    tool.page, tool.pts = page, [(100.0, 300.0), (400.0, 300.0)]
    tool.finish()                                   # масштаба ещё нет — на бумаге
    assert tab.side.measure.result.text().endswith("мм")
    tool._ensure_snap(page)
    assert pump(app, until=lambda: pending)
    deliver, data = pending.pop()
    deliver(data)
    assert page.pid in tool.vps
    want = f"{300 * 25.4 / 72 * 0.5:.2f} м".replace(".", ",")
    assert tab.side.measure.result.text() == want
    texts = [it.text() for it in tool.done[-1]["items"] if isinstance(it, QGraphicsSimpleTextItem)]
    assert texts == [want]


def test_ui_stamp_click_does_not_repeat_after_place_or_esc(ui, fx, tmp_path):
    """После постановки — режим «Выбор», повторный клик и Esc+клик не ставят вторую печать."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    from pdfmaster.core import images
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    view = tab.view
    png = images.to_png(images.remove_background(images.open_image(open(fx["stamp"], "rb").read())))
    it = ctx.library.add(png, "stamp", width_pt=113.4)
    ctx.libraryChanged.emit()
    win.set_mode("stamp")
    tab._pick_asset(it["id"])
    page = view.items_by_pid[tab.model.pages[0]["id"]]
    view.ensureVisible(page.mapRectToScene(page.boundingRect()).adjusted(0, 400, 0, 0), 0, 0)
    pump(app, 0.2)
    vp = view.mapFromScene(page.mapToScene(QPointF(300, 600)))
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, vp)
    pump(app, 0.2)
    assert len(tab.model.page_objs(page.pid)) == 1
    assert tab.mode == "select" and tab.picked_asset() is None
    assert win.a_modes["select"].isChecked()
    QTest.keyClick(view.viewport(), Qt.Key_Escape)
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, vp + type(vp)(0, 80))
    pump(app, 0.2)
    assert len(tab.model.page_objs(page.pid)) == 1
    # Esc в «Подписи» без постановки — выход в «Выбор», образец сброшен
    win.set_mode("stamp")
    tab._pick_asset(it["id"])
    QTest.keyClick(view.viewport(), Qt.Key_Escape)
    pump(app, 0.1)
    assert tab.mode == "select" and tab.picked_asset() is None


def test_ui_fit_zoom_settles_for_single_landscape_page(ui, tmp_path):
    """Один альбомный лист A3 «по ширине»: масштаб не должен качаться из-за полосы прокрутки
    (лист мигал и оставался пустым), а лист — отрисовываться при любом размере окна."""
    app, ctx, win = ui
    (tmp_path / "src").mkdir()
    src = tmp_path / "src" / "profile_a3.pdf"
    d = fitz.open()
    p = d.new_page(width=1190.55, height=841.89)
    p.insert_text((80, 80), "Продольный профиль", fontname="helv", fontsize=14)
    p.draw_rect(fitz.Rect(40, 40, 1150, 800))
    d.save(src)
    tab, _ = open_copy(app, win, str(src), tmp_path)
    view = tab.view
    view.set_fit("width")
    zooms = []
    view.zoomChanged.connect(zooms.append)
    try:
        for h in range(560, 1000, 7):
            win.resize(1400, h)
            pump(app, 0.12)
            zooms.clear()
            pump(app, 0.25)
            assert len(zooms) <= 1, f"масштаб качается при высоте окна {h}: {zooms[:6]}"
            assert all(it.base is not None for it, _ in view.visible_pages(0))
    finally:
        view.zoomChanged.disconnect(zooms.append)
        win.resize(1400, 900)
        tab.model.mark_saved()
        win.close_tab(win.tabs.indexOf(tab))


def test_close_releases_sources_and_cancels_pending_search(ui, fx, tmp_path):
    app, ctx, win = ui
    tab, _ = open_copy(app, win, fx["pages"], tmp_path)
    sid = tab.model.main
    assert sid in ctx.service._sources
    tab.open_search()
    tab.search("Лист")
    tab.close_search()
    pump(app)
    assert not tab._search["flat"]
    win.close_tab(win.tabs.indexOf(tab))
    pump(app)
    assert sid not in ctx.service._sources
    assert all(sid not in p.sids for p in ctx.service._procs)


def test_optimized_copy_does_not_save_or_replace_source(ui, fx, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["pages"], tmp_path)
    tab.model.rotate_pages([tab.model.pages[0]["id"]])
    answers = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    for opts in ({"clean": True}, {"phone_scans": True}):
        tab._save_to(path, extra={"optimize": opts}, done_cb=answers.append)
    assert answers == [False, False]
    target = tmp_path / "copy.pdf"
    tab._save_to(str(target), extra={"optimize": {"phone_scans": True}}, done_cb=answers.append)
    assert not tab.can_close()
    assert pump(app, until=lambda: len(answers) == 3)
    assert answers[-1] and tab.model.dirty and tab.model.path == path
    with fitz.open(target) as copy:
        assert copy[0].rotation == 90
    with fitz.open(path) as original:
        assert original[0].rotation == 0


def test_optimizer_switch_profiles_and_close(ui, fx, tmp_path):
    from pdfmaster.ui.optimize_dialog import OptimizeDialog
    from pdfmaster.core import optimize
    app, _, win = ui
    tab, _ = open_copy(app, win, fx["act"], tmp_path)
    dlg = OptimizeDialog(tab, tab)
    dlg.show()
    assert dlg.options() == optimize.DEFAULT
    dlg.images.setChecked(False)
    assert not dlg.quality.isEnabled()
    dlg.preset.setCurrentIndex(dlg.preset.findData("phone_scans"))
    assert dlg.options() == {"phone_scans": True} and dlg.scroll.isHidden()
    dlg.preset.setCurrentIndex(dlg.preset.findData("print"))
    assert dlg.options()["dpi"] == 300 and dlg.quality.isEnabled()
    dlg.reject()
    dlg.deleteLater()
    win.close_tab(win.tabs.indexOf(tab))
    pump(app)


def test_print_cancel_before_worker_finishes(ui, fx, tmp_path, monkeypatch):
    from pdfmaster.ui import printing
    app, _, win = ui
    tab, _ = open_copy(app, win, fx["pages"], tmp_path)
    target = tmp_path / "canceled.pdf"
    jobs = []
    def accept(dialog):
        dialog.printer().setOutputFileName(str(target))
        return 1
    monkeypatch.setattr(printing.QPrintDialog, "exec", accept)
    monkeypatch.setattr(tab.service, "submit", lambda kind, args, **kw: jobs.append((args, kw)))
    printing.print_document(tab)
    assert tab._printing and not tab.can_close()
    tab.findChild(printing.QProgressDialog).cancel()
    args, job = jobs[0]
    job["callback"](None)
    assert not target.exists() and not os.path.exists(args[1]) and not tab._printing


def test_update_rejects_truncated_file(ui, tmp_path, monkeypatch):
    import hashlib
    import io
    import json

    from pdfmaster.ui import updates
    app, _, win = ui
    updater = updates.Updater(win)
    info = updates._release_info("v1.4.0")
    api = f"{updates.RELEASES_API}/tags/{info['tag']}"
    payload = b"x" * 256
    asset = {"name": info["name"], "digest": "sha256:" + hashlib.sha256(payload).hexdigest()}
    monkeypatch.setattr(updates.os.path, "expanduser", lambda _: str(tmp_path))
    warnings = []
    calls = []
    launched = []
    monkeypatch.setattr(updates.subprocess, "Popen", lambda *args: launched.append(args))
    monkeypatch.setattr(updates.os, "startfile", lambda *args: launched.append(args), raising=False)
    monkeypatch.setattr(updates.QMessageBox, "information", lambda *args: warnings.append(args))
    monkeypatch.setattr(updates.QMessageBox, "warning", lambda *args: warnings.append(args))
    monkeypatch.setattr(updates.QMessageBox, "exec", lambda box: warnings.append(box.text()))

    def truncated(req, **kwargs):
        calls.append(req.full_url)
        if req.full_url == api:
            response = io.BytesIO(json.dumps({"tag_name": info["tag"], "assets": [asset]}).encode())
            response.geturl = lambda: api
            return response
        response = io.BytesIO(payload[:5])
        response.headers = {"Content-Length": str(len(payload))}
        return response

    monkeypatch.setattr(updates.urllib.request, "urlopen", truncated)
    updater._download(info)
    assert pump(app, until=lambda: not updater.busy)
    assert calls == [api, info["url"]]
    assert len(warnings) == 1 and "не полностью" in warnings[0]
    assert not launched
    assert not list((tmp_path / "Downloads").iterdir())


def test_about_menu_shows_version(ui):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QLabel
    from pdfmaster.version import version
    app, _, win = ui
    found = []

    def inspect():
        dialog = app.activeModalWidget()
        if dialog:
            found.extend(w.text() for w in dialog.findChildren(QLabel))
            dialog.reject()

    assert win.a_about.menuRole() == QAction.AboutRole
    QTimer.singleShot(50, inspect)
    win.a_about.trigger()
    assert any("PDFMaster" in s and version() in s for s in found)


def test_scan_profile_automatic_and_manual(ui, tmp_path):
    import io
    from PIL import Image
    from pdfmaster.ui.optimize_dialog import OptimizeDialog
    from pdfmaster.core import optimize
    app, _, win = ui
    jpg = io.BytesIO()
    Image.new("RGB", (1600, 2300), "blue").save(jpg, "JPEG")
    path = tmp_path / "scans.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=1600, height=2300)
        page.insert_image(page.rect, stream=jpg.getvalue())
        doc.save(path)
    win.open_paths([str(path)])
    tab = win.tab()
    dlg = OptimizeDialog(tab, tab)
    dlg.show()
    assert pump(app, until=dlg.save_button.isEnabled)
    assert dlg.scan_count == 1 and dlg.options() == {"phone_scans": True}
    assert dlg.scroll.isHidden()
    dlg.reject()
    dlg = OptimizeDialog(tab, tab)
    dlg.show()
    dlg.preset.setCurrentIndex(dlg.preset.findData("print"))
    assert pump(app, until=lambda: dlg.scan_count == 1)
    assert dlg.options()["dpi"] == 300
    dlg.more.click()
    dlg.gray.click()
    dlg.links.click()
    assert dlg.preset.currentData() == "custom"
    dlg.preset.setCurrentIndex(dlg.preset.findData("standard"))
    assert dlg.options() == optimize.DEFAULT
    dlg.reject()
    win.close_tab(win.tabs.indexOf(tab))


def test_organizer_menu_selection_and_panels(ui, fx, tmp_path):
    app, _, win = ui
    win.set_mode("select")
    if win.a_side.isChecked():
        win.a_side.trigger()
    tab, _ = open_copy(app, win, fx["pages"], tmp_path)
    assert tab.side.isHidden()
    win.set_mode("stamp")
    assert win.a_side.isChecked() and not tab.side.isHidden()
    win.show_organizer(True)
    win.a_selall.trigger()
    assert tab.organizer_shown()
    assert len(tab.organizer.grid.selected_pids()) == len(tab.model.pages)
    tab.organizer.grid.select_pids([tab.model.pages[1]["id"]])
    win.show_organizer(True)
    assert tab._insert_position() == 2
    win.a_find.trigger()
    assert not tab.organizer_shown() and not tab.searchbar.isHidden()
    tab.close_search()
    win.set_mode("select")
    win.close_tab(win.tabs.indexOf(tab))


def test_savings_rounding():
    from pdfmaster.ui.optimize_dialog import saving_summary
    assert "почти" in saving_summary(695, 694)
    assert "82 %" in saving_summary(72922690, 13021059)
    assert "5,6" in saving_summary(72922690, 13021059)
    assert "больше" in saving_summary(100, 160)


def test_updater_already_installed(ui, monkeypatch):
    from pdfmaster.ui import updates
    _, _, win = ui
    updater = updates.Updater(win)
    monkeypatch.setattr(updates, "version", lambda: "1.2.3")
    monkeypatch.setattr(updates, "installed_mac_version", lambda: "1.3.1")
    notices = []
    monkeypatch.setattr(updates.QMessageBox, "information", lambda *args: notices.append(args[-1]))
    updater._checked({"version": "1.3.1"}, None)
    assert "установлена 1.3.1" in notices[0] and "1.2.3" in notices[0]


def test_scan_edit_preview_copy_and_cancel(ui, tmp_path, monkeypatch):
    from PySide6.QtCore import QPointF, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from pdfmaster.ui.scan_dialog import ScanDialog
    from tests.test_scan import fixture
    app, _, win = ui
    source = tmp_path / "test-scan.pdf"
    model = fixture(source)
    raw = source.read_bytes()
    tab = win.add_tab(model)
    win.set_mode("scan")
    view = tab.view
    assert pump(app, until=lambda: all(it.base is not None for it, _ in view.visible_pages(0)))
    page = view.page_item_at_index(0)
    def pos(x, y):
        return view.mapFromScene(page.mapToScene(QPointF(x, y)))
    found = []
    def submit():
        dlg = app.activeModalWidget()
        if isinstance(dlg, ScanDialog):
            if dlg.info is None and not dlg.original.toolTip():
                return
            found.append((dlg.edit.text(), dlg.result.pixmap().isNull()))
            dlg.edit.setText("Номер 7")
            dlg.accept()
            if dlg.isVisible():
                dlg.reject()
    timer = QTimer()
    timer.timeout.connect(submit)
    timer.start(50)
    QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, pos(20, 40))
    QTest.mouseMove(view.viewport(), pos(112, 100))
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, pos(112, 100))
    timer.stop()
    assert found == [("12345", False)]
    assert tab._needs_scan_copy()
    tab.undo()
    assert not tab._needs_scan_copy()
    tab.redo()
    QTimer.singleShot(100, lambda: app.activeModalWidget().reject() if app.activeModalWidget() else None)
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, pos(42, 60))
    assert len(model.page_objs(page.pid)) == 1
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(source), ""))
    tab.save()
    assert model.dirty and source.read_bytes() == raw
    dest = tmp_path / "copy.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(dest), ""))
    tab.save()
    assert pump(app, until=lambda: not tab._saving)
    with fitz.open(dest) as doc:
        assert "Номер 7" in doc[0].get_text()
    assert not tab._needs_scan_copy() and source.read_bytes() == raw
    win.set_mode("select")
    win.close_tab(win.tabs.indexOf(tab))


def test_edit_routes_to_scan_and_escape_cancels_drag(ui, tmp_path):
    from PySide6.QtCore import Qt, QPointF
    from PySide6.QtTest import QTest
    from tests.test_scan import fixture
    app, _, win = ui
    model = fixture(tmp_path / "hidden.pdf")
    tab = win.add_tab(model)
    win.set_mode("edit")
    view = tab.view
    page = view.page_item_at_index(0)
    assert pump(app, until=lambda: tab.lines_cached(page.pid) is not None)
    a = view.mapFromScene(page.mapToScene(QPointF(41, 72)))
    b = view.mapFromScene(page.mapToScene(QPointF(83, 91)))
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, a)
    assert tab.mode == "scan" and not view.editing
    QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier, a)
    QTest.mouseMove(view.viewport(), b)
    QTest.keyClick(view, Qt.Key_Escape)
    assert view.rubber is None
    QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier, b)
    assert not model.dirty
    win.set_mode("select")
    win.close_tab(win.tabs.indexOf(tab))


def test_recovery_with_insert_and_undo(ui, fx, tmp_path):
    import json
    from pdfmaster.ui.recovery import restore
    app, _, win = ui
    tab, _ = open_copy(app, win, fx["act"], tmp_path)
    m = tab.model
    m.insert_blank(0)
    m.rotate_pages([m.pages[-1]["id"]])
    assert tab.draft.flush()
    path = tab.draft.directory
    copy = restore(path, json.loads((path / "draft.json").read_bytes()))
    assert copy.dirty and copy.path is None and len(copy.pages) == len(m.pages)
    assert copy.pages[-1]["rot"] == 90
    assert copy.main not in m.sources
    m.undo()
    m.undo()
    assert not path.exists()
    m.main_source.user_password = True
    m.insert_blank(0)
    assert not tab.draft.flush()
    assert tab.draft.directory is None
    m.undo()
    win.close_tab(win.tabs.indexOf(tab))


def test_preview_and_compare(ui, fx, tmp_path):
    from pdfmaster.ui.compare_dialog import PairDialog
    from pdfmaster.core.model import DocModel
    app, _, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    for dialog in (PairDialog(tab, tab, other=DocModel.open(path).main_source),
                   PairDialog(tab, tab, options={"target": 1000000})):
        dialog.show()
        assert pump(app, until=lambda dialog=dialog: len(dialog.pics) == 2)
        assert all(not pic.isNull() for pic in dialog.pics)
        dialog.zoom.setCurrentIndex(2)
        dialog.reject()
    win.close_tab(win.tabs.indexOf(tab))


def test_progress_does_not_dispatch_events_in_set_value(ui):
    from PySide6.QtCore import QTimer
    from pdfmaster.ui.progress import JobProgress
    app, _, win = ui
    progress = JobProgress(win, "Обновление", "Загрузка", True)
    progress.show()
    pump(app, .03)
    events = []
    QTimer.singleShot(0, lambda: events.append(1))
    for pos in range(20):
        progress.update_progress(pos, 20)
    assert not events
    progress.reject()
    pump(app, .03)
    assert events == [1] and not progress.isVisible()


def test_scan_review_long_lines_and_tiny_type(ui, tmp_path):
    from pdfmaster.ui.scan_dialog import ScanDialog
    from tests.test_scan import fixture
    app, _, win = ui
    model = fixture(tmp_path / "review.pdf")
    tab = win.add_tab(model)
    dlg = ScanDialog(tab, tab.view.page_item_at_index(0), [20, 55, 360, 78])
    dlg.show()
    try:
        assert pump(app, until=lambda: dlg.info is not None)
        dlg.edit.setText("12345")
        assert pump(app, until=dlg.apply.isEnabled)
        assert dlg.zoom.isEnabled()
        dlg.zoom.click()
        pump(app, .08)
        assert dlg.pan.isVisible()
        dlg.pan.setValue(710)
        assert dlg.original.pixmap().size() == dlg.result.pixmap().size()
        dlg._choose("123456")
        assert dlg.edit.text() == "123456"
        dlg.edit.undo()
        assert dlg.edit.text() == "12345"
        dlg.edit.setText("123456789" * 25)
        dlg.accept()
        assert dlg.confirm.isVisible() and not dlg.apply.isEnabled() and not model.assets
        dlg.confirm.click()
        assert dlg.apply.isEnabled()
        dlg.edit.clear()
        assert pump(app, until=lambda: dlg.result.pixmap().isNull())
        dlg.pan.setValue(100)
        assert dlg.result.pixmap().isNull() and not dlg.apply.isEnabled()
        assert not dlg.confirm.isChecked() and dlg.confirm.isHidden()
    finally:
        dlg.reject()
        win.close_tab(win.tabs.indexOf(tab))


def test_scan_choose_only_code_fragment(ui, tmp_path):
    from pdfmaster.ui.scan_dialog import ScanDialog
    from tests.test_scan import fixture
    app, _, win = ui
    tab = win.add_tab(fixture(tmp_path / "code.pdf"))
    dlg = ScanDialog(tab, tab.view.page_item_at_index(0), [20, 40, 112, 100])
    dlg.show()
    try:
        assert pump(app, until=lambda: dlg.info is not None)
        dlg.recognized = "АА-КОД-123 слово"
        dlg.edit.setText("АА-КОД-123 правка")
        dlg._choose_part(3, "КОД", "CODE")
        assert dlg.edit.text() == "АА-CODE-123 правка"
        dlg.edit.undo()
        assert dlg.edit.text() == "АА-КОД-123 правка"
        dlg.edit.setText("АА-КОДЫ-123 правка")
        dlg._choose_part(3, "КОД", "CODE")
        assert dlg.edit.text() == "АА-КОДЫ-123 правка"
    finally:
        dlg.reject()
        win.close_tab(win.tabs.indexOf(tab))
