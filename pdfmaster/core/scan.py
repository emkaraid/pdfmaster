"""Локальное распознавание одного фрагмента и размещение замены в его границах."""
from __future__ import annotations

import math
import os
from functools import lru_cache

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageFont, ImageOps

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


def analyze(image: Image.Image) -> dict:
    rgb = np.asarray(image.convert("RGB"))
    lum = np.asarray(image.convert("L"))
    paper = np.percentile(lum, 80)
    paper_rgb = np.median(rgb[lum >= paper], axis=0)
    # Отсекаем шум бумаги, учитываем поля внутри рамки.
    dark = lum < paper - max(28, (paper - np.percentile(lum, 2)) * .34)
    ys, xs = np.nonzero(dark)
    ink = [0.03, 0.1, 0.97, 0.9]
    if len(xs) >= 5:
        w, h = image.size
        ink = [float(xs.min() / w), float(ys.min() / h),
               float((xs.max() + 1) / w), float((ys.max() + 1) / h)]
    try:
        text = recognize(image) if len(xs) else ""
    except Exception:
        text = ""  # Можно ввести замену вручную даже без работающего OCR.
    try:
        style = suggest_style(image, text)
    except (ValueError, OSError):
        style = {}
    return {"ink": ink, "style": style, "tones": paper_tones(rgb, dark), "paper": "#%02x%02x%02x" % tuple(map(int, paper_rgb)), "recognized": text}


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


def suggest_style(image, text):
    """Сравниваем начертание распознанной строки с доступными гарнитурами."""
    from PIL import ImageDraw
    if not text or len(text) > 80:
        return {}
    img = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    roi = ImageOps.invert(img).point(lambda n: 255 if n > 125 else 0).getbbox()
    if not roi:
        return {}
    img = img.crop(roi)
    w, h = img.size
    if h < 6:
        return {}
    sample = np.asarray(img.resize((256, 52)), dtype=float)/255.
    scores = []
    for family in ("serif", "sans", "ptserif", "ptsans"):
        for bold in (False, True):
            path = fonts.family_file(family, bold)
            face = ImageFont.truetype(path, 84, layout_engine=ImageFont.Layout.BASIC)
            x, y, right, bottom = face.getbbox(text, anchor="ls")
            if right <= x or bottom <= y:
                continue
            test = Image.new("L", (right-x, bottom-y), "white")
            ImageDraw.Draw(test).text((-x, -y), text, font=face, anchor="ls", fill=0)
            bounds = ImageOps.invert(test).getbbox()
            if not bounds:
                continue
            test = test.crop(bounds)
            ratio = test.width * h / (test.height * w)
            values = np.asarray(test.resize((256, 52)), dtype=float)/255.
            score = (np.mean(np.abs(sample-values)) + .35*abs(math.log(ratio)) +
                     .55*abs(np.mean(sample)-np.mean(values)))
            scores.append((score, family, bold, -y/(bottom-y)))
    if not scores:
        return {}
    _, family, bold, baseline = min(scores)
    return dict(family=family, bold=bold, baseline=baseline)


def paper_tones(rgb, dark):
    # Локальная яркость в девяти участках учитывает неравномерный свет на фото.
    h, w = dark.shape
    result = []
    fallback = np.median(rgb[~dark], axis=0)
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
