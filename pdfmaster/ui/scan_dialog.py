"""Замена одной строки скана с проверкой распознавания и предпросмотром."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout)

from ..core import scan


class ScanDialog(QDialog):
    def __init__(self, tab, page, rect, existing=None):
        super().__init__(tab)
        self.setWindowTitle("Правка скана")
        self.setMinimumWidth(530)
        self.existing = existing
        self.obj = dict(existing or {"t": "scan", "rect": list(rect), "angle": tab.model.upright_angle(page.ref)})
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
        self.percent = QSpinBox()
        self.percent.setRange(40, 160)
        self.percent.setSuffix(" %")
        self.percent.setValue(self.obj.get("percent", 100))
        self.percent.setToolTip("Высота относительно исходных букв. Текст останется внутри рамки.")
        row.addWidget(self.family, 1)
        row.addWidget(self.bold)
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
        row.addWidget(self.center)
        row.addWidget(self.white)
        row.addStretch()
        layout.addLayout(row)
        after = QLabel("Результат")
        after.setProperty("role", "title")
        layout.addWidget(after)
        layout.addWidget(self.result)
        hint = QLabel("Всё внутри рамки будет заменено. Проверьте цифры и соседние знаки. "
                      "Сохраните исправления в копии.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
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
        for option in (self.bold, self.white, self.center):
            option.toggled.connect(self._schedule)
        self.family.setEnabled(False)
        self.bold.setEnabled(False)
        self.edit.setFocus()
        self.edit.selectAll()
        key = ("scan", id(self))
        self.finished.connect(lambda *_: tab.service.cancel(key))
        sid = page.ref["src"]
        tab.service.submit("scan", (sid, page.ref["idx"], self.obj["angle"], list(rect)), sids=[sid],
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
            if style:
                self.family.setCurrentIndex(self.family.findData(style["family"]))
                self.bold.setChecked(style["bold"])
                self.obj["baseline"] = style["baseline"]
        self.obj["tones"] = self.info.get("tones")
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
        self.obj.update(text=text, ink=self.info["ink"], family=self.family.currentData(),
                        percent=self.percent.value(), bold=self.bold.isChecked(),
                        align="center" if self.center.isChecked() else "left", plain=self.white.isChecked(),
                        background="#ffffff" if self.white.isChecked() else self.info["paper"])
        try:
            if text:
                self._show(self.result, scan.preview(self.obj))
            else:
                self.result.setText("Здесь появится исправленный фрагмент")
        except Exception as exc:
            self.result.setText("Не удалось показать замену. Проверьте символы.")
            self.result.setToolTip(str(exc))
            self.apply.setEnabled(False)
            return
        self.apply.setEnabled(bool(text) and self.obj != self.existing)

    def accept(self):
        self._refresh()
        if self.apply.isEnabled():
            super().accept()
