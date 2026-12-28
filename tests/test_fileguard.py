import os
from pathlib import Path

import pymupdf as fitz
import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from pdfmaster.core import fileguard, saver
from tests.test_ui import ui, open_copy, pump, save  # noqa: F401


def rotate(tab):
    tab.model.rotate_pages([tab.model.pages[0]["id"]])


def test_revision_roundtrip(tmp_path, fx):
    from pdfmaster.core.model import DocModel
    target = tmp_path / "Акт с пробелами.pdf"
    original = Path(fx["act"]).read_bytes()
    target.write_bytes(original)
    model = DocModel.open(str(target))
    guard = {"revision": model.disk_revision, "digest": model.disk_digest}
    for data in (Path(fx["pages"]).read_bytes(), original):
        assert guard["revision"] == fileguard.revision(target)
        with target.open("rb") as src:
            assert guard["revision"] == fileguard.stamp(os.fstat(src.fileno()))
        info = saver.write_atomic(str(target), lambda p: Path(p).write_bytes(data), guard)
        assert target.read_bytes() == data
        guard = {"revision": info["disk_revision"], "digest": info["disk_digest"]}


def test_late_external_write_and_disappearing_file(tmp_path, fx):
    target = tmp_path / "existing.pdf"
    original = Path(fx["act"]).read_bytes()
    target.write_bytes(original)
    other = Path(fx["pages"]).read_bytes()
    def writer(tmp):
        Path(tmp).write_bytes(original)
        target.write_bytes(other)
    for rev in (fileguard.revision(target), None):
        with pytest.raises(fileguard.ChangedOnDisk):
            saver.write_atomic(str(target), writer, {"revision": rev})
        assert target.read_bytes() == other
    with pytest.raises(fileguard.ChangedOnDisk):
        saver.write_atomic(str(target), lambda p: Path(p).write_bytes(original),
                           {"revision": fileguard.revision(target), "digest": "wrong"})
    assert not list(tmp_path.glob(".*tmp"))


@pytest.mark.parametrize("choice", ["copy", "cancel", "reload", "replace"])
def test_external_change(ui, tmp_path, fx, monkeypatch, choice):  # noqa: F811
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    rotate(tab)
    changed = Path(fx["pages"]).read_bytes()
    Path(path).write_bytes(changed)
    copy = str(tmp_path / "mine.pdf")
    conflicts = []
    def choose(path):
        conflicts.append(path)
        return choice if len(conflicts) == 1 else "cancel"
    monkeypatch.setattr(tab, "_conflict_choice", choose)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (copy, ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    results = []
    tab.save(results.append)
    assert pump(app, until=lambda: results)
    assert results == [choice in ("replace", "copy")]
    if choice != "replace":
        assert Path(path).read_bytes() == changed
    if choice == "reload":
        assert len(win.tab().model.pages) == 6 and not win.tab().model.dirty
    elif choice == "cancel":
        assert tab.model.dirty
    else:
        if choice == "replace":
            assert fileguard.backup_path(path).read_bytes() == changed
        assert tab.model.path == (copy if choice == "copy" else path)
        with fitz.open(tab.model.path) as doc:
            assert doc[0].rotation == 90
        rotate(tab)
        save(app, tab)
        win.previous_copy()
        assert win.tab().model.path is None and win.tab().model.main_source.doc[0].rotation == 90
    assert conflicts == [path]


def test_conflicting_tabs_and_inflight(ui, tmp_path, fx, monkeypatch):  # noqa: F811
    app, ctx, win = ui
    first, a = open_copy(app, win, fx["act"], tmp_path)
    other, b = open_copy(app, win, fx["pages"], tmp_path)
    rotate(first)
    seen = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: seen.append(a[1]))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (b, ""))
    first.save_as()
    assert first.model.path == a and first.model.dirty
    assert Path(b).read_bytes() == Path(fx["pages"]).read_bytes()
    alt = tmp_path / "pending.pdf"
    first._save_to(str(alt), page_ids=[first.model.pages[0]["id"]])
    other._save_to(str(alt))
    assert seen == ["Файл занят"]*2
    assert pump(app, until=lambda: not first._saving)
    if os.name != "nt":
        link = tmp_path / "alias.pdf"
        link.symlink_to(b)
        first._save_to(str(link))
        assert len(seen) == 3 and link.is_symlink()


