"""StatusNotifierItem service: the tray item GNOME draws panel text for.

Qt's ``QSystemTrayIcon`` is itself a StatusNotifierItem (SNI) client on
Linux, but it can only publish an *icon* - and GNOME Shell's panel gives
every tray icon a fixed 16x16 px square, scaling anything else down to fit.
SNI also carries a text ``Label`` (the Ayatana extension) which the panel
renders itself, in the panel font, at whatever width it needs. Qt does not
expose that label, so this module serves the item directly over D-Bus
(jeepney) and publishes the rates as its text - the same size as the panel's
own battery percentage.

Two protocols are involved:

* ``org.kde.StatusNotifierItem`` - icon pixmaps, label, status, activation;
* ``com.canonical.dbusmenu`` - the right-click menu, as a tree of items.

Threading: :class:`IndicatorService` is plain Python and answers messages on
the D-Bus thread. The Qt side only swaps immutable state (a reference
assignment, hence atomic) and receives events through callbacks.

A note on signatures, because it bites exactly once: on the wire a message's
signature is the *flat* list of its values. A reply with two out-args is
``u(ia{sv}av)``, not the tuple ``(u(ia{sv}av))`` that GVariant-style APIs
use. The parenthesised form sends one struct instead of two values, which
GLib clients reject as a type mismatch - while untyped tools happily show
what looks like the right data.
"""

from __future__ import annotations

import itertools
import logging
import os
import queue
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from jeepney import (
    DBusAddress,
    HeaderFields,
    MatchRule,
    Message,
    MessageType,
    new_error,
    new_method_call,
    new_method_return,
    new_signal,
)
from jeepney.bus_messages import DBusNameFlags, message_bus
from jeepney.io.common import RouterClosed
from jeepney.io.threading import open_dbus_router

log = logging.getLogger(__name__)

ITEM_PATH = "/StatusNotifierItem"
ITEM_INTERFACE = "org.kde.StatusNotifierItem"
MENU_PATH = "/MenuBar"
MENU_INTERFACE = "com.canonical.dbusmenu"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
# The panel's own tray-slot size in logical pixels (GNOME Shell's
# PANEL_ICON_SIZE, which the AppIndicator extension uses as its default).
SLOT_LOGICAL_SIZE = 16

_WATCHER = DBusAddress("/StatusNotifierWatcher", WATCHER_NAME, WATCHER_NAME)
_ITEM = DBusAddress(ITEM_PATH, bus_name=None, interface=ITEM_INTERFACE)
_MENU = DBusAddress(MENU_PATH, bus_name=None, interface=MENU_INTERFACE)
_DISPLAY_CONFIG = DBusAddress(
    "/org/gnome/Mutter/DisplayConfig",
    "org.gnome.Mutter.DisplayConfig",
    "org.gnome.Mutter.DisplayConfig",
)

STATUS_ACTIVE = "Active"
STATUS_PASSIVE = "Passive"

DBusProperty = tuple[str, Any]  # (D-Bus signature, value)
Pixmap = tuple[int, int, bytes]  # width, height, ARGB32 bytes (network order)
Props = dict[str, DBusProperty]

_ITEM_METHODS = frozenset(
    {
        "ContextMenu",
        "Activate",
        "SecondaryActivate",
        "XAyatanaSecondaryActivate",
        "Scroll",
        "ProvideXdgActivationToken",
    }
)
_MENU_METHODS = frozenset(
    {
        "GetLayout",
        "GetGroupProperties",
        "GetProperty",
        "AboutToShow",
        "AboutToShowGroup",
        "Event",
        "EventGroup",
    }
)
# Clients that filter layout properties still need these to build the tree.
_ALWAYS_SENT = frozenset({"type", "children-display"})

