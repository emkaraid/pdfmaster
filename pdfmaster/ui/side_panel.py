"""Правая панель: свойства текста, библиотека подписей и печатей, листы."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFrame, QGridLayout,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
                               QSizePolicy, QStackedLayout, QToolButton, QVBoxLayout, QWidget)

from ..core import fonts as F
from . import icons, platform_text

PRESET_COLORS = ["#000000", "#1a3fa3", "#c0262d", "#1d7a35"]


def _title(text: str) -> QLabel:
    """Заголовок раздела панели (стиль — в ui/theme.py, role=title)."""
    lb = QLabel(text)
    lb.setProperty("role", "title")
    return lb


class _WrapLabel(QLabel):
    """Многострочная подсказка: высота по ширине, чтобы панель не сжимала её поверх кнопок
    (в панели с прокруткой Qt иначе учитывает только однострочную минимальную высоту)."""

    def _fit(self) -> None:
        h = self.heightForWidth(self.width()) if self.text() else 0
        if h >= 0 and h != self.minimumHeight():
            self.setMinimumHeight(max(0, h))

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit()


def _hint(text: str) -> QLabel:
    lb = _WrapLabel(text)
    lb.setWordWrap(True)
    lb.setProperty("role", "hint")
    return lb


def _section(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setWordWrap(True)
    lb.setProperty("role", "section")
    return lb


def _line() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setStyleSheet("color: palette(midlight);")
    return f


class ColorButton(QToolButton):
    """Кружок цвета; выбранный обведён кольцом фирменного цвета."""

    def __init__(self, color: str, parent=None):
        super().__init__(parent)
        self.color = color
        self.selected = False
        self.setFixedSize(28, 28)
        self.setAutoRaise(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("QToolButton { border: none; background: transparent; }")
        self._paint()

    def set_color(self, c: str) -> None:
        self.color = c
        self._paint()

    def set_selected(self, on: bool) -> None:
        self.selected = on
        self._paint()

    def _paint(self) -> None:
        from .theme import color as tcolor
        pm = QPixmap(56, 56)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        if self.selected:
            p.setPen(QPen(tcolor("accent"), 2.0))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(14, 14), 12, 12)
        p.setPen(QPen(QColor(0, 0, 0, 40), 1))
        p.setBrush(QColor(self.color))
        p.drawEllipse(QPointF(14, 14), 8.5, 8.5)
        p.end()
        self.setIcon(QIcon(pm))
        self.setIconSize(QSize(28, 28))


class TextProps(QWidget):
    """Свойства правки текста/нового текста."""
    changed = Signal(dict)
    paragraph = Signal()
    revert = Signal()

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.title = _title("Текст")
        lay.addWidget(self.title)
        self.hint = _hint("")
        lay.addWidget(self.hint)
        g = QGridLayout()
        g.addWidget(QLabel("Шрифт"), 0, 0)
        self.family = QComboBox()
        g.addWidget(self.family, 0, 1, 1, 3)
        g.addWidget(QLabel("Размер"), 1, 0)
        srow = QHBoxLayout()
        srow.setSpacing(6)
        self.size = QDoubleSpinBox()
        self.size.setRange(3, 300)
        self.size.setDecimals(1)
        self.size.setSingleStep(0.5)
        self.size.setSuffix(" пт")
        self.size.setKeyboardTracking(False)
        self.size.setMinimumWidth(92)
        srow.addWidget(self.size)
        srow.addSpacing(6)
        self.bold = QToolButton()
        self.bold.setText("Ж")
        self.bold.setCheckable(True)
        self.bold.setProperty("toggle", True)
        f = self.bold.font()
        f.setBold(True)
        self.bold.setFont(f)
        self.bold.setToolTip("Жирный")
        self.italic = QToolButton()
        self.italic.setText("К")
        self.italic.setCheckable(True)
        self.italic.setProperty("toggle", True)
        f = self.italic.font()
        f.setItalic(True)
        self.italic.setFont(f)
        self.italic.setToolTip("Курсив")
        srow.addWidget(self.bold)
        srow.addWidget(self.italic)
        srow.addStretch(1)
        g.addLayout(srow, 1, 1, 1, 3)
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(QLabel("Цвет"))
        self.color_btns = []
        for c in PRESET_COLORS:
            b = ColorButton(c)
            b.setToolTip({"#000000": "Чёрный", "#1a3fa3": "Синий", "#c0262d": "Красный",
                          "#1d7a35": "Зелёный"}.get(c, c))
            b.clicked.connect(lambda _=False, c=c: self._set_color(c))
            row.addWidget(b)
            self.color_btns.append(b)
        self.custom_btn = ColorButton("#888888")
        self.custom_btn.setToolTip("Другой цвет…")
        self.custom_btn.setVisible(False)
        self.custom_btn.clicked.connect(self._pick_color)
        row.addWidget(self.custom_btn)
        self.more = QToolButton()
        self.more.setText("Ещё…")
        self.more.setAccessibleName("Выбрать другой цвет")
        self.more.setProperty("chip", True)
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.setToolTip("Выбрать любой цвет")
        self.more.clicked.connect(self._pick_color)
        row.addWidget(self.more)
        row.addStretch(1)
        g.addLayout(row, 2, 0, 1, 4)
        g.setColumnStretch(1, 1)
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(10)
        lay.addLayout(g)
        self._color = "#000000"
        self.fit = QCheckBox("Уместить в прежние строки")
        self.fit.setToolTip("Если новый текст длиннее, кегль уменьшается (до 70 %), чтобы абзац не наползал на "
                            "следующий текст")
        self.fit.toggled.connect(lambda v: None if self._loading else self.changed.emit({"fit": v}))
        lay.addWidget(self.fit)
        self.para_btn = QPushButton(icons.icon("paragraph"), "Править абзац целиком")
        self.para_btn.setToolTip("Текст будет заново перенесён по ширине абзаца")
        self.para_btn.clicked.connect(self.paragraph.emit)
        lay.addWidget(self.para_btn)
        self.revert_btn = QPushButton("Вернуть исходный текст")
        self.revert_btn.clicked.connect(self.revert.emit)
        lay.addWidget(self.revert_btn)
        self.edit_buttons = QWidget()
        row = QHBoxLayout(self.edit_buttons)
        row.setContentsMargins(0, 3, 0, 0)
        self.cancel = QPushButton("Отменить ввод")
        self.done = QPushButton("Готово")
        self.done.setProperty("primary", True)
        row.addWidget(self.cancel)
        row.addWidget(self.done)
        lay.addWidget(self.edit_buttons)
        self.edit_buttons.hide()
        self.keys = _hint("Enter или Esc — готово")
        lay.addWidget(self.keys)
        lay.addStretch(1)
        self._loading = False
        self.family.currentIndexChanged.connect(lambda *_: self._emit("family"))
        self.size.valueChanged.connect(lambda *_: self._emit("size"))
        self.bold.toggled.connect(lambda *_: self._emit("bold"))
        self.italic.toggled.connect(lambda *_: self._emit("italic"))

    def load(self, *, kind: str, family: str, size: float, bold: bool, italic: bool, color: str,
             doc_font: str = "", hint: str = "", fit: bool = False) -> None:
        self._loading = True
        self.fit.setVisible(kind == "para")
        self.fit.setChecked(fit)
        self.family.clear()
        self.family.setToolTip("")
        if kind != "text":
            self.family.addItem("Как в документе", "orig")
            self.family.setItemData(0, f"Шрифт документа: {F.clean_font_name(doc_font)}", Qt.ToolTipRole)
            self.family.setToolTip(f"Шрифт документа: {F.clean_font_name(doc_font)}")
        for k in F.FAMILY_ORDER:
            self.family.addItem(F.FAMILIES[k][0], k)
        i = self.family.findData(family)
        self.family.setCurrentIndex(max(0, i))
        self.size.setValue(size)
        self.bold.setChecked(bold)
        self.italic.setChecked(italic)
        self._show_color(color)
        self.title.setText({"line": "Правка строки", "para": "Правка абзаца", "text": "Новый текст"}.get(kind, "Текст"))
        self.para_btn.setVisible(kind == "line")
        self.revert_btn.setVisible(kind in ("line", "para"))
        self.keys.setText("Enter или Esc — готово" if kind == "line" else
                          "Enter — новая строка. ⌘Enter или Esc — готово.")
        self.hint.setText(hint)
        self.hint.setVisible(bool(hint))
        self._loading = False

    def set_hint(self, text: str, warn: bool = False) -> None:
        self.hint.setText(text)
        self.hint.setStyleSheet("color: #c0262d; font-size: 11px;" if warn else "")
        self.hint.setVisible(bool(text))

    def _show_color(self, c: str) -> None:
        self._color = c.lower()
        known = False
        for b in self.color_btns:
            on = b.color.lower() == self._color
            known = known or on
            b.set_selected(on)
        self.custom_btn.setVisible(not known)
        if not known:
            self.custom_btn.set_color(c)
            self.custom_btn.set_selected(True)

    def _set_color(self, c: str) -> None:
        self._show_color(c)
        if not self._loading:
            self.changed.emit({"color": c})

    def _pick_color(self) -> None:
        c = QColorDialog.getColor(QColor(self._color), self, "Цвет текста")
        if c.isValid():
            self._set_color(c.name())

    def _emit(self, what: str) -> None:
        if self._loading:
            return
        if what == "family":
            self.changed.emit({"family": self.family.currentData()})
        elif what == "size":
            self.changed.emit({"size": round(self.size.value(), 2)})
        elif what == "bold":
            self.changed.emit({"bold": self.bold.isChecked()})
        elif what == "italic":
            self.changed.emit({"italic": self.italic.isChecked()})


class StampPanel(QWidget):
    """Библиотека подписей и печатей + действия с выбранной на листе."""
    importScan = Signal()
    drawSignature = Signal()
    picked = Signal(object)          # id элемента библиотеки или None
    removeItem = Signal(str)
    renameItem = Signal(str)
    rotateItem = Signal(str, int)
    exportLib = Signal()
    importLib = Signal()
    toPages = Signal(str)            # "all" | "selected"
    rotate = Signal(int)
    deleteObj = Signal()

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_title("Подписи и печати"))
        lay.addWidget(_hint("Выберите образец и нажмите на лист. Для второй вставки выберите образец ещё раз."))
        b1 = QPushButton(icons.icon("stamp"), "Из изображения или PDF…")
        b1.setToolTip("JPG, PNG, HEIC или PDF; фон удаляется автоматически")
        b1.clicked.connect(self.importScan.emit)
        b2 = QPushButton(icons.icon("sign"), "Нарисовать подпись…")
        b2.clicked.connect(self.drawSignature.emit)
        lay.addWidget(b1)
        lay.addWidget(b2)
        lay.addSpacing(6)
        lay.addWidget(_section("БИБЛИОТЕКА"))
        self.lib = QListWidget()
        self.lib.setObjectName("stampLib")
        self.lib.setViewMode(QListWidget.IconMode)
        self.lib.setIconSize(QSize(104, 70))
        self.lib.setGridSize(QSize(124, 132))
        self.lib.setResizeMode(QListWidget.Adjust)
        self.lib.setMovement(QListWidget.Static)
        self.lib.setWordWrap(True)
        self.lib.setUniformItemSizes(True)
        self.lib.setMinimumHeight(150)
        self.lib.setSpacing(2)
        self.lib.setCursor(Qt.PointingHandCursor)
        self.lib.itemSelectionChanged.connect(self._sel)
        self.lib.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lib.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.lib, 1)
        self.empty = _hint("Пока пусто. Загрузите скан подписи или печати (лучше на светлом фоне) "
                           "или нарисуйте подпись.")
        lay.addWidget(self.empty)
        self.manage = _hint("Правый клик по образцу — повернуть, переименовать, убрать.")
        lay.addWidget(self.manage)
        er = QHBoxLayout()
        ex = QPushButton("Экспорт ZIP…")
        ex.setToolTip("Сохранить все подписи и печати в один файл — например, для другого компьютера")
        ex.clicked.connect(self.exportLib.emit)
        im = QPushButton("Импорт ZIP…")
        im.setToolTip("Добавить подписи и печати из файла экспорта")
        im.clicked.connect(self.importLib.emit)
        self.export_button = ex
        er.addWidget(ex)
        er.addWidget(im)
        lay.addLayout(er)
        lay.addWidget(_line())
        self.obj_box = QWidget()
        ol = QVBoxLayout(self.obj_box)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.addWidget(_title("Выбранная на листе"))
        self.size_lbl = _hint("")
        ol.addWidget(self.size_lbl)
        a = QPushButton("Поставить на все листы")
        a.clicked.connect(lambda: self.toPages.emit("all"))
        s = QPushButton("На выбранные листы")
        s.setToolTip("Выберите листы в колонке миниатюр, удерживая " + ("Ctrl" if platform_text.IS_WIN else "⌘"))
        s.clicked.connect(lambda: self.toPages.emit("selected"))
        ol.addWidget(a)
        ol.addWidget(s)
        r2 = QHBoxLayout()
        rl = QPushButton(icons.icon("rotateleft"), "")
        rl.setToolTip("Повернуть против часовой на 90°")
        rl.clicked.connect(lambda: self.rotate.emit(-90))
        rr = QPushButton(icons.icon("rotate"), "")
        rr.setToolTip("Повернуть по часовой на 90°")
        rr.clicked.connect(lambda: self.rotate.emit(90))
        dl = QPushButton(icons.icon("trash"), "Удалить")
        dl.clicked.connect(self.deleteObj.emit)
        r2.addWidget(rl)
        r2.addWidget(rr)
        r2.addWidget(dl)
        ol.addLayout(r2)
        lay.addWidget(self.obj_box)
        lay.addStretch(1)
        self.obj_box.setVisible(False)
        self._items: list[dict] = []

    def set_items(self, items: list[dict], icon_for, picked: str | None) -> None:
        self.lib.blockSignals(True)
        self.lib.clear()
        self._items = items
        for it in items:
            name = it.get("name") or ("Подпись" if it.get("kind") == "signature" else "Печать")
            short = name if len(name) <= 16 else name[:15] + "…"
            li = QListWidgetItem(icon_for(it), short)
            li.setData(Qt.UserRole, it["id"])
            li.setToolTip(name + "\nПравый клик — переименовать или убрать")
            li.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            self.lib.addItem(li)
            if it["id"] == picked:
                li.setSelected(True)
        self.lib.blockSignals(False)
        self.empty.setVisible(not items)
        self.lib.setVisible(bool(items))
        self.export_button.setEnabled(bool(items))
        self.manage.setVisible(bool(items))

    def _sel(self) -> None:
        its = self.lib.selectedItems()
        self.picked.emit(its[0].data(Qt.UserRole) if its else None)

    def _menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu
        it = self.lib.itemAt(pos)
        if it is None:
            return
        m = QMenu(self)
        iid = it.data(Qt.UserRole)
        m.addAction(icons.icon("rotate"), "Повернуть по часовой", lambda: self.rotateItem.emit(iid, 90))
        m.addAction(icons.icon("rotateleft"), "Повернуть против часовой", lambda: self.rotateItem.emit(iid, -90))
        m.addSeparator()
        m.addAction("Переименовать…", lambda: self.renameItem.emit(it.data(Qt.UserRole)))
        m.addAction("Убрать из библиотеки", lambda: self.removeItem.emit(it.data(Qt.UserRole)))
        m.exec(self.lib.mapToGlobal(pos))

    def show_obj(self, o: dict | None) -> None:
        self.obj_box.setVisible(o is not None)
        if o is not None:
            mm = 25.4 / 72
            self.size_lbl.setText(f"Размер: {o['w'] * mm:.0f} × {o['h'] * mm:.0f} мм, поворот {o.get('angle', 0) % 360:.0f}°")


class EditGuide(QWidget):
    action = Signal(str)

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)
        lay.addWidget(_title("Правка текста"))
        guide = QFrame()
        guide.setObjectName("guide")
        block = QVBoxLayout(guide)
        block.setSpacing(8)
        block.addWidget(QLabel("Выберите строку на листе"))
        block.addWidget(_hint("Здесь появятся шрифт, размер и цвет. Для правки нескольких строк "
                              "выберите «Править абзац целиком»."))
        lay.addWidget(guide)
        lay.addSpacing(5)
        lay.addWidget(_title("Другие действия"))
        for mode, name, icon in (("addtext", "Добавить текст", "addtext"), ("scan", "Править скан", "scan"),
                                 ("ocr", "Распознать текст…", "search")):
            button = QPushButton(icons.icon(icon), "  " + name)
            button.setProperty("listitem", True)
            button.clicked.connect(lambda _, key=mode: self.action.emit(key))
            lay.addWidget(button)
        lay.addWidget(_hint("Если строка не выделяется, это может быть изображение. "
                            "Для замены слова обведите его в режиме «Скан»."))
        lay.addStretch()


class PagesPanel(QWidget):
    action = Signal(str)

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        card = QFrame()
        card.setObjectName("selectionInfo")
        info_layout = QVBoxLayout(card)
        info_layout.setContentsMargins(14, 11, 12, 11)
        info_layout.setSpacing(4)
        self.info = QLabel()
        self.info.setObjectName("selectionTitle")
        self.meta = QLabel()
        self.meta.setObjectName("selectionMeta")
        info_layout.addWidget(self.info)
        info_layout.addWidget(self.meta)
        lay.addWidget(card)
        lay.addSpacing(3)

        def btn(key, ic, text, tip, target=lay):
            b = QPushButton(icons.icon(ic), "  " + text)
            b.setAccessibleName(text)
            b.setToolTip(tip)
            if key == "organize":
                b.setObjectName("managePages")
            else:
                b.setProperty("quickTool" if target is turns else "listitem", True)
            if key == "delete":
                b.setProperty("danger", True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.action.emit(k))
            target.addWidget(b)

        turns = QHBoxLayout()
        lay.addLayout(turns)
        btn("rotl", "rotateleft", "Влево", "Повернуть на 90° против часовой стрелки", turns)
        btn("rot", "rotate", "Вправо", "Повернуть на 90° по часовой стрелке", turns)
        btn("organize", "grid", "Управление листами", "Крупные миниатюры, поворот и перестановка")
        lay.addSpacing(11)
        lay.addWidget(_section("ЛИСТЫ"))
        btn("insert", "insert", "Вставить PDF или фото…", "После текущего листа")
        btn("blank", "blank", "Добавить пустой лист", "После текущего листа")
        btn("extract", "extract", "Извлечь в PDF…", "Сохранить выбранные листы в отдельный файл")
        btn("split", "split", "Разделить документ…", "По диапазонам или каждые N листов")
        btn("delete", "trash", "Удалить листы", "Удалить выбранные листы или текущий")
        keys = "Ctrl или Shift" if platform_text.IS_WIN else "⌘ или ⇧"
        lay.addWidget(_hint(f"Для выбора нескольких листов удерживайте {keys}."))
        lay.addSpacing(10)
        lay.addWidget(_line())
        lay.addSpacing(4)
        fold = QToolButton()
        fold.setObjectName("documentTools")
        fold.setText("Документ")
        fold.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        fold.setCheckable(True)
        fold.setChecked(True)
        fold.setCursor(Qt.PointingHandCursor)
        fold.setArrowType(Qt.DownArrow)
        lay.addWidget(fold)
        self.tools = QWidget()
        group = QVBoxLayout(self.tools)
        group.setSpacing(3)
        group.setContentsMargins(0, 0, 0, 0)
        btn("ocr", "search", "Распознать текст…", "Добавить поиск и копирование на сканы", group)
        btn("deskew", "rotate", "Выровнять сканы…", "Убрать небольшой наклон листов", group)
        btn("compare", "split", "Сравнить PDF…", "Показать два файла рядом и подсветить отличия", group)
        lay.addWidget(self.tools)
        fold.toggled.connect(self.tools.setVisible)
        fold.toggled.connect(lambda on: fold.setArrowType(Qt.DownArrow if on else Qt.RightArrow))
        lay.addStretch(1)

    def set_info(self, n_sel: int, cur: int, total: int, meta="") -> None:
        self.info.setText(f"Выбрано листов: {n_sel}" if n_sel > 1 else f"Лист {cur + 1} из {total}")
        self.meta.setText(meta or f"Всего в документе  ·  {total}")


class ScanPanel(QWidget):
    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        lay.addWidget(_title("Правка скана"))
        for title, hint in (
                ("1. Обведите слово или цифры", "Выделите одну строку с небольшим отступом. Не захватывайте линии таблицы и соседние буквы."),
                ("2. Проверьте текст", "Исправьте распознанные символы или введите текст вручную. Сравните с образцом и нажмите «Применить»."),
                ("3. Сохраните копию", "Нажмите ⌘S и выберите имя для нового PDF. Исходный документ сохранится.")):
            title_label = QLabel(title)
            title_label.setWordWrap(True)
            lay.addWidget(title_label)
            lay.addWidget(_hint(hint))
        lay.addStretch(1)


class EraseProps(QWidget):
    whiteChanged = Signal(bool)
    deleteObj = Signal()

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_title("Удалить область"))
        lay.addWidget(_hint("Обведите целиком текст, изображение или поле формы. "
                            "Связанные поля и электронные подписи защищены от удаления рамкой."))
        self.white = QCheckBox("Закрашивать область белым")
        self.white.setChecked(True)
        self.white.setToolTip("Скрывает и то, что попало в рамку лишь частично (например, длинные линии). "
                              "Без выделенной области — настройка для новых рамок.")
        self.white.toggled.connect(self.whiteChanged.emit)
        lay.addWidget(self.white)
        self.del_btn = QPushButton(icons.icon("undo"), "Отменить удаление")
        self.del_btn.clicked.connect(self.deleteObj.emit)
        lay.addWidget(self.del_btn)
        lay.addStretch(1)

    def show_obj(self, o: dict | None, default_white: bool = True) -> None:
        self.white.blockSignals(True)
        self.white.setChecked(bool(o.get("white", True)) if o else default_white)
        self.white.blockSignals(False)
        self.del_btn.setVisible(o is not None)


class _PropertyStack(QStackedLayout):
    """Высоту прокрутки определяет только открытая панель."""

    def minimumSize(self):
        page = self.currentWidget()
        return page.minimumSizeHint() if page else QSize()

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page else QSize()

    def heightForWidth(self, width):
        page = self.currentWidget()
        return page.heightForWidth(width) if page else -1


class SidePanel(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setObjectName("sidePanel")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setMinimumWidth(300)
        self.setMaximumWidth(400)
        inner = QWidget()
        inner.setObjectName("propsPanel")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(12, 14, 12, 14)
        self.stack = _PropertyStack()
        self.text = TextProps()
        self.stamps = StampPanel()
        self.pages = PagesPanel()
        self.guide = EditGuide()
        self.scan = ScanPanel()
        self.erase = EraseProps()
        from .measure_tool import MeasurePanel
        self.measure = MeasurePanel()
        for w in (self.pages, self.guide, self.text, self.stamps, self.scan, self.erase, self.measure):
            self.stack.addWidget(w)
        lay.addLayout(self.stack)
        lay.addStretch(0)
        self.setWidget(inner)
        self.stack.currentChanged.connect(self._page_changed)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

    def _page_changed(self, _index: int) -> None:
        self.stack.invalidate()
        self.verticalScrollBar().setValue(0)

    def resizeEvent(self, e) -> None:
        # содержимое строго по ширине видимой области — ничего не уезжает за край
        super().resizeEvent(e)
        self.widget().setFixedWidth(self.viewport().width())

    def show_page(self, name: str) -> None:
        self.stack.setCurrentWidget({"guide": self.guide, "text": self.text, "stamps": self.stamps, "pages": self.pages,
                                     "scan": self.scan, "erase": self.erase, "measure": self.measure}[name])
