"""Offscreen GUI smoke tests.

These construct real Qt objects with ``QT_QPA_PLATFORM=offscreen`` and only
assert on behaviour that is meaningful headless (no pixel comparisons, no
per-OS tray expectations). Strict behavioural coverage lives in the pure-core
tests; here we verify the UI layer wires up and reacts to snapshots.
"""

import logging
from typing import Any

import pytest

# importorskip only catches ImportError; a PySide6 whose Qt shared libraries
# are missing (headless server, WSL, minimal container) raises OSError from
# dlopen — treat that as "not loadable" too instead of erroring the suite.
try:
    import PySide6.QtWidgets  # noqa: F401
except (ImportError, OSError):
    pytest.skip("PySide6 is not loadable in this environment", allow_module_level=True)

pytestmark = pytest.mark.gui

from PySide6 import QtWidgets  # noqa: E402

from speedpulse.core.rates import RateSample  # noqa: E402
from speedpulse.core.sampler import SamplerSnapshot  # noqa: E402
from speedpulse.ui.tray import SystemTrayBackend, TrayBackend  # noqa: E402


def test_rate_icon_renders_non_null(qapp):
    from speedpulse.ui.icon_renderer import render_placeholder_pixmap, render_rate_pixmap

    pixmap = render_rate_pixmap(12_345_678, 1_234_567, use_bits=True)
    assert not pixmap.isNull()
    assert not render_placeholder_pixmap().isNull()


def test_icons_render_in_both_unit_modes(qapp):
    from speedpulse.ui.icon_renderer import render_rate_pixmap

    for use_bits in (True, False):
        assert not render_rate_pixmap(8_000_000, 800_000, use_bits=use_bits).isNull()


def test_icons_render_in_both_layouts_and_scales(qapp):
    from speedpulse.ui.icon_renderer import render_rate_pixmap

    for layout in ("stacked", "wide"):
        for scale in (0.6, 1.0, 2.0):
            pixmap = render_rate_pixmap(
                8_000_000, 800_000, use_bits=True, layout=layout, text_scale=scale
            )
            assert not pixmap.isNull(), f"layout={layout} scale={scale}"
            # Wide layout must produce a wide pixmap; stacked a square one.
            if layout == "wide":
                assert pixmap.width() >= pixmap.height()
            else:
                assert pixmap.width() == pixmap.height()