ITEM_XML = """<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="XAyatanaLabel" type="s" access="read"/>
    <property name="XAyatanaLabelGuide" type="s" access="read"/>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <method name="ProvideXdgActivationToken">
      <arg name="token" type="s" direction="in"/>
    </method>
    <method name="XAyatanaSecondaryActivate">
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s" direction="out"/>
    </signal>
    <signal name="XAyatanaNewLabel">
      <arg name="label" type="s" direction="out"/>
      <arg name="guide" type="s" direction="out"/>
    </signal>
  </interface>
</node>"""

MENU_XML = """<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <property name="Fullscreen" type="b" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})" direction="out"/>
      <arg name="removedProps" type="a(ias)" direction="out"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u" direction="out"/>
      <arg name="parent" type="i" direction="out"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i" direction="out"/>
      <arg name="timestamp" type="u" direction="out"/>
    </signal>
  </interface>
</node>"""


# --------------------------------------------------------------------- menu
@dataclass(frozen=True)
class MenuNode:
    """One dbusmenu item: an id, its properties and its sub-items."""

    id: int
    props: Props
    children: tuple[MenuNode, ...] = ()


@dataclass(frozen=True)
class MenuTree:
    """An immutable snapshot of the whole menu at one revision."""

    revision: int
    root: MenuNode


EMPTY_TREE = MenuTree(1, MenuNode(0, {"children-display": ("s", "submenu")}))


def walk(node: MenuNode) -> Iterator[MenuNode]:
    yield node
    for child in node.children:
        yield from walk(child)


def find(node: MenuNode, item_id: int) -> MenuNode | None:
    return next((candidate for candidate in walk(node) if candidate.id == item_id), None)


def _sent_props(node: MenuNode, names: Sequence[str]) -> Props:
    if not names:
        return dict(node.props)
    return {k: v for k, v in node.props.items() if k in names or k in _ALWAYS_SENT}


def _layout(node: MenuNode, depth: int, names: Sequence[str]) -> tuple[str, Any]:
    """A layout element as a dbusmenu variant: ``v(ia{sv}av)``."""
    children: list[tuple[str, Any]] = []
    if depth != 0:  # < 0 means "to the bottom"
        child_depth = -1 if depth < 0 else depth - 1
        children = [_layout(child, child_depth, names) for child in node.children]
    return ("(ia{sv}av)", (node.id, _sent_props(node, names), children))


