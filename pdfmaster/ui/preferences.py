"""Настройки текущего пользователя и возобновление работы с локальными PDF."""
import json
import os

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QLabel, QVBoxLayout)

from ..core.saver import COMPRESS
from ..core.model import DocModel, NeedPassword, WrongPassword


class Preferences(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle("Настройки PDFMaster")
        self.setMinimumWidth(470)
        settings = win.ctx.settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(12)
        self.fields = {}

        def section(text):
            label = QLabel(text)
            label.setProperty("role", "title")
            layout.addWidget(label)

        def choice(key, label, options):
            box = QComboBox()
            box.setAccessibleName(label)
            for value, name in options:
                box.addItem(name, value)
            box.setCurrentIndex(max(0, box.findData(settings.value(key))))
            row = QFormLayout()
            row.addRow(label, box)
            layout.addLayout(row)
            self.fields[key] = box

        def check(key, text, default):
            field = QCheckBox(text)
            field.setChecked(settings.value(key, default, type=bool))
            self.fields[key] = field
            layout.addWidget(field)

        def hint(text):
            label = QLabel(text)
            label.setProperty("role", "hint")
            label.setWordWrap(True)
            layout.addWidget(label)

        section("Рабочее окно")
        choice("view/layout", "Панели", [("auto", "По ширине окна"), ("compact", "Компактно"),
                                         ("full", "Обе панели")])
        check("view/covers", "Показывать миниатюры недавних PDF", True)
        check("session/restore", "Открывать вкладки с прежнего места при запуске", False)
        hint("Восстанавливаются сохранённые PDF без пароля. Если открыть файл из папки, "
             "загрузится только выбранный документ.")
        section("Сохранение")
        choice("compress", "Сжатие", [(key, item["label"] if item else "Без сжатия")
                                     for key, item in COMPRESS.items()])
        check("save/backup", "Хранить предыдущую версию перед заменой файла", True)
        hint("По одной локальной копии на файл. Открыть её можно через меню «Файл»."
             " Отключение не удаляет уже созданные копии.")
        section("Обновления")
        check("updates/weekly", "Проверять обновления раз в неделю", False)
        hint("Запрос к GitHub передаёт только сведения для проверки версии. "
             "Загрузка и установка требуют подтверждения.")
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def store(self, settings):
        if self.fields["view/layout"].currentData() != settings.value("view/layout", "auto"):
            settings.remove("view/thumbs")
            settings.remove("view/side")
        for key, field in self.fields.items():
            settings.setValue(key, field.isChecked() if isinstance(field, QCheckBox) else field.currentData())
        if not self.fields["session/restore"].isChecked():
            settings.remove("session/files")


def position(tab):
    view = tab.view
    model = tab.model
    if not model.path or model.main_source.user_password or model.main_source.encryption:
        return None
    page = view.current_page()
    item = view.page_item_at_index(page)
    if not item:
        return None
    top = view.mapToScene(view.viewport().rect().topLeft()).y()
    return dict(path=model.path, page=page, zoom=view.zoom, fit=view.fit,
                x=view.horizontalScrollBar().value(), y=(top - item.y()) / max(1, item.h))


def remember(win, active, entries):
    settings = win.ctx.settings
    if not settings.value("session/restore", False, type=bool):
        return
    files = [entry for entry in entries if entry]
    settings.setValue("session/files", json.dumps(dict(files=files, active=active), ensure_ascii=False))
    settings.sync()


def restore_position(tab, entry):
    view = tab.view
    page = max(0, min(entry["page"], len(tab.model.pages)-1))
    view.go_to_page(page)
    if entry.get("fit") in ("width", "page"):
        view.set_fit(entry["fit"])
    else:
        view.set_zoom(entry["zoom"])
    item = view.page_item_at_index(page)
    if item:
        view.horizontalScrollBar().setValue(entry["x"])
        view.verticalScrollBar().setValue(round((item.y()+entry["y"]*item.h)*view.zoom))


def resume(win):
    settings = win.ctx.settings
    if win.tabs.count() or not settings.value("session/restore", False, type=bool):
        return
    try:
        data = json.loads(settings.value("session/files", "{}"))
        if not isinstance(data, dict) or not isinstance(data.get("files"), list):
            return
    except (TypeError, ValueError):
        return
    active = None
    skipped = 0
    for entry in data["files"]:
        try:
            path = entry["path"]
            if not isinstance(path, str) or not os.path.isfile(path):
                skipped += 1
                continue
            if any(t.model.path == path for t in win.tabs_list()):
                continue
            model = DocModel.open(path)
            if not model.path or model.main_source.encryption:
                continue
            tab = win.add_tab(model)
            if data.get("active") == path:
                active = tab
            if (isinstance(entry.get("page"), int) and isinstance(entry.get("x"), int)
                    and all(isinstance(entry.get(k), (int, float)) and abs(entry[k]) <= 32 for k in ("zoom", "y"))):
                tab.resume_position = entry
        except (ValueError, KeyError, OSError, TypeError, RuntimeError, NeedPassword, WrongPassword):
            skipped += 1
    if active:
        win.tabs.setCurrentWidget(active)
    if win.tab():
        restore_pending(win.tab())
    if skipped:
        win.toast.show_msg(f"Не удалось восстановить файлов — {skipped}. Проверьте путь или пароль.")


def restore_pending(tab):
    if not getattr(tab, "resume_position", None):
        return

    def apply():
        if tab.isVisible() and tab.resume_position:
            entry, tab.resume_position = tab.resume_position, None
            restore_position(tab, entry)
    QTimer.singleShot(0, tab, lambda: QTimer.singleShot(0, tab, apply))
