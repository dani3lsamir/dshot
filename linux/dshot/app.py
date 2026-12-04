"""Tray app, single instance and command line.

`dshot` starts the tray app, or starts a capture if it is already running (bind it to Print Screen
in your desktop's keyboard settings). `dshot --capture` starts the app if needed and captures.
"""

import argparse
import gc
import os
import signal
import socket
import sys
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from dshot import __version__, icons  # noqa: E402
from dshot.capture import CaptureError, grab_screens  # noqa: E402
from dshot.ipc import socket_path  # noqa: E402
from dshot.overlay import CaptureSession  # noqa: E402
from dshot.tray import Tray  # noqa: E402

AUTOSTART_FILE = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart" / "dshot.desktop"
# Short pause so the tray menu is gone before the screen is grabbed. Other triggers capture at once.
MENU_CAPTURE_DELAY_MS = 180


def launcher_command() -> str:
    """Command that starts dshot, for the autostart entry (set by the installed launcher script)."""
    launcher = os.environ.get("DSHOT_LAUNCHER")
    if launcher:
        return f'"{launcher}"'
    package_dir = Path(__file__).resolve().parent.parent
    return f'env PYTHONPATH="{package_dir}" "{sys.executable}" -m dshot'


def startup_enabled() -> bool:
    return AUTOSTART_FILE.is_file()


def set_startup(enabled: bool) -> None:
    if enabled:
        AUTOSTART_FILE.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART_FILE.write_text(
            "[Desktop Entry]\nType=Application\nName=dshot\nComment=Screenshot, annotation and OCR\n"
            f"Exec={launcher_command()}\nIcon=dshot\nTerminal=false\nX-GNOME-Autostart-enabled=true\n"
        )
    elif AUTOSTART_FILE.exists():
        AUTOSTART_FILE.unlink()


def send_notification(title: str, body: str) -> None:
    """Desktop notification over D-Bus; printed to stderr if no notification service answers."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync("org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                      "org.freedesktop.Notifications", "Notify",
                      GLib.Variant("(susssasa{sv}i)", ("dshot", 0, icons.app_icon_path(), title, body, [], {}, 4000)),
                      None, Gio.DBusCallFlags.NONE, 2000, None)
    except GLib.Error:
        print(f"dshot: {title}: {body}", file=sys.stderr)


def listen(path: str) -> socket.socket | None:
    """Single-instance socket. A leftover socket file is removed only if nobody answers on it
    (a crash left it behind), so the socket of a live instance is never taken over."""
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(path)
    except OSError:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(0.3)
        try:
            probe.connect(path)
            alive = True
        except OSError:
            alive = False
        finally:
            probe.close()
        if alive:
            print("dshot: another dshot is already running.", file=sys.stderr)
            server.close()
            return None
        try:
            os.unlink(path)
            server.bind(path)
        except OSError as exc:
            print(f"dshot: cannot listen on {path}: {exc}", file=sys.stderr)
            server.close()
            return None
    server.listen(4)
    server.setblocking(False)
    return server


class DshotApp:
    def __init__(self, server: socket.socket, once: bool = False):
        self._server = server
        self._once = once
        self.exit_status = 0
        GLib.io_add_watch(server.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, self._on_connection)
        self._session: CaptureSession | None = None
        self._capturing = False  # Guards the gap between grab_screens() and the session being set.
        self.tray = None if once else Tray(on_capture=lambda from_menu: self.request_capture(MENU_CAPTURE_DELAY_MS if from_menu else 0),
                         on_quit=Gtk.main_quit, startup_enabled=startup_enabled(),
                         on_startup_toggled=self._toggle_startup)
        if self.tray is not None and self.tray.kind is None:
            print("dshot: no system tray found; run `dshot` again (or bind it to a key) to capture.",
                  file=sys.stderr)

    def _toggle_startup(self, enabled: bool) -> None:
        try:
            set_startup(enabled)
        except OSError as exc:
            self.tray.set_startup_checked(startup_enabled())
            dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.WARNING, buttons=Gtk.ButtonsType.OK,
                                       text="Start at login")
            dialog.format_secondary_text(str(exc))
            dialog.run()
            dialog.destroy()

    def _on_connection(self, _fd, _condition) -> bool:
        while True:
            try:
                conn, _ = self._server.accept()
            except (BlockingIOError, InterruptedError):
                return True
            except OSError:
                return True
            try:
                conn.settimeout(0.25)
                command = conn.recv(256).decode(errors="replace").strip()
            except OSError:
                command = ""
            finally:
                conn.close()
            if command == "quit":
                Gtk.main_quit()
            else:
                self.request_capture()

    def request_capture(self, delay_ms: int = 0) -> None:
        GLib.timeout_add(delay_ms, lambda: (self.capture(), False)[1])

    def capture(self) -> None:
        if self._session is not None or self._capturing:
            return
        self._capturing = True
        try:
            shots = grab_screens()
        except CaptureError as exc:
            self.notify("Capture failed", str(exc))
            if self._once:
                self.exit_status = 1
                print(f"dshot: {exc}", file=sys.stderr)
                Gtk.main_quit()
            return
        finally:
            self._capturing = False
        self._session = CaptureSession(shots, on_finished=self._on_session_finished, on_notify=self.notify)
        self._session.show()

    def _on_session_finished(self) -> None:
        self._session = None
        if self._once:
            Gtk.main_quit()
        else:
            # Release full-screen images to keep the idle tray process small.
            gc.collect()

    def notify(self, title: str, message: str) -> None:
        send_notification(title, message)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dshot", description="Screenshot, annotation and OCR tool.")
    parser.add_argument("--capture", action="store_true", help="start a capture (starting dshot if needed)")
    parser.add_argument("--once", action="store_true", help="exit after this capture closes (implies --capture)")
    parser.add_argument("--quit", action="store_true", help="exit the running dshot")
    parser.add_argument("--version", action="version", version=f"dshot {__version__}")
    args = parser.parse_args(argv)

    # A running dshot was already asked to capture by __main__ (as in the Windows build, opening
    # dshot again captures); getting here means this is the first instance.
    if args.quit:
        return 0
    GLib.set_prgname("dshot")  # Matches dshot.desktop, so the desktop shows the right name and icon.
    GLib.set_application_name("dshot")
    if not Gtk.init_check(sys.argv[:1])[0]:
        print("dshot: cannot open the display.", file=sys.stderr)
        return 1
    Gtk.Window.set_default_icon_from_file(icons.app_icon_path())

    path = socket_path()
    server = listen(path)
    if server is None:
        return 1
    app = DshotApp(server, once=args.once)
    if args.capture or args.once:
        app.request_capture()
    for signum in (signal.SIGINT, signal.SIGTERM):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, lambda: (Gtk.main_quit(), False)[1])
    try:
        Gtk.main()
    finally:
        server.close()
        try:
            os.unlink(path)
        except OSError:
            pass
    return app.exit_status
