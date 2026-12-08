"""pleione_gst against real GStreamer and real (generated) audio files.

Run: python3 test_gst.py      (needs ffmpeg for the fixtures; those checks are skipped without it)
"""
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time

import gi
import numpy as np

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
from gi.repository import GLib, Gst, GstApp  # noqa: F401  (GstApp adds appsink.try_pull_sample)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

Gst.init(None)
import pleione_gst as pg  # noqa: E402

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


def near(name, got, want, tol):
    if got is None or abs(got - want) > tol:
        FAILURES.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r} +-{tol}")
    else:
        print(f"ok   {name} ({got:.2f})")


tmp = tempfile.mkdtemp()
HAVE_FFMPEG = shutil.which("ffmpeg") is not None


def ffmpeg(out, *args, source="sine=frequency=440:duration=2"):
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", source, *args, out]
    subprocess.run(cmd, check=True)
    return out


# ---- the log ----
os.environ["XDG_STATE_HOME"] = os.path.join(tmp, "state")
pg.log("first line", echo=False)
pg.log("second\nline  with   spaces", level="ERROR", echo=False)
lines = open(pg.log_path(), encoding="utf-8").read().splitlines()
check("log: two lines", len(lines), 2)
check("log: level and one-line text", lines[1].endswith("ERROR second line with spaces"), True)
with open(pg.log_path(), "a") as f:
    f.write("x" * (pg.LOG_LIMIT + 10) + "\n")
pg.log("after rotate", echo=False)
check("log: old file kept as log.1", os.path.exists(pg.log_path() + ".1"), True)
check("log: new file is short", os.path.getsize(pg.log_path()) < 200, True)
blocker = os.path.join(tmp, "blocker")
open(blocker, "w").close()
os.environ["XDG_STATE_HOME"] = blocker              # a file where a directory should be: unwritable
try:
    pg.log("cannot be written", echo=False)
    check("log: never raises", True, True)
except Exception as error:                          # noqa: BLE001
    check(f"log: never raises ({error})", False, True)
os.environ["XDG_STATE_HOME"] = os.path.join(tmp, "state")


# ---- explain() on constructed errors ----
def err(domain, code, text):
    return GLib.Error.new_literal(domain.quark(), text, int(code))


short, long_ = pg.explain(err(Gst.ResourceError, Gst.ResourceError.NOT_FOUND, "Resource not found."))
check("explain: not found", short, "file not found (moved or deleted?)")
short, _ = pg.explain(err(Gst.ResourceError, Gst.ResourceError.OPEN_READ, "Could not open file for reading."),
                      debug="gst_file_src_start: Permission denied")
check("explain: permission", short, "no permission to read the file")
short, _ = pg.explain(err(Gst.StreamError, Gst.StreamError.TYPE_NOT_FOUND, "Stream contains no data."))
check("explain: empty", short, "the file is empty")
short, _ = pg.explain(err(Gst.StreamError, Gst.StreamError.TYPE_NOT_FOUND, "Could not determine type of stream."))
check("explain: unknown type", short, "not recognised as audio (damaged file?)")
short, _ = pg.explain(err(Gst.StreamError, Gst.StreamError.FAILED, "GStreamer encountered a general stream error."))
check("explain: damaged", short, "the file looks damaged or cut short")
short, long_ = pg.explain(err(Gst.CoreError, Gst.CoreError.MISSING_PLUGIN, "Your GStreamer installation is missing a plug-in."),
                          missing="Windows Media Audio 8 decoder")
check("explain: missing decoder named", short, "missing decoder: Windows Media Audio 8 decoder")
check("explain: log line carries the fix", "apt install" in long_, True)
short, _ = pg.explain(err(Gst.CoreError, Gst.CoreError.MISSING_PLUGIN, "x"))
check("explain: missing without a name", short, "missing decoder: a GStreamer plugin")
check("explain: unknown error keeps GStreamer's words",
      pg.explain(err(Gst.CoreError, Gst.CoreError.FAILED, "Something odd."))[0], "Something odd.")


# ---- explain() on what GStreamer really says ----
def play_until_result(path, seconds=6):
    """Play `path` into a fakesink; -> (error or None, debug, missing description, reached EOS)."""
    play = Gst.ElementFactory.make("playbin", None)
    play.set_property("uri", Gst.filename_to_uri(path))
    play.set_property("audio-sink", Gst.ElementFactory.make("fakesink", None))
    play.set_property("video-sink", Gst.ElementFactory.make("fakesink", None))
    play.set_state(Gst.State.PLAYING)
    bus, missing, end = play.get_bus(), None, time.time() + seconds
    try:
        while time.time() < end:
            msg = bus.timed_pop(100 * Gst.MSECOND)
            if msg is None:
                continue
            found = pg.missing_description(msg)
            missing = found or missing
            if msg.type == Gst.MessageType.ERROR:
                error, debug = msg.parse_error()
                return error, debug, missing, False
            if msg.type == Gst.MessageType.EOS:
                return None, "", missing, True
        return None, "", missing, False
    finally:
        play.set_state(Gst.State.NULL)


