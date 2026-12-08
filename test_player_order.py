"""Player + PlayOrder integration: sequential, shuffle history, previous/next,
gapless hand-over — with GStreamer stubbed.

Run: python3 test_player_order.py
"""
import os
import random
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import test_scan_sort  # noqa: F401  sets up the stubs, runs the scan checks
pl = sys.modules["pleione_player"] if "pleione_player" in sys.modules else None
import pleione_player  # already imported by test_scan_sort

FAILURES = []


def check(name, got, want):
    if got != want:
        FAILURES.append(name)
        print(f"FAIL {name}: got {got!r}, want {want!r}")
    else:
        print(f"ok   {name}")


tmp = tempfile.mkdtemp()
tracks = []
for i in range(6):
    path = os.path.join(tmp, f"0{i + 1} - Song {i + 1}.mp3")
    open(path, "w").close()
    tracks.append(path)


def make_player(shuffle=False, repeat="all"):
    settings = {"folder": tmp, "volume": 0.8, "shuffle": shuffle, "repeat": repeat,
                "resume": False, "gapless": True, "last_track": "", "last_pos": 0.0}
    player = pleione_player.Player.__new__(pleione_player.Player)  # skip __init__'s GStreamer bits
    player.s = settings
    player.tracks = list(tracks)
    player.index = 0
    player.playing = True
    player.order = pleione_player.pleione_order.PlayOrder()
    player.order.reset(len(tracks))
    player.meta, player.tag_cache = {}, {}
    player.lyrics, player.lyrics2 = [], []
    player.base = pleione_player.from_filename(tracks[0])
    player.tags, player.fixed = {}, {}
    player.on_change = player.on_library = None
    player.hold = False
    player.rate = 1.0
    player.queued = None
    player.on_art = None
    return player


# sequential: next/previous walk the list; previous returns what played
p = make_player()
check("start at 0", p.index, 0)
# open()/position() need GStreamer; stub them so we test the order logic
p.open = lambda index, play: setattr(p, "index", index % len(p.tracks))
p.position = lambda: 0.0
p.seek = lambda s: None
p.next()
check("next -> 1", p.index, 1)
p.next()
check("next -> 2", p.index, 2)
p.previous()
check("previous -> 1", p.index, 1)
p.previous()
check("previous -> 0", p.index, 0)
p.next()
check("next after previous returns 1", p.index, 1)
p.next()
check("and then 2", p.index, 2)

# repeat off: automatic stop after everything played once
p = make_player(repeat="off")
p.open = lambda index, play: setattr(p, "index", index % len(p.tracks))
seen = [p.index]
for _ in range(5):
    n = p.order.next(len(p.tracks), False, "off", True)
    if n is not None:
        p.open(n, True)
        seen.append(p.index)
check("repeat-off covers all once", sorted(seen), list(range(6)))
check("repeat-off stops", p.order.next(len(p.tracks), False, "off", True), None)
p.next(automatic=False)                    # manual next still wraps into a fresh cycle
check("manual next wraps", p.index, 0)

# shuffle: no duplicates until all played; previous/next honest
random.seed(11)
p = make_player(shuffle=True)
p.open = lambda index, play: setattr(p, "index", index % len(p.tracks))
seq = [p.index]
for _ in range(5):
    p.next(automatic=True)
    seq.append(p.index)
check("shuffle no repeats", len(set(seq)), 6)
random.seed(11)  # same seed, replay to the third song then go back and forth
p = make_player(shuffle=True)
p.open = lambda index, play: setattr(p, "index", index % len(p.tracks))
p.next(automatic=True)
p.next(automatic=True)
third = p.index
p.position = lambda: 0.0
p.previous()
back = p.index
check("shuffle previous moved", back != third, True)
p.next(automatic=False)
check("shuffle next after previous returns", p.index, third)

# Find: play_index truncates and continues from the pick
p = make_player(shuffle=False)
p.open = lambda index, play: setattr(p, "index", index % len(p.tracks))
p.play_index(4)
check("find lands", p.index, 4)
p.next()
check("next continues after find", p.index, 5)
p.play_index(1)
p.next()
check("next after second find", p.index, 2)

# gapless: peek -> queue -> commit
p = make_player(shuffle=True)
p.open = lambda index, play: setattr(p, "index", index % len(p.tracks))
peeked = p.next_index()
check("peeked song", peeked, p.order.order[p.order.cursor + 1])
p.gapless_advance(peeked, p.tracks[peeked])
check("commit lands", p.index, peeked)
check("cursor committed", p.order.current(), peeked)

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S)")
    sys.exit(1)
print("player order tests passed")
