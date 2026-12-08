"""Tempo changes and tapped events. Needs no GTK or audio.

Run: python3 test_beats.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pleione_beats as pb

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


def near(name, got, want, tol=1e-6):
    check(name, got is not None and abs(got - want) < tol, True)


# ---- tempo changes: text <-> data ----
check("changes parse", pb.parse_changes("1:32=140, 2:40=90"), [[92.0, 140.0], [160.0, 90.0]])
check("changes parse spaces and decimals", pb.parse_changes("64.5 120.5 bpm; 0:10 = 100"), [[10.0, 100.0], [64.5, 120.5]])
check("changes skip junk", pb.parse_changes("abc, 1:00=, =5, 2:00=-3, 3:00=90"), [[180.0, 90.0]])
check("changes later wins at the same time", pb.parse_changes("1:00=100, 1:00=120"), [[60.0, 120.0]])
check("changes zero is allowed", pb.parse_changes("1:00=0"), [[60.0, 0.0]])
check("changes empty", pb.parse_changes(""), [])
check("changes none", pb.parse_changes(None), [])
check("changes round trip", pb.parse_changes(pb.format_changes([[92.0, 140.0], [160.5, 90.25]])),
      [[92.0, 140.0], [160.5, 90.25]])
check("changes format", pb.format_changes([[92, 140], [160, 90.5]]), "1:32=140, 2:40=90.5")
check("clean_changes bad data", pb.clean_changes([[1, 2], ["3", "4"], [5], "x", [-1, 4], [2, -3], [float("nan"), 3], None]),
      [[1.0, 2.0], [3.0, 4.0]])
check("clean_changes not a list", pb.clean_changes({"a": 1}), [])

# ---- tempo map ----
plain = pb.TempoMap(120, 0.5)
bpm, beats, since = plain.at(0.5)
check("plain: bpm", bpm, 120)
near("plain: beat 0 on the offset", beats, 0.0)
near("plain: nothing since the beat", since, 0.0)
near("plain: 1 s later is 2 beats", plain.at(1.5)[1], 2.0)
near("plain: quarter beat since", plain.at(0.625)[2], 0.125)
near("plain: grid runs backwards too", plain.at(0.0)[2], 0.0)       # 0.5 s before a beat is a beat
check("no bpm, no beat", pb.TempoMap(0, 0).at(10), None)
check("tempo inactive when off", pb.TempoMap(0, 0).active, False)
check("tempo active with a change", pb.TempoMap(0, 0, [[10, 100]]).active, True)

changed = pb.TempoMap(120, 0, [[10.0, 60.0], [20.0, 0.0], [30.0, 240.0]])
check("before the first change keeps the song tempo", changed.at(9.9)[0], 120)
near("20 beats by 10 s at 120", changed.at(10.0 - 1e-9)[1], 20.0, 1e-6)
check("change: new bpm", changed.at(10.5)[0], 60)
near("change: first beat lands on the change", changed.at(10.0)[2], 0.0)
near("change: half a second later is half a beat", changed.at(10.5)[2] % 1.0, 0.5)
near("change: count carries on in whole beats", changed.at(10.0)[1], 20.0)
check("bpm 0 change switches beats off", changed.at(25), None)
check("bpm_at over the change", [changed.bpm_at(t) for t in (0, 10, 25, 30, 99)], [120, 60, 0, 240, 240])
near("a later change runs at its own speed", changed.at(30.25)[1] - changed.at(30.0)[1], 1.0)
near("grid after the zero gap starts on a whole beat", changed.at(30.0)[1], 30.0)
# a change that falls between beats: count rounds up to a whole beat so half-time parity continues
odd = pb.TempoMap(100, 0, [[1.0, 100.0]])        # 1 s at 100 bpm = 1.666 beats
near("odd: rounds up", odd.at(1.0)[1], 2.0)
check("map survives junk", pb.TempoMap("x", None, "no").at(1), None)
check("map survives inf", pb.TempoMap(float("inf"), float("nan"), [[1, float("inf")]]).active, False)

# ---- tapped events ----
check("events parse", pb.parse_events("0:32.5 glow+burst, 0:34 slide"),
      [[32.5, "burst"], [32.5, "glow"], [34.0, "slide"]])
check("events aliases", pb.parse_events("10 g, 11 sweep, 12 stars"), [[10.0, "glow"], [11.0, "slide"], [12.0, "burst"]])
check("events skip junk", pb.parse_events("abc, 5, 6 nonsense, 7 glow"), [[7.0, "glow"]])
check("events dedupe", pb.parse_events("5 glow, 5 glow"), [[5.0, "glow"]])
check("events round trip", pb.parse_events(pb.format_events([[32.5, "glow"], [32.5, "burst"], [34, "slide"]])),
      [[32.5, "burst"], [32.5, "glow"], [34.0, "slide"]])
check("events format groups by time", pb.format_events([[32.5, "burst"], [32.5, "glow"], [34, "slide"]]),
      "0:32.5 glow+burst, 0:34 slide")
check("clean_events bad data", pb.clean_events([[1, "glow"], ["2", "BURST"], [3, "nope"], [-1, "glow"], [4], None, "x"]),
      [[1.0, "glow"], [2.0, "burst"]])
check("mode default", pb.clean_mode(None), "merge")
check("mode override", pb.clean_mode("override"), "override")
check("mode junk", pb.clean_mode("replace"), "merge")

track = pb.EventTrack([[10, "glow"], [12, "glow"], [11, "burst"]], "override")
check("since: before any", track.since("glow", 9.9, 5), None)
near("since: just after", track.since("glow", 10.25, 5), 0.25)
near("since: latest wins", track.since("glow", 12.5, 5), 0.5)
check("since: too old", track.since("glow", 20, 1), None)
check("since: other kind", track.since("slide", 11, 5), None)
check("fired in range", track.fired("glow", 9, 10), 1)
check("fired excludes the start", track.fired("glow", 10, 11), 0)
check("fired both", track.fired("glow", 0, 99), 2)
check("override with taps replaces", track.replaces, True)
check("override with no taps does not", pb.EventTrack([], "override").replaces, False)
check("merge never replaces", pb.EventTrack([[1, "glow"]], "merge").replaces, False)
check("track survives junk", pb.EventTrack("junk", 5).events, [])

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S)")
    sys.exit(1)
print("beats tests passed")
