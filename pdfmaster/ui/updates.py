"""«Проверить обновления»: только по кнопке пользователя.

Программа сама в сеть не ходит. По нажатию она спрашивает у GitHub последний
выпуск, и если он новее — скачивает установщик для этой системы в «Загрузки»
и открывает его.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import sys
import threading
import urllib.request

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox

from .progress import JobProgress

from ..version import parse, version

REPO = "emkaraid/pdfmaster"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"


def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _asset_suffix() -> str:
    return "-windows-setup.exe" if sys.platform.startswith("win") else "-mac.dmg"


def _release_info(tag, notes=""):
    if not isinstance(tag, str) or not re.fullmatch(r"v?\d+\.\d+\.\d+", tag):
        raise ValueError("Не удалось определить номер выпуска.")
    name = "PDFMaster" + _asset_suffix()
    return {"version": tag.lstrip("v"), "notes": notes or "",
            "url": f"https://github.com/{REPO}/releases/download/{tag}/{name}", "name": name, "size": 0}


def fetch_latest(timeout: float = 6.0) -> dict:
    """Резервный путь через API и одна повторная попытка при временном сбое."""
    ctx = _ctx()
    for attempt in range(3):
        try:
            if attempt == 1:
                req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json",
                                                           "User-Agent": "PDFMaster"})
                with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                    data = json.loads(r.read())
                if not isinstance(data, dict):
                    raise ValueError("Нет данных о выпуске")
                return _release_info(data.get("tag_name"), data.get("body"))
            req = urllib.request.Request(PAGE, method="HEAD", headers={"User-Agent": "PDFMaster"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
                final = r.geturl().rstrip("/")
            if not final.startswith(f"https://github.com/{REPO}/releases/tag/"):
                raise ValueError("Не удалось определить номер выпуска.")
            info = _release_info(final.rsplit("/", 1)[-1])
            if parse(info["version"]) > parse(version()):
                info["notes"] = f"Описание выпуска на GitHub\n{final}"
            return info
        except (OSError, ValueError) as exc:
            reason = getattr(exc, "reason", exc)
            if attempt == 2 or isinstance(reason, ssl.SSLCertVerificationError):
                raise


def installed_mac_version():
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    try:
        with open("/Applications/PDFMaster.app/Contents/Resources/pdfmaster/resources/VERSION",
                  encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


class _Bridge(QObject):
    done = Signal(object, object)       # результат, ошибка
    progress = Signal(int, int)


class Updater:
    def __init__(self, parent):
        self.parent = parent
        self.busy = False

    def check(self) -> None:
        if self.busy:
            return
        self.busy = True
        self.bridge = _Bridge()
        self.bridge.done.connect(self._checked)
        self.parent.statusBar().showMessage("Проверяю обновления PDFMaster…")

        def work():
            try:
                self.bridge.done.emit(fetch_latest(), None)
            except Exception as e:  # нет сети, GitHub недоступен
                self.bridge.done.emit(None, e)

        threading.Thread(target=work, daemon=True).start()

    def _checked(self, info, err) -> None:
        self.busy = False
        self.parent.statusBar().clearMessage()
        cur = version()
        if err is not None:
            box = QMessageBox(self.parent)
            box.setWindowTitle("Обновления")
            box.setText("Не удалось проверить обновления")
            reason = getattr(err, "reason", err)
            hint = ("GitHub не ответил вовремя." if isinstance(reason, TimeoutError) else
                    "Не удалось получить сведения о выпуске с GitHub.")
            box.setInformativeText(f"{hint} Можно повторить проверку позже. Установлена версия {cur}.")
            box.setDetailedText(str(err))
            retry = box.addButton("Повторить", QMessageBox.AcceptRole)
            box.addButton("Позже", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is retry:
                self.check()
            return
        installed = installed_mac_version()
        if installed and parse(installed) > parse(cur) and parse(installed) >= parse(info["version"]):
            QMessageBox.information(self.parent, "Обновления",
                                    f"Открыта версия {cur}. В «Программах» уже установлена {installed}.\n\n"
                                    "Сохраните изменения, завершите PDFMaster через ⌘Q и откройте его из «Программ».")
            return
        if not info["version"] or parse(info["version"]) <= parse(cur):
            QMessageBox.information(self.parent, "Обновления", f"У вас последняя версия ({cur}).")
            return
        if not info["url"]:
            QMessageBox.information(self.parent, "Обновления",
                                    f"Есть версия {info['version']}, но установщика для этой системы в ней нет.\n"
                                    f"Страница: {PAGE}")
            return
        box = QMessageBox(self.parent)
        box.setWindowTitle("Обновления")
        box.setText(f"Доступна новая версия {info['version']} (у вас {cur}).")
        notes = info["notes"].strip()
        if notes:
            box.setDetailedText(notes)
        box.setInformativeText(
            "Сохраните документы. Когда откроется образ, завершите PDFMaster через ⌘Q и перетащите приложение "
            "в «Программы» с заменой." if sys.platform == "darwin" else
            "Сохраните документы. После загрузки откроется установщик. Завершите установку и снова откройте PDFMaster.")
        ok = box.addButton("Скачать и открыть", QMessageBox.AcceptRole)
        box.addButton("Позже", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is ok:
            self._download(info)

    def _download(self, info) -> None:
        dest_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        try:
            os.makedirs(dest_dir, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self.parent, "Обновление", f"Не удалось открыть папку загрузок. {exc}")
            return
        self.busy = True
        dest = os.path.join(dest_dir, info["name"])
        # QProgressDialog.setValue() в модальном режиме обрабатывает события
        # повторно. При быстрой ошибке загрузки Qt мог удалить окно внутри setValue.
        prog = JobProgress(self.parent, "Обновление", "Скачиваю обновление…", cancellable=True)
        cancel = threading.Event()
        prog.rejected.connect(cancel.set)
        prog.show()

        def progress(got, total):
            if not cancel.is_set():
                prog.update_progress(got, total)

        bridge = self.bridge
        bridge.progress.connect(progress)
        bridge.done.disconnect()
        bridge.done.connect(lambda path, err: self._downloaded(prog, cancel.is_set(), path, err))

        def work():
            try:
                req = urllib.request.Request(info["url"], headers={"User-Agent": "PDFMaster"})
                tmp = dest + ".part"
                with urllib.request.urlopen(req, timeout=30, context=_ctx()) as r, open(tmp, "wb") as f:
                    total = int(r.headers.get("Content-Length") or info["size"] or 0)
                    got = 0
                    while True:
                        if cancel.is_set():
                            raise RuntimeError("отменено")
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        bridge.progress.emit(got, total)
                if cancel.is_set():
                    raise RuntimeError("отменено")
                if not got or (total and got != total):
                    raise RuntimeError("Установщик скачан не полностью. Повторите загрузку.")
                os.replace(tmp, dest)
                bridge.done.emit(dest, None)
            except Exception as e:
                try:
                    os.unlink(dest + ".part")
                except OSError:
                    pass
                bridge.done.emit(None, e)

        threading.Thread(target=work, daemon=True).start()

    def _downloaded(self, prog, canceled, path, err) -> None:
        self.busy = False
        prog.hide()
        prog.deleteLater()
        self.bridge.progress.disconnect()
        self.bridge.done.disconnect()
        if canceled:
            return
        if err is not None:
            if str(err) != "отменено":
                QMessageBox.warning(self.parent, "Обновление", f"Не удалось скачать: {err}")
            return
        if sys.platform.startswith("win"):
            QMessageBox.information(self.parent, "Обновление",
                                    "Установщик скачан. Программа закроется, и откроется установка новой версии.")
            if self.parent.close():
                os.startfile(path)  # noqa: S606 — пользователь подтвердил установку и закрыл документы
        else:
            subprocess.Popen(["open", path])
            QMessageBox.information(self.parent, "Обновление",
                                    "Образ с новой версией открыт. Завершите PDFMaster через ⌘Q и перетащите "
                                    "«PDFMaster» в «Программы» с заменой.")
