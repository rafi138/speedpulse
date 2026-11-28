"""The system-tray application object: icon, menu, poll timer.

Two implementations draw the tray surface (see :class:`TrayBackend`): Qt's
own ``QSystemTrayIcon`` everywhere, and on GNOME Shell the panel-text
indicator from ``panel_text.py``, where the panel's 16x16 px icon slot is
too small for legible text and the rates are drawn as panel text instead.
This class owns everything above that surface - sampling, the menu,
settings, the floating widget - and talks to the backend only.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_NAME, __version__
from ..core.autostart import AutostartBase, AutostartError
from ..core.config import Settings
from ..core.rates import RateSample
from ..core.sampler import Sampler, SamplerSnapshot
from ..core.units import DOWN_ARROW, UP_ARROW, format_rate, panel_label
from .app_icon import draw_app_icon
from .floating_widget import FloatingWidget
from .icon_renderer import (
    BASE_LOGICAL_SIZE,
    compact_pair,
    render_placeholder_pixmap,
    render_rate_pixmap,
)
from .notifications import show_notification
from .settings_dialog import SettingsDialog

log = logging.getLogger(__name__)

MIN_TIMER_MS = 250
#: Environment variable forcing Qt's own tray icon (``SPEEDPULSE_TRAY=qt``).
TRAY_ENV = "SPEEDPULSE_TRAY"


class TrayBackend(QtCore.QObject):
    """The tray surface SpeedPulseTray talks to, whatever draws it."""

    activated = QtCore.Signal(QtWidgets.QSystemTrayIcon.ActivationReason)

    # -- what the host can do -------------------------------------------- caps
    def supports_text(self) -> bool:
        """True if the host draws a text label next to the icon."""
        return False

    def supports_messages(self) -> bool:
        return False

    def icon_size(self) -> int:
        """Logical size of the icon slot the icon is rendered for."""
        return BASE_LOGICAL_SIZE

    def icon_pixel_ratio(self) -> float:
        return _device_pixel_ratio()

    # -- state pushed from the app (GUI thread) ------------------------- state
    def set_menu(self, menu: QtWidgets.QMenu) -> None:
        raise NotImplementedError

    def set_icon(self, pixmap: QtGui.QPixmap) -> None:
        """Show a rates icon rendered for ``icon_size`` at ``icon_pixel_ratio``."""
        raise NotImplementedError

    def set_logo(self) -> None:
        """Show the application icon."""
        raise NotImplementedError

    def set_text(self, text: str) -> None:
        """Text next to the icon; ignored where the host draws none."""

    def set_tooltip(self, text: str) -> None:
        raise NotImplementedError

    def set_visible(self, visible: bool) -> None:
        raise NotImplementedError

    def show_message(self, title: str, body: str, msecs: int) -> None:
        raise NotImplementedError

    def shutdown(self) -> None:
        raise NotImplementedError


def _device_pixel_ratio() -> float:
    screen = QtGui.QGuiApplication.primaryScreen()
    return screen.devicePixelRatio() if screen else 1.0


def _logo_icon() -> QtGui.QIcon:
    # Through a pixmap: PySide6 rejects QIcon(QImage) outright.
    return QtGui.QIcon(QtGui.QPixmap.fromImage(draw_app_icon(64)))


class SystemTrayBackend(TrayBackend):
    """Qt's own tray icon: Windows, macOS, KDE, Xfce, and the fallback."""

    def __init__(self) -> None:
        super().__init__()
        self._tray = QtWidgets.QSystemTrayIcon()
        self._tray.activated.connect(self.activated)
        if not self._tray.isSystemTrayAvailable():
            # Otherwise the app runs invisibly, with nothing to click on.
            log.warning(
                "No system tray is available on this desktop. On GNOME, enable the "
                "'AppIndicator and KStatusNotifierItem Support' extension (it is "
                "pre-installed on Ubuntu), then start %s again.",
                APP_NAME,
            )

    def supports_messages(self) -> bool:
        return self._tray.supportsMessages()

    def set_menu(self, menu: QtWidgets.QMenu) -> None:
        self._tray.setContextMenu(menu)

    def set_icon(self, pixmap: QtGui.QPixmap) -> None:
        self._tray.setIcon(QtGui.QIcon(pixmap))

    def set_logo(self) -> None:
        self._tray.setIcon(_logo_icon())

    def set_tooltip(self, text: str) -> None:
        self._tray.setToolTip(text)

    def set_visible(self, visible: bool) -> None:
        self._tray.setVisible(visible)

    def show_message(self, title: str, body: str, msecs: int) -> None:
        self._tray.showMessage(
            title, body, QtWidgets.QSystemTrayIcon.MessageIcon.Information, msecs
        )

    def shutdown(self) -> None:
        self._tray.hide()


def create_backend() -> TrayBackend:
    """Pick the tray implementation for this desktop.

    ``SPEEDPULSE_TRAY=qt`` forces Qt's icon everywhere - the escape hatch
    should the GNOME panel-text indicator ever misbehave.
    """
    if os.environ.get(TRAY_ENV, "").strip().lower() == "qt":
        return SystemTrayBackend()
    if sys.platform.startswith("linux"):
        from .panel_text import PanelTextBackend

        panel_text = PanelTextBackend.start(title=APP_NAME)
        if panel_text is not None:
            return panel_text
    return SystemTrayBackend()


