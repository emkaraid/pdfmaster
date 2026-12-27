"""Жизненный цикл исходников, фрагментов скана и очереди отрисовки."""
import time

import pymupdf as fitz
import pytest
from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from pdfmaster.core.model import DocModel, blank_pdf, dump_png
from pdfmaster.render import service
from pdfmaster.render.worker import Worker


def document():
    return DocModel.from_bytes(blank_pdf(100, 100), "test.pdf")


def png(color):
    return dump_png(Image.new("RGB", (16, 16), color))


def scan(aid):
    return dict(t="scan", asset=aid, angle=0, selection=[10, 10, 90, 50], rect=[10, 10, 90, 50],
                ink=[.05, .2, .9, .8], fit={}, bounds=[0, 1], limit=1., align="left", percent=100,
                text="123")


def test_scan_branch_preserves_undo_and_shared_stamp():
    m = document()
    pid = m.pages[0]["id"]
    a = m.add_asset(png("red"))
    oid = m.add_obj(pid, scan(a))["id"]
    b = m.add_asset(png("green"))
    m.update_obj(oid, asset=b)
    c = m.add_asset(png("blue"))
    m.update_obj(oid, asset=c)
    m.mark_saved()
    assert m.undo()
    m.commit()  # пустая правка не отсекает повтор
    assert m.redo() and m.find_obj(oid)[1]["asset"] == c
    assert m.undo() and m.undo()
    assert set(m.assets) == {a, b, c}
    m.add_obj(pid, dict(t="image", asset=b))
    assert m.dirty and not m.can_redo()
    assert set(m.assets) == {a, b}
    assert m.undo() and m.redo()
    m.remove_obj(oid)
    m.reset_history(saved=False)
    assert set(m.assets) == {b} and m.dirty


def test_history_cap_prunes_exactly_after_last_reference():
    m = document()
    pid = m.pages[0]["id"]
    oid = m.add_obj(pid, scan(m.add_asset(b"0")))["id"]
    for i in range(1, 325):
        m.update_obj(oid, asset=m.add_asset(str(i).encode()))
    assert len(m._hist) == len(m._refs) == len(m.assets) == 300
    for i in reversed(range(25, 325)):
        assert m.assets[m.find_obj(oid)[1]["asset"]] == str(i).encode()
        assert m.undo() == (i > 25)
    for i in range(26, 325):
        assert m.redo()
        assert m.assets[m.find_obj(oid)[1]["asset"]] == str(i).encode()


def test_prune_inserted_pdf_preserves_main_and_redo():
    m = document()
    pid = m.pages[0]["id"]
    other = m.add_source(blank_pdf(30, 30), "extra.pdf")
    doc = m.sources[other].doc
    m.insert_source_pages(other, 1)
    assert m.undo() and not doc.is_closed
    assert m.redo() and m.src_page(m.pages[1]).rect.width == 30
    assert m.undo()
    m.insert_blank(1)
    assert other not in m.sources and doc.is_closed
    m.delete_pages([pid])
    m.reset_history()
    assert not m.main_source.doc.is_closed and len(m.sources) == 2


def test_worker_releases_embedded_images_and_closes_evicted_documents():
    worker = Worker()
    worker.handle(("src", "s", "test.pdf", blank_pdf(100, 100), None))
    worker._page_dl("s", 0, [], [])
    worker.baked.cap = 2
    docs = []
    for color in ("red", "green", "blue"):
        worker.handle(("asset", color, png(color)))
        worker._page_dl("s", 0, [scan(color)], [])
        docs.append(next(reversed(worker.baked.values()))[0])
    assert docs[0].is_closed
    worker.handle(("release", [], ["green"]))
    assert docs[1].is_closed and not docs[2].is_closed
    assert "green" not in worker.assets
    assert len(worker.dls) == len(worker.baked) == 1
    worker.handle(("release", ["s"], ["red", "blue"]))
    assert docs[2].is_closed and not worker.dls and not worker.baked
    assert not worker.assets and not worker.sources


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def renderer(app):
    pool = service.RenderService(workers=1)
    try:
        yield pool
    finally:
        pool.shutdown()
        assert not pool._procs[0].proc.is_alive()
        assert not pool._procs[0].thread.is_alive()


def wait_for(predicate):
    deadline = time.monotonic() + 10
    while not predicate() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.005)
    assert predicate()


