"""Сжатие копии PDF с автоматическим подбором профиля."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QPushButton, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QFrame, QScrollArea, QWidget, QLabel, QSlider, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QHeaderView)

from ..core import optimize as O


def fmt_size(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} МБ".replace(".", ",")
    return f"{max(1, round(n / 1000))} КБ"


class OptimizeDialog(QDialog):
    def __init__(self, tab, parent=None):
        super().__init__(parent)
        self.tab = tab
        self.setWindowTitle("Сжать PDF")
        self.setObjectName("optimizeDialog")
        self.setMinimumWidth(530)
        right = QVBoxLayout(self)
        right.setContentsMargins(20, 14, 20, 14)
        right.setSpacing(8)
        m = tab.model
        title = QLabel()
        title.setProperty("role", "title")
        title.setTextFormat(Qt.PlainText)
        title.setText(title.fontMetrics().elidedText(m.name, Qt.ElideMiddle, 370))
        title.setToolTip(m.name)
        right.addWidget(title)
        self.original_size = len(m.main_source.data) if m.is_pristine() else None
        size = f"Размер исходного файла — {fmt_size(self.original_size)}    ·    " if self.original_size else ""
        right.addWidget(QLabel(f"{size}Листов — {len(m.pages)}"))
        card = QFrame()
        card.setObjectName("hintBox")
        panel = QVBoxLayout(card)
        panel.setContentsMargins(12, 10, 12, 10)
        panel.setSpacing(8)
        self.recommendation = QLabel("Подбираю режим для документа…")
        self.recommendation.setWordWrap(True)
        panel.addWidget(self.recommendation)
        row = QHBoxLayout()
        label = QLabel("Режим сжатия")
        row.addWidget(label)
        self.preset = QComboBox()
        label.setBuddy(self.preset)
        self.preset.addItem(O.phone_scans.LABEL, "phone_scans")
        self.preset.addItem("До заданного размера", "target")
        for k, v in O.PRESETS.items():
            self.preset.addItem(v["label"], k)
        self.preset.addItem("Свои настройки", "custom")
        self.preset.setCurrentIndex(self.preset.findData("standard"))
        row.addWidget(self.preset, 1)
        panel.addLayout(row)
        self.limit = QSpinBox()
        self.limit.setAccessibleName("Максимальный размер файла в мегабайтах")
        self.limit.setRange(1, 5000)
        self.limit.setPrefix("До ")
        self.limit.setSuffix(" МБ")
        self.limit.setValue(10)
        panel.addWidget(self.limit)
        self.description = QLabel()
        self.description.setWordWrap(True)
        panel.addWidget(self.description)
        right.addWidget(card)
        self.more = QPushButton("Дополнительные настройки")
        self.more.setAutoDefault(False)
        self.more.setCheckable(True)
        tools = QHBoxLayout()
        self.preview_button = QPushButton("Сравнить до и после…")
        self.preview_button.setAutoDefault(False)
        self.preview_button.clicked.connect(self.preview)
        self.preview_button.setEnabled(False)
        tools.addWidget(self.preview_button)
        tools.addWidget(self.more)
        tools.addStretch()
        right.addLayout(tools)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        controls = QVBoxLayout(body)
        controls.setContentsMargins(0, 0, 8, 0)
        controls.setSpacing(6)
        self.scroll.setWidget(body)
        right.addWidget(self.scroll, 1)
        g = QGroupBox("Изображения")
        f = QFormLayout(g)
        self.images = QCheckBox("Пересжимать картинки и сканы")
        self.images.setChecked(True)
        f.addRow(self.images)
        self.dpi = QSpinBox()
        self.dpi.setRange(50, 1200)
        self.dpi.setSuffix(" dpi")
        self.thr = QSpinBox()
        self.thr.setRange(60, 2400)
        self.thr.setSuffix(" dpi")
        f.addRow("Снижать разрешение до", self.dpi)
        f.addRow("…если оно больше", self.thr)
        qrow = QHBoxLayout()
        self.quality = QSlider(Qt.Horizontal)
        self.quality.setRange(20, 100)
        self.qlbl = QLabel()
        self.qlbl.setMinimumWidth(110)
        qrow.addWidget(self.quality, 1)
        qrow.addWidget(self.qlbl)
        f.addRow("Качество JPEG", qrow)
        self.bitonal = QCheckBox("Чёрно-белые сканы — тоже")
        self.bitonal.setChecked(True)
        f.addRow(self.bitonal)
        self.gray = QCheckBox("Перевести весь документ в оттенки серого")
        f.addRow(self.gray)
        controls.addWidget(g)

        g2 = QGroupBox("Шрифты")
        v2 = QVBoxLayout(g2)
        self.subset = QCheckBox("Оставить только используемые символы")
        self.subset.setToolTip("Удалить неиспользуемые символы из встроенных шрифтов")
        self.subset.setChecked(True)
        v2.addWidget(self.subset)
        controls.addWidget(g2)

        g3 = QGroupBox("Удалить из копии")
        v3 = QVBoxLayout(g3)
        self.js = QCheckBox("JavaScript и действия")
        self.js.setChecked(True)
        self.thumbs = QCheckBox("Встроенные миниатюры листов")
        self.thumbs.setChecked(True)
        self.meta = QCheckBox("Метаданные документа (автор, программа)")
        self.attach = QCheckBox("Вложенные файлы")
        self.annots = QCheckBox("Комментарии и пометки (аннотации)")
        self.links = QCheckBox("Ссылки")
        self.flatten = QCheckBox("Сделать пометки и поля форм частью страницы")
        self.hidden = QCheckBox("Невидимый текст (слой распознавания у сканов)")
        for w in (self.js, self.thumbs, self.meta, self.attach, self.annots, self.links, self.hidden):
            v3.addWidget(w)
        controls.addWidget(g3)
        controls.addWidget(self.flatten)
        self.annots.toggled.connect(lambda on: self.flatten.setChecked(False) if on else None)
        self.flatten.toggled.connect(lambda on: self.annots.setChecked(False) if on else None)
        self.clean = QCheckBox("Очистить и уплотнить структуру файла")
        self.clean.setToolTip("Удалить неиспользуемые объекты и уплотнить структуру файла")
        self.clean.setChecked(True)
        controls.addWidget(self.clean)
        self.total = QLabel("Что занимает место в исходном файле")
        controls.addWidget(self.total)
        self.audit = QTableWidget(0, 3)
        self.audit.setHorizontalHeaderLabels(["Категория", "Размер", "%"])
        self.audit.verticalHeader().setVisible(False)
        self.audit.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.audit.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.audit.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.audit.setEditTriggers(QTableWidget.NoEditTriggers)
        self.audit.setSelectionMode(QTableWidget.NoSelection)
        self.audit.setMinimumWidth(325)
        self.audit.setShowGrid(False)
        self.audit.setAlternatingRowColors(True)
        self.audit.setFrameShape(QFrame.NoFrame)
        self.audit.verticalHeader().setDefaultSectionSize(32)
        self.audit.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.audit.setMinimumHeight(155)
        controls.addWidget(self.audit)
        self.total.setVisible(bool(self.original_size))
        self.audit.setVisible(bool(self.original_size))
        controls.addStretch()
        for control in (self.dpi, self.thr, self.quality, self.qlbl, self.bitonal, self.gray):
            self.images.toggled.connect(control.setEnabled)
        self.scroll.hide()
        self.scroll.setMinimumHeight(110)
        self.more.toggled.connect(self._details)
        warn = QLabel("Исходный файл останется без изменений.")
        warn.setWordWrap(True)
        right.addWidget(warn)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.save_button = bb.button(QDialogButtonBox.Ok)
        self.save_button.setText("Сжать и сохранить копию…")
        self.save_button.setProperty("primary", True)
        self.save_button.setDefault(True)
        self.save_button.setEnabled(False)
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        right.addWidget(bb)
        self.resize(570, 340)
        self._manual = self._loading = self._auditing = False
        self._apply_preset()
        self.preset.currentIndexChanged.connect(self._selected)
        self.preset.activated.connect(self._selected)
        for w in (self.dpi, self.thr, self.quality):
            w.valueChanged.connect(self._custom)
        for w in self.scroll.findChildren(QCheckBox):
            w.toggled.connect(self._custom)
        self.scan_count = None
        self._detect()

    def preview(self):
        from .compare_dialog import PairDialog
        dlg = PairDialog(self, self.tab, options=self.options())
        dlg.exec()
        dlg.deleteLater()

    def _details(self, on):
        self.scroll.setVisible(on)
        self.more.setText("Скрыть настройки" if on else "Дополнительные настройки")
        if on and self.original_size and not self._auditing:
            self._auditing = True
            self._request_audit()
        if on:
            self.scroll.verticalScrollBar().setValue(0)
            body = self.scroll.widget()
            body.ensurePolished()
            width = (body.minimumSizeHint().width() + self.scroll.verticalScrollBar().sizeHint().width()
                     + self.layout().contentsMargins().left() + self.layout().contentsMargins().right())
            self.setMinimumWidth(min(max(530, width), self.screen().availableGeometry().width() - 40))
        else:
            self.setMinimumWidth(530)
        self._fit_window()

    def _fit_window(self):
        area = self.screen().availableGeometry()
        self.layout().activate()
        height = min(710, area.height() - 60) if self.more.isChecked() else 340
        self.resize(self.width(), max(height, self.layout().minimumHeightForWidth(self.width())))
        if self.isVisible():
            frame = self.frameGeometry()
            self.move(max(area.left(), min(self.x(), area.right() + 1 - frame.width())),
                      max(area.top(), min(self.y(), area.bottom() + 1 - frame.height())))

    def _detect(self):
        groups = {}
        for page in self.tab.model.pages:
            groups.setdefault(page["src"], []).append(page["idx"])
        key = ("profile", id(self))
        self.finished.connect(lambda *_: self.tab.service.cancel(key))
        self.tab.service.submit("profile", (groups,), sids=list(groups), priority=-50, key=key,
                                callback=lambda res: self._detected(res[2]), errback=lambda _: self._detected(None))

    def _detected(self, count):
        self.scan_count = count
        n = len(self.tab.model.pages)
        if count is None:
            hint = "Не удалось подобрать режим. Выберите его вручную."
        elif count:
            hint = f"Листов с крупными сканами — {count} из {n}."
            if count * 2 >= n:
                hint += " Рекомендуем «Сканы с телефона»."
                if not self._manual:
                    self.preset.blockSignals(True)
                    self.preset.setCurrentIndex(self.preset.findData("phone_scans"))
                    self.preset.blockSignals(False)
                    self._apply_preset()
        else:
            hint = "Крупных сканов для сжатия нет. Рекомендуем «Стандарт»."
        self._hint = hint
        self.recommendation.setText("Подберём качество под указанный лимит." if self.preset.currentData() == "target" else hint)
        self._fit_window()
        self.save_button.setEnabled(True)
        self.preview_button.setEnabled(True)

    def _selected(self, *_):
        self._manual = True
        self.save_button.setEnabled(True)
        self._apply_preset()
        self.preview_button.setEnabled(True)

    def _qtext(self, q: int) -> str:
        name = "максимальное" if q >= 92 else "высокое" if q >= 80 else "среднее" if q >= 60 else "низкое"
        return f"{q} ({name})"

    def _apply_preset(self) -> None:
        k = self.preset.currentData()
        self.description.setText({
            "target": "Укажите лимит для отправки. Сожмём крупные изображения. Если этого недостаточно, покажем фактический размер копии.",
            "phone_scans": "Сжимает фотографии на весь лист, даже если указано 72 dpi. Цвет и текстовый слой сохранятся. Проверьте мелкие детали в копии.",
            "standard": "Для документов с текстом и иллюстрациями. Скан с низким разрешением может остаться почти того же размера.",
            "print": "Для печати и чертежей. Сохраняет больше деталей, но уменьшает размер файла слабее.",
            "screen": "Для просмотра на экране. Мелкий текст на картинках может потерять чёткость.",
            "custom": "Вы задаёте качество изображений и выбираете, какие данные удалить из копии.",
        }[k])
        if hasattr(self, "_hint"):
            self.recommendation.setText("Подберём качество под указанный лимит." if k == "target" else self._hint)
        self.limit.setVisible(k == "target")
        self.more.setVisible(k not in ("phone_scans", "target"))
        self._fit_window()
        if k in ("phone_scans", "target"):
            self.more.setChecked(False)
            return
        if k == "custom":
            self.more.setChecked(True)
            return
        self._loading = True
        p = O.PRESETS[k]
        for w in self.scroll.findChildren(QCheckBox):
            w.setChecked(w in (self.images, self.bitonal, self.subset, self.js, self.thumbs, self.clean))
        self.dpi.setValue(p["dpi"])
        self.thr.setValue(p["threshold"])
        self.quality.setValue(p["quality"])
        self.qlbl.setText(self._qtext(p["quality"]))
        self._loading = False

    def _custom(self, *_):
        self.qlbl.setText(self._qtext(self.quality.value()))
        if not self._loading:
            self.preset.setCurrentIndex(self.preset.findData("custom"))

    def _request_audit(self) -> None:
        m = self.tab.model

        def done(res):
            sizes = res[2]
            total = len(m.main_source.data)
            rows = [(O.AUDIT_LABELS[k], v) for k, v in sorted(sizes.items(), key=lambda kv: -kv[1]) if v > 0]
            self.audit.setRowCount(len(rows))
            for i, (name, v) in enumerate(rows):
                item = QTableWidgetItem(name)
                item.setToolTip(name)
                self.audit.setItem(i, 0, item)
                it = QTableWidgetItem(fmt_size(v))
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.audit.setItem(i, 1, it)
                pc = QTableWidgetItem(f"{100 * v / max(1, total):.0f}")
                pc.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.audit.setItem(i, 2, pc)
            self.total.setText("Что занимает место в исходном файле")

        key = ("audit", id(self))
        self.finished.connect(lambda *_: self.tab.service.cancel(key))
        self.tab.service.submit("audit", (m.main,), sids=[m.main], priority=-50, key=key, callback=done,
                                errback=lambda msg: self.total.setText("Не удалось посчитать"))

    def options(self) -> dict:
        if self.preset.currentData() == "target":
            return {"target": self.limit.value() * 1_000_000}
        if self.preset.currentData() == "phone_scans":
            return {"phone_scans": True}
        return {
            "images": self.images.isChecked(), "dpi": self.dpi.value(), "threshold": self.thr.value(),
            "quality": self.quality.value(), "to_gray": self.gray.isChecked(), "bitonal": self.bitonal.isChecked(),
            "subset_fonts": self.subset.isChecked(), "remove_javascript": self.js.isChecked(),
            "remove_thumbnails": self.thumbs.isChecked(), "remove_metadata": self.meta.isChecked(),
            "remove_attachments": self.attach.isChecked(), "remove_annots": self.annots.isChecked(),
            "flatten": self.flatten.isChecked(), "remove_links": self.links.isChecked(),
            "remove_hidden_text": self.hidden.isChecked(), "clean": self.clean.isChecked(),
        }


def saving_summary(before, after):
    if not before or before <= 0 or after <= 0:
        return "Копия сохранена"
    delta = (before - after) * 100 / before
    if abs(delta) < 1:
        return "Размер почти не изменился" if before != after else "Размер не изменился"
    if delta < 0:
        return f"Копия больше на {-delta:.0f} %"
    percent = f"Экономия {min(99, round(delta))} %"
    if before >= 2 * after:
        return f"{percent}   ·   сжатие в {before / after:.1f} раза".replace(".", ",")
    return percent


def show_result(parent, path, before, info, suggest_scans):
    import os
    dlg = QDialog(parent)
    dlg.setWindowTitle("Копия сохранена")
    dlg.setMinimumWidth(440)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(22, 18, 22, 18)
    layout.setSpacing(12)
    after = info["size"]
    title = QLabel(saving_summary(before, after))
    title.setProperty("role", "title")
    layout.addWidget(title)
    sizes = QLabel(f"{fmt_size(before)}   →   {fmt_size(after)}" if before else fmt_size(after))
    sizes.setObjectName("sizeChange")
    sizes.setAlignment(Qt.AlignCenter)
    layout.addWidget(sizes)
    name = QLabel()
    name.setTextFormat(Qt.PlainText)
    name.setText(name.fontMetrics().elidedText(os.path.basename(path), Qt.ElideMiddle, 390))
    name.setToolTip(path)
    name.setTextInteractionFlags(Qt.TextSelectableByMouse)
    layout.addWidget(name)
    if info.get("target"):
        cap = info["target"] // 1_000_000
        note = (f"Размер в пределах {cap} МБ." if after <= info["target"] else
                f"Лимит {cap} МБ не достигнут. Попробуйте разделить PDF на части.")
        note += " Проверьте читаемость мелкого текста."
    elif info.get("scans"):
        note = f"Сжато сканов — {info['scans']}. Проверьте читаемость мелкого текста."
    elif "scans" in info:
        note = "Нет подходящих сканов или повторное сжатие не дало выигрыша."
    elif before and after >= before * .99:
        note = ("Попробуйте режим «Сканы с телефона»." if suggest_scans else
                "Возможно, изображения уже сжаты или их разрешение ниже порога.")
    else:
        note = ""
    if note:
        desc = QLabel(note)
        desc.setWordWrap(True)
        layout.addWidget(desc)
    buttons = QDialogButtonBox()
    buttons.addButton("Закрыть", QDialogButtonBox.RejectRole)
    buttons.addButton("Открыть копию", QDialogButtonBox.AcceptRole).setProperty("primary", True)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    layout.addWidget(buttons)
    result = dlg.exec()
    dlg.deleteLater()
    return result