class TestTray:
    def test_constructs_with_menu(self, qtbot, tmp_path):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.config import Settings
        from speedpulse.core.sampler import Sampler
        from speedpulse.ui.tray import SpeedPulseTray

        settings = Settings()
        tray = SpeedPulseTray(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            sampler=Sampler(settings.sampler, reader=lambda: {}),
            autostart=get_autostart(),
            backend=SystemTrayBackend(),
        )
        assert tray.contextMenu() is not None
        assert len(tray.contextMenu().actions()) >= 5
        tray.shutdown()

    def test_renders_snapshots(self, qtbot, tmp_path):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.config import Settings
        from speedpulse.core.rates import RateSample
        from speedpulse.core.sampler import Sampler, SamplerSnapshot
        from speedpulse.ui.tray import SpeedPulseTray

        settings = Settings()
        tray = SpeedPulseTray(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            sampler=Sampler(settings.sampler, reader=lambda: {}),
            autostart=get_autostart(),
            backend=SystemTrayBackend(),
        )
        valid = SamplerSnapshot(timestamp=1.0, total=RateSample(12_345_678, 1_234_567, True))
        tray._render_snapshot(valid)
        assert tray._last_key is not None
        assert not tray.icon().isNull()

        measuring = SamplerSnapshot(timestamp=2.0, total=RateSample())
        tray._render_snapshot(measuring)
        assert tray._last_key is None
        tray.shutdown()

    def test_pause_stops_rendering(self, qtbot, tmp_path):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.config import Settings
        from speedpulse.core.rates import RateSample
        from speedpulse.core.sampler import Sampler, SamplerSnapshot
        from speedpulse.ui.tray import SpeedPulseTray

        settings = Settings()
        tray = SpeedPulseTray(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            sampler=Sampler(settings.sampler, reader=lambda: {}),
            autostart=get_autostart(),
            backend=SystemTrayBackend(),
        )
        tray._pause_action.setChecked(True)
        tray._toggle_pause(True)
        tray._render_snapshot(SamplerSnapshot(timestamp=1.0, total=RateSample(1e7, 1e6, True)))
        assert tray._last_key is None  # paused: nothing rendered
        tray.shutdown()

    def test_settings_dialog_roundtrip(self, qtbot, tmp_path):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.config import Settings
        from speedpulse.ui.settings_dialog import SettingsDialog

        settings = Settings()
        dialog = SettingsDialog(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            autostart=get_autostart(),
            interface_provider=lambda: ["eth0", "wlan0", "tun0"],
        )
        dialog._bits_radio.setChecked(True)
        dialog._interval_spin.setValue(2.5)
        saved = {}
        dialog._on_saved = lambda: saved.update(done=True)
        dialog._save_and_close()
        assert saved == {"done": True}
        assert settings.units.use_bits is True
        assert settings.sampler.interval_seconds == 2.5

    def test_settings_dialog_panel_text_option(self, qtbot, tmp_path):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.config import Settings
        from speedpulse.ui.settings_dialog import SettingsDialog

        settings = Settings()
        dialog = SettingsDialog(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            autostart=get_autostart(),
            interface_provider=lambda: [],
            panel_text_available=True,
        )
        # On by default, and then the icon-text options do not apply.
        assert dialog._panel_text_check.isChecked()
        assert dialog._panel_text_check.isHidden() is False
        assert dialog._panel_text_hint.isHidden() is False
        assert not any(c.isEnabled() for c in dialog._icon_text_controls)

        dialog._panel_text_check.setChecked(False)
        assert dialog._panel_text_hint.isHidden()
        assert all(c.isEnabled() for c in dialog._icon_text_controls)
        dialog._save_and_close()
        assert settings.display.panel_text is False

    def test_settings_dialog_without_panel_text_leaves_the_setting_alone(self, qtbot, tmp_path):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.config import Settings
        from speedpulse.ui.settings_dialog import SettingsDialog

        settings = Settings()
        dialog = SettingsDialog(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            autostart=get_autostart(),
            interface_provider=lambda: [],
        )
        # Desktops that cannot draw tray text never offer the option.
        assert dialog._panel_text_check.isHidden()
        assert all(c.isEnabled() for c in dialog._icon_text_controls)
        dialog._save_and_close()
        assert settings.display.panel_text is True

    def test_floating_widget_toggle_and_update(self, qtbot, tmp_path):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.config import Settings
        from speedpulse.core.rates import RateSample
        from speedpulse.core.sampler import Sampler, SamplerSnapshot
        from speedpulse.ui.tray import SpeedPulseTray

        settings = Settings()
        tray = SpeedPulseTray(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            sampler=Sampler(settings.sampler, reader=lambda: {}),
            autostart=get_autostart(),
            backend=SystemTrayBackend(),
        )
        tray._widget_action.setChecked(True)
        tray._toggle_widget(True)
        assert tray._widget is not None and tray._widget.isVisible()

        tray._render_snapshot(
            SamplerSnapshot(timestamp=1.0, total=RateSample(12_345_678, 1_234_567, True))
        )
        label_text = tray._widget._label.text()
        # Default settings are bytes mode.
        assert "MB/s" in label_text and "KB/s" in label_text
        assert settings.widget.enabled is True

        tray._toggle_widget(False)
        assert tray._widget.isVisible() is False
        assert settings.widget.enabled is False
        tray.shutdown()


class TestNoTrayHint:
    """Without a tray the app runs invisibly; the log must say why."""

    def test_warns_when_the_desktop_has_no_tray(self, monkeypatch, caplog):
        monkeypatch.setattr(
            QtWidgets.QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False)
        )
        with caplog.at_level(logging.WARNING, logger="speedpulse.ui.tray"):
            SystemTrayBackend()
        assert "No system tray is available" in caplog.text
        assert "AppIndicator" in caplog.text

    def test_no_warning_where_a_tray_exists(self, monkeypatch, caplog):
        monkeypatch.setattr(
            QtWidgets.QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True)
        )
        with caplog.at_level(logging.WARNING, logger="speedpulse.ui.tray"):
            SystemTrayBackend()
        assert "No system tray" not in caplog.text


class RecordingBackend(TrayBackend):
    """Stand-in for a tray surface: records what the app asks it to show."""

    def __init__(self, *, draws_text: bool) -> None:
        super().__init__()
        self._draws_text = draws_text
        self.calls: list[tuple[str, Any]] = []

    def supports_text(self) -> bool:
        return self._draws_text

    def set_menu(self, menu):
        self.calls.append(("menu", menu))

    def set_icon(self, pixmap):
        self.calls.append(("icon", pixmap))

    def set_logo(self):
        self.calls.append(("logo", None))

    def set_text(self, text):
        self.calls.append(("text", text))

    def set_tooltip(self, text):
        self.calls.append(("tooltip", text))

    def set_visible(self, visible):
        self.calls.append(("visible", visible))

    def show_message(self, title, body, msecs):
        self.calls.append(("message", title))

    def shutdown(self):
        self.calls.append(("shutdown", None))

    def shown(self, kind):
        return [value for name, value in self.calls if name == kind]