def test_queued_scan_render_and_save_survive_branch(renderer, tmp_path):
    m = document()
    pid = m.pages[0]["id"]
    aid = m.add_asset(png("red"))
    obj = m.add_obj(pid, scan(aid))
    renderer.sync_tab(1, m)
    results, errors = [], []
    target = tmp_path / "queued.pdf"
    renderer.submit("ping", ())  # до обработки событий процесс занят
    renderer.submit("render", (m.main, 0, 0, [obj], [], 1., None), [m.main], [aid],
                    callback=results.append, errback=errors.append)
    renderer.submit("save", (m.job_state(), str(target), {}, None), [m.main], [aid],
                    callback=results.append, errback=errors.append)
    obj["asset"] = "changed"
    assert m.undo()
    m.rotate_pages([pid])
    renderer.sync_tab(1, m)
    assert aid not in m.assets and aid in renderer._assets
    wait_for(lambda: len(results) + len(errors) == 2)
    assert not errors
    assert results[0][-1][3*2020:3*2021] == b"\xff\x00\x00"
    with fitz.open(target) as doc:
        assert "123" in doc[0].get_text()
        assert doc[0].get_pixmap().pixel(20, 20) == (255, 0, 0)
    assert aid not in renderer._assets and aid not in renderer._procs[0].aids


def test_cancel_replace_and_reregister(renderer):
    renderer.submit("ping", ())
    for i in range(160):
        aid = str(i)
        renderer.add_asset(aid, b"data")
        renderer.submit("ping", (), aids=[aid], key="replace", callback=lambda _: None)
        renderer.release([], [aid])
    assert set(renderer._assets) == {"159"}
    assert len(renderer._heap) <= 66
    renderer.cancel("replace")
    assert not renderer._assets and not renderer._cbs
    renderer.add_asset("same", b"x")
    renderer.submit("ping", (), aids=["same"])
    renderer.release([], ["same"])
    renderer.add_asset("same", b"x")
    wait_for(lambda: not renderer._procs[0].busy)
    assert renderer._assets == {"same": b"x"}
    renderer.release([], ["same"])
    assert not renderer._procs[0].aids


def test_worker_budget_resends_images(renderer, monkeypatch):
    monkeypatch.setattr(service, "WORKER_ASSET_BYTES", 1)
    m = document()
    aid = m.add_asset(png("red"))
    obj = m.add_obj(m.pages[0]["id"], scan(aid))
    renderer.sync_tab(1, m)
    results, errors = [], []
    for _ in range(2):
        renderer.submit("render", (m.main, 0, 0, [obj], [], 1., None), [m.main], [aid],
                        callback=results.append, errback=errors.append)
        wait_for(lambda: not renderer._procs[0].busy)
        assert not errors and not renderer._procs[0].aids
        assert aid in renderer._assets
    assert len(results) == 2 and results[0][-1] == results[1][-1]


def test_worker_registration_error_does_not_finish_next_job(renderer):
    renderer.add_source("bad", "bad.pdf", b"broken", None)
    results, errors = [], []
    renderer.submit("lines", ("bad", 0), ["bad"], errback=errors.append)
    rid = renderer.submit("ping", (), callback=results.append)
    wait_for(lambda: bool(results))
    assert len(errors) == 1 and results == [("pong", rid)]
    assert "bad" not in renderer._procs[0].sids
    renderer.add_source("bad", "good.pdf", blank_pdf(100, 100), None)
    renderer.submit("lines", ("bad", 0), ["bad"], callback=results.append, errback=errors.append)
    wait_for(lambda: len(results) + len(errors) == 3)
    assert results[-1][0] == "lines"


def test_send_failure_restarts_and_drains_queue(renderer, monkeypatch):
    old = renderer._procs[0]
    results, errors = [], []
    renderer.submit("ping", ())
    renderer.submit("ping", (), errback=errors.append)
    rid = renderer.submit("ping", (), callback=results.append)

    def broken(msg):
        raise BrokenPipeError()

    monkeypatch.setattr(old, "send", broken)
    wait_for(lambda: bool(results))
    assert len(errors) == 1 and results == [("pong", rid)]
    assert renderer._procs[0].idx != old.idx and not old.proc.is_alive()


def test_shared_tabs_and_decoded_cache(app, renderer, monkeypatch):
    from pdfmaster.ui import doc_tab, main_window
    monkeypatch.setattr(main_window, "RenderService", lambda: renderer)
    monkeypatch.setattr(doc_tab, "IMAGE_CACHE_BYTES", 16 * 16 * 4)
    win = main_window.MainWindow(main_window.AppContext())
    first, second = [win.add_tab(document()) for _ in range(2)]
    try:
        for tab in (first, second):
            m = tab.model
            aid = m.add_asset(png("red"))
            m.add_obj(m.pages[0]["id"], scan(aid))
            assert tab.asset_image(aid).width() == 16
            assert m.undo()
        first.model.rotate_pages([first.model.pages[0]["id"]])
        assert aid not in first._assets_q and aid in renderer._assets
        assert second.model.redo()
        other = second.model.add_asset(png("blue"))
        second.model.add_obj(second.model.pages[0]["id"], scan(other))
        assert second.asset_image(other).width() == 16 and aid not in second._assets_q
        assert second.asset_image(aid).pixelColor(0, 0).red() == 255
        first.view.schedule_render()
        win._drop_tab(0)
        assert not first.view._render_timer.isActive()
        assert aid in renderer._assets
        win._drop_tab(0)
        wait_for(lambda: not renderer._assets and not renderer._sources)
        assert not renderer._tabs and not second._assets_q
    finally:
        while win.tabs.count():
            win._drop_tab(0)
        win.hide()
        win.deleteLater()
        # В тесте нет app.exec(): processEvents() не гарантирует доставку DeferredDelete.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not any(isValid(widget) for widget in (win, first, second))