bad = os.path.join(tmp, "bad")
os.makedirs(bad)
with open(os.path.join(bad, "garbage.mp3"), "wb") as f:
    f.write(os.urandom(5000))
open(os.path.join(bad, "empty.flac"), "w").close()
error, debug, missing, _eos = play_until_result(os.path.join(bad, "gone.mp3"))
check("real: missing file", pg.explain(error, debug, missing)[0], "file not found (moved or deleted?)")
error, debug, missing, _eos = play_until_result(os.path.join(bad, "garbage.mp3"))
check("real: garbage", pg.explain(error, debug, missing)[0], "not recognised as audio (damaged file?)")
error, debug, missing, _eos = play_until_result(os.path.join(bad, "empty.flac"))
check("real: empty file", pg.explain(error, debug, missing)[0], "the file is empty")
if HAVE_FFMPEG:
    good = ffmpeg(os.path.join(tmp, "good.flac"))
    with open(good, "rb") as f:
        head = f.read(3000)
    with open(os.path.join(bad, "cut.flac"), "wb") as f:
        f.write(head)
    error, debug, missing, _eos = play_until_result(os.path.join(bad, "cut.flac"))
    check("real: truncated flac", pg.explain(error, debug, missing)[0] if error else None,
          "the file looks damaged or cut short")
    error, _debug, _missing, eos = play_until_result(good)
    check("real: a good file just plays to the end", (error, eos), (None, True))
else:
    print("skip real: truncated / good file (no ffmpeg)")


# ---- AIFF: several in one process must all play ----
if HAVE_FFMPEG and Gst.Registry.get().lookup_feature("avdemux_aiff"):
    paths = [ffmpeg(os.path.join(tmp, f"song{i}.aiff"), "-metadata", f"title=Song {i}",
                    source=f"sine=frequency={300 + 60 * i}:duration=1") for i in range(5)]
    check("aiff: workaround applies", pg.prefer_libav_aiff(), True)
    results = [play_until_result(p, seconds=5)[3] for p in paths]
    check("aiff: five in a row all reach the end", results, [True] * 5)
else:
    print("skip aiff (no ffmpeg or no gst-libav)")


# ---- ReplayGain: measured loudness through the real playbin ----
def db(x):
    return 20 * math.log10(max(x, 1e-9))


