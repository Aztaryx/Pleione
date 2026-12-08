"""Live settings window shared by the Pleione player, ring and lyrics modules.

The owning App supplies module lookup, default/reset handling, live tuning,
colour application and persistence. The window owns only the GTK controls.
Changes apply immediately and are persisted in the player's config when this
window closes or the player quits.

The window is styled from the player's own theme colours (see build_css), and every
rule is scoped to the .pleione-settings class, so the song editor and picker keep the
system look.
"""
import colorsys
import os
import string

from gi.repository import Gdk, GLib, Gtk

import pleione_color
import pleione_lyrics as ly
import pleione_gst

EXTENDED = 1e30

# Extended Limits lifts nearly every cap, to +-1e30. These few set the size of a loop, a buffer,
# a timer or a font, so they get a very generous but finite range instead of none at all.
HARD = {"BARS": (1, 4096), "ROUNDS": (1, 256), "STAR_COUNT": (0, 500), "FRAME_MS": (1, 1000),
        "UPDATE_MS": (1, 10000), "RADIUS": (1, 400), "LYRIC_SIZE": (1, 400),
        "LYRIC_WIDTH": (1, 20000), "PALETTE_HIT_COUNT": (0, 4096)}
# Settings that are not tunables: (normal range, extended range).
OTHER_LIMITS = {"size": ((40, 250), (10, 800)), "lyric_hold": ((1, 60), (0, EXTENDED)),
                "volume": ((0, 100), (0, 100))}


def limits(name, lo, hi, extended):
    """The (low, high) a setting may take. `lo` and `hi` are its normal range."""
    if not extended:
        return lo, hi
    if name in HARD:
        return HARD[name]
    return -EXTENDED, EXTENDED


def other_limits(name, extended):
    normal, wide = OTHER_LIMITS[name]
    return wide if extended else normal


