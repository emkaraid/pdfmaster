"""Локальное распознавание одного фрагмента и размещение замены в его границах."""
from __future__ import annotations

import math
import os
from functools import lru_cache

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont, ImageOps

from . import fonts


def recognize(image: Image.Image) -> str:
    """Распознаётся только рамка. Нет обращения к сети или записи файла на диск."""
    gray = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    # Убираем узкие обрывки соседних символов у края, отделённые полем.
    # Меняется только копия для OCR. Область замены остаётся видна целиком.
    gray = gray.copy()
    cols = np.asarray(gray).min(axis=0)
    margin = max(1, round(gray.width * .012))
    for edge in (False, True):
        pixels = cols[::-1] if edge else cols
        if pixels[0] < 145:
            i = next((k for k in range(1, margin + 1) if k < len(pixels) and pixels[k] > 170), None)
            if i and i + 2 < len(pixels) and min(pixels[i:i+3]) > 170:
                x = gray.width - i if edge else 0
                gray.paste(255, (x, 0, x + i, gray.height))
    scale = min(3, (92 if gray.width < .7 * gray.height else 80) / gray.height, 2400 / gray.width)
    gray = gray.resize((max(1, round(gray.width * scale)), max(1, round(gray.height * scale))),
                       Image.Resampling.LANCZOS)
    gray = ImageOps.expand(gray, 22, fill=255).convert('RGB')
    pix = fitz.Pixmap(fitz.csRGB, gray.width, gray.height, gray.tobytes(), False)
    pix.set_dpi(300, 300)
    data = pix.pdfocr_tobytes(language="rus+eng", tessdata=os.path.join(fonts.resource_dir(), "tessdata"))
    with fitz.open(stream=data, filetype="pdf") as doc:
        return " ".join(doc[0].get_text().split())


def _rules(dark):
    """Длинные штрихи сетки у границ строки не относятся к буквам."""
    h, w = dark.shape
    x, y = np.arange(w), np.arange(h)
    rows = (dark.mean(axis=1) > .67) & ((y < h*.32) | (y > h*.62)) & (w > h)
    cols = (dark.mean(axis=0) > .83) & ((x < w*.08) | (x > w*.92)) & (w > h)
    return rows, cols


def _ink(image):
    lum = np.asarray(image.convert("L"))
    paper = np.percentile(lum, 80)
    contrast = max(55., paper - np.percentile(lum, 1))
    dark = lum < paper - max(28., contrast * .45)
    return lum, paper, contrast, dark


def analyze(image: Image.Image) -> dict:
    rgb = np.asarray(image.convert("RGB"))
    lum, paper, contrast, dark = _ink(image)
    rows, cols = _rules(dark)
    h, w = dark.shape
    # Иногда в рамку попадает подпись под линией. Не включаем её в OCR.
    lo, hi = 0, h
    for y in np.flatnonzero(rows):
        if y < h / 2:
            lo = max(lo, int(y)+1)
        else:
            hi = min(hi, int(y))
    # Граница линейки бывает размытой. Отделяем её по просвету под строкой.
    margin = max(2, round(.055*h))
    if hi < h or dark[-1].mean() > .06:
        start = max(lo, hi-margin)
        profile = dark[start:hi].mean(axis=1)
        if profile.size and profile.min() < .03:
            # При сжатии просвет может содержать отдельные тёмные пиксели.
            hi = start + int(profile.argmin()) + 1
    dark[:lo] = dark[hi:] = False
    dark[:, cols] = False
    ys, xs = np.nonzero(dark)
    ink = [.03, .1, .97, .9]
    style, text = {}, ""
    if len(xs) >= 5:
        ink = [float(xs.min()/w), float(ys.min()/h),
               float((xs.max()+1)/w), float((ys.max()+1)/h)]
        crop = image.crop((0, lo, w, hi))
        if cols.any():
            mask = Image.fromarray(np.broadcast_to(cols, (hi-lo, w)))
            crop.paste((int(paper),)*3, mask=mask)
        try:
            # Вблизи линейки JPEG-ореолы иногда распознаются как пунктуация.
            # Бинаризация нужна только для OCR, форму букв измеряем на оригинале.
            if hi < h or lo:
                text = recognize(Image.fromarray((~dark[lo:hi]).astype("uint8")*255))
            if not text:
                text = recognize(crop)
        except Exception:
            pass  # Ручной ввод доступен без OCR.
        try:
            style = suggest_style(crop, text)
        except (ValueError, OSError):
            pass
        # Оценка ширины перехода от чернил к бумаге по краям штрихов.
        edge = np.abs(np.diff(lum[lo:hi].astype(np.int16), axis=1))
        grad = edge[edge > contrast*.045]
        if grad.size:
            style["soft"] = float(np.clip(.4*contrast/np.percentile(grad, 96), .45, h*.045))
        color = np.percentile(rgb[dark], 3, axis=0)
        style["color"] = "#%02x%02x%02x" % tuple(map(int, color))
    paper_rgb = np.median(rgb[lum >= paper], axis=0)
    return dict(ink=ink, style=style, recognized=text, bounds=[lo/h, hi/h],
                paper="#%02x%02x%02x" % tuple(map(int, paper_rgb)),
                tones=paper_tones(rgb, dark))


@lru_cache(maxsize=12)
def _metrics(path):
    return ImageFont.truetype(path, 512, layout_engine=ImageFont.Layout.BASIC)


