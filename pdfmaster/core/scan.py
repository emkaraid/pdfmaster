"""Локальное распознавание одного фрагмента и размещение замены в его границах."""
from __future__ import annotations

import math
import os
import re
from functools import lru_cache

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import fonts


def recognize(image: Image.Image, height=48, language="rus+eng") -> str:
    """Распознаётся только рамка. Нет обращения к сети или записи файла на диск."""
    gray = ImageOps.autocontrast(image.convert("L"), cutoff=1)
    scale = min(3., height / gray.height, 2700 / gray.width)
    gray = gray.resize((max(1, round(gray.width * scale)), max(1, round(gray.height * scale))),
                       Image.Resampling.LANCZOS)
    gray = ImageOps.expand(gray, 16, fill=255).convert("RGB")
    pix = fitz.Pixmap(fitz.csRGB, gray.width, gray.height, gray.tobytes(), False)
    pix.set_dpi(300, 300)
    data = pix.pdfocr_tobytes(language=language, tessdata=os.path.join(fonts.resource_dir(), "tessdata"))
    with fitz.open(stream=data, filetype="pdf") as doc:
        return " ".join(doc[0].get_text().split())


def _trailing_dot(crop):
    """Есть ли справа отдельный маленький штрих у основания последнего знака?"""
    ink = np.asarray(crop) < 140
    spans = np.flatnonzero(ink.any(axis=0))
    gaps = np.flatnonzero(np.diff(spans) > 1)
    if not gaps.size:
        return False
    last = spans[gaps[-1]+1]
    ys = np.flatnonzero(ink[:, last:].any(axis=1))
    return (spans[-1]-last < .4*crop.height and ys.size > 0 and
            ys[0] > .5*crop.height and ys[-1]-ys[0] < .38*crop.height)


def _slant(alpha):
    h, w = alpha.shape
    # Наклон штрихов по сдвигу двух горизонтальных полос. На длинной
    # строке ошибка OCR сдвигает буквы, но не меняет наклон оригинала.
    slant = None
    if w >= h*3 and h >= 16:
        step = round(h*.25)
        upper = alpha[round(h*.2):round(h*.7)]
        lower = alpha[round(h*.2)+step:round(h*.7)+step]
        shifts = range(-round(step*.4), round(step*.4)+1)
        shift = min(shifts, key=lambda dx: np.mean((upper-np.roll(lower, dx, axis=1))**2))
        if abs(shift) <= .34*step:
            slant = shift >= .12*step
    return slant


def _crossbar(crop):
    """Где перекладина первой буквы, если OCR предложил и П, и Ц?"""
    h = crop.height
    if h < 16 or crop.width < h:
        return ""
    # Сравниваем непрерывные штрихи, не суммарную ширину засечек.
    ink = np.asarray(crop)[:, :h] < 176
    x = np.arange(1, h+1)
    streaks = x - np.maximum.accumulate(np.where(ink, 0, x), axis=1)
    coverage = streaks.max(axis=1)/h
    diff = coverage[round(.78*h):].max() - coverage[:round(.19*h)].max()
    return "Ц" if diff > .25 else "П" if diff < -.25 else ""


def code_options(text, latin):
    """Только явный выбор фрагмента кода. Цифры и разделители не меняем."""
    pattern = r"(?<!\w)\w+(?:[-/]\w+)+(?!\w)"
    options = []
    for left, right in zip(re.finditer(pattern, text), re.finditer(pattern, latin)):
        parts = re.split(r"([-/])", left.group())
        other = re.split(r"([-/])", right.group())
        # Конец кода может читаться по-разному. Сверяем до первой
        # несовпадающей цифры или разделителя, включая цифровую опору.
        digits = re.findall(r"\d+", left.group())
        if not digits or digits[:2] != re.findall(r"\d+", right.group())[:2]:
            continue
        offset = left.start()
        for src, alt in zip(parts, other):
            if (src in "-/" and src != alt) or re.findall(r"\d+", src) != re.findall(r"\d+", alt):
                break
            if (offset > left.start() and re.fullmatch("[А-ЯЁа-яё]{2,}", src) and re.fullmatch("[A-Z]{2,}", alt)
                    and abs(len(src)-len(alt)) <= 1):
                options.append((offset, src, alt))
            offset += len(src)
    return options[:8]