VALID = SamplerSnapshot(timestamp=1.0, total=RateSample(12_345_678, 1_234_567, True))


class TestPanelTextMode:
    """Where the panel can draw tray text, the rates go out as that text."""

    def _tray(self, tmp_path, backend, settings):
        from speedpulse.core.autostart import get_autostart
        from speedpulse.core.sampler import Sampler
        from speedpulse.ui.tray import SpeedPulseTray

        return SpeedPulseTray(
            settings=settings,
            settings_path=tmp_path / "config.toml",
            sampler=Sampler(settings.sampler, reader=lambda: {}),
            autostart=get_autostart(),
            backend=backend,
        )

    def test_rates_go_out_as_panel_text(self, qtbot, tmp_path):
        from speedpulse.core.config import Settings

        settings = Settings()
        settings.units.use_bits = True
        backend = RecordingBackend(draws_text=True)
        tray = self._tray(tmp_path, backend, settings)

        # No text until the first sample; then one label, logo as the icon.
        assert backend.shown("text") == [""]
        tray._render_snapshot(VALID)
        assert backend.shown("text") == ["", "↓12.3M ↑ 1.2M"]
        assert backend.shown("logo") == [None, None]
        assert backend.shown("icon") == []
        assert not tray.icon().isNull()
        tray.shutdown()

    def test_unchanged_rates_are_not_resent(self, qtbot, tmp_path):
        from speedpulse.core.config import Settings

        settings = Settings()
        backend = RecordingBackend(draws_text=True)
        tray = self._tray(tmp_path, backend, settings)
        tray._render_snapshot(VALID)
        tray._render_snapshot(VALID)
        assert len(backend.shown("text")) == 2
        tray.shutdown()

    def test_measuring_again_clears_the_text(self, qtbot, tmp_path):
        from speedpulse.core.config import Settings

        backend = RecordingBackend(draws_text=True)
        tray = self._tray(tmp_path, backend, Settings())
        tray._render_snapshot(VALID)
        tray._render_snapshot(SamplerSnapshot(timestamp=2.0, total=RateSample()))
        assert backend.shown("text")[-1] == ""
        assert len(backend.shown("logo")) == 3  # placeholder, rates, placeholder
        tray.shutdown()

    def test_panel_text_switched_off_shows_the_icon(self, qtbot, tmp_path):
        from speedpulse.core.config import Settings

        settings = Settings()
        settings.display.panel_text = False
        backend = RecordingBackend(draws_text=True)
        tray = self._tray(tmp_path, backend, settings)
        tray._render_snapshot(VALID)

        assert backend.shown("text") == ["", ""]
        assert backend.shown("logo") == []
        placeholder, rates = backend.shown("icon")
        assert not placeholder.isNull() and not rates.isNull()
        assert not tray.icon().isNull()
        tray.shutdown()

    def test_click_on_the_tray_opens_settings(self, qtbot, tmp_path):
        from PySide6 import QtWidgets

        from speedpulse.core.config import Settings

        backend = RecordingBackend(draws_text=True)
        tray = self._tray(tmp_path, backend, Settings())
        # Whatever the surface, an activation arrives through the backend.
        backend.activated.emit(QtWidgets.QSystemTrayIcon.ActivationReason.Trigger)
        qtbot.waitUntil(lambda: tray._dialog is not None and tray._dialog.isVisible(), timeout=2000)
        dialog = tray._dialog
        assert dialog is not None
        # ...and the dialog knows the desktop can draw panel text.
        assert dialog._panel_text_check.isHidden() is False
        dialog.close()
        tray.shutdown()

    def test_hosts_without_panel_text_show_the_icon(self, qtbot, tmp_path):
        from speedpulse.core.config import Settings

        backend = RecordingBackend(draws_text=False)
        tray = self._tray(tmp_path, backend, Settings())  # panel_text defaults on
        tray._render_snapshot(VALID)

        # ... but it takes a host that can draw the text.
        assert backend.shown("text") == ["", ""]
        assert backend.shown("logo") == []
        assert len(backend.shown("icon")) == 2
        tray.shutdown()
