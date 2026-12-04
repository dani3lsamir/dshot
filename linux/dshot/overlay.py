"""The capture UI: a frozen screenshot per monitor, Lightshot-style selection, toolbar and annotations.

Annotations are stored in logical (widget) coordinates and drawn by one function, both on screen
and into the exported image, so what you see is exactly what gets copied or saved.
"""

import io
import math
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from pathlib import Path
from typing import Callable

import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo  # noqa: E402

from dshot import icons  # noqa: E402
from dshot.capture import ScreenShot, crop, is_wayland_session, pixbuf_from_surface  # noqa: E402
from dshot.geometry import Rect  # noqa: E402
from dshot.ocr import OcrJob  # noqa: E402

Point = tuple[float, float]
Color = tuple[float, float, float]


class Tool(Enum):
    SELECT = auto()
    RECTANGLE = auto()
    ARROW = auto()
    PEN = auto()
    TEXT = auto()


def _hex(value: str) -> Color:
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


PALETTE: list[Color] = [_hex("#ff0000"), _hex("#1e90ff"), _hex("#32cd32"), _hex("#ffff00"), _hex("#ffffff")]
STROKE_WIDTH = 2.5
TEXT_PIXEL_SIZE = 20
DIM_ALPHA = 110 / 255
MIN_SELECTION = 6


@dataclass
class Mark:
    tool: Tool
    color: Color
    points: list[Point] = field(default_factory=list)
    text: str = ""


# ----- text -----
_measure_context: Pango.Context | None = None


def _font(pixel_size: int, bold: bool = True) -> Pango.FontDescription:
    desc = Pango.FontDescription.from_string("Sans Bold" if bold else "Sans")
    desc.set_absolute_size(pixel_size * Pango.SCALE)
    return desc


def text_layout(text: str, cr: cairo.Context | None = None, pixel_size: int = TEXT_PIXEL_SIZE) -> Pango.Layout:
    global _measure_context
    if cr is not None:
        layout = PangoCairo.create_layout(cr)
    else:
        if _measure_context is None:
            _measure_context = PangoCairo.FontMap.get_default().create_context()
        layout = Pango.Layout.new(_measure_context)
    layout.set_font_description(_font(pixel_size))
    layout.set_text(text, -1)
    return layout


def text_bounds(mark: Mark) -> Rect:
    width, height = text_layout(mark.text).get_pixel_size()
    x, y = mark.points[0]
    return Rect(x, y, max(width, 8), height)


# ----- drawing -----
def draw_mark(cr: cairo.Context, mark: Mark) -> None:
    cr.save()
    cr.set_source_rgb(*mark.color)
    cr.set_line_width(STROKE_WIDTH)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    if mark.tool is Tool.RECTANGLE and len(mark.points) >= 2:
        r = Rect.from_points(mark.points[0], mark.points[-1])
        cr.rectangle(r.x, r.y, r.w, r.h)
        cr.stroke()
    elif mark.tool is Tool.ARROW and len(mark.points) >= 2:
        (x0, y0), (x1, y1) = mark.points[0], mark.points[-1]
        if math.hypot(x1 - x0, y1 - y0) >= 4:
            # Stop the shaft inside the head so the tip stays sharp.
            angle = math.atan2(y1 - y0, x1 - x0)
            head, wing = 14.0, 0.45
            cr.move_to(x0, y0)
            cr.line_to(x1 - head * 0.8 * math.cos(angle), y1 - head * 0.8 * math.sin(angle))
            cr.stroke()
            cr.move_to(x1, y1)
            cr.line_to(x1 - head * math.cos(angle - wing), y1 - head * math.sin(angle - wing))
            cr.line_to(x1 - head * math.cos(angle + wing), y1 - head * math.sin(angle + wing))
            cr.close_path()
            cr.fill()
    elif mark.tool is Tool.PEN and mark.points:
        if len(mark.points) == 1:
            cr.arc(mark.points[0][0], mark.points[0][1], STROKE_WIDTH / 2, 0, 2 * math.pi)
            cr.fill()
        else:
            cr.move_to(*mark.points[0])
            for p in mark.points[1:]:
                cr.line_to(*p)
            cr.stroke()
    elif mark.tool is Tool.TEXT and mark.text:
        cr.move_to(*mark.points[0])
        PangoCairo.show_layout(cr, text_layout(mark.text, cr))
    cr.restore()