def _read(crop, ruled):
    """Не более трёх проходов, без словаря фамилий и подмены похожих символов."""
    wide = crop.width > 25*crop.height
    tries = [(48, "rus+eng"), (38, "rus"), (60, "rus+eng")]
    italic = ruled and not wide and _slant(np.asarray(crop, dtype=np.float32))
    if ruled:
        tries = [(42, "rus"), (70, "rus"), (42 if italic else 48, "rus+eng")]
        if wide:
            tries = [(42, "rus"), (38, "rus+eng")]
    candidates = []
    for i, (height, lang) in enumerate(tries):
        sample = crop
        if italic and i == 2:
            # В третьем проходе выпрямляем курсив только на копии для OCR.
            if any(re.search(r"[А-ЯЁа-яё]+\s+[А-ЯЁ]\.", v) for v in candidates):
                lang = "rus"
            sample = ImageOps.expand(crop, (round(crop.height*.15), 0), fill=255)
            sample = sample.transform(sample.size, Image.Transform.AFFINE,
                                    (1, -.18, .09*crop.height, 0, 1, 0),
                                    resample=Image.Resampling.BILINEAR, fillcolor=255)
        try:
            value = recognize(sample, height, lang)
        except Exception:
            continue
        if not any(c.isalnum() for c in value):
            continue
        # Движок иногда дорисовывает точку или запятую к числу без правого поля.
        # Проверяем сам скан. Десятичные разделители внутри числа не трогаем.
        if re.fullmatch(r"[0-9]+[.,]", value) and not _trailing_dot(crop):
            value = value[:-1]
        if re.fullmatch(r"[А-ЯЁа-яё-]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.\.", value) and _trailing_dot(crop):
            value = value[:-1]
        if value in candidates:
            if italic and len(value) > 4:
                continue
            break
        candidates.append(value)
        if not ruled:
            break
    # Для технических обозначений показываем ещё и латинское прочтение.
    # Его нельзя автоматически подставлять в русские названия.
    alternative = ""
    if wide and candidates and len(tries) < 3 and re.search(r"\w[-/]\w", candidates[0]):
        try:
            alternative = recognize(crop, 40, "eng")
        except Exception:
            pass
    return candidates, alternative


def _line_bands(dark):
    """Ищем линейки по непрерывности штриха. Угол измеряем на ограниченной выборке."""
    h, w = dark.shape
    if w < max(32, h) or h < 10:
        return 0, []
    # Столбцы выборки не зависят от размера исходного PDF.
    xs = np.linspace(0, w-1, min(240, w)).astype(int)
    sample = dark[:, xs]
    mid = xs / max(1, w-1) - .5
    ys = np.arange(h)[:, None]
    indexes = np.arange(len(xs))
    span = round(min(.04*w, .42*h))
    best = None
    for dy in range(-span, span+1):
        y = ys + np.rint(dy*mid).astype(int)
        strip = sample[y.clip(0, h-1), indexes] & (y >= 0) & (y < h)
        # Буквы дают высокую плотность, но много разрывов.
        coverage = strip.mean(axis=1)
        gaps = np.count_nonzero(strip[:, 1:] != strip[:, :-1], axis=1)
        score = coverage - .028*gaps
        peak = int(score.argmax())
        rank = score[peak] + .08*np.maximum(score, 0).sum() - .001*abs(dy)
        if best is None or rank > best[0]:
            best = rank, dy, score, coverage
    _, dy, score, coverage = best
    hits = np.where(score > .49)[0]
    if not hits.size:
        return 0, []
    bands = []
    for group in np.split(hits, np.flatnonzero(np.diff(hits) > 2)+1):
        a, b = int(group[0]), int(group[-1])+1
        while a > 0 and coverage[a-1] > .55 and score[a-1] > .22:
            a -= 1
        while b < h and coverage[b] > .55 and score[b] > .22:
            b += 1
        if b-a <= max(3, .15*h):
            bands.append((a, b))
    return (dy if bands else 0), bands


def _offsets(w, dy):
    return np.rint(np.linspace(-.5*dy, .5*dy, w)).astype(int)


