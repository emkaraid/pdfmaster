"""Векторные иконки панели инструментов (рисуются QPainter, подходят под тёмную тему)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPalette, QPen, QPixmap

_cache: dict = {}


def _ink(disabled=False) -> QColor:
    from . import theme
    return QGuiApplication.palette().color(QPalette.Disabled, QPalette.WindowText) if disabled else theme.color("text")


def _draw(name: str, p: QPainter, c: QColor) -> None:
    pen = QPen(c, 1.75, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    P = QPointF
    if name in ("leftpanel", "rightpanel"):
        p.drawRoundedRect(QRectF(2.5, 4, 19, 16), 2, 2)
        x = 9 if name == "leftpanel" else 15
        p.drawLine(P(x, 4), P(x, 20))
        for y in (8, 12, 16):
            p.drawPoint(P(6 if x == 9 else 18, y))
    elif name == "open":
        path = QPainterPath(P(3, 7))
        path.lineTo(3, 19); path.lineTo(19, 19); path.lineTo(21, 10); path.lineTo(7, 10); path.lineTo(5, 15)
        p.drawPath(path)
        path = QPainterPath(P(3, 15)); path.lineTo(3, 5); path.lineTo(9, 5); path.lineTo(11, 7); path.lineTo(18, 7); path.lineTo(18, 10)
        p.drawPath(path)
    elif name == "save":
        path = QPainterPath(P(5, 3))
        for pt in (P(16, 3), P(21, 8), P(21, 19)):
            path.lineTo(pt)
        path.quadTo(P(21, 21), P(19, 21))
        path.lineTo(P(5, 21))
        path.quadTo(P(3, 21), P(3, 19))
        path.lineTo(P(3, 5))
        path.quadTo(P(3, 3), P(5, 3))
        p.drawPath(path)
        p.drawLine(P(8, 3), P(8, 8))
        p.drawLine(P(8, 8), P(15, 8))
        p.drawLine(P(15, 8), P(15, 3))
        p.drawRoundedRect(QRectF(7, 13, 10, 8), 1, 1)
    elif name == "layout":
        p.drawRoundedRect(QRectF(3, 3, 18, 18), 3, 3)
        p.drawLine(P(3, 9), P(21, 9))
        p.drawLine(P(10, 9), P(10, 21))
    elif name == "reading":
        for x, u in ((3, 1), (21, -1)):
            for y, v in ((3, 1), (21, -1)):
                p.drawLine(P(x, y), P(x + u * 5, y))
                p.drawLine(P(x, y), P(x, y + v * 5))
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 13, 13), 2, 2)
        path = QPainterPath(P(5, 16))
        path.quadTo(P(3, 16), P(3, 14))
        path.lineTo(P(3, 5))
        path.quadTo(P(3, 3), P(5, 3))
        path.lineTo(P(14, 3))
        path.quadTo(P(16, 3), P(16, 5))
        p.drawPath(path)
    elif name == "right":
        p.drawLine(P(9, 6), P(15, 12))
        p.drawLine(P(15, 12), P(9, 18))
    elif name == "saveas":
        p.drawRoundedRect(QRectF(3, 6, 14, 14), 2, 2)
        p.drawRect(QRectF(6, 6, 7, 4))
        path = QPainterPath(P(15, 4)); path.lineTo(21, 4); path.lineTo(21, 10)
        p.drawPath(path)
        p.drawLine(P(21, 4), P(14, 11))
    elif name == "grid":
        for x in (3, 13):
            for y in (3, 13):
                p.drawRoundedRect(QRectF(x, y, 8, 8), 1.5, 1.5)
    elif name == "ruler":
        p.save(); p.translate(12, 12); p.rotate(-35)
        p.drawRect(QRectF(-11, -4, 22, 8))
        for k in range(-8, 9, 3):
            p.drawLine(P(k, -4), P(k, -1 if k % 2 else 0))
        p.restore()
    elif name == "optimize":
        p.drawRoundedRect(QRectF(4, 2, 16, 20), 2, 2)
        p.drawLine(P(12, 6), P(12, 15)); p.drawLine(P(9, 12), P(12, 15)); p.drawLine(P(15, 12), P(12, 15))
        p.drawLine(P(8, 18), P(16, 18))
    elif name == "select":
        path = QPainterPath(P(6, 3)); path.lineTo(6, 19); path.lineTo(10, 15); path.lineTo(13, 21); path.lineTo(15, 20)
        path.lineTo(12, 14); path.lineTo(18, 14); path.closeSubpath()
        p.drawPath(path)
    elif name == "scan":
        for x, u in ((3, 1), (21, -1)):
            for y, v in ((4, 1), (20, -1)):
                p.drawLine(P(x, y), P(x + u * 4, y))
                p.drawLine(P(x, y), P(x, y + v * 4))
        p.drawLine(P(8, 8), P(16, 8))
        p.drawLine(P(12, 8), P(12, 16))
        p.drawLine(P(10, 16), P(14, 16))
    elif name == "edittext":
        path = QPainterPath(P(4, 16))
        path.lineTo(P(15.8, 4.2))
        path.cubicTo(P(18.9, 1.1), P(23, 5.1), P(19.8, 8.3))
        path.lineTo(P(8, 20))
        path.lineTo(P(3, 21))
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(P(14, 6), P(18, 10))
        p.drawLine(P(13, 21), P(21, 21))
    elif name == "addtext":
        p.drawRect(QRectF(3, 6, 18, 13))
        p.drawLine(P(7, 10), P(14, 10)); p.drawLine(P(10.5, 10), P(10.5, 16))
        p.drawLine(P(17, 1.5), P(17, 6.5)); p.drawLine(P(14.5, 4), P(19.5, 4))
    elif name == "erase":
        path = QPainterPath(P(3, 14))
        for pt in (P(13, 4), P(21, 12), P(13, 20), P(8, 20), P(3, 15)):
            path.lineTo(pt)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(P(7, 10), P(15, 18))
        p.drawLine(P(13, 20), P(22, 20))
    elif name == "stamp":
        p.drawEllipse(QRectF(5, 3, 14, 10))
        p.drawLine(P(10, 13), P(9, 17)); p.drawLine(P(14, 13), P(15, 17))
        p.drawRoundedRect(QRectF(4, 17, 16, 3.5), 1, 1)
    elif name == "sign":
        path = QPainterPath(P(3, 16))
        path.cubicTo(6, 4, 9, 4, 8, 14); path.cubicTo(8, 20, 12, 8, 14, 12); path.cubicTo(15, 15, 17, 13, 21, 11)
        p.drawPath(path)
        p.drawLine(P(3, 20), P(21, 20))
    elif name in ("undo", "redo"):
        if name == "redo":
            p.translate(24, 0); p.scale(-1, 1)
        path = QPainterPath(P(8, 6)); path.lineTo(4, 10); path.lineTo(8, 14)
        p.drawPath(path)
        path = QPainterPath(P(4, 10)); path.lineTo(14, 10); path.cubicTo(22, 10, 22, 20, 14, 20); path.lineTo(10, 20)
        p.drawPath(path)
    elif name in ("zoomin", "zoomout"):
        p.drawEllipse(QRectF(3, 3, 13, 13)); p.drawLine(P(14, 14), P(21, 21))
        p.drawLine(P(6.5, 9.5), P(12.5, 9.5))
        if name == "zoomin":
            p.drawLine(P(9.5, 6.5), P(9.5, 12.5))
    elif name == "fitwidth":
        p.drawRect(QRectF(5, 3, 14, 18))
        p.drawLine(P(1, 12), P(23, 12)); p.drawLine(P(1, 12), P(4, 9)); p.drawLine(P(1, 12), P(4, 15))
        p.drawLine(P(23, 12), P(20, 9)); p.drawLine(P(23, 12), P(20, 15))
    elif name == "fitpage":
        p.drawRect(QRectF(6, 3, 12, 18))
        for a, b in ((P(3, 6), P(3, 2)), (P(21, 6), P(21, 2)), (P(3, 18), P(3, 22)), (P(21, 18), P(21, 22))):
            p.drawLine(a, b)
    elif name == "print":
        p.drawRect(QRectF(6, 3, 12, 5))
        body = QPainterPath(P(6, 17))
        for point in (P(2, 17), P(2, 8), P(22, 8), P(22, 17), P(18, 17)):
            body.lineTo(point)
        p.drawPath(body)
        p.drawPoint(P(18, 11))
        p.drawRect(QRectF(6, 14, 12, 7))
        p.drawLine(P(9, 17.5), P(15, 17.5))
    elif name == "search":
        p.drawEllipse(QRectF(3, 3, 13, 13)); p.drawLine(P(14, 14), P(21, 21))
    elif name == "rotate":
        path = QPainterPath()
        path.arcMoveTo(QRectF(4, 4, 16, 16), 120); path.arcTo(QRectF(4, 4, 16, 16), 120, -270)
        p.drawPath(path)
        end = QPointF(12 + 8 * math.cos(math.radians(-150)), 12 - 8 * math.sin(math.radians(-150)))
        p.drawLine(end, end + P(4, 0)); p.drawLine(end, end + P(0, -4))
    elif name == "rotateleft":
        p.translate(24, 0); p.scale(-1, 1)
        _draw("rotate", p, c)
    elif name == "trash":
        p.drawLine(P(4, 6), P(20, 6)); p.drawRect(QRectF(9, 3, 6, 3))
        path = QPainterPath(P(6, 6)); path.lineTo(7, 21); path.lineTo(17, 21); path.lineTo(18, 6)
        p.drawPath(path)
        p.drawLine(P(10, 10), P(10, 17)); p.drawLine(P(14, 10), P(14, 17))
    elif name == "blank":
        p.drawRect(QRectF(5, 3, 14, 18)); p.drawLine(P(12, 8), P(12, 16)); p.drawLine(P(8, 12), P(16, 12))
    elif name == "insert":
        p.drawRect(QRectF(7, 3, 14, 18)); p.drawLine(P(1, 12), P(11, 12)); p.drawLine(P(8, 9), P(11, 12))
        p.drawLine(P(8, 15), P(11, 12))
    elif name == "extract":
        p.drawRect(QRectF(3, 3, 14, 18)); p.drawLine(P(11, 12), P(23, 12)); p.drawLine(P(20, 9), P(23, 12))
        p.drawLine(P(20, 15), P(23, 12))
    elif name == "split":
        p.drawRect(QRectF(3, 3, 8, 18)); p.drawRect(QRectF(13, 3, 8, 18))
    elif name == "merge":
        p.drawRect(QRectF(3, 3, 9, 12)); p.drawRect(QRectF(12, 9, 9, 12))
    elif name == "close":
        p.drawLine(P(6, 6), P(18, 18)); p.drawLine(P(18, 6), P(6, 18))
    elif name == "up":
        p.drawLine(P(6, 15), P(12, 9)); p.drawLine(P(12, 9), P(18, 15))
    elif name == "down":
        p.drawLine(P(6, 9), P(12, 15)); p.drawLine(P(12, 15), P(18, 9))
    elif name == "paragraph":
        for y in (6, 10, 14, 18):
            p.drawLine(P(4, y), P(20 if y < 18 else 13, y))
    elif name == "page":
        path = QPainterPath(P(6, 3)); path.lineTo(14, 3); path.lineTo(19, 8); path.lineTo(19, 21)
        path.lineTo(6, 21); path.closeSubpath()
        p.drawPath(path)
        path = QPainterPath(P(14, 3)); path.lineTo(14, 8); path.lineTo(19, 8)
        p.drawPath(path)
        p.drawLine(P(9, 13), P(16, 13)); p.drawLine(P(9, 16.5), P(14, 16.5))
    else:
        p.drawRect(QRectF(4, 4, 16, 16))


def icon(name: str, white: bool = False, on: str | None = None) -> QIcon:
    """Иконка цвета текста (или белая). on — цвет для включённого состояния
    (активный режим на панели инструментов)."""
    key = (name, "#ffffff" if white else QGuiApplication.palette().color(QPalette.WindowText).name(), on)
    if key in _cache:
        return _cache[key]
    ic = QIcon()
    states = [(False, QIcon.Normal, QIcon.Off), (True, QIcon.Disabled, QIcon.Off)]
    if on:
        states.append((False, QIcon.Normal, QIcon.On))
    for disabled, mode, state in states:
        for scale in (1, 2):
            pm = QPixmap(24 * scale, 24 * scale)
            pm.setDevicePixelRatio(scale)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            ink = QColor("#ffffff") if white else (QColor(on) if state == QIcon.On else _ink(disabled))
            _draw(name, p, ink)
            p.end()
            ic.addPixmap(pm, mode, state)
    _cache[key] = ic
    return ic


def retheme(root, accent):
    """Пересоздаём также значки уже открытых вкладок и кнопок панелей."""
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton
    known = {value.cacheKey(): key for key, value in _cache.items()}
    _cache.clear()
    for control in [*root.findChildren(QAction), *root.findChildren(QAbstractButton)]:
        key = known.get(control.icon().cacheKey())
        if key and not (isinstance(control, QAbstractButton) and control.property("primary")):
            name, _, on = key
            control.setIcon(icon(name, on=accent if on else None))
