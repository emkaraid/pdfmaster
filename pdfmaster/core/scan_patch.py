"""Локальная правка печатной строки. В истории хранится ссылка на готовый фрагмент."""
from __future__ import annotations

import io
import math
from itertools import accumulate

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
    threshold = level - max(16, contrast * .14)
    mask = lum < threshold
    mask &= band
    if not mask.any():
        return image.copy()
    # Небольшой запас вокруг размытых краёв.
    radius = max(1, min(8, round(h*.04)))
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
    clean &= lum >= threshold
    rgb = np.array(image)
    if not clean.any():
        rgb[mask] = int(level)
        return Image.fromarray(rgb)
    # Средний цвет в окне без учёта букв. Остатки от локального среднего
    # подмешиваются детерминированно, чтобы превью и сохранение совпадали.
    blur = ImageFilter.BoxBlur(max(3, h*.12))
    count = np.asarray(Image.fromarray(clean.astype('uint8')*255).filter(blur))
    # Усредняем отклонения от цвета бумаги, иначе округление при малом
    # числе образцов оставляет пятна по контурам прежних букв.
    tone = np.mean(rgb[clean], axis=0).round().astype(np.int16)
    delta = (rgb-tone).clip(-31, 31) * 4
    values = np.where(clean[..., None], delta, 0) + 128
    colors = np.asarray(Image.fromarray(values.astype('uint8')).filter(blur), dtype=np.float32)
    base = tone + (colors-128)*63.75 / np.maximum(count[..., None], 1)
    base[count < 24] = tone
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
    # Смягчаем границу только на чистой бумаге вокруг букв.
    weight = Image.fromarray(mask.astype("uint8")*255).filter(ImageFilter.BoxBlur(radius))
    blend = np.minimum(1., np.asarray(weight)[y, x].astype(np.float32)/225)
    blend[lum[y, x] < threshold] = 1.
    fill = base[y, x]+grain
    rgb[y, x] = (fill*blend[:, None] + rgb[y, x]*(1-blend[:, None])).clip(0, 255).round()
    return Image.fromarray(rgb)


def _clean_rule(original, cleaned, info):
    """Убираем узкие наплывы от букв на линейке. Не продолжаем её за концы."""
    rule = info.get("rule")
    if not rule or rule[1] >= 1 or info["bounds"][1]-info["ink"][3] > .035:
        return cleaned
    w, h = original.size
    top, end = (round(v*h) for v in rule)
    if end-top < 2:
        return cleaned
    lum, level, contrast, _ = scan._ink(original)
    offset = scan._offsets(w, info["slope"]*h)
    x = np.arange(w)
    start = round(info["bounds"][1]*h)
    rows = np.arange(start, min(h, end+round(.065*h)))[:, None] + offset
    y = rows.clip(0, h-1)
    strip = lum[y, x].astype(np.float32)
    profile = np.median(strip, axis=1, keepdims=True)
    # Наплыв должен пересекать штрих и иметь продолжение в букве сверху.
    excess = strip < profile - max(22, contrast*.21)
    limit = min(len(strip), end-start)
    above = lum[(start-2+offset).clip(0, h-1), x] < level - contrast*.52
    connected = above & excess[:limit].any(axis=0)
    # Вертикальные границы ячеек проходят через полосу целиком.
    connected &= (lum < level-contrast*.42).mean(axis=0) < .78
    groups = np.flatnonzero(connected)
    if not groups.size:
        return cleaned
    rgb = np.array(cleaned)
    radius = max(2, round(.04*h))
    usable = (strip[:limit].min(axis=0) < level-contrast*.32) & ~excess.any(axis=0)
    for group in np.split(groups, np.flatnonzero(np.diff(groups) > radius)+1):
        if group[-1]-group[0] > .14*h:
            continue
        # У пересечения с границей ячейки или на конце линии образца нет.
        left = group[0] - np.arange(radius, 3*radius)
        right = group[-1] + np.arange(radius, 3*radius)
        left, right = left[left >= 0], right[right < w]
        left, right = left[usable[left]], right[usable[right]]
        if not len(left) or not len(right):
            continue
        left, right = left[0], right[0]
        idx = x[left+1:right]
        t = (idx-left)/(right-left)
        patch = (rgb[y[:, left], left][:, None]*(1-t[None, :, None]) +
                 rgb[y[:, right], right][:, None]*t[None, :, None])
        delta = (profile-strip[:, idx])/contrast
        amount = np.clip((delta-.06)*6, 0, 1)
        amount[limit:] = np.minimum.accumulate(amount[limit:], axis=0)
        amount[:, (lum[:, idx] < level-contrast*.42).mean(axis=0) >= .78] = 0
        amount[(rows[:, idx] < 0) | (rows[:, idx] >= h)] = 0
        i, j = np.nonzero(amount)
        yy, xx = y[i, idx[j]], idx[j]
        rgb[yy, xx] = np.round(rgb[yy, xx] + (patch[i, j]-rgb[yy, xx])*amount[i, j, None])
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
    info['clean'] = _clean_rule(original, cleaned, info)
    info['original'] = original
    info['context'] = image.crop((0, 0, width+room, h)).resize(
        (round(dims[0]*info['limit']), dims[1]), Image.Resampling.LANCZOS)


