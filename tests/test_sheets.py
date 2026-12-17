import io

import numpy as np
import pymupdf as fitz
import pytest
from PIL import Image, ImageDraw, ImageFont

from pdfmaster.core import fonts, sheets


def sheet(angle=0):
    image = Image.new("RGB", (850, 1100), "white")
    face = ImageFont.truetype(fonts.family_file("serif"), 44)
    for i in range(10):
        ImageDraw.Draw(image).text((80, 80 + i * 90), "Номер документа 12345", font=face, fill="black")
    buf = io.BytesIO()
    image.rotate(angle, fillcolor="white").save(buf, "PNG")
    doc = fitz.open()
    p = doc.new_page(width=425, height=550)
    p.insert_image(p.rect, stream=buf.getvalue())
    return doc


def test_searchable_pdf():
    with sheet() as doc:
        page = doc[0]
        before = page.get_pixmap().samples
        assert sheets.recognize_page(page) == "ocr"
        assert page.search_for("12345")
        assert sheets.recognize_page(page) == "existing"
        assert before == page.get_pixmap().samples
        assert len(page.get_images()) == 1


@pytest.mark.parametrize("deg", [-2, 1.5])
def test_deskew(deg):
    with sheet(deg) as doc:
        page = doc[0]
        assert sheets.skew(sheets.raster(page, 1450, gray=True)) == pytest.approx(-deg, abs=.2)
        assert sheets.straighten(page) == "aligned"
        assert sheets.skew(sheets.raster(page, 1450, gray=True)) == 0
        assert np.mean(np.asarray(sheets.raster(page, 500, gray=True))) < 253


def test_compare_and_preview():
    from pdfmaster.core import compare
    with sheet() as a, sheet() as b:
        assert compare.summarize(a, b) == [""]
        b[0].insert_text((20, 230), "Updated")
        b.new_page()
        assert compare.summarize(a, b) == ["Текст изменён", "Только во втором"]
        images, note = compare.pair(a, b, 0, True)
        assert "Updated" in note and images[0] != images[1]
        assert compare.pair(a, b, 1, False)[0][0] is None
        assert all(compare.preview(a, 0, {"phone_scans": True})[0])


def test_target(tmp_path):
    from pdfmaster.core import saver, compare
    from pdfmaster.core.model import DocModel
    with sheet() as doc:
        page = doc.new_page()
        data = io.BytesIO()
        Image.effect_noise((1000, 1400), 50).convert("RGB").save(data, "JPEG", quality=94)
        page.insert_image(page.rect, stream=data.getvalue())
        page.insert_text((100, 100), "Keep text")
        model = DocModel.from_bytes(doc.tobytes(), "source.pdf")
        preview, _ = compare.preview(doc, 1, {"target": 200000})
    path = tmp_path / "out.pdf"
    info = saver.save(model.sources, model.job_state(), {}, str(path), {"optimize": {"target": 200000}})
    assert info["size"] <= 200000
    with fitz.open(path) as output:
        assert "Keep text" in output[1].get_text()
        assert compare.png(sheets.raster(output[1], 2600, annots=True)) == preview[1]


def test_cyrillic_search():
    with sheet() as doc:
        page = doc[0]
        sheets.recognize_page(page)
        assert len(sheets.search(page, "НОМЕР")) == len(sheets.search(page, "номер")) > 0


def test_style():
    from pdfmaster.core import scan
    img = Image.new("RGB", (650, 140), "#dbdcdb")
    face = ImageFont.truetype(fonts.family_file("serif", True), 92)
    ImageDraw.Draw(img).text((40, 8), "Пример", font=face, fill="#131313")
    style = scan.suggest_style(img, "Пример")
    assert style["bold"] and style["family"] == "serif"
