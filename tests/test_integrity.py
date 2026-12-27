"""Public regression samples generated from scratch. No real documents."""
import pymupdf as fitz
import pytest
from PySide6.QtCore import QPointF

from pdfmaster.core import bake, saver
from pdfmaster.core.model import DocModel
from pdfmaster.core.textlines import extract_lines
from tests.test_ui import ui, open_copy  # noqa: F401


@pytest.fixture
def model():
    with fitz.open() as doc:
        for _ in range(3):
            doc.new_page(width=400, height=245)
        p = doc[0]
        p.insert_text((32, 42), "Page 1", fontsize=20)
        p.insert_text((32, 84), "Review only", fontsize=16)
        p.add_redact_annot((26, 60, 220, 93), text="pending")
        w = fitz.Widget()
        w.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        w.field_name = "Budget"
        w.field_value = "BUDGET-88"
        w.rect = fitz.Rect(26, 120, 190, 154)
        doc[1].add_widget(w)
        doc.embfile_add("example.txt", b"EXAMPLE", desc="description")
        return DocModel.from_bytes(doc.tobytes(), "example.pdf")


def saved(m, tmp_path, **kw):
    out = tmp_path / "out.pdf"
    saver.save(m.sources, m.job_state(), m.assets, str(out), **kw)
    return fitz.open(stream=out.read_bytes(), filetype="pdf")


def test_catalog_after_reorder_and_delete(model, tmp_path):
    model.move_pages([model.pages[1]["id"]], 0)
    for count in (3, 2):
        with saved(model, tmp_path) as doc:
            assert len(doc) == count
            assert doc.embfile_get("example.txt") == b"EXAMPLE"
            assert doc.embfile_info(0)["description"] == "description"
            assert doc.is_form_pdf and [w.field_value for w in doc[0].widgets()] == ["BUDGET-88"]
        model.delete_pages([model.pages[-1]["id"]])


def test_extract_and_explicit_attachment_removal(model, tmp_path):
    with saved(model, tmp_path, page_ids=[p["id"] for p in model.pages]) as doc:
        assert not doc.embfile_count()
    with saved(model, tmp_path, options={"optimize": {"remove_attachments": True}}) as doc:
        assert not doc.embfile_count()


def test_refuse_corrupt_output_before_replace(model, tmp_path, monkeypatch):
    original = saver.build_document
    def drop(*args):
        d = original(*args)
        d.embfile_del("example.txt")
        return d
    monkeypatch.setattr(saver, "build_document", drop)
    path = tmp_path / "out.pdf"
    path.write_bytes(b"untouched")
    with pytest.raises(IOError, match="вложений"):
        saved(model, tmp_path)
    assert path.read_bytes() == b"untouched"


def test_pending_redaction_survives_edit_and_erase(model, tmp_path):
    pid = model.pages[0]["id"]
    line = extract_lines(model.main_source.doc[0])[0]
    model.add_obj(pid, dict(t="edit", lines=[line], text="Page 4"))
    model.add_obj(pid, dict(t="erase", rect=[10, 100, 38, 140]))
    with saved(model, tmp_path) as doc:
        p = doc[0]
        assert "Review only" in p.get_text() and "Page4" in "".join(p.get_text(clip=fitz.Rect(0, 0, 160, 55)).split())
        assert [a.type[0] for a in p.annots()] == [fitz.PDF_ANNOT_REDACT]
        p.apply_redactions()
        assert "Review only" not in p.get_text()


def test_erase_widget_and_added_text_then_replace(model, tmp_path):
    pid = model.pages[1]["id"]
    model.add_obj(pid, dict(t="text", x=50, y=112, text="ADDED-88", size=14))
    model.add_obj(pid, dict(t="erase", rect=[15, 98, 250, 165]))
    model.add_obj(pid, dict(t="text", x=50, y=112, text="NEW", size=14))
    with saved(model, tmp_path) as doc:
        assert not list(doc[1].widgets()) and not doc.is_form_pdf
        assert b"BUDGET-88" not in doc.tobytes()
        assert doc[1].get_text().strip() == "NEW"
    model.undo()
    model.undo()
    with saved(model, tmp_path) as doc:
        assert doc.is_form_pdf and "ADDED-88" in doc[1].get_text()


def test_partial_widget_blocked(model, tmp_path):
    model.add_obj(model.pages[1]["id"], dict(t="erase", rect=[15, 110, 30, 165]))
    with pytest.raises(ValueError, match="целиком"):
        saved(model, tmp_path)


@pytest.mark.parametrize("index", [0, 2])
def test_new_text_wrap_and_bottom(ui, fx, tmp_path, index):  # noqa: F811
    app, _, win = ui
    t, _ = open_copy(app, win, fx["pages"], tmp_path)
    v = t.view
    win.set_mode("addtext")
    page = v.page_item_at_index(index)
    text = "Проверка длинной строки у края листа. Конец предложения 9876543210123456789012345"
    v.start_new_text(page, QPointF(page.w - 115, 240))
    v.editing.editor.setPlainText(text)
    assert v.finish_edit()
    with saved(t.model, tmp_path) as doc:
        assert "".join(text.split()) in "".join(doc[index].get_text().split())
    v.start_new_text(page, QPointF(20, page.h - 4))
    v.editing.editor.setPlainText("One\nTwo")
    assert not v.finish_edit()
    assert v.finish_edit(False)
    t.model.mark_saved()
    win.close_tab(win.tabs.indexOf(t))

def test_visible_text_fully_inside_drag_despite_font_leading(model, tmp_path):
    pid = model.pages[2]["id"]
    model.add_obj(pid, dict(t="text", x=50, y=103, text="ADDED-88", size=12, family="serif"))
    frame = [30.85, 103.81, 235.03, 154.85]
    assert not bake.partial_object(model.page_objs(pid), fitz.Rect(frame))
    assert bake.partial_object(model.page_objs(pid), fitz.Rect(50, 102, 75, 141))
    model.add_obj(pid, dict(t="erase", rect=frame))
    with saved(model, tmp_path) as doc:
        assert not doc[2].get_text().strip()
