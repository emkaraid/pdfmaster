"""Локальная правка печатной строки. В истории хранится ссылка на готовый фрагмент."""
from __future__ import annotations

import io
import math

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageFilter

from . import scan


def _band(height, width, bounds, slope, selection_width=None):
    """Маска в исходных координатах, без повторного поворота пикселей бумаги."""
    w = selection_width or width
    y = np.arange(height)[:, None]
    dy = height*slope
    offset = np.rint((np.arange(width)/max(1, w-1)-.5)*dy).astype(int)
    lo, hi = (round(v*height) for v in bounds)
    inside = (y >= (lo+offset if lo else 0)) & (y < (hi+offset if hi < height else height))
    return np.broadcast_to(inside, (height, width))


def _paper(image, bounds, slope=0.):
    """Сохраняем бумагу и сетку. Внутри штрихов берём тон и зерно с того же листа."""
    lum, level, contrast, dark = scan._ink(image)
    _, cols = scan._rules(dark)
    h, w = dark.shape
    band = _band(h, w, bounds, slope)
    mask = lum < level - max(23, contrast * .21)
    mask &= band
    if not mask.any():
        return image.copy()
    # Небольшой запас вокруг размытых краёв.
    radius = max(1, min(5, round(h*.02)))
    for _ in range(radius):
        mask[1:] |= mask[:-1]
        mask[:-1] |= mask[1:]
        mask[:, 1:] |= mask[:, :-1]
        mask[:, :-1] |= mask[:, 1:]
    mask &= band
    mask[:, cols] = False
    clean = ~mask
    clean &= band
    clean[:, cols] = False
    clean &= lum >= level - max(23, contrast*.21)
    rgb = np.array(image)
    if not clean.any():
        rgb[mask] = int(level)
        return Image.fromarray(rgb)
    # Средний цвет в окне без учёта букв. Остатки от локального среднего
    # подмешиваются детерминированно, чтобы превью и сохранение совпадали.
    blur = ImageFilter.BoxBlur(max(3, h*.12))
    count = np.asarray(Image.fromarray(clean.astype('uint8')*255).filter(blur))
    colors = np.asarray(Image.fromarray(rgb * clean[..., None]).filter(blur))
    base = colors.astype(np.float32)*255 / np.maximum(count[..., None], 1)
    base[count < 24] = np.mean(rgb[clean], axis=0)
    # Переносим мелкие участки фактуры, а не независимый шум на каждом пикселе.
    step = max(2, min(h, w, round(.045*h)))
    blocks = Image.fromarray(clean.astype('uint8')*255).filter(ImageFilter.BoxBlur(step//2))
    by, bx = np.nonzero(np.asarray(blocks) == 255)
    rng = np.random.default_rng(42)
    y, x = np.nonzero(mask)
    if len(by):
        grid = rng.integers(len(by), size=(h//step+1, w//step+1))
        donors = grid[y//step, x//step]
        dy = (by[donors]+y%step-step//2).clip(0, h-1)
        dx = (bx[donors]+x%step-step//2).clip(0, w-1)
    else:
        by, bx = np.nonzero(clean)
        donors = rng.integers(len(by), size=len(y))
        dy, dx = by[donors], bx[donors]
    grain = (rgb[dy, dx]-base[dy, dx]).clip(-23, 23)
    rgb[y, x] = (base[y, x]+grain).clip(0, 255)
    return Image.fromarray(rgb)


def prepare(image, width, info):
    """image включает свободное место справа. OCR проводится только в выделении."""
    h = image.height
    room = image.width - width
    if room:
        lum = np.asarray(image.convert('L'))
        top, bottom = (round(info["ink"][k]*h) for k in (1, 3))
        # Не принимаем слабо наклонённое подчёркивание за соседний текст.
        if info["bounds"][1] < 1:
            bottom -= round((bottom-top)*.09)
        strip = lum[top:max(top+1, bottom), width:]
        hits = np.where((strip < np.percentile(lum, 80)-40).sum(axis=0) >= max(1, h*.015))[0]
        if hits.size:
            room = max(0, int(hits[0])-max(2, round(.05*h)))
    # Уменьшаем рабочий буфер только после OCR.
    factor = min(1., 160/h, 2000/(width+room))
    dims = max(1, round(width*factor)), max(1, round(h*factor))
    original = image.crop((0, 0, width, h)).resize(dims, Image.Resampling.LANCZOS)
    cleaned = _paper(original, info['bounds'], info.get('slope', 0.))
    info['limit'] = 1 + room/width
    info['soft'] = info['style'].get('soft', 0.)/h
    info['clean'] = cleaned
    info['original'] = original
    info['context'] = image.crop((0, 0, width+room, h)).resize(
        (round(dims[0]*info['limit']), dims[1]), Image.Resampling.LANCZOS)


def compare(patch, info):
    before = info['context'].crop((0, 0, *patch.size))
    return encode(before), encode(patch)


def _run(obj):
    from .bake import Run, text_obj_style
    style = text_obj_style(obj)
    text = obj["text"]
    if not text.strip() or not style.can_encode(text):
        raise ValueError("Шрифт не содержит всех введённых символов.")
    m = fitz.Matrix(1, 1).prerotate(-obj["angle"])
    box = fitz.Rect(obj["selection"]) * m
    w, h = box.width, box.height
    a, b, _, d = obj['ink']
    fit = obj['fit']
    _, top, _, bottom = scan._metrics(style.fontfile).getbbox(text, anchor="ls")
    asc, desc = -top/512, bottom/512
    em = fit.get("em", 1/max(.1, asc+desc))
    style.hscale = fit.get("stretch", 1.)
    requested = max(.2, d-b)*h*em*obj['percent']/100
    style.size = 1
    # Не выходим за границы соседней ячейки или линии формы.
    lo, hi = (v*h for v in obj['bounds'])
    space = obj['limit']*w
    start = a*w if obj['align'] == 'left' else 0
    style.size = min(requested, (hi-lo)*.99/max(.1, asc+desc),
                     (space-start)*.985/max(.01, style.width(text)))
    if style.size <= 0:
        raise ValueError("Обведите строку с небольшим запасом.")
    length = style.width(text)
    if obj['align'] == 'center':
        start = max(0, (w-length)/2)
    baseline = h*(b+(d-b)*fit.get('baseline', .8))
    base = max(lo+asc*style.size, min(hi-desc*style.size, baseline))
    used = min(space, max(w, start+length+style.size*.08))
    slope = obj.get("slope", 0.)*h/w
    origin = fitz.Point(box.x0+start, box.y0+base+slope*(start-w/2)) * ~m
    box.x1 = box.x0+used
    angle = math.radians(obj['angle']) + math.atan(slope)
    glyphs = []
    x = 0.
    for ch in text:
        glyphs.append((ch, x))
        x += style.advance(ch)
    run = Run(style, glyphs, tuple(origin), (math.cos(angle), math.sin(angle)))
    return run, list(box * ~m), style.size/requested


def render(obj, info):
    """Один и тот же растровый слой для диалога, просмотра, печати и записи."""
    from .bake import BakeContext, Writer, Run
    run, rect, ratio = _run(obj)
    mat = fitz.Matrix(1, 1).prerotate(-obj['angle'])
    box = fitz.Rect(rect) * mat
    source = info['clean']
    width = max(source.width, round(source.width*box.width/(fitz.Rect(obj['selection'])*mat).width))
    h = source.height
    local = fitz.Point(run.origin)*mat - box.tl
    with fitz.open() as doc:
        page = doc.new_page(width=box.width, height=box.height)
        direction = fitz.Point(run.d)*mat
        Writer(page, BakeContext()).write(Run(run.style, run.glyphs, tuple(local), tuple(direction)))
        pix = page.get_pixmap(matrix=fitz.Matrix(width/box.width, h/box.height), alpha=True)
        mask = Image.frombytes('L', (pix.width, pix.height), pix.samples[3::4]).crop((0, 0, width, h))
    if obj['soft']:
        mask = mask.filter(ImageFilter.GaussianBlur(min(6., h*obj['soft'])))
    # Единое RGB-изображение исключает тёмный стык на границе маски в PDF.
    patch = info['context'].crop((0, 0, width, h))
    patch.paste(source, (0, 0))
    band = _band(h, width, obj["bounds"], obj.get("slope", 0.), source.width)
    if obj['plain']:
        patch.paste('white', (0, 0, source.width, h), Image.fromarray(band[:, :source.width]))
    mask = Image.fromarray(np.where(band, np.asarray(mask), 0))
    patch.paste(obj['color'], (0, 0, width, h), mask)
    return patch, rect, ratio


def encode(image):
    buf = io.BytesIO()
    image.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def paint(page, writer, obj, assets):
    # Изображение поворачивается вместе с координатами поискового слоя.
    page.insert_image(fitz.Rect(obj['rect']), stream=assets[obj['asset']],
                      rotate=int(-obj['angle']) % 360, keep_proportion=False)
    writer.write(_run(obj)[0], invisible=True)


def erase_rect(obj):
    """Вне строки сохраняем исходный поисковый слой, включая подпись поля."""
    mat = fitz.Matrix(1, 1).prerotate(-obj["angle"])
    box = fitz.Rect(obj["selection"]) * mat
    lo, hi = obj["bounds"]
    delta = abs(obj.get("slope", 0.))*.5
    return fitz.Rect(box.x0, box.y0 + max(0., lo-delta)*box.height,
                     box.x1, box.y0 + min(1., hi+delta)*box.height) * ~mat
