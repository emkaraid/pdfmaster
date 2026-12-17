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


def test_numeric_trailing_dot_requires_ink(monkeypatch):
    monkeypatch.setattr(scan, "recognize", lambda *_: "12345.")
    for suffix in ("", "."):
        img = sample("12345"+suffix).crop((0, 0, 240, 150)).convert("L")
        crop = img.crop(Image.fromarray(scan._ink(img)[3]).getbbox())
        assert scan._read(crop, False)[0] == ["12345"+suffix]
