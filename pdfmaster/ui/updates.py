"""Проверка обновлений. Фоновая проверка только уведомляет о новом выпуске."""
from __future__ import annotations

import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox

from ..version import parse, version
from .progress import JobProgress

REPO = "emkaraid/pdfmaster"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases"
API = f"{RELEASES_API}/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
WEEK = 7 * 24 * 60 * 60


def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _asset_suffix() -> str:
    return "-windows-setup.exe" if sys.platform.startswith("win") else "-mac.dmg"


def _release_info(tag, notes=""):
    if not isinstance(tag, str) or not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("Не удалось определить номер выпуска.")
    name = "PDFMaster" + _asset_suffix()
    return {"tag": tag, "version": tag.lstrip("v"), "notes": notes or "",
            "page": f"https://github.com/{REPO}/releases/tag/{tag}",
            "url": f"https://github.com/{REPO}/releases/download/{tag}/{name}", "name": name, "size": 0}


def _github_release(url, timeout, ctx):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "PDFMaster"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        if r.geturl() != url:
            raise ValueError("Неожиданный адрес ответа GitHub.")
        data = json.loads(r.read())
    if not isinstance(data, dict):
        raise ValueError("Нет данных о выпуске")
    return data


def _official_sha256(info, ctx):
    tag = info["tag"]
    data = _github_release(f"{RELEASES_API}/tags/{tag}", 10, ctx)
    if data.get("tag_name") != tag:
        raise ValueError("GitHub вернул сведения о другом выпуске.")
    assets = data.get("assets")
    if not isinstance(assets, list):
        raise ValueError("GitHub не вернул список файлов выпуска.")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == info["name"]]
    if len(matches) != 1:
        raise ValueError(f"Не удалось однозначно определить файл {info['name']} на GitHub.")
    digest = matches[0].get("digest")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise ValueError("GitHub не предоставил корректную контрольную сумму SHA-256.")
    return digest[7:].lower()


def fetch_latest(timeout: float = 6.0) -> dict:
    """Резервный путь через API и одна повторная попытка при временном сбое."""
    ctx = _ctx()
    for attempt in range(3):
        try:
            if attempt == 1:
                data = _github_release(API, timeout, ctx)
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


def _download_verified(info, dest_dir, cancel, progress):
    ctx = _ctx()
    try:
        expected = _official_sha256(info, ctx)
    except Exception as exc:
        raise ValueError(f"Не удалось подтвердить SHA-256 установщика на GitHub. {exc}") from exc
    if cancel.is_set():
        return None
    dest = os.path.join(dest_dir, info["name"])
    req = urllib.request.Request(info["url"], headers={"User-Agent": "PDFMaster"})
    digest = hashlib.sha256()
    tmp = None
    try:
        with urllib.request.urlopen(req, timeout=30, context=ctx) as r, \
                tempfile.NamedTemporaryFile(dir=dest_dir, suffix=".part", delete=False) as f:
            tmp = f.name
            total = int(r.headers.get("Content-Length") or info["size"] or 0)
            got = 0
            while not cancel.is_set():
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                progress(got, total)
        if cancel.is_set():
            return None
        if not got or (total and got != total):
            raise ValueError("Установщик скачан не полностью. Повторите загрузку.")
        if digest.hexdigest() != expected:
            raise ValueError("Контрольная сумма SHA-256 не совпала с указанной на GitHub.")
        os.replace(tmp, dest)
        tmp = None
        return dest
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass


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