def layout(obj):
    """Уложить строку в рамку в ориентации, выбранной при создании правки."""
    from .bake import Run, text_obj_style
    st = text_obj_style(obj)
    text = obj["text"]
    if not text.strip() or not st.can_encode(text):
        raise ValueError("Введите текст без неподдерживаемых символов.")
    r = fitz.Rect(obj["rect"])
    m = fitz.Matrix(1, 1).prerotate(-obj["angle"])
    box = r * m
    w, h = box.width, box.height
    left, top, right, bottom = obj["ink"]
    st.size = 1
    font = _metrics(st.fontfile)
    _, asc, _, desc = font.getbbox(text, anchor="ls")
    asc, desc = -asc / 512, desc / 512
    height = max(.01, asc + desc)
    target = max(.2, bottom - top) * h * obj.get("percent", 100) / 100
    st.size = min(target / height, .98 * h / height, .98 * w / max(.01, st.width(text)))
    width = st.width(text)
    x = left * w if obj.get("align") != "center" else (w - width) / 2
    x = max(0, min(w - width, x))
    y = max(0, min(h - st.size * height, (top + bottom) * h / 2 - st.size * height / 2))
    base = y + st.size * asc
    if "baseline" in obj:
        base = max(st.size*asc, min(h - st.size*desc, (top + (bottom-top)*obj["baseline"])*h))
    origin = fitz.Point(box.x0 + x, box.y0 + base) * ~m
    a = math.radians(obj["angle"])
    advance = 0.
    glyphs = []
    for c in text:
        glyphs.append((c, advance))
        advance += st.advance(c)
    return Run(st, glyphs, tuple(origin), (math.cos(a), math.sin(a)))


def preview(obj, width=940, height=180):
    """Для предпросмотра используется тот же PDF-рендеринг, что и при записи."""
    from .bake import BakeContext, Writer
    r = fitz.Rect(obj["rect"]) * fitz.Matrix(1, 1).prerotate(-obj["angle"])
    with fitz.open() as doc:
        page = doc.new_page(width=r.width, height=r.height)
        background(page, dict(obj, rect=list(page.rect), angle=0))
        if obj["text"]:
            run = layout(dict(obj, rect=list(page.rect), angle=0))
            Writer(page, BakeContext()).write(run)
        zoom = min(width / r.width, height / r.height)
        return page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False).tobytes("png")


@lru_cache(maxsize=24)
def _face(path):
    return ImageFont.truetype(path, 84, layout_engine=ImageFont.Layout.BASIC)


def suggest_style(image, text):
    """Сравним силуэты и пропорции строки для четырёх семейств и начертаний."""
    if not text or len(text) > 80:
        return {}
    lum, paper, contrast, dark = _ink(image)
    bounds = Image.fromarray(dark).getbbox()
    if not bounds:
        return {}
    x0, y0, x1, y1 = bounds
    w, h = x1-x0, y1-y0
    if h < 6:
        return {}
    alpha = np.clip((paper-lum[y0:y1, x0:x1])/contrast, 0, 1)
    sample = np.asarray(Image.fromarray(alpha.astype("float32")).resize((256, 52)))
    scores = []
    for family in ("serif", "sans", "ptserif", "ptsans"):
        for bold in (False, True):
            for italic in (False, True):
                face = _face(fonts.family_file(family, bold, italic))
                x, y, right, bottom = face.getbbox(text, anchor="ls")
                if right <= x or bottom <= y:
                    continue
                test = Image.new("L", (right-x, bottom-y))
                ImageDraw.Draw(test).text((-x, -y), text, font=face, anchor="ls", fill=255)
                roi = test.getbbox()
                if not roi:
                    continue
                test = test.crop(roi)
                ratio = test.width * h / (test.height * w)
                values = np.asarray(test.resize(sample.shape[::-1]), dtype=np.float32)/255
                score = (np.mean(np.abs(sample-values)) + .3*abs(math.log(ratio)) +
                         .45*abs(np.mean(sample)-np.mean(values)))
                scores.append((score, family, bold, italic, (-y-roi[1])/test.height,
                               84/test.height, 1/ratio))
    if not scores:
        return {}
    _, family, bold, italic, baseline, em, stretch = min(scores)
    return dict(family=family, bold=bold, italic=italic, baseline=baseline, em=em,
                stretch=max(.89, min(1.11, stretch)))


def paper_tones(rgb, dark):
    # Локальная яркость в девяти участках учитывает неравномерный свет на фото.
    h, w = dark.shape
    result = []
    fallback = np.median(rgb[~dark], axis=0) if not dark.all() else np.full(3, 255)
    for j in range(3):
        for i in range(3):
            idx = np.s_[j*h//3:(j+1)*h//3, i*w//3:(i+1)*w//3]
            pixels = rgb[idx][~dark[idx]]
            tone = np.percentile(pixels, 62, axis=0) if len(pixels) else fallback
            result.extend(map(int, tone))
    return result


def background(page, obj):
    """Одинаковая заливка в окне проверки и при записи в PDF."""
    from .textlines import hex_to_rgb
    rect = fitz.Rect(obj["rect"])
    tones = obj.get("tones")
    if not tones or obj.get("plain"):
        page.draw_rect(rect, color=None, fill=hex_to_rgb(obj["background"]))
        return
    from io import BytesIO
    tile = Image.frombytes("RGB", (3, 3), bytes(tones)).resize((96, 48), Image.Resampling.BILINEAR)
    tile = tile.rotate(-obj["angle"], expand=True)
    buf = BytesIO()
    tile.save(buf, "PNG")
    page.insert_image(rect, stream=buf.getvalue(), keep_proportion=False)
