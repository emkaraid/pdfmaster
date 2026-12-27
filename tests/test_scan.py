"""Проверки на искусственном скане без внешних документов."""
import io
import math

import pymupdf as fitz
import pytest
from PIL import Image, ImageDraw, ImageFont

from pdfmaster.core import fonts, saver, scan
from pdfmaster.core.model import DocModel
from pdfmaster.render.worker import Worker


def sample(text="12345"):
    image = Image.new("RGB", (850, 150), "#efefed")
    face = ImageFont.truetype(fonts.family_file("serif"), 70)
    draw = ImageDraw.Draw(image)
    draw.text((25, 30), text, fill="#131313", font=face)
    draw.text((490, 30), "Пример", fill="#161616", font=face)
    return image


def fixture(dst, rotation=0):
    data = io.BytesIO()
    sample().save(data, "PNG")
    with fitz.open() as doc:
        page = doc.new_page(width=420, height=300)
        page.insert_image(fitz.Rect(20, 40, 360, 100), stream=data.getvalue())
        page.insert_text((32, 78), "12345", fontsize=16, render_mode=3)
        page.set_rotation(rotation)
        doc.save(dst)
    return DocModel.open(str(dst))


def test_recognize_digits_and_russian():
    img = sample()
    assert scan.recognize(img.crop((0, 0, 240, 150))) == "12345"
    assert "Пример" in scan.recognize(img.crop((470, 0, 840, 150)))


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_scan_replacement(tmp_path, rot):
    source = tmp_path / "scan.pdf"
    model = fixture(source, rot)
    ref = model.pages[0]
    pid = ref["id"]
    rect = [20, 40, 112, 100]
    w = Worker()
    w.sources.update(model.sources)
    _, _, info, png = w.handle(("scan", 2, ref["src"], 0, -rot, rect))
    assert png.startswith(b"\x89PNG")
    assert info["paper"] == "#efefed"
    if not rot:
        assert info["recognized"] == "12345"
    obj = {"t": "scan", "text": "Июль", "rect": rect, "angle": -rot, "ink": info["ink"],
           "background": info["paper"]}
    model.add_obj(pid, obj)
    assert model.can_undo()
    model.undo()
    assert not model.page_objs(pid)
    model.redo()
    dst = tmp_path / "fixed.pdf"
    saver.save(model.sources, model.job_state(), model.assets, str(dst))
    with fitz.open(dst) as doc, fitz.open(source) as src:
        p = doc[0]
        assert "Июль" in p.get_text() and "12345" not in p.get_text()
        assert p.rotation == rot
        direction = p.get_text("dict")["blocks"]
        line = next(b["lines"][0] for b in direction if b.get("lines"))
        assert line["dir"] == pytest.approx((round(math.cos(math.radians(rot))),
                                             -round(math.sin(math.radians(rot)))), abs=1e-4)
        clip = fitz.Rect(200, 40, 350, 100) * p.rotation_matrix
        assert p.get_pixmap(clip=clip).samples == src[0].get_pixmap(clip=clip).samples
        assert src[0].get_text().strip() == "12345"


def test_unavailable_ocr_still_permits_manual_text(monkeypatch):
    def unavailable(*_):
        raise RuntimeError("no OCR")

    monkeypatch.setattr(scan, "recognize", unavailable)
    info = scan.analyze(sample())
    assert info["recognized"] == ""
    obj = {"angle": 0, "rect": [0, 0, 90, 15], "text": "Ручной ввод", "background": info["paper"],
           "ink": info["ink"]}
    assert scan.preview(obj).startswith(b"\x89PNG")


def test_budget():
    from pdfmaster.render.budget import economical
    assert economical(2, 0) and economical(8, 4*1024**3)
    assert not economical(4, 8*1024**3)


def test_paper_and_italic():
    import numpy as np
    from pdfmaster.core import scan_patch
    rng = np.random.default_rng(42)
    paper = rng.integers(175, 193, (130, 620), dtype='uint8')
    img = Image.fromarray(paper).convert("RGB")
    draw = ImageDraw.Draw(img)
    face = ImageFont.truetype(fonts.family_file("serif", italic=True), 72)
    draw.text((20, 84), "Летняя практика", font=face, anchor="ls", fill="black")
    draw.line((0, 110, 620, 110), fill="black", width=4)
    info = scan.analyze(img)
    assert info["bounds"][1] < 1
    assert scan.suggest_style(img.crop((0, 0, 620, 105)), "Летняя практика")["italic"]
    scan_patch.prepare(img, img.width, info)
    after = np.array(info['clean'])[:, :, 0]
    assert np.array_equal(after[108:], np.asarray(img)[108:, :, 0])
    assert np.array_equal(after[:15], paper[:15])
    removed = np.asarray(img.convert("L"))[:100] < 80
    assert after[:100][removed].std() > 2
    assert after[:100][removed].min() > 135