# (tab, NAME, label, lowest, highest, step, digits, explanation)
# Whole numbers stay whole: the type of the value in the source file decides that.
SPECS = [
    ("Pulse", "PULSE_FROM", "Bass threshold", 0, 1, .01, 2,
     "Bass level where the circle starts to pulse. Lower reacts to quieter bass."),
    ("Pulse", "PULSE_FULL", "Bass level for the full pulse", 0, 1, .01, 2,
     "Bass level that gives the biggest bass pulse."),
    ("Pulse", "PULSE_SIZE", "Biggest pulse size", 0, 1, .01, 2,
     "0.18 shrinks the circle by 18% at full strength. Negative values (Extended limits) pulse outward."),
    ("Pulse", "BEAT_STRENGTH", "BPM pulse strength", 0, 2, .05, 2,
     "The steady pulse that follows the song's BPM, as a share of the pulse size. "
     "Needs a BPM set in the song editor."),
    ("Pulse", "BASS_STRENGTH", "Bass (threshold) pulse strength", 0, 2, .05, 2,
     "The pulse that reacts to bass, as a share of the pulse size."),
    ("Pulse", "BEAT_ATTACK", "BPM pulse swell (s)", .005, 1, .005, 3, "How fast the BPM pulse grows."),
    ("Pulse", "BEAT_DECAY", "BPM pulse fade (s)", .005, 1, .005, 3, "How fast the BPM pulse shrinks back."),
    ("Pulse", "BASS_ATTACK", "Bass pulse swell (s)", .005, 1, .005, 3, "How fast the bass pulse grows."),
    ("Pulse", "BASS_DECAY", "Bass pulse fade (s)", .005, 1, .005, 3, "How fast the bass pulse shrinks back."),
    ("Pulse", "BAR_BOB", "Open bar pulse (px)", 0, 12, .5, 1,
     "How much the open bar shrinks with the pulse. The text and buttons stay still. 0 keeps the bar still."),

    ("Ring", "BARS", "Bars per rotation", 20, 256, 1, 0, "Up to 256."),
    ("Ring", "ROUNDS", "Overlapping copies", 1, 12, 1, 0, "Copies of the ring around the circle."),
    ("Ring", "INDEX_CHANGE", "Rotation per update", 0, 50, 1, 0,
     "Bars the spectrum turns by on every update."),
    ("Ring", "BAR_LENGTH", "Bar length (px)", 10, 400, 5, 0, "Length of a bar at full amplitude."),
    ("Ring", "TRIM", "Bar trim (px)", 0, 20, 1, 0, "Pixels cut off every bar."),
    ("Ring", "RADIUS", "Circle radius (px)", 20, 120, 1, 0, "Size of the circle itself."),
    ("Ring", "GAIN", "Sensitivity", .1, 6, .1, 2, "Raise it if the ring looks too quiet."),
    ("Ring", "KIAI_OFF", "Bar height multiplier", .1, 2, .05, 2, "The original's calm setting is 0.5."),
    ("Ring", "KIAI_ON", "Bar height in drops", .1, 2, .05, 2,
     "Bar height multiplier while a marked drop plays. The original's kiai setting is 1.0."),
    ("Ring", "ALPHA", "Bar opacity", .02, 1, .02, 2, "Each copy adds up, so low values are fine."),
    ("Ring", "DECAY_PER_MS", "Bar fall speed", .0005, .01, .0002, 4, "Higher drops faster."),
    ("Ring", "UPDATE_MS", "Spectrum update (ms)", 10, 200, 5, 0, "How often new bars appear."),
    ("Ring", "FRAME_MS", "Frame time (ms)", 8, 50, 1, 0, "16 is about 60 FPS, 33 about 30 FPS."),

    ("Drops", "GLOW_SIZE", "Outline glow reach (px)", 0, 80, 1, 0,
     "How far the circle's glow reaches on each beat of a drop. 0 turns it off."),
    ("Drops", "GLOW_ALPHA", "Outline glow strength", 0, 1.5, .05, 2, "Brightness at the edge of the circle."),
    ("Drops", "GLOW_ATTACK", "Glow swell (s)", .005, .3, .005, 3, "How fast the glow snaps on at the beat."),
    ("Drops", "GLOW_DECAY", "Glow fade (s)", .02, .6, .01, 2, "How fast the glow dies away before the next beat."),
    ("Drops", "GLOW_BAR_SCALE", "Open bar glow size", 0, 1.5, .05, 2,
     "How far the open bar's glow reaches, as a share of the circle's. 0 keeps the bar from glowing."),
    ("Drops", "SWEEP_ALPHA", "Shine strength", 0, 1, .05, 2,
     "The diagonal shine across the open bar. 0 turns it off."),
    ("Drops", "SWEEP_BEATS", "Beats between shines", .25, 4, .25, 2,
     "2 is half time: one shine every other beat. 1 is every beat."),
    ("Drops", "SWEEP_TIME", "Shine crossing time (s)", .08, 1, .02, 2,
     "How long one shine takes to cross the bar. Shorter is snappier."),
    ("Drops", "SWEEP_SNAP", "Shine punch", 1, 5, .1, 1,
     "1 moves at a steady speed. Higher whips across fast, then eases out."),
    ("Drops", "SWEEP_WIDTH", "Shine width (px)", 10, 200, 2, 0, "Width of the main stripe. A thin one follows it."),
    ("Drops", "SWEEP_ANGLE", "Shine angle (degrees)", 0, 60, 1, 0, "0 is straight up and down."),
    ("Drops", "STAR_COUNT", "Stars per burst", 0, 40, 1, 0,
     "Stars thrown out of the circle at each half-time beat of a drop. 0 turns them off."),
    ("Drops", "STAR_SPEED", "Star speed (px/s)", 50, 900, 10, 0, "How fast the quickest star leaves."),
    ("Drops", "STAR_LIFE", "Star lifetime (s)", .2, 2, .05, 2, "How long a star lasts."),
    ("Drops", "STAR_SIZE", "Star size (px)", 3, 30, 1, 0, "Biggest star, from centre to tip."),
    ("Drops", "DROP_ATTACK", "Drop fade in (s)", .01, 2, .01, 2, "How fast the glow and tall bars come in at a drop."),
    ("Drops", "DROP_RELEASE", "Drop fade out (s)", .01, 3, .01, 2, "How fast they ease off when the drop ends."),

    ("Lyrics", "LYRIC_SIZE", "Text size (px)", 10, 48, 1, 0, ""),
    ("Lyrics", "LYRIC_WIDTH", "Box width (px)", 200, 900, 10, 0, ""),
    ("Lyrics", "LEAD", "Show a line early by (s)", 0, .25, .01, 2,
     "Keep this short so each line appears just before its timestamp."),
    ("Lyrics", "FADE", "Line transition fade (s)", .02, .5, .01, 2,
     "How quickly the previous line fades after the next one appears."),
    ("Lyrics", "PREVIEW_TIME", "Next line preview (s)", 0, 10, .5, 1,
     "Shows the coming line faintly this long before it appears. 0 turns it off."),
    ("Lyrics", "PREVIEW_BELOW", "Coming line under the current one", 0, 1, 1, 0,
     "1 puts the faint preview under the line being sung, 0 puts it above."),
    ("Lyrics", "LYRIC_SWEEP", "Smooth word sweep", 0, 1, 1, 0,
     "1 sweeps the colour across as it is sung. 0 lights each word or syllable at once."),
    ("Lyrics", "LYRIC_SYLLABLES", "Animate by syllable", 0, 1, 1, 0,
     "1 goes syllable by syllable, 0 word by word. Uses your By syllable taps; "
     "other word-timed songs are estimated."),

    ("Palette", "PALETTE_SCROLL_SPEED", "Passive colour drift", 0, .2, .005, 3,
     "How quickly the album-art blobs move when the music is quiet."),
    ("Palette", "PALETTE_HIT_LEVEL", "Tall-bar hit threshold", .05, .8, .01, 2,
     "A spectrum bar must reach this height to count toward a colour-motion push."),
    ("Palette", "PALETTE_HIT_COUNT", "Tall bars needed for a push", 1, 40, 1, 0,
     "How many bars must cross the height threshold together."),
    ("Palette", "PALETTE_PUSH", "Motion push strength", 0, 2, .05, 2,
     "How much a qualifying group of tall bars accelerates the blobs."),
    ("Palette", "PALETTE_BLOB_ALPHA", "Blob opacity", 0, .95, .02, 2,
     "How strongly the moving artwork colours show through the player."),

    ("General", "PEEK_TIME", "New-song bar stays (s)", 1, 15, .5, 1, "The small title bar that pops out."),
    ("General", "IDLE_CLOSE", "Close bar after (s)", 1, 120, 1, 1, "Seconds without the mouse."),
    ("General", "PROGRESS_ARC", "Circle progress arc (px)", 0, 8, .5, 1,
     "Song progress drawn around the circle. 0 hides it."),
]

