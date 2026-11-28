from speedpulse.core.units import (
    compact_rate,
    format_bytes,
    format_rate,
    panel_label,
    panel_rate,
    scale_rate,
)


class TestScaleRate:
    def test_bits_decimal_thresholds(self):
        assert scale_rate(0, use_bits=True) == (0.0, "bps")
        assert scale_rate(999, use_bits=True) == (999.0, "bps")
        assert scale_rate(1000, use_bits=True) == (1.0, "Kbps")
        assert scale_rate(999_940, use_bits=True) == (999.94, "Kbps")
        assert scale_rate(1_000_000, use_bits=True) == (1.0, "Mbps")
        assert scale_rate(12_345_678, use_bits=True) == (12.345678, "Mbps")
        assert scale_rate(1.5e9, use_bits=True) == (1.5, "Gbps")

    def test_boundary_display_precision_promotes(self):
        # 999.999 Kbps would render as "1000.0 Kbps" (an impossible value);
        # it must promote to the next unit instead.
        assert scale_rate(999_999, use_bits=True) == (1.0, "Mbps")
        assert format_rate(999_999_999, use_bits=True) == "1.0 Gbps"

    def test_bits_negative_clamps_to_zero(self):
        assert scale_rate(-5, use_bits=True) == (0.0, "bps")

    def test_bytes_decimal_default(self):
        # 12,345,678 bps = 1,543,209.75 B/s -> 1.54320975 MB/s
        assert scale_rate(12_345_678, use_bits=False)[0] == 1.54320975
        assert scale_rate(12_345_678, use_bits=False)[1] == "MB/s"

    def test_bytes_binary_mode(self):
        assert scale_rate(8000, use_bits=False, binary_units=True) == (
            1000.0,
            "B/s",
        )
        assert scale_rate(8192, use_bits=False, binary_units=True) == (
            1.0,
            "KB/s",
        )


class TestFormatRate:
    def test_bits(self):
        assert format_rate(12_345_678, use_bits=True) == "12.3 Mbps"
        assert format_rate(0, use_bits=True) == "0.0 bps"

    def test_bytes(self):
        assert format_rate(8000, use_bits=False) == "1.0 KB/s"

    def test_very_large_is_not_infinite(self):
        formatted = format_rate(1e15, use_bits=True)
        assert formatted == "1000.0 Tbps"


class TestCompactRate:
    def test_small_shows_decimal(self):
        assert compact_rate(5000, use_bits=True) == "5.0"
        assert compact_rate(1_000_000, use_bits=True) == "1.0"

    def test_medium_drops_decimal(self):
        assert compact_rate(50_000_000, use_bits=True) == "50"

    def test_negative_clamps(self):
        assert compact_rate(-1, use_bits=True) == "0.0"


class TestPanelRate:
    def test_one_decimal_below_100_then_integers(self):
        assert panel_rate(0, use_bits=True) == "0.0b"
        assert panel_rate(9_940, use_bits=True) == "9.9K"
        assert panel_rate(1_000_000, use_bits=True) == "1.0M"
        assert panel_rate(50_000_000, use_bits=True) == "50.0M"
        assert panel_rate(123_456_789, use_bits=True) == "123M"
        assert panel_rate(999_449_000, use_bits=True) == "999M"

    def test_never_longer_than_five_characters(self):
        # The panel label pads both rates to that width.
        rates = (0, 1, 999, 5_000, 99_940, 99_950, 999_449_000, 12_345_678, 1.5e9)
        for rate in rates:
            for use_bits in (True, False):
                for binary in (True, False):
                    text = panel_rate(rate, use_bits=use_bits, binary_units=binary)
                    assert 3 <= len(text) <= 5, (rate, use_bits, binary, text)

    def test_rounding_up_never_widens(self):
        # 99.95 Kbps would read "100.0K"; 999.6 Mbps would read "1000M".
        assert panel_rate(99_950, use_bits=True) == "100K"
        assert panel_rate(999_500_000, use_bits=True) == "1.0G"
        assert panel_rate(999_999_000, use_bits=True) == "1.0G"

    def test_binary_units_skip_the_1000_gap(self):
        assert scale_rate(8000, use_bits=False, binary_units=True) == (1000.0, "B/s")
        assert panel_rate(8000, use_bits=False, binary_units=True) == "1.0K"

    def test_unit_letter_separates_bits_from_bytes(self):
        assert panel_rate(400, use_bits=False) == "50.0B"
        assert panel_rate(400, use_bits=True) == "400b"
        assert panel_rate(4000, use_bits=True) == "4.0K"

    def test_negative_clamps(self):
        assert panel_rate(-1, use_bits=True) == "0.0b"


class TestPanelLabel:
    def test_both_rates_on_one_line(self):
        assert panel_label(12_345_678, 1_234_567, use_bits=True) == "↓12.3M ↑ 1.2M"

    def test_width_is_steady(self):
        idle = panel_label(0, 0, use_bits=True)
        busy = panel_label(999_449_000, 123_456_789, use_bits=True)
        assert idle == "↓ 0.0b ↑ 0.0b"
        assert busy == "↓ 999M ↑ 123M"
        assert len(idle) == len(busy)


class TestFormatBytes:
    def test_basic(self):
        assert format_bytes(0) == "0.0 B"
        assert format_bytes(1024) == "1.0 KB"
        assert format_bytes(1_500_000_000) == "1.5 GB"

    def test_negative_clamps(self):
        assert format_bytes(-10) == "0.0 B"
