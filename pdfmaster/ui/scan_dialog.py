"""Замена одной строки скана с проверкой распознавания и предпросмотром."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QLineEdit, QMenu, QPushButton, QSizePolicy, QSlider, QSpinBox, QVBoxLayout)

from ..core import scan_patch


class ScanDialog(QDialog):
    def __init__(self, tab, page, rect, existing=None):
        super().__init__(tab)
        self.setWindowTitle("Правка скана")
        self._images = {}
        self.setMinimumWidth(580)
        self.resize(min(790, self.screen().availableGeometry().width()-60), 540)
        self.existing = existing
        self.obj = dict(existing or {"t": "scan", "rect": list(rect), "angle": tab.model.upright_angle(page.ref)})
        self.tab = tab
        self.selection = self.obj.get("selection", list(rect))
        self.others = [o for o in tab.model.page_objs(page.pid) if o is not existing]
        self.info = None
        self.recognized = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(10)
        label = QLabel("Выделенный фрагмент")
        label.setProperty("role", "title")
        header = QHBoxLayout()
        header.addWidget(label)
        header.addStretch()
        self.zoom = QCheckBox("Увеличить для сверки")
        self.zoom.setToolTip("Приближает оба фрагмента. Двигайте ползунок, чтобы сверить строку.")
        self.zoom.toggled.connect(self._display)
        header.addWidget(self.zoom)
        layout.addLayout(header)
        self.original = QLabel("Распознаю текст на этом компьютере…")
        self.result = QLabel()
        for w in (self.original, self.result):
            w.setAlignment(Qt.AlignCenter)
            w.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
            w.setMinimumHeight(78)
            w.setAccessibleName("Оригинал" if w is self.original else "После правки")
            w.setObjectName("scanPreview")
        layout.addWidget(self.original, 1)
        self.pan = QSlider(Qt.Horizontal)
        self.pan.setRange(0, 1000)
        self.pan.setAccessibleName("Положение в строке")
        self.pan.setToolTip("Прокрутить оригинал и результат вместе")
        self.pan.hide()
        self.pan.valueChanged.connect(self._display)
        layout.addWidget(self.pan)
        self.note = QLabel("Вы можете сразу ввести новый текст.")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.edit = QLineEdit(self.obj.get("text", ""))
        self.edit.setAccessibleName("Новый текст")
        self.edit.setMaxLength(512)
        self.edit.setPlaceholderText("Введите цифры или слова для замены")
        self.edit.setClearButtonEnabled(True)
        self.edit.returnPressed.connect(self.accept)
        entry = QHBoxLayout()
        entry.addWidget(self.edit, 1)
        self.readings = QPushButton("Варианты")
        self.readings.setToolTip("Посмотреть варианты распознавания строки и частей кода")
        self.readings.setAutoDefault(False)
        self.readings.hide()
        entry.addWidget(self.readings)
        layout.addLayout(entry)
        row = QHBoxLayout()
        self.family = QComboBox()
        self.family.addItem("Times New Roman", "serif")
        self.family.addItem("Arial", "sans")
        self.family.addItem("PT Serif", "ptserif")
        self.family.addItem("PT Sans", "ptsans")
        self.family.setCurrentIndex(self.family.findData(self.obj.get("family", "serif")))
        self.family.setAccessibleName("Шрифт")
        self.bold = QCheckBox("Жирный")
        self.bold.setChecked(self.obj.get("bold", False))
        self.italic = QCheckBox("Курсив")
        self.italic.setChecked(self.obj.get("italic", False))
        self.percent = QSpinBox()
        self.percent.setRange(40, 160)
        self.percent.setSuffix(" %")
        self.percent.setValue(self.obj.get("percent", 100))
        self.percent.setToolTip("Высота относительно исходных букв. Если справа свободно, строка может стать шире.")
        row.addWidget(self.family, 1)
        row.addWidget(self.bold)
        row.addWidget(self.italic)
        row.addSpacing(8)
        row.addWidget(QLabel("Размер"))
        row.addWidget(self.percent)
        layout.addLayout(row)
        row = QHBoxLayout()
        self.center = QCheckBox("По центру")
        self.center.setChecked(self.obj.get("align") == "center")
        self.white = QCheckBox("Белый фон")
        self.white.setChecked(self.obj.get("plain", False))
        self.white.setToolTip("По умолчанию цвет берётся из выделенной области.")
        self.soft = QCheckBox("Мягкие края")
        self.soft.setChecked(bool(self.obj.get("soft", True)))
        self.soft.setToolTip("Сглаживание по образцу букв на скане")
        self.expand = QCheckBox("Расширять")
        self.expand.setToolTip("Использовать свободное место справа от выделения")
        self.expand.setChecked(self.obj.get("expand", True))
        self.wrap = QCheckBox("Перенос")
        self.wrap.setChecked(self.obj.get("wrap", True))
        self.wrap.setToolTip("Разрешить две строки внутри поля, если так буквы будут крупнее")
        row.addWidget(self.expand)
        row.addWidget(self.wrap)
        row.addWidget(self.soft)
        row.addWidget(self.center)
        row.addWidget(self.white)
        row.addStretch()
        layout.addLayout(row)
        after = QLabel("Результат")
        after.setProperty("role", "title")
        layout.addWidget(after)
        layout.addWidget(self.result, 1)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(36)
        layout.addWidget(self.hint)
        self.confirm = QCheckBox("Оставить сильно уменьшенный текст")
        self.confirm.hide()
        self.confirm.toggled.connect(self._refresh)
        layout.addWidget(self.confirm)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
        buttons.button(QDialogButtonBox.Cancel).setAutoDefault(False)
        self.apply = buttons.addButton("Применить", QDialogButtonBox.AcceptRole)
        self.apply.setProperty("primary", True)
        self.apply.setAutoDefault(False)
        self.apply.setDefault(False)
        self.apply.setEnabled(False)
        if existing:
            revert = QPushButton("Вернуть оригинал")
            revert.setAutoDefault(False)
            revert.clicked.connect(lambda: self.done(2))
            buttons.addButton(revert, QDialogButtonBox.ResetRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QTimer(self, singleShot=True, interval=90, timeout=self._refresh)
        self.edit.textChanged.connect(self._schedule)
        self.family.currentIndexChanged.connect(self._schedule)
        self.percent.valueChanged.connect(self._schedule)
        for option in (self.bold, self.white, self.center, self.italic, self.expand, self.soft, self.wrap):
            option.toggled.connect(self._schedule)
        self.family.setEnabled(False)
        self.bold.setEnabled(False)
        self.italic.setEnabled(False)
        self.edit.setFocus()
        self.edit.selectAll()
        key = ("scan", id(self))
        self.finished.connect(lambda *_: tab.service.cancel(key))
        sid = page.ref["src"]
        tab.service.submit("scan", (sid, page.ref["idx"], self.obj["angle"], self.selection), sids=[sid],
                           priority=-60, callback=self._loaded, errback=self._failed, key=key)

    def _show(self, label, png):
        pix = QPixmap()
        pix.loadFromData(png)
        self._images[label] = pix
        self._display()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._images:
            self._display()

    def _display(self, *_):
        if not self._images:
            return
        w = max(1, self.original.width()-16)
        h = max(1, min(self.original.height(), self.result.height())-10)
        before = self._images[self.original]
        wide = before.width()*h > w*before.height()
        self.zoom.setVisible(wide or self.zoom.isChecked())
        self.zoom.setEnabled(wide)
        self.pan.setVisible(wide and self.zoom.isChecked())
        for label, src in self._images.items():
            ratio = label.devicePixelRatioF()
            if not self.pan.isHidden():
                span = max(1, round(w*src.height()/h))
                start = round((src.width()-span)*self.pan.value()/self.pan.maximum())
                src = src.copy(start, 0, span, src.height())
            pix = src.scaled(int(w*ratio), int(h*ratio), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pix.setDevicePixelRatio(ratio)
            label.setPixmap(pix)

    def _loaded(self, res):
        self.info = res[2]
        self._show(self.original, res[3])
        self.recognized = self.info["recognized"]
        if self.info.get("alternatives"):
            menu = QMenu(self.readings)
            for offset, src, alt in self.info.get("code_options", []):
                action = menu.addAction(f"Только в коде     {src} → {alt}")
                action.triggered.connect(lambda checked=False, i=offset, s=src, t=alt:
                                         self._choose_part(i, s, t))
            if not menu.isEmpty():
                menu.addSeparator()
                menu.addSection("Заменить всю строку")
            for value in [self.recognized, *self.info["alternatives"]]:
                if len(value) > self.edit.maxLength():
                    continue
                action = menu.addAction(value.replace("&", "&&"))
                action.triggered.connect(lambda checked=False, t=value: self._choose(t))
            self.readings.setMenu(menu)
            self.readings.show()
        if not self.existing:
            style = self.info.get("style", {})
            if "family" in style:
                self.family.setCurrentIndex(self.family.findData(style["family"]))
                self.bold.setChecked(style["bold"])
                self.italic.setChecked(style["italic"])
        # Не расширяем поле поверх другой правки на ещё не сохранённом листе.
        m = fitz.Matrix(1, 1).prerotate(-self.obj["angle"])
        box = fitz.Rect(self.selection) * m
        for other in self.others:
            if other["t"] == "image":
                from ..core.bake import image_rect
                r = image_rect(other)[0] * m
            elif other["t"] == "text":
                from ..core.bake import text_obj_layout
                _, width, height = text_obj_layout(other)
                origin = fitz.Point(other['x'], other['y']) * m
                rotation = fitz.Matrix(1, 1).prerotate(other.get('angle', 0) - self.obj["angle"])
                r = fitz.Rect(0, 0, width, height) * rotation
                r += (origin.x, origin.y, origin.x, origin.y)
            elif "rect" in other:
                r = fitz.Rect(other["rect"]) * m
            else:
                continue
            if r.y0 < box.y1 and box.y0 < r.y1 and r.x1 > box.x1:
                self.info["limit"] = min(self.info["limit"], max(1., (r.x0-box.x0)/box.width))
        self.italic.setEnabled(True)
        self.family.setEnabled(True)
        self.bold.setEnabled(True)
        if len(self.recognized) > self.edit.maxLength() and not self.existing:
            self.note.setText("Строка слишком длинная. Выделите только изменяемую часть.")
            self.readings.hide()
            self._refresh()
            return
        if self.recognized and not self.existing and not self.edit.isModified():
            self.edit.setText(self.recognized)
            self.edit.end(False)
            self.edit.home(True)
        if self.existing:
            self.note.setText("Измените текст или верните исходный фрагмент.")
        elif self.info.get("rule") and self.info["rule"][1] >= 1:
            self.note.setText("Рамка обрезает линию. Чтобы убрать следы букв, выделите строку чуть ниже, вместе с линией.")
        elif self.info.get("code_options"):
            self.note.setText("Сверьте код с оригиналом. В «Вариантах» можно заменить только часть кода на латиницу.")
        elif self.recognized and self.info.get("uncertain"):
            self.note.setText("Возможны ошибки распознавания. Сверьте буквы, цифры и знаки с оригиналом.")
        elif self.recognized:
            self.note.setText("Сверьте распознанный текст с оригиналом и исправьте нужные знаки.")
        else:
            self.note.setText("Введите замену вручную или выделите одну строку с небольшим запасом.")
        self._refresh()

    def _choose_part(self, offset, src, alt):
        text = self.edit.text()
        if (text[:offset+len(src)] != self.recognized[:offset+len(src)] or not text.startswith(src, offset)
                or text[offset+len(src):offset+len(src)+1] not in ("-", "/", " ", "")):
            self.note.setText("Начало строки изменилось. Проверьте и исправьте код вручную.")
            return
        if len(text)-len(src)+len(alt) > self.edit.maxLength():
            self.note.setText("Строка слишком длинная для замены.")
            return
        self.edit.setFocus()
        self.edit.setSelection(offset, len(src))
        self.edit.insert(alt)

    def _choose(self, value):
        self.edit.setFocus()
        self.edit.selectAll()
        self.edit.insert(value)  # Предыдущий текст доступен через отмену.
        self.edit.setCursorPosition(0)

    def _failed(self, msg):
        self.original.setText("Не удалось получить фрагмент. Выделите его заново.")
        self.original.setToolTip(msg)
        self.note.clear()

    def _schedule(self, *_):
        self.apply.setEnabled(False)
        self.confirm.blockSignals(True)
        self.confirm.setChecked(False)
        self.confirm.blockSignals(False)
        self.timer.start()

    def _refresh(self):
        self.timer.stop()
        if self.info is None:
            return
        text = self.edit.text().strip()
        style = self.info["style"]
        self.obj.update(text=text, selection=self.selection, ink=self.info["ink"],
                        adaptive=True, wrap=self.wrap.isChecked(),
                        fit=style, slope=self.info.get("slope", 0.), bounds=self.info["bounds"], color=style.get("color", "#101010"),
                        italic=self.italic.isChecked(), expand=self.expand.isChecked(),
                        limit=self.info["limit"] if self.expand.isChecked() else 1.,
                        soft=self.info["soft"] if self.soft.isChecked() else 0.,
                        family=self.family.currentData(),
                        percent=self.percent.value(), bold=self.bold.isChecked(),
                        align="center" if self.center.isChecked() else "left", plain=self.white.isChecked(),
                        background="#ffffff" if self.white.isChecked() else self.info["paper"])
        small = False
        try:
            if text:
                details = {}
                self.patch, rect, ratio = scan_patch.render(self.obj, self.info, details)
                self.obj["rect"] = rect
                before, after = scan_patch.compare(self.patch, self.info)
                self._show(self.original, before)
                self._show(self.result, after)
                small = ratio < .60
                if small:
                    self.hint.setText(f"Осталось {ratio:.0%} размера. Сократите текст или выделите поле шире. "
                                      "Проверьте читаемость перед применением.")
                elif details["rows"] > 1:
                    self.hint.setText(f"Две строки, размер {ratio:.0%}. Чтобы оставить одну строку, снимите «Перенос».")
                elif ratio < .97:
                    self.hint.setText(f"Текст уменьшен до {ratio:.0%} выбранного размера. "
                                      "Проверьте границы поля или сократите строку.")
                elif details["width"] < .99:
                    self.hint.setText(f"Ширина букв уменьшена до {details['width']:.0%}, высота сохранена.")
                elif self.patch.width > self.info["original"].width:
                    self.hint.setText("Строка продолжена вправо. Проверьте соседние поля перед сохранением копии.")
                else:
                    self.hint.setText("Проверьте текст и линии бланка. Сохраните изменения в копии.")
            else:
                self._images.pop(self.result, None)
                self._show(self.original, scan_patch.encode(self.info["original"]))
                self.hint.clear()
                self.result.setText("Здесь появится исправленный фрагмент")
        except Exception as exc:
            self._images.pop(self.result, None)
            self.confirm.hide()
            self.result.setText("Не удалось показать замену. Проверьте символы.")
            self.hint.setText(str(exc))
            self.apply.setEnabled(False)
            return
        self.confirm.setVisible(small)
        self.apply.setEnabled(bool(text) and self.obj != self.existing and
                              (not small or self.confirm.isChecked()))

    def accept(self):
        if self.timer.isActive():
            self._refresh()
        if self.apply.isEnabled():
            png = scan_patch.encode(self.patch)
            aid = self.tab.model.add_asset(png)
            self.tab.service.add_asset(aid, png)
            self.obj["asset"] = aid
            super().accept()