def compare(patch, info):
    before = info['context'].crop((0, 0, *patch.size))
    return encode(before), encode(patch)


def _fit_rows(style, text, obj, requested, height, width, field_width, asc, desc):
    """Сначала сохраняем высоту, потом сравниваем одну и две строки."""
    stretch = style.hscale
    advance = [style.advance(ch) for ch in text]
    total = sum(advance)
    limit = min(requested, height*.99/max(.1, asc+desc))
    if not obj.get("adaptive"):
        return [text], min(limit, width*.985/max(.01, total)), 0.

    def fit(max_width, cap, available):
        # Не сжимаем уже узкий шрифт повторно до нечитаемых пропорций.
        squeeze = min(1., max(.85, .79/stretch, available*.98/max(.01, max_width*cap)))
        return min(cap, available*.98/max(.01, max_width*squeeze)), squeeze

    size, squeeze = fit(total, limit, width)
    rows, step = [text], 0.
    if obj.get("wrap") and size < requested*.90 and " " in text:
        # Ищем сбалансированный перенос за один проход. Коды и числа
        # внутри слова не разрываем, повторные пробелы не удаляем.
        cuts = [(max(pos, total-pos-advance[i]), i)
                for i, pos in enumerate(accumulate(advance[:-1], initial=0.))
                if text[i] == " " and 0 < i < len(text)-1 and text[i-1] != " " and text[i+1] != " "]
        if cuts:
            longest, cut = min(cuts)
            leading = max(1.05, asc+desc+.16)
            cap = min(requested, height*.97/(asc+desc+leading))
            # Вне рамки свободное место проверено только на высоте исходной строки.
            pair_size, pair_squeeze = fit(longest, cap, field_width)
            if pair_size > size*1.12:
                rows = [text[:cut], text[cut+1:]]
                size, squeeze, step = pair_size, pair_squeeze, leading*pair_size
    style.hscale *= squeeze
    return rows, size, step


def _runs(obj):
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
    rows, style.size, step = _fit_rows(style, text, obj, requested, hi-lo, space-start, w-start, asc, desc)
    if step:
        space = w
    if style.size <= 0:
        raise ValueError("Обведите строку с небольшим запасом.")
    baseline = h*(b+(d-b)*fit.get('baseline', .8))
    # У самой линейки вынос буквы может перекрывать штрих. Ограничиваем
    # его маской при отрисовке вместо сдвига всей строки вверх.
    last_base = hi if fit.get("rule_bottom", 0) > obj["bounds"][1] else hi-desc*style.size
    base = max(lo+asc*style.size, min(last_base, baseline)-step)
    slope = obj.get("slope", 0.)*h/w
    angle = math.radians(obj['angle']) + math.atan(slope)
    runs, used = [], w
    for i, row in enumerate(rows):
        if obj['align'] == 'center':
            start = max(0, (w-style.width(row))/2)
        origin = fitz.Point(box.x0+start, box.y0+base+i*step+slope*(start-w/2)) * ~m
        glyphs, x = [], 0.
        for ch in row:
            glyphs.append((ch, x))
            x += style.advance(ch)
        used = max(used, start+x+style.size*.08)
        runs.append(Run(style, glyphs, tuple(origin), (math.cos(angle), math.sin(angle))))
    box.x1 = box.x0+min(space, used)
    return runs, list(box * ~m), style.size/requested


