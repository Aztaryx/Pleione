"""Tempo changes and hand-tapped effect events. No GTK in here, so it is easy to test.

Tempo changes     "1:32=140, 2:40=90"  <->  [[92.0, 140.0], [160.0, 90.0]]
                  The song's own BPM and "a beat falls at" time set the grid up to the first
                  change. A change starts a fresh grid: its first beat lands exactly on its time.
                  BPM 0 in a change switches the beat pulse off from there.

Tapped events     "0:32.5 glow+burst, 0:34 slide"  <->  [[32.5, "glow"], [32.5, "burst"], [34.0, "slide"]]
                  glow   the halo around the circle and the open bar
                  slide  the diagonal shine across the open bar
                  burst  the stars thrown out of the circle
                  A song's events either merge with the effects its drops make on the beat,
                  or replace them (see MODES).
"""
import bisect
import math
import re

import pleione_lyrics as ly

KINDS = ("glow", "slide", "burst")
MODES = ("merge", "override")
ALIASES = {"glow": "glow", "g": "glow", "halo": "glow",
           "slide": "slide", "s": "slide", "sweep": "slide", "shine": "slide",
           "burst": "burst", "b": "burst", "star": "burst", "stars": "burst"}

_TIME = ly._DROP_TIME                         # 64  64.5  1:04  1:04.5


def _finite(value, fallback=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return number if math.isfinite(number) else fallback


# ---- tempo changes ----
def clean_changes(raw):
    """pleione.json value -> sorted [[seconds, bpm], ...]. Anything malformed is skipped,
    and two changes at the same moment keep the later one."""
    found = {}
    for item in raw if isinstance(raw, list) else []:
        try:
            when, bpm = float(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if math.isfinite(when) and math.isfinite(bpm) and when >= 0 and bpm >= 0:
            found[round(when, 3)] = bpm
    return sorted([when, bpm] for when, bpm in found.items())


def parse_changes(text):
    """'1:32=140, 2:40=90' -> [[92.0, 140.0], [160.0, 90.0]]. Commas or new lines separate."""
    out = []
    for item in re.split(r"[,;\n]+", text or ""):
        found = re.match(rf"^\s*({_TIME})\s*(?:=|\s)\s*(\d+(?:\.\d+)?|\.\d+)\s*(?:bpm)?\s*$", item, re.I)
        if found:
            out.append([round(ly._clock_seconds(found.group(1)), 2), float(found.group(2))])
    return clean_changes(out)


def format_bpm(bpm):
    bpm = float(bpm)
    return str(int(bpm)) if bpm == int(bpm) else f"{bpm:.2f}".rstrip("0").rstrip(".")


def format_changes(changes):
    return ", ".join(f"{ly.format_clock(when)}={format_bpm(bpm)}" for when, bpm in clean_changes(changes))


class TempoMap:
    """Beat position at any moment of a song, across tempo changes."""

    def __init__(self, bpm=0.0, offset=0.0, changes=None):
        bpm, offset = max(0.0, _finite(bpm)), _finite(offset)
        self.starts, self.bpms = [-math.inf], [bpm]
        self.anchors, self.bases = [offset], [0.0]
        for when, new in clean_changes(changes):
            last = len(self.starts) - 1
            count = self.bases[last]
            if self.bpms[last] > 0:
                count += (when - self.anchors[last]) * self.bpms[last] / 60.0
            self.starts.append(when)
            self.bpms.append(new)
            self.anchors.append(when)
            self.bases.append(float(math.ceil(count - 1e-6)))   # whole beats, so the half-time count carries on

    def at(self, t):
        """(bpm, beats so far, seconds since the last beat) at song time t, or None with no beat there."""
        i = bisect.bisect_right(self.starts, t) - 1
        bpm = self.bpms[i]
        if not bpm > 0:
            return None
        beats = self.bases[i] + (t - self.anchors[i]) * bpm / 60.0
        return bpm, beats, (beats % 1.0) * 60.0 / bpm

    def bpm_at(self, t):
        return self.bpms[max(0, bisect.bisect_right(self.starts, t) - 1)]

    @property
    def active(self):
        return any(b > 0 for b in self.bpms)


# ---- tapped events ----
def clean_events(raw):
    """pleione.json value -> sorted unique [[seconds, kind], ...]."""
    found = set()
    for item in raw if isinstance(raw, list) else []:
        try:
            when, kind = float(item[0]), str(item[1]).strip().lower()
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        kind = ALIASES.get(kind)
        if kind and math.isfinite(when) and when >= 0:
            found.add((round(when, 3), kind))
    return sorted([when, kind] for when, kind in found)


def parse_events(text):
    """'0:32.5 glow+burst, 0:34 slide' -> [[32.5, 'glow'], [32.5, 'burst'], [34.0, 'slide']]."""
    out = []
    for item in re.split(r"[,;\n]+", text or ""):
        found = re.match(rf"^\s*({_TIME})\s+(.+?)\s*$", item)
        if not found:
            continue
        when = round(ly._clock_seconds(found.group(1)), 2)
        for word in re.split(r"[\s+/&]+", found.group(2)):
            out.append([when, word])
    return clean_events(out)


def format_events(events):
    groups = {}
    for when, kind in clean_events(events):
        groups.setdefault(when, []).append(kind)
    return ", ".join(f"{ly.format_clock(when)} {'+'.join(sorted(kinds, key=KINDS.index))}"
                     for when, kinds in sorted(groups.items()))


def clean_mode(value):
    return value if value in MODES else "merge"


class EventTrack:
    """A song's tapped events, ready to ask "how long ago did this last fire?"."""

    def __init__(self, events=None, mode="merge"):
        self.events = clean_events(events)
        self.mode = clean_mode(mode)
        self.times = {kind: [when for when, k in self.events if k == kind] for kind in KINDS}

    @property
    def replaces(self):
        """True when taps stand in for the effects drops make on the beat.
        With no taps there is nothing to stand in, so the drops keep working."""
        return self.mode == "override" and bool(self.events)

    def since(self, kind, t, window):
        """Seconds since the latest `kind` event at or before t, if that is within `window`."""
        times = self.times.get(kind) or []
        i = bisect.bisect_right(times, t) - 1
        if i < 0:
            return None
        age = t - times[i]
        return age if age <= window else None

    def fired(self, kind, before, now):
        """How many `kind` events fall in (before, now]."""
        times = self.times.get(kind) or []
        return bisect.bisect_right(times, now) - bisect.bisect_right(times, before)
