"""P0 regression tests for the pure logic: play order, sidecar storage, tag cache.

Run: python3 test_pleione_p0.py   (no GTK/GStreamer needed)
"""
import os
import random
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pleione_order
import pleione_tags
import pleione_lyrics as ly

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append(f"{name}: got {got!r}, want {want!r}")
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


def play(count, shuffle=False, repeat="all"):
    return pleione_order.PlayOrder(), shuffle, repeat


# ---- PlayOrder: sequential ----
o = pleione_order.PlayOrder()
o.reset(5)
check("sequential first", o.current(), 0)
check("seq next", o.next(5, False, "all", True), 1)
check("seq next2", o.next(5, False, "all", True), 2)
check("seq prev", o.previous_index(5), 1)
o.cursor -= 1                                    # simulate previous() having opened 1
check("prev then next returns", o.next(5, False, "all", True), 2)

# ---- PlayOrder: shuffle plays everything once, then stops (repeat off) ----
random.seed(7)
o = pleione_order.PlayOrder()
o.reset(6)
seen = [o.current()]
for _ in range(5):
    n = o.next(6, True, "off", True)
    check("shuffle never None before end", n is not None, True)
    seen.append(n)
check("shuffle covers all", sorted(seen), list(range(6)))
check("shuffle stops after full pass", o.next(6, True, "off", True), None)

# Previous/Next after Previous returns the same song (the daily-use bug)
random.seed(3)
o = pleione_order.PlayOrder()
o.reset(6)
o.next(6, True, "all", True)
third = o.next(6, True, "all", True)             # now at 3rd song
back = o.previous_index(6)
o.cursor -= 1                                    # previous() opened it
check("next after previous returns", o.next(6, True, "all", True), third)
check("played prefix kept", len(o.played()) >= 2, True)

# ---- PlayOrder: explicit picks truncate the unused remainder ----
o = pleione_order.PlayOrder()
o.reset(10)
o.next(10, False, "all", True)                   # at 1
o.pick(7, 10)                                    # Find: jump to 7
check("pick lands", o.current(), 7)
check("next after pick", o.next(10, False, "all", True), 8)
o.pick(2, 10)                                    # Find again: new remainder
check("next after re-pick", o.next(10, False, "all", True), 3)

# pick of the song that was already up next just advances
o = pleione_order.PlayOrder()
o.reset(5)
o.next(5, False, "all", True)                    # at 1
o.pick(2, 5)                                     # was up next
check("pick next-in-line", (o.current(), o.next(5, False, "all", True)), (2, 3))

# repeat-one stays; repeat-all wraps into a fresh cycle
o = pleione_order.PlayOrder()
o.reset(3)
check("repeat one", o.next(3, False, "one", True), 0)
n1 = o.next(3, False, "all", True)
n2 = o.next(3, False, "all", True)
n3 = o.next(3, False, "all", True)
check("repeat all cycles", (n1, n2, n3), (1, 2, 0))
check("cursor follows wrap", o.current(), 0)

# gapless: peek then commit
o = pleione_order.PlayOrder()
o.reset(4)
check("peek", o.peek_next(4, False, "all", True), 1)
check("peek did not move", o.current(), 0)
o.commit_next(1)
check("commit lands", o.current(), 1)

# resequence keeps the current song and the played prefix
old = ["a.mp3", "b.mp3", "c.mp3", "d.mp3"]
new = ["d.mp3", "c.mp3", "b.mp3", "a.mp3"]        # sorted backwards now
o = pleione_order.PlayOrder()
o.reset(4, 1)                                    # at b
o.next(4, False, "all", True)                    # at c
o.resequence(old, new)
check("resequence current", o.current(), new.index("c.mp3"))
check("resequence prefix", o.played(),
      [new.index("a.mp3"), new.index("b.mp3"), new.index("c.mp3")])

