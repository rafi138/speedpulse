"""What the rendered tray icons must guarantee, short of pixel comparisons."""

import pytest

try:
    import PySide6.QtWidgets  # noqa: F401
except (ImportError, OSError):
    pytest.skip("PySide6 is not loadable in this environment", allow_module_level=True)

from speedpulse.ui.icon_renderer import (
    _MIN_PIXEL_SIZE,
    _largest_fitting,
    _render_text,
    render_placeholder_pixmap,
    render_rate_pixmap,
)

pytestmark = pytest.mark.gui


def _edge_alpha(pixmap) -> int:
    """The strongest opacity found on the pixmap's outer rows and columns."""
    image = pixmap.toImage()
    width, height = image.width(), image.height()
    alpha = max(image.pixelColor(x, 0).alpha() for x in range(width))
    alpha = max(alpha, max(image.pixelColor(x, height - 1).alpha() for x in range(width)))
    alpha = max(alpha, max(image.pixelColor(0, y).alpha() for y in range(height)))
    return max(alpha, max(image.pixelColor(width - 1, y).alpha() for y in range(height)))


def _solid_pixels(image):
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.alpha() >= 250:
                yield x, y, color


@pytest.mark.parametrize("layout", ["stacked", "wide"])
@pytest.mark.parametrize("scale", [0.6, 1.0, 2.0])
@pytest.mark.parametrize("rates", [(12_345_678, 1_234_567), (0, 0), (999_949_000, 999_949_000)])
def test_text_never_runs_off_the_icon(qapp, layout, scale, rates):
    # 22 px at 2x is where a 2x text scale used to overflow: the fit loop
    # stepped down one pixel at a time and gave up before finding a fit.
    pixmap = render_rate_pixmap(
        *rates,
        use_bits=True,
        layout=layout,
        text_scale=scale,
        size=22,
        device_pixel_ratio=2.0,
    )
    assert (pixmap.width(), pixmap.height()) == (44, 44) or layout == "wide"
    # Glyph fills (alpha 255) stay inside; only the outline may fade in there.
    assert _edge_alpha(pixmap) < 200


def test_wide_text_hitting_the_safety_cap_keeps_its_edge_padding(qapp):
    # Fonts differ between platforms; on wide ones (Windows) even the longest
    # real label "↓999 ↑999" reaches the 6:1 cap. The cap must not squeeze out
    # the side padding, or the glyphs sit on the pixmap's edge.
    pixmap = _render_text(["↓999999999 ↑999999999"], "auto", 22, 2.0, layout="wide")
    assert pixmap.height() == 44 and pixmap.width() <= 264  # held at the 6:1 cap
    assert _edge_alpha(pixmap) < 200


def test_largest_fitting_searches_the_whole_range():
    assert _largest_fitting(100, lambda px: px <= 37) == 37
    assert _largest_fitting(100, lambda px: False) == _MIN_PIXEL_SIZE
    assert _largest_fitting(3, lambda px: True) == _MIN_PIXEL_SIZE


@pytest.mark.parametrize("theme", ["auto", "light"])
def test_stacked_lines_are_green_over_blue(qapp, theme):
    # No room for arrows in a square this small: colour and order say which
    # rate is which, matching the green-down / blue-up arrows of the app icon.
    pixmap = render_rate_pixmap(
        12_345_678, 1_234_567, use_bits=True, theme=theme, size=44, device_pixel_ratio=1.0
    )
    image = pixmap.toImage()
    green = blue = 0
    for _x, y, color in _solid_pixels(image):
        red, g, b = color.red(), color.green(), color.blue()
        if g > red + 40 and g > b + 10:
            green += 1
            assert y < image.height() // 2, "download (green) belongs on top"
        elif b > red + 40:
            blue += 1
            assert y >= image.height() // 2, "upload (blue) belongs underneath"
    assert green > 50 and blue > 50


def test_stacked_fills_more_of_the_square_than_line_boxes_would(qapp):
    # Two lines of digits at 44 px: line boxes are ~1.2em each, so fitting
    # those instead of the glyphs could not reach this share of the height.
    pixmap = render_rate_pixmap(12_345_678, 1_234_567, use_bits=True, size=44)
    image = pixmap.toImage()
    rows = [
        y
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha()
    ]
    covered = len(rows)
    assert covered >= 0.75 * image.height()


def test_wide_layout_keeps_arrows_and_is_not_square(qapp):
    pixmap = render_rate_pixmap(
        12_345_678, 1_234_567, use_bits=True, layout="wide", size=22, device_pixel_ratio=1.0
    )
    assert pixmap.width() > pixmap.height() == 22
    image = pixmap.toImage()
    # Arrows and digits alike are plain text colour (white on a dark panel).
    assert any(
        c.red() > 230 and c.blue() > 230 and c.green() > 230 for _, _, c in _solid_pixels(image)
    )


def test_placeholder_is_a_small_neutral_glyph(qapp):
    pixmap = render_placeholder_pixmap(size=22, device_pixel_ratio=1.0)
    assert (pixmap.width(), pixmap.height()) == (22, 22)
    assert _edge_alpha(pixmap) < 200