def selection_damage(previous: Rect, current: Rect) -> cairo.Region:
    """Invalidate changed shading, borders, handles and the size badge."""
    def region(rect: Rect) -> cairo.Region:
        if rect.is_empty():
            return cairo.Region()
        return cairo.Region(cairo.RectangleInt(*map(int, (rect.x, rect.y, rect.w, rect.h))))

    if previous == current:
        return cairo.Region()
    previous, current = previous.aligned(), current.aligned()
    damage = region(previous)
    damage.xor(region(current))
    for rect in (previous, current):
        if rect.is_empty():
            continue
        border = region(rect.adjusted(-5, -5, 5, 5))
        border.subtract(region(rect.adjusted(5, 5, -5, -5)))
        damage.union(border)
        damage.union(region(Rect(rect.x + 5, rect.y + 5, 148, 24).intersected(rect)))
    return damage


def compose(image: cairo.ImageSurface, view_size: tuple[float, float], selection: Rect,
            marks: list[Mark] | None) -> cairo.ImageSurface:
    """Crops the selection out of the screenshot at full resolution and paints the annotations on it."""
    sx = image.get_width() / view_size[0]
    sy = image.get_height() / view_size[1]
    area = Rect(round(selection.x * sx), round(selection.y * sy),
                max(1, round(selection.w * sx)), max(1, round(selection.h * sy)))
    area = area.intersected(Rect(0, 0, image.get_width(), image.get_height()))
    out = crop(image, area)
    if marks:
        cr = cairo.Context(out)
        cr.translate(-area.x, -area.y)
        cr.scale(sx, sy)
        cr.rectangle(selection.x, selection.y, selection.w, selection.h)
        cr.clip()
        for mark in marks:
            draw_mark(cr, mark)
        out.flush()
    return out


class ClipboardError(Exception):
    pass


def wayland_clipboard_helper() -> str | None:
    if is_wayland_session():
        return shutil.which("wl-copy")
    return None


def copy_wayland(helper: str, data: bytes, mime_type: str) -> None:
    command = [helper, "--type", mime_type]
    runtime = GLib.get_user_runtime_dir()
    if os.path.exists(os.path.join(runtime, "systemd", "private")) and shutil.which("systemd-run"):
        # A shortcut may launch DShot in a systemd service. The clipboard owner
        # must live outside that service so it can keep serving data after exit.
        command = ["systemd-run", "--user", "--scope", "--quiet", *command]
    try:
        subprocess.run(command, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ClipboardError("Could not copy to the Wayland clipboard.") from exc


def copy_image_to_clipboard(image: cairo.ImageSurface) -> None:
    helper = wayland_clipboard_helper()
    if helper:
        image_data = io.BytesIO()
        image.write_to_png(image_data)
        copy_wayland(helper, image_data.getvalue(), "image/png")
        return
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clipboard.set_image(pixbuf_from_surface(image))
    clipboard.store()


def copy_text_to_clipboard(text: str) -> None:
    helper = wayland_clipboard_helper()
    if helper:
        copy_wayland(helper, text.encode("utf-8"), "text/plain;charset=utf-8")
        return
    clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    clipboard.set_text(text, -1)
    clipboard.store()


# ----- toolbar -----
_CSS = b"""
#dshot-toolbar { background-color: #1f222a; border: 1px solid #5a6069; border-radius: 7px; padding: 3px; }
#dshot-toolbar button { background: transparent; background-image: none; border: none; box-shadow: none;
    outline: none; border-radius: 5px; padding: 0; margin: 0; min-width: 30px; min-height: 30px;
    -gtk-icon-shadow: none; text-shadow: none; }
#dshot-toolbar button:hover { background-color: #3a3f49; }
#dshot-toolbar button:checked { background-color: #3a6cd6; }
#dshot-toolbar button.close:hover { background-color: #b8373b; }
#dshot-toolbar .separator-line { background-color: #4a505a; min-width: 1px; min-height: 18px; }
"""
_css_installed = False


def _install_css() -> None:
    global _css_installed
    screen = Gdk.Screen.get_default()
    if _css_installed or screen is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS)
    Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_installed = True


