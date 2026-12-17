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
