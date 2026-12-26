"""Проверка PDF для очереди печати без принтера, диалогов и вызова lp."""
import numpy as np
import pymupdf as fitz
import pytest

from pdfmaster.ui.printing import fit_to_paper


def _paper_view(page):
    """Эталон — видимая страница, повёрнутая на бумаге против часовой при необходимости."""
    pix = page.get_pixmap(alpha=False)
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    return np.rot90(rgb) if pix.width > pix.height else rgb


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("width,height", [(595, 842), (842, 595)])
def test_print_preserves_rotated_corners(tmp_path, width, height, rotation):
    src, dst = tmp_path / "source.pdf", tmp_path / "paper.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=width + 60, height=height + 80)
        page.set_cropbox(fitz.Rect(20, 30, width + 20, height + 30))
        for i, (x, y) in enumerate(((15, 15), (width - 45, 15),
                                    (15, height - 45), (width - 45, height - 45))):
            page.draw_rect((x, y, x + 30, y + 30), color=None, fill=(i / 4, 0, 0))
        page.set_rotation(rotation)
        doc.save(src)

    assert fit_to_paper(str(src), str(dst), 595, 842) == 1
    with fitz.open(src) as original, fitz.open(dst) as paper:
        page = paper[0]
        assert page.rect == fitz.Rect(0, 0, 595, 842)
        assert not page.get_images()
        expected, actual = _paper_view(original[0]), _paper_view(page)
        for y in (30, -30):
            for x in (30, -30):
                assert actual[y, x].tolist() == expected[y, x].tolist()


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_print_flattens_printable_annotations_and_fields(tmp_path, rotation):
    src, dst = tmp_path / "form.pdf", tmp_path / "paper.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=595, height=842)
        page.add_freetext_annot((100, 200, 380, 250), "APPROVED", fontsize=23, text_color=(1, 0, 0))
        field = fitz.Widget()
        field.field_name = "Amount"
        field.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        field.field_value = "230000"
        field.rect = fitz.Rect(100, 300, 380, 335)
        page.add_widget(field)
        note = page.add_freetext_annot((100, 400, 380, 450), "SCREEN_ONLY")
        note.set_flags(0)
        page.set_rotation(rotation)
        doc.save(src)

    before = src.read_bytes()
    fit_to_paper(str(src), str(dst), 595, 842)
    assert src.read_bytes() == before
    with fitz.open(src) as original, fitz.open(dst) as paper:
        page = paper[0]
        assert not page.annot_xrefs() and not page.get_images()
        assert sorted(page.get_text().split()) == ["230000", "APPROVED"]
        expected, actual = _paper_view(original[0]), _paper_view(page)
        # Сравниваем видимые надписи без экранной пометки, которая не должна печататься.
        for y in (slice(200, 335), slice(842 - 335, 842 - 200)):
            assert np.mean(np.abs(actual[y].astype(float) - expected[y])) < 1
