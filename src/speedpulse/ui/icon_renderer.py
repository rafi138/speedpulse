"""Renders live rates into tray icon pixmaps.

Tray icons are tiny (16 px Windows/macOS, 22 px on many Linux panels), so
the label is compact with the unit suffix dropped (the tooltip carries the
full formatted rate). Text is stroked with a contrasting outline so it
stays legible on light and dark panels alike.

Two layouts (user-selectable in settings):

* ``stacked`` — two lines in a square icon: the download rate over the
  upload rate, with no arrow characters. Download is green and upload blue,
  matching the two arrows of the app icon, and the lines are fitted to their
  drawn glyph outlines so the digits can use nearly the whole square. This
  is the only layout that works on every panel.
* ``wide`` — one side-by-side line ``↓12.3 ↑4.5``. The pixmap width is
  derived from the measured text (intrinsic sizing, capped at 6:1), so the
  glyphs can own the full slot height. Panels that preserve icon aspect
  ratio show it as-is; panels that force it square scale it down, in which
  case ``stacked`` is the better choice.

``text_scale`` (0.6-2.0) multiplies the base font size; fitting then
shrinks only when the text would overflow the pixmap. The physical
ceiling is the panel's tray-slot height - text cannot get larger than the
slot the desktop environment allots (that is what the floating widget is
for).

GNOME Shell is the extreme case: its panel gives every tray icon a fixed
16x16 px square and scales anything else down to fit, so no layout can hold
text as large as the panel's own. On GNOME the rates are therefore shown as
panel text next to the icon instead (see ``panel_text.py``); what is
rendered here is the icon for every other desktop, and the icon-only
fallback.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence

from PySide6 import QtCore, QtGui

from ..core.units import compact_rate

if sys.platform in ("win32", "darwin"):
    BASE_LOGICAL_SIZE = 16
else:  # Linux panels commonly prefer 22 px StatusNotifier icons
    BASE_LOGICAL_SIZE = 22

LAYOUTS = ("stacked", "wide")

_TRAY_ARROWS = ("↓", "↑")
_BASE_FONT_RATIO = 0.65  # per line, stacked (two lines share the height)
_WIDE_FONT_RATIO = 0.72  # wide: single line owns the full slot height
_MAX_WIDE_ASPECT = 6.0  # safety cap for absurdly long text (defensive)
_MIN_PIXEL_SIZE = 5


def _colors(theme: str) -> tuple[QtGui.QColor, QtGui.QColor]:
    if theme == "light":  # light panel → dark text with light outline
        return QtGui.QColor("#1a1a1a"), QtGui.QColor(255, 255, 255, 230)
    # "auto" and "dark": white text with dark outline works everywhere.
    return QtGui.QColor("#ffffff"), QtGui.QColor(0, 0, 0, 210)


def _line_colors(theme: str) -> tuple[QtGui.QColor, QtGui.QColor]:
    """Download and upload colours for stacked lines, in that order.

    The bright shades of the app icon suit dark panels; on light ones they
    wash out, so the same hues are used two steps darker.
    """
    if theme == "light":
        return QtGui.QColor("#047857"), QtGui.QColor("#1d4ed8")
    return QtGui.QColor("#34d399"), QtGui.QColor("#60a5fa")


def compact_pair(
    down_bps: float, up_bps: float, *, use_bits: bool, binary_units: bool
) -> tuple[str, str]:
    return (
        compact_rate(down_bps, use_bits=use_bits, binary_units=binary_units),
        compact_rate(up_bps, use_bits=use_bits, binary_units=binary_units),
    )


def render_rate_pixmap(
    down_bps: float,
    up_bps: float,
    *,
    use_bits: bool,
    binary_units: bool = False,
    theme: str = "auto",
    layout: str = "stacked",
    text_scale: float = 1.0,
    size: int = BASE_LOGICAL_SIZE,
    device_pixel_ratio: float = 1.0,
) -> QtGui.QPixmap:
    """The rates as a tray icon pixmap; call on the GUI thread."""
    down, up = compact_pair(down_bps, up_bps, use_bits=use_bits, binary_units=binary_units)
    if layout == "wide":
        lines = [f"{_TRAY_ARROWS[0]}{down} {_TRAY_ARROWS[1]}{up}"]
        line_colors = None
    else:
        # Numbers only: in a square this small, arrows would cost a good part
        # of the digit height. Order (download on top) and colour - the same
        # green and blue as the app icon's arrows - tell the two apart.
        lines = [down, up]
        line_colors = _line_colors(theme)
    return _render_text(lines, theme, size, device_pixel_ratio, layout, text_scale, line_colors)


def render_placeholder_pixmap(
    theme: str = "auto", size: int = BASE_LOGICAL_SIZE, device_pixel_ratio: float = 1.0
) -> QtGui.QPixmap:
    """Neutral icon shown before the first valid measurement."""
    return _render_text(["~"], theme, size, device_pixel_ratio)


def _render_text(
    lines: Sequence[str],
    theme: str,
    size: int,
    device_pixel_ratio: float,
    layout: str = "stacked",
    text_scale: float = 1.0,
    line_colors: Sequence[QtGui.QColor] | None = None,
) -> QtGui.QPixmap:
    ratio = max(1.0, float(device_pixel_ratio))
    physical_h = max(8, round(size * ratio))
    scale = max(0.5, float(text_scale))
    font_ratio = _WIDE_FONT_RATIO if layout == "wide" else _BASE_FONT_RATIO
    margin = physical_h * 0.04

    font = QtGui.QFont()
    font.setBold(True)
    # ``text_scale`` picks the starting size; _largest_fitting only ever comes
    # down from there, so the text can never overflow its pixmap.
    start = max(_MIN_PIXEL_SIZE, round(physical_h * font_ratio * scale))

    if layout == "wide":
        # One line in a pixmap as wide as its text. Measured by glyph
        # outlines, like the square layout below: line boxes vary between
        # fonts and platforms, and their built-in leading caps the text
        # well below the slot height. The padding is kept inside the safety
        # cap too, so glyphs never end up sitting on the pixmap's edge.
        line = lines[0]
        side = physical_h * 0.05
        max_w = round(physical_h * _MAX_WIDE_ASPECT)

        def wide_rect(pixel_size: int) -> QtCore.QRectF:
            font.setPixelSize(pixel_size)
            return _glyph_bounds(line, font)

        def wide_fits(pixel_size: int) -> bool:
            rect = wide_rect(pixel_size)
            return rect.height() <= physical_h - 2 * margin and rect.width() <= max_w - 2 * side

        rect = wide_rect(_largest_fitting(start, wide_fits))
        physical_w = max(8, min(max_w, round(rect.width() + 2 * side)))

        baseline = (physical_h - rect.height()) / 2 - rect.y()
        path = QtGui.QPainterPath()
        path.addText((physical_w - rect.width()) / 2 - rect.x(), baseline, font, line)
        paths = [path]
    else:
        # Square icon: fit both axes. Measure the drawn glyph outlines rather
        # than the font's line boxes - the empty space above and below a line
        # box is a real loss when two lines share a slot this small.
        physical_w = physical_h
        margin_w = physical_w * 0.04
        line_gap = physical_h * 0.04

        def bounds_at(pixel_size: int) -> list[QtCore.QRectF]:
            font.setPixelSize(pixel_size)
            return [_glyph_bounds(line, font) for line in lines]

        def stacked_fits(pixel_size: int) -> bool:
            bounds = bounds_at(pixel_size)
            ink_height = sum(rect.height() for rect in bounds)
            ink_height += line_gap * (len(lines) - 1)
            return ink_height <= physical_h - 2 * margin and all(
                rect.width() <= physical_w - 2 * margin_w for rect in bounds
            )

        bounds = bounds_at(_largest_fitting(start, stacked_fits))
        ink_height = sum(rect.height() for rect in bounds) + line_gap * (len(lines) - 1)
        top = (physical_h - ink_height) / 2
        paths = []
        for line, rect in zip(lines, bounds, strict=True):
            x = (physical_w - rect.width()) / 2 - rect.x()
            baseline = top - rect.y()
            path = QtGui.QPainterPath()
            path.addText(x, baseline, font, line)
            paths.append(path)
            top += rect.height() + line_gap

    pixmap = QtGui.QPixmap(max(8, physical_w), max(8, physical_h))
    pixmap.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(pixmap)
    try:
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        text_color, outline_color = _colors(theme)
        stroke = QtGui.QPen(outline_color)
        stroke.setWidthF(max(1.0, physical_h * 0.055))
        stroke.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        for index, path in enumerate(paths):
            painter.strokePath(path, stroke)
            fill = line_colors[index] if line_colors is not None else text_color
            painter.fillPath(path, fill)
    finally:
        painter.end()

    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def _largest_fitting(start: int, fits: Callable[[int], bool]) -> int:
    """Largest pixel size no above ``start`` for which ``fits`` holds.

    A binary search rather than stepping down one pixel at a time: with a
    2x text scale on a HiDPI screen the start size can be dozens of pixels
    above the first one that fits.
    """
    low, high, best = _MIN_PIXEL_SIZE, max(_MIN_PIXEL_SIZE, start), _MIN_PIXEL_SIZE
    while low <= high:
        mid = (low + high) // 2
        if fits(mid):
            best = mid
            low = mid + 1
        else:
            high = mid - 1
    return best


def _glyph_bounds(text: str, font: QtGui.QFont) -> QtCore.QRectF:
    path = QtGui.QPainterPath()
    path.addText(0, 0, font, text)
    return path.boundingRect()