def test_neighbour_stops_extension():
    from pdfmaster.core import scan_patch
    image = sample()
    info = scan.analyze(image.crop((0, 0, 240, 150)))
    scan_patch.prepare(image, 240, info)
    assert 400 < info['limit']*240 < 500


@pytest.mark.parametrize('angle', [0, 90, 180, 270])
def test_patch_roundtrip(tmp_path, angle):
    import numpy as np
    from pdfmaster.core import scan_patch
    dest = tmp_path / "edited.pdf"
    model = fixture(tmp_path / "sample.pdf")
    ref = model.pages[0]
    w = Worker()
    w.sources.update(model.sources)
    selection = [20, 40, 112, 100]
    _, _, info, _ = w.handle(("scan", 1, ref["src"], 0, angle, selection))
    obj = dict(t="scan", angle=angle, selection=selection, ink=[.05,.2,.9,.8], fit={}, bounds=[0,1],
               limit=1., family="serif", bold=True, italic=True, color="#141418", align="left",
               percent=100, plain=False, soft=.012, text="Май")
    patch, obj["rect"], ratio = scan_patch.render(obj, info)
    png = scan_patch.encode(patch)
    obj['asset'] = model.add_asset(png)
    model.add_obj(ref['id'], obj)
    model.undo()
    model.redo()
    saver.save(model.sources, model.job_state(), model.assets, str(dest))
    with fitz.open(dest) as doc:
        page = doc[0]
        assert "Май" in page.get_text() and "12345" not in page.get_text()
        pix = page.get_pixmap(matrix=fitz.Matrix(2,2), clip=selection)
        rendered = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
        expected = patch.rotate(-angle, expand=True).resize(rendered.size)
        assert np.mean(np.abs(np.asarray(rendered, dtype=float)-np.asarray(expected))) < 8


def test_scan_bounded_work_buffer_and_preview(tmp_path):
    from pdfmaster.core import scan_patch
    model = fixture(tmp_path / 'base.pdf')
    w = Worker()
    w.sources.update(model.sources)
    r = [20, 40, 112, 100]
    a = w.handle(("scan", 1, model.main, 0, 0, r))[2]
    assert a['context'].height <= 160 and a['context'].width <= 2001
    obj = dict(text="Длинная строка", angle=0, selection=r, ink=a["ink"], fit=a['style'],
               bounds=a["bounds"], limit=a['limit'], family="serif", italic=True, color="#171717",
               align='left', percent=100, plain=False, soft=.012)
    patch, rect, ratio = scan_patch.render(obj, a)
    assert r[2] < rect[2] < 218 and ratio < 1
    assert patch.mode == 'RGB'
    assert all(Image.open(io.BytesIO(png)).size == patch.size for png in scan_patch.compare(patch, a))
    obj.update(limit=1., plain=True, soft=0.)
    assert scan_patch.render(obj, a)[1] == r


