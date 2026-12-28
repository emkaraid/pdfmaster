"""Локальные черновики вкладок. Исходники сохраняются один раз, правки — отдельно."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QMessageBox

from ..core.library import app_support_dir
from ..core.model import DocModel, new_id
from .dialogs import message_filename


def root():
    return Path(app_support_dir()) / "recovery"


def write(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".writing-")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def remove(directory, lock):
    try:
        for path in directory.iterdir():
            if path.name != "active.lock" and path.is_file():
                path.unlink()
    finally:
        lock.unlock()
    directory.rmdir()


class Draft:
    def __init__(self, tab):
        self.tab = tab
        self.directory = self.lock = None
        self.timer = QTimer(tab, singleShot=True, interval=1200)
        self.timer.timeout.connect(self.flush)
        self.warned = False
        tab.model.listeners.append(self.schedule)
        self.live = False
        tab.view.editingChanged.connect(self.finished_edit)
        self.schedule()

    def typing(self):
        self.live = True
        if not self.timer.isActive():
            self.timer.start()

    def finished_edit(self):
        if self.tab.view.editing is None:
            self.live = False
            self.schedule()

    def schedule(self):
        if not self.tab.model.dirty:
            self.clear()
        elif not self.timer.isActive():
            self.timer.start()

    def clear(self):
        self.timer.stop()
        if self.directory:
            try:
                remove(self.directory, self.lock)
            except OSError:
                self.tab.toast("Не удалось удалить временный черновик")
            self.directory = self.lock = None

    def flush(self):
        m = self.tab.model
        edit = self.tab.view.editing if self.live else None
        if not m.dirty and not edit:
            self.clear()
            return False
        state = m.job_state()
        if edit and edit.editor is not None:
            text = edit.editor.toPlainText()
            obj = dict(edit.obj, text=text.replace("\n", " ") if edit.kind == "line" else text)
            items = state["objs"].setdefault(edit.pid, [])
            items[:] = [o for o in items if o["id"] != obj["id"]]
            if edit.kind != "text" or text.strip():
                items.append(obj)
        used = {p["src"] for p in state["pages"]} | {m.main}
        if any(m.sources[k].user_password or m.sources[k].password or m.sources[k].encryption for k in used):
            self.clear()
            if not self.warned:
                self.tab.toast("Для защищённых документов автовосстановление отключено")
                self.warned = True
            return False
        try:
            if not self.directory:
                root().mkdir(exist_ok=True, mode=0o700)
                path = Path(tempfile.mkdtemp(prefix="tab-", dir=root()))
                lock = QLockFile(str(path / "active.lock"))
                lock.setStaleLockTime(0)
                if not lock.tryLock(0):
                    raise OSError("Черновик занят")
                self.directory, self.lock = path, lock
            directory = self.directory
            state["name"] = m.name
            state["sources"] = {k: m.sources[k].name for k in sorted(used)}
            state["assets"] = sorted({o["asset"] for objects in state["objs"].values()
                                      for o in objects if "asset" in o})
            for key in [*state["sources"], *state["assets"]]:
                path = directory / key
                if not path.exists():
                    write(path, m.sources[key].data if key in used else m.assets[key])
            write(directory / "draft.json", json.dumps(state, ensure_ascii=False).encode())
            return True
        except (OSError, ValueError, TypeError):
            if not self.warned:
                self.tab.toast("Не удалось создать черновик. Сохраните изменения вручную.")
                self.warned = True
            return False


def restore(directory, state):
    m = DocModel()
    def data(key):
        if not key.isascii() or not key.isalnum() or (directory / key).is_symlink():
            raise ValueError("Повреждён черновик")
        return (directory / key).read_bytes()
    sources = {k: m.add_source(data(k), name) for k, name in state["sources"].items()}
    m.main = sources[state["main"]]
    name = Path(state["name"]).stem.removesuffix(" — восстановлено")
    m.name = name + " — восстановлено.pdf"
    for key in state["assets"]:
        if m.add_asset(data(key)) != key:
            raise ValueError("Повреждено изображение в черновике")
    for p in state["pages"]:
        pid = new_id("p")
        sid = sources[p["src"]]
        if not 0 <= p["idx"] < m.sources[sid].page_count:
            raise ValueError("Повреждён список листов")
        m.pages.append(dict(p, id=pid, src=sid))
        for obj in state["objs"].get(p["id"], ()):
            m.objs.setdefault(pid, []).append(dict(obj, id=new_id("o")))
    m.reset_history(saved=False)
    return m


def recover(win, manual=False):
    found = False
    for directory in sorted(root().glob("tab-*")):
        if directory.is_symlink() or not directory.is_dir():
            continue
        lock = QLockFile(str(directory / "active.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            continue
        try:
            path = directory / "draft.json"
            if not path.exists():
                remove(directory, lock)
                continue
            found = True
            state = json.loads(path.read_bytes())
            box = QMessageBox(win)
            box.setWindowTitle("Восстановление после сбоя")
            box.setText("Остались несохранённые изменения")
            name = message_filename(box, state["name"])
            box.setInformativeText(f"Открыть «{name}» как отдельную копию?")
            yes = box.addButton("Восстановить", QMessageBox.AcceptRole)
            discard = box.addButton("Удалить черновик", QMessageBox.DestructiveRole)
            box.addButton("Позже", QMessageBox.RejectRole)
            box.setDefaultButton(yes)
            box.exec()
            if box.clickedButton() is yes:
                tab = win.add_tab(restore(directory, state))
                tab.draft.timer.stop()
                # Идентификаторы источников в новой сессии другие. Сохраняем
                # новый набор в своей папке до удаления предыдущего.
                if tab.draft.flush():
                    remove(directory, lock)
            elif box.clickedButton() is discard:
                remove(directory, lock)
        except Exception as exc:
            QMessageBox.warning(win, "Восстановление", f"Не удалось прочитать черновик. {exc}")
        finally:
            if lock.isLocked():
                lock.unlock()
    if manual and not found:
        win.toast.show_msg("Нет черновиков после сбоя")
