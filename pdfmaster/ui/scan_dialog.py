"""Замена одной строки скана с проверкой распознавания и предпросмотром."""
from __future__ import annotations

import pymupdf as fitz
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout)

from ..core import scan_patch


class ScanDialog(QDialog):
    def __init__(self, tab, page, rect, existing=None):
        super().__init__(tab)
        self.setWindowTitle("Правка скана")
        self.setMinimumWidth(530)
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
        layout.addWidget(label)
        self.original = QLabel("Распознаю текст на этом компьютере…")
        self.result = QLabel()
        for w in (self.original, self.result):
            w.setAlignment(Qt.AlignCenter)
            w.setFixedSize(490, 86)
            w.setObjectName("scanPreview")
        layout.addWidget(self.original)
        self.note = QLabel("Вы можете сразу ввести новый текст.")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.edit = QLineEdit(self.obj.get("text", ""))
        self.edit.setAccessibleName("Новый текст")
        self.edit.setMaxLength(160)
        self.edit.setPlaceholderText("Введите цифры или слова для замены")
        self.edit.setClearButtonEnabled(True)
        self.edit.returnPressed.connect(self.accept)
        layout.addWidget(self.edit)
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
        row.addWidget(self.expand)
        row.addWidget(self.soft)
        row.addWidget(self.center)
        row.addWidget(self.white)
        row.addStretch()
        layout.addLayout(row)
        after = QLabel("Результат")
        after.setProperty("role", "title")
        layout.addWidget(after)
        layout.addWidget(self.result)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setMinimumHeight(36)
        layout.addWidget(self.hint)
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
        for option in (self.bold, self.white, self.center, self.italic, self.expand, self.soft):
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

    @staticmethod
    def _show(label, png):
        pix = QPixmap()
        pix.loadFromData(png)
        ratio = label.devicePixelRatioF()
        pix = pix.scaled(int(470 * ratio), int(76 * ratio), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pix.setDevicePixelRatio(ratio)
        label.setPixmap(pix)

    def _loaded(self, res):
        self.info = res[2]
        self._show(self.original, res[3])
        self.recognized = self.info["recognized"]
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
        if self.recognized and not self.existing and not self.edit.isModified():
            self.edit.setText(self.recognized)
            self.edit.selectAll()
        if self.existing:
            self.note.setText("Измените текст или верните исходный фрагмент.")
        elif self.recognized:
            self.note.setText("Сверьте распознанный текст с оригиналом и исправьте нужные знаки.")
        else:
            self.note.setText("Распознать текст не удалось. Введите замену вручную.")
        self._refresh()

    def _failed(self, msg):
        self.original.setText("Не удалось получить фрагмент. Выделите его заново.")
        self.original.setToolTip(msg)
        self.note.clear()

    def _schedule(self, *_):
        self.apply.setEnabled(False)
        self.timer.start()

    def _refresh(self):
        self.timer.stop()
        if self.info is None:
            return
        text = self.edit.text().strip()
        style = self.info["style"]
        self.obj.update(text=text, selection=self.selection, ink=self.info["ink"],
                        fit=style, bounds=self.info["bounds"], color=style.get("color", "#101010"),
                        italic=self.italic.isChecked(), expand=self.expand.isChecked(),
                        limit=self.info["limit"] if self.expand.isChecked() else 1.,
                        soft=self.info["soft"] if self.soft.isChecked() else 0.,
                        family=self.family.currentData(),
                        percent=self.percent.value(), bold=self.bold.isChecked(),
                        align="center" if self.center.isChecked() else "left", plain=self.white.isChecked(),
                        background="#ffffff" if self.white.isChecked() else self.info["paper"])
        try:
            if text:
                self.patch, rect, ratio = scan_patch.render(self.obj, self.info)
                self.obj["rect"] = rect
                before, after = scan_patch.compare(self.patch, self.info)
                self._show(self.original, before)
                self._show(self.result, after)
                if ratio < .97:
                    self.hint.setText(f"Текст уменьшен до {ratio:.0%} выбранного размера. "
                                      "Проверьте границы поля или сократите строку.")
                elif self.patch.width > self.info["original"].width:
                    self.hint.setText("Строка продолжена вправо. Проверьте соседние поля перед сохранением копии.")
                else:
                    self.hint.setText("Проверьте текст и линии бланка. Сохраните изменения в копии.")
            else:
                self.hint.clear()
                self.result.setText("Здесь появится исправленный фрагмент")
        except Exception as exc:
            self.result.setText("Не удалось показать замену. Проверьте символы.")
            self.hint.setText(str(exc))
            self.apply.setEnabled(False)
            return
        self.apply.setEnabled(bool(text) and self.obj != self.existing)

    def accept(self):
        if self.timer.isActive():
            self._refresh()
        if self.apply.isEnabled():
            png = scan_patch.encode(self.patch)
            aid = self.tab.model.add_asset(png)
            self.tab.service.add_asset(aid, png)
            self.obj["asset"] = aid
            super().accept()