# -------------------------------------------------------------------- item
class IndicatorService:
    """State of one tray item, plus the dispatcher that publishes it.

    Setters may be called from any thread: each replaces an attribute with a
    new immutable value, so the D-Bus thread always sees a consistent state.
    The signals to send alongside a change are built by the ``*_signal``
    functions, so that the caller controls when they go out.
    """

    def __init__(
        self,
        *,
        title: str,
        item_id: str,
        on_activate: Callable[[str], None],
        on_menu_event: Callable[[int, str], None],
    ) -> None:
        self._title = title
        self._item_id = item_id
        self._on_activate = on_activate
        self._on_menu_event = on_menu_event
        self._icon: tuple[Pixmap, ...] = ()
        self._label = ""
        self._guide = ""
        self._status = STATUS_ACTIVE
        self._tooltip = ""
        self._menu = EMPTY_TREE
        self.text_direction = "ltr"

    # -- state (any thread) --------------------------------------------- state
    @property
    def label(self) -> str:
        return self._label

    @property
    def guide(self) -> str:
        return self._guide

    def set_icon(self, pixmaps: Sequence[Pixmap]) -> None:
        self._icon = tuple(pixmaps)

    def set_label(self, label: str, guide: str = "") -> None:
        self._label = label
        self._guide = guide

    def set_status(self, status: str) -> None:
        self._status = status

    def set_tooltip(self, description: str) -> None:
        self._tooltip = description

    def set_menu(self, tree: MenuTree) -> None:
        self._menu = tree

    def item_properties(self) -> Props:
        icon = list(self._icon)  # jeepney marshals arrays from lists
        return {
            "Category": ("s", "ApplicationStatus"),
            "Id": ("s", self._item_id),
            "Title": ("s", self._title),
            "Status": ("s", self._status),
            "WindowId": ("i", 0),
            "IconName": ("s", ""),
            "IconPixmap": ("a(iiay)", icon),
            "OverlayIconName": ("s", ""),
            "OverlayIconPixmap": ("a(iiay)", []),
            "AttentionIconName": ("s", ""),
            "AttentionIconPixmap": ("a(iiay)", []),
            "AttentionMovieName": ("s", ""),
            "ToolTip": ("(sa(iiay)ss)", (self._item_id, [], self._title, self._tooltip)),
            "ItemIsMenu": ("b", False),
            "Menu": ("o", MENU_PATH),
            "XAyatanaLabel": ("s", self._label),
            "XAyatanaLabelGuide": ("s", self._guide),
        }

    def menu_properties(self) -> Props:
        return {
            "Version": ("u", 4),
            "TextDirection": ("s", self.text_direction),
            "Status": ("s", "normal"),
            "IconThemePath": ("as", []),
            "Fullscreen": ("b", False),
        }

    # -- D-Bus (the service thread) ------------------------------------- dbus
    def handle(self, msg: Message) -> Message | None:
        """Reply to an incoming method call; None for anything else."""
        if msg.header.message_type != MessageType.method_call:
            return None
        fields = msg.header.fields
        path = fields.get(HeaderFields.path)
        interface = fields.get(HeaderFields.interface)
        member = fields.get(HeaderFields.member)
        try:
            return self._dispatch(msg, path, interface, member)
        except Exception:  # one bad call must not take the tray down
            log.exception("Error answering %s.%s on %s", interface, member, path)
            return new_error(msg, "org.freedesktop.DBus.Error.Failed", "s", ("Internal error",))

    def _dispatch(self, msg: Message, path: object, interface: object, member: object) -> Message:
        if path not in (ITEM_PATH, MENU_PATH):
            return new_error(
                msg, "org.freedesktop.DBus.Error.UnknownObject", "s", ("No such object",)
            )
        if interface in _STANDARD:
            return self._standard(msg, path, str(member))
        if path == ITEM_PATH and interface == ITEM_INTERFACE:
            return self._item_method(msg, str(member))
        if path == MENU_PATH and interface == MENU_INTERFACE:
            return self._menu_method(msg, str(member))
        return new_error(msg, "org.freedesktop.DBus.Error.UnknownInterface", "s", (f"{interface}",))

    def _standard(self, msg: Message, path: object, member: str) -> Message:
        if msg.header.fields[HeaderFields.interface] == "org.freedesktop.DBus.Peer":
            if member == "Ping":
                return new_method_return(msg, "", ())
            machine_id = _machine_id()
            if member == "GetMachineId" and machine_id is not None:
                return new_method_return(msg, "s", (machine_id,))
            return _unknown_method(msg, member)

        if member == "Introspect":
            return new_method_return(msg, "s", (ITEM_XML if path == ITEM_PATH else MENU_XML,))
        if member not in ("Get", "GetAll", "Set"):
            return _unknown_method(msg, member)

        interface_name = msg.body[0]
        if path == ITEM_PATH:
            if interface_name != ITEM_INTERFACE:
                return new_error(
                    msg, "org.freedesktop.DBus.Error.UnknownInterface", "s", (interface_name,)
                )
            props = self.item_properties()
        else:
            if interface_name != MENU_INTERFACE:
                return new_error(
                    msg, "org.freedesktop.DBus.Error.UnknownInterface", "s", (interface_name,)
                )
            props = self.menu_properties()
        if member == "GetAll":
            return new_method_return(msg, "a{sv}", (props,))
        if member == "Set":
            return new_error(
                msg, "org.freedesktop.DBus.Error.PropertyReadOnly", "s", (msg.body[1],)
            )
        name = msg.body[1]
        if name not in props:
            return new_error(msg, "org.freedesktop.DBus.Error.UnknownProperty", "s", (name,))
        return new_method_return(msg, "v", (props[name],))

    def _item_method(self, msg: Message, member: str) -> Message:
        if member not in _ITEM_METHODS:
            return _unknown_method(msg, member)
        if member != "ProvideXdgActivationToken":
            self._on_activate(member)
        return new_method_return(msg, "", ())

    def _menu_method(self, msg: Message, member: str) -> Message:
        if member not in _MENU_METHODS:
            return _unknown_method(msg, member)
        tree = self._menu
        body = msg.body
        if member == "GetLayout":
            parent_id, depth, names = body
            node = find(tree.root, parent_id)
            # The layout argument is a plain struct; only the children inside
            # it are variants, which is what _layout() returns them as.
            layout = _layout(node, depth, names)[1] if node is not None else (parent_id, {}, [])
            return new_method_return(msg, "u(ia{sv}av)", (tree.revision, layout))
        if member == "GetGroupProperties":
            ids, names = body
            found = [
                (node.id, _sent_props(node, names))
                for item_id in ids
                if (node := find(tree.root, item_id)) is not None
            ]
            return new_method_return(msg, "a(ia{sv})", (found,))
        if member == "GetProperty":
            node = find(tree.root, body[0])
            if node is None or body[1] not in node.props:
                return new_error(
                    msg, "org.freedesktop.DBus.Error.InvalidArgs", "s", ("No such property",)
                )
            return new_method_return(msg, "v", (node.props[body[1]],))
        if member == "AboutToShow":
            return new_method_return(msg, "b", (False,))  # the tree is always current
        if member == "AboutToShowGroup":
            return new_method_return(msg, "aiai", ([], []))
        if member == "EventGroup":
            errors = [event[0] for event in body[0] if self._menu_event(event[0], event[1]) is None]
            return new_method_return(msg, "ai", (errors,))
        # An event for an item that is already gone is routine (the menu
        # changed while it was open); answering with an error would only make
        # the client log one.
        self._menu_event(body[0], body[1])
        return new_method_return(msg, "", ())

    def _menu_event(self, item_id: int, event_id: str) -> int | None:
        """Forward one menu event; the item id if it exists, else None."""
        if find(self._menu.root, item_id) is None:
            return None
        self._on_menu_event(item_id, event_id)
        return item_id


