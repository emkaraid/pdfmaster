"""Индикатор фоновой задачи без вложенного вызова processEvents в setValue."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QPushButton, QVBoxLayout


class JobProgress(QDialog):
    def __init__(self, parent, title, text, cancellable=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setMinimumWidth(360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        self.label = QLabel(text)
        layout.addWidget(self.label)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        layout.addWidget(self.bar)
        self.cancellable = cancellable
        if cancellable:
            cancel = QPushButton("Отмена")
            cancel.clicked.connect(self.reject)
            layout.addWidget(cancel, 0, Qt.AlignRight)
        else:
            self.setWindowFlag(Qt.WindowCloseButtonHint, False)

    def reject(self):
        if self.cancellable:
            super().reject()

    def update_progress(self, value, total, text=None):
        if text:
            self.label.setText(text)
        self.bar.setRange(0, total)
        self.bar.setValue(value)