class Toolbar(Gtk.Box):
    def __init__(self, overlay: "OverlayWindow"):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        _install_css()
        self.overlay = overlay
        self.set_name("dshot-toolbar")
        self.set_halign(Gtk.Align.START)
        self.set_valign(Gtk.Align.START)
        self.set_no_show_all(True)  # Shown only once a region is selected.
        self._updating = False
        self.mode_buttons: dict[Tool, Gtk.ToggleButton] = {}
        for tool, icon, tip in ((Tool.RECTANGLE, icons.RECTANGLE, "Rectangle"), (Tool.ARROW, icons.ARROW, "Arrow"),
                                (Tool.PEN, icons.PEN, "Pen"), (Tool.TEXT, icons.TEXT, "Text")):
            button = self._add(Gtk.ToggleButton(), icons.stroke_icon(icon), tip)
            button.connect("toggled", self._on_mode, tool)
            self.mode_buttons[tool] = button
        self.color_button = self._button(icons.color_icon(overlay.color), "Color", overlay.next_color)
        self._separator()
        self._button(icons.stroke_icon(icons.UNDO), "Undo (Ctrl+Z)", overlay.undo)
        self._separator()
        self._button(icons.stroke_icon(icons.OCR), "Copy text - OCR (English/Spanish)", overlay.extract_text)
        self._button(icons.stroke_icon(icons.COPY), "Copy image (Ctrl+C)", overlay.copy_image)
        self._button(icons.stroke_icon(icons.SAVE), "Save as PNG (Ctrl+S)", overlay.save_image)
        self._separator()
        close = self._button(icons.stroke_icon(icons.CLOSE), "Close (Esc)", overlay.session.close)
        close.get_style_context().add_class("close")  # Red hover, like the Windows build.

    def _add(self, button: Gtk.Button, surface: cairo.ImageSurface, tip: str) -> Gtk.Button:
        button.add(Gtk.Image.new_from_surface(surface))
        button.set_tooltip_text(tip)
        button.set_relief(Gtk.ReliefStyle.NONE)
        button.set_can_focus(False)
        button.set_focus_on_click(False)
        button.set_size_request(30, 30)
        self.pack_start(button, False, False, 0)
        button.show_all()
        return button

    def _button(self, surface: cairo.ImageSurface, tip: str, action: Callable[[], None]) -> Gtk.Button:
        button = self._add(Gtk.Button(), surface, tip)
        button.connect("clicked", lambda _b: action())
        return button

    def _separator(self) -> None:
        line = Gtk.Box()
        line.get_style_context().add_class("separator-line")
        line.set_size_request(1, 18)
        line.set_valign(Gtk.Align.CENTER)
        line.set_margin_start(3)
        line.set_margin_end(3)
        self.pack_start(line, False, False, 0)
        line.show()

    def set_color(self, rgb: Color) -> None:
        image = self.color_button.get_child()
        image.set_from_surface(icons.color_icon(rgb))

    def set_mode(self, tool: Tool) -> None:
        self._updating = True
        for t, button in self.mode_buttons.items():
            button.set_active(t is tool)
        self._updating = False

    def _on_mode(self, _button: Gtk.ToggleButton, tool: Tool) -> None:
        if not self._updating:
            self.overlay.set_tool(tool)

    def natural_size(self) -> tuple[int, int]:
        _, natural = self.get_preferred_size()
        return natural.width, natural.height


