"""Вкладка документа: модель + просмотр + миниатюры + панель свойств."""
from __future__ import annotations

import os
from collections import OrderedDict

from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QSplitter, QToolButton, QVBoxLayout,
                               QWidget)

from ..core import bake, fileguard, images, ops
from ..core.model import DocModel, NeedPassword, WrongPassword
from ..core.textlines import color_int_to_rgb, rgb_to_hex
from ..render.budget import ECONOMY
from . import icons
from .dialogs import SignatureDialog, SplitDialog, StampImportDialog, message_filename
from .page_view import PageView
from .side_panel import SidePanel
from .thumbs import ThumbPanel

PDF_FILTER = "PDF (*.pdf)"
IMAGE_CACHE_BYTES = (16 if ECONOMY else 64) * 1024**2
LINE_CACHE_SIZE = 24 if ECONOMY else 96
OPEN_FILTER = "Все файлы — PDF распознаётся по содержимому (*);;PDF и картинки (*.pdf *.jpg *.jpeg *.png *.heic *.heif *.tif *.tiff);;PDF (*.pdf)"


def ask_password(parent, name: str, wrong: bool = False) -> str | None:
    text, ok = QInputDialog.getText(parent, "Пароль", ("Неверный пароль. " if wrong else "") +
                                    f"Файл «{name}» защищён паролем на открытие.\nВведите пароль:",
                                    QLineEdit.Password)
    return text if ok else None


def open_model(parent, path: str) -> DocModel | None:
    pw = None
    wrong = False
    while True:
        try:
            return DocModel.open(path, password=pw)
        except NeedPassword:
            pass
        except WrongPassword:
            wrong = True
        pw = ask_password(parent, os.path.basename(path), wrong)
        if pw is None:
            return None


class Banner(QFrame):
    def __init__(self, text: str, kind: str = "warn"):
        super().__init__()
        bg = {"warn": "#fff4d6", "info": "#e5efff"}[kind]
        self.setStyleSheet(f"QFrame {{ background: {bg}; border-bottom: 1px solid rgba(0,0,0,0.08); }}"
                           "QLabel { color: #3a3226; background: transparent; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 6, 6)
        lb = QLabel(text)
        lb.setWordWrap(True)
        lay.addWidget(lb, 1)
        x = QToolButton()
        x.setIcon(icons.icon("close"))
        x.setAutoRaise(True)
        x.clicked.connect(self.hide)
        lay.addWidget(x)


class SearchBar(QFrame):
    def __init__(self, tab: "DocTab"):
        super().__init__()
        self.tab = tab
        self.setObjectName("searchBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 6, 4)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Найти в документе")
        self.edit.setClearButtonEnabled(True)
        self.edit.setAccessibleName("Поиск по документу")
        self.edit.returnPressed.connect(self._enter)
        self.edit.textChanged.connect(tab.reset_search)
        self.count = QLabel("")
        self.count.setMinimumWidth(90)
        prev = QToolButton()
        prev.setIcon(icons.icon("up"))
        prev.setToolTip("Предыдущее (⇧⌘G)")
        prev.clicked.connect(lambda: tab.search_step(-1))
        nxt = QToolButton()
        nxt.setIcon(icons.icon("down"))
        nxt.setToolTip("Следующее (⌘G)")
        nxt.clicked.connect(lambda: tab.search_step(1))
        close = QToolButton()
        close.setIcon(icons.icon("close"))
        close.setAutoRaise(True)
        close.setToolTip("Закрыть поиск (Esc)")
        for button, label in ((prev, "Предыдущее совпадение"), (nxt, "Следующее совпадение"), (close, "Закрыть поиск")):
            button.setAccessibleName(label)
            button.setCursor(Qt.PointingHandCursor)
        close.clicked.connect(tab.close_search)
        lay.addWidget(QLabel("Поиск:"))
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.count)
        lay.addWidget(prev)
        lay.addWidget(nxt)
        lay.addWidget(close)
        self._last = ""

    def _enter(self) -> None:
        t = self.edit.text().strip()
        mods = QApplication.keyboardModifiers()
        if t and t == self._last:
            self.tab.search_step(-1 if mods & Qt.ShiftModifier else 1)
        else:
            self._last = t
            self.tab.search(t)

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Escape:
            self.tab.close_search()
            return
        super().keyPressEvent(e)


