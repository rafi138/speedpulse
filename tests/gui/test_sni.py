"""The StatusNotifierItem / dbusmenu service, exercised without a bus.

The signatures are the point of most of these tests. A message's signature
on the wire is the flat list of its values; wrapping a reply in an outer
struct - the way GVariant-style APIs spell it - makes GLib clients such as
GNOME Shell reject it as a type mismatch, while untyped tools still show
what looks like the right data.
"""

import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("jeepney")

from jeepney import DBusAddress, HeaderFields, MessageType, new_method_call

from speedpulse.ui import sni

pytestmark = pytest.mark.gui

NAME = "org.kde.StatusNotifierItem-test"
ITEM = DBusAddress(sni.ITEM_PATH, NAME, sni.ITEM_INTERFACE)
MENU = DBusAddress(sni.MENU_PATH, NAME, sni.MENU_INTERFACE)
ITEM_PROPS = DBusAddress(sni.ITEM_PATH, NAME, "org.freedesktop.DBus.Properties")
MENU_PROPS = DBusAddress(sni.MENU_PATH, NAME, "org.freedesktop.DBus.Properties")

_MENU_CALLS = {
    "GetLayout": ("iias", (0, -1, [])),
    "GetGroupProperties": ("aias", ([0], [])),
    "GetProperty": ("is", (0, "children-display")),
    "AboutToShow": ("i", (0,)),
    "AboutToShowGroup": ("ai", ([0],)),
    "Event": ("isvu", (0, "opened", ("i", 0), 0)),
    "EventGroup": ("a(isvu)", ([(0, "opened", ("i", 0), 0)],)),
}
_ITEM_CALLS = {
    "ContextMenu": ("ii", (0, 0)),
    "Activate": ("ii", (0, 0)),
    "SecondaryActivate": ("ii", (0, 0)),
    "Scroll": ("is", (1, "vertical")),
    "ProvideXdgActivationToken": ("s", ("token",)),
    "XAyatanaSecondaryActivate": ("u", (0,)),
}

_SUBMENU = ("s", "submenu")
_CHECKED = {"label": ("s", "_Pause"), "toggle-type": ("s", "checkmark"), "toggle-state": ("i", 1)}
_SEPARATOR = {"type": ("s", "separator")}
_LEAF = {"label": ("s", "_Leaf")}
_SUB = {"label": ("s", "_Sub"), "children-display": _SUBMENU}
_TREE = sni.MenuTree(
    4,
    sni.MenuNode(
        0,
        {"children-display": _SUBMENU},
        (
            sni.MenuNode(1, _CHECKED),
            sni.MenuNode(2, _SEPARATOR),
            sni.MenuNode(3, _SUB, (sni.MenuNode(4, _LEAF),)),
        ),
    ),
)


def _call(address, member, signature="", body=()):
    msg = new_method_call(address, member, signature, body)
    msg.header.serial = 7  # a reply needs something to answer
    return msg


def _signature(msg):
    return msg.header.fields.get(HeaderFields.signature, "")


def _advertised(xml, kind, name):
    for entry in ET.fromstring(xml).iter(kind):
        if entry is not None and entry.attrib["name"] == name:
            return "".join(
                a.attrib["type"] for a in entry.findall("arg") if a.attrib["direction"] == "out"
            )
    raise AssertionError(f"{kind} {name!r} is not advertised")


def _error_name(msg):
    assert msg.header.message_type is MessageType.error
    return msg.header.fields[HeaderFields.error_name]


@pytest.fixture
def service():
    activated: list[str] = []
    menu_events: list[tuple[int, str]] = []
    svc = sni.IndicatorService(
        title="SpeedPulse",
        item_id="speedpulse",
        on_activate=activated.append,
        on_menu_event=lambda *event: menu_events.append(event),
    )
    svc.set_menu(_TREE)
    return svc, activated, menu_events


# ------------------------------------------------------------- advertised
def test_introspection_is_well_formed_and_advertises_activation():
    for xml, interface in ((sni.ITEM_XML, sni.ITEM_INTERFACE), (sni.MENU_XML, sni.MENU_INTERFACE)):
        root = ET.fromstring(xml).find("interface")
        assert root is not None and root.attrib["name"] == interface
    # GNOME Shell decides whether a click may reach the app by looking for it.
    methods = {
        m.attrib["name"] for m in ET.fromstring(sni.ITEM_XML).iter("method") if m is not None
    }
    assert "Activate" in methods


def test_menu_replies_carry_exactly_the_advertised_signature(service):
    svc = service[0]
    for member, (signature, body) in _MENU_CALLS.items():
        reply = svc.handle(_call(MENU, member, signature, body))
        assert reply.header.message_type is MessageType.method_return, member
        assert _signature(reply) == _advertised(sni.MENU_XML, "method", member), member


