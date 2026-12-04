"""Screen capture: direct grab on X11, xdg-desktop-portal Screenshot on Wayland.

Wayland compositors do not let applications read the screen, so there the image comes from the
portal (the same API GNOME, KDE and Cinnamon use for screenshot tools). On X11 each monitor is
grabbed directly, which is instant and needs no permission.

Images are cairo RGB24 surfaces at device resolution; geometries are logical (GDK) pixels.
"""

import json
import os
import tempfile
import time
from dataclasses import dataclass

import cairo
import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib  # noqa: E402

from dshot.geometry import Rect  # noqa: E402


class CaptureError(Exception):
    pass


@dataclass
class ScreenShot:
    monitor: int  # index of the Gdk.Monitor
    geometry: Rect  # logical geometry of the monitor on the virtual desktop
    image: cairo.ImageSurface  # the monitor's pixels at device resolution, RGB24


def is_wayland_session() -> bool:
    # Also true when GTK runs through XWayland: X11 grabs there only see X11 windows.
    return bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"


def monitor_geometries() -> list[Rect]:
    display = Gdk.Display.get_default()
    if display is None:
        return []
    result = []
    for i in range(display.get_n_monitors()):
        g = display.get_monitor(i).get_geometry()
        result.append(Rect(g.x, g.y, g.width, g.height))
    return result


def grab_screens() -> list[ScreenShot]:
    geometries = monitor_geometries()
    if not geometries:
        raise CaptureError("No screen found.")
    if is_wayland_session():
        return cinnamon_wayland_screens(geometries) or split_virtual_desktop(portal_screenshot(), geometries)
    root = Gdk.get_default_root_window()
    shots = []
    for i, g in enumerate(geometries):
        # Returns device pixels: width/height times the window scale factor.
        pixbuf = Gdk.pixbuf_get_from_window(root, int(g.x), int(g.y), int(g.w), int(g.h))
        if pixbuf is None:
            raise CaptureError(f"Could not read screen {i + 1}.")
        shots.append(ScreenShot(i, g, surface_from_pixbuf(pixbuf)))
    return shots


def cinnamon_wayland_screens(geometries: list[Rect]) -> list[ScreenShot] | None:
    # Cinnamon 6.6's portal only reads the first Wayland output. Read each view
    # through the compositor, then use the normal portal on other releases.
    if len(geometries) < 2 or "X-Cinnamon" not in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":"):
        return None

    try:
        shell = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None,
            "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", None,
        )
        version = shell.get_cached_property("CinnamonVersion")
        if version is None or not version.get_string().startswith("6.6."):
            return None

        with tempfile.TemporaryDirectory(prefix="dshot-", dir=GLib.get_user_runtime_dir()) as scratch:
            paths = [os.path.join(scratch, f"{i}.png") for i in range(len(geometries))]
            targets = [[g.x, g.y, g.w, g.h, path] for g, path in zip(geometries, paths)]
            script = """
                ((targets) => {
                    const Rectangle = imports.gi.cairo.RectangleInt;
                    for (const [x, y, width, height, path] of targets) {
                        const rect = new Rectangle({x, y, width, height});
                        const [ok, captures] = global.stage.capture(false, rect);
                        if (!ok || captures.length !== 1)
                            return false;
                        const image = captures[0].image;
                        try {
                            const region = captures[0].rect;
                            if (region.x !== x || region.y !== y ||
                                region.width !== width || region.height !== height)
                                return false;
                            image.writeToPNG(path);
                        } finally {
                            image.finish();
                        }
                    }
                    return true;
                })(TARGETS)
            """
            success, result = shell.call_sync(
                "Eval", GLib.Variant("(s)", (script.replace("TARGETS", json.dumps(targets)),)),
                Gio.DBusCallFlags.NO_AUTO_START, 5000, None,
            ).unpack()
            if success and result == "true":
                return [
                    ScreenShot(i, g, opaque(cairo.ImageSurface.create_from_png(path)))
                    for i, (g, path) in enumerate(zip(geometries, paths))
                ]
    except (GLib.Error, OSError, cairo.Error):
        return None
    return None


def surface_from_pixbuf(pixbuf) -> cairo.ImageSurface:
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, pixbuf.get_width(), pixbuf.get_height())
    cr = cairo.Context(surface)
    Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
    cr.paint()
    surface.flush()
    return surface


def pixbuf_from_surface(surface: cairo.ImageSurface):
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())