class Updater(QObject):
    def __init__(self, parent):
        super().__init__()
        self.parent = parent
        self.busy = False
        self._background = False
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.maybe_check)

    def _weekly_enabled(self):
        return self.parent.ctx.settings.value("updates/weekly", False, type=bool)

    def maybe_check(self) -> None:
        self._timer.stop()
        if not self._weekly_enabled():
            return
        settings = self.parent.ctx.settings
        now = int(time.time())
        try:
            last = int(settings.value("updates/last_attempt", 0))
        except (ValueError, TypeError, OverflowError):
            last = 0
        if 0 < last <= now < last + WEEK:
            self._timer.start((last + WEEK - now) * 1000)
            return
        if self.busy:
            self._timer.start(60_000)
            return
        # Ограничиваем и неудачные попытки при частых перезапусках.
        settings.setValue("updates/last_attempt", now)
        self._timer.start(WEEK * 1000)
        self._start_check(background=True)

    def check(self) -> None:
        if self.busy:
            if self._background:
                self._background = False
                self.parent.statusBar().showMessage("Проверяю обновления PDFMaster…")
            return
        self._start_check(background=False)

    def _start_check(self, background) -> None:
        self._background = background
        self.busy = True
        bridge = self.bridge = _Bridge()
        bridge.done.connect(self._checked)
        if not background:
            self.parent.statusBar().showMessage("Проверяю обновления PDFMaster…")

        def work():
            try:
                bridge.done.emit(fetch_latest(), None)
            except Exception as e:  # нет сети, GitHub недоступен
                bridge.done.emit(None, e)

        threading.Thread(target=work, daemon=True).start()

    def _release_message(self, text, page, detail="", retry=False) -> None:
        box = QMessageBox(self.parent)
        box.setWindowTitle("Обновления")
        box.setText(text)
        if detail:
            box.setDetailedText(detail)
        again = box.addButton("Повторить", QMessageBox.AcceptRole) if retry else None
        release = box.addButton("Открыть выпуск на GitHub", QMessageBox.ActionRole)
        later = box.addButton("Позже", QMessageBox.RejectRole)
        box.setDefaultButton(later)
        box.exec()
        if box.clickedButton() is release:
            if not QDesktopServices.openUrl(QUrl(page)):
                QMessageBox.warning(self.parent, "Обновления", f"Откройте страницу в браузере:\n{page}")
        elif retry and box.clickedButton() is again:
            self.check()

    def _checked(self, info, err) -> None:
        self.busy = False
        if self._background:
            self._background = False
            if err is None and self._weekly_enabled():
                newest = parse(info["version"])
                if newest > parse(version()) and newest > parse(installed_mac_version() or "0"):
                    self._release_message(
                        f"Доступна версия PDFMaster {info['version']}. "
                        "Чтобы скачать её, выберите «Проверить обновления».",
                        info["page"], info["notes"])
            return
        self.parent.statusBar().clearMessage()
        cur = version()
        if err is not None:
            reason = getattr(err, "reason", err)
            hint = ("GitHub не ответил вовремя." if isinstance(reason, TimeoutError) else
                    "Не удалось получить сведения о выпуске с GitHub.")
            self._release_message(f"Не удалось проверить обновления. {hint}\nУстановлена версия {cur}.",
                                  PAGE, str(err), retry=True)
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
            self._release_message(f"В выпуске {info['version']} нет установщика для этой системы.",
                                  info["page"])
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
            self._release_message("Не удалось открыть папку загрузок.", info.get("page", PAGE), str(exc))
            return
        try:
            release = _release_info(info.get("tag"))
        except ValueError:
            QMessageBox.warning(self.parent, "Обновление", "Сведения о выпуске получены не полностью.")
            return
        if any(info.get(k) != release[k] for k in ("name", "url", "version")):
            self._release_message("Сведения об установщике не соответствуют выпуску.", release["page"])
            return
        self.busy = True
        # QProgressDialog.setValue() в модальном режиме обрабатывает события
        # повторно. При быстрой ошибке загрузки Qt мог удалить окно внутри setValue.
        prog = JobProgress(self.parent, "Обновление", "Скачиваю обновление…", cancellable=True)
        cancel = threading.Event()
        prog.rejected.connect(cancel.set)
        prog.show()

        def progress(got, total):
            if not cancel.is_set():
                prog.update_progress(got, total)

        bridge = self.bridge = _Bridge()
        bridge.progress.connect(progress)
        bridge.done.connect(lambda path, err: self._downloaded(
            prog, cancel.is_set(), path, err, release["page"]))

        def work():
            try:
                path = _download_verified(release, dest_dir, cancel, bridge.progress.emit)
            except Exception as exc:
                bridge.done.emit(None, exc)
            else:
                bridge.done.emit(path, None)

        threading.Thread(target=work, daemon=True).start()

    def _downloaded(self, prog, canceled, path, err, page) -> None:
        self.busy = False
        prog.hide()
        prog.deleteLater()
        self.bridge.progress.disconnect()
        self.bridge.done.disconnect()
        if canceled:
            return
        if err is not None or not path:
            self._release_message(f"Установщик не запущен.\n{err}", page)
            return
        if sys.platform.startswith("win"):
            QMessageBox.information(self.parent, "Обновление",
                                    "Установщик скачан. Программа закроется, и откроется установка новой версии.")
            if self.parent.close():
                os.startfile(path)
        else:
            subprocess.Popen(["open", path])
            QMessageBox.information(self.parent, "Обновление",
                                    "Образ с новой версией открыт. Завершите PDFMaster через ⌘Q и перетащите "
                                    "«PDFMaster» в «Программы» с заменой.")
