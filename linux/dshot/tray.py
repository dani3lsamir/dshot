"""Tray icon: XApp.StatusIcon on Cinnamon (and MATE/Xfce), AppIndicator on KDE Plasma and GNOME.

XApp's icon tells left from right click, so a left click captures (as on Windows) and a right
click opens the menu. AppIndicator icons always open the menu on a left click; there "Capture" is
the first entry and a middle click captures.
"""

import importlib
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from dshot import icons  # noqa: E402


def _load_xapp():
    try:
        gi.require_version("XApp", "1.0")
        from gi.repository import XApp
        return XApp
    except (ImportError, ValueError):
        return None


def _load_indicator():
    for name in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(name, "0.1")
            return importlib.import_module(f"gi.repository.{name}")
        except (ImportError, ValueError):
            continue
    return None


class Tray:
    def __init__(self, on_capture: Callable[[bool], None], on_quit: Callable[[], None],
                 startup_enabled: bool, on_startup_toggled: Callable[[bool], None]):
        self._on_capture = on_capture  # Called with True from the menu, False from a click on the icon.
        self._on_startup_toggled = on_startup_toggled
        self.menu = Gtk.Menu()
        capture = Gtk.MenuItem(label="Capture")
        capture.connect("activate", lambda _item: on_capture(True))
        self.menu.append(capture)
        self.startup_item = Gtk.CheckMenuItem(label="Start at login")
        self.startup_item.set_active(startup_enabled)
        self._startup_handler = self.startup_item.connect("toggled", self._on_startup)
        self.menu.append(self.startup_item)
        self.menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label="Exit")
        quit_item.connect("activate", lambda _item: on_quit())
        self.menu.append(quit_item)
        self.menu.show_all()
        self._capture_item = capture
        self._icon = None
        self.kind = self._create()

    def _create(self) -> str | None:
        xapp = _load_xapp()
        # Cinnamon's panel (and other XApp-aware panels) shows XApp icons natively.
        if xapp is not None and xapp.StatusIcon.any_monitors():
            return self._create_xapp(xapp)
        indicator = _load_indicator()
        if indicator is not None:
            return self._create_indicator(indicator)
        if xapp is not None:  # Falls back to a classic X11 tray icon.
            return self._create_xapp(xapp)
        return None

    def _create_xapp(self, xapp) -> str:
        icon = xapp.StatusIcon()
        icon.set_name("dshot")
        icon.set_icon_name(icons.app_icon_path(light=True))  # XApp accepts an absolute path.
        icon.set_tooltip_text("dshot - click to capture")
        icon.set_secondary_menu(self.menu)
        icon.connect("activate", self._on_xapp_activate)
        icon.set_visible(True)
        self._icon = icon
        return "xapp"

    def _on_xapp_activate(self, _icon, button: int, _time: int) -> None:
        if button == 1:  # Left click captures, as in Lightshot.
            self._on_capture(False)

    def _create_indicator(self, module) -> str:
        indicator = module.Indicator.new_with_path(
            "dshot", "dshot-light", module.IndicatorCategory.APPLICATION_STATUS, str(icons.ASSETS))
        indicator.set_title("dshot")
        indicator.set_menu(self.menu)
        indicator.set_secondary_activate_target(self._capture_item)  # Middle click captures.
        indicator.set_status(module.IndicatorStatus.ACTIVE)
        self._icon = indicator
        return "indicator"

    def _on_startup(self, item: Gtk.CheckMenuItem) -> None:
        self._on_startup_toggled(item.get_active())

    def set_startup_checked(self, checked: bool) -> None:
        """Puts the checkbox back to the real state without re-triggering the handler."""
        self.startup_item.handler_block(self._startup_handler)
        self.startup_item.set_active(checked)
        self.startup_item.handler_unblock(self._startup_handler)
