"""The SpeedPulse icon, drawn in code.

One definition of the application icon serves both consumers:
``packaging/make_icons.py`` renders the shipped icon set from it, and the
GNOME panel-text indicator (``panel_text.py``) sends it over D-Bus as the
tray item's icon.
"""

from __future__ import annotations

from PySide6 import QtCore, QtGui

BG = "#1b2432"
DOWN = "#34d399"  # green arrow, pointing down
UP = "#60a5fa"  # blue arrow, pointing up


def _arrow(
    painter: QtGui.QPainter,
    cx: float,
    *,
    direction: int,
    color: str,
    size: float,
) -> None:
    """Vertical arrow centred on ``cx``; direction +1 = down, -1 = up."""
    top = size * 0.26
    bottom = size * 0.74
    shaft_end = bottom if direction > 0 else top
    shaft_start = top if direction > 0 else bottom
    head = max(2.0, size * 0.14)

    pen = QtGui.QPen(QtGui.QColor(color))
    pen.setWidthF(max(1.0, size * 0.09))
    pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    painter.drawLine(QtCore.QLineF(cx, shaft_start, cx, shaft_end))

    tip = bottom if direction > 0 else top
    tip_ext = tip + direction * size * 0.04
    path = QtGui.QPainterPath()
    path.moveTo(cx - head, tip_ext - direction * head)
    path.lineTo(cx, tip_ext)
    path.lineTo(cx + head, tip_ext - direction * head)
    painter.setPen(QtGui.QPen(pen))
    painter.drawPath(path)


def draw_app_icon(size: int) -> QtGui.QImage:
    """The app icon at ``size`` x ``size`` pixels (no QGuiApplication needed)."""
    image = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    try:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        radius = size * 0.22
        background = QtGui.QPainterPath()
        background.addRoundedRect(QtCore.QRectF(0.0, 0.0, float(size), float(size)), radius, radius)
        painter.fillPath(background, QtGui.QColor(BG))
        _arrow(painter, size * 0.34, direction=+1, color=DOWN, size=size)
        _arrow(painter, size * 0.66, direction=-1, color=UP, size=size)
    finally:
        painter.end()
    return image
