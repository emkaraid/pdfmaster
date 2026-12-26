"""Два синхронных вида для сравнения версий и проверки качества сжатия."""
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout)


class PairDialog(QDialog):
    def __init__(self, parent, tab, other=None, options=None):
        super().__init__(parent)
        self.tab, self.other, self.opts = tab, other, options
        self.setWindowTitle("Сравнить PDF" if other else "Качество сжатия")
        area = self.screen().availableGeometry()
        self.resize(min(1180, area.width()-60), min(840, area.height()-100))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        top = QHBoxLayout()
        layout.addLayout(top)
        count = max(len(tab.model.pages), other.page_count if other else 0)
        self.rows = [""] * count
        self.page = QComboBox()
        self.page.setMinimumWidth(186)
        self.page.setMaxVisibleItems(14)
        self.page.setAccessibleName("Номер листа")
        self.page.addItems([f"Лист {i+1}" for i in range(count)])
        self.page.setCurrentIndex(tab.view.current_page())
        top.addWidget(self.page)
        for label, delta in (("‹ Назад", -1), ("Вперёд ›", 1)):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, d=delta: self.go(d))
            top.addWidget(btn)
        self.mark = QCheckBox("Подсветить")
        self.mark.setChecked(bool(other))
        self.mark.setVisible(bool(other))
        top.addWidget(self.mark)
        self.next_change = QPushButton("К отличию")
        self.next_change.setEnabled(False)
        self.next_change.setVisible(bool(other))
        self.next_change.clicked.connect(self.jump)
        top.addWidget(self.next_change)
        top.addStretch()
        self.zoom = QComboBox()
        self.zoom.setAccessibleName("Масштаб просмотра")
        self.zoom.addItems(["Лист целиком", "×2", "×4", "×6"])
        self.zoom.setCurrentIndex(0 if other else 1)
        top.addWidget(self.zoom)
        self.status = QLabel("Сравниваю листы по порядку…" if other else "Обе стороны прокручиваются вместе. Увеличьте масштаб для проверки мелкого текста.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        panes = QHBoxLayout()
        layout.addLayout(panes, 1)
        self.areas, self.labels, self.pics = [], [], []
        for title in ([tab.model.name, other.name] if other else ["До сжатия", "После сжатия"]):
            column = QVBoxLayout()
            head = QLabel()
            head.setTextFormat(Qt.PlainText)
            head.setText(head.fontMetrics().elidedText(title, Qt.ElideMiddle, 325))
            head.setToolTip(title)
            head.setProperty("role", "title")
            column.addWidget(head)
            view = QScrollArea()
            view.setAlignment(Qt.AlignCenter)
            label = QLabel("Подготовка…")
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignCenter)
            view.setWidget(label)
            column.addWidget(view)
            panes.addLayout(column, 1)
            self.areas.append(view)
            self.labels.append(label)
        self.syncing = False
        for a, b in (self.areas, self.areas[::-1]):
            for getter in ("horizontalScrollBar", "verticalScrollBar"):
                x, y = getattr(a, getter)(), getattr(b, getter)()
                x.valueChanged.connect(lambda value, x=x, y=y: self.sync(x, y, value))
        self.changes = QPlainTextEdit()
        self.changes.setReadOnly(True)
        self.changes.setMaximumHeight(96)
        self.changes.hide()
        layout.addWidget(self.changes)
        close = QPushButton("Закрыть" if other else "К настройкам")
        close.clicked.connect(self.accept)
        layout.addWidget(close, 0, Qt.AlignRight)
        self.page.currentIndexChanged.connect(self.load)
        self.mark.toggled.connect(self.load)
        self.zoom.currentIndexChanged.connect(self.draw)
        self.key = ("pair", id(self))
        if other:
            tab.service.add_source(other.id, other.name, other.data, other.password)
            self.submit("summary", self.summary)
        self.finished.connect(self.cleanup)
        self.load()

    def sync(self, x, y, value):
        if not self.syncing:
            self.syncing = True
            y.setValue(round(value*y.maximum()/max(1, x.maximum())))
            self.syncing = False

    def go(self, delta):
        self.page.setCurrentIndex((self.page.currentIndex()+delta) % self.page.count())

    def jump(self):
        for d in range(1, len(self.rows)+1):
            if self.rows[(self.page.currentIndex()+d) % len(self.rows)]:
                self.go(d)
                return

    def cleanup(self, *_):
        for kind in ("summary", "pair"):
            self.tab.service.cancel((self.key, kind))
        if self.other:
            self.tab.service.release([self.other.id], [])

    def submit(self, kind, callback):
        m = self.tab.model
        sid = self.other.id if self.other else None
        key = (self.key, kind)
        self.tab.service.cancel(key)
        args = (m.job_state(), sid, self.page.currentIndex(), self.mark.isChecked(), self.opts)
        sids = list(m.sources) + ([sid] if sid else [])
        def fail(msg):
            if kind == "summary":
                self.status.setText("Ошибка сравнения. " + msg[:200])
            else:
                for label in self.labels:
                    label.setText("Не удалось подготовить лист. " + msg[:200])
        def progress(pos, total):
            self.status.setText(f"Сравниваю листы по порядку… {pos} из {total}")
        self.tab.service.submit(kind, args, sids=sids, aids=list(m.assets), key=key, priority=-50,
                                callback=callback, progress=progress, errback=fail)

    def summary(self, res):
        self.rows = res[2]
        n = sum(bool(x) for x in self.rows)
        self.status.setText(f"Листов с отличиями — {n} из {len(self.rows)}. Сравнение по номерам листов. "
                            "Сжатие и сдвиг скана тоже могут давать отличия.")
        for i, label in enumerate(self.rows):
            if label:
                self.page.setItemText(i, f"{i+1}  ·  {label}")
        self.next_change.setEnabled(n > 0)

    def load(self, *_):
        self.pics = []
        self.changes.hide()
        for label in self.labels:
            label.setText("Подготовка…")
            label.resize(280, 130)
        self.submit("pair", self.loaded)

    def loaded(self, res):
        images, text = res[2]
        self.pics = []
        for raw in images:
            pic = QPixmap()
            if raw:
                pic.loadFromData(raw)
            self.pics.append(pic)
        self.changes.setPlainText(text)
        self.changes.setVisible(bool(text))
        self.draw()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, "pics"):
            QTimer.singleShot(0, self, self.draw)

    def draw(self, *_):
        scale = (1, 2, 4, 6)[self.zoom.currentIndex()]
        for area, label, pic in zip(self.areas, self.labels, self.pics):
            if pic.isNull():
                label.setText("Листа нет")
                continue
            size = area.contentsRect().size() * scale
            display = pic.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            label.resize(display.size())
            label.setPixmap(display)


def compare_dialog(tab):
    from .doc_tab import open_model
    if tab.view.editing is not None and not tab.view.finish_edit(True):
        return
    path, _ = QFileDialog.getOpenFileName(tab, "Выберите второй PDF", tab.ctx.last_dir(), "PDF (*.pdf)")
    if not path:
        return
    try:
        model = open_model(tab, os.path.abspath(path))
    except Exception as exc:
        QMessageBox.warning(tab, "Сравнить PDF", str(exc))
        return
    if model:
        dlg = PairDialog(tab, tab, other=model.main_source)
        dlg.exec()
        dlg.deleteLater()