@pytest.mark.parametrize("dy", [-14, 0, 14])
def test_sloping_form_keeps_line_and_caption(dy):
    import numpy as np
    from pdfmaster.core import scan_patch
    w, h = 1040, 134
    img = Image.new("RGB", (w, h), "#cccccc")
    draw = ImageDraw.Draw(img)
    face = ImageFont.truetype(fonts.family_file("serif", italic=True), 57)
    draw.text((97, 63), "Пример документа", font=face, anchor="ls", fill="#181818")
    draw.line((0, 78, 881, 78), fill="black", width=4)
    draw.text((166, 108), "(название поля)", anchor="ls",
              font=ImageFont.truetype(fonts.family_file("serif"), 27), fill="#252525")
    offsets = scan._offsets(w, dy)
    y = np.arange(h)[:, None] - offsets
    sloped = Image.fromarray(np.asarray(img)[y.clip(0, h-1), np.arange(w)])
    info = scan.analyze(sloped)
    assert abs(info["slope"]*h - dy) <= 3
    assert .46 < info["bounds"][1] < .6
    assert "название" not in info["recognized"].lower()
    scan_patch.prepare(sloped, w, info)
    for plain in (False, True):
        obj = dict(angle=0, selection=[0, 0, w, h], fit=info["style"], ink=info["ink"],
                   text="Образец", color="#201818", slope=info["slope"], bounds=info["bounds"],
                   percent=100, limit=1., align="left", plain=plain, soft=.018)
        patch, _, _ = scan_patch.render(obj, info)
        assert np.array_equal(np.asarray(patch)[y >= 76], np.asarray(sloped)[y >= 76])
        assert not np.array_equal(np.asarray(patch)[y < 65], np.asarray(sloped)[y < 65])


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_scan_caption_searchable(tmp_path, angle):
    from pdfmaster.core import scan_patch
    path = tmp_path / "input.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=400)
        m = fitz.Matrix(1, 1).prerotate(-angle)
        box = fitz.Rect(100, 100, 300, 300)*m
        for txt, y in (("FIELD", 65), ("LABEL", 149)):
            page.insert_text((box.tl+fitz.Point(20, y))*~m, txt, fontsize=18,
                             rotate=-angle, render_mode=3)
        doc.save(path)
    model = DocModel.open(str(path))
    asset = model.add_asset(scan_patch.encode(sample()))
    obj = dict(t="scan", asset=asset, selection=[100, 100, 300, 300], rect=[100, 100, 300, 300],
               angle=angle, bounds=[0, .5], slope=.06, ink=[.1, .2, .8, .36], fit={},
               limit=1., align="left", text="New", percent=100)
    model.add_obj(model.pages[0]["id"], obj)
    dest = tmp_path / "result.pdf"
    saver.save(model.sources, model.job_state(), model.assets, str(dest))
    with fitz.open(dest) as doc:
        text = doc[0].get_text()
        assert "LABEL" in text and "FIELD" not in text and "New" in text


def test_mixed_identifier_readings_are_separate(monkeypatch):
    answers = iter(["Блок-123", "Блок-125", "Block-123"])
    monkeypatch.setattr(scan, "recognize", lambda *_: next(answers))
    reads, latin = scan._read(Image.new("L", (1200, 40)), ruled=True)
    assert reads == ["Блок-123", "Блок-125"] and latin == "Block-123"


def test_failed_second_pass_preserves_first_reading(monkeypatch):
    values = iter(["Пример"])
    monkeypatch.setattr(scan, "recognize", lambda *_: next(values))
    assert scan._read(Image.new("L", (180, 40)), ruled=True) == (["Пример"], "")


@pytest.mark.parametrize("mark", [".", ","])
def test_numeric_trailing_mark_requires_ink(monkeypatch, mark):
    monkeypatch.setattr(scan, "recognize", lambda *_: "12345" + mark)
    for suffix in ("", mark):
        img = sample("12345" + suffix).crop((0, 0, 240, 150)).convert("L")
        crop = img.crop(Image.fromarray(scan._ink(img)[3]).getbbox())
        assert scan._read(crop, False)[0] == ["12345" + suffix]
    monkeypatch.setattr(scan, "recognize", lambda *_: "123" + mark + "45")
    assert scan._read(crop, False)[0] == ["123" + mark + "45"]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_scan_gray_paper_has_no_white_frame(tmp_path, rotation):
    """Дробный край на низком разрешении не обнажает выбеленные пиксели."""
    from pdfmaster.core import scan_patch
    import numpy as np
    path = tmp_path / "gray.pdf"
    area = fitz.Rect(69.25, 80.4, 192.7, 126.35)
    with fitz.open() as doc:
        page = doc.new_page(width=320, height=240)
        photo = Image.new("RGB", (205, 154), "#ababab")
        ImageDraw.Draw(photo).rectangle((63, 59, 74, 73), fill="black")
        page.insert_image(page.rect, stream=scan_patch.encode(photo), keep_proportion=False)
        page.insert_text((91, 108), "OLD", render_mode=3)
        page.insert_text((91, 150), "LABEL", render_mode=3)
        page.set_rotation(rotation)
        doc.save(path)
    model = DocModel.open(str(path))
    patch = Image.new("RGB", (256, 96), "#ababab")
    ImageDraw.Draw(patch).rectangle((95, 31, 134, 64), fill="#202020")
    data = scan_patch.encode(patch.rotate(rotation, expand=True))
    model.add_obj(model.pages[0]["id"], dict(
        t="scan", asset=model.add_asset(data), selection=list(area), rect=list(area),
        angle=-rotation, bounds=[0, 1], slope=0., ink=[.2, .2, .8, .7], fit={},
        limit=1., align="left", text="New", percent=100))
    dest = tmp_path / "result.pdf"
    saver.save(model.sources, model.job_state(), model.assets, str(dest))
    with fitz.open(dest) as doc:
        page = doc[0]
        text = page.get_text()
        assert "LABEL" in text and "OLD" not in text and "New" in text
        for z in [1, 1.25, 3]:
            clip = (area + (-8, -8, 8, 8)) * page.rotation_matrix
            pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip)
            values = np.frombuffer(pix.samples, dtype=np.uint8)
            assert values.max() <= 175 and values.min() < 45
        # Удаляем старые пиксели в самом скане, даже если снять верхний слой.
        photo = fitz.Pixmap(doc, page.get_images()[0][0])
        assert min(photo.pixel(68, 66)) > 240


