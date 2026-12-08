"""Find-song window: type part of a title, artist or file name, press Enter to play."""
import os

from gi.repository import Gdk, GLib, Gtk


class Picker(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Find a song")
        self.app = app
        self.set_default_size(460, 520)
        self.set_border_width(10)
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(box)
        self.entry = Gtk.SearchEntry(placeholder_text="Type a title, artist or file name")
        box.pack_start(self.entry, False, False, 0)
        self.list = Gtk.ListBox()
        self.list.set_filter_func(self.visible)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.list)
        box.pack_start(scroll, True, True, 0)

        self.fill()

        self.entry.connect("search-changed", self.refilter)
        self.entry.connect("activate", self.play_selected)
        self.entry.connect("key-press-event", self.on_entry_key)
        self.list.connect("row-activated", self.play_row)
        self.connect("key-press-event", self.on_key)
        self.connect("destroy", self.on_destroy)
        self.show_all()
        current = self.list.get_row_at_index(self.app.player.index)
        if current:
            self.list.select_row(current)
            GLib.idle_add(current.grab_focus)       # scrolls the current song into view
            GLib.idle_add(self.entry.grab_focus)

    def fill(self):
        """(Re)build the list from the player's songs. Also called after a rescan or a new
        folder, so the window never keeps rows for songs that are no longer there."""
        player = self.app.player
        for row in self.list.get_children():
            self.list.remove(row)
        for path in player.tracks:
            title, artist = player.label_for(path)
            row = Gtk.ListBoxRow()
            row.path = path                         # find the song by name when clicked, not by position
            row.haystack = f"{title} {artist} {os.path.relpath(path, self.app.s['folder'])}".lower()
            label = Gtk.Label(xalign=0, ellipsize=3, margin=5)
            label.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>   "
                             f"<small>{GLib.markup_escape_text(artist)}</small>")
            row.add(label)
            self.list.add(row)
        if not player.tracks:
            self.list.add(Gtk.Label(label="No music found.", margin=12))
        self.list.show_all()
        if self.entry.get_text().strip():
            self.refilter()                         # keep what was typed
        else:
            current = self.list.get_row_at_index(player.index) if player.tracks else None
            if current:
                self.list.select_row(current)

    def refresh_row(self, path):
        """One song's tags arrived from the background scan: relabel just that row."""
        for row in self.list.get_children():
            if getattr(row, "path", None) != path:
                continue
            title, artist = self.app.player.label_for(path)
            row.haystack = f"{title} {artist} {os.path.relpath(path, self.app.s['folder'])}".lower()
            label = row.get_child()
            if isinstance(label, Gtk.Label):
                label.set_markup(f"<b>{GLib.markup_escape_text(title)}</b>   "
                                 f"<small>{GLib.markup_escape_text(artist)}</small>")
            break

    def visible(self, row):
        words = self.entry.get_text().lower().split()
        text = getattr(row, "haystack", "")
        return all(word in text for word in words)

    def refilter(self, *_):
        self.list.invalidate_filter()
        for row in self.list.get_children():
            if getattr(row, "haystack", None) is not None and self.visible(row):
                self.list.select_row(row)           # Enter then plays the top match
                break

    def first_visible(self):
        selected = self.list.get_selected_row()
        if selected is not None and self.visible(selected):
            return selected
        return next((r for r in self.list.get_children()
                     if getattr(r, "haystack", None) is not None and self.visible(r)), None)

    def play_selected(self, *_):
        row = self.first_visible()
        if row:
            self.play_row(self.list, row)

    def play_row(self, _list, row):
        player = self.app.player
        path = getattr(row, "path", None)
        if path not in player.tracks:               # the "No music found" row, or a song that has gone
            return
        player.play_index(player.tracks.index(path))
        self.destroy()

    def on_entry_key(self, _entry, event):
        if event.keyval == Gdk.KEY_Down:
            row = self.first_visible()
            if row:
                row.grab_focus()
            return True
        return False

    def on_key(self, _win, event):
        if event.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        return False

    def on_destroy(self, *_):
        if self.app.picker is self:
            self.app.picker = None
