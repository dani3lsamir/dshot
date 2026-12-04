"""Tests: run with `xvfb-run -a python3 -m unittest discover -s tests` (GTK needs a display)."""

import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cairo  # noqa: E402
import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

from dshot.backend import gdk_backend_override  # noqa: E402
from dshot.capture import CaptureError, ScreenShot, cinnamon_wayland_screens, crop_rects, portal_screenshot, split_virtual_desktop  # noqa: E402
from dshot.geometry import Rect  # noqa: E402
from dshot.ocr import OcrJob, clean  # noqa: E402
from dshot.overlay import PALETTE, CaptureSession, Mark, Tool, compose, copy_image_to_clipboard, copy_text_to_clipboard, selection_damage  # noqa: E402

BLUE = (0x2d / 255, 0x6c / 255, 0xdf / 255)
RED = (0xdf / 255, 0x2d / 255, 0x2d / 255)
SCREEN = Rect(0, 0, 1280, 800)


def solid(width: int, height: int, rgb, fmt=cairo.FORMAT_RGB24) -> cairo.ImageSurface:
    surface = cairo.ImageSurface(fmt, width, height)
    cr = cairo.Context(surface)
    cr.set_source_rgb(*rgb)
    cr.paint()
    surface.flush()
    return surface


def pixel(surface: cairo.ImageSurface, x: int, y: int) -> tuple[int, int, int]:
    surface.flush()
    data = surface.get_data()
    i = y * surface.get_stride() + x * 4
    b, g, r = data[i], data[i + 1], data[i + 2]  # Native-endian ARGB32/RGB24 on little-endian hosts.
    return r, g, b


def rgb255(rgb) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in rgb)


def clipboard_pixbuf():
    return Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_image()


def pixbuf_pixel(pixbuf, x: int, y: int) -> tuple[int, int, int]:
    data = pixbuf.get_pixels()
    i = y * pixbuf.get_rowstride() + x * pixbuf.get_n_channels()
    return data[i], data[i + 1], data[i + 2]


def text_image(lines, width=900, height=200) -> cairo.ImageSurface:
    surface = solid(width, height, (1, 1, 1))
    cr = cairo.Context(surface)
    cr.set_source_rgb(0, 0, 0)
    layout = PangoCairo.create_layout(cr)
    desc = Pango.FontDescription.from_string("Sans")
    desc.set_absolute_size(28 * Pango.SCALE)
    layout.set_font_description(desc)
    layout.set_text("\n".join(lines), -1)
    cr.move_to(20, 20)
    PangoCairo.show_layout(cr, layout)
    surface.flush()
    return surface


def scaled(surface: cairo.ImageSurface, width: int, height: int) -> cairo.ImageSurface:
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    cr = cairo.Context(out)
    cr.scale(width / surface.get_width(), height / surface.get_height())
    cr.set_source_surface(surface, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_BEST)
    cr.paint()
    out.flush()
    return out


def run_ocr(image) -> str:
    loop = GLib.MainLoop()
    result = {}

    def done(text):
        result["text"] = text
        loop.quit()

    def failed(message):
        result["error"] = message
        loop.quit()

    job = OcrJob(image, done, failed)
    job.start()
    GLib.timeout_add(40_000, loop.quit)
    loop.run()
    if "error" in result:
        raise AssertionError(result["error"])
    return result.get("text", "")


def pump(seconds: float = 0.3) -> None:
    loop = GLib.MainLoop()
    GLib.timeout_add(int(seconds * 1000), loop.quit)
    loop.run()