def test_item_methods_all_answer_with_an_empty_reply(service):
    svc = service[0]
    for member, (signature, body) in _ITEM_CALLS.items():
        reply = svc.handle(_call(ITEM, member, signature, body))
        assert reply.header.message_type is MessageType.method_return, member
        assert _signature(reply) == ""


def test_signals_carry_exactly_the_advertised_signature():
    signals = {
        "NewIcon": sni.icon_signal(),
        "NewToolTip": sni.tooltip_signal(),
        "NewStatus": sni.status_signal("Active"),
        "XAyatanaNewLabel": sni.label_signal("↓1.0M ↑ 2.0K", "guide"),
        "LayoutUpdated": sni.layout_signal(3),
        "ItemsPropertiesUpdated": sni.properties_signal([(1, {"label": ("s", "x")})]),
    }
    for name, msg in signals.items():
        on_item = msg.header.fields[HeaderFields.interface] == sni.ITEM_INTERFACE
        xml = sni.ITEM_XML if on_item else sni.MENU_XML
        assert _signature(msg) == _advertised(xml, "signal", name), name


def test_properties_match_the_advertised_types(service):
    svc = service[0]
    for xml, props in (
        (sni.ITEM_XML, svc.item_properties()),
        (sni.MENU_XML, svc.menu_properties()),
    ):
        advertised = {
            p.attrib["name"]: p.attrib["type"] for p in ET.fromstring(xml).iter("property")
        }
        assert {name: value[0] for name, value in props.items()} == advertised


# ------------------------------------------------------------ marshalling
@pytest.mark.parametrize(
    ("address", "calls"),
    [(ITEM, _ITEM_CALLS), (MENU, _MENU_CALLS)],
    ids=["item", "menu"],
)
def test_every_reply_marshals_and_reads_back_identically(service, address, calls):
    svc = service[0]
    for member, (signature, body) in calls.items():
        reply = svc.handle(_call(address, member, signature, body))
        wire = reply.serialise(serial=11)
        assert sni.Message.from_buffer(wire).body == reply.body, member


def test_the_whole_item_survives_the_wire(service):
    svc = service[0]
    svc.set_icon([(20, 20, bytes(range(256)) * 3 + b"\x01" * 132)])
    reply = svc.handle(_call(ITEM_PROPS, "GetAll", "s", (sni.ITEM_INTERFACE,)))
    (props,) = sni.Message.from_buffer(reply.serialise(serial=11)).body
    assert props["IconPixmap"] == (
        "a(iiay)",
        [(20, 20, svc.item_properties()["IconPixmap"][1][0][2])],
    )
    assert props["ToolTip"][0] == "(sa(iiay)ss)"


# ----------------------------------------------------------------- item
def test_get_returns_the_current_state(service):
    svc = service[0]
    svc.set_label("↓1.0M ↑ 2.0K", "↓888.8M ↑ 888.8M")
    svc.set_tooltip("SpeedPulse\n↓ 1.0 Mbps")
    label = svc.handle(_call(ITEM_PROPS, "Get", "ss", (sni.ITEM_INTERFACE, "XAyatanaLabel")))
    assert label.body == (("s", "↓1.0M ↑ 2.0K"),)
    tip = svc.handle(_call(ITEM_PROPS, "Get", "ss", (sni.ITEM_INTERFACE, "ToolTip")))
    assert tip.body == (
        ("(sa(iiay)ss)", ("speedpulse", [], "SpeedPulse", "SpeedPulse\n↓ 1.0 Mbps")),
    )


def test_get_all_lists_the_item_and_points_at_its_menu(service):
    svc = service[0]
    reply = svc.handle(_call(ITEM_PROPS, "GetAll", "s", (sni.ITEM_INTERFACE,)))
    (props,) = reply.body
    assert props["Id"] == ("s", "speedpulse")
    assert props["Status"] == ("s", sni.STATUS_ACTIVE)
    assert props["Menu"] == ("o", sni.MENU_PATH)
    assert props["ItemIsMenu"] == ("b", False)  # clicks activate; the menu is separate


def test_unknown_property_interface_and_method_are_errors(service):
    svc = service[0]
    missing = svc.handle(_call(ITEM_PROPS, "Get", "ss", (sni.ITEM_INTERFACE, "Nope")))
    assert _error_name(missing).endswith("UnknownProperty")
    elsewhere = svc.handle(_call(ITEM_PROPS, "GetAll", "s", ("com.example.Other",)))
    assert _error_name(elsewhere).endswith("UnknownInterface")
    unknown = svc.handle(_call(ITEM, "Teleport"))
    assert _error_name(unknown).endswith("UnknownMethod")


def test_setting_a_property_is_refused(service):
    svc = service[0]
    reply = svc.handle(_call(ITEM_PROPS, "Set", "ssv", (sni.ITEM_INTERFACE, "Id", ("s", "x"))))
    assert _error_name(reply).endswith("PropertyReadOnly")


