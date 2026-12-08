"""Hue colour picker for the Pleione settings window.

A swatch button opens a popover: a hue bar, a saturation/brightness square, a hex box and a
Default button. Everything changes live while you drag. The picker keeps its own hue, so
dragging the square down to black or across to grey does not throw the hue away.
"""
import colorsys
import math

import cairo
from gi.repository import Gdk, GObject, Gtk

HUE_STOPS = ("FF0000", "FFFF00", "00FF00", "00FFFF", "0000FF", "FF00FF", "FF0000")


def to_rgb(hexcode):
    return tuple(int(hexcode[i:i + 2], 16) / 255 for i in (0, 2, 4))


def to_hex(r, g, b):
    return "%02X%02X%02X" % tuple(max(0, min(255, round(c * 255))) for c in (r, g, b))


def clean_hex(text):
    """'#c9b8ff' / 'C9B8FF' -> 'C9B8FF'; anything else -> None."""
    text = (text or "").strip().lstrip("#").upper()
    return text if len(text) == 6 and all(c in "0123456789ABCDEF" for c in text) else None


def rounded(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class _Drag(Gtk.DrawingArea):
    """A drawing area that turns mouse drags and arrow keys into pick() calls."""

    def __init__(self, picker, width, height):
        super().__init__()
        self.picker = picker
        self.dragging = False
        self.set_size_request(width, height)
        self.set_can_focus(True)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.KEY_PRESS_MASK)
        self.connect("draw", self.on_draw)
        self.connect("button-press-event", self.on_press)
        self.connect("motion-notify-event", self.on_motion)
        self.connect("button-release-event", self.on_release)
        self.connect("key-press-event", self.on_key)

    def on_press(self, _, event):
        if event.button == 1:
            self.grab_focus()
            self.dragging = True
            self.pick(event.x, event.y)
        return True

    def on_motion(self, _, event):
        if self.dragging:
            self.pick(event.x, event.y)
        return True

    def on_release(self, *_):
        self.dragging = False
        return True

    def size(self):
        return max(1, self.get_allocated_width()), max(1, self.get_allocated_height())

    def focus_ring(self, cr, w, h):
        if self.has_focus():
            cr.save()
            rounded(cr, 1, 1, w - 2, h - 2, 6)
            cr.set_source_rgba(1, 1, 1, .9)
            cr.set_line_width(2)
            cr.stroke()
            cr.restore()


class HueBar(_Drag):
    def __init__(self, picker):
        super().__init__(picker, 240, 22)

    def pick(self, x, y):
        w, _ = self.size()
        self.picker.set_hsv(max(0.0, min(1.0, x / w)), None, None, user=True)

    def on_key(self, _, event):
        step = .01 if event.state & Gdk.ModifierType.SHIFT_MASK == 0 else .05
        move = {Gdk.KEY_Left: -step, Gdk.KEY_Right: step, Gdk.KEY_Down: -step, Gdk.KEY_Up: step}.get(event.keyval)
        if move is None:
            return False
        self.picker.set_hsv((self.picker.h + move) % 1.0, None, None, user=True)
        return True

    def on_draw(self, _, cr):
        w, h = self.size()
        gradient = cairo.LinearGradient(0, 0, w, 0)
        for i, stop in enumerate(HUE_STOPS):
            gradient.add_color_stop_rgb(i / (len(HUE_STOPS) - 1), *to_rgb(stop))
        rounded(cr, 0, 0, w, h, 6)
        cr.set_source(gradient)
        cr.fill()
        x = self.picker.h * w
        rounded(cr, max(0.0, min(w - 6, x - 3)), 0, 6, h, 3)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgba(0, 0, 0, .55)
        cr.set_line_width(1)
        cr.stroke()
        self.focus_ring(cr, w, h)
        return False


class SquareArea(_Drag):
    """Saturation to the right, brightness upward."""

    def __init__(self, picker):
        super().__init__(picker, 240, 160)

    def pick(self, x, y):
        w, h = self.size()
        self.picker.set_hsv(None, max(0.0, min(1.0, x / w)), max(0.0, min(1.0, 1 - y / h)), user=True)

    def on_key(self, _, event):
        step = .02 if event.state & Gdk.ModifierType.SHIFT_MASK == 0 else .1
        ds, dv = {Gdk.KEY_Left: (-step, 0), Gdk.KEY_Right: (step, 0),
                  Gdk.KEY_Up: (0, step), Gdk.KEY_Down: (0, -step)}.get(event.keyval, (None, None))
        if ds is None:
            return False
        p = self.picker
        p.set_hsv(None, max(0.0, min(1.0, p.s + ds)), max(0.0, min(1.0, p.v + dv)), user=True)
        return True

    def on_draw(self, _, cr):
        w, h = self.size()
        rounded(cr, 0, 0, w, h, 6)
        cr.clip()
        across = cairo.LinearGradient(0, 0, w, 0)
        across.add_color_stop_rgb(0, 1, 1, 1)
        across.add_color_stop_rgb(1, *colorsys.hsv_to_rgb(self.picker.h, 1, 1))
        cr.set_source(across)
        cr.paint()
        down = cairo.LinearGradient(0, 0, 0, h)
        down.add_color_stop_rgba(0, 0, 0, 0, 0)
        down.add_color_stop_rgba(1, 0, 0, 0, 1)
        cr.set_source(down)
        cr.paint()
        cr.reset_clip()
        x, y = self.picker.s * w, (1 - self.picker.v) * h
        cr.arc(x, y, 7, 0, 2 * math.pi)
        cr.set_source_rgba(0, 0, 0, .6)
        cr.set_line_width(3.5)
        cr.stroke_preserve()
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(2)
        cr.stroke()
        self.focus_ring(cr, w, h)
        return False