def render(obj, info, details=None):
    """Один и тот же растровый слой для диалога, просмотра, печати и записи."""
    from .bake import BakeContext, Writer, Run
    runs, rect, ratio = _runs(obj)
    if details is not None:
        details.update(rows=len(runs), width=runs[0].style.hscale/obj['fit'].get('stretch', 1.))
    mat = fitz.Matrix(1, 1).prerotate(-obj['angle'])
    box = fitz.Rect(rect) * mat
    source = info['clean']
    width = max(source.width, round(source.width*box.width/(fitz.Rect(obj['selection'])*mat).width))
    h = source.height
    with fitz.open() as doc:
        page = doc.new_page(width=box.width, height=box.height)
        writer = Writer(page, BakeContext())
        for run in runs:
            local = fitz.Point(run.origin)*mat - box.tl
            direction = fitz.Point(run.d)*mat
            writer.write(Run(run.style, run.glyphs, tuple(local), tuple(direction)))
        pix = page.get_pixmap(matrix=fitz.Matrix(width/box.width, h/box.height), alpha=True)
        mask = Image.frombytes('L', (pix.width, pix.height), pix.samples[3::4]).crop((0, 0, width, h))
    if obj['soft']:
        mask = mask.filter(ImageFilter.GaussianBlur(min(6., h*obj['soft']*min(1., ratio))))
        fit = obj["fit"]
        gain = fit.get("ink_gain", 0.)
        if gain and all(obj.get(key) == fit.get(key) for key in ("family", "bold", "italic")):
            mask = mask.point([round(i + gain*i*(1-i/255)) for i in range(256)])
    # Единое RGB-изображение исключает тёмный стык на границе маски в PDF.
    patch = info['context'].crop((0, 0, width, h))
    patch.paste(source, (0, 0))
    band = _band(h, width, obj["bounds"], obj.get("slope", 0.), source.width)
    if obj['plain']:
        patch.paste('white', (0, 0, source.width, h), Image.fromarray(band[:, :source.width]))
    alpha = np.asarray(mask)
    patch.paste(obj['color'], (0, 0, width, h), Image.fromarray(np.where(band, alpha, 0)))
    end = obj["fit"].get("rule_bottom", 0)
    if end > obj["bounds"][1]:
        # На пересечении с формой новый штрих не высветляет старый.
        rule = _band(h, width, (obj["bounds"][1], end), obj.get("slope", 0.), source.width)
        y, x = np.nonzero(rule & (alpha > 0))
        if len(y):
            pixels = np.array(patch)
            color = Image.new("RGB", (1, 1), obj["color"]).getpixel((0, 0))
            tone = pixels[y, x].astype(np.float32)
            pixels[y, x] = np.round(tone + np.minimum(0, color-tone)*(alpha[y, x, None]/255))
            patch = Image.fromarray(pixels)
    return patch, rect, ratio


def encode(image):
    buf = io.BytesIO()
    image.save(buf, "PNG", compress_level=1)
    return buf.getvalue()


def scan_pixels(source, matrix, clip, images, rect, **kwargs):
    # На слегка повёрнутых фото MuPDF при первом чтении узкого
    # клипа иногда размывает его по вертикали. После декодирования
    # повторный рендер из кэша резкий. Повторяем только для косых фото.
    for img in images:
        a, b, c, d, _, _ = img["transform"]
        if (a*b or c*d) and rect.intersects(img["bbox"]):
            source.get_pixmap(matrix=matrix, clip=clip, alpha=False, **kwargs)
            break
    return source.get_pixmap(matrix=matrix, clip=clip, alpha=False, **kwargs)


def padded_patch(page, obj, assets, images, obstacles):
    """MuPDF выбеливает целые пиксели, в том числе за краем выделения.

    Добавляем узкую кайму из исходного листа только СНАРУЖИ готовой
    замены. Саму область удаления не уменьшаем. В историю кайма не идёт.
    """
    rect = fitz.Rect(obj["rect"])
    dx = dy = 0.
    for img in images:
        if not rect.intersects(img["bbox"]):
            continue
        a, b, c, d, _, _ = img["transform"]
        dx = max(dx, abs(a)/img["width"] + abs(c)/img["height"])
        dy = max(dy, abs(b)/img["width"] + abs(d)/img["height"])
    if not dx or not dy:
        return None
    patch = Image.open(io.BytesIO(assets[obj["asset"]]))
    angle = int(obj["angle"]) % 360
    width, height = patch.size if angle % 180 == 0 else patch.size[::-1]
    sx, sy = width/rect.width, height/rect.height
    px, py = min(32, math.ceil(2*dx*sx)), min(32, math.ceil(2*dy*sy))
    outer = rect + (-px/sx, -py/sy, px/sx, py/sy)
    if any(outer.intersects(other) for other in obstacles):
        return None
    # В неповёрнутых координатах листа совмещаем пиксельные сетки.
    matrix = page.derotation_matrix * fitz.Matrix(sx, 0, 0, sy, -outer.x0*sx, -outer.y0*sy)
    pix = scan_pixels(page, matrix, outer * page.rotation_matrix, images, outer, annots=False)
    if not pix.width or not pix.height:
        return None
    border = Image.new("RGB", (width+2*px, height+2*py), "white")
    border.paste(Image.frombytes("RGB", (pix.width, pix.height), pix.samples), (pix.x, pix.y))
    border.paste(patch.rotate(-angle, expand=True) if angle else patch, (px, py))
    return outer, encode(border)


def paint(page, writer, obj, assets, padded=None):
    # Изображение поворачивается вместе с координатами поискового слоя.
    rect, data = padded or (fitz.Rect(obj["rect"]), assets[obj["asset"]])
    page.insert_image(rect, stream=data, rotate=0 if padded else int(-obj['angle']) % 360,
                      keep_proportion=False)
    for run in _runs(obj)[0]:
        writer.write(run, invisible=True)


def erase_rect(obj):
    """Вне строки сохраняем исходный поисковый слой, включая подпись поля."""
    mat = fitz.Matrix(1, 1).prerotate(-obj["angle"])
    box = fitz.Rect(obj["selection"]) * mat
    lo, hi = obj["bounds"]
    delta = abs(obj.get("slope", 0.))*.5
    return fitz.Rect(box.x0, box.y0 + max(0., lo-delta)*box.height,
                     box.x1, box.y0 + min(1., hi+delta)*box.height) * ~mat
