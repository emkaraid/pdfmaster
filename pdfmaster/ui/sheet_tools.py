"""Распознавание и выравнивание сканов с сохранением в отдельный PDF."""
import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QLabel, QLineEdit, QMessageBox, QVBoxLayout)

from ..core.ops import parse_ranges


def process_dialog(tab, mode):
    if tab.view.editing is not None and not tab.view.finish_edit(True):
        return
    m = tab.model
    dlg = QDialog(tab)
    dlg.setWindowTitle("Обработка сканов")
    dlg.setMinimumWidth(440)
    layout = QVBoxLayout(dlg)
    layout.setContentsMargins(22, 18, 22, 18)
    layout.setSpacing(12)
    def hint(text):
        label = QLabel(text)
        label.setWordWrap(True)
        layout.addWidget(label)
    ocr = QCheckBox("Распознать текст для поиска и копирования")
    ocr.setChecked(mode == "ocr")
    layout.addWidget(ocr)
    hint("Русский и английский языки, без интернета. Текст может содержать ошибки. Листы с готовым текстом пропускаются.")
    deskew = QCheckBox("Выровнять наклон сканов")
    deskew.setChecked(mode == "deskew")
    layout.addWidget(deskew)
    hint("Небольшой наклон до 5°. Листы с формами и комментариями пропускаются.")
    choice = QComboBox()
    choice.addItems([f"Все листы ({len(m.pages)})", f"Текущий лист ({tab.view.current_page()+1})",
                     "Указать номера…"])
    layout.addWidget(choice)
    ranges = QLineEdit()
    ranges.setPlaceholderText("Например, 1–3, 5, 8")
    ranges.hide()
    choice.currentIndexChanged.connect(lambda i: ranges.setVisible(i == 2))
    layout.addWidget(ranges)
    hint("Сохраним новый PDF и откроем его в соседней вкладке. На большой документ может уйти несколько минут.")
    buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
    go = buttons.button(QDialogButtonBox.Ok)
    go.setText("Сохранить копию…")
    go.setProperty("primary", True)
    buttons.button(QDialogButtonBox.Cancel).setText("Отмена")
    for check in (ocr, deskew):
        check.toggled.connect(lambda: go.setEnabled(ocr.isChecked() or deskew.isChecked()))
    buttons.rejected.connect(dlg.reject)
    indices = []
    def accept():
        try:
            if choice.currentIndex() == 2:
                groups = parse_ranges(ranges.text(), len(m.pages))
                indices.extend(sorted({i for g in groups for i in g}))
            elif choice.currentIndex() == 1:
                indices.append(tab.view.current_page())
            else:
                indices.extend(range(len(m.pages)))
        except ValueError as exc:
            QMessageBox.warning(dlg, "Номера листов", str(exc))
            return
        dlg.accept()
    buttons.accepted.connect(accept)
    layout.addWidget(buttons)
    accepted = dlg.exec()
    opts = dict(ocr=ocr.isChecked(), deskew=deskew.isChecked(), indices=indices)
    dlg.deleteLater()
    if not accepted or not tab._confirm_restrictions():
        return
    suffix = "с поиском" if opts["ocr"] else "выровнено"
    base = os.path.splitext(m.path or os.path.join(tab.ctx.last_dir(), m.name))[0]
    path, _ = QFileDialog.getSaveFileName(tab, "Сохранить копию", f"{base} — {suffix}.pdf", "PDF (*.pdf)")
    if not path:
        return
    if not path.lower().endswith(".pdf"):
        path += ".pdf"

    def report(ok, info=None):
        if not ok:
            return
        labels = {"aligned": "Выровнено", "ocr": "Распознано", "existing": "Уже содержат текст",
                  "empty": "Текст не найден", "interactive": "С пометками или полями",
                  "straight": "Без заметного наклона", "other": "Без скана"}
        text = "   ·   ".join(f"{labels[k]} — {v}" for k, v in info["sheets"].items())
        window = tab.window()
        window.open_paths([path])
        if opts["ocr"] and window.tab() is not tab:
            window.tab().open_search()
        window.toast.show_msg(text, 9000)

    tab._save_to(path, done_cb=report, report_info=True, as_new=True, quiet=True, extra={"sheets": opts})
