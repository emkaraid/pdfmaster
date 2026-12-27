"""Диспетчер процессов-исполнителей (сторона интерфейса).

Задачи ставятся в очередь с приоритетом; задача с тем же ключом заменяет
ещё не начатую (например, рендер листа при быстрой прокрутке). Результаты
приходят сигналом Qt в главный поток.
"""
from __future__ import annotations

import copy
import heapq
import itertools
import multiprocessing as mp
import os
import threading
from multiprocessing.connection import wait

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from ..core.model import asset_ids
from .budget import ECONOMY, WORKERS
from .worker import worker_main


# PNG можно повторно передать из модели. На время одной задачи бюджет мягкий.
WORKER_ASSET_BYTES = (16 if ECONOMY else 64) * 1024**2


LARGE_PDF = 24 * 1024**2


class _Proc:
    def __init__(self, ctx, idx: int, on_result):
        self.idx = idx
        self.conn, child = ctx.Pipe(duplex=True)
        self.proc = ctx.Process(target=worker_main, args=(child,), daemon=True, name=f"pdfm-worker-{idx}")
        self.proc.start()
        child.close()
        self.sids: set[str] = set()
        self.aids: dict[str, int] = {}  # порядок использования, размер PNG
        self.busy: dict | None = None
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._reader, args=(on_result,), daemon=True)
        self.thread.start()

    def _reader(self, on_result):
        while True:
            try:
                # В Windows при сбое во время spawn второй конец Pipe
                # может ещё оставаться открытым. Ждём и дескриптор процесса.
                ready = wait([self.conn, self.proc.sentinel])
                if self.conn not in ready:
                    on_result(self.idx, ("dead", -1))
                    return
                res = self.conn.recv()
            except (EOFError, OSError, ValueError):
                on_result(self.idx, ("dead", -1))
                return
            on_result(self.idx, res)
            del res

    def send(self, msg) -> None:
        with self.lock:
            if msg and msg[0] == "src" and len(msg[3]) >= LARGE_PDF:
                # Сериализовать десятки МБ вместе с командой не нужно.
                self.conn.send(("source_bytes", msg[1], msg[2], msg[4]))
                self.conn.send_bytes(msg[3])
            else:
                self.conn.send(msg)