def test_partial_underline_does_not_move_text(monkeypatch):
    from PIL import ImageFilter
    monkeypatch.setattr(scan, "recognize", lambda *_: "Тест")
    paper = Image.new("RGB", (640, 116), "#b0b0b0")
    draw = ImageDraw.Draw(paper)
    face = ImageFont.truetype(fonts.family_file("serif", italic=True), 66)
    draw.text((110, 89), "Тест", font=face, anchor="ls", fill="#181818")
    draw.line((0, 105, 540, 93), fill="#232323", width=5)
    paper = paper.filter(ImageFilter.GaussianBlur(1.7))
    info = scan.analyze(paper.crop((0, 0, 640, 100)), paper.crop((0, 100, 640, 116)))
    assert .12 < info["ink"][0] < .24
    assert .88 < info["bounds"][1] < 1
    assert info["slope"] == pytest.approx(-.14, abs=.04)


def test_crossbar_position_and_code_choices():
    for y, expected in [(3, "П"), (55, "Ц")]:
        crop = Image.new("L", (180, 60), "white")
        draw = ImageDraw.Draw(crop)
        for x in (4, 44):
            draw.rectangle((x, 0, x+5, 59), fill=0)
        draw.line((4, y, 49, y), fill=0, width=5)
        assert scan._crossbar(crop) == expected
    assert scan._crossbar(Image.new("L", (90, 60), "white")) == ""
    assert scan.code_options("Блок АА-ВЕК-42/7 ГОСТ", "Block AA-VEK-42/7 GOST") == [(8, "ВЕК", "VEK")]
    assert not scan.code_options("АА-ВЕК-42/7", "AA-VEK-41/7")
    assert not scan.code_options("АА-ВЕК-42/7", "AA-VE5-42/7")


def test_rule_cleanup_keeps_cell_edge_and_caption():
    from pdfmaster.core import scan_patch
    paper = Image.new("RGB", (410, 120), "#bbbbbb")
    draw = ImageDraw.Draw(paper)
    draw.rectangle((0, 75, 409, 81), fill="#666666")
    draw.rectangle((31, 0, 35, 119), fill="#111111")
    draw.rectangle((165, 52, 171, 84), fill="#111111")
    draw.rectangle((165, 88, 174, 98), fill="#111111")
    info = dict(rule=(75/120, 82/120), slope=0., bounds=[0, 75/120], ink=[.2,.35,.8,75/120])
    result = scan_patch._clean_rule(paper, paper.copy(), info)
    assert result.getpixel((168, 78)) == (102,)*3
    assert result.getpixel((168, 83)) == (187,)*3
    for rect in [(0,0,50,120), (0,87,410,120)]:
        assert paper.crop(rect).tobytes() == result.crop(rect).tobytes()


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_wrap_scan_roundtrip(tmp_path, angle):
    from pdfmaster.core import scan_patch
    model = fixture(tmp_path / "sample.pdf")
    r = [50,120,190,195] if angle % 180 == 0 else [50,120,125,260]
    obj = dict(t="scan", angle=angle, selection=r, ink=[.05,.45,.86,.79],
               bounds=[0,.9], slope=0., fit={"em":1.3}, limit=1., align="left",
               family="ptserif", text="Первая вторая", percent=100,
               soft=.01, color="#181818", adaptive=True, wrap=True, plain=False)
    paper = Image.new("RGB", (280,150), "#bfbfbf")
    details = {}
    patch, obj["rect"], ratio = scan_patch.render(obj, dict(context=paper,clean=paper), details)
    assert details["rows"] == 2 and ratio > .75
    assert scan_patch._runs(dict(obj, wrap=False))[2] < ratio
    assert len(scan_patch._runs(dict(obj, text="БЛОК-12345-ABCD"))[0]) == 1
    assert patch.crop((0,135,280,150)).tobytes() == paper.crop((0,135,280,150)).tobytes()
    obj["asset"] = model.add_asset(scan_patch.encode(patch))
    model.add_obj(model.pages[0]["id"], obj)
    out = tmp_path / "out.pdf"
    saver.save(model.sources, model.job_state(), model.assets, str(out))
    with fitz.open(out) as doc:
        page = doc[0]
        assert " ".join(page.get_text(clip=r).split()) == obj["text"]
        for word in obj["text"].split():
            assert len(page.search_for(word)) == 1


