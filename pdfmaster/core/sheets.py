"""Обработка листов без изменения исходных растров и векторного текста."""
import os

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageFilter

from . import fonts


def raster(page, limit, gray=False, annots=False):
    r = page.rect
    z = min(limit / max(r.width, r.height), 4.)
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z), annots=annots,
                          colorspace=fitz.csGRAY if gray else fitz.csRGB)
    return Image.frombytes("L" if gray else "RGB", (pix.width, pix.height), pix.samples)


def has_scan(page):
    sheet = page.rect * page.derotation_matrix
    area = sum((fitz.Rect(i["bbox"]) & sheet).get_area() for i in page.get_image_info()
               if min(i["width"], i["height"]) >= 150)
    return area >= sheet.get_area() * .45


def normalize(gray):
    # На фото белая бумага часто тёмная. Освещение оцениваем на копии для OCR.
    bg = np.asarray(gray.filter(ImageFilter.GaussianBlur(14)), dtype=np.float32)
    return Image.fromarray(np.clip(255 - (bg - np.asarray(gray)) * 2.2, 0, 255).astype("uint8"))


def recognize_page(page):
    words = page.get_text("words")
    if words and (len(words) >= 30 or not has_scan(page) or
                  any(f[3] == "GlyphLessFont" for f in page.get_fonts(full=True))):
        return "existing"
    gray = raster(page, 2800, gray=True)
    if words:
        # Не дублируем номер страницы, заголовок, ручные правки и другие готовые слова.
        for word in words:
            r = fitz.Rect(word[:4]) * page.rotation_matrix * page.rect.torect(fitz.Rect(0, 0, *gray.size))
            gray.paste(255, tuple(r.irect))
    image = normalize(gray).convert("RGB")
    pix = fitz.Pixmap(fitz.csRGB, *image.size, image.tobytes(), False)
    pix.set_dpi(240, 240)
    data = pix.pdfocr_tobytes(language="rus+eng", tessdata=os.path.join(fonts.resource_dir(), "tessdata"))
    with fitz.open(stream=data, filetype="pdf") as layer:
        src = layer[0]
        if not src.get_text().strip():
            return "empty"
        # Берём только невидимые текстовые команды из созданного MuPDF слоя.
        # Не вкладываем вторую копию фотографии в документ.
        content = src.read_contents()
        start = content.find(b"BT")
        end = content.rfind(b"ET")
        if start < 0 or end <= start or b"3 Tr" not in content[start:end]:
            raise ValueError("Не удалось выделить поисковый слой.")
        layer.update_stream(src.get_contents()[0], content[start:end + 2])
        layer.xref_set_key(src.xref, "Resources/XObject", "null")
        page.show_pdf_page(page.rect * page.derotation_matrix, layer, 0, rotate=page.rotation,
                           keep_proportion=False, overlay=True)
    return "ocr"


def skew(gray):
    """Поворот против часовой стрелки, при котором строки наиболее горизонтальны."""
    gray = gray.copy()
    gray.thumbnail((1150, 1150))
    im = np.asarray(normalize(gray))
    h, w = im.shape
    y, x = np.where(im < 150)
    keep = (x > w*.06) & (x < w*.94) & (y > h*.06) & (y < h*.94)
    x, y = x[keep], y[keep]
    if len(x) < max(400, .002*w*h) or len(x) > .3*w*h:
        return 0.
    x = x.astype(float) - w/2
    y = y.astype(float) + w*.09

    def score(a):
        rows = np.bincount(np.rint(y - x*np.tan(np.deg2rad(a))).astype(int)).astype(float)
        return float(np.sum(rows**2))

    angles = np.arange(-5., 5.01, .25)
    scores = [score(a) for a in angles]
    best = angles[np.argmax(scores)]
    if abs(best) >= 5 or max(scores) < np.median(scores)*1.13:
        return 0.
    a = round(float(max(np.arange(best-.2, best+.21, .05), key=score)), 2)
    return a if abs(a) >= .2 and score(a) > score(0)*1.03 else 0.


def straighten(page):
    if not has_scan(page):
        return "other"
    if page.first_widget or page.first_annot or any(k[1] == fitz.PDF_ANNOT_LINK and
                                                   page.parent.xref_get_key(k[0], "QuadPoints")[0] != "null"
                                                   for k in page.annot_xrefs()):
        return "interactive"
    angle = skew(raster(page, 1450, gray=True))
    if not angle:
        return "straight"
    # Поворачиваем весь поток и слой поиска вместе, без повторного JPEG-кодирования.
    rect = page.rect * page.derotation_matrix
    center = (rect.tl + rect.br) / 2
    mat = fitz.Matrix(-angle)
    bounds = rect * mat
    scale = min(rect.width/bounds.width, rect.height/bounds.height)
    mat = fitz.Matrix(1, 0, 0, 1, -center.x, -center.y) * mat * fitz.Matrix(scale, scale)
    mat *= fitz.Matrix(1, 0, 0, 1, center.x, center.y)
    tm = page.transformation_matrix
    raw = tm * mat * ~tm
    cmd = "q\n" + " ".join(f"{n:.9f}" for n in raw) + " cm\n"
    doc = page.parent
    def stream(data):
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, data)
        return ref
    refs = [stream(cmd.encode()), *page.get_contents(), stream(b"\nQ")]
    doc.xref_set_key(page.xref, "Contents", "["+" ".join(f"{n} 0 R" for n in refs)+"]")
    for ref, kind, *_ in page.annot_xrefs():
        if kind == fitz.PDF_ANNOT_LINK:
            value = doc.xref_get_key(ref, "Rect")[1]
            coords = fitz.Rect(list(map(float, value.strip("[]").split()))) * raw
            doc.xref_set_key(ref, "Rect", "["+" ".join(str(x) for x in coords)+"]")
    return "aligned"


def process(doc, options, progress=None):
    counts = {}
    indices = options["indices"]
    for pos, index in enumerate(indices, 1):
        if progress:
            progress(pos, len(indices))
        page = doc[index]
        for kind, func in (("deskew", straighten), ("ocr", recognize_page)):
            if options.get(kind):
                result = func(page)
                counts[result] = counts.get(result, 0) + 1
    return counts


def search(page, query):
    """MuPDF не игнорирует регистр кириллицы. Сохраняем координаты каждого знака."""
    if query.isascii():
        return page.search_for(query, quads=True)
    import re
    needle = " ".join(query.casefold().split())
    if not needle:
        return []
    quads = []
    for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_TEXT).get("blocks", []):
        for line in block.get("lines", []):
            chars, mapping = [], []
            for span in line["spans"]:
                for ch in span["chars"]:
                    for c in ch["c"].casefold():
                        if c.isspace():
                            if chars and chars[-1] == " ":
                                continue
                            c = " "
                        chars.append(c)
                        mapping.append((span, ch))
            for match in re.finditer(re.escape(needle), "".join(chars)):
                start, end = match.span()
                first, last = mapping[start], mapping[end-1]
                a = fitz.recover_char_quad(line["dir"], *first)
                b = fitz.recover_char_quad(line["dir"], *last)
                quads.append(fitz.Quad(a.ul, b.ur, a.ll, b.lr))
    return quads or page.search_for(query, quads=True)
