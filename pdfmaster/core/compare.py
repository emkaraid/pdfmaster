"""Постраничное сравнение и предпросмотр сжатия на отдельной копии."""
from difflib import SequenceMatcher
from io import BytesIO

import numpy as np
from PIL import Image, ImageChops, ImageFilter

from . import optimize, sheets, target


def png(image):
    buf = BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def mask(a, b):
    # Игнорируем мелкий шум JPEG и сглаживания, но сохраняем контуры изменённых букв.
    d = ImageChops.difference(a, b)
    r, g, b = d.split()
    m = ImageChops.lighter(r, ImageChops.lighter(g, b)).point(lambda n: 255 if n > 43 else 0)
    return m.filter(ImageFilter.MaxFilter(5))


def summarize(a, b, progress=None):
    rows = []
    n = max(len(a), len(b))
    for i in range(n):
        if progress:
            progress(i+1, n)
        if i >= min(len(a), len(b)):
            rows.append("Только во втором" if i >= len(a) else "Только в первом")
            continue
        p, q = a[i], b[i]
        if max(abs(x-y) for x, y in zip(p.rect, q.rect)) > .1:
            rows.append("Другой формат")
        elif p.get_text().split() != q.get_text().split():
            rows.append("Текст изменён")
        else:
            left, right = [sheets.raster(page, 1150, annots=True) for page in (p, q)]
            delta = ImageChops.difference(left, right.resize(left.size))
            rows.append("Изображение" if np.any(np.asarray(delta) > 43) else "")
    return rows


def pair(a, b, index, highlight):
    images = [sheets.raster(d[index], 2350, annots=True) if index < len(d) else None for d in (a, b)]
    left, right = images
    note = ""
    if left and right:
        before, after = [d[index].get_text().split() for d in (a, b)]
        if before != after:
            changes = []
            for op, i, j, k, l in SequenceMatcher(None, before[:12000], after[:12000]).get_opcodes():
                if op != "equal":
                    old = " ".join(before[i:j])[:100] or "∅"
                    new = " ".join(after[k:l])[:100] or "∅"
                    changes.append(f"{old}  →  {new}")
                    if len(changes) >= 50:
                        break
            note = "\n".join(changes) or "Текст изменился за пределами первых 12 000 слов."
        if highlight and abs(left.width/left.height - right.width/right.height) > .01:
            note = "Формат или ориентация листов различаются. Сравните их рядом." + ("\n" + note if note else "")
        elif highlight:
            m = mask(left, right.resize(left.size))
            for im in images:
                im.paste(Image.blend(im, Image.new("RGB", im.size, "#ff3825"), .52),
                         (0, 0), m.resize(im.size))
    return [png(im) if im else None for im in images], note


def preview(doc, index, opts):
    a = sheets.raster(doc[index], 2600, annots=True)
    if opts.get("target"):
        target.compress(doc, opts["target"], index=index)
    else:
        doc.select([index])
        index = 0
        optimize.apply(doc, opts)
    b = sheets.raster(doc[index], 2600, annots=True)
    return [png(a), png(b)], ""
