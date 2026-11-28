"""GNOME tray: the rates as panel text, drawn by the shell itself.

On GNOME Shell (Ubuntu's default desktop) every tray icon gets a fixed
16x16 px square in the panel, whatever its real size - so no icon can show
rates as legibly as the panel's own text. This backend serves the tray item
itself (``sni.py``) and publishes the rates as the item's text label, which
the panel renders in its own font: the same size as the battery percentage,
following the system font and text-size settings.

With ``display.panel_text`` off it degrades to icon-only, like the classic
tray, but rendered at the slot's true pixel size so the digits stay crisp.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Sequence

from PySide6 import QtCore, QtGui, QtWidgets

from .app_icon import draw_app_icon
from .sni import (
    SLOT_LOGICAL_SIZE,
    STATUS_ACTIVE,
    STATUS_PASSIVE,
    IndicatorConnection,
    IndicatorService,
    MenuNode,
    MenuTree,
    Pixmap,
    Props,
    icon_signal,
    label_signal,
    layout_signal,
    properties_signal,
    status_signal,
    tooltip_signal,
    walk,
)
from .tray import TrayBackend

log = logging.getLogger(__name__)

#: The item's icon, at the sizes the panel picks from (16 at 100%, 64 and up
#: for fractional and HiDPI scales, which ask for 16 px at 4x resource scale).
_LOGO_SIZES = (16, 32, 64)
#: Widest label ever shown, for hosts that reserve room from a label guide.
_LABEL_GUIDE = "↓888.8M ↑888.8M"
_ACTIVATION_REASONS = {
    "Activate": QtWidgets.QSystemTrayIcon.ActivationReason.Trigger,
    "SecondaryActivate": QtWidgets.QSystemTrayIcon.ActivationReason.MiddleClick,
    "XAyatanaSecondaryActivate": QtWidgets.QSystemTrayIcon.ActivationReason.MiddleClick,
    "ContextMenu": QtWidgets.QSystemTrayIcon.ActivationReason.Context,
    # "Scroll" has no QSystemTrayIcon equivalent (Qt 6 dropped its Wheel
    # reason), so wheel events over the item are ignored, as they always were.
}


def argb32(image: QtGui.QImage) -> bytes:
    """Pixel data the StatusNotifierItem way: ARGB, network byte order."""
    rgba = image.convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    raw = bytes(rgba.constBits())
    out = bytearray(raw)
    out[0::4], out[1::4], out[2::4], out[3::4] = raw[3::4], raw[0::4], raw[1::4], raw[2::4]
    return bytes(out)


def _pixmap_of(image: QtGui.QImage) -> Pixmap:
    return (image.width(), image.height(), argb32(image))


def _mnemonic_label(text: str) -> str:
    """Qt mnemonic markup to dbusmenu's: ``&Pause`` becomes ``_Pause``."""
    text = text.replace("&&", "\0")  # a literal ampersand
    text = text.replace("_", "__")  # a literal underscore
    return text.replace("&", "_").replace("\0", "&")


def _shape(node: MenuNode) -> tuple[int, tuple[object, ...]]:
    """Everything about a tree except property values."""
    return (node.id, tuple(_shape(child) for child in node.children))


def _changed_props(old: MenuNode, new: MenuNode) -> list[tuple[int, Props]]:
    """Property changes between two trees of the same shape."""
    changed: list[tuple[int, Props]] = []
    for before, after in zip(walk(old), walk(new), strict=True):
        diff = {k: v for k, v in after.props.items() if before.props.get(k) != v}
        if diff:
            changed.append((after.id, diff))
    return changed