COLOURS = [("body", "Circle and bar"), ("border", "Outline"), ("accent", "Icons and star"),
           ("highlight", "Ripple and centre dot"), ("title", "Song title"), ("artist", "Artist"),
           ("ring", "Ring bars"), ("lyric_bg", "Lyrics background"),
           ("lyric_dark", "Lyrics (not sung yet)"), ("lyric_lit", "Lyrics (sung)")]

TABS = ["General", "Pulse", "Ring", "Drops", "Lyrics", "Syllables", "Palette", "Colours"]
SPEC_BY_NAME = {spec[1]: spec for spec in SPECS}


# ---- colour helpers for the stylesheet ----
def _rgb(code):
    return tuple(int(code[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb):
    return "%02X%02X%02X" % tuple(max(0, min(255, round(c))) for c in rgb)


def _mix(a, b, amount):
    return _hex(tuple(x * (1 - amount) + y * amount for x, y in zip(_rgb(a), _rgb(b))))


def _luminance(code):
    def lin(c):
        c /= 255
        return c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4
    r, g, b = (lin(c) for c in _rgb(code))
    return .2126 * r + .7152 * g + .0722 * b


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def readable(fg, bg):
    """`fg` if it can be read on `bg`, otherwise plain white or near-black."""
    if _contrast(fg, bg) >= 4.5:
        return fg
    return "FFFFFF" if _luminance(bg) < .4 else "10131C"


CSS = string.Template("""
.pleione-settings { background-color: #$bg; color: #$text; }
.pleione-settings label { color: #$text; }
.pleione-settings label.row-hint { color: #$dim; font-size: 90%; }
.pleione-settings label.section { color: #$accent; font-weight: bold; font-size: 85%; letter-spacing: 1px; }
.pleione-settings label.status { color: #$dim; }
.pleione-settings label.warning { color: #$accent; }

.pleione-settings notebook, .pleione-settings notebook > stack { background: transparent; border: none; }
.pleione-settings notebook > header { background: transparent; border: none; box-shadow: none; }
.pleione-settings notebook > header > tabs > tab {
  background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 0;
  box-shadow: none; padding: 8px 12px; color: #$dim; }
.pleione-settings notebook > header > tabs > tab:hover { color: #$text; }
.pleione-settings notebook > header > tabs > tab:checked { color: #$text; border-bottom-color: #$accent; }
.pleione-settings scrolledwindow, .pleione-settings viewport { background: transparent; }

.pleione-settings button, .pleione-settings menubutton > button {
  background-image: none; background-color: #$panel; color: #$text; border: 1px solid #$line;
  border-radius: 8px; box-shadow: none; text-shadow: none; padding: 5px 12px; }
.pleione-settings button:hover { border-color: #$accent; background-color: #$hover; }
.pleione-settings button:active { background-color: #$line; }
.pleione-settings entry {
  background-image: none; background-color: #$field; color: #$text; border: 1px solid #$line;
  border-radius: 8px; box-shadow: none; padding: 4px 8px; caret-color: #$text; }
.pleione-settings entry:focus { border-color: #$accent; }
.pleione-settings spinbutton {
  background-image: none; background-color: #$field; color: #$text; border: 1px solid #$line;
  border-radius: 8px; box-shadow: none; }
.pleione-settings spinbutton:focus-within { border-color: #$accent; }
.pleione-settings spinbutton entry { background: transparent; border: none; box-shadow: none; }
.pleione-settings spinbutton button {
  background-image: none; background-color: transparent; border: none; border-radius: 0;
  box-shadow: none; padding: 4px 8px; }
.pleione-settings spinbutton button:hover { background-color: #$hover; }
.pleione-settings combobox button { padding: 4px 10px; }

.pleione-settings scale trough { background-color: #$line; border-radius: 4px; }
.pleione-settings scale highlight { background-color: #$accent; border-radius: 4px; }
.pleione-settings scale slider {
  background-image: none; background-color: #$text; border: 2px solid #$accent; border-radius: 50%;
  box-shadow: none; }
.pleione-settings checkbutton check {
  background-image: none; background-color: #$field; border: 1px solid #$line; border-radius: 6px;
  box-shadow: none; color: #$onaccent; }
.pleione-settings checkbutton check:checked {
  background-color: #$accent; border-color: #$accent;
  -gtk-icon-source: -gtk-icontheme("object-select-symbolic"); }
.pleione-settings scrollbar, .pleione-settings scrollbar trough { background: transparent; border: none; }
.pleione-settings scrollbar slider { background-color: #$line; border-radius: 6px; min-width: 6px; min-height: 6px; border: none; }
.pleione-settings scrollbar slider:hover { background-color: #$accent; }
.pleione-settings undershoot, .pleione-settings overshoot { background: none; }

popover.pleione-settings, popover.pleione-settings.background {
  background-color: #$panel; color: #$text; border: 1px solid #$line; border-radius: 10px; }
""")


def build_css(theme):
    """The stylesheet for the settings window, from the player's current colours."""
    bg = theme.get("body", "1A2238")
    text = readable(theme.get("title", "E8EEF9"), bg)
    accent = readable(theme.get("accent", "C9B8FF"), bg) if _contrast(theme.get("accent", "C9B8FF"), bg) >= 3 \
        else text
    dark = _luminance(bg) < .4
    colours = {
        "bg": bg, "text": text, "dim": _mix(text, bg, .42), "accent": accent,
        "panel": _mix(bg, text, .07), "hover": _mix(bg, text, .13), "line": _mix(bg, text, .24),
        "field": _mix(bg, "000000", .30) if dark else _mix(bg, "FFFFFF", .55),
        "onaccent": readable(bg, accent),
    }
    return CSS.substitute(colours)


class SettingsWindow(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Pleione settings")
        self.app, self.loading = app, True
        self.app.settings = self
        self.sync = None
        self.updaters = {tab: [] for tab in TABS}      # per tab: functions that re-read the values
        self.names = {tab: [] for tab in TABS}         # per tab: tunable names, for the reset button
        self.rows = {tab: 0 for tab in TABS}
        self.fitters = []                              # functions that re-apply the Extended Limits ranges
        self.get_style_context().add_class("pleione-settings")
        self.provider, self.css = Gtk.CssProvider(), ""
        self.restyle()
        self.set_default_size(780, 700)
        self.set_border_width(12)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(outer)
        book = Gtk.Notebook()
        outer.pack_start(book, True, True, 0)
        self.grids = {}
        for tab in TABS:
            grid = Gtk.Grid(column_spacing=14, row_spacing=12, margin=14)
            self.grids[tab] = grid
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            scroll = Gtk.ScrolledWindow()
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.add(grid)
            page.pack_start(scroll, True, True, 0)
            reset = Gtk.Button(label=f"Reset {tab.lower()} to defaults", halign=Gtk.Align.END, margin=8)
            reset.connect("clicked", lambda _, t=tab: self.reset(t))
            page.pack_end(reset, False, False, 0)
            book.append_page(page, Gtk.Label(label=tab))

        self.build_general()
        for spec in SPECS:
            if spec[0] != "General":
                self.add_tuning(*spec)
        self.build_syllables()
        self.build_colours()

        self.status = Gtk.Label(xalign=0, ellipsize=3)
        self.status.get_style_context().add_class("status")
        self.status.set_text("Changes apply right away and are saved when you close this window.")
        self.update_performance_warning()
        outer.pack_start(self.status, False, False, 0)
        self.connect("delete-event", self.on_close)
        self.connect("destroy", self.on_destroy)
        self.sync = GLib.timeout_add(300, self.sync_volume)
        self.show_all()
        self.loading = False

    # ---- style ----
    def restyle(self):
        """Re-colour the window from the player's theme. Called again whenever the theme changes."""
        css = build_css(self.app.theme)
        if css == self.css:
            return
        self.css = css
        try:
            self.provider.load_from_data(css.encode("utf-8"))
        except GLib.Error as error:
            print(f"Settings style skipped: {error}")
            return
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(screen, self.provider,
                                                     Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    # ---- helpers ----
    def add_section(self, tab, text):
        grid, row = self.grids[tab], self.rows[tab]
        self.rows[tab] += 1
        label = Gtk.Label(label=text.upper(), xalign=0, margin_top=10 if row else 0)
        label.get_style_context().add_class("section")
        grid.attach(label, 0, row, 3, 1)

    def add_row(self, tab, label, widget, hint=""):
        """Name and hint on the left, then the slider (if the control has one), then the control."""
        grid, row = self.grids[tab], self.rows[tab]
        self.rows[tab] += 1
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True, valign=Gtk.Align.CENTER)
        text.pack_start(Gtk.Label(label=label, xalign=0, wrap=True, max_width_chars=40), False, False, 0)
        if hint:
            note = Gtk.Label(label=hint, xalign=0, wrap=True, max_width_chars=48)
            note.get_style_context().add_class("row-hint")
            text.pack_start(note, False, False, 0)
        grid.attach(text, 0, row, 1, 1)
        slider = getattr(widget, "slider", None)
        widget.set_valign(Gtk.Align.CENTER)
        if slider is not None:
            slider.set_valign(Gtk.Align.CENTER)
            grid.attach(slider, 1, row, 1, 1)
            grid.attach(widget, 2, row, 1, 1)
        else:
            widget.set_halign(Gtk.Align.END if isinstance(widget, (Gtk.SpinButton, Gtk.ComboBox)) else widget.get_halign())
            grid.attach(widget, 1, row, 2, 1)

    @staticmethod
    def show_big(widget):
        """Plain digits for normal numbers, 1e+30 style for the huge ones Extended Limits allows."""
        value = widget.get_value()
        if abs(value) >= 1e9:
            widget.set_text("%.6g" % value)
            return True
        return False

    def spin(self, tab, getter, setter, lo, hi, step, digits, slide=False, name=None, wide=None):
        """A number box (and, with `slide`, a slider over the normal range).
        `wide` is the Extended Limits range; it makes the box follow that toggle."""
        extended = bool(self.app.s.get("extended_limits"))
        box_lo, box_hi = (wide if extended and wide else (lo, hi))
        widget = Gtk.SpinButton.new_with_range(box_lo, box_hi, step)
        widget.set_digits(digits)
        widget.set_width_chars(9)
        widget.set_value(getter())
        widget.connect("output", self.show_big)
        syncing = [False]

        def changed(w):
            if syncing[0]:
                return
            if not self.loading:
                setter(w.get_value())
            if widget.slider is not None:
                syncing[0] = True
                widget.slider.set_value(w.get_value())
                syncing[0] = False
        widget.slider = None
        if slide and hi > lo:
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
            scale.set_draw_value(False)
            scale.set_digits(digits)
            scale.set_size_request(190, -1)
            scale.set_value(getter())

            def dragged(s):
                if not syncing[0]:
                    widget.set_value(s.get_value())
            scale.connect("value-changed", dragged)
            widget.slider = scale
        widget.connect("value-changed", changed)

        def refresh():
            self.loading = True
            widget.set_value(getter())
            self.loading = False
        self.updaters[tab].append(refresh)
        if wide:
            def fit(on):
                self.loading = True
                widget.set_range(*(wide if on else (lo, hi)))
                self.loading = False
            self.fitters.append(fit)
        return widget

    def add_tuning(self, tab, name, label, lo, hi, step, digits, hint):
        app = self.app
        app.default_of(name)                               # remember the original value first
        module = app.module_of(name)
        widget = self.spin(tab, lambda: getattr(module, name),
                           lambda v: app.set_tuning(name, v), lo, hi, step, digits, slide=True,
                           wide=limits(name, lo, hi, True))
        self.names[tab].append(name)
        self.add_row(tab, label, widget, hint)

    def add_named(self, tab, name):
        self.add_tuning(*SPEC_BY_NAME[name])

    # ---- general tab ----
    def build_general(self):
        app, s = self.app, self.app.s
        self.add_section("General", "Library")
        chooser = Gtk.FileChooserButton(title="Music folder", action=Gtk.FileChooserAction.SELECT_FOLDER)
        if s["folder"] and os.path.isdir(s["folder"]):
            chooser.set_filename(s["folder"])
        chooser.connect("file-set", lambda w: app.change_folder(w.get_filename()))
        chooser.set_size_request(240, -1)
        self.add_row("General", "Music folder", chooser)
        edit = Gtk.Button(label="Edit songs and lyrics...", halign=Gtk.Align.END)
        edit.connect("clicked", lambda *_: app.edit())
        self.add_row("General", "Songs", edit, "Names, BPM and timed lyrics.")

        self.add_section("General", "Playback")
        self.volume = self.spin("General", lambda: round(s["volume"] * 100),
                                lambda v: app.player.set_volume(v / 100), 0, 100, 5, 0, slide=True)
        self.add_row("General", "Volume (%)", self.volume, "Scrolling over the circle changes this too.")

        def check(key, label, hint=""):
            box = Gtk.CheckButton(halign=Gtk.Align.END)
            box.set_active(s.get(key, False))
            box.connect("toggled", lambda w: None if self.loading else
                         (s.update({key: w.get_active()}), app.save()))

            def refresh():
                self.loading = True
                box.set_active(s.get(key, False))
                self.loading = False
            self.updaters["General"].append(refresh)
            self.add_row("General", label, box, hint)
            return box
        check("shuffle", "Shuffle")
        monitor = Gtk.CheckButton(halign=Gtk.Align.END)
        monitor.set_active(bool(s.get("audio_monitor", False)))
        monitor.connect("toggled", lambda w: None if self.loading else
                        app.set_audio_monitor(w.get_active()))

        def refresh_monitor():
            self.loading = True
            monitor.set_active(bool(s.get("audio_monitor", False)))
            self.loading = False
        self.updaters["General"].append(refresh_monitor)
        self.add_row("General", "Desktop audio visualizer", monitor,
                     "Capture system output for the ring visualizer. Off by default.")
        repeat = Gtk.ComboBoxText()
        for value, text in (("off", "Off"), ("all", "All"), ("one", "One song")):
            repeat.append(value, text)
        repeat.set_active_id(s["repeat"])
        repeat.connect("changed", lambda w: None if self.loading else
                        (s.update(repeat=w.get_active_id()), app.save()))

        def refresh_repeat():
            self.loading = True
            repeat.set_active_id(s["repeat"])
            self.loading = False
        self.updaters["General"].append(refresh_repeat)
        self.add_row("General", "Repeat", repeat)
        check("resume", "Resume last song", "Start on the song and place where you stopped.")
        check("gapless", "Gapless playback", "No pause between songs. Off while the lyric editor is open.")

        self.add_section("General", "Loudness")
        self.replaygain = Gtk.CheckButton(halign=Gtk.Align.END)
        self.replaygain.set_active(bool(s.get("replaygain", False)))
        self.replaygain.set_sensitive(pleione_gst.have_replaygain())
        self.replaygain.connect("toggled", lambda w: None if self.loading else
                                (app.player.set_replaygain(enabled=w.get_active()), app.save()))
        self.add_row("General", "ReplayGain", self.replaygain,
                     "Use track or album loudness tags when files contain them. Untagged files use the fallback gain."
                     if pleione_gst.have_replaygain() else
                     "Unavailable: install the GStreamer plugin that provides rgvolume.")

        def refresh_replaygain():
            self.loading = True
            self.replaygain.set_active(bool(s.get("replaygain", False)))
            self.loading = False
        self.updaters["General"].append(refresh_replaygain)
        mode = Gtk.ComboBoxText()
        mode.append("track", "Track gain")
        mode.append("album", "Album gain")
        mode.set_active_id(s.get("rg_mode", "track"))
        mode.connect("changed", lambda w: None if self.loading else
                     (app.player.set_replaygain(mode=w.get_active_id()), app.save()))
        self.add_row("General", "ReplayGain mode", mode)
        self.updaters["General"].append(lambda: self._set_combo(mode, s.get("rg_mode", "track")))
        preamp = self.spin("General", lambda: s.get("rg_preamp", 0.0),
                           lambda v: (app.player.set_replaygain(preamp=v), app.save()),
                           -12, 12, .5, 1)
        self.add_row("General", "ReplayGain pre-amp (dB)", preamp)
        fallback = self.spin("General", lambda: s.get("rg_fallback", 0.0),
                             lambda v: (app.player.set_replaygain(fallback=v), app.save()),
                             -12, 12, .5, 1)
        self.add_row("General", "Fallback gain (dB)", fallback,
                     "Applied only when the track has no ReplayGain tag.")

        self.add_section("General", "Display")
        size = self.spin("General", lambda: round(s["size"] * 100),
                         lambda v: app.resize(v / 100), 40, 250, 5, 0, slide=True,
                         wide=other_limits("size", True))
        self.add_row("General", "Size (%)", size, "Scales the whole widget.")
        check("keep_open", "Keep bar open", "Otherwise it closes when the mouse has been away.")
        self.add_named("General", "PEEK_TIME")
        self.add_named("General", "IDLE_CLOSE")
        self.add_named("General", "PROGRESS_ARC")

        self.add_section("General", "Lyrics")
        hold = self.spin("General", lambda: s["lyric_hold"],
                         lambda v: s.update(lyric_hold=v), 1, 60, 1, 0, slide=True,
                         wide=other_limits("lyric_hold", True))
        self.add_row("General", "Lyrics fade after (s)", hold,
                     "Counted from when a line's last word starts. A new line can replace it sooner.")

        self.add_section("General", "Advanced")
        self.extended = Gtk.CheckButton(halign=Gtk.Align.END)
        self.extended.set_active(bool(s.get("extended_limits")))
        self.extended.connect("toggled", lambda w: None if self.loading else app.set_extended(w.get_active()))

        def refresh_extended():
            self.loading = True
            self.extended.set_active(bool(s.get("extended_limits")))
            self.loading = False
        self.updaters["General"].append(refresh_extended)
        self.add_row("General", "Extended limits", self.extended,
                     "Lifts almost every cap, up to 1e30, and lets values go negative. "
                     "Sliders keep the normal range. Type the number in the box. "
                     "Bar count, frame time, radius and similar stay bounded so the player cannot lock up. "
                     "Turning it off puts values back inside the normal ranges.")

    # ---- syllables tab ----
    def build_syllables(self):
        """Words the song editor's syllable counter gets wrong, for every song."""
        s = self.app.s
        box = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD, top_margin=6, bottom_margin=6,
                           left_margin=6, right_margin=6)
        buf = box.get_buffer()

        def show():
            fixes = s.get("syllable_fixes")
            buf.set_text(ly.format_fixes(fixes if isinstance(fixes, dict) else {}))

        def changed(_):
            if not self.loading:
                s["syllable_fixes"] = ly.parse_fixes(buf.get_text(*buf.get_bounds(), True))
        show()
        buf.connect("changed", changed)

        def refresh():
            self.loading = True
            show()
            self.loading = False
        self.updaters["Syllables"].append(refresh)
        frame = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        frame.set_size_request(300, 200)
        frame.add(box)
        self.add_row("Syllables", "Words and beats", frame,
                     "For every song. One per line or separated by commas, like  desire=3, fire=2.  "
                     "Use the word as you sing it, in plain letters. A song's own fixes go in the "
                     "song editor and win over these.")

    # ---- colours tab ----
    def build_colours(self):
        app = self.app
        self.add_section("Colours", "Player colours")
        for key, label in COLOURS:
            swatch = pleione_color.SwatchButton(
                app.theme[key], lambda value, k=key: app.set_color(k, value),
                default=app.DEFAULT_THEME.get(key), title=label)

            def refresh(b=swatch, k=key):
                b.show_colour(app.theme[k])
            self.updaters["Colours"].append(refresh)
            self.add_row("Colours", label, swatch)

    # ---- extended limits ----
    @staticmethod
    def _set_combo(widget, value):
        widget.set_active_id(value)

    def update_performance_warning(self):
        """Warn when the ring's estimated draw cost is likely to miss frame deadlines."""
        try:
            bars = float(self.app.module_of("BARS").BARS)
            rounds = float(self.app.module_of("ROUNDS").ROUNDS)
            estimate = 54.0 * bars * rounds / (256.0 * 12.0)
        except Exception:
            estimate = 0.0
        if estimate >= 30:
            self.status.set_text(
                f"Heavy ring settings: roughly {estimate:.0f} ms per frame at full activity. "
                "Lower Bars per rotation or Overlapping copies for smoother motion.")
        elif self.app.obscured:
            self.status.set_text("Covered rendering is paused; visible idle rendering runs at about 30 FPS.")
        else:
            self.status.set_text("Changes apply right away and are saved when you close this window.")

    def refit(self):
        """Apply the Extended Limits switch to every number box, then re-read the values."""
        on = bool(self.app.s.get("extended_limits"))
        for fit in self.fitters:
            fit(on)
        for refreshers in self.updaters.values():
            for refresh in refreshers:
                refresh()
        self.status.set_text("Extended limits are on. Values can be negative or huge; type them in the box."
                             if on else "Extended limits are off. Values are back inside the normal ranges.")

    # ---- reset / close ----
    def reset(self, tab):
        if tab == "Colours":
            self.app.reset_tuning([], colors=True)
        elif tab == "Syllables":
            self.app.s["syllable_fixes"] = {}
        elif tab == "General":
            self.app.reset_tuning(self.names[tab])
            s = self.app.s
            s.update(shuffle=False, keep_open=False, repeat="all", lyric_hold=5, resume=True, gapless=True,
                     replaygain=False, rg_mode="track", rg_preamp=0.0, rg_fallback=0.0)
            self.app.player.set_replaygain(enabled=False, mode="track", preamp=0.0, fallback=0.0)
            self.app.player.set_volume(.8)
            if s["size"] != 1.0:
                self.app.resize(1.0)
        else:
            self.app.reset_tuning(self.names[tab])
        for refresh in self.updaters[tab]:
            refresh()
        self.app.save()

    def sync_volume(self):
        """Keep the volume box right when you scroll over the circle."""
        wanted = round(self.app.s["volume"] * 100)
        if round(self.volume.get_value()) != wanted and not self.volume.has_focus():
            self.loading = True
            self.volume.set_value(wanted)
            self.loading = False
        return True

    def on_close(self, *_):
        self.app.save()
        return False

    def on_destroy(self, *_):
        if self.sync is not None:
            GLib.source_remove(self.sync)
            self.sync = None
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.remove_provider_for_screen(screen, self.provider)
        if self.app.settings is self:
            self.app.settings = None
