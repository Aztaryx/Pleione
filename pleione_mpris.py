"""MPRIS2 for Pleione.

Registers org.mpris.MediaPlayer2.pleione on the session bus, so keyboard media
keys, `playerctl` and panel plugins (Xfce's PulseAudio / mpris plugins, KDE
Connect, ...) can play, pause, skip, seek and set the volume. If the bus is not
available the player simply runs without it.
"""
import hashlib
import os

from gi.repository import Gio, GLib

BUS_NAME = "org.mpris.MediaPlayer2.pleione"
PATH = "/org/mpris/MediaPlayer2"
ROOT = "org.mpris.MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPS = "org.freedesktop.DBus.Properties"
NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"

XML = """
<node>
  <interface name="org.mpris.MediaPlayer2">
    <method name="Raise"/>
    <method name="Quit"/>
    <property name="CanQuit" type="b" access="read"/>
    <property name="CanRaise" type="b" access="read"/>
    <property name="HasTrackList" type="b" access="read"/>
    <property name="Identity" type="s" access="read"/>
    <property name="SupportedUriSchemes" type="as" access="read"/>
    <property name="SupportedMimeTypes" type="as" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek"><arg direction="in" type="x" name="Offset"/></method>
    <method name="SetPosition">
      <arg direction="in" type="o" name="TrackId"/>
      <arg direction="in" type="x" name="Position"/>
    </method>
    <signal name="Seeked"><arg type="x" name="Position"/></signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Rate" type="d" access="read"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="MinimumRate" type="d" access="read"/>
    <property name="MaximumRate" type="d" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
    <property name="CanControl" type="b" access="read"/>
  </interface>
</node>
"""

LOOP_OUT = {"off": "None", "all": "Playlist", "one": "Track"}
LOOP_IN = {v: k for k, v in LOOP_OUT.items()}