class HuePicker(Gtk.Box):
    """Hue bar + square + hex box. Emits "changed" (a hex string) only when the user changes it."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    def __init__(self, hexcode, default=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=12)
        self.default, self.busy = clean_hex(default), False
        self.h, self.s, self.v = colorsys.rgb_to_hsv(*to_rgb(clean_hex(hexcode) or "000000"))
        self.hue_bar, self.square = HueBar(self), SquareArea(self)
        self.pack_start(self.square, False, False, 0)
        self.pack_start(self.hue_bar, False, False, 0)

        row = Gtk.Box(spacing=8)
        self.preview = Gtk.DrawingArea()
        self.preview.set_size_request(34, 28)
        self.preview.connect("draw", self.draw_preview)
        row.pack_start(self.preview, False, False, 0)
        self.entry = Gtk.Entry(max_length=7, width_chars=8, text="#" + self.hex())
        self.entry.connect("changed", self.on_entry)
        row.pack_start(self.entry, True, True, 0)
        if self.default:
            reset = Gtk.Button(label="Default")
            reset.connect("clicked", lambda *_: self.set_hex(self.default, user=True))
            row.pack_end(reset, False, False, 0)
        self.pack_start(row, False, False, 0)

    def hex(self):
        return to_hex(*colorsys.hsv_to_rgb(self.h, self.s, self.v))

    def draw_preview(self, _, cr):
        w, h = self.preview.get_allocated_width(), self.preview.get_allocated_height()
        rounded(cr, 0, 0, w, h, 6)
        cr.set_source_rgb(*to_rgb(self.hex()))
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, .35)
        cr.set_line_width(1)
        cr.stroke()
        return False

    def set_hsv(self, h, s, v, user=False):
        """Change any of hue, saturation, brightness (None keeps it)."""
        self.h = self.h if h is None else h
        self.s = self.s if s is None else s
        self.v = self.v if v is None else v
        self.refresh(user)

    def set_hex(self, hexcode, user=False):
        """Show this colour. A grey or black one keeps the hue you had, so dragging stays smooth."""
        hexcode = clean_hex(hexcode)
        if hexcode is None or hexcode == self.hex():
            return
        h, s, v = colorsys.rgb_to_hsv(*to_rgb(hexcode))
        self.h = h if s > .001 and v > .001 else self.h
        self.s, self.v = s, v
        self.refresh(user)

    def refresh(self, user):
        self.square.queue_draw()
        self.hue_bar.queue_draw()
        self.preview.queue_draw()
        text = "#" + self.hex()
        if self.entry.get_text().upper() != text and not self.entry.has_focus():
            self.busy = True
            self.entry.set_text(text)
            self.busy = False
        if user:
            self.emit("changed", self.hex())

    def on_entry(self, entry):
        if self.busy:
            return
        typed = clean_hex(entry.get_text())
        if typed:
            self.set_hex(typed, user=True)


class SwatchButton(Gtk.MenuButton):
    """A colour square with its hex value. Click it to open the picker."""

    def __init__(self, hexcode, on_change, default=None, title=""):
        super().__init__()
        self.hexcode = clean_hex(hexcode) or "000000"
        self.set_halign(Gtk.Align.START)
        box = Gtk.Box(spacing=8)
        self.chip = Gtk.DrawingArea()
        self.chip.set_size_request(30, 18)
        self.chip.connect("draw", self.draw_chip)
        self.label = Gtk.Label(label="#" + self.hexcode)
        box.pack_start(self.chip, False, False, 0)
        box.pack_start(self.label, False, False, 0)
        self.add(box)
        self.set_tooltip_text(title or "Pick a colour")
        self.picker = HuePicker(self.hexcode, default)
        self.picker.connect("changed", lambda _, value: self.apply(value, on_change))
        self.popover = Gtk.Popover()
        self.popover.get_style_context().add_class("pleione-settings")
        self.popover.add(self.picker)
        self.picker.show_all()
        self.set_popover(self.popover)

    def apply(self, value, on_change):
        self.show_colour(value)
        on_change(value)

    def show_colour(self, hexcode):
        """Update the swatch (and the open picker) without calling anything back."""
        hexcode = clean_hex(hexcode)
        if hexcode:
            self.hexcode = hexcode
            self.label.set_text("#" + hexcode)
            self.chip.queue_draw()
            self.picker.set_hex(hexcode)

    def draw_chip(self, _, cr):
        w, h = self.chip.get_allocated_width(), self.chip.get_allocated_height()
        rounded(cr, 0, 0, w, h, 5)
        cr.set_source_rgb(*to_rgb(self.hexcode))
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, .4)
        cr.set_line_width(1)
        cr.stroke()
        return False
