"""GStreamer helpers and the log file, shared by the player, the tag scanner and the tests.

Nothing here opens a window.

* log()                  one line to ~/.local/state/pleione/log (and to the terminal)
* explain()              turns a GStreamer error into words a person can act on
* missing_description()  the decoder GStreamer says it is missing, if the message is one
* prefer_libav_aiff()    AIFF playback workaround (see its docstring)
* make_audio_filter()    scaletempo, optionally behind ReplayGain, as one audio-filter
"""
import os
import sys
import time

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

try:
    gi.require_version("GstPbutils", "1.0")
    from gi.repository import GstPbutils
except (ImportError, ValueError):
    GstPbutils = None

LOG_LIMIT = 256 * 1024          # bytes; the old log is kept as log.1 so it never grows without end
INSTALL_HINT = "sudo apt install gstreamer1.0-libav gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly"


# ---- the log ----
def state_dir():
    """~/.local/state/pleione (or $XDG_STATE_HOME/pleione)."""
    root = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(root, "pleione")


def log_path():
    return os.path.join(state_dir(), "log")


def log(message, level="INFO", echo=True):
    """Append one line to the log file. A launcher click has no terminal, so this is where
    'why did that song not play' gets answered. Never raises: a log must not break the player."""
    if echo:
        print(message, file=sys.stderr)
    path = log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if os.path.getsize(path) > LOG_LIMIT:
                os.replace(path, path + ".1")
        except OSError:
            pass                                    # no log yet
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {level} {' '.join(str(message).split())}\n")
    except OSError:
        pass


# ---- errors in plain words ----
def missing_description(message):
    """If `message` is GStreamer saying a decoder/demuxer plugin is missing, its name
    ('Windows Media Audio 8 decoder'); otherwise None. It arrives just *before* the error."""
    if GstPbutils is None or message.type != Gst.MessageType.ELEMENT:
        return None
    try:
        if GstPbutils.is_missing_plugin_message(message):
            return GstPbutils.missing_plugin_message_get_description(message) or "a decoder"
    except Exception:
        pass
    return None


def explain(error, debug="", missing=None):
    """-> (short, long). `short` fits on the widget; `long` is for the log and has the fix.
    `error` is the GLib.Error from a bus ERROR message, `debug` its debug string, `missing` what
    missing_description() last returned."""
    domain, code = getattr(error, "domain", ""), getattr(error, "code", -1)
    text = (getattr(error, "message", "") or "").strip()
    debug = debug or ""
    stream = domain == "gst-stream-error-quark"
    resource = domain == "gst-resource-error-quark"
    core = domain == "gst-core-error-quark"
    if missing or (core and code == Gst.CoreError.MISSING_PLUGIN):
        what = missing or "a GStreamer plugin"
        return f"missing decoder: {what}", f"missing decoder: {what}. Try: {INSTALL_HINT}"
    if resource and code == Gst.ResourceError.NOT_FOUND:
        return "file not found (moved or deleted?)", "file not found"
    if resource and ("permission denied" in debug.lower() or code == Gst.ResourceError.NOT_AUTHORIZED):
        return "no permission to read the file", "permission denied reading the file"
    if resource and code in (Gst.ResourceError.OPEN_READ, Gst.ResourceError.READ):
        return "could not read the file", f"could not read the file: {text}"
    if stream and code == Gst.StreamError.TYPE_NOT_FOUND:
        if "no data" in text.lower():
            return "the file is empty", "the file is empty"
        return "not recognised as audio (damaged file?)", f"file type not recognised: {text}"
    if stream and code in (Gst.StreamError.CODEC_NOT_FOUND,):
        return "missing decoder for this format", f"missing decoder. Try: {INSTALL_HINT}"
    if stream:
        return "the file looks damaged or cut short", f"stream error: {text}"
    return text or "unknown playback error", text or "unknown playback error"


# ---- AIFF ----
def prefer_libav_aiff():
    """GStreamer 1.24's own `aiffparse` plays the first AIFF of a session and then stalls on the
    next ones (reproduced: 1 of 8 files played, WAV and everything else were fine), with no error.
    gst-libav's AIFF demuxer does not have the problem (8 of 8). So when libav has one, put
    aiffparse last. Call once at start-up, before anything is opened. -> True if it changed."""
    registry = Gst.Registry.get()
    old, new = registry.lookup_feature("aiffparse"), registry.lookup_feature("avdemux_aiff")
    if old is None or new is None:
        return False
    old.set_rank(Gst.Rank.NONE)
    return True


# ---- ReplayGain ----
def have_replaygain():
    return Gst.ElementFactory.find("rgvolume") is not None


def make_audio_filter(replaygain):
    """The playbin `audio-filter`. -> (element or None, rgvolume or None).

    Without ReplayGain this is just scaletempo (slow a song down without the pitch drop). With it:
        audioconvert ! float32 ! rgvolume ! rglimiter ! scaletempo
    float32 first so a gain above 0 dB cannot clip 16-bit samples, and rglimiter catches the rest.
    rgvolume reads the track/album gain tags from the stream itself, so it follows gapless
    hand-overs by itself too. An audio-filter can only be swapped while stopped (see Player)."""
    tempo = Gst.ElementFactory.make("scaletempo", None)
    if not replaygain or not have_replaygain():
        return tempo, None
    caps = Gst.ElementFactory.make("capsfilter", None)
    caps.set_property("caps", Gst.Caps.from_string("audio/x-raw,format=F32LE"))
    rg = Gst.ElementFactory.make("rgvolume", None)
    parts = [Gst.ElementFactory.make("audioconvert", None), caps, rg,
             Gst.ElementFactory.make("rglimiter", None), tempo]
    parts = [part for part in parts if part is not None]
    chain = Gst.Bin.new("pleione-filter")
    for part in parts:
        chain.add(part)
    for first, second in zip(parts, parts[1:]):
        if not first.link(second):
            return tempo, None                      # unexpected: fall back to the plain filter
    chain.add_pad(Gst.GhostPad.new("sink", parts[0].get_static_pad("sink")))
    chain.add_pad(Gst.GhostPad.new("src", parts[-1].get_static_pad("src")))
    return chain, rg


def configure_replaygain(rg, mode, preamp=0.0, fallback=0.0):
    """Apply the settings to a live rgvolume. mode is 'track' or 'album'."""
    if rg is None:
        return
    rg.set_property("album-mode", mode == "album")
    rg.set_property("pre-amp", float(preamp))
    rg.set_property("fallback-gain", float(fallback))