class SpeedPulseTray(QtCore.QObject):
    def __init__(
        self,
        *,
        settings: Settings,
        settings_path: Path,
        sampler: Sampler,
        autostart: AutostartBase,
        parent: QtCore.QObject | None = None,
        backend: TrayBackend | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings
        self._settings_path = settings_path
        self._sampler = sampler
        self._autostart = autostart
        self._paused = False
        self._last_key: tuple[str, str] | None = None
        self._dialog: SettingsDialog | None = None
        self._widget: FloatingWidget | None = None
        self._icon = QtGui.QIcon()
        # Tests pass a backend: the default would otherwise look for a tray
        # host on the real session bus.
        self._backend = backend if backend is not None else create_backend()

        self._menu = self._build_menu()
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._backend.activated.connect(self._on_activated)

        self._apply_settings()
        # Never show the tray without an icon: some platforms log or render
        # nothing until the first valid sample arrives.
        self._show_placeholder(self._settings.display.theme)
        self._backend.set_visible(True)
        self._timer.start()

    # ---------------------------------------------------------------- menu
    def _build_menu(self) -> QtWidgets.QMenu:
        # Parent every action to the menu: parentless QActions are owned by
        # Python and can be garbage-collected once this method returns,
        # silently emptying the tray menu mid-session.
        menu = QtWidgets.QMenu()
        self._pause_action = QtGui.QAction("&Pause updates", menu, checkable=True)
        self._pause_action.triggered.connect(self._toggle_pause)

        self._bits_action = QtGui.QAction("Show &bits per second (bps/Mbps)", menu, checkable=True)
        self._bits_action.triggered.connect(self._toggle_bits)

        self._autostart_action = QtGui.QAction("Launch at &startup", menu, checkable=True)
        self._autostart_action.triggered.connect(self._toggle_autostart)

        self._widget_action = QtGui.QAction("Show &floating widget", menu, checkable=True)
        self._widget_action.triggered.connect(self._toggle_widget)

        settings_action = QtGui.QAction("&Settings…", menu)
        settings_action.triggered.connect(self.open_settings)

        about_action = QtGui.QAction("&About SpeedPulse", menu)
        about_action.triggered.connect(self._show_about)

        quit_action = QtGui.QAction("&Quit", menu)
        quit_action.triggered.connect(self._quit)

        menu.addAction(self._pause_action)
        menu.addAction(self._bits_action)
        menu.addAction(self._widget_action)
        menu.addAction(self._autostart_action)
        menu.addSeparator()
        menu.addAction(settings_action)
        menu.addAction(about_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self._backend.set_menu(menu)
        return menu

    def contextMenu(self) -> QtWidgets.QMenu:
        return self._menu

    def icon(self) -> QtGui.QIcon:
        """What the tray currently shows (the last rates icon or the logo)."""
        return self._icon

    # ------------------------------------------------------------- updates
    def _tick(self) -> None:
        try:
            snapshot = self._sampler.poll()
        except Exception:
            log.exception("Sampler poll failed")
            return
        self._render_snapshot(snapshot)

    def _panel_text_mode(self) -> bool:
        return self._backend.supports_text() and self._settings.display.panel_text

    def _render_snapshot(self, snapshot: SamplerSnapshot) -> None:
        if self._paused:
            return
        use_bits = self._settings.units.use_bits
        binary_units = self._settings.units.binary_units
        theme = self._settings.display.theme

        if not snapshot.has_rate:
            if self._last_key is not None:
                self._last_key = None
                self._show_placeholder(theme)
                self._backend.set_tooltip(f"{APP_NAME} — measuring…")
            return

        total = snapshot.total
        key = compact_pair(
            total.down_bps, total.up_bps, use_bits=use_bits, binary_units=binary_units
        )
        if key != self._last_key:
            self._last_key = key
            self._show_rates(total, theme)
        self._backend.set_tooltip(
            _tooltip_text(total, use_bits=use_bits, binary_units=binary_units)
        )
        if self._widget is not None and self._widget.isVisible():
            self._widget.update_rates(
                total.down_bps, total.up_bps, use_bits=use_bits, binary_units=binary_units
            )

    def _show_rates(self, total: RateSample, theme: str) -> None:
        down_bps, up_bps = total.down_bps, total.up_bps
        use_bits = self._settings.units.use_bits
        binary_units = self._settings.units.binary_units
        if self._panel_text_mode():
            # The panel draws the rates itself; the icon is just the logo.
            self._set_logo()
            self._backend.set_text(
                panel_label(down_bps, up_bps, use_bits=use_bits, binary_units=binary_units)
            )
        else:
            self._backend.set_text("")
            self._set_icon(
                render_rate_pixmap(
                    down_bps,
                    up_bps,
                    use_bits=use_bits,
                    binary_units=binary_units,
                    theme=theme,
                    layout=self._settings.display.layout,
                    text_scale=self._settings.display.text_scale,
                    size=self._backend.icon_size(),
                    device_pixel_ratio=self._backend.icon_pixel_ratio(),
                )
            )

    def _show_placeholder(self, theme: str) -> None:
        self._backend.set_text("")
        if self._panel_text_mode():
            self._set_logo()
        else:
            self._set_icon(
                render_placeholder_pixmap(
                    theme=theme,
                    size=self._backend.icon_size(),
                    device_pixel_ratio=self._backend.icon_pixel_ratio(),
                )
            )

    def _set_icon(self, pixmap: QtGui.QPixmap) -> None:
        self._icon = QtGui.QIcon(pixmap)
        self._backend.set_icon(pixmap)

    def _set_logo(self) -> None:
        self._icon = _logo_icon()
        self._backend.set_logo()

    # ------------------------------------------------------------ settings
    def _apply_settings(self) -> None:
        interval_ms = max(MIN_TIMER_MS, round(self._settings.sampler.interval_seconds * 1000))
        self._timer.setInterval(interval_ms)
        self._sampler.apply_config(self._settings.sampler)
        self._bits_action.setChecked(self._settings.units.use_bits)
        self._autostart_action.setChecked(self._settings.autostart and self._autostart.is_enabled())
        self._widget_action.setChecked(self._settings.widget.enabled)
        if self._settings.widget.enabled:
            self._show_widget()
        elif self._widget is not None and self._widget.isVisible():
            self._widget.close()
        self._last_key = None  # force icon re-render with new units/theme

    def _toggle_widget(self, checked: bool) -> None:
        if checked:
            self._show_widget()
        elif self._widget is not None:
            self._widget.close()
        self._settings.widget.enabled = checked
        self._save()

    def _show_widget(self) -> None:
        if self._widget is None:
            self._widget = FloatingWidget(
                self._settings,
                on_geometry_changed=self._save,
            )
        self._widget.sync_from_config()
        self._widget.show()
        self._widget.raise_()

    def open_settings(self) -> None:
        if self._dialog is None:
            self._dialog = SettingsDialog(
                settings=self._settings,
                settings_path=self._settings_path,
                autostart=self._autostart,
                on_saved=self._apply_settings,
                panel_text_available=self._backend.supports_text(),
            )
        else:
            # The dialog is cached: refresh it from the live settings, or
            # saving would resurrect stale values and clobber tray-menu
            # changes (units, autostart) made since it was last open.
            self._dialog.reload()
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def _toggle_pause(self, checked: bool) -> None:
        self._paused = checked
        if checked:
            self._timer.stop()
            self._backend.set_tooltip(f"{APP_NAME} — paused")
        else:
            self._last_key = None
            self._timer.start()
            self._tick()

    def _toggle_bits(self, checked: bool) -> None:
        self._settings.units.use_bits = checked
        self._save()

    def _toggle_autostart(self, checked: bool) -> None:
        try:
            if checked:
                self._autostart.enable()
            else:
                self._autostart.disable()
        except AutostartError as exc:
            QtWidgets.QMessageBox.warning(None, APP_NAME, str(exc))
            self._autostart_action.setChecked(not checked)
            return
        self._settings.autostart = checked
        self._save()

    def _save(self) -> None:
        from ..core.config import save as save_settings

        try:
            save_settings(self._settings_path, self._settings)
        except OSError as exc:
            log.warning("Could not save settings: %s", exc)
        self._apply_settings()

    # ---------------------------------------------------------------- misc
    def _on_activated(self, reason: QtWidgets.QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QtWidgets.QSystemTrayIcon.ActivationReason.Trigger,
            QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_settings()

    def supportsMessages(self) -> bool:
        return self._backend.supports_messages()

    def showMessage(self, title: str, body: str, msecs: int) -> None:
        self._backend.show_message(title, body, msecs)

    def _show_about(self) -> None:
        QtWidgets.QMessageBox.about(
            None,
            APP_NAME,
            f"<b>{APP_NAME} {__version__}</b><br><br>"
            "Internet speed monitor for your system tray.<br>"
            "Live throughput of your network interfaces; speed tests and "
            "history arrive in later releases.<br><br>"
            "MIT licensed.",
        )

    def welcome(self) -> None:
        show_notification(
            self,
            APP_NAME,
            "Monitoring your connection from the system tray. Right-click the icon for settings.",
        )

    def shutdown(self) -> None:
        self._timer.stop()
        if self._widget is not None:
            self._widget.persist_geometry()
            self._widget.close()
        self._backend.shutdown()

    def _quit(self) -> None:
        self.shutdown()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.quit()


def _tooltip_text(total: RateSample, *, use_bits: bool, binary_units: bool) -> str:
    down, up = total.down_bps, total.up_bps
    down_text = format_rate(down, use_bits=use_bits, binary_units=binary_units)
    up_text = format_rate(up, use_bits=use_bits, binary_units=binary_units)
    return f"{APP_NAME}\n{DOWN_ARROW} {down_text}  {UP_ARROW} {up_text}"