class MenuMirror(QtCore.QObject):
    """Mirrors a QMenu onto the dbusmenu tree the service publishes.

    Lives on the GUI thread. Every change rebuilds the tree; when only
    property values changed (a tick box, a greyed-out entry) clients get an
    ItemsPropertiesUpdated with just those, otherwise a LayoutUpdated so
    they read the whole menu again.
    """

    def __init__(
        self,
        service: IndicatorService,
        *,
        on_layout: Callable[[int], None],
        on_properties: Callable[[Sequence[tuple[int, Props]]], None],
    ) -> None:
        super().__init__()
        self._service = service
        self._on_layout = on_layout
        self._on_properties = on_properties
        self._menu: QtWidgets.QMenu | None = None
        self._tree: MenuTree | None = None
        self._ids: dict[QtGui.QAction, int] = {}
        self._next_id = 1
        self._sync_pending = False

    def set_menu(self, menu: QtWidgets.QMenu) -> None:
        self._menu = menu
        self._sync()

    def action_for(self, item_id: int) -> QtGui.QAction | None:
        return next((action for action, ident in self._ids.items() if ident == item_id), None)

    def eventFilter(self, watched, event) -> bool:
        if event.type() in (
            QtCore.QEvent.Type.ActionAdded,
            QtCore.QEvent.Type.ActionRemoved,
            QtCore.QEvent.Type.ActionChanged,
        ):
            self._schedule_sync()
        return False

    def _schedule_sync(self) -> None:
        # ActionRemoved arrives *before* the action has left the menu, so
        # look once the current event is over; this folds bursts together too.
        if not self._sync_pending:
            self._sync_pending = True
            QtCore.QTimer.singleShot(0, self._sync)

    def _sync(self) -> None:
        self._sync_pending = False
        menu = self._menu
        try:
            ids: dict[QtGui.QAction, int] = {}
            children = tuple(self._node(action, ids) for action in menu.actions()) if menu else ()
        except RuntimeError:  # the menu was destroyed under us
            self._menu = None
            return
        self._ids = ids
        root = MenuNode(0, {"children-display": ("s", "submenu")}, children)
        old = self._tree
        if old is not None and _shape(old.root) == _shape(root):
            self._tree = MenuTree(old.revision, root)
            self._service.set_menu(self._tree)
            changed = _changed_props(old.root, root)
            if changed:
                self._on_properties(changed)
            return
        self._tree = MenuTree((old.revision if old else 0) + 1, root)
        self._service.set_menu(self._tree)
        self._watch_menus()
        self._on_layout(self._tree.revision)

    def _node(self, action: QtGui.QAction, ids: dict[QtGui.QAction, int]) -> MenuNode:
        # Ids are kept across syncs so a client's idea of an item stays valid
        # while only properties change.
        ident = ids.get(action)
        if ident is None:
            ident = self._ids.get(action)
        if ident is None:
            ident = self._next_id
            self._next_id += 1
        ids[action] = ident
        if action.isSeparator():
            return MenuNode(ident, {"type": ("s", "separator")})
        props: Props = {
            "label": ("s", _mnemonic_label(action.text())),
            "enabled": ("b", action.isEnabled()),
            "visible": ("b", action.isVisible()),
        }
        if action.isCheckable():
            group = action.actionGroup()
            exclusive = group is not None and group.isExclusive()
            props["toggle-type"] = ("s", "radio" if exclusive else "checkmark")
            props["toggle-state"] = ("i", 1 if action.isChecked() else 0)
        # PySide6 types QAction.menu() as a bare QObject; only a real QMenu counts.
        submenu = action.menu()
        if not isinstance(submenu, QtWidgets.QMenu):
            return MenuNode(ident, props)
        props["children-display"] = ("s", "submenu")
        return MenuNode(ident, props, tuple(self._node(a, ids) for a in submenu.actions()))

    def _watch_menus(self) -> None:
        """Hear about changes anywhere in the menu, submenus included."""
        if self._menu is not None:
            self._menu.installEventFilter(self)
        for action in self._ids:
            submenu = action.menu()
            if submenu is not None:
                submenu.installEventFilter(self)


