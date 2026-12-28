"""Контроль версии на диске и одна предыдущая копия для каждого пути."""
from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path


def same_file(a, b):
    if not a or not b:
        return False
    if os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b)):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def stamp(stat):
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def revision(path):
    try:
        # На Windows stat по имени и fstat по дескриптору могут по-разному
        # представлять идентификатор файла. Вся цепочка чтения, проверки
        # и повторного сохранения должна сравнивать одинаковые данные.
        if os.name == "nt":
            with open(path, "rb") as src:
                return stamp(os.fstat(src.fileno()))
        return stamp(os.stat(path))
    except FileNotFoundError:
        return None


def needs_confirmation(original, current, digest):
    """Решение до запуска записи. Проверку содержимого выполняет check_and_backup."""
    if original == current:
        return False
    # Finder и другие приложения могут менять атрибуты без правок PDF.
    # Если это всё ещё тот же файл того же размера, проверим его байты
    # в процессе сохранения. Без контрольной суммы пропускать вопрос нельзя.
    return not (digest and original and current and original[:3] == current[:3])


def backup_path(path):
    from .library import app_support_dir
    key = hashlib.sha256(os.fsencode(os.path.normcase(os.path.realpath(path)))).hexdigest()[:20]
    return Path(app_support_dir()) / "backups" / (key + ".pdf")


class ChangedOnDisk(Exception):
    pass


def check_and_backup(path, guard):
    expected = guard["revision"]
    if revision(path) != expected:
        raise ChangedOnDisk
    if expected is None:
        return
    dst = guard.get("backup")
    tmp = None
    try:
        with open(path, "rb") as src:
            if stamp(os.fstat(src.fileno())) != expected:
                raise ChangedOnDisk
            if dst:
                folder = Path(dst).parent
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=folder)
                with os.fdopen(fd, "wb") as file:
                    digest = hashlib.sha256()
                    while block := src.read(1024 * 1024):
                        digest.update(block)
                        file.write(block)
                    file.flush()
                    os.fsync(file.fileno())
            elif guard.get("digest"):
                digest = hashlib.file_digest(src, "sha256")
            if guard.get("digest") and digest.hexdigest() != guard["digest"]:
                raise ChangedOnDisk
        if revision(path) != expected:
            raise ChangedOnDisk
        if dst:
            os.replace(tmp, dst)
            tmp = None
    finally:
        if tmp:
            Path(tmp).unlink(missing_ok=True)