class PlatformTests(unittest.TestCase):
    def test_cinnamon_wayland_uses_xwayland(self):
        env = {"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "X-Cinnamon", "DISPLAY": ":0"}
        self.assertEqual(gdk_backend_override(env), "x11,wayland")

    def test_other_sessions_keep_gtk_default(self):
        self.assertIsNone(gdk_backend_override({"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": "X-Cinnamon",
                                                "DISPLAY": ":0"}))
        self.assertIsNone(gdk_backend_override({"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "KDE",
                                                "DISPLAY": ":0"}))
        # No XWayland, or the user chose a backend: leave it alone.
        self.assertIsNone(gdk_backend_override({"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "X-Cinnamon"}))
        self.assertIsNone(gdk_backend_override({"WAYLAND_DISPLAY": "wayland-0", "XDG_CURRENT_DESKTOP": "X-Cinnamon",
                                                "DISPLAY": ":0", "GDK_BACKEND": "wayland"}))


class CinnamonWaylandTests(unittest.TestCase):
    """Cinnamon 6.6's portal returns only the first monitor; dshot then reads each one itself."""

    def setUp(self):
        self._desktop = os.environ.get("XDG_CURRENT_DESKTOP")

    def tearDown(self):
        if self._desktop is None:
            os.environ.pop("XDG_CURRENT_DESKTOP", None)
        else:
            os.environ["XDG_CURRENT_DESKTOP"] = self._desktop

    def test_single_monitor_or_other_desktop_uses_the_portal(self):
        two = [Rect(0, 0, 1920, 1080), Rect(1920, 0, 1920, 1080)]
        os.environ["XDG_CURRENT_DESKTOP"] = "X-Cinnamon"
        self.assertIsNone(cinnamon_wayland_screens(two[:1]))
        os.environ["XDG_CURRENT_DESKTOP"] = "KDE"
        self.assertIsNone(cinnamon_wayland_screens(two))

    def test_without_cinnamon_on_the_bus_falls_back_quietly(self):
        os.environ["XDG_CURRENT_DESKTOP"] = "X-Cinnamon"
        self.assertIsNone(cinnamon_wayland_screens([Rect(0, 0, 1920, 1080), Rect(1920, 0, 1920, 1080)]))


class PortalTests(unittest.TestCase):
    def test_loads_and_removes_the_image_from_the_returned_request_handle(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "capture with spaces.png"
            solid(9, 6, BLUE).write_to_png(str(path))
            bus = Mock()
            bus.get_unique_name.return_value = ":1.42"
            returned_handle = "/org/freedesktop/portal/desktop/request/1_42/alternate"
            bus.signal_subscribe.return_value = 7
            bus.call_finish.return_value = GLib.Variant("(o)", (returned_handle,))

            def start_request(*args):
                opened = args[9]
                callback = bus.signal_subscribe.call_args.args[6]
                GLib.idle_add(opened, bus, None)
                GLib.idle_add(callback, bus, "", returned_handle, "", "Response",
                              GLib.Variant("(ua{sv})", (0, {"uri": GLib.Variant("s", path.as_uri())})))

            bus.call.side_effect = start_request
            with patch("dshot.capture.Gio.bus_get_sync", return_value=bus):
                capture = portal_screenshot(timeout=1)
            self.assertEqual((capture.get_width(), capture.get_height()), (9, 6))
            self.assertFalse(path.exists())
            bus.signal_unsubscribe.assert_called_once_with(7)

    def test_unsubscribes_after_a_timeout(self):
        bus = Mock()
        bus.get_unique_name.return_value = ":1.42"
        bus.signal_subscribe.return_value = 8
        with patch("dshot.capture.Gio.bus_get_sync", return_value=bus):
            with self.assertRaisesRegex(CaptureError, "did not answer"):
                portal_screenshot(timeout=0.01)
        bus.signal_unsubscribe.assert_called_once_with(8)


class GeometryTests(unittest.TestCase):
    def test_small_selection_change_does_not_repaint_its_interior(self):
        region = selection_damage(Rect(20, 20, 1600, 800), Rect(20, 20, 1610, 800))
        self.assertFalse(region.contains_point(800, 400))
        self.assertTrue(region.contains_point(1625, 400))
        self.assertTrue(region.contains_point(35, 35))
        area = sum(region.get_rectangle(i).width * region.get_rectangle(i).height
                   for i in range(region.num_rectangles()))
        self.assertLess(area, 1600 * 800 * 0.06)

    def test_crop_rects_side_by_side_scaled(self):
        # Two 1920x1080 logical screens captured by the portal at 2x.
        rects = crop_rects(7680, 2160, [Rect(0, 0, 1920, 1080), Rect(1920, 0, 1920, 1080)])
        self.assertEqual(rects, [Rect(0, 0, 3840, 2160), Rect(3840, 0, 3840, 2160)])

    def test_crop_rects_negative_origin(self):
        rects = crop_rects(3000, 1080, [Rect(-1080, 0, 1080, 1080), Rect(0, 0, 1920, 1080)])
        self.assertEqual(rects, [Rect(0, 0, 1080, 1080), Rect(1080, 0, 1920, 1080)])

    def test_crop_rects_empty_geometry_does_not_divide_by_zero(self):
        self.assertEqual(crop_rects(800, 600, [Rect(0, 0, 0, 0)]), [Rect(0, 0, 800, 600)])

    def test_single_screen_portal_image_is_not_copied(self):
        full = solid(2560, 1600, BLUE)
        shots = split_virtual_desktop(full, [SCREEN])
        self.assertIs(shots[0].image, full)

    def test_two_screens_are_split_from_the_portal_image(self):
        full = solid(2000, 500, BLUE)
        cr = cairo.Context(full)
        cr.set_source_rgb(*RED)
        cr.rectangle(1000, 0, 1000, 500)
        cr.fill()
        shots = split_virtual_desktop(full, [Rect(0, 0, 1000, 500), Rect(1000, 0, 1000, 500)])
        self.assertEqual(pixel(shots[0].image, 5, 5), rgb255(BLUE))
        self.assertEqual(pixel(shots[1].image, 5, 5), rgb255(RED))
        self.assertEqual((shots[1].image.get_width(), shots[1].monitor), (1000, 1))

    def test_portal_image_is_made_opaque_for_fast_painting(self):
        full = solid(1280, 800, BLUE, cairo.FORMAT_ARGB32)  # As loaded from a PNG.
        shot = split_virtual_desktop(full, [SCREEN])[0]
        self.assertEqual(shot.image.get_format(), cairo.FORMAT_RGB24)
        self.assertEqual(pixel(shot.image, 5, 5), rgb255(BLUE))

    def test_compose_crops_at_device_resolution_with_marks(self):
        # Screen shown at 400x200 logical, captured at 2x (800x400 pixels), solid blue.
        shot = solid(800, 400, (0, 0, 1))
        selection = Rect(100, 50, 100, 60)
        mark = Mark(Tool.RECTANGLE, (1, 0, 0), [(110, 60), (190, 100)])
        out = compose(shot, (400, 200), selection, [mark])
        self.assertEqual((out.get_width(), out.get_height()), (200, 120))
        # The rectangle's left edge (logical x=110) lands at pixel 20 of the crop.
        self.assertGreater(pixel(out, 20, 60)[0], 200)
        self.assertEqual(pixel(out, 100, 60), (0, 0, 255))  # Inside the rectangle: untouched.
        plain = compose(shot, (400, 200), selection, None)
        self.assertEqual(pixel(plain, 20, 60), (0, 0, 255))

    def test_rect_helpers(self):
        self.assertEqual(Rect.from_points((50, 80), (10, 20)), Rect(10, 20, 40, 60))
        self.assertEqual(Rect(0, 0, 10, 10).intersected(Rect(20, 20, 5, 5)), Rect())
        self.assertEqual(Rect().united(Rect(1, 2, 3, 4)), Rect(1, 2, 3, 4))
        self.assertEqual(Rect(0.5, 0.5, 10, 10).aligned(), Rect(0, 0, 11, 11))


class OcrTests(unittest.TestCase):
    def test_english_and_spanish(self):
        text = run_ocr(text_image(["The quick brown fox jumps", "Hola, ¿cómo estás? Año señal"]))
        for word in ("quick", "brown", "fox", "Hola", "cómo", "Año", "señal"):
            self.assertIn(word, text)

    def test_small_capture_is_upscaled(self):
        image = scaled(text_image(["Small text 2026"], width=300, height=60), 150, 30)
        self.assertIn("2026", run_ocr(image))

    def test_clean(self):
        self.assertEqual(clean("a  \n\n\n\nb\f"), "a\n\nb")


class ClipboardTests(unittest.TestCase):
    def test_wayland_image_is_offered_as_png(self):
        with patch("dshot.overlay.wayland_clipboard_helper", return_value="/bin/wl-copy"), \
             patch("dshot.overlay.copy_wayland") as copy:
            copy_image_to_clipboard(solid(12, 6, BLUE))
        helper, data, mime_type = copy.call_args.args
        self.assertEqual(helper, "/bin/wl-copy")
        self.assertEqual(mime_type, "image/png")
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_wayland_ocr_text_is_offered_as_utf8(self):
        with patch("dshot.overlay.wayland_clipboard_helper", return_value="/bin/wl-copy"), \
             patch("dshot.overlay.copy_wayland") as copy:
            copy_text_to_clipboard("Año señal")
        copy.assert_called_once_with("/bin/wl-copy", "Año señal".encode(), "text/plain;charset=utf-8")


class OverlayTests(unittest.TestCase):
    def make_session(self, *colors):
        shots = [ScreenShot(i, SCREEN, solid(int(SCREEN.w), int(SCREEN.h), c)) for i, c in enumerate(colors or [BLUE])]
        return CaptureSession(shots)

    def test_selection_toolbar_and_undo(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(100, 100, 300, 200)
        overlay.set_tool(Tool.RECTANGLE)
        overlay.place_toolbar()
        self.assertTrue(overlay.toolbar.get_visible())
        self.assertTrue(overlay.toolbar.mode_buttons[Tool.RECTANGLE].get_active())
        self.assertFalse(overlay.toolbar.mode_buttons[Tool.ARROW].get_active())
        # Toolbar sits just below the selection.
        self.assertEqual((overlay.toolbar.get_margin_start(), overlay.toolbar.get_margin_top()), (100, 309))
        overlay.marks.append(Mark(Tool.ARROW, PALETTE[0], [(120, 120), (300, 250)]))
        overlay.undo()
        self.assertEqual(overlay.marks, [])
        session.close()

    def test_toolbar_buttons_switch_tools(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(100, 100, 300, 200)
        overlay.set_tool(Tool.RECTANGLE)
        overlay.toolbar.mode_buttons[Tool.PEN].clicked()
        self.assertIs(overlay.tool, Tool.PEN)
        self.assertFalse(overlay.toolbar.mode_buttons[Tool.RECTANGLE].get_active())
        overlay.toolbar.mode_buttons[Tool.PEN].clicked()  # Clicking the active tool keeps it.
        self.assertIs(overlay.tool, Tool.PEN)
        self.assertTrue(overlay.toolbar.mode_buttons[Tool.PEN].get_active())
        session.close()

    def test_selecting_on_another_monitor_clears_the_first(self):
        session = self.make_session(BLUE, RED)
        first, second = session.overlays
        first.selection = Rect(10, 10, 200, 100)
        first.set_tool(Tool.RECTANGLE)
        first.marks.append(Mark(Tool.RECTANGLE, PALETTE[0], [(20, 20), (60, 60)]))
        second.press(50, 50, 1)
        self.assertTrue(first.selection.is_empty())
        self.assertEqual(first.marks, [])
        self.assertIs(first.tool, Tool.SELECT)
        # The export comes from the monitor that holds the selection.
        second.selection = Rect(0, 0, 40, 30)
        second.set_tool(Tool.RECTANGLE)
        second.copy_image()
        self.assertEqual(pixbuf_pixel(clipboard_pixbuf(), 5, 5), rgb255(RED))
        self.assertEqual(session.overlays, [])  # Closing one overlay ends the capture on every monitor.

    def test_right_click_clears_selection_then_closes(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(50, 50, 200, 100)
        overlay.set_tool(Tool.RECTANGLE)
        overlay.press(100, 100, 3)  # First right click clears the region.
        self.assertTrue(overlay.selection.is_empty())
        self.assertIs(overlay.tool, Tool.SELECT)
        overlay.press(100, 100, 3)  # With no region, the next one closes the capture.
        self.assertEqual(session.overlays, [])

    def test_drag_selects_then_draws_inside(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.press(100, 100, 1)
        overlay.motion(300, 250)
        overlay.release(300, 250, 1)
        self.assertEqual(overlay.selection, Rect(100, 100, 200, 150))
        self.assertIs(overlay.tool, Tool.RECTANGLE)
        self.assertTrue(overlay.toolbar.get_visible())
        # Dragging inside the selection now draws a rectangle, clamped to the selection.
        overlay.press(120, 120, 1)
        overlay.motion(400, 400)
        overlay.release(400, 400, 1)
        self.assertEqual(overlay.marks[0].points, [(120, 120), (300, 250)])
        session.close()

    def test_tiny_drag_is_not_a_selection(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.press(100, 100, 1)
        overlay.motion(103, 103)
        overlay.release(103, 103, 1)
        self.assertTrue(overlay.selection.is_empty())
        self.assertIs(overlay.tool, Tool.SELECT)
        session.close()

    def test_resize_handle_adjusts_selection(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(100, 100, 200, 150)
        overlay.set_tool(Tool.RECTANGLE)
        # Grab the SE handle at (300, 250) and drag it to (350, 280).
        overlay.press(300, 250, 1)
        self.assertEqual(overlay._resize_handle, 4)
        overlay.motion(350, 280)
        overlay.release(350, 280, 1)
        self.assertEqual(overlay.selection, Rect(100, 100, 250, 180))
        self.assertEqual(overlay._resize_handle, -1)
        session.close()

    def test_drag_repaints_only_around_the_selection(self):
        session = self.make_session()
        overlay = session.overlays[0]
        areas = []
        overlay.area.queue_draw_region = areas.append
        overlay.press(100, 100, 1)
        areas.clear()
        overlay.motion(200, 150)
        overlay.motion(180, 170)
        self.assertTrue(areas[-1].contains_point(195, 125))
        self.assertFalse(areas[-1].contains_point(150, 140))
        overlay.release(180, 170, 1)
        self.assertEqual(overlay.selection, Rect(100, 100, 80, 70))
        session.close()

    def test_typing_text_with_accents_and_escape(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(50, 50, 400, 200)
        overlay.set_tool(Tool.TEXT)
        overlay.press(60, 60, 1)
        for keyval, text in ((Gdk.KEY_aacute, None), (Gdk.KEY_ntilde, None), (Gdk.KEY_Return, None),
                             (Gdk.KEY_b, "b"), (Gdk.KEY_x, "x"), (Gdk.KEY_BackSpace, None)):
            overlay.key(keyval, text=text)
        overlay.key(Gdk.KEY_Escape)  # First Esc finishes the text...
        self.assertEqual(overlay.marks[0].text, "áñ\nb")
        self.assertEqual(len(session.overlays), 1)
        overlay.key(Gdk.KEY_Escape)  # ...the next one closes the capture.
        self.assertEqual(session.overlays, [])

    def test_ctrl_z_undoes_and_ctrl_c_copies(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(10, 10, 100, 80)
        overlay.set_tool(Tool.RECTANGLE)
        overlay.marks.append(Mark(Tool.PEN, PALETTE[0], [(20, 20), (40, 40)]))
        overlay.key(Gdk.KEY_z, ctrl=True)
        self.assertEqual(overlay.marks, [])
        overlay.key(Gdk.KEY_C, ctrl=True)  # Caps Lock on: still copies.
        copied = clipboard_pixbuf()
        self.assertEqual((copied.get_width(), copied.get_height()), (100, 80))
        self.assertEqual(session.overlays, [])

    def test_text_commit_and_copy(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(50, 50, 400, 200)
        overlay.set_tool(Tool.TEXT)
        overlay.begin_text((60, 60))
        overlay._editing.text = "Hola\nworld  "
        overlay.next_color()
        overlay.copy_image()  # Commits the text, copies, closes.
        self.assertEqual(overlay.marks[0].text, "Hola\nworld")
        self.assertEqual(overlay.marks[0].color, PALETTE[1])
        copied = clipboard_pixbuf()
        self.assertEqual((copied.get_width(), copied.get_height()), (400, 200))

    def test_paint_dims_outside_and_keeps_selection_bright(self):
        session = self.make_session()
        overlay = session.overlays[0]
        overlay.selection = Rect(100, 100, 300, 200)
        overlay.set_tool(Tool.RECTANGLE)
        overlay.marks += [Mark(Tool.ARROW, PALETTE[0], [(120, 120), (300, 250)]),
                          Mark(Tool.PEN, PALETTE[2], [(150, 150)]),
                          Mark(Tool.TEXT, PALETTE[3], [(200, 200)], "Hola")]
        overlay.begin_text((130, 260))
        overlay._editing.text = "año"
        target = cairo.ImageSurface(cairo.FORMAT_RGB24, int(SCREEN.w), int(SCREEN.h))
        overlay.paint(cairo.Context(target))
        self.assertEqual(pixel(target, 390, 190), rgb255(BLUE))  # Inside, away from marks: untouched.
        dimmed = pixel(target, 600, 600)
        self.assertLess(dimmed[2], rgb255(BLUE)[2] - 50)  # Outside: darkened.
        self.assertEqual(pixel(target, 100, 100), (255, 255, 255))  # White border corner.
        session.close()

    def test_wayland_map_event_does_not_request_focus_again(self):
        session = object.__new__(CaptureSession)
        session._keyboard_owner = overlay = Mock()
        session._try_grab = Mock()
        overlay.get_window.return_value.get_display.return_value.__gtype__ = Mock(name="display type")
        overlay.get_window.return_value.get_display.return_value.__gtype__.name = "GdkWaylandDisplay"
        session.on_overlay_mapped(overlay)
        overlay.present.assert_not_called()
        overlay.present_with_time.assert_not_called()
        session._try_grab.assert_not_called()

    def test_show_maps_windows_and_takes_the_keyboard(self):
        session = self.make_session()
        session.show()
        overlay = session.overlays[0]
        x11 = Gdk.Display.get_default().__gtype__.name == "GdkX11Display"
        for _ in range(20):
            if overlay.get_mapped() and (session._grabbed or not x11):
                break
            pump(0.1)
        self.assertTrue(overlay.get_mapped())
        self.assertEqual(session._grabbed, x11)
        session.close()
        pump(0.1)


class SingleInstanceTests(unittest.TestCase):
    def test_stale_socket_is_replaced_but_live_one_is_kept(self):
        from dshot.app import listen
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dshot.sock")
            stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            stale.bind(path)
            stale.close()  # Leaves the socket file behind, as after a crash.
            server = listen(path)
            self.assertIsNotNone(server)
            self.assertIsNone(listen(path))  # A live instance is never taken over.
            server.close()


if __name__ == "__main__":
    unittest.main()