class PanelTextBackend(TrayBackend):
    """Tray on a StatusNotifierItem host that draws the item's text label."""

    _activate_relay = QtCore.Signal(str)  # raised on the D-Bus thread
    _menu_event_relay = QtCore.Signal(int, str)

    def __init__(
        self,
        *,
        title: str,
        item_id: str = "speedpulse",
        bus: str = "SESSION",
        required_host: str | None = "gnome-shell",
    ) -> None:
        """``bus`` and ``required_host`` are exposed so tests can use a private bus."""
        super().__init__()
        self._service = IndicatorService(
            title=title,
            item_id=item_id,
            on_activate=self._relay(self._activate_relay),
            on_menu_event=self._relay(self._menu_event_relay),
        )
        rtl = QtCore.Qt.LayoutDirection.RightToLeft
        self._service.text_direction = (
            "rtl" if QtGui.QGuiApplication.layoutDirection() == rtl else "ltr"
        )
        self._mirror = MenuMirror(
            self._service, on_layout=self._layout_changed, on_properties=self._properties_changed
        )
        self._connection = IndicatorConnection(self._service, required_host=required_host, bus=bus)
        self._text: str | None = None
        self._tooltip: str | None = None
        self._visible: bool | None = None
        self._activate_relay.connect(
            self._on_dbus_activate, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self._menu_event_relay.connect(
            self._on_dbus_menu_event, QtCore.Qt.ConnectionType.QueuedConnection
        )

    @classmethod
    def start(
        cls,
        *,
        title: str,
        item_id: str = "speedpulse",
        bus: str = "SESSION",
        required_host: str | None = "gnome-shell",
    ) -> PanelTextBackend | None:
        """Connect to the tray host; None when this desktop is not one of ours."""
        backend = cls(title=title, item_id=item_id, bus=bus, required_host=required_host)
        if backend._connection.start():
            return backend
        reason = backend._connection.error
        log.debug("Not using the panel-text indicator (%s); using the classic tray", reason)
        backend.shutdown()
        return None

    # -- what the host can do -------------------------------------------- caps
    def supports_text(self) -> bool:
        return True

    def icon_size(self) -> int:
        # The panel shows the icon at the slot's physical size: render for
        # exactly that instead of making it scale a larger pixmap down.
        slot = self._connection.slot_px
        if slot is not None:
            return slot
        # Scale unknown (mutter did not answer): Qt's integer ratio is the
        # closest guess left - exact at 100% and 200%, a little large between.
        screen = QtGui.QGuiApplication.primaryScreen()
        ratio = screen.devicePixelRatio() if screen else 1.0
        return round(SLOT_LOGICAL_SIZE * ratio)

    def icon_pixel_ratio(self) -> float:
        return 1.0

    # -- state pushed from the app (GUI thread) ------------------------- state
    def set_menu(self, menu: QtWidgets.QMenu) -> None:
        self._mirror.set_menu(menu)

    def set_icon(self, pixmap: QtGui.QPixmap) -> None:
        self._service.set_icon((_pixmap_of(pixmap.toImage()),))
        self._connection.send(icon_signal())

    def set_logo(self) -> None:
        self._service.set_icon(tuple(_pixmap_of(draw_app_icon(size)) for size in _LOGO_SIZES))
        self._connection.send(icon_signal())

    def set_text(self, text: str) -> None:
        if text == self._text:
            return
        self._text = text
        self._service.set_label(text, _LABEL_GUIDE if text else "")
        self._connection.send(label_signal(text, self._service.guide))

    def set_tooltip(self, text: str) -> None:
        if text == self._tooltip:
            return
        self._tooltip = text
        self._service.set_tooltip(text)
        self._connection.send(tooltip_signal())

    def set_visible(self, visible: bool) -> None:
        if visible == self._visible:
            return
        self._visible = visible
        status = STATUS_ACTIVE if visible else STATUS_PASSIVE
        self._service.set_status(status)
        self._connection.send(status_signal(status))

    def show_message(self, title: str, body: str, msecs: int) -> None:
        pass  # balloon messages have no equivalent on this host

    def shutdown(self) -> None:
        self._connection.stop()

    # -- events from the panel (relayed from the D-Bus thread) --------- events
    @staticmethod
    def _relay(signal: QtCore.SignalInstance) -> Callable[..., None]:
        def emit(*args: object) -> None:
            # A RuntimeError here only means the application is shutting down.
            with contextlib.suppress(RuntimeError):
                signal.emit(*args)

        return emit

    def _on_dbus_activate(self, member: str) -> None:
        reason = _ACTIVATION_REASONS.get(member)
        if reason is not None:
            self.activated.emit(reason)

    def _on_dbus_menu_event(self, item_id: int, event: str) -> None:
        if event != "clicked":
            return  # "opened", "closed" and "hovered" need no action here
        action = self._mirror.action_for(item_id)
        if action is None:
            return
        with contextlib.suppress(RuntimeError):  # the action is being destroyed
            if action.isEnabled():
                action.trigger()

    # -- menu changes (GUI thread) --------------------------------------- menu
    def _layout_changed(self, revision: int) -> None:
        self._connection.send(layout_signal(revision))

    def _properties_changed(self, changed: Sequence[tuple[int, Props]]) -> None:
        self._connection.send(properties_signal(changed))
