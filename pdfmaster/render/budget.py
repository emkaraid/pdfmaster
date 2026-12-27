"""Ограничения памяти на маломощных компьютерах. Не меняют качество записи PDF."""
import os
import sys


def _ram():
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                        ("total", ctypes.c_uint64), ("other", ctypes.c_uint64 * 6)]

        status = Status()
        status.length = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.total
    if sys.platform == "darwin":
        import ctypes
        size = ctypes.c_uint64()
        length = ctypes.c_size_t(ctypes.sizeof(size))
        if ctypes.CDLL(None).sysctlbyname(b"hw.memsize", ctypes.byref(size),
                                         ctypes.byref(length), None, 0) == 0:
            return size.value
    return 0


def economical(cores, ram):
    return cores <= 2 or 0 < ram <= 5 * 1024**3


def worker_count(cores, ram):
    # Каждый исполнитель хранит свою копию PDF. На 8 ГБ экономим
    # одну копию, на мощных машинах оставляем отдельный процесс для просмотра.
    return 1 if economical(cores, ram) or 0 < ram <= 8 * 1024**3 else 2


CORES = os.cpu_count() or 4
RAM = _ram()
WORKERS = worker_count(CORES, RAM)
ECONOMY = WORKERS == 1