# ---- sidecar storage ----
tmp = tempfile.mkdtemp()
try:
    music = os.path.join(tmp, "music")
    os.makedirs(music)
    song = os.path.join(music, "01 - Song.mp3")
    open(song, "w").close()

    rows = ["[00:01.00] First line", "[00:02.00] <00:02.50>word {00:02.70}parens"]
    used = ly.write_sidecar(song, rows)
    check("sidecar next to audio", used, os.path.splitext(song)[0] + ".lrc")
    back = ly.read_sidecar(song)
    check("sidecar round trip", back, rows)

    # parens track goes to its own file
    used2 = ly.write_sidecar(song, ["[00:05.00] backing"], ".parens")
    check("parens sidecar name", used2, os.path.splitext(song)[0] + ".parens.lrc")
    check("parens round trip", ly.read_sidecar(song, ".parens"), ["[00:05.00] backing"])

    # read via the generic sidecar() alias
    check("alias works", ly.sidecar(song), rows)

    # empty rows remove the file we would have written
    ly.write_sidecar(song, [])
    check("empty rows remove sidecar", os.path.exists(used), False)

    # read-only folder: falls back to the data dir. Root bypasses ordinary
    # permission bits, so this check is exercised by the unprivileged CI job
    # and skipped when a developer runs the suite as root.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("skip read-only-folder fallback (root bypasses file permissions)")
    else:
        ro = os.path.join(tmp, "ro")
        os.makedirs(ro)
        ro_song = os.path.join(ro, "Track.flac")
        open(ro_song, "w").close()
        os.chmod(ro, 0o555)
        fallback = os.path.join(tmp, "fallback")
        used3 = ly.write_sidecar(ro_song, ["[00:01.00] hi"], fallback_dir=fallback)
        check("fallback write goes to data dir", used3 is not None and used3.startswith(fallback), True)
        check("fallback read", ly.read_sidecar(ro_song, fallback_dir=fallback), ["[00:01.00] hi"])
        os.chmod(ro, 0o755)

    # word-level and syllable-level times survive the round trip through LRC text
    fancy = ["[00:10.00] <00:10.20>hello <00:11.00>world{00:11.30}"]
    ly.write_sidecar(song, fancy)
    check("fancy round trip", ly.read_sidecar(song), fancy)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---- tag cache ----
tmp = tempfile.mkdtemp()
try:
    cache_path = os.path.join(tmp, "tags.json")
    cache = {"/music/a.mp3": {"title": "A", "artist": "X", "album": None,
                              "disc": 1, "track": 2, "mtime": 123.0}}
    pleione_tags.save_cache(cache_path, cache)
    loaded = pleione_tags.load_cache(cache_path)
    check("cache round trip", loaded, cache)
    check("fresh entry hit", bool(pleione_tags.fresh_entry(loaded, "/music/a.mp3", 123.0)), True)
    check("stale entry miss", pleione_tags.fresh_entry(loaded, "/music/a.mp3", 124.0), None)
    check("missing entry", pleione_tags.fresh_entry(loaded, "/music/b.mp3", 1), None)
    broken = os.path.join(tmp, "broken.json")
    with open(broken, "w") as f:
        f.write("{not json")
    check("broken cache -> {}", pleione_tags.load_cache(broken), {})
finally:
    shutil.rmtree(tmp, ignore_errors=True)

# ---- drop markers ----
check("drops parse", ly.parse_drops("0:32-1:04, 2:10-2:40"), [[32.0, 64.0], [130.0, 160.0]])
check("drops parse seconds + decimals", ly.parse_drops("64.5-70; 1:04.5 - 1:10"), [[64.5, 70.0], [64.5, 70.0]])
check("drops sorted", ly.parse_drops("2:00-2:30, 0:10-0:20"), [[10.0, 20.0], [120.0, 150.0]])
check("drops skip bad / open / backwards", ly.parse_drops("abc, 1:00-, 2:00-1:00, 3:00-3:00, 5-9"), [[5.0, 9.0]])
check("drops empty", ly.parse_drops(""), [])
check("drops none", ly.parse_drops(None), [])
check("format_clock", [ly.format_clock(x) for x in (0, 5, 32, 65.5, 125.25, 600)],
      ["0:00", "0:05", "0:32", "1:05.5", "2:05.25", "10:00"])
check("drops round trip", ly.parse_drops(ly.format_drops([[32.0, 64.5], [130.0, 160.0]])),
      [[32.0, 64.5], [130.0, 160.0]])
check("clean_drops", ly.clean_drops([[1, 2], ["3", "4"], [5], "x", [9, 8], None, [-1, 4]]), [[1.0, 2.0], [3.0, 4.0]])
check("clean_drops not a list", ly.clean_drops({"a": 1}), [])

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S)")
    sys.exit(1)
print("all tests passed")