def opaque(image: cairo.ImageSurface) -> cairo.ImageSurface:
    """The image as RGB24, which cairo paints fastest.

    Portal screenshots are PNG files that load with an (unused) alpha channel; painting those
    blends every pixel on each repaint. Screen pixels are opaque, so convert once up front.
    """
    if image.get_format() == cairo.FORMAT_RGB24:
        return image
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, image.get_width(), image.get_height())
    cr = cairo.Context(out)
    cr.set_source_surface(image, 0, 0)
    cr.paint()
    out.flush()
    return out


def crop(image: cairo.ImageSurface, rect: Rect) -> cairo.ImageSurface:
    """Copy of a whole-pixel area of `image` (RGB24)."""
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, int(rect.w)), max(1, int(rect.h)))
    cr = cairo.Context(out)
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_surface(image, -rect.x, -rect.y)
    cr.paint()
    out.flush()
    return out


def split_virtual_desktop(full: cairo.ImageSurface, geometries: list[Rect]) -> list[ScreenShot]:
    """Cuts a whole-desktop image into one image per monitor.

    Assumes a uniform scale across monitors; mixed per-monitor scaling may be slightly off.
    """
    full = opaque(full)
    whole = Rect(0, 0, full.get_width(), full.get_height())
    rects = crop_rects(full.get_width(), full.get_height(), geometries)
    # A single monitor is the whole image: use it as is instead of copying every pixel.
    return [ScreenShot(i, g, full if r == whole else crop(full, r))
            for i, (g, r) in enumerate(zip(geometries, rects))]


def crop_rects(width: int, height: int, geometries: list[Rect]) -> list[Rect]:
    """Pixel rectangle of each monitor inside a whole-desktop image of the given size."""
    virtual = Rect()
    for g in geometries:
        virtual = virtual.united(g)
    if virtual.w <= 0 or virtual.h <= 0:
        # No usable geometry: treat the whole image as covering each monitor rather than divide by zero.
        return [Rect(0, 0, width, height) for _ in geometries]
    sx = width / virtual.w
    sy = height / virtual.h
    return [Rect(round((g.x - virtual.x) * sx), round((g.y - virtual.y) * sy),
                 round(g.w * sx), round(g.h * sy)) for g in geometries]


def portal_screenshot(timeout: float = 60) -> cairo.ImageSurface:
    portal = "org.freedesktop.portal.Desktop"
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as exc:
        raise CaptureError("Cannot reach the desktop session bus.") from exc

    token = f"dshot{os.getpid()}_{time.monotonic_ns()}"
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
    loop = GLib.MainLoop()
    response = None
    error = None
    pending = Gio.Cancellable()

    def receive(_bus, _sender, path, _interface, _signal, parameters):
        nonlocal response
        if path == request_path:
            response = parameters.unpack()
            loop.quit()

    def opened(connection, result, *_):
        nonlocal request_path, error
        try:
            request_path, = connection.call_finish(result).unpack()
        except GLib.Error as exc:
            error = exc
            loop.quit()

    def expire(*_):
        loop.quit()
        return False

    # Subscribe first, and keep dispatching GTK events while the portal asks for consent.
    subscription = bus.signal_subscribe(
        portal, "org.freedesktop.portal.Request", "Response", None, None,
        Gio.DBusSignalFlags.NONE, receive,
    )
    timeout_ms = max(1, int(timeout * 1000))
    timer = GLib.timeout_source_new(timeout_ms)
    timer.set_callback(expire)
    timer.attach()
    try:
        options = {"handle_token": GLib.Variant("s", token), "interactive": GLib.Variant("b", False)}
        bus.call(
            portal, "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Screenshot",
            "Screenshot", GLib.Variant("(sa{sv})", ("", options)), GLib.VariantType.new("(o)"),
            Gio.DBusCallFlags.NONE, timeout_ms, pending, opened,
        )
        loop.run()
    finally:
        timer.destroy()
        bus.signal_unsubscribe(subscription)
        pending.cancel()

    if error is not None:
        raise CaptureError(f"Screenshot portal error: {error.message}") from error
    if response is None:
        raise CaptureError("The screenshot portal did not answer.")
    status, results = response
    if status != 0:
        raise CaptureError("The screenshot was cancelled or not allowed by the desktop.")
    uri = results.get("uri", "")
    path = Gio.File.new_for_uri(uri).get_path() if uri else None
    if not path:
        raise CaptureError("The screenshot portal returned an empty path.")
    # The portal writes a file just for this request (Cinnamon into ~/Pictures); we only need
    # its pixels, so always remove it afterwards, even if the read fails.
    try:
        image = cairo.ImageSurface.create_from_png(path)
    except (cairo.Error, OSError, MemoryError) as exc:
        raise CaptureError("The screenshot portal returned an unreadable image.") from exc
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return image
