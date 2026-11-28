"""Rate and volume formatting.

One internal convention: rates are always *bits per second*; volumes are
always *bytes*. Conversion happens only at display time, exactly once.
"""

from __future__ import annotations

_BITS_UNITS = ("bps", "Kbps", "Mbps", "Gbps", "Tbps")
_BYTES_UNITS = ("B/s", "KB/s", "MB/s", "GB/s", "TB/s")
_DECIMAL = 1000.0
_BINARY = 1024.0


def _scale(value: float, base: float, units: tuple[str, ...]) -> tuple[float, str]:
    scaled = float(value)
    index = 0
    while index < len(units) - 1:
        if scaled >= base:
            scaled /= base
            index += 1
        elif round(scaled, 1) >= base:
            # 999.97 with 1-decimal display would read "1000.0 Kbps" —
            # promote to the next unit instead of showing an impossible
            # value ("1.0 Mbps").
            scaled = round(scaled, 1) / base
            index += 1
        else:
            break
    return scaled, units[index]


def scale_rate(
    bits_per_second: float, *, use_bits: bool, binary_units: bool = False
) -> tuple[float, str]:
    """Split a rate into ``(display_value, unit_suffix)``.

    Bits-per-second rates always use decimal SI scaling (1 Kbps = 1000 bps),
    the network-industry convention. Byte rates use decimal scaling by
    default; ``binary_units`` switches them to 1 KB/s = 1024 B/s.
    """
    if bits_per_second < 0:
        bits_per_second = 0.0
    if use_bits:
        return _scale(bits_per_second, _DECIMAL, _BITS_UNITS)
    base = _BINARY if binary_units else _DECIMAL
    bytes_per_second = bits_per_second / 8.0
    return _scale(bytes_per_second, base, _BYTES_UNITS)


def format_rate(bits_per_second: float, *, use_bits: bool, binary_units: bool = False) -> str:
    """Human-readable rate, e.g. ``"12.3 Mbps"`` or ``"1.4 MB/s"``."""
    value, unit = scale_rate(bits_per_second, use_bits=use_bits, binary_units=binary_units)
    return f"{value:.1f} {unit}"


def compact_rate(bits_per_second: float, *, use_bits: bool, binary_units: bool = False) -> str:
    """Very short rate for tiny tray icons, e.g. ``"12.3"`` or ``"456"``.

    At most three characters; the unit suffix is dropped entirely — the
    tooltip carries the unit meaning. ``panel_rate`` is the counterpart for
    readouts with room for a unit letter.
    """
    value, _ = scale_rate(bits_per_second, use_bits=use_bits, binary_units=binary_units)
    if value < 10:
        return f"{value:.1f}"
    if value < 100:
        return f"{value:.0f}"
    return f"{value:.0f}"


DOWN_ARROW = "↓"
UP_ARROW = "↑"


def panel_rate(bits_per_second: float, *, use_bits: bool, binary_units: bool = False) -> str:
    """Rate with a unit-magnitude letter for text readouts: ``"12.3M"``.

    One decimal below 100 and whole numbers from there up keeps it between
    three and five characters, which lets ``panel_label`` line the two rates
    up in fixed columns. The letter is the magnitude only (``b``/``B``,
    ``K``, ``M``, ``G``, ``T``): unlike an icon, a text readout has no tooltip
    to fall back on, and ``"9.9"`` alone does not say whether that is Kbps or
    Mbps.
    """
    value, unit = scale_rate(bits_per_second, use_bits=use_bits, binary_units=binary_units)
    if value >= 999.5:
        # About to render as "1000" - and 1024-based units leave a whole
        # 1000..1023 gap before the next unit. The next unit reads better.
        units = _BITS_UNITS if use_bits else _BYTES_UNITS
        nxt = units.index(unit) + 1
        if nxt < len(units):
            value, unit = value / 1000.0, units[nxt]
    # 99.95..100 would render as "100.0": show "100" instead.
    number = f"{value:.1f}" if value < 99.95 else f"{value:.0f}"
    return f"{number}{unit[0]}"


#: Width of one rate in ``panel_label``, i.e. that of its longest form.
_PANEL_FIELD = 5


def panel_label(
    down_bps: float, up_bps: float, *, use_bits: bool, binary_units: bool = False
) -> str:
    """Single-line rates for panels that draw tray text, e.g. ``"↓12.3M ↑ 1.2M"``.

    Each rate is padded to the same width, so the label keeps its width as
    rates fluctuate and the panel items around it do not shift.
    """
    down = panel_rate(down_bps, use_bits=use_bits, binary_units=binary_units)
    up = panel_rate(up_bps, use_bits=use_bits, binary_units=binary_units)
    return f"{DOWN_ARROW}{down.rjust(_PANEL_FIELD)} {UP_ARROW}{up.rjust(_PANEL_FIELD)}"


def format_bytes(num_bytes: float) -> str:
    """Human-readable data volume, e.g. ``"1.4 GB"`` (decimal SI)."""
    if num_bytes < 0:
        num_bytes = 0.0
    value, unit = _scale(num_bytes, _DECIMAL, ("B", "KB", "MB", "GB", "TB"))
    return f"{value:.1f} {unit}"