def _line_window(dark, bands):
    """Выбираем основную строку. Мелкие пояснения за чертой остаются на бланке."""
    h, w = dark.shape
    profile = dark.mean(axis=1)
    cuts = [(0, 0), *bands, (h, h)]
    options = []
    for (_, start), (end, _) in zip(cuts, cuts[1:]):
        if end-start < 4:
            continue
        # Убираем размытый край линейки до ближайшего просвета.
        radius = max(2, round(.06*h))
        if start:
            start += int(profile[start:min(start+radius, end)].argmin())
        if end < h:
            a = max(start, end-radius)
            end = a + int(profile[a:end].argmin())+1
        active = np.where(profile[start:end] > .002)[0]+start
        if not active.size:
            continue
        # Несколько строк попали в рамку даже без общей разделительной линии.
        parts = np.split(active, np.flatnonzero(np.diff(active) > max(3, h*.07))+1)
        for i, part in enumerate(parts):
            y0, y1 = int(part[0]), int(part[-1])+1
            if y1-y0 < 3:
                continue
            lo = start if not i else (int(parts[i-1][-1])+y0)//2+1
            hi = end if i+1 == len(parts) else (y1+int(parts[i+1][0]))//2
            weight = 1 - .75*abs((y1+y0)/h-1)
            options.append((profile[y0:y1].sum()*weight, lo, hi))
    return max(options)[1:] if options else (0, h)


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


def _ruled_metrics(style, dark, y0, y1, hi, rule):
    """Отделяем основное тело букв от точек, засечек и нижних выносных элементов."""
    height = y1-y0
    if (not rule or height < 12 or hi-y1 > .09*height or
            style.get("baseline", 0) < .9 or dark.shape[1] < height*2):
        return
    density = dark[y0:y1].mean(axis=1)
    peak = density.max()
    if peak < .14:
        return
    body = np.flatnonzero(density >= peak*.48)
    if not body.size or body[-1] < .8*height:
        return
    # Просвет перед линией обычно уже спуска буквы «р». Меряем
    # базовую линию по большинству букв, без этого спуска.
    base = int(body[-1])+1
    caps = np.flatnonzero(density >= peak*.12)
    visible = base-int(caps[0])
    if visible < .72*height:
        return
    factor = float(np.clip(visible/(height*style["baseline"]), .89, 1.))
    style["baseline"] = base/height
    style["em"] *= factor
    style["stretch"] = min(1.13, style["stretch"]/factor)
    # Спуск может пересечь только сам штрих. Область стирания, место
    # для переноса и подпись под линейкой остаются прежними.
    style["rule_bottom"] = min(rule[1], (y1+.23*height)/len(dark))


def analyze(image: Image.Image, below: Image.Image | None = None) -> dict:
    rgb = np.asarray(image.convert("RGB"))
    lum, paper, contrast, dark = _ink(image)
    h, w = dark.shape
    _, cols = _rules(dark)
    rules = lum
    if below is not None and below.height:
        rules = np.vstack((lum, np.asarray(below.convert("L"))))
    dy, bands = _line_bands(rules < paper - max(23, contrast*.31))
    bands = [(a, min(b, h)) for a, b in bands if a < h]
    if not bands:
        dy = 0
    dark[:, cols] = False
    offsets = _offsets(w, dy)
    if dy:
        y = np.arange(h)[:, None]+offsets
        lum = np.where((y >= 0) & (y < h), lum[y.clip(0,h-1), np.arange(w)], int(paper))
        dark = lum < paper - max(28., contrast*.45)
        dark[:, cols] = False
    lo, hi = _line_window(dark, bands)
    rule = next(((a/h, b/h) for a, b in bands if hi <= a <= hi+.08*h), None)
    dark[:lo] = dark[hi:] = False
    ys, xs = np.nonzero(dark)
    ink = [.03, .1, .97, .9]
    style, text, uncertain, alternatives, options = {}, "", True, [], []
    if len(xs) >= 5:
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()+1), int(ys.max()+1)
        ink = [x0/w, y0/h, x1/w, y1/h]
        # На кончиках длинной линейки остаются отдельные пиксели.
        # Отделяем их только в проекции для OCR, не обрезая точки и запятые.
        if bands:
            occupied = dark[y0:y1].sum(axis=0)
            valid = np.flatnonzero(occupied > max(1, .085*(y1-y0)))
            if len(valid):
                pad = round(.1*(y1-y0))
                x0, x1 = max(x0, int(valid[0])-pad), min(x1, int(valid[-1])+pad+1)
                ink[0], ink[2] = x0/w, x1/w
        trimmed = lum[y0:y1].copy()
        trimmed[:, cols] = int(paper)
        trimmed = trimmed[:, x0:x1]
        crop = Image.fromarray(trimmed)
        ocr = Image.fromarray(np.clip((trimmed.astype(float)-paper)*300/contrast+255,0,255).astype("uint8"))
        candidates, latin = _read(ocr, bool(bands))
        if candidates:
            text = candidates[0]
            uncertain = len(candidates) > 1 or len(text) > 35 or bool(latin)
            try:
                # На коротких фрагментах выбираем чтение по совпадению
                # силуэта с оригиналом, включая инициал и форму первой буквы.
                ranked = []
                on_rule = bool(bands) and hi-y1 < .07*h
                first = {v[0] for v in candidates}
                bar = _crossbar(ocr) if {"Ц", "П"} <= first else ""
                for candidate in candidates if len(text) <= 35 else candidates[:1]:
                    metrics = suggest_style(crop, candidate, ruled=on_rule)
                    error = metrics.pop("_error", 1.)
                    if bar and candidate[0] in "ЦП" and candidate[0] != bar:
                        error += .06
                    if candidate.endswith(",") and candidate[:-1]+"." in candidates and _trailing_dot(ocr):
                        error += .035
                    ranked.append((error, candidate, metrics))
                _, text, style = min(ranked, key=lambda row: row[0])
            except (ValueError, OSError):
                pass
            alternatives = [v for v in candidates if v != text]
            if latin and latin not in candidates:
                alternatives.append(latin)
            if latin:
                options = code_options(text, latin)
        _ruled_metrics(style, dark[:, x0:x1], y0, y1, hi, rule)
        edge = np.abs(np.diff(trimmed.astype(np.int16), axis=1))
        grad = edge[edge > contrast*.045]
        if grad.size:
            style["soft"] = float(np.clip(.4*contrast/np.percentile(grad, 96), .45, h*.045))
        color = np.percentile(rgb[ys+offsets[xs], xs], 3, axis=0)
        style["color"] = "#%02x%02x%02x" % tuple(map(int, color))
    original = np.asarray(image.convert("L"))
    paper_rgb = np.median(rgb[original >= paper], axis=0)
    return dict(ink=ink, style=style, recognized=text, bounds=[lo/h, hi/h], slope=dy/h,
                rule=rule, code_options=options,
                uncertain=uncertain, alternatives=alternatives, paper="#%02x%02x%02x" % tuple(map(int, paper_rgb)),
                tones=paper_tones(rgb, original < paper - max(28., contrast*.45)))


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