def render(paths, replaygain, mode="track", preamp=0.0, fallback=0.0, rate=1.0):
    """Play `paths` back to back through playbin with our audio-filter. -> list of (rms in dB, samples)
    per song. appsink as the sink so the real samples can be measured."""
    filt, rg = pg.make_audio_filter(replaygain)
    pg.configure_replaygain(rg, mode, preamp, fallback)
    out = []
    for path in paths:
        play = Gst.ElementFactory.make("playbin", None)
        play.set_property("uri", Gst.filename_to_uri(path))
        sink = Gst.ElementFactory.make("appsink", None)
        sink.set_property("caps", Gst.Caps.from_string("audio/x-raw,format=F32LE,channels=2,rate=44100"))
        sink.set_property("sync", False)
        sink.set_property("max-buffers", 0)
        play.set_property("audio-sink", sink)
        play.set_property("video-sink", Gst.ElementFactory.make("fakesink", None))
        play.set_property("audio-filter", filt)
        play.set_state(Gst.State.PAUSED)
        play.get_state(5 * Gst.SECOND)
        if rate != 1.0:
            play.seek(rate, Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                      Gst.SeekType.SET, 0, Gst.SeekType.NONE, -1)
            play.get_state(5 * Gst.SECOND)
        play.set_state(Gst.State.PLAYING)
        chunks, end = [], time.time() + 10
        while time.time() < end:
            sample = sink.try_pull_sample(200 * Gst.MSECOND)
            if sample is not None:
                buf = sample.get_buffer()
                ok, info = buf.map(Gst.MapFlags.READ)
                chunks.append(np.frombuffer(info.data, dtype="<f4").copy())
                buf.unmap(info)
            elif sink.is_eos():
                break
        play.set_state(Gst.State.NULL)
        data = np.concatenate(chunks) if chunks else np.zeros(1)
        mid = data[len(data) // 4: 3 * len(data) // 4]          # skip fades and the start-up
        out.append((db(float(np.sqrt(np.mean(mid ** 2)))), len(data)))
        filt, rg = pg.make_audio_filter(replaygain)             # a fresh filter per playbin
        pg.configure_replaygain(rg, mode, preamp, fallback)
    return out


if HAVE_FFMPEG and pg.have_replaygain():
    def tagged(name, ext, level_db, **tags):
        meta = []
        for key, value in tags.items():
            meta += ["-metadata", f"{key.upper()}={value}"]
        return ffmpeg(os.path.join(tmp, f"{name}.{ext}"), "-af", f"volume={level_db}dB", *meta)

    loud = tagged("loud", "flac", -3, replaygain_track_gain="-6.00 dB", replaygain_track_peak="0.9",
                  replaygain_album_gain="-3.00 dB", replaygain_album_peak="0.9")
    quiet = tagged("quiet", "flac", -23, replaygain_track_gain="+10.00 dB", replaygain_track_peak="0.1",
                   replaygain_album_gain="+4.00 dB", replaygain_album_peak="0.1")
    plain = tagged("plain", "flac", -10)
    base = {name: render([path], False)[0][0] for name, path in (("loud", loud), ("quiet", quiet), ("plain", plain))}
    near("rg off: loud is loud, quiet is quiet", base["loud"] - base["quiet"], 20.0, 0.5)

    near("rg track: loud song comes down 6 dB", render([loud], True, "track")[0][0] - base["loud"], -6.0, 0.4)
    near("rg track: quiet song comes up 10 dB", render([quiet], True, "track")[0][0] - base["quiet"], 10.0, 0.4)
    near("rg album: uses the album gain", render([loud], True, "album")[0][0] - base["loud"], -3.0, 0.4)
    near("rg pre-amp adds on top", render([loud], True, "track", preamp=2.0)[0][0] - base["loud"], -4.0, 0.4)
    near("rg untagged: fallback gain", render([plain], True, "track", fallback=-5.0)[0][0] - base["plain"], -5.0, 0.4)
    near("rg untagged: default leaves it alone", render([plain], True, "track")[0][0] - base["plain"], 0.0, 0.4)
    spread = render([loud, quiet], True, "track")
    near("rg track evens out loud and quiet", spread[0][0] - spread[1][0], (base["loud"] - 6) - (base["quiet"] + 10), 0.6)

    loud_mp3 = tagged("loud", "mp3", -3, replaygain_track_gain="-6.00 dB", replaygain_track_peak="0.9")
    mp3_base = render([loud_mp3], False)[0][0]
    near("rg works from ID3 tags (mp3)", render([loud_mp3], True, "track")[0][0] - mp3_base, -6.0, 0.5)

    # scaletempo must still do its job inside the bin
    plain_slow = render([plain], False, rate=0.5)[0][1]
    plain_norm = render([plain], False)[0][1]
    bin_slow = render([plain], True, rate=0.5)[0][1]
    near("slow-down: half speed gives about twice the samples", plain_slow / plain_norm, 2.0, 0.15)
    near("slow-down: same through the ReplayGain bin", bin_slow / plain_norm, 2.0, 0.15)

    # gapless: the gain must change at the song boundary, not carry over
    play = Gst.ElementFactory.make("playbin", None)
    filt, rg = pg.make_audio_filter(True)
    pg.configure_replaygain(rg, "track")
    sink = Gst.ElementFactory.make("appsink", None)
    sink.set_property("caps", Gst.Caps.from_string("audio/x-raw,format=F32LE,channels=2,rate=44100"))
    sink.set_property("sync", False)
    sink.set_property("max-buffers", 0)
    play.set_property("audio-sink", sink)
    play.set_property("video-sink", Gst.ElementFactory.make("fakesink", None))
    play.set_property("audio-filter", filt)
    play.set_property("uri", Gst.filename_to_uri(loud))
    queued = []

    def about_to_finish(_p):
        if not queued:
            queued.append(1)
            play.set_property("uri", Gst.filename_to_uri(quiet))
    play.connect("about-to-finish", about_to_finish)
    play.set_state(Gst.State.PLAYING)
    data, end = [], time.time() + 15
    while time.time() < end:
        sample = sink.try_pull_sample(200 * Gst.MSECOND)
        if sample is not None:
            buf = sample.get_buffer()
            ok, info = buf.map(Gst.MapFlags.READ)
            data.append(np.frombuffer(info.data, dtype="<f4").copy())
            buf.unmap(info)
        elif sink.is_eos():
            break
    play.set_state(Gst.State.NULL)
    whole = np.concatenate(data)
    half = len(whole) // 2
    first = db(float(np.sqrt(np.mean(whole[half // 2: half - 20000] ** 2))))
    second = db(float(np.sqrt(np.mean(whole[half + 20000: half + half // 2] ** 2))))
    near("gapless: first song gets its own gain", first - base["loud"], -6.0, 0.6)
    near("gapless: second song gets its own gain", second - base["quiet"], 10.0, 0.6)
else:
    print("skip ReplayGain (no ffmpeg or no rgvolume)")

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S): {FAILURES}")
    sys.exit(1)
print("gst tests passed")