class Mpris:
    def __init__(self, app):
        self.app, self.conn, self.regs, self.last = app, None, [], None
        self.node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.owner = Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.NONE,
                                      self.on_bus, lambda *_: None, lambda *_: None)

    def close(self):
        if self.conn:
            for reg in self.regs:
                self.conn.unregister_object(reg)
        self.regs, self.conn = [], None
        Gio.bus_unown_name(self.owner)

    def on_bus(self, conn, _name):
        self.conn = conn
        for info in self.node.interfaces:
            self.regs.append(conn.register_object(PATH, info, self.on_call,
                                                  self.on_get, self.on_set))

    # ---- properties ----
    def metadata(self):
        p = self.app.player
        if not p.tracks:
            return GLib.Variant("a{sv}", {"mpris:trackid": GLib.Variant("o", NO_TRACK)})
        data = {
            "mpris:trackid": GLib.Variant("o", f"/org/pleione/track/{p.index}"),
            "xesam:title": GLib.Variant("s", p.title),
            "xesam:artist": GLib.Variant("as", [p.artist]),
            "xesam:url": GLib.Variant("s", GLib.filename_to_uri(p.tracks[p.index], None)),
        }
        if getattr(p, "album", ""):
            data["xesam:album"] = GLib.Variant("s", p.album)
        if getattr(p, "cover_data", None):
            art = self._art_uri(p.cover_data)
            if art:
                data["mpris:artUrl"] = GLib.Variant("s", art)
        length = p.duration()
        if length:
            data["mpris:length"] = GLib.Variant("x", int(length * 1e6))
        return GLib.Variant("a{sv}", data)

    @staticmethod
    def _art_uri(data):
        """Persist embedded artwork under the user cache so MPRIS panels can load it."""
        if data.startswith(b"\xff\xd8\xff"):
            ext = ".jpg"
        elif data.startswith(b"\x89PNG\r\n\x1a\n"):
            ext = ".png"
        elif data[:6] in (b"GIF87a", b"GIF89a"):
            ext = ".gif"
        elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            ext = ".webp"
        else:
            ext = ".img"
        root = os.path.join(GLib.get_user_cache_dir(), "pleione", "art")
        name = hashlib.sha1(data).hexdigest() + ext
        path = os.path.join(root, name)
        try:
            os.makedirs(root, exist_ok=True)
            if not os.path.exists(path):
                with open(path + ".tmp", "wb") as stream:
                    stream.write(data)
                os.replace(path + ".tmp", path)
            return GLib.filename_to_uri(path, None)
        except OSError:
            return None

    def emit_seeked(self, position=None):
        if not self.conn:
            return
        seconds = self.app.player.position() if position is None else max(0.0, float(position))
        self.conn.emit_signal(None, PATH, PLAYER, "Seeked",
                              GLib.Variant("(x)", (int(seconds * 1e6),)))

    def values(self, iface):
        p, s = self.app.player, self.app.s
        if iface == ROOT:
            return {"CanQuit": GLib.Variant("b", True), "CanRaise": GLib.Variant("b", True),
                    "HasTrackList": GLib.Variant("b", False),
                    "Identity": GLib.Variant("s", "Pleione"),
                    "SupportedUriSchemes": GLib.Variant("as", ["file"]),
                    "SupportedMimeTypes": GLib.Variant("as", [])}
        have = bool(p.tracks)
        status = "Playing" if p.playing else ("Stopped" if not have or p.stopped else "Paused")
        return {"PlaybackStatus": GLib.Variant("s", status),
                "LoopStatus": GLib.Variant("s", LOOP_OUT.get(s["repeat"], "Playlist")),
                "Rate": GLib.Variant("d", 1.0), "MinimumRate": GLib.Variant("d", 1.0),
                "MaximumRate": GLib.Variant("d", 1.0),
                "Shuffle": GLib.Variant("b", bool(s["shuffle"])),
                "Metadata": self.metadata(),
                "Volume": GLib.Variant("d", float(s["volume"])),
                "Position": GLib.Variant("x", 0 if p.stopped else int(p.position() * 1e6)),
                "CanGoNext": GLib.Variant("b", have), "CanGoPrevious": GLib.Variant("b", have),
                "CanPlay": GLib.Variant("b", have), "CanPause": GLib.Variant("b", have),
                "CanSeek": GLib.Variant("b", have), "CanControl": GLib.Variant("b", True)}

    def on_get(self, _conn, _sender, _path, iface, prop):
        return self.values(iface).get(prop)

    def on_set(self, _conn, _sender, _path, iface, prop, value):
        app = self.app
        if iface != PLAYER:
            return False
        if prop == "Volume":
            app.player.set_volume(value.get_double())
            app.show_volume()
            app.save()
        elif prop == "Shuffle":
            app.s["shuffle"] = value.get_boolean()
            app.save()
        elif prop == "LoopStatus" and value.get_string() in LOOP_IN:
            app.s["repeat"] = LOOP_IN[value.get_string()]
            app.save()
        else:
            return False
        return True

    # ---- methods ----
    def on_call(self, _conn, _sender, _path, iface, method, params, invocation):
        app, p = self.app, self.app.player
        try:
            if iface == ROOT:
                if method == "Raise":
                    GLib.idle_add(lambda: (app.present_main(), False)[1])   # actually raise: keep_below off
                elif method == "Quit":
                    GLib.idle_add(lambda: (app.quit(), False)[1])
            elif method == "Next":
                p.next()
            elif method == "Previous":
                p.previous()
            elif method == "Play":
                if not p.playing:
                    p.toggle()
            elif method == "Pause":
                if p.playing:
                    p.toggle()
            elif method == "PlayPause":
                p.toggle()
            elif method == "Stop":
                p.stop()
            elif method == "Seek":
                p.seek_by(params.unpack()[0] / 1e6)
            elif method == "SetPosition":
                p.seek(params.unpack()[1] / 1e6)
            invocation.return_value(None)
        except Exception as error:                    # never let a bad call kill the player
            invocation.return_dbus_error("org.freedesktop.DBus.Error.Failed", str(error))

    # ---- change notifications (called every frame, so keep it cheap) ----
    def poll(self):
        if not self.conn:
            return
        p, s = self.app.player, self.app.s
        # Object identity is enough to notice a track's art changing; hash the bytes only
        # when metadata is actually requested, not on every 60 Hz poll.
        art_id = id(p.cover_data) if p.cover_data else 0
        state = (p.playing, p.stopped, p.index, p.title, p.artist, p.album,
                 art_id, len(p.tracks), s["volume"], s["shuffle"], s["repeat"])
        if state == self.last:
            return
        self.last = state
        changed = {k: v for k, v in self.values(PLAYER).items()
                   if k in ("PlaybackStatus", "Metadata", "Volume", "Shuffle", "LoopStatus",
                            "CanGoNext", "CanGoPrevious", "CanPlay", "CanPause", "CanSeek")}
        self.conn.emit_signal(None, PATH, PROPS, "PropertiesChanged",
                              GLib.Variant("(sa{sv}as)", (PLAYER, changed, [])))
