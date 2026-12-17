"""Подбор параметров JPEG 2000 по бюджету, общему для всего документа."""
import io
import math

import pymupdf as fitz
from PIL import Image

from . import phone_scans


def candidates(doc):
    seen = set()
    for page in doc:
        for x, mask, w, h, bits, color, _, _, codec, _ in page.get_images(full=True):
            if (not x or x in seen or mask or min(w, h) < 400 or bits != 8
                    or w*h > 75_000_000 or codec not in ("DCTDecode", "JPXDecode", "FlateDecode")
                    or color not in ("DeviceRGB", "DeviceGray", "ICCBased")):
                continue
            seen.add(x)
            if any(doc.xref_get_key(x, key)[0] != "null" for key in ("Mask", "SMask", "Decode", "ImageMask")):
                continue
            size = len(doc.xref_stream_raw(x))
            if size > 20000:
                yield x, size, min(w*h, 9_000_000)


def plan(doc, limit):
    items = list(candidates(doc))
    # Часть файла, которую сжатием изображений уменьшить нельзя.
    total = len(doc.tobytes(garbage=3, deflate=True))
    if total <= limit:
        return {}
    budget = max(0, limit - total + sum(n for _, n, _ in items) - 1024 - len(items)*48)
    # Не тратим бюджет на картинки, исходный размер которых и так меньше их доли.
    weights = {x: math.sqrt(pixels*n) for x, n, pixels in items}
    while weights:
        unit = budget / sum(weights.values())
        small = [(x, n) for x, n, _ in items if x in weights and n <= unit * weights[x]]
        if not small:
            break
        for x, n in small:
            budget -= n
            del weights[x]
    return {x: int(unit*w*.982) for x, w in weights.items()}


def encode(doc, x, budget):
    pix = fitz.Pixmap(doc, x)
    if pix.n not in (1, 3) or pix.alpha:
        return False
    mode = "RGB" if pix.n == 3 else "L"
    image = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    channels = pix.n
    del pix
    # Не превращаем текст в крошечное превью даже при недостижимом лимите.
    pixels = max(1_100_000, budget * 100 / channels)
    scale = min(1., math.sqrt(pixels / (image.width * image.height)))
    if scale < 1:
        image = image.resize((round(image.width*scale), round(image.height*scale)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    rate = min(125., max(1.1, image.width * image.height * channels / max(1, budget)))
    image.save(buf, "JPEG2000", quality_mode="rates", quality_layers=[rate],
               irreversible=True, mct=int(mode == "RGB"))
    if buf.tell() >= len(doc.xref_stream_raw(x)):
        return False
    doc.update_stream(x, buf.getvalue(), compress=False)
    doc.xref_set_key(x, "Filter", "/JPXDecode")
    doc.xref_set_key(x, "DecodeParms", "null")
    doc.xref_set_key(x, "Width", str(image.width))
    doc.xref_set_key(x, "Height", str(image.height))
    return True


def compress(doc, limit, progress=None, index=None):
    budgets = plan(doc, limit)
    if index is not None:
        selected = {i[0] for i in doc[index].get_images(full=True)}
        budgets = {x: n for x, n in budgets.items() if x in selected}
    changed = 0
    for pos, (x, size) in enumerate(budgets.items(), 1):
        if progress:
            progress(pos, len(budgets))
        changed += encode(doc, x, size)
    if changed:
        phone_scans.ensure_version(doc)
    return {"target": limit, "images_changed": changed}
