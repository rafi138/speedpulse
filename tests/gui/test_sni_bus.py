"""The indicator against a real D-Bus daemon, as the panel sees it.

A private ``dbus-daemon`` stands in for the session bus. The test takes the
StatusNotifierWatcher's place - GNOME Shell's role - and talks to the item
the way the shell's extension does.
"""

import logging
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("jeepney")

try:
    import PySide6.QtWidgets  # noqa: F401
except (ImportError, OSError):
    pytest.skip("PySide6 is not loadable in this environment", allow_module_level=True)

from jeepney import DBusAddress, MatchRule, MessageType, new_method_call, new_method_return
from jeepney.bus_messages import message_bus
from jeepney.io.threading import Proxy, open_dbus_router
from jeepney.wrappers import Properties

from speedpulse.ui import sni
from speedpulse.ui.panel_text import PanelTextBackend

pytestmark = pytest.mark.gui

WATCHER_PATH = "/StatusNotifierWatcher"


@pytest.fixture
def private_bus(tmp_path):
    daemon = shutil.which("dbus-daemon")
    if not sys.platform.startswith("linux") or daemon is None:
        pytest.skip("needs a private dbus-daemon")
    address = f"unix:path={tmp_path / 'bus'}"
    daemon_process = subprocess.Popen(
        [daemon, "--session", f"--address={address}", "--print-address"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert daemon_process.stdout is not None
        # The daemon prints once it listens (appending its own guid).
        listening = daemon_process.stdout.readline().strip()
        assert listening.startswith(address)
        yield listening
    finally:
        daemon_process.terminate()
        daemon_process.wait(timeout=10)


class Panel:
    """Plays the tray host: owns the watcher name and talks to one item."""

    def __init__(self, router, qtbot):
        self._router = router
        self._qtbot = qtbot
        self.item_name: str | None = None

    def call(self, msg):
        return self._router.send_and_get_reply(msg, timeout=5).body

    def reply(self, method_call):
        self._router.send(new_method_return(method_call))

    def watch(self, rule):
        queue = self._router.filter(rule).queue
        self._router.send(message_bus.AddMatch(rule))
        # A round trip makes sure the daemon has installed the rule by now.
        self.call(message_bus.ListNames())
        return queue

    def wait_for(self, queue):
        self._qtbot.waitUntil(lambda: not queue.empty(), timeout=5000)
        return queue.get_nowait()

    # -- what the shell's extension does with a registered item -----------
    def properties(self, name):
        item = DBusAddress(sni.ITEM_PATH, name, sni.ITEM_INTERFACE)
        return self.call(Properties(item).get_all())[0]

    def layout(self, name):
        menu = DBusAddress(sni.MENU_PATH, name, sni.MENU_INTERFACE)
        revision, tree = self.call(new_method_call(menu, "GetLayout", "iias", (0, -1, [])))
        return revision, tree[2]  # (id, props, children) of the root

    def item_ids(self, name):
        return [child[1][0] for child in self.layout(name)[1]]

    def property_of(self, name, item_id, prop):
        menu = DBusAddress(sni.MENU_PATH, name, sni.MENU_INTERFACE)
        ([found],) = self.call(
            new_method_call(menu, "GetGroupProperties", "aias", ([item_id], [prop]))
        )
        return found[1][prop]

    def click(self, name, item_id):
        menu = DBusAddress(sni.MENU_PATH, name, sni.MENU_INTERFACE)
        event = (item_id, "clicked", ("i", 0), 0)
        self.call(new_method_call(menu, "Event", "isvu", event))

    def activate(self, name, member="Activate"):
        item = DBusAddress(sni.ITEM_PATH, name, sni.ITEM_INTERFACE)
        self.call(new_method_call(item, member, "ii", (0, 0)))


@pytest.fixture
def panel(qtbot, private_bus):
    with open_dbus_router(bus=private_bus) as router:
        assert Proxy(message_bus, router, timeout=5).RequestName(sni.WATCHER_NAME)[0] == 1
        yield Panel(router, qtbot), private_bus


def test_the_panel_sees_the_item_its_menu_and_its_text(qtbot, panel):
    host, bus = panel
    from PySide6 import QtGui, QtWidgets

    menu = QtWidgets.QMenu()
    pause = QtGui.QAction("&Pause updates", menu, checkable=True)
    menu.addAction(pause)
    menu.addSeparator()
    menu.addAction(QtGui.QAction("&Settings…", menu))

    backend = PanelTextBackend(title="SpeedPulse", bus=bus, required_host=None)
    try:
        # The item introduces itself to the watcher; that is how the shell
        # learns of it.
        registrations = host.watch(MatchRule(type=MessageType.method_call, path=WATCHER_PATH))
        assert backend._connection.start()
        host.reply(host.wait_for(registrations))
        name = backend._connection.bus_name

        backend.set_menu(menu)
        backend.set_logo()
        props = host.properties(name)
        assert props["Id"] == ("s", "speedpulse")
        assert props["Status"] == ("s", sni.STATUS_ACTIVE)
        assert props["Menu"] == ("o", sni.MENU_PATH)
        assert [size[0] for size in props["IconPixmap"][1]] == [16, 32, 64]  # the logo

        # The menu, exactly as the shell reads it to build its popup.
        revision, children = host.layout(name)
        assert revision == 1
        assert [(c[1][0], c[1][1]) for c in children] == [
            (
                1,
                {
                    "label": ("s", "_Pause updates"),
                    "enabled": ("b", True),
                    "visible": ("b", True),
                    "toggle-type": ("s", "checkmark"),
                    "toggle-state": ("i", 0),
                },
            ),
            (2, {"type": ("s", "separator")}),
            (3, {"label": ("s", "_Settings…"), "enabled": ("b", True), "visible": ("b", True)}),
        ]

        # Clicking the panel's menu item triggers the Qt action behind it...
        with qtbot.waitSignal(pause.triggered, timeout=5000):
            host.click(name, 1)
        # ...and the tick box follows onto the panel as a property update.
        update = host.wait_for(
            host.watch(
                MatchRule(
                    type="signal", interface=sni.MENU_INTERFACE, member="ItemsPropertiesUpdated"
                )
            )
        )
        assert update.body == ([(1, {"toggle-state": ("i", 1)})], [])
        assert host.property_of(name, 1, "toggle-state") == ("i", 1)

        # A changed menu is a new layout, not a property update.
        menu.addAction(QtGui.QAction("&Quit", menu))
        host.wait_for(
            host.watch(
                MatchRule(type="signal", interface=sni.MENU_INTERFACE, member="LayoutUpdated")
            )
        )
        assert host.item_ids(name) == [1, 2, 3, 4]

        # The rates travel as the label, announced by its own signal.
        owner = host.call(message_bus.GetNameOwner(name))[0]
        labels = host.watch(MatchRule(type="signal", sender=owner, member="XAyatanaNewLabel"))
        backend.set_text("↓12.3M ↑ 4.5M")
        assert host.wait_for(labels).body == ("↓12.3M ↑ 4.5M", "↓888.8M ↑888.8M")
        label = DBusAddress(sni.ITEM_PATH, name, sni.ITEM_INTERFACE)
        assert host.call(Properties(label).get("XAyatanaLabel")) == (("s", "↓12.3M ↑ 4.5M"),)

        # A host that shows up late re-reads the item; that alone must get it
        # the label again (GNOME never reads the label off the item).
        again = host.watch(MatchRule(type="signal", sender=owner, member="XAyatanaNewLabel"))
        host.properties(name)
        assert host.wait_for(again).body[0] == "↓12.3M ↑ 4.5M"

        with qtbot.waitSignal(backend.activated, timeout=5000) as clicked:
            host.activate(name)
        assert clicked.args == [QtWidgets.QSystemTrayIcon.ActivationReason.Trigger]
    finally:
        backend.shutdown()


def test_another_desktops_tray_host_is_left_to_qt(qapp, panel, caplog):
    _host, bus = panel
    # The watcher on this bus is not GNOME Shell, so the item must not start...
    with caplog.at_level(logging.DEBUG, logger="speedpulse.ui.panel_text"):
        assert PanelTextBackend.start(title="SpeedPulse", bus=bus) is None
    # ...and `speedpulse -v` says why the classic icon was used instead.
    assert "Not using the panel-text indicator" in caplog.text
    assert "not the required host" in caplog.text
