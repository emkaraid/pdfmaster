"""Сжатие крупных JPEG-сканов, включая листы CamScanner с формальными 72 dpi."""
from __future__ import annotations

import io

import pymupdf as fitz
from PIL import Image, features

LABEL = "Сканы с телефона"


def _scans(doc: fitz.Document, indices=None):
    seen = set()
    for idx in range(len(doc)) if indices is None else indices:
        page = doc[idx]
        sheet = page.rect
        for item in page.get_images(full=True):
            xref, mask, width, height, bits, color, _, _, codec, _ = item
            if (not xref or xref in seen or mask or bits != 8 or codec != "DCTDecode"
                    or min(width, height) < 1500 or color not in ("DeviceRGB", "DeviceGray", "ICCBased")):
                continue
            if doc.xref_get_key(xref, "Filter") != ("name", "/DCTDecode"):
                continue
            if any(doc.xref_get_key(xref, key)[0] != "null"
                   for key in ("Mask", "SMask", "Decode", "DecodeParms")):
                continue
            # Мелкие иллюстрации и подписи в отдельных объектах сохраняем как есть.
            bounds = page.get_image_bbox(item)
            if bounds.is_infinite or (bounds & sheet).get_area() < 0.65 * sheet.get_area():
                continue
            seen.add(xref)
            yield xref, width, height


def scan_pages(doc: fitz.Document, indices) -> int:
    """Число листов с подходящими сканами, включая повторные вставки."""
    return sum(next(_scans(doc, [idx]), None) is not None for idx in indices)


def compress_scans(doc: fitz.Document, progress=None) -> int:
    """Заменяет только те сканы, где JPEG 2000 даёт выигрыш в размере."""
    if not features.check("jpg_2000"):
        raise RuntimeError("Для сжатия сканов требуется Pillow с поддержкой JPEG 2000.")
    changed = 0
    scans = list(_scans(doc))
    for pos, (xref, width, height) in enumerate(scans, 1):
        if progress:
            progress(pos, len(scans))
        original = doc.xref_stream_raw(xref)
        with Image.open(io.BytesIO(original), formats=["JPEG"]) as image:
            if image.mode not in ("RGB", "L") or image.size != (width, height):
                continue
            limits = (2050, 2930) if width <= height else (2930, 2050)
            image.thumbnail(limits, Image.Resampling.LANCZOS)
            encoded = io.BytesIO()
            # 85 — отношение к несжатым пикселям, а не процент качества JPEG.
            image.save(encoded, format="JPEG2000", quality_mode="rates", quality_layers=[85],
                       irreversible=True, mct=int(image.mode == "RGB"))
            if encoded.tell() >= len(original):
                continue
            doc.update_stream(xref, encoded.getvalue(), compress=False)
            doc.xref_set_key(xref, "Filter", "/JPXDecode")
            doc.xref_set_key(xref, "Width", str(image.width))
            doc.xref_set_key(xref, "Height", str(image.height))
            changed += 1

    if changed:
        ensure_version(doc)
    return changed


def ensure_version(doc):
    # JPXDecode появился в PDF 1.5. Версия в каталоге имеет приоритет над заголовком.
    if doc.metadata["format"] < "PDF 1.5":
        catalog = doc.pdf_catalog()
        version = doc.xref_get_key(catalog, "Version")[1]
        if version == "null" or version < "/1.5":
            doc.xref_set_key(catalog, "Version", "/1.5")