def test_print_pdf_refuses_open_tab(ui, tmp_path, fx, monkeypatch):  # noqa: F811
    from pdfmaster.ui import printing
    app, _, win = ui
    first, a = open_copy(app, win, fx["act"], tmp_path)
    _, b = open_copy(app, win, fx["pages"], tmp_path)
    warnings = []
    def accept(dialog):
        dialog.printer().setOutputFileName(b)
        return 1
    monkeypatch.setattr(printing.QPrintDialog, "exec", accept)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    printing.print_document(first)
    assert warnings and not first._printing and first.print_target is None
    assert Path(b).read_bytes() == Path(fx["pages"]).read_bytes()


def test_save_as_after_conflict_keeps_copy_path(ui, tmp_path, fx, monkeypatch):  # noqa: F811
    app, _, win = ui
    tab, a = open_copy(app, win, fx["act"], tmp_path)
    rotate(tab)
    changed = Path(fx["pages"]).read_bytes()
    Path(a).write_bytes(changed)
    copy = str(tmp_path / "new.pdf")
    paths = iter([a, copy])
    monkeypatch.setattr(tab, "_conflict_choice", lambda p: "copy")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (next(paths), ""))
    tab.save_as()
    assert pump(app, until=lambda: not tab._saving)
    assert tab.model.path == copy and Path(a).read_bytes() == changed
    assert not tab.model.dirty


@pytest.mark.parametrize("backup", [True, False])
def test_metadata_only_silent_but_same_size_external_edit_protected(ui, tmp_path, fx, monkeypatch, backup):  # noqa: F811
    app, ctx, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    old = ctx.settings.value("save/backup", True, type=bool)
    ctx.settings.setValue("save/backup", backup)
    conflicts = []
    monkeypatch.setattr(tab, "_conflict_choice", lambda p: conflicts.append(p) or "cancel")
    try:
        # Изменилось лишь время. При сохранении всё равно проверяем содержимое.
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns - 4_000_000_000))
        assert tab.model.disk_revision != fileguard.revision(path)
        rotate(tab)
        save(app, tab)
        assert not conflicts and not tab.model.dirty
        original = Path(path).read_bytes()
        external = original.replace(b"%PDF-", b"%pdf-", 1)
        assert original != external and len(original) == len(external)
        Path(path).write_bytes(external)
        rotate(tab)
        result = []
        tab.save(result.append)
        assert pump(app, until=lambda: result)
        assert result == [False] and conflicts == [path]
        assert Path(path).read_bytes() == external and tab.model.dirty
        if backup:
            assert fileguard.backup_path(path).read_bytes() == Path(fx["act"]).read_bytes()
        else:
            assert not fileguard.backup_path(path).exists()
    finally:
        ctx.settings.setValue("save/backup", old)


def test_save_conflict_cancel_copy_signals_completion(ui, tmp_path, fx, monkeypatch):  # noqa: F811
    app, _, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    rotate(tab)
    changed = Path(path).read_bytes() + b"\n"
    Path(path).write_bytes(changed)
    monkeypatch.setattr(tab, "_conflict_choice", lambda _: "copy")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: ("", ""))
    results = []
    tab.save(results.append)
    assert results == [False] and tab.model.dirty and not tab._saving
    assert Path(path).read_bytes() == changed


def test_replace_requires_new_confirmation_if_file_changed_again(ui, tmp_path, fx, monkeypatch):  # noqa: F811
    app, _, win = ui
    tab, path = open_copy(app, win, fx["act"], tmp_path)
    rotate(tab)
    changed = Path(path).read_bytes() + b"\n"
    Path(path).write_bytes(changed)
    choices = []
    def choose(_):
        choices.append(True)
        if len(choices) == 1:
            Path(path).write_bytes(changed[:-1] + b" ")
            stamp = os.stat(path)
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns - 4_000_000_000))
            return "replace"
        return "cancel"
    monkeypatch.setattr(tab, "_conflict_choice", choose)
    results = []
    tab.save(results.append)
    assert pump(app, until=lambda: results)
    assert results == [False] and len(choices) == 2 and tab.model.dirty
    assert Path(path).read_bytes() == changed[:-1] + b" "