def test_worker_death_keeps_queued_source_after_undo(renderer, monkeypatch):
    m = document()
    sid = m.add_source(blank_pdf(25, 30), "extra.pdf")
    m.insert_source_pages(sid, 1)
    renderer.sync_tab(1, m)
    results, errors = [], []
    old = renderer._procs[0]
    # Имитируем зависшую задачу без гонки между ответом pong и завершением процесса.
    monkeypatch.setattr(old, "send", lambda msg: None)
    renderer.submit("ping", ())
    renderer.submit("render", (sid, 0, 0, [], [], 1., None), [sid],
                    callback=results.append, errback=errors.append)
    assert m.undo()
    m.rotate_pages([m.pages[0]["id"]])
    renderer.sync_tab(1, m)
    assert sid not in m.sources and sid in renderer._sources
    old.proc.terminate()
    wait_for(lambda: bool(results or errors))
    assert not errors and results[0][2:4] == (25, 30)
    assert renderer._procs[0].idx != old.idx
    assert sid not in renderer._sources and sid not in renderer._procs[0].sids


def test_history_eviction_while_busy_and_late_message(renderer):
    m = document()
    pid = m.pages[0]["id"]
    aid = m.add_asset(png("blue"))
    obj = m.add_obj(pid, scan(aid))
    renderer.sync_tab(1, m)
    results = []
    rid = renderer.submit("render", (m.main, 0, 0, [obj], [], 1., None), [m.main], [aid],
                          callback=results.append)
    proc = renderer._procs[0]
    renderer._on_arrived(proc.idx, ("error", -1, "late"))
    assert proc.busy["rid"] == rid
    m.remove_obj(obj["id"])
    for _ in range(299):
        m.rotate_pages([pid])
    renderer.sync_tab(1, m)
    assert aid not in m.assets and aid in renderer._assets
    wait_for(lambda: bool(results))
    assert aid not in proc.aids and aid not in renderer._assets


def test_missing_stamp_fails_before_save(renderer, tmp_path):
    m = document()
    m.add_obj(m.pages[0]["id"], dict(t="image", asset="missing", cx=30, cy=30, w=15, h=15))
    renderer.sync_tab(1, m)
    errors = []
    path = tmp_path / "output.pdf"
    renderer.submit("save", (m.job_state(), str(path), {}, None), errback=errors.append)
    assert errors and not path.exists()


def test_worker_count_memory_tiers():
    from pdfmaster.render.budget import worker_count
    assert worker_count(12, 8 * 1024**3) == 1
    assert worker_count(2, 16 * 1024**3) == 1
    assert worker_count(12, 32 * 1024**3) == 2


def test_thumbnail_memory_bounded(app, monkeypatch):
    from PySide6.QtGui import QPixmap
    from pdfmaster.ui import thumbs
    monkeypatch.setattr(thumbs, "THUMB_BYTES", 800)
    view = thumbs.ThumbPanel(None)
    try:
        for i in range(50):
            view._remember(i, str(i), QPixmap(10, 10))
        assert list(view._pix) == [48, 49]
    finally:
        view.deleteLater()


def test_last_source_purges_worker_cache(monkeypatch):
    import pdfmaster.render.worker as worker
    events = []
    monkeypatch.setattr(worker.fitz.TOOLS, "store_shrink", events.append)
    w = worker.Worker()
    w.handle(("src", "sid", "test.pdf", blank_pdf(100, 100), None))
    w.handle(("render", 1, "sid", 0, 0, [], [], 1, None))
    assert w.dls
    w.handle(("release", ["sid"], []))
    assert not w.dls and not w.sources and events == [100]


def test_large_source_shared_between_render_jobs(app, monkeypatch):
    monkeypatch.setattr(service, "LARGE_PDF", 1)
    pool = service.RenderService(workers=2)
    try:
        pool.add_source("big", "big.pdf", blank_pdf(100, 100), None)
        done = []
        for _ in range(6):
            pool.submit("render", ("big", 0, 0, [], [], 1., None), sids=["big"], callback=done.append)
        wait_for(lambda: len(done) == 6)
        assert len(pool._procs) == 1
        pool.submit("ping", (), callback=done.append)
        pool.submit("ping", (), callback=done.append)
        wait_for(lambda: len(done) == 8)
        assert len(pool._procs) == 2
    finally:
        pool.shutdown()


def test_worker_shutdown_uses_normal_exit(app):
    pool = service.RenderService(workers=1)
    result = []
    pool.submit("ping", (), callback=result.append)
    try:
        wait_for(lambda: result)
    finally:
        pool.shutdown()
    assert pool._procs[0].proc.exitcode == 0
