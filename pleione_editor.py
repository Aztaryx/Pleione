"""Song editor for the Pleione player: names, BPM and hand-timed lyrics."""
import datetime
import hashlib
import json
import os
import re
import shutil

from gi.repository import Gdk, Gio, GLib, Gtk

import pleione_beats as pb
import pleione_lyrics as ly

META = "pleione.json"
BACKUPS_KEEP = 5                  # timestamped .bak files kept next to pleione.json
DRAFT_EVERY = 30                  # seconds between crash-protection drafts
SPEEDS = (1.0, 0.85, 0.75, 0.6, 0.5, 0.35)
# Any of these taps, so fast parts can be alternated between fingers like a rhythm game.
TAP_KEYS = (Gdk.KEY_space, Gdk.KEY_d, Gdk.KEY_f, Gdk.KEY_j, Gdk.KEY_k, Gdk.KEY_z, Gdk.KEY_x)
# Combo meter, just for fun: taps closer together than COMBO_GAP seconds keep it going.
COMBO_GAP = 1.5
COMBO_TIERS = ((100, "ok stop", "#FF5C8A"), (50, "unreal", "#FFB000"),
               (25, "locked in", "#5CD6A0"), (10, "warming up", "#8FA3D9"))


class Editor(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Pleione song editor")
        self.app, self.player = app, app.player
        self.path, self.dirty, self.loading, self.taps = None, False, False, []
        self.change_taps, self.change_start = [], 0.0   # tap-tempo run for a tempo change
        self.sylls = ly.SyllableTaps()        # tap counting for "By syllable" mode
        self.track = 0                        # 0 = main lyrics tab, 1 = (parentheses) tab
        self.highlight_state = None
        self.last_scroll_row = None
        self.set_default_size(860, 600)
        self.set_border_width(12)
        self.player.hold = True               # don't jump to the next song while editing

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(outer)
        top = Gtk.Box(spacing=8)
        top.pack_start(Gtk.Label(label="Music folder"), False, False, 0)
        self.chooser = Gtk.FileChooserButton(title="Music folder",
                                             action=Gtk.FileChooserAction.SELECT_FOLDER)
        self.chooser.set_filename(app.s["folder"])
        self.chooser.connect("file-set", self.on_folder)
        top.pack_start(self.chooser, True, True, 0)
        outer.pack_start(top, False, False, 0)

        panes = Gtk.Box(spacing=12)
        outer.pack_start(panes, True, True, 0)
        self.songs = Gtk.ListBox()
        self.songs.connect("row-selected", self.on_select)
        scroll = Gtk.ScrolledWindow()
        scroll.set_size_request(250, -1)
        scroll.add(self.songs)
        panes.pack_start(scroll, False, False, 0)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panes.pack_start(right, True, True, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        right.pack_start(grid, False, False, 0)
        self.title_entry, self.artist_entry = Gtk.Entry(hexpand=True), Gtk.Entry(hexpand=True)
        self.bpm = Gtk.SpinButton.new_with_range(0, 300, 1)
        self.bpm.set_digits(1)
        self.offset = Gtk.SpinButton.new_with_range(0, 36000, .01)
        self.offset.set_digits(2)
        for row, (name, widget) in enumerate((("Title", self.title_entry), ("Artist", self.artist_entry),
                                              ("BPM (0 = off)", self.bpm), ("A beat falls at (s)", self.offset))):
            grid.attach(Gtk.Label(label=name, xalign=0), 0, row, 1, 1)
            grid.attach(widget, 1, row, 1 if row < 2 else 1, 1)
            widget.connect("changed" if row < 2 else "value-changed", self.mark if row < 2 else self.on_beats)
        grid.attach(self.button("Tap the beat", self.tap_beat), 2, 2, 1, 2)
        self.apply_limits()
        grid.attach(Gtk.Label(label="Syllable fixes", xalign=0), 0, 4, 1, 1)
        self.fix_entry = Gtk.Entry(hexpand=True, placeholder_text="this song only, e.g. desire=3, fire=2")
        self.fix_entry.set_tooltip_text("Words you sing on a different number of beats than the counter "
                                        "guesses. Separate with commas. Fixes for every song are in "
                                        "Settings > Syllables.")
        self.fix_entry.connect("changed", self.mark)
        grid.attach(self.fix_entry, 1, 4, 2, 1)
        grid.attach(Gtk.Label(label="Drops", xalign=0), 0, 5, 1, 1)
        self.drop_entry = Gtk.Entry(hexpand=True, placeholder_text="e.g. 0:32-1:04, 2:10-2:40")
        self.drop_entry.set_tooltip_text("Where the drops are. The circle glows on the beat and the ring "
                                         "switches to its tall kiai bars inside these. Separate with commas, "
                                         "or press Mark drop at the start and again at the end.")
        self.drop_entry.connect("changed", self.mark)
        grid.attach(self.drop_entry, 1, 5, 1, 1)
        grid.attach(self.button("Mark drop", self.mark_drop), 2, 5, 1, 1)

        grid.attach(Gtk.Label(label="Tempo changes", xalign=0), 0, 6, 1, 1)
        self.change_entry = Gtk.Entry(hexpand=True, placeholder_text="e.g. 1:32=140, 2:40=90")
        self.change_entry.set_tooltip_text("Where the BPM changes. The tempo above runs until the first "
                                           "change; each change starts a new beat grid with a beat exactly "
                                           "on its time. 0 switches the beat off from there. Or tap along "
                                           "to the new tempo with Tap tempo here.")
        self.change_entry.connect("changed", self.on_beats)
        grid.attach(self.change_entry, 1, 6, 1, 1)
        change_buttons = Gtk.Box(spacing=6)
        change_buttons.pack_start(self.button("Tap tempo here", self.tap_change), False, False, 0)
        change_buttons.pack_start(self.button("Mark change", self.mark_change), False, False, 0)
        grid.attach(change_buttons, 2, 6, 1, 1)

        grid.attach(Gtk.Label(label="Tapped events", xalign=0), 0, 7, 1, 1)
        self.event_entry = Gtk.Entry(hexpand=True, placeholder_text="e.g. 0:32.5 glow+burst, 0:34 slide")
        self.event_entry.set_tooltip_text("Effects you place by hand: glow (the halo), slide (the shine "
                                          "across the bar) and burst (the stars). Press play and tap them "
                                          "in, or type times here.")
        self.event_entry.connect("changed", self.on_beats)
        grid.attach(self.event_entry, 1, 7, 1, 1)
        tap_buttons = Gtk.Box(spacing=6)
        for kind in pb.KINDS:
            tap_buttons.pack_start(self.button(f"Tap {kind}", lambda k=kind: self.tap_event(k)), False, False, 0)
        grid.attach(tap_buttons, 2, 7, 1, 1)

        grid.attach(Gtk.Label(label="Taps and drops", xalign=0), 0, 8, 1, 1)
        self.mode_box = Gtk.ComboBoxText()
        self.mode_box.append("merge", "Add to the drops' own effects")
        self.mode_box.append("override", "Replace the drops' glow, shine and stars")
        self.mode_box.set_active_id("merge")
        self.mode_box.set_tooltip_text("Merge: drops keep glowing on the beat and your taps are added. "
                                       "Replace: only your taps fire (the ring still goes tall inside "
                                       "drops). Replace does nothing until you have tapped something.")
        self.mode_box.connect("changed", self.on_beats)
        grid.attach(self.mode_box, 1, 8, 1, 1)
        key_row = Gtk.Box(spacing=6)
        self.event_keys = Gtk.CheckButton(label="Keys 1 2 3")
        self.event_keys.set_tooltip_text("Tap glow, slide and burst with 1, 2 and 3 while the cursor is "
                                         "not in a box. Handy while the song plays.")
        key_row.pack_start(self.event_keys, False, False, 0)
        key_row.pack_start(self.button("Clear taps", lambda: self.event_entry.set_text("")), False, False, 0)
        grid.attach(key_row, 2, 8, 1, 1)

        player = Gtk.Box(spacing=8)
        right.pack_start(player, False, False, 0)
        for label, action in (("Play / pause", self.play), ("Back 3 s", lambda: self.jump(-3)),
                              ("Restart", lambda: self.jump(None))):
            player.pack_start(self.button(label, action), False, False, 0)
        self.clock = Gtk.Label()
        player.pack_end(self.clock, False, False, 0)

        right.pack_start(Gtk.Label(label="Lyrics: one line each. Paste or type them, then time them. "
                                         "A line that is only [Verse 1] is a section tag and is never tapped. "
                                         "(Parentheses) can move to their own tab.",
                                   xalign=0, wrap=True), False, False, 0)
        # Two lyric tracks (main, and the (parentheses) one) share one text view; the tabs swap
        # which buffer it shows. The tab strip has no content of its own.
        self.tabs = Gtk.Notebook(show_border=False)
        self.tabs.append_page(Gtk.Box(), Gtk.Label(label="Lyrics"))
        self.tabs.append_page(Gtk.Box(), Gtk.Label(label="( ) Parentheses"))
        right.pack_start(self.tabs, False, False, 0)
        # Big "where am I" panel: the word to tap, its syllable beats, and the line around it.
        self.big = Gtk.Label(xalign=0, yalign=0, wrap=True, selectable=False)
        self.big.set_size_request(-1, 118)
        self.big.set_margin_top(2)
        self.big.set_margin_bottom(2)
        right.pack_start(self.big, False, False, 0)
        self.view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD)
        self.buffers, self.tags = [], []
        for _ in range(2):
            buf = Gtk.TextBuffer()
            buf.connect("changed", self.on_text)
            self.buffers.append(buf)
            self.tags.append({
                "now": buf.create_tag("now", background="#7A5A1E", foreground="#FFFFFF"),
                "last": buf.create_tag("last", background="#2E6B4F", foreground="#FFFFFF"),
                "next": buf.create_tag("next", background="#4B4378", foreground="#FFFFFF"),
                "section": buf.create_tag("section", foreground="#8FA3D9", weight=700)})
        self.use_track(0)
        self.tabs.connect("switch-page", lambda _nb, _page, number: self.use_track(number))
        box = Gtk.ScrolledWindow()
        box.set_shadow_type(Gtk.ShadowType.IN)
        box.add(self.view)
        right.pack_start(box, True, True, 0)

        timing = Gtk.Box(spacing=8)
        right.pack_start(timing, False, False, 0)
        self.mode = Gtk.ComboBoxText()
        self.mode.append("line", "By line")
        self.mode.append("word", "By word")
        self.mode.append("syllable", "By syllable")
        self.mode.set_active_id("line")
        self.mode.set_tooltip_text("By syllable: tap on every sung syllable. The first tap times the "
                                   "word; the others are saved after it as {times}.")
        self.mode.connect("changed", self.on_mode)
        timing.pack_start(self.mode, False, False, 0)
        self.timing = Gtk.ToggleButton(label="Timing mode")
        self.timing.connect("toggled", self.on_timing)
        timing.pack_start(self.timing, False, False, 0)
        timing.pack_start(self.button("Tap (Space)", self.tap), False, False, 0)
        timing.pack_start(self.button("Undo (Backspace)", self.untap), False, False, 0)
        timing.pack_start(self.button("Clear times", self.clear), False, False, 0)
        timing.pack_start(self.button("-0.05 s", lambda: self.nudge(-.05)), False, False, 0)
        timing.pack_start(self.button("+0.05 s", lambda: self.nudge(.05)), False, False, 0)
        fixes = Gtk.Box(spacing=8)
        right.pack_start(fixes, False, False, 0)
        fixes.pack_start(self.button("Word done (Tab)", self.word_done), False, False, 0)
        fixes.pack_start(self.button("Redo last line (Shift+Backspace)", self.redo_line), False, False, 0)
        fixes.pack_start(self.button("Move (parentheses) to their tab...", self.move_parens),
                         False, False, 0)
        extra = Gtk.Box(spacing=8)
        right.pack_start(extra, False, False, 0)
        extra.pack_start(Gtk.Label(label="Tap delay (ms)"), False, False, 0)
        self.delay_spin = Gtk.SpinButton.new_with_range(0, 500, 10)
        self.delay_spin.set_value(app.s.get("tap_delay", 100))
        self.delay_spin.set_tooltip_text("Your reaction time. Taps are placed this much earlier.")
        self.delay_spin.connect("value-changed", lambda w: app.s.update(tap_delay=w.get_value()))
        extra.pack_start(self.delay_spin, False, False, 0)
        extra.pack_start(Gtk.Label(label="Speed"), False, False, 0)
        self.speed = Gtk.ComboBoxText()
        for rate in SPEEDS:
            self.speed.append(str(rate), f"{round(rate * 100)}%")
        self.speed.set_active_id("1.0")
        self.speed.set_tooltip_text("Slow the song down while you tap. Times are still saved in "
                                    "real song time, and the tap delay scales with the speed.")
        self.speed.connect("changed", lambda w: self.player.set_rate(float(w.get_active_id())))
        extra.pack_start(self.speed, False, False, 0)
        extra.pack_start(self.button("Shift all times...", self.shift_all), False, False, 0)
        extra.pack_start(self.button("Import LRC...", self.import_lrc), False, False, 0)
        extra.pack_start(self.button("Export LRC...", self.export_lrc), False, False, 0)
        self.hint = Gtk.Label(label="Now: —", xalign=0, ellipsize=3)
        self.hint.set_single_line_mode(True)
        self.combo, self.best, self.last_hit_at, self.pop = 0, 0, 0.0, 0
        self.combo_label = Gtk.Label(xalign=1)
        hint_row = Gtk.Box(spacing=8)
        hint_row.pack_start(self.hint, True, True, 0)
        hint_row.pack_end(self.combo_label, False, False, 0)
        right.pack_start(hint_row, False, False, 0)
        bottom = Gtk.Box()
        bottom.pack_end(self.button("Save", self.save), False, False, 0)
        self.status = Gtk.Label(xalign=0, ellipsize=3)
        bottom.pack_start(self.status, True, True, 0)
        right.pack_start(bottom, False, False, 0)

        self.connect("key-press-event", self.on_key)
        self.connect("delete-event", self.on_close)
        self.timer = GLib.timeout_add(100, self.tick)
        self.draft_timer = GLib.timeout_add_seconds(DRAFT_EVERY, self.autosave_draft)
        self.fill()
        self.show_all()

    @staticmethod
    def button(label, action):
        b = Gtk.Button(label=label)
        b.connect("clicked", lambda *_: action())
        return b

    # ---- songs ----
    def fill(self):
        self.path = None
        for child in self.songs.get_children():
            self.songs.remove(child)
        for path in self.player.tracks:
            label = Gtk.Label(label=os.path.relpath(path, self.app.s["folder"]), xalign=0, ellipsize=3)
            label.set_margin_top(4)
            label.set_margin_bottom(4)
            label.set_margin_start(6)
            self.songs.add(label)
        self.songs.show_all()
        if self.player.tracks:
            self.songs.select_row(self.songs.get_row_at_index(self.player.index))
        else:
            self.status.set_text("No music in this folder.")

    def on_folder(self, chooser):
        if not self.save_if_changed():
            return
        self.app.change_folder(chooser.get_filename())
        self.fill()

    def meta_candidates(self):
        """Where this folder's metadata may live: pleione.json in the music folder,
        then the data-dir copy used when the folder is read-only."""
        folder_file = os.path.join(self.app.s["folder"], META)
        digest = hashlib.sha1(self.app.s["folder"].encode("utf-8")).hexdigest()[:12]
        return [folder_file, os.path.join(ly.data_dir(), f"meta-{digest}.json")]

    def read(self):
        """-> (data, error or None). A broken existing file is reported, not skipped:
        saving over it must never be the thing that destroys its contents."""
        for target in self.meta_candidates():
            if not os.path.exists(target):
                continue
            try:
                with open(target, encoding="utf-8-sig") as f:
                    data = json.load(f)
            except json.JSONDecodeError as error:
                return {}, f"{os.path.basename(target)}, line {error.lineno}: {error.msg}"
            except OSError as error:
                return {}, f"{os.path.basename(target)}: {error}"
            if not isinstance(data, dict):
                return {}, f"{os.path.basename(target)} must hold one {{ ... }} object"
            return data, None
        return {}, None

    def key(self, data):
        relative = os.path.relpath(self.path, self.app.s["folder"])
        base = os.path.basename(self.path)
        return base if relative not in data and base in data else relative

    def on_select(self, _, row):
        if row is None:
            return
        path = self.player.tracks[row.get_index()]
        if path == self.path:
            return
        if not self.save_if_changed():
            # saving was refused (broken pleione.json): stay on the current song
            if self.path in self.player.tracks:
                self.songs.select_row(
                    self.songs.get_row_at_index(self.player.tracks.index(self.path)))
            return
        self.path, self.taps = path, []
        self.sylls.reset()
        if self.player.index != row.get_index():
            self.player.open(row.get_index(), False)
        data, error = self.read()
        entry = data.get(self.key(data), {})
        if isinstance(entry, str):
            entry = {"artist": entry}
        elif not isinstance(entry, dict):
            entry = {}
        self.loading = True
        self.title_entry.set_text(str(entry.get("title", "")))
        self.title_entry.set_placeholder_text("From the file")
        self.artist_entry.set_text(str(entry.get("artist", "")))
        self.artist_entry.set_placeholder_text("From the file")
        saved_fixes = entry.get("syllables")
        self.fix_entry.set_text(ly.format_fixes(saved_fixes if isinstance(saved_fixes, dict) else {}))
        for widget, name in ((self.bpm, "bpm"), (self.offset, "beat_offset")):
            try:
                widget.set_value(float(entry.get(name, 0)))
            except (TypeError, ValueError):
                widget.set_value(0)
        self.drop_entry.set_text(ly.format_drops(ly.clean_drops(entry.get("drops"))))
        self.change_entry.set_text(pb.format_changes(entry.get("bpm_changes")))
        self.event_entry.set_text(pb.format_events(entry.get("events")))
        self.mode_box.set_active_id(pb.clean_mode(entry.get("events_mode")))
        # Lyrics live in song.lrc next to the audio (or the data-dir fallback); rows
        # in pleione.json are only the legacy fallback.
        from_side = False
        rows = entry.get("lyrics", [])
        rows = [str(r) for r in rows] if isinstance(rows, list) else []
        side = ly.read_sidecar(path, fallback_dir=ly.data_dir())
        if side:
            rows, from_side = side, True
        rows2 = entry.get("lyrics2", [])
        rows2 = [str(r) for r in rows2] if isinstance(rows2, list) else []
        side2 = ly.read_sidecar(path, ".parens", ly.data_dir())
        if side2:
            rows2 = side2
        self.tabs.set_current_page(0)
        self.set_rows(rows, 0)
        self.set_rows(rows2, 1)
        if not self.syllable_mode():                  # keep By syllable if that is what you were using
            timed = any(ly.WORD_TAG.search(r) for r in rows + rows2)
            self.mode.set_active_id("word" if timed else "line")
        self.timing.set_active(False)
        self.loading, self.dirty = False, False
        if error:
            self.status.set_text(f"Could not read {META} ({error}). Saving is blocked until it is fixed.")
        elif from_side:
            self.status.set_text("Loaded from the song's .lrc file. Edits save back to it.")
        else:
            self.status.set_text("")
        self.maybe_restore_draft(path)

    def mark(self, *_):
        if not self.loading:
            self.dirty = True

    def mark_drop(self):
        """First press writes the start of a drop at the playhead, the next press its end."""
        now = ly.format_clock(self.player.position())
        text = self.drop_entry.get_text().rstrip().rstrip(",;")
        last = re.split(r"[,;\n]+", text)[-1].strip() if text else ""
        if last.endswith("-"):
            text += now                              # close the open drop
        else:
            text += (", " if text else "") + now + "-"
        self.drop_entry.set_text(text)

    def apply_limits(self):
        """BPM and beat-time boxes follow Extended Limits."""
        wide = bool(self.app.s.get("extended_limits"))
        self.bpm.set_range(0, 1e9 if wide else 300)
        self.offset.set_range(-1e9 if wide else 0, 1e9 if wide else 36000)

    def on_beats(self, *_):
        """Tempo, tempo changes or tapped events were edited: mark it, and let the player show it now."""
        self.mark()
        self.preview_beats()

    def preview_beats(self):
        """Hand the editor's tempo and events to the player while this song is the one playing,
        so a tap is visible straight away. Saving makes it permanent."""
        if self.loading or not self.path:
            return
        p = self.player
        if not (p.tracks and p.tracks[p.index % len(p.tracks)] == self.path):
            return
        p.tempo = pb.TempoMap(self.bpm.get_value(), self.offset.get_value(),
                              pb.parse_changes(self.change_entry.get_text()))
        p.events = pb.EventTrack(pb.parse_events(self.event_entry.get_text()), self.mode_box.get_active_id())

    def mark_change(self):
        """Add a tempo change at the playhead, at the BPM above. Edit the number in the box."""
        when = round(max(0.0, self.player.position()), 2)
        self.add_change(when, self.bpm.get_value())
        self.status.set_text(f"Tempo change added at {ly.format_clock(when)}. Edit its BPM in the box.")

    def add_change(self, when, bpm):
        changes = [c for c in pb.parse_changes(self.change_entry.get_text()) if abs(c[0] - when) > .005]
        changes.append([round(when, 2), round(bpm, 2)])
        self.change_entry.set_text(pb.format_changes(changes))

    def tap_change(self):
        """Tap along to a new tempo. The first tap of a run is where the change starts."""
        if not (self.ensure() and self.player.playing):
            self.status.set_text("Press play first, then tap along from where the tempo changes.")
            return
        now = max(0.0, self.player.position() - self.delay())
        if self.change_taps and not 0 < now - self.change_taps[-1] < 2:
            self.change_taps = []
        if not self.change_taps:
            self.change_start = now
        self.change_taps = (self.change_taps + [now])[-12:]
        if len(self.change_taps) >= 4:
            period = (self.change_taps[-1] - self.change_taps[0]) / (len(self.change_taps) - 1)
            self.add_change(self.change_start, 60 / period)
            self.status.set_text(f"Tempo change at {ly.format_clock(self.change_start)}. Keep tapping to refine it.")
        else:
            self.status.set_text(f"{4 - len(self.change_taps)} more taps...")

    def tap_event(self, kind):
        """Put a glow, slide or burst at the playhead (less your reaction time)."""
        if not (self.ensure() and self.player.playing):
            self.status.set_text("Press play first, then tap the effects in.")
            return
        when = round(max(0.0, self.player.position() - self.delay()), 2)
        events = pb.parse_events(self.event_entry.get_text())
        events.append([when, kind])
        self.event_entry.set_text(pb.format_events(events))
        self.status.set_text(f"{kind.capitalize()} at {ly.format_clock(when)}")

    def on_text(self, *_):
        self.mark()
        self.highlight_state = None           # redo the colours on the next tick

    def use_track(self, number):
        """Show lyric track `number` (0 = main lyrics, 1 = (parentheses)) in the text view."""
        self.track = number
        self.buffer = self.buffers[number]
        self.view.set_buffer(self.buffer)
        tags = self.tags[number]
        self.tag_now, self.tag_last = tags["now"], tags["last"]
        self.tag_next, self.tag_section = tags["next"], tags["section"]
        self.highlight_state, self.last_scroll_row = None, None
        self.sylls.reset()

    def rows(self, track=None):
        """The rows of a track; the one on screen unless a number is given."""
        buf = self.buffer if track is None else self.buffers[track]
        text = buf.get_text(*buf.get_bounds(), True)
        return text.split("\n") if text else []

    def set_rows(self, rows, track=None):
        (self.buffer if track is None else self.buffers[track]).set_text("\n".join(rows))

    def trimmed(self, track):
        rows = [r.rstrip() for r in self.rows(track)]
        while rows and not rows[-1]:
            rows.pop()
        return rows

    def save_if_changed(self, force=False):
        return self.save(force=force) if self.dirty else True

    def save_target(self):
        """pleione.json in the music folder when it exists or can be created there;
        otherwise the data-dir copy for this folder (read-only music folders)."""
        folder_file = self.meta_candidates()[0]
        if os.path.exists(folder_file) or os.access(self.app.s["folder"], os.W_OK):
            return folder_file
        return self.meta_candidates()[1]

    def rotate_backup(self, target):
        """Keep what was there before a save: copy to a timestamped .bak, prune the rest."""
        if not os.path.exists(target):
            return
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        folder = os.path.dirname(target)
        try:
            shutil.copyfile(target, f"{target}.{stamp}.bak")
            base = os.path.basename(target)
            backups = sorted(name for name in os.listdir(folder)
                             if name.startswith(base + ".") and name.endswith(".bak"))
            for name in backups[:-BACKUPS_KEEP]:
                os.remove(os.path.join(folder, name))
        except OSError:
            pass

    def save(self, force=False):
        """Write names/BPM to pleione.json and lyrics to the song's .lrc sidecar.
        A broken pleione.json blocks saving (refuse, explain, offer the file) —
        except on the forced path, where the edits become a draft instead."""
        if self.path is None:
            return True
        target = self.save_target()
        data, error = self.read()
        if error:
            if force:
                self.save_draft()
                return True
            self.show_save_blocked(error)
            return False
        key = self.key(data)
        old = data.get(key)
        entry = dict(old) if isinstance(old, dict) else {}
        values = {"title": self.title_entry.get_text().strip(),
                  "artist": self.artist_entry.get_text().strip(),
                  "bpm": round(self.bpm.get_value(), 1),
                  "beat_offset": round(self.offset.get_value(), 2),
                  "syllables": ly.parse_fixes(self.fix_entry.get_text()),
                  "drops": ly.parse_drops(self.drop_entry.get_text()),
                  "bpm_changes": pb.parse_changes(self.change_entry.get_text()),
                  "events": pb.parse_events(self.event_entry.get_text()),
                  "events_mode": "override" if self.mode_box.get_active_id() == "override" else ""}
        for name, value in values.items():
            if value:
                entry[name] = value
            else:
                entry.pop(name, None)
        if entry:
            data[key] = entry
        else:
            data.pop(key, None)
        try:
            self.rotate_backup(target)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            os.replace(target + ".tmp", target)
        except OSError as error:
            if force:                       # SIGTERM: a draft is better than a stall
                self.save_draft()
                return True
            self.status.set_text(f"Could not save: {error}")
            return False
        written = self.save_sidecars()
        self.dirty = False
        self.clear_draft()
        self.player.reload_meta()
        self.status.set_text("Saved" if written else "Saved names, but no .lrc was writable")
        return True

    def save_sidecars(self):
        """Lyrics to song.lrc (song.parens.lrc for the ( ) tab) next to the audio;
        the data dir when the folder is read-only. -> True if nothing needed writing
        or at least one file was written."""
        fallback = ly.data_dir()
        main, parens = self.trimmed(0), self.trimmed(1)
        used = ly.write_sidecar(self.path, main, fallback_dir=fallback)
        used2 = ly.write_sidecar(self.path, parens, ".parens", fallback)
        if not main and not parens:
            return True
        return bool(used or used2)

    def show_save_blocked(self, error):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True,
                                   text=f"{META} cannot be read, so saving is blocked.")
        dialog.format_secondary_text(
            f"The error: {error}\n\n"
            "Nothing was written, so the file keeps whatever it still holds. "
            "Fix it (one {{ ... }} JSON object) or move it away, then save again.")
        dialog.add_buttons("Open file", Gtk.ResponseType.ACCEPT, "OK", Gtk.ResponseType.OK)
        answer = dialog.run()
        dialog.destroy()
        if answer == Gtk.ResponseType.ACCEPT:
            target = next((c for c in self.meta_candidates() if os.path.exists(c)), None)
            if target:
                Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(target, None), None)

    # ---- drafts: a crash mid-timing loses nothing ----
    def draft_file(self, path=None):
        path = path or self.path
        if not path:
            return None
        digest = hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]
        return os.path.join(ly.data_dir(), "drafts", digest + ".json")

    def draft_state(self):
        return {"path": self.path, "title": self.title_entry.get_text(),
                "artist": self.artist_entry.get_text(),
                "bpm": self.bpm.get_value(), "beat_offset": self.offset.get_value(),
                "fixes": self.fix_entry.get_text(), "drops": self.drop_entry.get_text(),
                "changes": self.change_entry.get_text(), "events": self.event_entry.get_text(),
                "events_mode": self.mode_box.get_active_id(),
                "rows0": self.rows(0), "rows1": self.rows(1)}

    def save_draft(self):
        """The unsaved editor state, rewritten every DRAFT_EVERY seconds while dirty."""
        if not (self.path and self.dirty):
            return True
        name = self.draft_file()
        try:
            os.makedirs(os.path.dirname(name), exist_ok=True)
            with open(name + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.draft_state(), f, ensure_ascii=False)
            os.replace(name + ".tmp", name)
            return True
        except OSError:
            return False

    def autosave_draft(self):
        self.save_draft()
        return True

    def clear_draft(self):
        name = self.draft_file()
        if name:
            try:
                os.remove(name)
            except OSError:
                pass

    def maybe_restore_draft(self, path):
        """A draft means the last session ended (crash, SIGTERM) before a save."""
        name = self.draft_file(path)
        if not name or not os.path.exists(name):
            return
        try:
            with open(name, encoding="utf-8") as f:
                draft = json.load(f)
            if not isinstance(draft, dict):
                raise ValueError("not a JSON object")
        except (OSError, ValueError):
            self.clear_draft()
            return
        when = datetime.datetime.fromtimestamp(os.path.getmtime(name)).strftime("%Y-%m-%d %H:%M")
        ask = Gtk.MessageDialog(transient_for=self, modal=True,
                                text="Recover unsaved edits?")
        ask.format_secondary_text(f"This song has unsaved changes from {when} "
                                  "(the editor or player quit before saving). Recover them?")
        ask.add_buttons("Discard", Gtk.ResponseType.REJECT, "Recover", Gtk.ResponseType.ACCEPT)
        answer = ask.run()
        ask.destroy()
        if answer == Gtk.ResponseType.ACCEPT:
            self.apply_draft(draft)
        else:
            self.clear_draft()

    def apply_draft(self, draft):
        self.loading = True
        self.title_entry.set_text(str(draft.get("title", "")))
        self.artist_entry.set_text(str(draft.get("artist", "")))
        try:
            self.bpm.set_value(float(draft.get("bpm", 0)))
            self.offset.set_value(float(draft.get("beat_offset", 0)))
        except (TypeError, ValueError):
            pass
        self.fix_entry.set_text(str(draft.get("fixes", "")))
        self.drop_entry.set_text(str(draft.get("drops", "")))
        self.change_entry.set_text(str(draft.get("changes", "")))
        self.event_entry.set_text(str(draft.get("events", "")))
        self.mode_box.set_active_id(pb.clean_mode(draft.get("events_mode")))
        self.set_rows([str(r) for r in draft.get("rows0", [])], 0)
        self.set_rows([str(r) for r in draft.get("rows1", [])], 1)
        self.loading, self.dirty = False, True
        self.status.set_text("Recovered unsaved edits. Save to keep them.")

    # ---- playback and timing ----
    def ensure(self):
        """Make sure the player is on the song being edited."""
        if self.path not in self.player.tracks:
            return False
        index = self.player.tracks.index(self.path)
        if self.player.index != index:
            self.player.open(index, False)
        return True

    def play(self):
        if self.ensure():
            self.player.toggle()

    def jump(self, by):
        if self.ensure():
            self.player.seek(0 if by is None else max(0, self.player.position() + by))

    def tap_beat(self):
        if not (self.ensure() and self.player.playing):
            self.status.set_text("Press play first, then tap along.")
            return
        now = max(0.0, self.player.position() - self.delay())
        if self.taps and not 0 < now - self.taps[-1] < 2:
            self.taps = []
        self.taps = (self.taps + [now])[-12:]
        if len(self.taps) >= 4:
            period = (self.taps[-1] - self.taps[0]) / (len(self.taps) - 1)
            self.bpm.set_value(60 / period)
            self.offset.set_value(now)
            self.status.set_text("BPM set. Keep tapping to refine it.")
        else:
            self.status.set_text(f"{4 - len(self.taps)} more taps...")

    # ---- combo meter (visual candy only; it never changes what gets saved) ----
    def combo_hit(self):
        now = GLib.get_monotonic_time() / 1e6
        self.combo = self.combo + 1 if self.combo and now - self.last_hit_at < COMBO_GAP else 1
        self.last_hit_at = now
        self.best = max(self.best, self.combo)
        self.pop = 4                                  # a few ticks of "bigger" after each tap
        self.draw_combo()

    def combo_reset(self):
        self.combo, self.pop = 0, 0
        self.draw_combo()

    def draw_combo(self):
        if not self.timing.get_active():
            markup = ""
        elif self.combo < 2:
            markup = f"<span alpha='40%'>best x{self.best}</span>" if self.best >= 2 else ""
        else:
            name, colour = next(((n, c) for need, n, c in COMBO_TIERS if self.combo >= need), ("", None))
            size = (12 + min(self.combo // 4, 12) + (3 if self.pop else 0)) * 1024
            fill = f" foreground='{colour}'" if colour else ""
            markup = (f"<span size='{size}' weight='bold'{fill}>x{self.combo}</span>"
                      f"  <small>{name}</small>  <span alpha='40%'>best x{self.best}</span>")
        if markup != getattr(self, "combo_markup", None):
            self.combo_markup = markup
            self.combo_label.set_markup(markup)

    def by_word(self):
        """Word-level times: both "By word" and "By syllable" write <time> tags."""
        return self.mode.get_active_id() in ("word", "syllable")

    def syllable_mode(self):
        return self.mode.get_active_id() == "syllable"

    def fix_map(self):
        """Syllable fixes in force: the ones for every song (Settings), then this song's own."""
        everywhere = self.app.s.get("syllable_fixes")
        merged = dict(everywhere) if isinstance(everywhere, dict) else {}
        merged.update(ly.parse_fixes(self.fix_entry.get_text()))
        return merged

    def on_mode(self, *_):
        self.sylls.reset()
        self.highlight_state = None
        if self.timing.get_active():
            self.on_timing(self.timing)
        self.tick()

    def on_timing(self, button):
        on = button.get_active()
        self.view.set_editable(not on)
        self.sylls.reset()
        self.combo_reset()
        if on:
            button.grab_focus()
            if self.syllable_mode():
                self.status.set_text("Tap Space (or D F J K Z X) on every sung syllable. Tab = this word is done early. "
                                     "Backspace undoes one tap, Shift+Backspace redoes the last line.")
            else:
                self.status.set_text("Press play, then Space (or D F J K Z X) as each line or word starts. "
                                     "Left/Right: rewind 3 s / skip 3 s.  [ ]: nudge the last time.  "
                                     "Shift+Backspace redoes the last line.")

    def tap(self):
        if not (self.ensure() and self.player.playing):
            self.status.set_text("Press play first, then tap.")
            return
        now = max(0.0, self.player.position() - self.delay())
        before = self.rows()
        if self.syllable_mode():
            self.sylls.fixes = self.fix_map()
            rows, ok = self.sylls.tap(before, now)
        else:
            rows, ok = ly.tap(before, now, self.by_word())
        if ok:
            if rows != before:                       # a counted-only syllable tap changes nothing
                self.set_rows(rows)
            self.combo_hit()
            self.tick()
        else:
            self.status.set_text("Everything is timed.")

    def move_parens(self):
        """Cut (parenthesis) text out of the main lyrics and append it to the ( ) tab."""
        main, back, moved, skipped = ly.split_parens(self.rows(0))
        left = f" {skipped} line(s) that already have times were left alone." if skipped else ""
        if not moved:
            self.status.set_text("No (parentheses) to move." + left)
            return
        ask = Gtk.MessageDialog(transient_for=self, modal=True, buttons=Gtk.ButtonsType.OK_CANCEL,
                                text=f"Move the (parentheses) from {moved} line(s) to the ( ) tab?")
        ask.format_secondary_text("They are cut out of the main lyrics and added to the end of the "
                                  "( ) tab, where you time them separately. Lines that already have "
                                  "times are left alone.")
        agreed = ask.run() == Gtk.ResponseType.OK
        ask.destroy()
        if not agreed:
            return
        existing = self.rows(1)
        if any(r.strip() for r in existing):
            back = self.trimmed(1) + back
        self.set_rows(main, 0)
        self.set_rows(back, 1)
        self.status.set_text(f"Moved {moved} line(s). Open the ( ) Parentheses tab to time them." + left)

    def word_done(self):
        """By syllable: the word had fewer syllables than counted, so move on to the next word."""
        if self.syllable_mode() and self.sylls.finish_word():
            self.tick()

    def redo_line(self):
        """Wipe the times of the last timed line and replay from just before it."""
        rows, first = ly.undo_line(self.rows(), self.by_word())
        if first is None:
            self.status.set_text("Nothing is timed yet.")
            return
        self.sylls.reset()
        self.combo_reset()
        self.set_rows(rows)
        if self.ensure():
            self.player.seek(max(0.0, first - 1.5))
        self.status.set_text("Last line cleared. Playing from just before it; tap it again.")
        self.tick()

    def delay(self):
        # Your reaction time is real time; at 50% speed it only covers half as much song.
        return self.delay_spin.get_value() / 1000 * self.player.rate

    def nudge(self, delta):
        """Move the last tapped time a little: fixes a tap that landed early or late."""
        rows, when = ly.nudge(self.rows(), self.by_word(), delta)
        if when is None:
            self.status.set_text("Nothing is timed yet.")
            return
        self.set_rows(rows)
        self.status.set_text(f"Last time is now {ly.stamp(when)}")
        self.tick()

    def shift_all(self):
        dialog = Gtk.Dialog(title="Shift all times", transient_for=self, modal=True)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Shift", Gtk.ResponseType.OK)
        spin = Gtk.SpinButton.new_with_range(-60, 60, .05)
        spin.set_digits(2)
        area = dialog.get_content_area()
        area.set_border_width(12)
        area.set_spacing(8)
        area.add(Gtk.Label(label="Seconds to add to every time (negative = earlier):", xalign=0))
        area.add(spin)
        dialog.show_all()
        if dialog.run() == Gtk.ResponseType.OK and spin.get_value():
            for track in (0, 1):                       # both tabs move together
                self.set_rows(ly.shift_rows(self.rows(track), spin.get_value()), track)
            self.status.set_text(f"Shifted every time by {spin.get_value():+.2f} s")
            self.tick()
        dialog.destroy()

    def lrc_dialog(self, title, action, accept):
        dialog = Gtk.FileChooserDialog(title=title, transient_for=self, action=action)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, accept, Gtk.ResponseType.OK)
        lrc = Gtk.FileFilter()
        lrc.set_name("Lyrics (.lrc)")
        lrc.add_pattern("*.lrc")
        lrc.add_pattern("*.LRC")
        dialog.add_filter(lrc)
        dialog.set_current_folder(os.path.dirname(self.path))
        return dialog

    def import_lrc(self):
        if self.path is None:
            return
        dialog = self.lrc_dialog("Import LRC", Gtk.FileChooserAction.OPEN, "Import")
        dialog.set_current_folder(os.path.dirname(self.path))
        name = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not name:
            return
        try:
            text, encoding = ly.read_text(name)
            rows = ly.from_lrc(text)
        except OSError as error:
            self.status.set_text(f"Could not read that file: {error}")
            return
        if any(r.strip() for r in self.rows(0)):
            ask = Gtk.MessageDialog(transient_for=self, modal=True, buttons=Gtk.ButtonsType.OK_CANCEL,
                                    text="Replace the main lyrics in the editor with this file?")
            replace = ask.run() == Gtk.ResponseType.OK
            ask.destroy()
            if not replace:
                return
        self.tabs.set_current_page(0)
        self.set_rows(rows, 0)
        self.sylls.reset()
        note = "" if encoding == "utf-8" else f" (not UTF-8; read as {encoding})"
        self.status.set_text(f"Imported {os.path.basename(name)}{note}. Save to keep it.")
        self.tick()

    def export_lrc(self):
        if self.path is None:
            return
        dialog = self.lrc_dialog("Export LRC", Gtk.FileChooserAction.SAVE, "Export")
        dialog.set_do_overwrite_confirmation(True)
        dialog.set_current_name(os.path.splitext(os.path.basename(self.path))[0] + ".lrc")
        name = dialog.get_filename() if dialog.run() == Gtk.ResponseType.OK else None
        dialog.destroy()
        if not name:
            return
        title = self.title_entry.get_text().strip() or self.player.title
        artist = self.artist_entry.get_text().strip() or self.player.artist
        try:
            with open(name, "w", encoding="utf-8") as f:
                f.write(ly.to_lrc(self.rows(0), title, artist))
            self.status.set_text(f"Exported {os.path.basename(name)} (main lyrics only; "
                                 "untimed lines are left out).")
        except OSError as error:
            self.status.set_text(f"Could not export: {error}")

    def untap(self):
        self.combo_reset()                                    # undoing breaks the combo, obviously
        if self.syllable_mode():
            self.set_rows(self.sylls.undo(self.rows()))   # steps back one tap, counted or timed
        else:
            self.set_rows(ly.undo(self.rows(), self.by_word()))
        self.tick()

    def clear(self):
        ask = Gtk.MessageDialog(transient_for=self, modal=True, buttons=Gtk.ButtonsType.OK_CANCEL,
                                text="Remove all lyric times on this tab?"
                                     if self.track else "Remove all lyric times on the main lyrics tab?")
        if ask.run() == Gtk.ResponseType.OK:
            self.set_rows(ly.clear(self.rows()))
            self.sylls.reset()
            self.tick()
        ask.destroy()

    def on_key(self, _, event):
        if event.state & Gdk.ModifierType.CONTROL_MASK and event.keyval in (Gdk.KEY_s, Gdk.KEY_S):
            self.save()
            return True
        typing = isinstance(self.get_focus(), (Gtk.Entry, Gtk.TextView))
        if (self.event_keys.get_active() and not typing and not self.timing.get_active()
                and not event.state & Gdk.ModifierType.CONTROL_MASK):
            kind = {Gdk.KEY_1: "glow", Gdk.KEY_2: "slide", Gdk.KEY_3: "burst"}.get(event.keyval)
            if kind:
                self.tap_event(kind)
                return True
        if not self.timing.get_active() or isinstance(self.get_focus(), Gtk.Entry):
            return False
        if event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):      # re-listen to the last bit
            self.jump(-3 if event.keyval == Gdk.KEY_Left else 3)
            return True
        if event.keyval in (Gdk.KEY_bracketleft, Gdk.KEY_bracketright):
            self.nudge(-.05 if event.keyval == Gdk.KEY_bracketleft else .05)
            return True
        if Gdk.keyval_to_lower(event.keyval) in TAP_KEYS and not event.state & Gdk.ModifierType.CONTROL_MASK:
            self.tap()
            return True
        if event.keyval == Gdk.KEY_BackSpace:
            if event.state & Gdk.ModifierType.SHIFT_MASK:
                self.redo_line()
            else:
                self.untap()
            return True
        if event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            self.word_done()
            return True                       # keep Tab from moving the focus while timing
        return False

    @staticmethod
    def last_marked(rows, by_word):
        for i in range(len(rows) - 1, -1, -1):
            row = rows[i]
            if by_word:
                tags = list(ly.WORD_TAG.finditer(row))
                if tags:
                    tag = tags[-1]
                    m = re.match(r"\s*([^\s<{]+)", row[tag.end():])
                    if m:
                        return i, tag.end() + m.start(1), tag.end() + m.end(1), m.group(1), tag.group(0)[1:-1]
                    return i, tag.start(), tag.end(), "", tag.group(0)[1:-1]
            else:
                head = ly.LINE_TAG.match(row)
                if head and row[head.end():].strip():
                    text = row[head.end():].strip()
                    shown = ly.SYL_TAG.sub("", text)
                    start = head.end() + (len(row[head.end():]) - len(row[head.end():].lstrip()))
                    return i, start, start + len(text), shown, head.group(0).strip()[1:-1]
        return None

    @staticmethod
    def current_at(rows, t, by_word):
        best = None
        for i, row in enumerate(rows):
            head = ly.LINE_TAG.match(row)
            if not head and not ly.WORD_TAG.search(row):
                continue
            if not by_word:
                if head:
                    when = ly.seconds(head)
                    body = row[head.end():].strip()
                    if when <= t and (best is None or when >= best[0]):
                        if body:
                            start = head.end() + (len(row[head.end():]) - len(row[head.end():].lstrip()))
                            best = (when, i, start, start + len(body), ly.SYL_TAG.sub("", body))
                        else:
                            best = (when, i, 0, 0, "")
                continue
            cur_time = ly.seconds(head) if head else None
            pos = head.end() if head else 0
            if head and not row[pos:].strip() and cur_time <= t and (best is None or cur_time >= best[0]):
                best = (cur_time, i, 0, 0, "")
                continue
            for gap in list(ly.SPLIT.finditer(row, pos)) + [None]:
                end = gap.start() if gap else len(row)
                if end > pos and cur_time is not None:
                    if cur_time <= t and (best is None or cur_time >= best[0]):
                        word = ly.SYL_TAG.sub("", row[pos:end])
                        best = (cur_time, i, pos, end, word)
                if gap:
                    if gap.group(1):
                        cur_time = ly.seconds(ly.WORD_TAG.match(gap.group(1)))
                    pos = gap.end()
        return best[1:] if best and best[4] else None

    def _line_iters(self, row_i, c0, c1):
        res = self.buffer.get_iter_at_line(row_i)
        it = res[1] if isinstance(res, tuple) else res
        end_it = it.copy()
        if not end_it.ends_line():
            end_it.forward_to_line_end()
        max_off = end_it.get_line_offset()
        it0, it1 = it.copy(), it.copy()
        it0.set_line_offset(max(0, min(c0, max_off)))
        it1.set_line_offset(max(0, min(c1, max_off)))
        return it0, it1

    @staticmethod
    def is_lyric(row):
        if not row.strip():
            return False
        return bool(ly.LINE_TAG.match(row)) or not (ly.OFFSET_TAG.match(row) or ly.META_TAG.match(row)
                                                    or ly.is_section(row))

    def show_place(self, rows, by_word, found, last_hit):
        """The big panel: the word to tap, how many syllable taps it needs, and where you are."""
        if not self.timing.get_active():
            self.put_big("<span alpha='55%'>Turn on Timing mode, press play, then tap Space.</span>")
            return
        esc = GLib.markup_escape_text
        syll = self.syllable_mode()
        counting = syll and self.sylls.left > 0 and last_hit and last_hit[3]
        if not found and not counting:
            self.put_big("<span size='x-large' weight='bold'>All lyrics are timed.</span>")
            return

        def plain(text):
            text = ly.SYL_TAG.sub("", ly.WORD_TAG.sub("", ly.LINE_TAG.sub("", text, count=1)))
            return esc(text.strip())

        if counting:                      # still on the word whose syllables are being tapped
            ri, start, end, word = last_hit[0], last_hit[1], last_hit[2], last_hit[3]
            done = self.sylls.total - self.sylls.left
            beats = "●" * done + "○" * self.sylls.left
            note = f"tap {self.sylls.left} more, or Tab if the word is finished"
        else:
            ri, start, text = found
            if by_word:
                end = start + len(text)
                word = text
            else:
                start, word = len(rows[ri]) - len(rows[ri].lstrip()), text
                end = start + len(word)
            beats = "○" * ly.syllables(word, self.fix_map()) if syll else ""
            note = "taps for this word" if syll else ""
        row = rows[ri]
        if by_word:
            body = ly.LINE_TAG.sub("", row, count=1)
            before_words = ly.WORD_TAG.sub("", ly.LINE_TAG.sub("", row[:start], count=1)).split()
            total_words = len(ly.WORD_TAG.sub("", body).split())
            place_word = f" · word {len(before_words) + 1} of {total_words}"
            lead, tail = row[:start], row[end:]
        else:
            place_word, lead, tail = "", "", ""
        lyric_rows = [n for n, r in enumerate(rows) if self.is_lyric(r)]
        line_no = sum(1 for n in lyric_rows if n <= ri)
        following = next((plain(rows[n]) for n in lyric_rows if n > ri), "")
        place = f"Line {line_no} of {len(lyric_rows)}{place_word}"
        section = ly.section_at(rows, ri)             # the [tag] in effect until the next one
        if section:
            place += f" · [{section}]"
        if self.track:
            place = "( ) tab · " + place

        big = (f"<span alpha='50%'>{plain(lead)} </span>"
               f"<span size='xx-large' weight='bold' background='#7A5A1E' foreground='#FFFFFF'> "
               f"{esc(word.strip())} </span>"
               f"<span alpha='50%'> {plain(tail)}</span>")
        beat_line = f"<span size='x-large'>{beats}</span>  <small>{esc(note)}</small>\n" if beats else ""
        self.put_big(
            f"{big}\n{beat_line}"
            f"<small><b>{esc(place)}</b></small>\n"
            f"<span alpha='45%'>next: {following}</span>")

    def put_big(self, markup):
        """Set the panel text only when it changed (tick runs ten times a second)."""
        if markup != getattr(self, "big_markup", None):
            self.big_markup = markup
            self.big.set_markup(markup)

    def tick(self):
        if self.combo and GLib.get_monotonic_time() / 1e6 - self.last_hit_at > COMBO_GAP:
            self.combo_reset()                                # you stopped tapping
        elif self.pop:
            self.pop -= 1
            self.draw_combo()
        t = self.player.position()
        self.clock.set_text(ly.stamp(t))
        rows = self.rows()
        by_word = self.by_word()
        now_hit = self.current_at(rows, t, by_word)
        last_hit = self.last_marked(rows, by_word)
        found = ly.find_next(rows, by_word)

        self.hint.set_text(f"Now: {now_hit[3]}" if now_hit else "Now: —")
        self.show_place(rows, by_word, found, last_hit)

        now_span = now_hit[:3] if now_hit else None
        last_span = last_hit[:3] if last_hit else None
        if found:
            fi, fat, ftext = found
            if not by_word:
                row = rows[fi]
                fat = len(row) - len(row.lstrip())
            next_span = (fi, fat, fat + len(ftext))
        else:
            next_span = None

        state = (now_span, last_span, next_span)
        line_count = self.buffer.get_line_count()
        if state != self.highlight_state:
            self.highlight_state = state
            b_start, b_end = self.buffer.get_bounds()
            for tag in (self.tag_now, self.tag_last, self.tag_next, self.tag_section):
                self.buffer.remove_tag(tag, b_start, b_end)
            for ri, row in enumerate(rows):               # tint the [Section] lines
                if ri < line_count and ly.is_section(row):
                    it0, it1 = self._line_iters(ri, 0, len(row))
                    self.buffer.apply_tag(self.tag_section, it0, it1)

            def apply_span(tag, span):
                if span is None:
                    return
                ri, c0, c1 = span
                if 0 <= ri < line_count and c1 > c0:
                    it0, it1 = self._line_iters(ri, c0, c1)
                    self.buffer.apply_tag(tag, it0, it1)

            apply_span(self.tag_next, next_span)
            apply_span(self.tag_last, last_span)
            if now_span and now_span != last_span:
                apply_span(self.tag_now, now_span)

        follow_span = next_span if self.timing.get_active() and next_span else now_span
        if (self.timing.get_active() or self.player.playing) and follow_span and self.view.get_realized():
            ri = follow_span[0]
            if ri != self.last_scroll_row and 0 <= ri < line_count:
                self.last_scroll_row = ri
                ahead_ri = min(line_count - 1, ri + 5)
                it_ahead, _ = self._line_iters(ahead_ri, 0, 0)
                it_cur, _ = self._line_iters(ri, follow_span[1], follow_span[2])
                self.view.scroll_to_iter(it_ahead, 0.05, False, 0.0, 1.0)
                self.view.scroll_to_iter(it_cur, 0.05, False, 0.0, 0.0)
        return True

    def on_close(self, *_):
        if not self.save_if_changed():
            return True
        self.player.hold = False
        if self.player.rate != 1.0:                # back to normal speed for regular listening
            self.player.set_rate(1.0)
        GLib.source_remove(self.timer)
        GLib.source_remove(self.draft_timer)
        self.app.editor = None
        return False