def test_activation_is_forwarded_but_not_the_activation_token(service):
    svc, activated, _ = service
    for member, (signature, body) in _ITEM_CALLS.items():
        svc.handle(_call(ITEM, member, signature, body))
    # The token only prepares window focus for an activation; nothing to do.
    assert activated == [m for m in _ITEM_CALLS if m != "ProvideXdgActivationToken"]


def test_introspect_returns_each_objects_own_xml(service):
    svc = service[0]
    introspect = DBusAddress(sni.ITEM_PATH, NAME, "org.freedesktop.DBus.Introspectable")
    assert sni.ITEM_INTERFACE in svc.handle(_call(introspect, "Introspect")).body[0]
    assert (
        sni.MENU_INTERFACE
        in svc.handle(
            _call(
                DBusAddress(sni.MENU_PATH, NAME, "org.freedesktop.DBus.Introspectable"),
                "Introspect",
            )
        ).body[0]
    )


def test_calls_to_unknown_objects_are_refused(service):
    svc = service[0]
    nowhere = DBusAddress("/elsewhere", NAME, sni.ITEM_INTERFACE)
    assert _error_name(svc.handle(_call(nowhere, "Activate", "ii", (0, 0)))).endswith(
        "UnknownObject"
    )


# ----------------------------------------------------------------- menu
def test_layout_is_the_whole_tree_by_default(service):
    svc = service[0]
    (revision, layout) = svc.handle(_call(MENU, "GetLayout", "iias", (0, -1, []))).body
    assert revision == 4
    root_id, root_props, children = layout
    assert (root_id, root_props) == (0, {"children-display": _SUBMENU})
    assert [(c[0], c[1][0], c[1][1]) for c in children] == [
        ("(ia{sv}av)", 1, _CHECKED),
        ("(ia{sv}av)", 2, _SEPARATOR),
        ("(ia{sv}av)", 3, _SUB),
    ]
    assert children[2][1][2] == [("(ia{sv}av)", (4, _LEAF, []))]


def test_layout_honours_parent_depth_and_property_filter(service):
    svc = service[0]
    (_, submenu) = svc.handle(_call(MENU, "GetLayout", "iias", (3, -1, []))).body
    assert (submenu[0], submenu[2]) == (3, [("(ia{sv}av)", (4, _LEAF, []))])

    (_, shallow) = svc.handle(_call(MENU, "GetLayout", "iias", (0, 1, ["label"]))).body
    assert [c[1][1] for c in shallow[2]] == [
        {"label": _CHECKED["label"]},
        _SEPARATOR,  # "type" always travels: a client needs it to build items
        {"label": _SUB["label"], "children-display": _SUBMENU},
    ]
    assert all(c[1][2] == [] for c in shallow[2])

    (_, bare) = svc.handle(_call(MENU, "GetLayout", "iias", (0, 0, []))).body
    assert bare[2] == []


def test_layout_of_an_unknown_item_is_empty_not_an_error(service):
    svc = service[0]
    assert svc.handle(_call(MENU, "GetLayout", "iias", (99, -1, []))).body == (4, (99, {}, []))


def test_group_properties_and_single_property(service):
    svc = service[0]
    found = svc.handle(_call(MENU, "GetGroupProperties", "aias", ([4, 2, 99], []))).body[0]
    assert found == [(4, _LEAF), (2, _SEPARATOR)]
    assert svc.handle(_call(MENU, "GetProperty", "is", (2, "type"))).body == (("s", "separator"),)
    missing = svc.handle(_call(MENU, "GetProperty", "is", (2, "label")))
    assert missing.header.message_type is MessageType.error


def test_about_to_show_never_demands_a_refresh(service):
    svc = service[0]
    assert svc.handle(_call(MENU, "AboutToShow", "i", (0,))).body == (False,)
    assert svc.handle(_call(MENU, "AboutToShowGroup", "ai", ([0, 3],))).body == ([], [])


def test_menu_events_are_forwarded_and_unknown_items_ignored(service):
    svc, _, menu_events = service
    clicked = svc.handle(_call(MENU, "Event", "isvu", (1, "clicked", ("i", 0), 42)))
    assert clicked.header.message_type is MessageType.method_return
    svc.handle(_call(MENU, "Event", "isvu", (99, "clicked", ("i", 0), 42)))  # since removed
    assert menu_events == [(1, "clicked")]

    events = [(4, "clicked", ("i", 0), 1), (99, "clicked", ("i", 0), 1)]
    errors = svc.handle(_call(MENU, "EventGroup", "a(isvu)", (events,))).body[0]
    assert errors == [99]
    assert menu_events[-1] == (4, "clicked")


def test_a_failing_handler_still_gets_a_reply(service):
    (svc, *_rest) = service

    def explode(*_event):
        raise ValueError("bug")

    svc._on_menu_event = explode
    reply = svc.handle(_call(MENU, "Event", "isvu", (1, "clicked", ("i", 0), 0)))
    assert _error_name(reply).endswith("Failed")