class DocTab(QWidget):
    titleChanged = Signal()
    stateChanged = Signal()          # undo/redo, режим, выделение — обновить кнопки
    toastRequested = Signal(str)
    pagesDeleted = Signal(int)

    def __init__(self, app_ctx, model: DocModel):
        super().__init__()
        self.ctx = app_ctx
        self.service = app_ctx.service
        self.library = app_ctx.library
        self.model = model
        self.dark = app_ctx.dark
        self.mode = "select"
        self.last_text_style = {"family": "serif", "size": 12.0, "bold": False, "italic": False, "color": "#000000"}
        self._lines = OrderedDict()
        self._lines_pending: set = set()
        self._assets_q: OrderedDict[str, QImage] = OrderedDict()
        self._image_bytes = 0
        self._picked: str | None = None
        self._search = {"query": "", "results": {}, "flat": [], "i": -1}
        self._restricted_ok = False
        self._saving = self._printing = False
        self.pending_save = None
        self.print_target = None
        self._register_sources()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.banners = QVBoxLayout()
        self.banners.setSpacing(0)
        root.addLayout(self.banners)
        self._refresh_search = QTimer(self, singleShot=True, interval=300)
        self._refresh_search.timeout.connect(lambda: self.search(self._search["query"], keep_pos=True))
        self.searchbar = SearchBar(self)
        self.searchbar.hide()
        root.addWidget(self.searchbar)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(1)
        self.thumbs = ThumbPanel(self)
        self.view = PageView(self)
        self.side = SidePanel()
        self.split.addWidget(self.thumbs)
        self.split.addWidget(self.view)
        self.split.addWidget(self.side)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        self.split.setStretchFactor(2, 0)
        self.split.setSizes([180, 900, 320])
        from PySide6.QtWidgets import QStackedWidget
        from .organizer import Organizer
        self.center = QStackedWidget()
        self.center.addWidget(self.split)
        self.organizer = Organizer(self)
        self.center.addWidget(self.organizer)
        root.addWidget(self.center, 1)

        src = model.main_source
        if src.restricted:
            self._add_banner("Файл защищён от изменений (есть ограничения без пароля на открытие). Править можно; "
                             "при сохранении ограничения будут сняты.")
        if src.user_password:
            self.banners.addWidget(Banner("Файл защищён паролем на открытие — при сохранении пароль сохранится.",
                                          "info"))
        if src.signed:
            self._add_banner("Документ подписан электронной подписью. После любых изменений подпись станет "
                             "недействительной.")

        # сигналы
        self.view.currentPageChanged.connect(self._on_current_page)
        self.view.selectionChanged.connect(self.update_props)
        self.view.editingChanged.connect(self.update_props)
        self.view.zoomChanged.connect(lambda *_: self.stateChanged.emit())
        self.thumbs.pageActivated.connect(self.view.go_to_page)
        self.thumbs.orderChanged.connect(self._on_thumb_order)
        self.thumbs.filesDropped.connect(self.insert_files)
        self.thumbs.contextAction.connect(self._thumb_action)
        self.thumbs.selectionPids.connect(lambda *_: self.update_props())
        sp = self.side
        sp.text.changed.connect(self._text_style_changed)
        sp.text.cancel.clicked.connect(lambda: self.view.finish_edit(False))
        sp.text.done.clicked.connect(lambda: self.view.finish_edit(True))
        sp.text.paragraph.connect(self.view.toggle_paragraph)
        sp.text.revert.connect(self.view.revert_edit)
        sp.stamps.importScan.connect(self.import_scan)
        sp.stamps.drawSignature.connect(self.draw_signature)
        sp.stamps.picked.connect(self._pick_asset)
        sp.stamps.removeItem.connect(self._remove_lib_item)
        sp.stamps.renameItem.connect(self._rename_lib_item)
        sp.stamps.rotateItem.connect(self._rotate_lib_item)
        sp.stamps.exportLib.connect(self._export_lib)
        sp.stamps.importLib.connect(self._import_lib)
        sp.stamps.toPages.connect(self.stamp_to_pages)
        sp.stamps.rotate.connect(self.rotate_selected_obj)
        sp.stamps.deleteObj.connect(self.view.delete_selected)
        sp.pages.action.connect(self._page_action)
        sp.guide.action.connect(self._page_action)
        sp.erase.whiteChanged.connect(self._erase_white)
        sp.erase.deleteObj.connect(self.view.delete_selected)
        from .measure_tool import MeasureTool
        self.measure = MeasureTool(self, sp.measure)
        self.view.zoomChanged.connect(lambda *_: self.measure.rebuild())
        self.ctx.libraryChanged.connect(self.refresh_library)
        model.listeners.append(self._model_changed)

        self.refresh_library()
        self.view.rebuild()
        self.thumbs.rebuild()
        self.thumbs.set_current(0)
        self.organizer.rebuild()
        self.update_props()
        QTimer.singleShot(0, self, self.view.apply_fit)

    def schedule_para_hint(self) -> None:
        if not hasattr(self, "_para_timer"):
            self._para_timer = QTimer(self, singleShot=True, interval=250, timeout=self._para_hint)
        self._para_timer.start()

    def _para_hint(self) -> None:
        """Сколько строк займёт абзац — предупреждаем, если он налезет на текст ниже."""
        sess = self.view.editing
        if sess is None or sess.kind != "para":
            return
        from ..core.bake import para_rows
        o = sess.obj
        text = sess.editor.toPlainText()
        ref = self.model.page_ref(sess.pid)
        try:
            rows, size = para_rows(self.model.src_page(ref), o["lines"], text, o.get("style"))
        except Exception:
            return
        n0 = len(o["lines"])
        st = o.get("style") or {}
        if st.get("fit") and rows <= n0:
            span = o["lines"][0]["spans"][o["lines"][0]["chars"][0][7]]
            base = float(st.get("size") or span["size"])
            self.side.text.set_hint(f"Помещается в {n0} стр.: кегль {size:g} вместо {base:g}." if size < base - 0.01
                                    else f"Строк: {rows} из {n0}.")
            self.view.set_editor_size(size)
        elif rows > n0:
            self.side.text.set_hint(f"Абзац стал длиннее: {rows} строк вместо {n0} — нижние строки наползут "
                                    f"на текст ниже. Сократите текст или включите «Уместить в прежние строки».",
                                    warn=True)
            self.view.set_editor_size(None)
        else:
            self.side.text.set_hint(f"Строк: {rows} из {n0}.")
            self.view.set_editor_size(None)

    def measure_click(self, page, lp, e) -> None:
        self.measure.click(page, lp, e)

    def measure_move(self, page, lp, e) -> None:
        self.measure.move(page, lp, e)

    def measure_finish(self) -> None:
        self.measure.finish()

    def show_organizer(self, on: bool) -> None:
        if on:
            if not self.view.finish_edit(True):
                return
            if not self.searchbar.isHidden():
                self.close_search()
            self.organizer.grid.select_pids([] if self.thumbs.isHidden() else self.thumbs.selected_pids())
            self.center.setCurrentWidget(self.organizer)
            self.organizer.grid.setFocus()
        else:
            self.thumbs.select_pids([] if self.thumbs.isHidden() else self.organizer.grid.selected_pids())
            self.center.setCurrentWidget(self.split)
            self.view.schedule_render()

    def organizer_shown(self) -> bool:
        return self.center.currentWidget() is self.organizer

    def target_pids_any(self) -> list[str]:
        if self.organizer_shown():
            return self.organizer.grid.selected_pids()
        return self.target_pids()

    def _add_banner(self, text: str) -> None:
        self.banners.addWidget(Banner(text, "warn"))

    # ------------------------------------------------------------ служебное

    def _register_sources(self) -> None:
        self.service.sync_tab(id(self), self.model)
        for aid in self._assets_q.keys() - self.model.assets.keys():
            self._image_bytes -= self._assets_q.pop(aid).sizeInBytes()
        for key in list(self._lines):
            if key[0] not in self.model.sources:
                del self._lines[key]

    def release_resources(self) -> None:
        self._refresh_search.stop()
        self.measure.close()
        self.view._render_timer.stop()
        self.model.listeners.remove(self._model_changed)
        self.model.listeners.remove(self.draft.schedule)
        self.service.sync_tab(id(self))
        self.thumbs._pix.clear()
        self.organizer.grid._pix.clear()
        for item in self.view.items_by_pid.values():
            item.tile = item.base = None
        self._lines.clear()
        self._lines_pending.clear()
        self._assets_q.clear()
        self._image_bytes = 0

    def toast(self, msg: str) -> None:
        self.toastRequested.emit(msg)

    def title(self) -> str:
        return self.model.name

    def asset_image(self, aid: str) -> QImage | None:
        img = self._assets_q.get(aid)
        if img is not None:
            self._assets_q.move_to_end(aid)
            return img
        png = self.model.assets.get(aid)
        if png is None:
            return None
        img = QImage.fromData(png)
        size = img.sizeInBytes()
        if 0 < size <= IMAGE_CACHE_BYTES:
            while self._image_bytes + size > IMAGE_CACHE_BYTES:
                self._image_bytes -= self._assets_q.popitem(last=False)[1].sizeInBytes()
            self._assets_q[aid] = img
            self._image_bytes += size
        return img

    def _model_changed(self) -> None:
        self._register_sources()
        self.titleChanged.emit()
        self.stateChanged.emit()

    def page_rendered(self, pid: str) -> None:
        pass

    # ------------------------------------------------------------ строки текста

    def _cache_lines(self, key, lines):
        self._lines_pending.discard(key)
        if key[0] in self.model.sources:
            self._lines[key] = lines
            if len(self._lines) > LINE_CACHE_SIZE:
                self._lines.popitem(last=False)

    def lines_cached(self, pid: str):
        ref = self.model.page_ref(pid)
        if ref is None:
            return None
        key = (ref["src"], ref["idx"])
        if key in self._lines:
            self._lines.move_to_end(key)
            return self._lines[key]
        return None

    def prefetch_lines(self, pids) -> None:
        for pid in pids:
            ref = self.model.page_ref(pid)
            if ref is None:
                continue
            k = (ref["src"], ref["idx"])
            if k in self._lines or k in self._lines_pending:
                continue
            self._lines_pending.add(k)

            def done(res, k=k):
                self._cache_lines(k, res[2])

            def fail(msg, k=k):
                self._cache_lines(k, [])

            self.service.submit("lines", k, sids=[k[0]], priority=-5, callback=done, errback=fail)

    def view_lines(self, pid: str):
        """Строки листа такими, как он виден (с правками) — для выделения текста."""
        ref = self.model.page_ref(pid)
        if ref is None:
            return None
        objs = [o for o in self.model.page_objs(pid) if o.get("t") in ("edit", "text", "erase", "scan")]
        if not objs:
            lc = self.lines_cached(pid)
            if lc is None:
                self.prefetch_lines([pid])
            return lc
        import hashlib
        import json
        k = (ref["src"], ref["idx"], hashlib.sha1(json.dumps(objs, sort_keys=True, ensure_ascii=False)
                                                  .encode()).hexdigest())
        if k in self._lines:
            self._lines.move_to_end(k)
            return self._lines[k]
        if k not in self._lines_pending:
            self._lines_pending.add(k)

            def done(res, k=k):
                self._cache_lines(k, res[2])

            def fail(msg, k=k):
                self._cache_lines(k, [])

            self.service.submit("lines", (ref["src"], ref["idx"], objs), sids=[ref["src"]], priority=-5,
                                aids=[o["asset"] for o in objs if "asset" in o], callback=done, errback=fail)
        return None

    # ------------------------------------------------------------ изменения модели

    def after_change(self, pages=None, structure: bool = False, quiet: bool = False) -> None:
        if structure:
            self.view.rebuild()
            self.measure.rebuild(structure=True)
            self.thumbs.rebuild()
            self.thumbs.set_current(self.view.current_page())
            self.organizer.rebuild()
        else:
            self.view.refresh_pages(pages)
            self.thumbs.refresh()
            self.organizer.grid.refresh()
        if self._search["query"] and not quiet:
            self._refresh_search.start()
        self.update_props()
        self.titleChanged.emit()
        self.stateChanged.emit()

    def undo(self) -> None:
        ed = self.view.editing
        if ed is not None and ed.editor is not None:
            if ed.editor.document().isUndoAvailable():
                ed.editor.document().undo()
                return
            if not self.view.finish_edit(True):
                return
        before = [(p["id"], p["rot"]) for p in self.model.pages]
        if self.model.undo():
            after = [(p["id"], p["rot"]) for p in self.model.pages]
            self.view.select(None)
            self.after_change(structure=before != after)

    def redo(self) -> None:
        ed = self.view.editing
        if ed is not None and ed.editor is not None:
            if ed.editor.document().isRedoAvailable():
                ed.editor.document().redo()
            return
        before = [(p["id"], p["rot"]) for p in self.model.pages]
        if self.model.redo():
            after = [(p["id"], p["rot"]) for p in self.model.pages]
            self.view.select(None)
            self.after_change(structure=before != after)

    # ------------------------------------------------------------ режимы и панель

    def set_mode(self, mode: str) -> None:
        if self.view.editing is not None and not self.view.finish_edit(True):
            return
        if self.mode == "measure" and mode != "measure":
            self.measure.cancel()
        self.mode = mode
        self.view.set_mode(mode)
        if mode != "stamp" and self._picked is not None:
            # вышли из «Подписи» — выбранный образец сбрасываем, чтобы клик по листу ничего не ставил
            self._picked = None
            lib = self.side.stamps.lib
            lib.blockSignals(True)
            lib.clearSelection()
            lib.blockSignals(False)
        self.update_props()
        self.stateChanged.emit()

    def update_props(self) -> None:
        self._update_props()
        self.stateChanged.emit()

    def _update_props(self) -> None:
        sp = self.side
        sess = self.view.editing
        sp.text.edit_buttons.setVisible(sess is not None)
        if sess is not None:
            o = sess.obj
            if sess.kind == "text":
                sp.text.load(kind="text", family=o.get("family", "serif"), size=float(o.get("size", 12)),
                             bold=bool(o.get("bold")), italic=bool(o.get("italic")), color=o.get("color", "#000000"))
            else:
                ln = o["lines"][0]
                span = ln["spans"][ln["chars"][0][7]]
                st = o.get("style") or {}
                from ..core import fonts as F
                hint = ""
                if o.get("para"):
                    hint = "Текст переносится по ширине абзаца."
                sp.text.load(kind="para" if o.get("para") else "line", family=st.get("family", "orig"),
                             fit=bool(st.get("fit")),
                             size=float(st.get("size") or span["size"]),
                             bold=bool(st.get("bold", F.guess_bold(span["font"], span["flags"]))),
                             italic=bool(st.get("italic", F.guess_italic(span["font"], span["flags"]))),
                             color=st.get("color") or rgb_to_hex(color_int_to_rgb(span["color"])),
                             doc_font=span["font"], hint=hint)
            sp.show_page("text")
            if o.get("para"):
                self.schedule_para_hint()
            return
        pid, o = self.view.selected_obj()
        if o is not None and o["t"] == "image":
            sp.stamps.show_obj(o)
            sp.show_page("stamps")
            return
        if o is not None and o["t"] == "text":
            sp.text.load(kind="text", family=o.get("family", "serif"), size=float(o.get("size", 12)),
                         bold=bool(o.get("bold")), italic=bool(o.get("italic")), color=o.get("color", "#000000"))
            sp.show_page("text")
            return
        if o is not None and o["t"] == "erase":
            sp.erase.show_obj(o)
            sp.show_page("erase")
            return
        if self.mode == "edit":
            sp.show_page("guide")
        elif self.mode == "scan":
            sp.show_page("scan")
        elif self.mode == "measure":
            sp.show_page("measure")
            self.measure.show_scale(self.view.page_item_at_index(self.view.current_page()))
        elif self.mode == "stamp":
            sp.stamps.show_obj(None)
            sp.show_page("stamps")
        elif self.mode == "erase":
            sp.erase.show_obj(None, self.erase_white_default)
            sp.show_page("erase")
        elif self.mode == "addtext":
            st = self.last_text_style
            sp.text.load(kind="text", family=st["family"], size=st["size"], bold=st["bold"], italic=st["italic"],
                         color=st["color"])
            sp.show_page("text")
        else:
            self._page_info(self.view.current_page())
            sp.show_page("pages")

    def scan_dialog(self, page, rect, existing=None):
        from .scan_dialog import ScanDialog
        dlg = ScanDialog(self, page, rect, existing)
        result = dlg.exec()
        dlg.deleteLater()
        if not result:
            return
        if result == 2 and existing:
            self.model.remove_obj(existing["id"])
        elif existing:
            existing.update(dlg.obj)
            self.model.commit()
        else:
            self.model.add_obj(page.pid, dlg.obj)
        self.after_change(pages=[page.pid])
        self.view.setFocus()
        self.toast("Исходный фрагмент восстановлен" if result == 2 else "Скан исправлен. Отменить — ⌘Z")

    def _text_style_changed(self, ch: dict) -> None:
        if self.view.editing is not None:
            self.view.apply_style_to_edit(**ch)
            if self.view.editing.kind == "text":
                self.last_text_style.update({k: v for k, v in ch.items() if k in self.last_text_style})
            return
        pid, o = self.view.selected_obj()
        if o is not None and o["t"] == "text":
            page = self.model.src_page(self.view.items_by_pid[pid].ref)
            if not bake.fits_sheet(page, dict(o, **ch)):
                self.toast("Текст не помещается на листе. Уменьшите размер или переместите надпись")
                self.update_props()
                return
            o.update(ch)
            self.last_text_style.update({k: v for k, v in ch.items() if k in self.last_text_style})
            self.model.commit()
            self.after_change(pages=[pid])
            return
        self.last_text_style.update({k: v for k, v in ch.items() if k in self.last_text_style})

    erase_white_default = True

    def _erase_white(self, on: bool) -> None:
        pid, o = self.view.selected_obj()
        if o is None or o["t"] != "erase":
            self.erase_white_default = on  # настройка для новых рамок
            return
        if o is not None and o["t"] == "erase":
            o["white"] = on
            self.model.commit()
            self.after_change(pages=[pid])

    def _page_info(self, i):
        selected = [] if self.thumbs.isHidden() else self.thumbs.selected_pids()
        total = len(self.model.pages)
        meta = ""
        if len(selected) == 1:
            i = self.model.page_index(selected[0])
        if len(selected) <= 1 and 0 <= i < total:
            w, h = self.model.display_size(self.model.pages[i])
            size = ops.page_format(w, h)
            dims = f"{round(w * 25.4 / 72)} × {round(h * 25.4 / 72)} мм"
            meta = f"{size}   ·   {dims}" if size.startswith("A") else dims
        self.side.pages.set_info(len(selected), i, total, meta)

    def _on_current_page(self, i: int) -> None:
        self.thumbs.set_current(i)
        if self.mode == "measure":
            self.measure.show_scale(self.view.page_item_at_index(i))
        if self.mode == "edit":
            self.prefetch_lines([it.pid for it, _ in self.view.visible_pages()])
        if self.side.stack.currentWidget() is self.side.pages:
            self._page_info(i)
        self.stateChanged.emit()

    # ------------------------------------------------------------ листы

    def target_pids(self) -> list[str]:
        sel = [] if self.thumbs.isHidden() else self.thumbs.selected_pids()
        if sel:
            return sel
        i = self.view.current_page()
        return [self.model.pages[i]["id"]] if 0 <= i < len(self.model.pages) else []

    def rotate_pages(self, pids, delta: int = 90) -> None:
        if self.view.editing is not None and not self.view.finish_edit(True):
            return
        if not pids:
            return
        self.model.rotate_pages(pids, delta)
        self.after_change(structure=True)

    def delete_pages(self, pids) -> None:
        if self.view.editing is not None and not self.view.finish_edit(True):
            return
        if not pids:
            return
        if len(pids) >= len(self.model.pages):
            QMessageBox.information(self, "Удаление листов", "Нельзя удалить все листы документа.")
            return
        self.model.delete_pages(pids)
        self.thumbs.clearSelection()
        self.after_change(structure=True)
        self.pagesDeleted.emit(len(pids))

    def _insert_position(self):
        if self.organizer_shown():
            pids = self.organizer.grid.selected_pids()
            if pids:
                return max(self.model.page_index(pid) for pid in pids) + 1
            return len(self.model.pages)
        return self.view.current_page() + 1

    def insert_blank(self, at: int | None = None) -> None:
        if self.view.editing is not None and not self.view.finish_edit(True):
            return
        if at is None:
            at = self._insert_position()
        like = self.model.pages[max(0, min(at - 1, len(self.model.pages) - 1))]["id"] if self.model.pages else None
        pid = self.model.insert_blank(at, like_pid=like)
        self.after_change(structure=True)
        self.view.go_to_page(self.model.page_index(pid))

    def insert_files_dialog(self, at: int | None = None) -> None:
        if at is None:
            at = self._insert_position()
        paths, _ = QFileDialog.getOpenFileNames(self, "Вставить PDF или картинки", self.ctx.last_dir(), OPEN_FILTER)
        if paths:
            self.ctx.set_last_dir(paths[0])
            self.insert_files(paths, at)

    def insert_files(self, paths: list[str], at: int) -> None:
        if self.view.editing is not None and not self.view.finish_edit(True):
            return
        n = 0
        first = None
        for p in paths:
            if os.path.isdir(p):
                continue
            try:
                try:
                    sid = self.model.add_file_source(p)
                except NeedPassword:
                    pw = ask_password(self, os.path.basename(p))
                    if pw is None:
                        continue
                    sid = self.model.add_file_source(p, password=pw)
            except Exception as e:
                QMessageBox.warning(self, "Не получилось добавить файл", f"{os.path.basename(p)}:\n{e}")
                continue
            new = self.model.insert_source_pages(sid, at, commit=False)
            first = first or new[0]
            at += len(new)
            n += len(new)
        if n:
            self.model.commit()
            self.after_change(structure=True)
            self.view.go_to_page(self.model.page_index(first))
            self.toast(f"Добавлено листов: {n}")

    def _on_thumb_order(self, order: list) -> None:
        if not self.view.finish_edit(True):
            self.thumbs.refresh()
            return
        if order != [p["id"] for p in self.model.pages]:
            self.model.set_order(order)
            self.after_change(structure=True)

    def _thumb_action(self, act: str, pids: list) -> None:
        if act == "rot":
            self.rotate_pages(pids, 90)
        elif act == "rotl":
            self.rotate_pages(pids, 270)
        elif act == "delete":
            self.delete_pages(pids)
        elif act == "extract":
            self.extract(pids)
        elif act == "blank_before":
            self.insert_blank(self.model.page_index(pids[0]))
        elif act == "blank_after":
            self.insert_blank(self.model.page_index(pids[-1]) + 1)
        elif act == "insert_after":
            self.insert_files_dialog(self.model.page_index(pids[-1]) + 1)

    def _page_action(self, act: str) -> None:
        pids = self.target_pids()
        if act == "rot":
            self.rotate_pages(pids, 90)
        elif act == "rotl":
            self.rotate_pages(pids, 270)
        elif act == "blank":
            self.insert_blank()
        elif act == "insert":
            self.insert_files_dialog()
        elif act == "extract":
            self.extract(pids)
        elif act == "split":
            self.split_doc()
        elif act == "delete":
            self.delete_pages(pids)
        elif act == "print":
            from .printing import print_document
            print_document(self)
        elif act in ("scan", "addtext"):
            self.ctx.request_mode(act)
        elif act == "organize":
            self.ctx.request_organizer(True)
        elif act == "compare":
            from .compare_dialog import compare_dialog
            compare_dialog(self)
        elif act in ("ocr", "deskew"):
            from .sheet_tools import process_dialog
            process_dialog(self, act)
        elif act == "optimize":
            self.optimize_dialog()

    # ------------------------------------------------------------ подписи и печати

    def refresh_library(self) -> None:
        items = self.library.items()
        if self._picked and not any(i["id"] == self._picked for i in items):
            self._picked = None

        def icon_for(it):
            pm = QPixmap(self.library.path(it["id"]))
            canvas = QPixmap(208, 140)
            canvas.fill(Qt.transparent)
            p = QPainter(canvas)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.setRenderHint(QPainter.Antialiasing)
            if not pm.isNull():
                k = min(196 / pm.width(), 128 / pm.height())
                w, h = pm.width() * k, pm.height() * k
                p.drawPixmap(int((208 - w) / 2), int((140 - h) / 2), int(w), int(h), pm)
            p.end()
            return QIcon(canvas)

        self.side.stamps.set_items(items, icon_for, self._picked)

    def _pick_asset(self, iid) -> None:
        self._picked = iid
        if iid and self.mode != "stamp":
            self.ctx.request_mode("stamp")
        if iid:
            self.toast("Кликните на лист, куда поставить")

    def picked_asset(self):
        return self._picked

    def _rotate_lib_item(self, iid: str, deg: int) -> None:
        self.library.rotate(iid, deg)
        self.ctx.libraryChanged.emit()
        self.toast("Образец повёрнут — так он и будет ставиться")

    def _export_lib(self) -> None:
        if not self.library.items():
            self.toast("Библиотека пуста")
            return
        start = os.path.join(os.path.expanduser("~/Desktop"), "Подписи и печати.zip")
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт подписей и печатей", start, "Архив (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        n = self.library.export_zip(path)
        self.toast(f"Сохранено образцов: {n}. На другом компьютере: «Подпись» → «Импорт…»")

    def _import_lib(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт подписей и печатей", os.path.expanduser("~/Desktop"),
                                              "Архив (*.zip)")
        if not path:
            return
        try:
            n = self.library.import_zip(path)
        except Exception as e:
            QMessageBox.warning(self, "Импорт", f"Не получилось прочитать файл:\n{e}")
            return
        self.ctx.libraryChanged.emit()
        self.toast(f"Добавлено образцов: {n}" if n else "Все образцы из файла уже есть в библиотеке")

    def _rename_lib_item(self, iid: str) -> None:
        it = next((i for i in self.library.items() if i["id"] == iid), None)
        if it is None:
            return
        name, ok = QInputDialog.getText(self, "Переименовать", "Название образца:", text=it.get("name", ""))
        if ok and name.strip():
            self.library.update(iid, name=name.strip())
            self.ctx.libraryChanged.emit()

    def _remove_lib_item(self, iid: str) -> None:
        if QMessageBox.question(self, "Библиотека", "Убрать этот образец из библиотеки? В уже сохранённых "
                                "документах он останется.") == QMessageBox.Yes:
            self.library.remove(iid)
            self.ctx.libraryChanged.emit()

    def _asset_from_library(self, iid: str) -> str:
        png = self.library.png(iid)
        aid = self.model.add_asset(png)
        self.service.add_asset(aid, png)
        return aid

    def place_stamp(self, page, lp: QPointF) -> None:
        iid = self._picked
        it = next((i for i in self.library.items() if i["id"] == iid), None)
        if it is None:
            return
        aid = self._asset_from_library(iid)
        img = self.asset_image(aid)
        aspect = img.height() / max(1, img.width())
        w = it.get("width_pt")
        if not w:  # размер неизвестен: печать 40 мм по большей стороне, подпись 42 мм в ширину
            w = (113.4 if aspect <= 1 else 113.4 / aspect) if it.get("kind") == "stamp" else 120.0
        h = w * aspect
        cx, cy = page.to_unrot(lp)
        o = self.model.add_obj(page.pid, {"t": "image", "asset": aid, "cx": cx, "cy": cy, "w": w, "h": h,
                                          "angle": self.model.upright_angle(page.ref)})
        # после постановки — сразу «Выбор»: печать выделена, её можно двигать;
        # следующий клик по листу уже не ставит вторую (для повтора — снова выбрать образец)
        self.after_change(pages=[page.pid])
        self.ctx.request_mode("select")
        self.view.select(o["id"])
        self.toast("Поставлено. Потяните, чтобы сдвинуть; угол — размер, кружок сверху — поворот")

    def stamp_to_pages(self, which: str) -> None:
        pid, o = self.view.selected_obj()
        if o is None or o["t"] != "image":
            return
        src_page = self.view.items_by_pid[pid]
        c = src_page.to_disp(o["cx"], o["cy"])
        fx, fy = c.x() / src_page.w, c.y() / src_page.h
        disp_ang = src_page.disp_angle(o.get("angle", 0))
        targets = [p["id"] for p in self.model.pages] if which == "all" else self.thumbs.selected_pids()
        if not targets:
            self.toast("Выберите листы в колонке миниатюр (⌘-клик), затем нажмите ещё раз")
            return
        n = 0
        for tp in targets:
            if tp == pid:
                continue
            page = self.view.items_by_pid[tp]
            cx, cy = page.to_unrot(QPointF(fx * page.w, fy * page.h))
            self.model.add_obj(tp, {"t": "image", "asset": o["asset"], "cx": cx, "cy": cy, "w": o["w"], "h": o["h"],
                                    "angle": (disp_ang - page.total_rot) % 360}, commit=False)
            n += 1
        self.model.commit()
        self.after_change(pages=targets)
        self.toast(f"Поставлено ещё на {n} лист(ов)")

    def rotate_selected_obj(self, deg: int) -> None:
        pid, o = self.view.selected_obj()
        if o is None or o["t"] != "image":
            return
        o["angle"] = (o.get("angle", 0) + deg) % 360
        self.model.commit()
        self.after_change(pages=[pid])

    def import_scan(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Скан подписи или печати", self.ctx.last_dir(),
                                              "Картинки и PDF (*.jpg *.jpeg *.png *.heic *.heif *.tif *.tiff *.pdf)")
        if not path:
            return
        self.ctx.set_last_dir(path)
        self.import_scan_file(path)

    def import_scan_file(self, path: str) -> None:
        try:
            data = open(path, "rb").read()
            dlg = StampImportDialog(data, os.path.basename(path), self)
        except Exception as e:
            QMessageBox.warning(self, "Не получилось открыть картинку", str(e))
            return
        accepted = dlg.exec()
        dlg.deleteLater()
        if accepted and dlg.result is not None:
            png = images.to_png(dlg.result)
            it = self.library.add(png, dlg.kind(), name=os.path.splitext(os.path.basename(path))[0],
                                  width_pt=dlg.width_pt())
            self._picked = it["id"]
            self.ctx.libraryChanged.emit()
            self.ctx.request_mode("stamp")
            self.toast("Добавлено в библиотеку. Кликните на лист, куда поставить")

    def draw_signature(self) -> None:
        dlg = SignatureDialog(self)
        accepted = dlg.exec()
        dlg.deleteLater()
        if accepted:
            img = dlg.pad.image()
            if img is None:
                return
            # нарисованная подпись: 45 мм по ширине
            it = self.library.add(images.to_png(img), "signature", width_pt=127.0)
            self._picked = it["id"]
            self.ctx.libraryChanged.emit()
            self.ctx.request_mode("stamp")
            self.toast("Подпись добавлена. Кликните на лист, куда поставить")

    # ------------------------------------------------------------ поиск

    def open_search(self) -> None:
        if self.organizer_shown():
            self.ctx.request_organizer(False)
        self.searchbar.show()
        self.searchbar.edit.setFocus()
        self.searchbar.edit.selectAll()

    def reset_search(self) -> None:
        self.service.cancel(("search", id(self)))
        self._refresh_search.stop()
        self.searchbar.count.clear()
        self.searchbar._last = ""
        self._search = {"query": "", "results": {}, "flat": [], "i": -1}
        self.view.show_search({}, None)

    def close_search(self) -> None:
        self.reset_search()
        self.searchbar.hide()
        self.view.setFocus()

    def search(self, query: str, keep_pos: bool = False) -> None:
        self._refresh_search.stop()
        if not query:
            self.close_search()
            return
        prev = self._search.get("flat", [])[self._search.get("i", -1)] if keep_pos and self._search.get("flat") else None
        self.service.cancel(("search", id(self)))
        self._search["query"] = query
        self.searchbar._last = query
        items = []
        for ref in self.model.pages:
            objs = [o for o in self.model.page_objs(ref["id"]) if o.get("t") != "image"]
            items.append((ref["id"], ref["src"], ref["idx"], objs))
        self.searchbar.count.setText("ищу…")

        def done(res):
            results = {pid: quads for pid, quads in res[2]}
            flat = [(pid, i) for pid in [p["id"] for p in self.model.pages] for i in range(len(results.get(pid, [])))]
            cur = self.view.current_page()
            start = 0
            if prev in flat:
                start = flat.index(prev)
            else:
                for k, (pid, _) in enumerate(flat):
                    if self.model.page_index(pid) >= cur:
                        start = k
                        break
            self._search.update(results=results, flat=flat, i=start if flat else -1)
            self._show_search()

        def fail(msg):
            self.searchbar.count.setText("ошибка")

        sids = sorted({r["src"] for r in self.model.pages})
        aids = {o["asset"] for *_, objs in items for o in objs if "asset" in o}
        self.service.submit("search", (items, query), sids=sids, aids=aids, priority=-3, key=("search", id(self)),
                            callback=done, errback=fail)

    def _show_search(self) -> None:
        s = self._search
        n = len(s["flat"])
        self.searchbar.count.setText(f"{s['i'] + 1} из {n}" if n else "не найдено")
        cur = s["flat"][s["i"]] if n else None
        if cur:
            self.thumbs.clearSelection()
        self.view.show_search(s["results"], cur)

    def search_step(self, d: int) -> None:
        if self.searchbar.isHidden() or self.organizer_shown():
            self.open_search()
        s = self._search
        if not s["flat"]:
            if self.searchbar.edit.text().strip():
                self.search(self.searchbar.edit.text().strip())
            return
        s["i"] = (s["i"] + d) % len(s["flat"])
        self._show_search()

    # ------------------------------------------------------------ сохранение

    def _confirm_restrictions(self) -> bool:
        if not self.model.main_source.restricted or self._restricted_ok:
            return True
        r = QMessageBox.question(self, "Файл защищён от изменений",
                                 "У файла есть ограничения на изменение (без пароля на открытие).\n"
                                 "Чтобы сохранить правки, программа снимет эти ограничения. Продолжить?",
                                 QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Yes)
        if r == QMessageBox.Yes:
            self._restricted_ok = True
            return True
        return False

    def save(self, done_cb=None) -> None:
        if self.view.editing is not None:
            if not self.view.finish_edit(True):
                return
        if not self.model.path or self._needs_scan_copy():
            self.save_as(done_cb)
            return
        if not self._confirm_restrictions():
            return
        self._save_to(self.model.path, done_cb=done_cb)

    def _has_scan_changes(self):
        return any(o["t"] == "scan" and self.model.page_ref(pid) is not None
                   for pid, items in self.model.objs.items() for o in items)

    def _needs_scan_copy(self):
        if not self._has_scan_changes():
            return False
        src = self.model.main_source.path
        path = self.model.path
        return bool(src and path and (src == path or
                    (os.path.exists(path) and os.path.exists(src) and os.path.samefile(src, path))))

    def save_as(self, done_cb=None, suggest_copy=False) -> None:
        if self.view.editing is not None:
            if not self.view.finish_edit(True):
                if done_cb:
                    done_cb(False)
                return
        if not self._confirm_restrictions():
            if done_cb:
                done_cb(False)
            return
        start = self.model.path or os.path.join(self.ctx.last_dir(), self.model.name)
        if self._needs_scan_copy():
            start = os.path.splitext(start)[0] + " — исправлено.pdf"
        elif suggest_copy:
            start = os.path.splitext(start)[0] + " — копия.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить как", start, PDF_FILTER)
        if not path:
            # Конфликт может прийти уже во время ожидания сохранения при закрытии.
            if done_cb:
                done_cb(False)
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        self.ctx.set_last_dir(path)

        self._save_to(path, done_cb=done_cb, as_new=True)

    def _conflict_choice(self, path):
        box = QMessageBox(self)
        box.setWindowTitle("Сохранение PDF")
        box.setIcon(QMessageBox.Warning)
        name = message_filename(box, os.path.basename(path))
        present = os.path.isfile(path)
        if present:
            box.setText(f"Файл «{name}» изменился на диске.")
            box.setInformativeText("Сохраните копию, чтобы оставить обе версии. "
                                   "«Заменить» запишет ваши правки поверх версии на диске.")
        else:
            box.setText(f"Файл «{name}» не найден в исходной папке.")
            box.setInformativeText("Сохраните правки в новом файле или создайте PDF заново на прежнем месте.")
        copy = box.addButton("Сохранить копию…", QMessageBox.AcceptRole)
        choices = {copy: "copy"}
        if present:
            choices[box.addButton("Открыть с диска", QMessageBox.ActionRole)] = "reload"
        replace = box.addButton("Заменить" if present else "Создать заново", QMessageBox.DestructiveRole)
        choices[replace] = "replace"
        cancel = box.addButton("Отмена", QMessageBox.RejectRole)
        box.setEscapeButton(cancel)
        box.setDefaultButton(copy)
        box.exec()
        choice = choices.get(box.clickedButton(), "cancel")
        box.deleteLater()
        return choice

    def _conflict(self, path, done_cb, current):
        try:
            revision = fileguard.revision(path)
        except OSError as exc:
            QMessageBox.warning(self, "Не удалось проверить файл", str(exc))
            if done_cb:
                done_cb(False)
            return
        choice = self._conflict_choice(path) if current else "cancel"
        if not current:
            QMessageBox.warning(self, "Сохранение отменено",
                                "Пока готовилась копия, файл назначения изменился. Выберите другое имя.")
        if choice == "replace":
            self._save_to(path, done_cb=done_cb, override=revision)
            return
        if choice == "copy":
            self.save_as(done_cb, suggest_copy=True)
            return
        if choice == "reload" and QMessageBox.question(
                self, "Перечитать файл?", "Несохранённые изменения в этой вкладке будут потеряны.",
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel) == QMessageBox.Yes:
            window = self.window()
            try:
                model = open_model(window, path)
                if model is not None:
                    index = window.tabs.indexOf(self)
                    window.add_tab(model)
                    window._drop_tab(index)
                    window.tabs.tabBar().moveTab(window.tabs.currentIndex(), index)
            except Exception as exc:
                QMessageBox.warning(window, "Не удалось перечитать файл", str(exc))
        if done_cb:
            done_cb(False)

    def _save_to(self, path: str, page_ids=None, done_cb=None, as_new=False, quiet=False, extra=None,
                 report_info=False, override=...) -> None:
        if self._saving:
            if done_cb:
                done_cb(False)
            return
        opts = {"compress": self.ctx.compress_mode(),
                "pristine": self.model.is_pristine() and not as_new and path == self.model.path}
        if extra:
            opts.update(extra)
            opts["compress"] = "none"
        if self._has_scan_changes() or opts.get("sheets") or opts.get("optimize"):
            if any(fileguard.same_file(path, src.path) for src in self.model.sources.values()):
                QMessageBox.warning(self, "Сохранение копии", "Выберите другое имя для копии. Оригинал останется без изменений.")
                if done_cb:
                    done_cb(False)
                return
        if page_ids is not None or opts.get("optimize") or opts.get("sheets"):
            opts["pristine"] = False
            if fileguard.same_file(path, self.model.path):
                QMessageBox.warning(self, "Сохранение копии", "Выберите другое имя, чтобы сохранить исходный файл.")
                if done_cb:
                    done_cb(False)
                return
        window = self.window()
        for tab in getattr(window, "tabs_list", lambda: [])():
            if (fileguard.same_file(tab.print_target, path) or
                    (tab is not self and (fileguard.same_file(tab.model.path, path)
                                          or fileguard.same_file(tab.pending_save, path)))):
                QMessageBox.warning(self, "Файл занят", "Этот файл открыт или сохраняется в другой вкладке. "
                                    "Выберите другое имя или закройте ту вкладку.")
                if done_cb:
                    done_cb(False)
                return
        current = fileguard.same_file(path, self.model.path)
        try:
            revision = fileguard.revision(path)
        except OSError as exc:
            QMessageBox.warning(self, "Не удалось проверить файл", str(exc))
            if done_cb:
                done_cb(False)
            return
        if current:
            if override is ...:
                changed = fileguard.needs_confirmation(self.model.disk_revision, revision, self.model.disk_digest)
            else:
                # Замена разрешена только для той версии, которую подтвердил пользователь.
                changed = revision != override
            if changed:
                self._conflict(path, done_cb, True)
                return
        if os.path.islink(path):
            path = os.path.realpath(path)
        guard = {"revision": revision}
        if current and override is ...:
            guard["digest"] = self.model.disk_digest
        if revision and self.ctx.settings.value("save/backup", True, type=bool):
            guard["backup"] = str(fileguard.backup_path(path))
        opts["guard"] = guard
        self._saving = True
        self.pending_save = path
        scans = opts.get("optimize", {}).get("phone_scans") or opts.get("optimize", {}).get("target")
        progress = "Сжимаю сканы в JPEG 2000…" if scans else "Сохраняю…"
        if opts.get("sheets"):
            progress = "Обрабатываю сканы…"
        from .progress import JobProgress
        prog = JobProgress(self, "Сохранение", progress)
        QTimer.singleShot(400, prog, prog.show)

        def show_progress(pos, total):
            action = "Обрабатываю лист" if opts.get("sheets") else "Сжимаю изображение"
            prog.update_progress(pos-1, total, f"{action} {pos} из {total}…")

        state = self.model.job_state()
        saved_snapshot = self.model.history_snapshot()
        aids = list(self.model.assets)

        def done(res):
            self._saving = False
            prog.hide()
            prog.deleteLater()
            self.pending_save = None
            if res[0] == "changed":
                self._conflict(path, done_cb, current)
                return
            info = res[2]
            if page_ids is None and not opts.get("optimize") and not opts.get("sheets"):
                if current or as_new:
                    self.model.disk_revision = info["disk_revision"]
                    self.model.disk_digest = info["disk_digest"]
                if as_new:
                    self.model.path = path
                    self.model.name = os.path.basename(path)
                    self.ctx.add_recent(path)
                    self.titleChanged.emit()
                self.model.mark_saved(saved_snapshot)
            if not quiet:
                kb = info["size"] / 1024
                self.toast(f"Сохранено: {os.path.basename(path)} — {info['pages']} л., "
                           f"{kb / 1024:.1f} МБ" if kb > 1024 else f"Сохранено: {os.path.basename(path)} — "
                           f"{info['pages']} л., {kb:.0f} КБ")
            if done_cb:
                if report_info:
                    done_cb(True, info)
                else:
                    done_cb(True)

        def fail(msg):
            self.pending_save = None
            self._saving = False
            prog.hide()
            prog.deleteLater()
            QMessageBox.critical(self, "Не получилось сохранить",
                                 f"Файл не изменён.\n\n{msg}")
            if done_cb:
                done_cb(False)

        sids = sorted({r["src"] for r in self.model.pages} | {self.model.main})
        self.service.submit("save", (state, path, opts, page_ids), sids=sids, aids=aids, priority=-100,
                            callback=done, errback=fail, progress=show_progress)

    def optimize_dialog(self) -> None:
        from .optimize_dialog import OptimizeDialog, show_result
        if self.view.editing is not None:
            if not self.view.finish_edit(True):
                return
        dlg = OptimizeDialog(self, self)
        accepted = dlg.exec()
        options = dlg.options()
        suggest_scans = bool(dlg.scan_count)
        before = dlg.original_size
        dlg.deleteLater()
        if not accepted or not self._confirm_restrictions():
            return
        base = os.path.splitext(self.model.name)[0]
        start = os.path.join(os.path.dirname(self.model.path or os.path.join(self.ctx.last_dir(), "x")),
                             f"{base} — сжато.pdf")
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить сжатую копию", start, PDF_FILTER)
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"

        def report(ok, info=None):
            if not ok:
                return
            if show_result(self, path, before, info, suggest_scans):
                self.window().open_paths([path])

        self._save_to(path, done_cb=report, report_info=True, as_new=True, quiet=True, extra={"optimize": options})

    def extract(self, pids) -> None:
        if self.view.editing is not None and not self.view.finish_edit(True):
            return
        if not pids:
            return
        base = os.path.splitext(self.model.name)[0]
        idxs = sorted(self.model.page_index(p) for p in pids)
        name = ops.part_name(base, idxs) if idxs == list(range(idxs[0], idxs[-1] + 1)) else f"{base}_листы.pdf"
        start = os.path.join(os.path.dirname(self.model.path or os.path.join(self.ctx.last_dir(), "x")), name)
        path, _ = QFileDialog.getSaveFileName(self, f"Извлечь листы ({len(pids)})", start, PDF_FILTER)
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        ordered = [p["id"] for p in self.model.pages if p["id"] in set(pids)]
        self._save_to(path, page_ids=ordered)

    def split_doc(self) -> None:
        if self.view.editing is not None and not self.view.finish_edit(True):
            return
        dlg = SplitDialog(len(self.model.pages), self)
        accepted = dlg.exec()
        parts = dlg.parts if accepted else []
        dlg.deleteLater()
        if not accepted:
            return
        folder = QFileDialog.getExistingDirectory(self, "Куда сохранить части",
                                                  os.path.dirname(self.model.path or "") or self.ctx.last_dir())
        if not folder:
            return
        base = os.path.splitext(self.model.name)[0]
        existing = [ops.part_name(base, p) for p in parts if os.path.exists(os.path.join(folder, ops.part_name(base, p)))]
        if existing and QMessageBox.question(self, "Разделить", f"Файлы уже существуют ({len(existing)}), "
                                             "заменить?") != QMessageBox.Yes:
            return

        def run(k=0):
            if k >= len(parts):
                self.toast(f"Готово файлов — {len(parts)}. Папка «{os.path.basename(folder)}»")
                return
            p = parts[k]
            self._save_to(os.path.join(folder, ops.part_name(base, p)),
                          page_ids=[self.model.pages[i]["id"] for i in p],
                          done_cb=lambda ok: run(k + 1) if ok else None, quiet=True)

        run(0)

    def can_close(self) -> bool:
        if self._printing:
            self.toast("Дождитесь окончания подготовки к печати")
            return False
        if self._saving:
            self.toast("Дождитесь окончания сохранения")
            return False
        if self.view.editing is not None:
            if not self.view.finish_edit(True):
                return False
        if not self.model.dirty:
            return True
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setText(f"Сохранить изменения в «{message_filename(box, self.model.name)}»?")
        box.setInformativeText("Если не сохранить, изменения пропадут.")
        sb = box.addButton("Сохранить", QMessageBox.AcceptRole)
        db = box.addButton("Не сохранять", QMessageBox.DestructiveRole)
        box.addButton("Отмена", QMessageBox.RejectRole)
        box.setDefaultButton(sb)
        box.exec()
        b = box.clickedButton()
        box.deleteLater()
        if b is db:
            return True
        if b is sb:
            result = []
            loop_done = []
            from PySide6.QtCore import QEventLoop
            loop = QEventLoop()

            def cb(ok):
                result.append(ok)
                loop_done.append(1)
                loop.quit()

            self.save(done_cb=cb)
            if not loop_done and self._saving:
                loop.exec()
            elif not loop_done:
                return False  # отменили диалог «Сохранить как»
            return bool(result and result[0] and not self.model.dirty)
        return False
