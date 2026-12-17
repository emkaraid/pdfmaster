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
    return 0


def economical(cores, ram):
    return cores <= 2 or 0 < ram <= 5 * 1024**3


CORES = os.cpu_count() or 4
ECONOMY = economical(CORES, _ram())
WORKERS = 1 if ECONOMY else max(2, min(3, CORES // 3))