def test_ruled_metrics_require_text_close_to_line():
    import numpy as np
    # Основная часть букв кончается на y=76, вынос тянется до y=80.
    dark = np.zeros((120, 400), dtype=bool)
    dark[22:76, ::2] = True
    dark[76:80, 20:24] = True
    original = dict(baseline=.97, em=1.4, stretch=.94)
    info = original.copy()
    scan._ruled_metrics(info, dark, 20, 80, 80, (.68, .74))
    assert info["rule_bottom"] == .74
    assert info["baseline"] == pytest.approx(56/60)
    assert info["em"] < original["em"]
    assert info["em"]*info["stretch"] == pytest.approx(original["em"]*original["stretch"])
    for hi, rule in [(80, None), (93, (.79, .84))]:
        info = original.copy()
        scan._ruled_metrics(info, dark, 20, 80, hi, rule)
        assert info == original


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize("slope", [-.04, 0, .04])
def test_descender_on_rule_does_not_lift_text_or_clear_the_rule(angle, slope):
    from pdfmaster.core import scan_patch
    import numpy as np
    w, h = 480, 120
    selection = [0, 0, w, h] if angle % 180 == 0 else [0, 0, h, w]
    field = np.full((h, w, 3), 191, dtype=np.uint8)
    y = np.arange(h)[:, None] - scan._offsets(w, slope*h)
    field[(y >= 80) & (y < 87)] = 110
    field[(y == 83)] = 7
    field[(y >= 90) & (y < 103)] = 42
    paper = Image.fromarray(field)
    fit = dict(em=1.36, stretch=1., baseline=.96, rule_bottom=87/h)
    obj = dict(angle=angle, selection=selection, ink=[.08, .20, .84, 80/h], fit=fit,
               bounds=[0,80/h], slope=slope, limit=1., align="left", text="Тест",
               percent=100, soft=.012, family="ptserif", italic=True, color="#202020", plain=False)
    base = scan_patch._runs(obj)[0][0].origin
    obj["text"] = "Тестр"
    assert scan_patch._runs(obj)[0][0].origin == pytest.approx(base, abs=.01)
    result, _, _ = scan_patch.render(obj, dict(clean=paper, context=paper))
    result = np.asarray(result)
    assert np.array_equal(result[y >= 87], field[y >= 87])
    assert np.all(result[y >= 80] <= field[y >= 80])
    assert np.any(result[y >= 80] < field[y >= 80])
    # Для сохранённых черновиков без метрик линейки оставляем прежнюю посадку.
    del fit["rule_bottom"]
    assert scan_patch._runs(obj)[0][0].origin != pytest.approx(base, abs=.01)
    old, _, _ = scan_patch.render(obj, dict(clean=paper, context=paper))
    assert np.array_equal(np.asarray(old)[y >= 80], field[y >= 80])


def test_scan_tone_correction_only_for_matching_style():
    from pdfmaster.core import scan_patch
    import numpy as np
    paper = Image.new("RGB", (410, 110), "#bababa")
    fit = dict(family="ptserif", bold=False, italic=True, em=1.25, baseline=.85, ink_gain=.6)
    obj = dict(angle=0, selection=[0,0,410,110], ink=[.08,.12,.8,.82], fit=fit,
               bounds=[0,1], slope=0., limit=1., align="left", text="Образец",
               percent=100, soft=.015, color="#181818", plain=False,
               family="ptserif", bold=False, italic=True)

    def pixels(gain, **opts):
        config = dict(obj, **opts, fit=dict(fit, ink_gain=gain))
        return np.asarray(scan_patch.render(config, dict(clean=paper,context=paper))[0])

    assert pixels(.6).mean() < pixels(0.).mean()
    assert np.array_equal(pixels(.6, bold=True), pixels(0., bold=True))
    assert np.array_equal(pixels(.6, soft=0.), pixels(0., soft=0.))
