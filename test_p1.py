"""Focused P1 regression checks that do not need a live GTK/GStreamer desktop.

Run: python3 test_p1.py
"""
import os
import sys
import tempfile

import pleione_lyrics as ly
import pleione_tags

# Reuse the project's established headless GI stubs to exercise library scanning.
import test_scan_sort  # noqa: F401
import pleione_player as player

FAILURES = []

def check(name, got, want):
    if got != want:
        FAILURES.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


root = tempfile.mkdtemp(prefix="pleione-p1-")
try:
    album = os.path.join(root, "Album")
    lyrics = os.path.join(album, "lyrics")
    os.makedirs(lyrics)
    audio = os.path.join(album, "track-07.flac")
    open(audio, "wb").close()
    named = os.path.join(lyrics, "The Artist - The Song.lrc")
    with open(named, "w", encoding="utf-8") as stream:
        stream.write("[00:01.00]first line\n[00:02.00]second line\n")
    check("artist-title match in lyrics subfolder",
          ly.read_sidecar(audio, fallback_dir=os.path.join(root, "fallback"),
                          artist="The Artist", title="The Song"),
          ["[00:01.00]first line", "[00:02.00]second line"])

    direct = os.path.splitext(audio)[0] + ".lrc"
    with open(direct, "w", encoding="utf-8") as stream:
        stream.write("[00:03.00]same-name wins\n")
    check("same-name lyrics keep priority",
          ly.read_sidecar(audio, artist="The Artist", title="The Song"),
          ["[00:03.00]same-name wins"])

    exts = (".wma", ".aiff", ".aif", ".wv", ".ape", ".mka", ".m4b")
    for ext in exts:
        open(os.path.join(root, "Album", "format" + ext), "wb").close()
    found = player.scan(root)
    check("all P1 audio extensions are scanned",
          all(any(path.lower().endswith(ext) for path in found) for ext in exts), True)

    defaults = {"replaygain": False, "rg_mode": "track", "rg_preamp": 0.0, "rg_fallback": 0.0}
    cleaned, issues = player.clean_settings(
        {"replaygain": True, "rg_mode": "bogus", "rg_preamp": 25, "rg_fallback": -25}, defaults)
    check("ReplayGain config values validated",
          cleaned, {"replaygain": True, "rg_preamp": 12.0, "rg_fallback": -12.0})
    check("invalid ReplayGain mode reported", any("rg_mode" in item for item in issues), True)
    monitor, issues = player.clean_settings({"audio_monitor": True}, {"audio_monitor": False})
    check("desktop-audio monitor setting loads", monitor, {"audio_monitor": True})
    monitor, issues = player.clean_settings({"audio_monitor": "yes"}, {"audio_monitor": False})
    check("invalid desktop-audio monitor setting uses default",
          (monitor, bool(issues)), ({}, True))

    cache_path = os.path.join(root, "tags.json")
    cache = {audio: {"title": "The Song", "lyrics": "[00:01.00]line", "mtime": 123.0}}
    pleione_tags.save_cache(cache_path, cache)
    loaded = pleione_tags.load_cache(cache_path)
    check("embedded lyrics survive tag cache", loaded[audio].get("lyrics"), "[00:01.00]line")

    # Player state transitions can be checked with a tiny playbin stand-in.
    class FakeBin:
        def __init__(self):
            self.states, self.properties = [], {}
        def set_state(self, state):
            self.states.append(state)
        def get_state(self, _timeout):
            return None
        def set_property(self, name, value):
            self.properties[name] = value

    stopped = player.Player.__new__(player.Player)
    stopped.bin = FakeBin()
    stopped.playing, stopped.stopped = True, False
    stopped.queued, stopped.pending_seek, stopped.rate_applied = (1, "next"), 9.0, False
    stopped.duration = lambda: 91.5
    seeks = []
    stopped.on_seek = seeks.append
    stopped.stop()
    check("MPRIS Stop clears streaming and retains duration",
          (stopped.playing, stopped.stopped, stopped.queued, stopped.pending_seek,
           stopped.stopped_duration, stopped.position(), seeks),
          (False, True, None, 0.0, 91.5, 0.0, [0.0]))

    # Verify settings don't restart the pipeline for each gain adjustment.
    fake = player.Player.__new__(player.Player)
    fake.s = {"replaygain": False, "rg_mode": "track", "rg_preamp": 0.0, "rg_fallback": 0.0}
    fake.bin, fake.rgvolume = FakeBin(), None
    fake.tracks, fake.stopped, fake.playing = [], False, False
    fake.queued, fake.pending_seek, fake.rate_applied = None, 0.0, True
    fake.rate, fake.index = 1.0, 0
    helper = player.pleione_gst
    old_have, old_make, old_config = helper.have_replaygain, helper.make_audio_filter, helper.configure_replaygain
    configured = []
    try:
        helper.have_replaygain = lambda: True
        helper.make_audio_filter = lambda enabled: (f"filter-{enabled}", f"rg-{enabled}" if enabled else None)
        helper.configure_replaygain = lambda rg, mode, preamp, fallback: configured.append(
            (rg, mode, preamp, fallback))
        fake.set_replaygain(enabled=True)
        transitions = len(fake.bin.states)
        fake.set_replaygain(preamp=2.0)
        check("ReplayGain toggle rebuilds; preamp adjusts live",
              (fake.s["replaygain"], fake.bin.properties.get("audio-filter"),
               len(fake.bin.states) == transitions, configured[-1]),
              (True, "filter-True", True, ("rg-True", "track", 2.0, 0.0)))
        fake.set_replaygain(enabled=False)
        check("ReplayGain can be disabled cleanly",
              (fake.s["replaygain"], fake.bin.properties.get("audio-filter")),
              (False, "filter-False"))
    finally:
        helper.have_replaygain, helper.make_audio_filter, helper.configure_replaygain = old_have, old_make, old_config

    # Desktop-output capture can be enabled and stopped without restarting playback.
    class FakeAudio:
        def __init__(self):
            self.closed = False
        def close(self):
            self.closed = True

    app = player.App.__new__(player.App)
    app.s, app.audio = {"audio_monitor": False}, None
    app.save = lambda: None
    old_system_audio = player.pr.SystemAudio
    created = []
    try:
        player.pr.SystemAudio = lambda: created.append(FakeAudio()) or created[-1]
        app.set_audio_monitor(True)
        first = app.audio
        app.set_audio_monitor(False)
        check("desktop-audio capture toggle starts and closes monitor",
              (app.s["audio_monitor"], first.closed, app.audio), (False, True, None))
        app.set_audio_monitor(True)
        check("desktop-audio capture can be re-enabled",
              (app.s["audio_monitor"], app.audio is created[-1], len(created)), (True, True, 2))
    finally:
        if app.audio:
            app.audio.close()
        player.pr.SystemAudio = old_system_audio
finally:
    import shutil
    shutil.rmtree(root, ignore_errors=True)

print()
if FAILURES:
    print(f"{len(FAILURES)} failure(s): {FAILURES}")
    sys.exit(1)
print("P1 checks passed")