def suggest_style(image, text, ruled=False):
    """Сравним силуэты и пропорции строки для четырёх семейств и начертаний."""
    if not text or len(text) > 160:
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
    # У размытой строки ореолы вокруг штрихов завышают оценку жирности.
    # Сравниваем с таким же мягким образцом. У чёткого текста поправка нулевая.
    density = float(alpha.mean())
    haze = float(np.clip((np.mean((alpha > .1) & (alpha < .9)) - .18) / .4, 0, 1))
    if haze:
        alpha = np.maximum(0, alpha - .09*haze)
    sample = np.asarray(Image.fromarray(alpha.astype("float32")).resize((256, 52)))
    slant = _slant(alpha)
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
                # На подчёркнутой строке нижние выносные элементы часто
                # сливаются с линией. Сравниваем и силуэт до базовой линии.
                baseline = -y-roi[1]
                test = test.crop(roi)
                heights = [test.height]
                if ruled and 0 < baseline < test.height*.95:
                    heights.append(baseline+2)
                for height in heights:
                    ratio = test.width * h / (height * w)
                    glyphs = test.crop((0, 0, test.width, height))
                    if haze:
                        glyphs = glyphs.filter(ImageFilter.GaussianBlur(height*.045*haze))
                    values = np.asarray(glyphs.resize(sample.shape[::-1]), dtype=np.float32)/255
                    score = (np.mean(np.abs(sample-values)) + .3*abs(math.log(ratio)) +
                             .45*abs(np.mean(sample)-np.mean(values)))
                    if slant is not None and slant != italic:
                        score += .09
                    scores.append((score, family, bold, italic, baseline/height,
                                   84/height, 1/ratio, float(values.mean())))
    if not scores:
        return {}
    error, family, bold, italic, baseline, em, stretch, coverage = min(scores)
    result = dict(_error=float(error), family=family, bold=bold, italic=italic, baseline=baseline, em=em,
                  stretch=max(.89, min(1.11, stretch)))
    if haze and coverage > .05 and density > coverage and error < .3:
        # Отдельная поправка для полутонов. Сплошные штрихи не темнеют.
        result["ink_gain"] = min(.9, 2*haze*(density/coverage-1))
    return result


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