# ----- overlay -----
class OverlayWindow(Gtk.Window):
    def __init__(self, session: "CaptureSession", shot: ScreenShot):
        super().__init__(type=Gtk.WindowType.TOPLEVEL, title="dshot")
        self.session = session
        self.shot = shot
        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        g = shot.geometry
        self.set_default_size(int(g.w), int(g.h))
        self.move(int(g.x), int(g.y))

        self.area = Gtk.DrawingArea()
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                             | Gdk.EventMask.POINTER_MOTION_MASK)
        self.area.connect("draw", self._on_draw)
        self.area.connect("button-press-event", self._on_button_press)
        self.area.connect("button-release-event", self._on_button_release)
        self.area.connect("motion-notify-event", self._on_motion)
        layer = Gtk.Overlay()
        layer.add(self.area)

        self.tool = Tool.SELECT
        self.color_index = 0
        self.selection = Rect()
        self.marks: list[Mark] = []
        self._drag_start: Point | None = None
        self._active: Mark | None = None
        self._editing: Mark | None = None
        self._busy = False
        self._resize_handle = -1       # 0..7 while dragging a resize handle, else -1.
        self._resize_origin = Rect()
        self._ocr_job: OcrJob | None = None
        self._cursor_name = "crosshair"

        self.toolbar = Toolbar(self)
        layer.add_overlay(self.toolbar)
        self.add(layer)

        # Input method: typed text, including accents from dead keys (á, ñ, ü...).
        self.im = Gtk.IMMulticontext()
        self.im.connect("commit", self._on_im_commit)
        self.connect("realize", self._on_realize)
        self.connect("map-event", lambda *_: self.session.on_overlay_mapped(self))
        self.connect("key-press-event", self._on_key_press)
        self.connect("delete-event", self._on_delete)

    # ----- state -----
    @property
    def color(self) -> Color:
        return PALETTE[self.color_index]

    @property
    def has_selection(self) -> bool:
        return self.tool is not Tool.SELECT

    def view_size(self) -> tuple[float, float]:
        """Logical size the screenshot is shown at: the window's real size once it has one."""
        w, h = self.area.get_allocated_width(), self.area.get_allocated_height()
        if w > 1 and h > 1:
            return float(w), float(h)
        return self.shot.geometry.w, self.shot.geometry.h

    def set_tool(self, tool: Tool) -> None:
        self.commit_text()
        self.tool = tool
        if tool in self.toolbar.mode_buttons:
            self.toolbar.set_mode(tool)

    def next_color(self) -> None:
        self.color_index = (self.color_index + 1) % len(PALETTE)
        self.toolbar.set_color(self.color)
        if self._editing:
            self._editing.color = self.color
            self.area.queue_draw()

    def clear_selection(self) -> None:
        self.commit_text()
        self.tool = Tool.SELECT
        self.selection = Rect()
        self.marks.clear()
        self.toolbar.hide()
        self.area.queue_draw()

    def undo(self) -> None:
        if self._editing:
            return
        if self.marks:
            self.marks.pop()
            self.area.queue_draw()

    # ----- text -----
    def begin_text(self, pos: Point) -> None:
        self._editing = Mark(Tool.TEXT, self.color, [pos], "")
        self.im.reset()
        self.im.focus_in()
        self.area.queue_draw()

    def commit_text(self) -> None:
        if self._editing is None:
            return
        mark, self._editing = self._editing, None
        self.im.focus_out()
        if mark.text.strip():
            mark.text = mark.text.rstrip()
            self.marks.append(mark)
        self.area.queue_draw()

    def _on_im_commit(self, _im, text: str) -> None:
        if self._editing is not None and text.isprintable():
            self._editing.text += text
            self.area.queue_draw()

    # ----- painting -----
    def _on_draw(self, _area, cr: cairo.Context) -> bool:
        self.paint(cr)
        return False

    def paint(self, cr: cairo.Context) -> None:
        vw, vh = self.view_size()
        image = self.shot.image
        sx = image.get_width() / vw
        sy = image.get_height() / vh
        # GTK already clips to the dirty area, so this blits only what changed.
        cr.save()
        cr.scale(1 / sx, 1 / sy)
        cr.set_source_surface(image, 0, 0)
        scale = self.get_scale_factor()
        exact = abs(sx - scale) < 1e-6 and abs(sy - scale) < 1e-6  # One image pixel per screen pixel.
        cr.get_source().set_filter(cairo.FILTER_FAST if exact else cairo.FILTER_GOOD)
        cr.paint()
        cr.restore()

        sel = self.selection
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(0, 0, vw, vh)
        if not sel.is_empty():
            cr.rectangle(sel.x, sel.y, sel.w, sel.h)
        cr.set_source_rgba(0, 0, 0, DIM_ALPHA)
        cr.fill()
        cr.set_fill_rule(cairo.FILL_RULE_WINDING)
        if sel.is_empty():
            return

        cr.save()
        cr.rectangle(sel.x, sel.y, sel.w, sel.h)
        cr.clip()
        for mark in self.marks + ([self._active] if self._active else []):
            draw_mark(cr, mark)
        if self._editing:
            draw_mark(cr, self._editing)
        cr.restore()

        # Lightshot-style border: white outer line, dark inner line, readable on any content.
        cr.set_line_width(1)
        outer = sel.aligned()
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(outer.x + 0.5, outer.y + 0.5, outer.w - 1, outer.h - 1)
        cr.stroke()
        cr.set_source_rgba(0, 0, 0, 140 / 255)
        cr.rectangle(outer.x + 1.5, outer.y + 1.5, outer.w - 3, outer.h - 3)
        cr.stroke()

        # Size badge (W × H in captured pixels) inside the selection, like the Windows build.
        if sel.w >= 70 and sel.h >= 28:
            label = f"{max(1, round(sel.w * sx))} × {max(1, round(sel.h * sy))}"
            layout = text_layout(label, cr, pixel_size=11)
            tw, th = layout.get_pixel_size()
            bx, by, bw, bh = sel.x + 6, sel.y + 6, tw + 12, th + 4
            _rounded_rect(cr, bx + 0.5, by + 0.5, bw, bh, 4)
            cr.set_source_rgba(24 / 255, 27 / 255, 34 / 255, 205 / 255)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 140 / 255)
            cr.stroke()
            cr.set_source_rgb(1, 1, 1)
            cr.move_to(bx + 0.5 + (bw - tw) / 2, by + 0.5 + (bh - th) / 2)
            PangoCairo.show_layout(cr, layout)

        # Eight resize handles once a region exists (not while still rubber-banding the first drag).
        if self.has_selection:
            for x, y in self._handle_centers():
                cr.rectangle(round(x) - 3, round(y) - 3, 7, 7)
                cr.set_source_rgb(1, 1, 1)
                cr.fill_preserve()
                cr.set_source_rgba(0, 0, 0, 200 / 255)
                cr.stroke()

        if self._editing:
            # Dashed box and caret around the text being typed; two tones stay visible on any content.
            b = text_bounds(self._editing).adjusted(-3, -2, 3, 2)
            cr.rectangle(b.x, b.y, b.w, b.h)
            cr.set_source_rgba(1, 1, 1, 190 / 255)
            cr.stroke_preserve()
            cr.set_dash([4, 2])
            cr.set_source_rgba(0, 0, 0, 170 / 255)
            cr.stroke()
            cr.set_dash([])
            layout = text_layout(self._editing.text)
            caret = layout.index_to_pos(len(self._editing.text.encode()))
            ox, oy = self._editing.points[0]
            cx = ox + caret.x / Pango.SCALE + 1
            cy = oy + caret.y / Pango.SCALE
            cr.set_source_rgb(*self._editing.color)
            cr.set_line_width(1.5)
            cr.move_to(cx, cy + 2)
            cr.line_to(cx, cy + caret.height / Pango.SCALE - 2)
            cr.stroke()

    def queue_area(self, area: Rect) -> None:
        self.area.queue_draw_area(int(area.x), int(area.y), int(area.w), int(area.h))

    def update_selection(self, previous: Rect) -> None:
        damage = selection_damage(previous, self.selection)
        if not damage.is_empty():
            self.area.queue_draw_region(damage)

    def update_area(self, area: Rect) -> None:
        """Repaints only around `area` (plus the selection border), not the whole screen, while dragging."""
        self.queue_area(area.aligned().adjusted(-2, -2, 2, 2))

    # ----- resize handles -----
    def _handle_centers(self) -> list[Point]:
        """Centers of the 8 handles: NW, N, NE, E, SE, S, SW, W."""
        r = self.selection
        mx, my = r.x + r.w / 2, r.y + r.h / 2
        return [(r.x, r.y), (mx, r.y), (r.right, r.y), (r.right, my),
                (r.right, r.bottom), (mx, r.bottom), (r.x, r.bottom), (r.x, my)]

    def _hit_handle(self, pos: Point) -> int:
        if not self.has_selection or self.selection.is_empty():
            return -1
        for i, (x, y) in enumerate(self._handle_centers()):
            if abs(pos[0] - x) <= 7 and abs(pos[1] - y) <= 7:
                return i
        return -1

    @staticmethod
    def _handle_cursor(handle: int) -> str:
        return {0: "nwse-resize", 4: "nwse-resize", 2: "nesw-resize", 6: "nesw-resize",
                1: "ns-resize", 5: "ns-resize", 3: "ew-resize", 7: "ew-resize"}.get(handle, "crosshair")

    def set_cursor(self, name: str) -> None:
        if name == self._cursor_name:
            return
        self._cursor_name = name
        self._apply_cursor()

    def _apply_cursor(self) -> None:
        window = self.area.get_window()
        if window is not None:
            window.set_cursor(Gdk.Cursor.new_from_name(window.get_display(), self._cursor_name))

    # ----- mouse -----
    def _on_button_press(self, _area, event) -> bool:
        if event.type == Gdk.EventType.BUTTON_PRESS:  # Ignore the extra double/triple-click events.
            self.press(event.x, event.y, event.button)
        return True

    def _on_motion(self, _area, event) -> bool:
        self.motion(event.x, event.y)
        return True

    def _on_button_release(self, _area, event) -> bool:
        self.release(event.x, event.y, event.button)
        return True

    def press(self, x: float, y: float, button: int) -> None:
        if self._busy:
            return
        # Right click clears the selection, or closes the capture if there is none (Lightshot-style).
        if button == 3:
            if self._editing:
                self.commit_text()
            elif self.has_selection:
                self.clear_selection()
            else:
                self.session.close()
            return
        if button != 1:
            return
        pos = (x, y)
        # Clicking anywhere outside the text being typed finishes it, as in Lightshot.
        self.commit_text()
        if self.has_selection:
            handle = self._hit_handle(pos)
            if handle >= 0:  # Grab a handle to resize the existing region.
                self._resize_handle = handle
                self._resize_origin = self.selection
                self._drag_start = pos
                self.toolbar.hide()
                return
        if self.tool is Tool.SELECT:
            self.session.start_selection(self)
            self._drag_start = pos
            self.selection = Rect(x, y, 0, 0)
            self.toolbar.hide()
            self.area.queue_draw()
            return
        if not self.selection.contains(pos):
            return
        if self.tool is Tool.TEXT:
            self.begin_text(pos)
            return
        self._drag_start = pos
        self._active = Mark(self.tool, self.color, [pos, pos] if self.tool is not Tool.PEN else [pos])

    def motion(self, x: float, y: float) -> None:
        pos = (x, y)
        if self._drag_start is None:
            # Idle: hint the cursor (resize over a handle, I-beam for text, else crosshair).
            if not self._busy:
                handle = self._hit_handle(pos)
                if handle >= 0:
                    self.set_cursor(self._handle_cursor(handle))
                elif self.tool is Tool.TEXT and self.selection.contains(pos):
                    self.set_cursor("text")
                else:
                    self.set_cursor("crosshair")
            return
        vw, vh = self.view_size()
        if self._resize_handle >= 0:
            previous = self.selection
            px = min(max(x, 0.0), vw)
            py = min(max(y, 0.0), vh)
            o = self._resize_origin
            left, top, right, bottom = o.x, o.y, o.right, o.bottom
            if self._resize_handle in (0, 6, 7):
                left = min(px, right - MIN_SELECTION)
            if self._resize_handle in (2, 3, 4):
                right = max(px, left + MIN_SELECTION)
            if self._resize_handle in (0, 1, 2):
                top = min(py, bottom - MIN_SELECTION)
            if self._resize_handle in (4, 5, 6):
                bottom = max(py, top + MIN_SELECTION)
            self.selection = Rect(left, top, right - left, bottom - top)
            self.update_selection(previous)
            return
        if self.tool is Tool.SELECT:
            previous = self.selection
            self.selection = Rect.from_points(self._drag_start, pos).intersected(Rect(0, 0, vw, vh))
            self.update_selection(previous)
        elif self._active:
            s = self.selection
            pos = (min(max(x, s.x), s.right), min(max(y, s.y), s.bottom))
            last = self._active.points[-1]
            if self._active.tool is Tool.PEN:
                if math.hypot(pos[0] - last[0], pos[1] - last[1]) >= 1.5:
                    self._active.points.append(pos)
                    self.update_area(Rect.from_points(last, pos).adjusted(-4, -4, 4, 4))
            elif pos != last:
                start = self._active.points[0]
                previous = Rect.from_points(start, last).adjusted(-16, -16, 16, 16)
                current = Rect.from_points(start, pos).adjusted(-16, -16, 16, 16)
                self._active.points[-1] = pos
                self.update_area(previous.united(current))

    def release(self, x: float, y: float, button: int) -> None:
        if self._drag_start is None or button != 1:
            return
        self.motion(x, y)
        self._drag_start = None
        if self._resize_handle >= 0:
            self._resize_handle = -1
            self.place_toolbar()
            self.area.queue_draw()
            return
        if self.tool is Tool.SELECT:
            if self.selection.w < MIN_SELECTION or self.selection.h < MIN_SELECTION:
                self.selection = Rect()
                self.area.queue_draw()
                return
            self.set_tool(Tool.RECTANGLE)  # Once a region is chosen, dragging inside it draws.
            self.place_toolbar()
        elif self._active:
            self.marks.append(self._active)
            self._active = None
        self.area.queue_draw()

    def place_toolbar(self) -> None:
        bw, bh = self.toolbar.natural_size()
        vw, vh = self.view_size()
        s = self.selection
        x = min(max(s.x, 0), max(0, vw - bw))
        y = s.bottom + 9
        if y + bh > vh:
            y = s.y - bh - 9
        if y < 0:  # No room above or below: put it inside the selection.
            y = s.bottom - bh - 9
        self.toolbar.set_margin_start(round(x))
        self.toolbar.set_margin_top(round(max(0, y)))
        self.toolbar.show()

    # ----- keyboard -----
    def _on_key_press(self, _window, event) -> bool:
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        return self.key(event.keyval, ctrl, event)

    def key(self, keyval: int, ctrl: bool = False, event=None, text: str | None = None) -> bool:
        if keyval == Gdk.KEY_Escape:
            # First Esc finishes the text being typed; the next one closes the capture.
            if self._editing:
                self.commit_text()
            else:
                self.session.close()
            return True
        if self._busy:
            return True
        if ctrl:
            if not self.has_selection:
                return True
            lower = Gdk.keyval_to_lower(keyval)
            if lower == Gdk.KEY_c:
                self.copy_image()
            elif lower == Gdk.KEY_s:
                self.save_image()
            elif lower == Gdk.KEY_z:
                self.undo()
            elif lower == Gdk.KEY_v and self._editing:
                pasted = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text() or ""
                self._editing.text += pasted.replace("\r\n", "\n").replace("\r", "\n")
                self.area.queue_draw()
            return True
        if not self._editing:
            return False
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._editing.text += "\n"
        elif keyval == Gdk.KEY_BackSpace:
            self._editing.text = self._editing.text[:-1]
        elif event is not None and self.im.filter_keypress(event):
            return True  # The input method delivers the text through "commit".
        else:
            if text is None:
                code = Gdk.keyval_to_unicode(keyval)
                text = chr(code) if code else ""
            if text and text.isprintable():
                self._editing.text += text
        self.area.queue_draw()
        return True

    # ----- actions -----
    def composed(self, annotations: bool = True) -> cairo.ImageSurface:
        self.commit_text()
        return compose(self.shot.image, self.view_size(), self.selection, self.marks if annotations else None)

    def copy_image(self) -> None:
        if not self.has_selection or self._busy:
            return
        try:
            copy_image_to_clipboard(self.composed())
        except ClipboardError as exc:
            self.session.message(self, Gtk.MessageType.WARNING, str(exc))
            return
        self.session.close()

    def save_image(self) -> None:
        if not self.has_selection or self._busy:
            return
        image = self.composed()
        pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
        folder = pictures if pictures and Path(pictures).is_dir() else str(Path.home())
        # Hide the full-screen overlay so the file dialog is never stuck behind it.
        self.session.hide()
        dialog = Gtk.FileChooserDialog(title="Save screenshot", action=Gtk.FileChooserAction.SAVE)
        dialog.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Save", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_folder(folder)
        dialog.set_current_name(f"dshot_{datetime.now():%Y%m%d_%H%M%S}.png")
        png = Gtk.FileFilter()
        png.set_name("PNG image")
        png.add_pattern("*.png")
        png.add_pattern("*.PNG")
        dialog.add_filter(png)
        dialog.set_keep_above(True)
        response = dialog.run()
        path = dialog.get_filename()
        dialog.destroy()
        if response != Gtk.ResponseType.ACCEPT or not path:
            self.session.show()
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        try:
            image.write_to_png(path)
        except (cairo.Error, OSError) as exc:
            self.session.show()
            self.session.message(self, Gtk.MessageType.WARNING, f"Could not save {path}: {exc}")
            return
        self.session.close()

    def extract_text(self) -> None:
        if not self.has_selection or self._busy:
            return
        self._busy = True
        self.set_cursor("wait")
        self._ocr_job = OcrJob(self.composed(annotations=False), self._ocr_done, self._ocr_failed)
        self._ocr_job.start()

    def _ocr_finished(self) -> None:
        self._busy = False
        self._ocr_job = None
        self.set_cursor("crosshair")

    def _ocr_done(self, text: str) -> None:
        self._ocr_finished()
        if not text:
            self.session.message(self, Gtk.MessageType.INFO,
                                 "No text found. Try a larger region or text with better contrast.")
            return
        try:
            copy_text_to_clipboard(text)
        except ClipboardError as exc:
            self.session.message(self, Gtk.MessageType.WARNING, str(exc))
            return
        self.session.notify("Text copied", text if len(text) <= 120 else text[:117] + "...")
        self.session.close()

    def _ocr_failed(self, message: str) -> None:
        self._ocr_finished()
        self.session.message(self, Gtk.MessageType.WARNING, f"Text recognition failed: {message}")

    # ----- window -----
    def _on_realize(self, _window) -> None:
        self.im.set_client_window(self.get_window())
        self._apply_cursor()

    def _on_delete(self, *_args) -> bool:
        self.session.close()
        return True

    def shutdown(self) -> None:
        # Stop a running OCR so Tesseract is not left running when the overlay goes away.
        if self._ocr_job is not None:
            self._ocr_job.cancel()
            self._ocr_job = None
        self.im.set_client_window(None)


