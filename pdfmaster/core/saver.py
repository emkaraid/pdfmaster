"""Сборка итогового PDF и атомарная запись на диск."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import tempfile

import pymupdf as fitz

from . import fileguard
from .bake import BakeContext, bake_page

# Варианты сжатия при сохранении. Нарочно без «агрессивных» режимов:
# ниже 150 dpi / JPEG 75 картинки не опускаем.
COMPRESS = {
    "none": None,
    "gentle": {"dpi_threshold": 260, "dpi_target": 200, "quality": 85, "label": "Бережно (200 dpi, JPEG 85)"},
    "medium": {"dpi_threshold": 190, "dpi_target": 150, "quality": 75, "label": "Средне (150 dpi, JPEG 75)"},
}


def _form_selection(doc, order):
    """Сохраняем дерево только тех полей, виджеты которых попадут в новый PDF.

    select() меняет и косвенные массивы /Kids. Самой ссылки на /AcroForm
    недостаточно для полей с несколькими виджетами.
    """
    cat = doc.pdf_catalog()
    if doc.xref_get_key(cat, "AcroForm/XFA")[0] != "null" and len(order) < len(doc):
        raise ValueError("Часть динамической формы XFA нельзя извлечь без потери данных.")
    keep, children, roots = set(), {}, {}
    for index in order:
        for xref, kind, _ in doc[index].annot_xrefs():
            if kind != fitz.PDF_ANNOT_WIDGET:
                continue
            seen = set()
            while xref not in keep:
                seen.add(xref)
                keep.add(xref)
                typ, parent = doc.xref_get_key(xref, "Parent")
                if typ != "xref":
                    roots[xref] = None
                    break
                parent = int(parent.split()[0])
                if parent in seen:
                    raise ValueError("В документе повреждены связи полей формы.")
                children.setdefault(parent, {})[xref] = None
                xref = parent
    if not roots:
        return None

    def filtered(xref, name, allowed):
        kind, value = doc.xref_get_key(xref, name)
        if kind == "xref":
            value = doc.xref_object(int(value.split()[0]))
        # Сохраняем исходную последовательность, включая порядок радиокнопок.
        refs = {int(n): None for n in re.findall(r"(\d+)\s+\d+\s+R", value) if int(n) in allowed}
        if name != "AcroForm/CO":
            refs.update(allowed)
        return "[" + " ".join(f"{n} 0 R" for n in refs) + "]"

    fields = filtered(cat, "AcroForm/Fields", roots)
    kids = {xref: filtered(xref, "Kids", refs) for xref, refs in children.items()}
    co = None
    if doc.xref_get_key(cat, "AcroForm/CO")[0] != "null":
        co = filtered(cat, "AcroForm/CO", keep)
    kind, value = doc.xref_get_key(cat, "AcroForm")
    # xref_set_key не меняет вложенный ключ через косвенную ссылку.
    if kind == "xref":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    return value, fields, kids, co


def _select(doc, order, extract):
    # MuPDF select() пересоздаёт каталог. Сохраняем исходные ссылки на
    # файлы (включая /Desc, /UF, /Params), без повторной упаковки потоков.
    cat = doc.pdf_catalog()
    saved = {}
    if not extract:
        for key in ("Names/EmbeddedFiles", "AF", "Collection"):
            kind, value = doc.xref_get_key(cat, key)
            if kind != "null":
                saved[key] = value
    form = _form_selection(doc, order) if doc.is_form_pdf else None
    doc.select(order)
    if form:
        value, fields, kids, co = form
        cat = doc.pdf_catalog()
        doc.xref_set_key(cat, "AcroForm", value)
        doc.xref_set_key(cat, "AcroForm/Fields", fields)
        if co is not None:
            doc.xref_set_key(cat, "AcroForm/CO", co)
        for xref, array in kids.items():
            doc.xref_set_key(xref, "Kids", array)
        if not doc.is_form_pdf:
            raise ValueError("Не удалось сохранить поля формы. Исходный PDF не изменён.")
    for key, value in saved.items():
        doc.xref_set_key(doc.pdf_catalog(), key, value)


def _attachments(doc):
    return sorted((name, hashlib.sha256(doc.embfile_get(i)).digest())
                  for i, name in enumerate(doc.embfile_names()))


def build_document(sources: dict, state: dict, assets: dict, page_ids: list[str] | None = None) -> fitz.Document:
    """Собирает новый fitz.Document по состоянию модели.

    Основа — копия главного исходника: так сохраняются закладки, ссылки,
    метаданные, формы. Листы других исходников вставляются целиком
    (одной операцией на исходник, чтобы шрифты не дублировались), затем
    select() оставляет и упорядочивает нужные.
    """
    main = sources[state["main"]]
    pages = state["pages"]
    if page_ids is not None:
        keep = set(page_ids)
        pages = [p for p in pages if p["id"] in keep]
    if not pages:
        raise ValueError("Нет листов для сохранения")
    out = fitz.open(stream=main.data, filetype="pdf")
    if out.needs_pass:
        out.authenticate(main.password or "")
    offsets: dict[str, int] = {state["main"]: 0}
    used: set[tuple[str, int]] = set()
    order: list[int] = []
    for ref in pages:
        key = (ref["src"], ref["idx"])
        if key in used:
            # тот же лист второй раз — нужна отдельная копия
            out.insert_pdf(sources[ref["src"]].doc, from_page=ref["idx"], to_page=ref["idx"])
            order.append(out.page_count - 1)
            continue
        used.add(key)
        if ref["src"] not in offsets:
            offsets[ref["src"]] = out.page_count
            out.insert_pdf(sources[ref["src"]].doc)
        order.append(offsets[ref["src"]] + ref["idx"])
    if order != list(range(out.page_count)) or page_ids is not None:
        _select(out, order, page_ids is not None)
    ctx = BakeContext(assets=assets)
    objs = state.get("objs", {})
    for i, ref in enumerate(pages):
        page = out[i]
        base = sources[ref["src"]].doc[ref["idx"]].rotation
        rot = (base + ref["rot"]) % 360
        if page.rotation != rot:
            page.set_rotation(rot)
        po = objs.get(ref["id"])
        if po:
            bake_page(page, po, ctx)
    return out


def _uses_substitute_fonts(state: dict, page_ids=None) -> bool:
    for pid, lst in state.get("objs", {}).items():
        if page_ids is not None and pid not in page_ids:
            continue
        for o in lst:
            if o.get("t") in ("edit", "text", "scan"):
                return True
    return False


def save_options(main, options: dict) -> dict:
    """Параметры fitz.Document.save()."""
    comp = COMPRESS.get(options.get("compress") or "none")
    kw = dict(garbage=3, deflate=True)
    if comp:
        kw.update(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True,
                  clean=True, use_objstms=1)
    # зашифрованный паролем на открытие файл сохраняем с тем же паролем;
    # ограничения «только чтение» без пароля снимаем (об этом предупреждаем в интерфейсе)
    if getattr(main, "user_password", False) and main.password and not options.get("print_temp"):
        kw.update(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=main.password,
                  owner_pw=main.password + secrets.token_hex(4))
    else:
        kw.update(encryption=fitz.PDF_ENCRYPT_NONE)
    return kw


def write_atomic(path: str, writer, guard=None, *, verify=None) -> dict:
    """writer(tmp_path) пишет файл; затем он атомарно заменяет path."""
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".pdfm-tmp", dir=d)
    os.close(fd)
    try:
        writer(tmp)
        with open(tmp, "rb+") as f:
            os.fsync(f.fileno())
        # На Windows MuPDF может оставить открытым повреждённый файл.
        if os.name == "nt":
            with open(tmp, "rb") as f:
                check = fitz.open(stream=f.read(), filetype="pdf")
        else:
            check = fitz.open(tmp, filetype="pdf")
        with check:
            if verify is not None:
                verify(check)
            n = check.page_count
        if n <= 0:
            raise IOError("записанный файл пуст")
        info = {}
        if guard is not None:
            with open(tmp, "rb") as f:
                info["disk_digest"] = hashlib.file_digest(f, "sha256").hexdigest()
            fileguard.check_and_backup(path, guard)
        try:
            st = os.stat(path)
            os.chmod(tmp, st.st_mode & 0o7777)
        except FileNotFoundError:
            os.chmod(tmp, 0o644)
        if guard is not None and fileguard.revision(path) != guard["revision"]:
            raise fileguard.ChangedOnDisk
        os.replace(tmp, path)
        if guard is not None:
            info["disk_revision"] = fileguard.revision(path)
        try:  # fsync каталога — чтобы переименование пережило сбой питания
            dfd = os.open(d, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError:
            pass
        return info
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save(sources: dict, state: dict, assets: dict, path: str, options: dict | None = None,
         page_ids: list[str] | None = None, progress=None) -> dict:
    """Сохраняет документ в path. Возвращает сведения о результате."""
    options = options or {}
    main = sources[state["main"]]
    pristine = options.get("pristine") and page_ids is None
    comp = COMPRESS.get(options.get("compress") or "none")
    opt = options.get("optimize")
    if pristine and not comp and not opt and not options.get("sheets") and not main.restricted:
        # ничего не менялось — пишем исходные байты как есть
        def copy_original(tmp):
            with open(tmp, "wb") as file:
                file.write(main.data)
        details = write_atomic(path, copy_original, options.get("guard"))
        return {"size": len(main.data), "pages": main.page_count, **details}
    with build_document(sources, state, assets, page_ids) as doc:
        if _uses_substitute_fonts(state, set(page_ids) if page_ids else None):
            try:
                doc.subset_fonts()
            except Exception:
                pass
        if comp:
            try:
                doc.rewrite_images(dpi_threshold=comp["dpi_threshold"], dpi_target=comp["dpi_target"],
                                   quality=comp["quality"], lossy=True, lossless=True, bitonal=False)
            except Exception:
                pass
        kw = save_options(main, options)
        details = {}
        if options.get("sheets"):
            from .sheets import process
            details["sheets"] = process(doc, options["sheets"], progress)
        if opt:
            from . import optimize
            details = optimize.apply(doc, opt, progress)
            kw.update(optimize.save_kwargs(opt))
        n = len(state["pages"]) if page_ids is None else len(set(page_ids))
        remove = opt and opt.get("remove_attachments") and not (opt.get("phone_scans") or opt.get("target"))
        attachments = [] if page_ids is not None or remove else _attachments(main.doc)

        def verify(check):
            if check.needs_pass and not check.authenticate(main.password or ""):
                raise IOError("Не удалось открыть сохранённую копию с исходным паролем.")
            if check.page_count != n:
                raise IOError("После записи изменилось число страниц. Файл не заменён.")
            if _attachments(check) != attachments:
                raise IOError("Состав или содержимое вложений изменилось. Файл не заменён.")

        details.update(write_atomic(path, lambda tmp: doc.save(tmp, **kw), options.get("guard"), verify=verify))
    return {"size": os.path.getsize(path), "pages": n, **details}