class RenderService(QObject):
    """Результат: done(rid, result_tuple) или failed(rid, message)."""

    done = Signal(int, object)
    failed = Signal(int, str)
    _arrived = Signal(int, object)

    def __init__(self, workers: int | None = None, parent=None):
        super().__init__(parent)
        n = workers or WORKERS
        self._ctx = mp.get_context("spawn")
        self._ids = itertools.count(1)
        self._seq = itertools.count()
        self._heap: list = []
        self._discarded = 0
        self._by_key: dict = {}
        self._sources: dict[str, tuple] = {}
        self._assets: dict[str, bytes] = {}
        self._tabs: dict[int, tuple[set, set]] = {}
        self._retired_sources: set[str] = set()
        self._retired_assets: set[str] = set()
        self._cbs: dict[int, tuple] = {}
        self._stopping = False
        self._arrived.connect(self._on_arrived)
        self._limit = n
        self._procs = [_Proc(self._ctx, 0, self._from_thread)]

    def shutdown(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        for p in self._procs:
            try:
                p.send(None)
            except Exception:
                pass
        for p in self._procs:
            p.proc.join(timeout=1.0)
            if p.proc.is_alive():
                p.proc.terminate()
                p.proc.join(timeout=1.0)
            p.thread.join(timeout=1.0)
            p.conn.close()
            p.busy = None
            p.sids.clear()
            p.aids.clear()
        self._heap.clear()
        self._discarded = 0
        self._by_key.clear()
        self._cbs.clear()
        self._sources.clear()
        self._assets.clear()
        self._tabs.clear()
        self._retired_sources.clear()
        self._retired_assets.clear()

    # ------------------------------------------------------------ регистрация данных

    def add_source(self, sid: str, name: str, data: bytes, password: str | None) -> None:
        self._retired_sources.discard(sid)
        self._sources[sid] = (name, data, password)

    def add_asset(self, aid: str, png: bytes) -> None:
        self._retired_assets.discard(aid)
        self._assets[aid] = png

    def sync_tab(self, token: int, model=None) -> None:
        """Вкладка владеет данными всей доступной истории. None закрывает вкладку."""
        old_sids, old_aids = self._tabs.pop(token, (set(), set()))
        if model is not None:
            sids, aids = set(model.sources), set(model.assets)
            for sid in sids - old_sids:
                src = model.sources[sid]
                self.add_source(sid, src.name, src.data, src.password)
            for aid in aids - old_aids:
                self.add_asset(aid, model.assets[aid])
            self._tabs[token] = sids, aids
            old_sids -= sids
            old_aids -= aids
        if old_sids or old_aids:
            self.release(old_sids, old_aids, cancel_jobs=model is None)

    def release(self, sids, aids, *, cancel_jobs=True) -> None:
        sids, aids = set(sids), set(aids)
        for live_sids, live_aids in self._tabs.values():
            sids -= live_sids
            aids -= live_aids
        if cancel_jobs and sids:
            for _, _, job in self._heap:
                if job["alive"] and not sids.isdisjoint(job["sids"]):
                    self._discard(job)
            for p in self._procs:
                if p.busy and not sids.isdisjoint(p.busy["sids"]):
                    self._cbs.pop(p.busy["rid"], None)
                    p.busy["progress"] = None
        self._retired_sources.update(sids)
        self._retired_assets.update(aids)
        self._collect()

    def _collect(self) -> None:
        # Задача может пережить ветку истории, из которой была поставлена.
        if not (self._retired_sources or self._retired_assets):
            return
        sids, aids = self._retired_sources.copy(), self._retired_assets.copy()
        for _, _, job in self._heap:
            if job["alive"]:
                sids.difference_update(job["sids"])
                aids.difference_update(job["aids"])
        for p in self._procs:
            if p.busy:
                sids.difference_update(p.busy["sids"])
                aids.difference_update(p.busy["aids"])
        for sid in sids:
            self._sources.pop(sid, None)
        for aid in aids:
            self._assets.pop(aid, None)
        self._retired_sources -= sids
        self._retired_assets -= aids
        if sids or aids:
            for p in self._procs:
                if not p.busy:
                    self._trim_worker(p)

    def _trim_worker(self, p) -> None:
        # Не пишем в канал занятого процесса. Проверяем ещё раз после ответа.
        drop = p.sids - self._sources.keys()
        images = p.aids.keys() - self._assets.keys()
        size = sum(n for aid, n in p.aids.items() if aid not in images)
        for aid, n in p.aids.items():
            if size <= WORKER_ASSET_BYTES:
                break
            if aid not in images:
                images.add(aid)
                size -= n
        if drop or images:
            try:
                p.send(("release", drop, images))
            except OSError:
                return  # сигнал dead перезапустит процесс
            p.sids -= drop
            for aid in images:
                del p.aids[aid]

    # ------------------------------------------------------------ задачи

    def submit(self, msg_kind: str, args: tuple, sids=(), aids=(), priority: float = 0.0,
               key=None, callback=None, errback=None, dedicated: bool = False, progress=None) -> int:
        """Ставит задачу. Меньше priority — раньше. Возвращает rid."""
        if self._stopping:
            raise RuntimeError("Служба отрисовки остановлена")
        if msg_kind in ("save", "pair", "summary"):
            # Печать и сравнение передают также исходники и PNG старых правок.
            state = args[0]
            aids = asset_ids(state["objs"])
            sids = {r["src"] for r in state["pages"]} | {state["main"]}
            if msg_kind != "save" and args[1]:
                sids.add(args[1])
        elif msg_kind in ("render", "search", "lines") and (self._heap or any(p.busy for p in self._procs)):
            # Объекты правок в интерфейсе могут измениться до отправки в процесс.
            args = copy.deepcopy(args)
        rid = next(self._ids)
        job = {"rid": rid, "kind": msg_kind, "args": args, "sids": tuple(sids), "aids": tuple(aids),
               "key": key, "alive": True, "progress": progress}
        if key is not None:
            old = self._by_key.get(key)
            if old is not None and old["alive"]:
                self._discard(old)
            self._by_key[key] = job
        if callback or errback:
            self._cbs[rid] = (callback, errback)
        heapq.heappush(self._heap, (priority, next(self._seq), job))
        self._pump()
        return rid

    def _discard(self, job) -> None:
        self._cbs.pop(job["rid"], None)
        if self._by_key.get(job["key"]) is job:
            del self._by_key[job["key"]]
        job.clear()
        job["alive"] = False
        self._discarded += 1

    def cancel(self, key) -> None:
        for p in self._procs:
            if p.busy and p.busy["key"] == key:
                self._cbs.pop(p.busy["rid"], None)
                p.busy["progress"] = None
        job = self._by_key.pop(key, None)
        if job is not None and job["alive"]:
            self._discard(job)
            self._collect()

    def cancel_prefix(self, prefix) -> None:
        for k in [k for k in self._by_key if isinstance(k, tuple) and k[:len(prefix)] == prefix]:
            self.cancel(k)

    def _wait_for_source(self, job, idle):
        if len(job["sids"]) != 1 or job["kind"] not in ("render", "lines", "scale", "profile", "scan"):
            return False
        sid = job["sids"][0]
        if sid not in self._sources or len(self._sources[sid][1]) < LARGE_PDF:
            return False
        return (not any(sid in p.sids for p in idle)
                and any(sid in p.sids and p.busy and p.busy["kind"] in ("render", "lines", "scale", "profile")
                        for p in self._procs))

    def _pump(self) -> None:
        if self._stopping:
            return
        self._collect()
        if self._discarded > 64 and self._discarded * 2 > len(self._heap):
            self._heap = [entry for entry in self._heap if entry[2]["alive"]]
            heapq.heapify(self._heap)
            self._discarded = 0
        while self._heap:
            idle = [p for p in self._procs if p.busy is None]
            if not idle and len(self._procs) >= self._limit:
                return
            deferred = []
            job = None
            while self._heap:
                entry = heapq.heappop(self._heap)
                j = entry[2]
                if not j["alive"]:
                    self._discarded -= 1
                    continue
                # Миниатюры и растр одного тяжёлого скана используют одну
                # копию. Долгий поиск и сохранение не блокируют отрисовку.
                if (j["kind"] == "recent" and not idle) or self._wait_for_source(j, idle):
                    deferred.append(entry)
                    continue
                job = j
                break
            for entry in deferred:
                heapq.heappush(self._heap, entry)
            if job is None:
                return
            if not idle:
                p = _Proc(self._ctx, max(proc.idx for proc in self._procs) + 1, self._from_thread)
                self._procs.append(p)
            else:
                p = min(idle, key=lambda proc: sum(len(self._sources[sid][1]) for sid in job["sids"]
                                                   if sid in self._sources and sid not in proc.sids))
            if job["key"] is not None and self._by_key.get(job["key"]) is job:
                del self._by_key[job["key"]]
            # Без PNG печать может исчезнуть из результата без ошибки в BakeContext.
            if any(aid not in self._assets for aid in job["aids"]):
                self._fail(job["rid"], "Не найдены данные изображения")
                QTimer.singleShot(0, self, self._pump)
                continue
            try:
                for sid in job["sids"]:
                    if sid not in p.sids and sid in self._sources:
                        name, data, pw = self._sources[sid]
                        p.send(("src", sid, name, data, pw))
                        p.sids.add(sid)
                for aid in job["aids"]:
                    if aid in p.aids:
                        p.aids[aid] = p.aids.pop(aid)
                    else:
                        p.send(("asset", aid, self._assets[aid]))
                        p.aids[aid] = len(self._assets[aid])
                p.busy = job
                p.send((job["kind"], job["rid"]) + tuple(job["args"]))
                del job["args"]
            except Exception as e:  # процесс умер — перезапустим
                p.busy = None
                self._restart(p)
                self._fail(job["rid"], f"исполнитель недоступен: {e}")
                QTimer.singleShot(0, self, self._pump)
                return

    def _restart(self, p: _Proc) -> None:
        i = self._procs.index(p)
        try:
            p.proc.terminate()
            p.proc.join(timeout=1.0)
            p.conn.close()
        except Exception:
            pass
        # Запоздалый dead от старого процесса не должен останавливать новый.
        self._procs[i] = _Proc(self._ctx, max(x.idx for x in self._procs) + 1, self._from_thread)

    def _from_thread(self, idx: int, res) -> None:
        if not self._stopping:
            self._arrived.emit(idx, res)

    @Slot(int, object)
    def _on_arrived(self, idx: int, res) -> None:
        p = next((x for x in self._procs if x.idx == idx), None)
        if self._stopping or p is None:
            return
        if res[0] == "source_error":
            p.sids.discard(res[1])
            if p.busy:
                p.busy["source_error"] = res[2]
            return
        if res[0] == "progress":
            job = p.busy
            if job and job["rid"] == res[1] and res[1] in self._cbs and job["progress"]:
                job["progress"](*res[2:])
            return
        if res[0] == "dead":
            job = p.busy
            p.busy = None
            self._restart(p)
            if job:
                self._fail(job["rid"], "процесс отрисовки завершился аварийно")
            self._pump()
            return
        rid = res[1]
        if not p.busy or p.busy["rid"] != rid:
            return  # служебная ошибка или запоздалый ответ
        source_error = p.busy.get("source_error")
        p.busy = None
        self._collect()
        self._trim_worker(p)
        if source_error:
            self._fail(rid, source_error)
        elif res[0] == "error":
            self._fail(rid, res[2] + ("\n" + res[3] if len(res) > 3 and os.environ.get("PDFM_DEBUG") else ""))
        else:
            cb = self._cbs.pop(rid, None)
            if cb and cb[0]:
                try:
                    cb[0](res)
                except Exception:
                    import traceback
                    traceback.print_exc()
            self.done.emit(rid, res)
        self._pump()

    def _fail(self, rid: int, msg: str) -> None:
        cb = self._cbs.pop(rid, None)
        if cb and cb[1]:
            try:
                cb[1](msg)
            except Exception:
                pass
        self.failed.emit(rid, msg)