def _machine_id() -> str | None:
    for candidate in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            with open(candidate, encoding="ascii") as handle:
                return handle.read().strip()
        except OSError:
            continue
    return None


def _unknown_method(msg: Message, member: str) -> Message:
    return new_error(
        msg, "org.freedesktop.DBus.Error.UnknownMethod", "s", (f"No such method {member}",)
    )


_STANDARD = frozenset(
    {
        "org.freedesktop.DBus.Peer",
        "org.freedesktop.DBus.Introspectable",
        "org.freedesktop.DBus.Properties",
    }
)


# ------------------------------------------------------------------ signals
def label_signal(label: str, guide: str) -> Message:
    return new_signal(_ITEM, "XAyatanaNewLabel", "ss", (label, guide))


def icon_signal() -> Message:
    return new_signal(_ITEM, "NewIcon")


def status_signal(status: str) -> Message:
    return new_signal(_ITEM, "NewStatus", "s", (status,))


def tooltip_signal() -> Message:
    return new_signal(_ITEM, "NewToolTip")


def layout_signal(revision: int) -> Message:
    return new_signal(_MENU, "LayoutUpdated", "ui", (revision, 0))


def properties_signal(updated: Sequence[tuple[int, Props]]) -> Message:
    """``ItemsPropertiesUpdated``; only changed properties need to be in it."""
    return new_signal(_MENU, "ItemsPropertiesUpdated", "a(ia{sv})a(ias)", (list(updated), []))


