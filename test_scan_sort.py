"""scan() with a tag index: albums in disc/track order, tag-free files still work.

Stubs GTK/GStreamer/cairo and the sibling modules so pleione_player imports
on a headless box. Run: python3 test_scan_sort.py
"""
import os
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# ---- stub cairo ----
cairo = types.ModuleType("cairo")
for name in ("ANTIALIAS_FAST", "ANTIALIAS_NONE"):
    setattr(cairo, name, 0)
for name in ("Region", "RectangleInt", "FORMAT_ARGB32", "OPERATOR_SOURCE",
             "EXTEND_NONE", "FILTER_FAST", "FONT_SLANT_NORMAL", "FONT_WEIGHT_NORMAL"):
    setattr(cairo, name, type(name, (), {}))
cairo.ImageSurface = type("ImageSurface", (), {"create_for_data": staticmethod(lambda *a, **k: None)})
sys.modules["cairo"] = cairo

# ---- stub gi / Gtk / Gst ----
gi = types.ModuleType("gi")
gi.require_version = lambda *_: None
repository = types.ModuleType("gi.repository")


class _StubBase:
    def __init__(self, *a, **k):
        for key, value in k.items():
            setattr(self, key, value)

    def __getattr__(self, name):
        return lambda *a, **k: None


for modname in ("Gdk", "GdkPixbuf", "Gio", "GLib", "Gtk", "Pango", "PangoCairo"):
    setattr(repository, modname, type(modname, (_StubBase,), {}))
repository.Gtk.Application = type("Application", (_StubBase,), {})
repository.Gio.ApplicationFlags = type("ApplicationFlags", (), {"HANDLES_COMMAND_LINE": 1})


class Gst(_StubBase):
    @staticmethod
    def init(*_):
        return None

    ElementFactory = type("ElementFactory", (), {"make": staticmethod(lambda *a, **k: _StubBase())})
    State = type("State", (), {"NULL": 0, "PLAYING": 1, "PAUSED": 2})
    SECOND = 1000000000
    Format = type("Format", (), {"TIME": 0})
    SeekFlags = type("SeekFlags", (), {"FLUSH": 0, "ACCURATE": 0})
    SeekType = type("SeekType", (), {"SET": 0, "NONE": 0})


repository.Gst = Gst
# module-level constants in pleione_player
repository.GLib.get_user_config_dir = staticmethod(lambda: os.path.expanduser("~/.config"))
repository.GLib.get_user_data_dir = staticmethod(lambda: os.path.expanduser("~/.local/share"))
repository.GLib.get_user_special_dir = staticmethod(lambda _d: os.path.expanduser("~/Music"))
repository.GLib.get_monotonic_time = staticmethod(lambda: 0)
gi.repository = repository
sys.modules["gi"] = gi
sys.modules["gi.repository"] = repository

# ---- stub sibling modules player imports ----
ring = types.ModuleType("pleione_ring")
ring.RADIUS = 120
ring.FRAME_MS = 33
ring.UPDATE_MS = 40
ring.GAIN = 1.0
ring.RingVisualizer = _StubBase
ring.SystemAudio = _StubBase
sys.modules["pleione_ring"] = ring

settings = types.ModuleType("pleione_settings")
settings.SPECS = []
sys.modules["pleione_settings"] = settings

editor = types.ModuleType("pleione_editor")
editor.Editor = _StubBase
sys.modules["pleione_editor"] = editor

picker = types.ModuleType("pleione_picker")
picker.Picker = _StubBase
sys.modules["pleione_picker"] = picker

mpris = types.ModuleType("pleione_mpris")
mpris.Mpris = _StubBase
sys.modules["pleione_mpris"] = mpris

import pleione_player as pl  # noqa: E402

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


tmp = tempfile.mkdtemp()
album = os.path.join(tmp, "Album")
os.makedirs(album)
# File names that would sort wrongly without tags: track 10 named "01", track 1 named "10"
open(os.path.join(album, "10 - first.mp3"), "w").close()
open(os.path.join(album, "01 - tenth.mp3"), "w").close()
open(os.path.join(album, "02 - second.mp3"), "w").close()
untagged = os.path.join(tmp, "Untagged")
os.makedirs(untagged)
open(os.path.join(untagged, "02 - b.mp3"), "w").close()
open(os.path.join(untagged, "01 - a.mp3"), "w").close()

# without tags: plain name order
plain = [os.path.basename(p) for p in pl.scan(tmp)]
check("no tags: name order", plain, ["01 - tenth.mp3", "02 - second.mp3", "10 - first.mp3",
                                     "01 - a.mp3", "02 - b.mp3"])

# with tags: real track order inside the album, name order elsewhere
tags = {
    os.path.join(album, "10 - first.mp3"): {"disc": 1, "track": 1},
    os.path.join(album, "01 - tenth.mp3"): {"disc": 1, "track": 10},
    os.path.join(album, "02 - second.mp3"): {"disc": 1, "track": 2},
}
sorted_paths = pl.scan(tmp, tags)
check("tags: track order", [os.path.basename(p) for p in sorted_paths[:3]],
      ["10 - first.mp3", "02 - second.mp3", "01 - tenth.mp3"])

check("from_filename drops number", pl.from_filename(os.path.join(album, "01 - Artist - Title.mp3")),
      ("Title", "Artist"))
check("from_filename no artist", pl.from_filename(os.path.join(album, "02 - Song.mp3")),
      ("Song", "Unknown artist"))


print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S)")
    sys.exit(1)
print("scan tests passed")