def _rounded_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class CaptureSession:
    """One capture: an overlay per monitor; a selection lives on a single monitor at a time."""

    def __init__(self, shots: list[ScreenShot], on_finished: Callable[[], None] | None = None,
                 on_notify: Callable[[str, str], None] | None = None):
        self.on_finished = on_finished
        self.on_notify = on_notify
        self.overlays = [OverlayWindow(self, shot) for shot in shots]
        self._keyboard_owner: OverlayWindow | None = None
        self._grab_retry = 0
        self._grab_timer = 0
        self._grabbed = False
        self._closed = False

    def show(self) -> None:
        screen = Gdk.Screen.get_default()
        for overlay in self.overlays:
            overlay.fullscreen_on_monitor(screen, overlay.shot.monitor)
            overlay.show_all()  # The toolbar stays hidden (no_show_all) until a region is selected.
        # Give the keyboard to the monitor under the mouse so shortcuts work straight away.
        self.activate(self._overlay_under_pointer() or self.overlays[0])

    def hide(self) -> None:
        self.release_keyboard()
        for overlay in self.overlays:
            overlay.hide()

    def _overlay_under_pointer(self) -> OverlayWindow | None:
        display = Gdk.Display.get_default()
        seat = display.get_default_seat() if display else None
        if seat is None or seat.get_pointer() is None:
            return None
        _, x, y = seat.get_pointer().get_position()
        monitor = display.get_monitor_at_point(x, y)
        for overlay in self.overlays:
            if display.get_monitor(overlay.shot.monitor) == monitor:
                return overlay
        return None

    def activate(self, overlay: OverlayWindow) -> None:
        self._keyboard_owner = overlay
        window = overlay.get_window()
        if window is None:
            return
        if _is_x11(window):
            overlay.present_with_time(_server_time(window))
            self._try_grab()
        else:
            # Re-presenting a native Wayland window from map-event can make it
            # remap indefinitely. Request initial focus once, outside that signal.
            overlay.present()

    def on_overlay_mapped(self, overlay: OverlayWindow) -> bool:
        window = overlay.get_window()
        if window is not None and _is_x11(window) and overlay is self._keyboard_owner:
            self._try_grab()
        return False

    def _try_grab(self) -> None:
        """Takes the keyboard for the active overlay, so keys reach it even if the desktop
        refuses to focus a window it did not open itself (focus-stealing prevention)."""
        overlay = self._keyboard_owner
        window = overlay.get_window() if overlay is not None else None
        if self._closed or window is None or not window.is_viewable():
            return
        # Native Wayland owns focus and already routes input to the fullscreen window.
        # A GDK seat grab can interfere with the compositor's pointer and focus handling.
        if not _is_x11(window):
            return
        seat = window.get_display().get_default_seat()
        status = seat.grab(window, Gdk.SeatCapabilities.KEYBOARD, False, None, None, None, None)
        self._grabbed = status == Gdk.GrabStatus.SUCCESS
        if not self._grabbed and not self._grab_timer and self._grab_retry < 20:
            # The window manager may still be making the window full screen; try again shortly.
            self._grab_retry += 1
            self._grab_timer = GLib.timeout_add(50, self._retry_keyboard)

    def _retry_keyboard(self) -> bool:
        self._grab_timer = 0
        self._try_grab()
        return False

    def release_keyboard(self) -> None:
        if self._grab_timer:
            GLib.source_remove(self._grab_timer)
            self._grab_timer = 0
        if self._grabbed:
            display = Gdk.Display.get_default()
            if display is not None:
                display.get_default_seat().ungrab()
            self._grabbed = False
        self._grab_retry = 0

    def start_selection(self, owner: OverlayWindow) -> None:
        for overlay in self.overlays:
            if overlay is not owner and not overlay.selection.is_empty():
                overlay.clear_selection()
        if owner is not self._keyboard_owner:
            self.release_keyboard()
            self.activate(owner)

    def message(self, parent: OverlayWindow, kind: Gtk.MessageType, text: str) -> None:
        self.release_keyboard()
        dialog = Gtk.MessageDialog(transient_for=parent if parent.get_visible() else None, modal=True,
                                   message_type=kind, buttons=Gtk.ButtonsType.OK, text="dshot")
        dialog.format_secondary_text(text)
        dialog.set_keep_above(True)
        dialog.run()
        dialog.destroy()
        if not self._closed and parent.get_visible():
            self.activate(parent)

    def notify(self, title: str, message: str) -> None:
        if self.on_notify is not None:
            self.on_notify(title, message)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.release_keyboard()
        for overlay in self.overlays:
            overlay.shutdown()
            overlay.destroy()
        self.overlays.clear()
        # Let GTK finish delivering events to the closed windows before the session goes away.
        if self.on_finished is not None:
            GLib.idle_add(lambda: (self.on_finished(), False)[1])


def _is_x11(window) -> bool:
    return window.get_display().__gtype__.name == "GdkX11Display"


def _server_time(window) -> int:
    """X server time for focus requests; window managers ignore focus requests without one."""
    try:
        gi.require_version("GdkX11", "3.0")
        from gi.repository import GdkX11
        if isinstance(window, GdkX11.X11Window):
            return GdkX11.x11_get_server_time(window)
    except (ImportError, ValueError):
        pass
    return Gtk.get_current_event_time()