# -------------------------------------------------------------- connection
def _ask(router: Any, msg: Message, timeout: float = 2) -> Message | None:
    """Send a call and return its reply, or None unless it is a clean return.

    ``send_and_get_reply`` hands back error replies like any other instead of
    raising, so every best-effort query goes through here.
    """
    try:
        reply = router.send_and_get_reply(msg, timeout=timeout)
    except (TimeoutError, OSError, RouterClosed):
        return None
    return reply if reply.header.message_type is MessageType.method_return else None


def watcher_host(router: Any) -> str | None:
    """Process name owning the StatusNotifierWatcher, or None if there is none."""
    if _ask(router, message_bus.NameHasOwner(WATCHER_NAME)) is None:
        return None
    owner = _ask(router, message_bus.GetNameOwner(WATCHER_NAME))
    pid = _ask(router, message_bus.GetConnectionUnixProcessID(owner.body[0])) if owner else None
    return _process_name(pid.body[0]) if pid else None


def _primary_scale(router: Any) -> float | None:
    """Fractional scale of the primary monitor (1.25, 1.5, ...), if mutter tells."""
    reply = _ask(router, new_method_call(_DISPLAY_CONFIG, "GetCurrentState"))
    if reply is None:
        return None
    for entry in reply.body[2]:
        _x, _y, scale, _transform, primary, _connectors, _props = entry
        if primary:
            return float(scale)
    return None


def _process_name(pid: int) -> str | None:
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return None


_instances = itertools.count(1)


class _WrongHost(Exception):
    """The tray host on this bus is not the one this item is meant for."""


class IndicatorConnection:
    """Serves an :class:`IndicatorService` on the session bus until stopped.

    Owns the item's bus name, registers it with the StatusNotifierWatcher
    (again whenever the watcher comes back - a shell restart, typically) and
    answers incoming calls on a daemon thread of its own.

    The label is re-announced around each registration: the GNOME extension
    only learns an item's label from the ``XAyatanaNewLabel`` signal, never
    from reading properties, and one that arrives before its proxy for the
    item exists is simply lost. A few timed retries cover the normal case;
    the first probe a client makes at the item covers a slow one (a shell
    that is still starting up).
    """

    ANNOUNCE_DELAYS = (0.0, 0.75, 2.5)
    #: How long after a registration a client's first probe still triggers one.
    ANNOUNCE_WINDOW = 10.0

    def __init__(
        self,
        service: IndicatorService,
        *,
        required_host: str | None = "gnome-shell",
        bus: str = "SESSION",
    ) -> None:
        self._service = service
        self._bus = bus
        self._required_host = required_host
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-{next(_instances)}"
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stopping = threading.Event()
        self._send_lock = threading.Lock()
        self._router: Any = None
        self._announce_at: list[float] = []
        self._announce_until = 0.0
        #: The exception that kept the item from being served, if one did.
        self.error: Exception | None = None
        #: Physical size of the panel's tray slot in pixels, when the host tells.
        self.slot_px: int | None = None

    @property
    def bus_name(self) -> str:
        return self._bus_name

    def start(self, timeout: float = 5.0) -> bool:
        """Connect and register on a background thread; True if the item is up."""
        self._thread = threading.Thread(target=self._run, name="speedpulse-sni", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            log.warning("Timed out connecting to the D-Bus session bus")
            self._stopping.set()
            return False
        return self.error is None

    def send(self, msg: Message) -> None:
        """Send a message (signals, typically); safe from any thread."""
        with self._send_lock:
            router = self._router
            if router is None or self._stopping.is_set():
                return
            try:
                router.send(msg)
            except OSError as exc:  # the bus went away; nothing useful to do
                log.debug("D-Bus send failed: %s", exc)

    def stop(self, timeout: float = 2.0) -> None:
        self._stopping.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    # -- the service thread -------------------------------------------------
    def _run(self) -> None:
        try:
            with open_dbus_router(bus=self._bus) as router:
                self._router = router
                try:
                    self._serve_on(router)
                finally:
                    self._router = None
        except _WrongHost:
            self.error = RuntimeError("the StatusNotifierWatcher is not the required host")
        except Exception as exc:
            log.info("StatusNotifierItem host unavailable (%s); using the classic tray", exc)
            self.error = exc
        finally:
            self._ready.set()

    def _serve_on(self, router: Any) -> None:
        if self._required_host is not None and watcher_host(router) != self._required_host:
            # Another desktop's tray, or no tray host at all: QSystemTrayIcon
            # is the right tool there, so report failure and stay quiet.
            raise _WrongHost()
        if not self._own_name(router):
            raise RuntimeError(f"could not own bus name {self._bus_name}")
        scale = _primary_scale(router)
        if scale is not None:
            self.slot_px = round(SLOT_LOGICAL_SIZE * scale)

        inbox: queue.Queue[Message] = queue.Queue()
        watcher_rule = MatchRule(
            type="signal",
            path="/org/freedesktop/DBus",
            interface="org.freedesktop.DBus",
            member="NameOwnerChanged",
        )
        watcher_rule.add_arg_condition(0, WATCHER_NAME)
        # The bus only delivers signals that are subscribed; jeepney then
        # hands what arrives to the local filters that match it.
        with (
            router.filter(MatchRule(type=MessageType.method_call), queue=inbox) as _calls,
            router.filter(watcher_rule, queue=inbox) as _owner_changes,
        ):
            router.send(message_bus.AddMatch(watcher_rule))
            # Up from here on: the item answers whoever finds it, whether or
            # not a watcher is there to introduce it to the panel.
            self._ready.set()
            self._register(router)
            while not self._stopping.is_set():
                self._announce_if_due()
                try:
                    msg = inbox.get(timeout=0.2)
                except queue.Empty:
                    continue
                if self._watcher_returned(msg):
                    self._register(router)
                    continue
                reply = self._service.handle(msg)
                if reply is not None:
                    router.send(reply)
                if self._client_probing(msg):
                    self._schedule_announce(0.3)

    def _own_name(self, router: Any) -> bool:
        request = message_bus.RequestName(self._bus_name, DBusNameFlags.do_not_queue)
        reply = _ask(router, request, timeout=5)
        # 1 = primary owner, 4 = already the owner.
        return reply is not None and reply.body[0] in (1, 4)

    def _register(self, router: Any) -> None:
        """Introduce the item to the watcher; a no-op while there is none."""
        introduce = new_method_call(_WATCHER, "RegisterStatusNotifierItem", "s", (self._bus_name,))
        if _ask(router, introduce, timeout=5) is None:
            log.debug("No StatusNotifierWatcher to register with")
            return
        now = time.monotonic()
        self._announce_at = [now + delay for delay in self.ANNOUNCE_DELAYS]
        self._announce_until = now + self.ANNOUNCE_WINDOW
        log.debug("Registered %s with the StatusNotifierWatcher", self._bus_name)

    def _schedule_announce(self, delay: float) -> None:
        at = time.monotonic() + delay
        if not self._announce_at:  # one per burst is enough
            self._announce_at.append(at)

    def _announce_if_due(self) -> None:
        if not self._announce_at:
            return
        now = time.monotonic()
        if now >= self._announce_at[0]:
            self._announce_at = [at for at in self._announce_at if at > now]
            self.send(label_signal(self._service.label, self._service.guide))

    def _client_probing(self, msg: Message) -> bool:
        """A host reading the item for the first time: it is about to show it."""
        if not self._announce_at and time.monotonic() > self._announce_until:
            return False
        fields = msg.header.fields
        return (
            msg.header.message_type is MessageType.method_call
            and fields.get(HeaderFields.path) == ITEM_PATH
            and fields.get(HeaderFields.member) in ("GetAll", "Introspect")
        )

    @staticmethod
    def _watcher_returned(msg: Message) -> bool:
        if msg.header.message_type is not MessageType.signal:
            return False
        fields = msg.header.fields
        return (
            fields.get(HeaderFields.member) == "NameOwnerChanged"
            and bool(msg.body[2])  # new owner; empty when a name is lost
        )
