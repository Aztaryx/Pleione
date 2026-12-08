"""Timed lyrics.

By line:  [00:12.30] Words of the line
By word:  <00:12.80>Words <00:13.00>of <00:13.20>the <00:13.40>line
Syllable: <00:14.00>beautiful{00:14.30}{00:14.80}   (times of the 2nd, 3rd... syllable)
Repeats:  [00:12.30][01:45.00] A chorus line      (one line, several times)
A time with no words, like [01:00.00], clears the screen.
[offset:+300] (LRC) makes every time 300 ms earlier.
LRC files are also read with:  [mm:ss:cc] (colon before the hundredths, e.g. [00:12:30])
and  [h:mm:ss.xx] (hours, e.g. [1:02:03.50]); both are converted to [mm:ss.xx] on import.
[Verse 1]  A line that is only a [tag] is a section marker. It is never timed
           and stays "in effect" until the next one.
(words)    Text in parentheses can be moved to the editor's ( ) tab, a second
           lyric track that is timed separately.
"""
import bisect
import codecs
import os
import re
import sys
from dataclasses import dataclass, field

_STAMP = r"\[\d+:\d+(?:\.\d+)?\]"
# The first stamp is captured (editor code reads groups 1 and 2); the match
# covers the whole run of stamps and the spaces after it.
LINE_TAG = re.compile(r"^\s*\[(\d+):(\d+(?:\.\d+)?)\](?:\s*" + _STAMP + r")*\s*")
STAMP = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
WORD_TAG = re.compile(r"<(\d+):(\d+(?:\.\d+)?)>")
SYL_TAG = re.compile(r"\{(\d+):(\d+(?:\.\d+)?)\}")     # a later syllable, written after its word
SPLIT = re.compile(r"(<\d+:\d+(?:\.\d+)?>)|\s+")    # a time tag, or a gap
OFFSET_TAG = re.compile(r"^\s*\[offset:\s*([+-]?\d+)\s*\]\s*$", re.I)
META_TAG = re.compile(r"^\s*\[[A-Za-z#]+:.*\]\s*$")  # [ti:..] [ar:..] [al:..] ...
_SECTION = re.compile(r"^\s*\[([^\[\]]+)\]\s*$")      # a row that is only [something]
_CLOCK = re.compile(r"^\d+:\d+(?:\.\d+)?$")               # [01:00.00]: a time, not a name

LEAD = .05           # show a line 50 ms before its timestamp
FADE = .08           # short fade used when a new line takes over
SWITCH_DELAY = .02   # let the new line appear before the previous one fades
LAST_WORD_DWELL = .25    # a line never goes while its last word was lit for less than this
ENCODING = ""            # force one encoding for .lrc files that are not UTF-8, e.g. "gbk" or "shift_jis"
                         # (config key "lrc_encoding"); "" = detect
SWEEP_MAX = 1.5          # longest sweep across one word, so a long pause does not make it crawl


def seconds(match):
    return int(match.group(1)) * 60 + float(match.group(2))


def stamp(t):
    cs = max(0, round(t * 100))
    return f"{cs // 6000:02d}:{cs % 6000 / 100:05.2f}"


@dataclass
class Line:
    start: float
    words: list = field(default_factory=list)       # [(word, time), ...]
    section: str = None                             # the [tag] in effect, e.g. "Verse 1"
    beats: list = field(default_factory=list)       # per word: tapped times of its later syllables

    def __post_init__(self):
        self.times = [t for _, t in self.words]
        if len(self.beats) != len(self.words):
            self.beats = [() for _ in self.words]

    @property
    def last_time(self):
        """When the last word or tapped syllable starts."""
        return max((self.words[-1][1],) + tuple(self.beats[-1]))

    def lit(self, t):
        """How many words have started by time t."""
        return bisect.bisect_right(self.times, t)


class Lyrics(list):
    """A list of Line, sorted by start, that remembers its start times."""

    def __init__(self, lines=()):
        super().__init__(lines)
        self.starts = [line.start for line in self]


def _as_lyrics(lines):
    """Accept old (start, words) tuples as well as Line objects."""
    if isinstance(lines, Lyrics):
        return lines
    return Lyrics(l if isinstance(l, Line) else Line(l[0], list(l[1])) for l in lines)


def parse(rows, offset=0.0):
    """-> Lyrics (sorted by start). `offset` seconds are added to every time."""
    shift = offset
    result = []
    section = None
    for row in rows:
        if is_section(row):
            section = _SECTION.match(row).group(1).strip()
            continue
        found = OFFSET_TAG.match(row)
        if found:
            shift -= int(found.group(1)) / 1000
            continue
        head = LINE_TAG.match(row)
        stamps = [int(m.group(1)) * 60 + float(m.group(2))
                  for m in STAMP.finditer(head.group(0))] if head else [None]
        body = row[head.end():] if head else row
        tags = list(WORD_TAG.finditer(body))
        if stamps[0] is None:
            if not tags:
                continue                      # not timed yet
            stamps = [seconds(tags[0])]
        base = stamps[0]
        words, beats, current, position = [], [], base, 0
        for tag in tags + [None]:
            end = tag.start() if tag else len(body)
            for token in body[position:end].split():
                word = SYL_TAG.sub("", token)
                if word:
                    words.append((word, current))
                    beats.append(tuple(seconds(m) for m in SYL_TAG.finditer(token)))
            if tag:
                current, position = seconds(tag), tag.end()
        for when in stamps:                   # a repeated line is the same words, moved
            delta = when - base
            result.append(Line(when, [(w, t + delta) for w, t in words], section,
                               [tuple(t + delta for t in b) for b in beats]))
    if shift:
        for line in result:
            line.start = max(0.0, line.start + shift)
            line.words = [(w, max(0.0, t + shift)) for w, t in line.words]
            line.times = [t for _, t in line.words]
            line.beats = [tuple(max(0.0, t + shift) for t in b) for b in line.beats]
    result.sort(key=lambda line: line.start)
    return Lyrics(result)


def sweep_state(words, t, sweep=True):
    """How far the colour has got through one line at time t.

    -> (mask, active, fraction). Bit i of `mask` means word i is fully lit.
    `active` is the word being swept (not in the mask yet) or None, and
    `fraction` (0..1) is how much of it is lit. A word sweeps until the next
    word starts. Words that share one time, as in line-timed lyrics, light at
    once. With `sweep` off every word lights whole at its time.
    """
    started = [i for i, (_, when) in enumerate(words) if t >= when]
    mask = sum(1 << i for i in started)
    if not sweep or not started:
        return mask, None, 0.0
    i = max(started, key=lambda n: (words[n][1], n))      # the latest word to start
    when = words[i][1]
    if sum(1 for _, other in words if other == when) > 1:
        return mask, None, 0.0
    later = [other for _, other in words if other > when]
    length = min(min(later) - when, SWEEP_MAX) if later else LAST_WORD_DWELL
    fraction = (t - when) / max(.001, length)
    if fraction >= 1:
        return mask, None, 0.0
    return mask & ~(1 << i), i, max(0.0, fraction)


def split_syllables(word, count):
    """-> character positions [0, ..., len(word)] cutting `word` into `count` syllables
    (fewer if the word is too short). Spelling is only a guide, so cuts are approximate."""
    size = len(word)
    count = max(1, min(count, size))
    if count == 1:
        return [0, size]
    low = word.lower()
    vowels = [c in "aeiouy" for c in low]
    for i, c in enumerate(low[:-1]):
        if c == "y" and vowels[i + 1] and (i == 0 or not low[i - 1].isalpha()):
            vowels[i] = False                                  # "you", "yeah"
    runs = [m.span() for m in re.finditer("1+", "".join("1" if v else "0" for v in vowels))]
    cuts = set()
    for (_, end), (start, _) in zip(runs, runs[1:]):
        between = low[end:start]
        if len(between) < 2 or between[:2] in ("th", "ch", "sh", "ph", "wh"):
            cuts.add(end)                                      # ba|by, no|thing
        else:
            cuts.add(end + (2 if between[:2] == "ck" else 1))  # mor|tis, wick|ed
    for i, c in enumerate(word):                               # Chinese: one character each
        if _HAN.match(c):
            cuts.update((i, i + 1))
        elif c == "-":
            cuts.add(i + 1)
    cuts -= {0, size}
    if len(cuts) >= count and re.search(r"[^aeiouy](e|ed|es)\W*$", low) \
            and not re.search(r"[^aeiouy]les?\W*$", low):
        cuts.discard(max(cuts))                                # the silent ending of "makes"
    while len(cuts) > count - 1:                               # drop the cut leaving the least
        edges = [0] + sorted(cuts) + [size]
        i = min(range(1, len(edges) - 1), key=lambda n: edges[n + 1] - edges[n - 1])
        cuts.discard(edges[i])
    inside = [i for a, b in reversed(runs) for i in range(a + 1, b)]   # go|ing, ra|di|o
    while len(cuts) < count - 1:
        spare = next((i for i in inside if i not in cuts), None)
        if spare is None:
            edges = [0] + sorted(cuts) + [size]
            a, b = max(zip(edges, edges[1:]), key=lambda e: e[1] - e[0])
            spare = (a + b) // 2
        cuts.add(spare)
    return [0] + sorted(cuts) + [size]


def syllable_state(line, t, sweep=True, fixes=None):
    """Like sweep_state, but one syllable at a time.

    -> (mask, active, piece). `piece` is None, or (first character, end character,
    fraction) of the syllable of word `active` being filled; the characters before
    it are fully lit. Tapped syllable times are used when the word has them,
    otherwise the word's time is shared evenly between its estimated syllables.
    """
    words = line.words
    started = [i for i, (_, when) in enumerate(words) if t >= when]
    mask = sum(1 << i for i in started)
    if not started:
        return mask, None, None
    i = max(started, key=lambda n: (words[n][1], n))
    word, when = words[i]
    if sum(1 for _, other in words if other == when) > 1:      # line-timed: nothing to go on
        return mask, None, None
    later = min((other for _, other in words if other > when), default=None)
    tapped = [b for b in line.beats[i] if b > when and (later is None or b < later)]
    if tapped:
        times = [when] + sorted(tapped)
        end = later if later is not None else times[-1] + LAST_WORD_DWELL
        cuts = split_syllables(word, len(times))
        times = times[:len(cuts) - 1]
    else:
        cuts = split_syllables(word, syllables(word, fixes))
        count = len(cuts) - 1
        length = min(later - when, SWEEP_MAX) if later is not None else LAST_WORD_DWELL * count
        times = [when + length * k / count for k in range(count)]
        end = when + length
    k = bisect.bisect_right(times, t) - 1
    final = k == len(times) - 1
    stop = end if final else times[k + 1]
    fraction = (t - times[k]) / max(.001, min(stop - times[k], SWEEP_MAX)) if sweep else 1.0
    if final and fraction >= 1:
        return mask, None, None
    return mask & ~(1 << i), i, (cuts[k], cuts[k + 1], max(0.0, min(1.0, fraction)))


def appears(lines, i):
    """When line i comes on screen: a few milliseconds before its timestamp."""
    line = lines[i]
    return line.start if not line.words else max(0.0, line.start - LEAD)


def views(lines, t, hold):
    """Return every line still visible as (line, age, opacity) tuples.

    A line fades ``hold`` seconds after its last timed word or syllable starts. If the
    following line arrives sooner, it takes over instead: once the last word
    has been lit for LAST_WORD_DWELL and the new line has been up for
    SWITCH_DELAY. Empty timed lines remain explicit clear-screen markers.
    """
    lines = _as_lyrics(lines)
    result = []
    top = bisect.bisect_right(lines.starts, t + LEAD)   # lines that may have appeared
    for i in range(max(0, top - 6), top):
        words = lines[i].words
        if not words:
            continue
        shown_at = appears(lines, i)
        if t < shown_at:
            continue
        last = lines[i].last_time
        fade_at = last + hold
        if i + 1 < len(lines):
            takeover = max(last + LAST_WORD_DWELL,
                           appears(lines, i + 1) + SWITCH_DELAY)
            fade_at = min(fade_at, takeover)
        opacity = 1.0 - max(0.0, t - fade_at) / max(.001, FADE)
        if opacity > 0:
            result.append((lines[i], t - shown_at, min(1.0, opacity)))
    return result


def view(lines, t, hold):
    """Compatibility helper: return the newest visible line, if any."""
    shown = views(lines, t, hold)
    return shown[-1] if shown else None


def upcoming_line(lines, t):
    """-> (line, seconds until it appears) for the next line, or None.
    An empty clear-screen marker means nothing is coming."""
    lines = _as_lyrics(lines)
    i = bisect.bisect_right(lines.starts, t + LEAD)
    if i < len(lines) and lines[i].words:
        return lines[i], appears(lines, i) - t
    return None


# ---- section tags and (parentheses) ----

def is_section(row):
    """True for a row that is only a name in brackets, like [Verse 1] or [Drop].
    Times ([01:23.45]) and LRC headers ([ti:...], [offset:...]) are not sections."""
    found = _SECTION.match(row or "")
    if not found:
        return False
    inner = found.group(1).strip()
    if not inner or _CLOCK.match(inner) or OFFSET_TAG.match(row):
        return False
    return not re.match(r"^(ti|ar|al|au|by|re|ve|length|offset|la):", inner, re.I)


def section_at(rows, index):
    """-> the name of the section in effect at row `index` (the nearest [tag] at or
    above it), or None before the first one."""
    for i in range(min(index, len(rows) - 1), -1, -1):
        if is_section(rows[i]):
            return _SECTION.match(rows[i]).group(1).strip()
    return None


def _paren_groups(text):
    """-> (text without the (groups), [group texts without their outer parentheses]),
    or None if the parentheses do not balance."""
    depth, keep, group, groups = 0, [], [], []
    for ch in text:
        if ch == "(":
            if depth:
                group.append(ch)
            depth += 1
        elif ch == ")":
            if depth == 0:
                return None
            depth -= 1
            if depth:
                group.append(ch)
            else:
                groups.append("".join(group).strip())
                group = []
        elif depth:
            group.append(ch)
        else:
            keep.append(ch)
    if depth:
        return None
    return "".join(keep), [g for g in groups if g]


def split_parens(rows):
    """Cut (parenthesis) text out of untimed lyric rows.

    -> (main rows, rows for the ( ) tab, lines moved, lines skipped)

    * The (...) text of each line becomes one row for the ( ) tab, without the
      outer parentheses; several groups on a line are joined with a space.
    * A line that was only (...) disappears from the main rows.
    * Section tags, LRC headers and blank rows are kept as they are.
    * Rows that already have times, or whose parentheses do not balance, are
      left alone; the timed ones are counted in `skipped`.
    """
    main, back, moved, skipped = [], [], 0, 0
    for row in rows:
        if not row.strip() or is_section(row) or OFFSET_TAG.match(row) or META_TAG.match(row) \
                or "(" not in row:
            main.append(row)
            continue
        if LINE_TAG.match(row) or WORD_TAG.search(row):
            skipped += 1
            main.append(row)
            continue
        split = _paren_groups(row)
        if split is None or not split[1]:
            main.append(row)
            continue
        rest, groups = split
        rest = " ".join(rest.split())
        if rest:
            main.append(rest)
        back.append(" ".join(groups))
        moved += 1
    return main, back, moved, skipped


# ---- tapping (used by the editor) ----

def untimed(row, start):
    """-> (position, word) of the first word without its own time, or None."""
    position, tagged = start, False
    for gap in list(SPLIT.finditer(row, start)) + [None]:
        end = gap.start() if gap else len(row)
        if end > position:                    # there is a word here
            if not tagged:
                return position, row[position:end]
            tagged = False
        if gap:
            tagged = tagged or bool(gap.group(1))
            position = gap.end()
    return None


def find_next(rows, by_word):
    """-> (row number, position, text) that the next tap will time, or None."""
    for i, row in enumerate(rows):
        if not row.strip():
            continue
        head = LINE_TAG.match(row)
        if not head and (OFFSET_TAG.match(row) or META_TAG.match(row) or is_section(row)):
            continue                                  # LRC headers and [Sections] are not lyrics
        if not by_word:
            if not head and not WORD_TAG.search(row):
                return i, 0, row.strip()
        elif not (head and not WORD_TAG.search(row)):    # skip whole-line timing
            found = untimed(row, head.end() if head else 0)
            if found:
                return (i,) + found
    return None


def _word_end(row, start):
    """Where the word (with any syllable times) that begins at `start` ends."""
    gap = SPLIT.search(row, start)
    return gap.start() if gap else len(row)


def _drop_tag(row, tag):
    """The row without this word time and without the word's syllable times."""
    end = _word_end(row, tag.end())
    return row[:tag.start()] + SYL_TAG.sub("", row[tag.end():end]) + row[end:]


def tap(rows, t, by_word):
    """Time the next untimed line or word. -> (rows, True if something was timed)."""
    rows = list(rows)
    found = find_next(rows, by_word)
    if not found:
        return rows, False
    i, at, _ = found
    if by_word:
        rows[i] = rows[i][:at] + f"<{stamp(t)}>" + rows[i][at:]
    else:
        rows[i] = f"[{stamp(t)}] {rows[i].strip()}"
    return rows, True


def undo(rows, by_word):
    """Remove the last time added by tapping."""
    rows = list(rows)
    for i in range(len(rows) - 1, -1, -1):
        if by_word:
            tags = list(WORD_TAG.finditer(rows[i]))
            if tags:
                rows[i] = _drop_tag(rows[i], tags[-1])
                return rows
        else:
            head = LINE_TAG.match(rows[i])
            if head and rows[i][head.end():].strip():
                rows[i] = rows[i][head.end():]
                return rows
    return rows


def undo_line(rows, by_word):
    """Remove every time from the last line that has any.
    -> (rows, the first time that line had, or None if nothing was timed)."""
    rows = list(rows)
    for i in range(len(rows) - 1, -1, -1):
        if by_word:
            tags = list(WORD_TAG.finditer(rows[i]))
            if tags:
                first = seconds(tags[0])
                rows[i] = SYL_TAG.sub("", WORD_TAG.sub("", rows[i]))
                return rows, first
        else:
            head = LINE_TAG.match(rows[i])
            if head and rows[i][head.end():].strip():
                first = seconds(head)
                rows[i] = rows[i][head.end():]
                return rows, first
    return rows, None


def nudge(rows, by_word, delta):
    """Move the last tapped time by `delta` seconds. -> (rows, new time or None)."""
    rows = list(rows)
    for i in range(len(rows) - 1, -1, -1):
        if by_word:
            tags = list(WORD_TAG.finditer(rows[i]))
            if tags:
                tag, shape = tags[-1], "<{}>"
                later = list(SYL_TAG.finditer(rows[i], tag.end(), _word_end(rows[i], tag.end())))
                if later:                              # the last tap was a syllable of this word
                    tag, shape = later[-1], "{{{}}}"
                when = max(0.0, seconds(tag) + delta)
                rows[i] = rows[i][:tag.start()] + shape.format(stamp(when)) + rows[i][tag.end():]
                return rows, when
        else:
            head = LINE_TAG.match(rows[i])
            if head and rows[i][head.end():].strip():
                when = max(0.0, seconds(head) + delta)
                rows[i] = f"[{stamp(when)}] " + rows[i][head.end():].lstrip()
                return rows, when
    return rows, None


def clear(rows):
    return [SYL_TAG.sub("", WORD_TAG.sub("", LINE_TAG.sub("", r))) for r in rows]


def upcoming(rows, by_word):
    """The text the next tap will time."""
    found = find_next(rows, by_word)
    return found[2] if found else None


# ---- syllables (for the editor's "By syllable" tapping) ----

# Words the counter gets wrong. Add your own: "word": number of beats you sing it on.
SYLLABLE_FIXES = {
    "every": 2, "fire": 2, "fires": 2, "hour": 2, "hours": 2, "flower": 2, "flowers": 2,
    "power": 2, "tower": 2, "shower": 2, "create": 2, "created": 3, "people": 2,
    "being": 2, "quiet": 2, "science": 2, "business": 2, "wicked": 2, "naked": 2,
    "beloved": 3, "blessed": 2, "chocolate": 2, "the": 1,
    "everybody": 4, "everyone": 3, "everything": 3, "everywhere": 3, "different": 3,
    "favorite": 3, "family": 3, "interesting": 3, "camera": 3, "evening": 2,
    "reality": 4, "realities": 4, "realize": 3, "realized": 3, "realizes": 3, "realizing": 4,
    "realise": 3, "realised": 3, "realistic": 4, "realism": 3,
}
_VOWEL_RUN = re.compile(r"[aeiouy]+")
_HAN = re.compile("[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002a6df]")  # one syllable each


def parse_fixes(text):
    """"desire=3, fire 2" (commas or new lines) -> {"desire": 3, "fire": 2}. Bad bits are skipped."""
    out = {}
    for item in re.split(r"[,;\n]+", text or ""):
        found = re.match(r"^\s*([^=:\s]+)\s*[=:\s]\s*(\d{1,2})\s*$", item)
        if found:
            key = re.sub(r"[^a-z]", "", found.group(1).lower())
            if key and int(found.group(2)) > 0:
                out[key] = int(found.group(2))
    return out


def format_fixes(fixes):
    return ", ".join(f"{w}={n}" for w, n in sorted((fixes or {}).items()))


# ---- drop markers: "0:32-1:04, 2:10-2:40" <-> [[32.0, 64.0], [130.0, 160.0]] ----
_DROP_TIME = r"\d+(?::\d{1,2}(?:\.\d+)?|(?:\.\d+)?)"      # 64  64.5  1:04  1:04.5


def _clock_seconds(text):
    minutes, _, seconds = text.rpartition(":")
    return (int(minutes) * 60 if minutes else 0) + float(seconds)


def parse_drops(text):
    """Drop sections as seconds. Commas or new lines separate them; bad bits are skipped."""
    out = []
    for item in re.split(r"[,;\n]+", text or ""):
        found = re.match(rf"^\s*({_DROP_TIME})\s*[-\u2013]\s*({_DROP_TIME})\s*$", item)
        if found:
            start, end = _clock_seconds(found.group(1)), _clock_seconds(found.group(2))
            if end > start:
                out.append([round(start, 2), round(end, 2)])
    return sorted(out)


def format_clock(seconds):
    """65.5 -> '1:05.5', 32 -> '0:32'."""
    minutes, cs = divmod(round(max(0.0, float(seconds)) * 100), 6000)
    whole, hundredths = divmod(cs, 100)
    frac = f".{hundredths:02d}".rstrip("0") if hundredths else ""
    return f"{minutes}:{whole:02d}{frac}"


def format_drops(drops):
    return ", ".join(f"{format_clock(a)}-{format_clock(b)}" for a, b in (drops or []))


def clean_drops(raw):
    """pleione.json value -> sorted [[start, end], ...], ignoring anything malformed."""
    out = []
    for item in raw if isinstance(raw, list) else []:
        try:
            start, end = float(item[0]), float(item[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if end > start >= 0:
            out.append([start, end])
    return sorted(out)


def _part_syllables(word, fixes=None):
    """Syllables in one run of letters. A rule-of-thumb counter: close, not perfect."""
    if fixes and word in fixes:
        return fixes[word]
    if word in SYLLABLE_FIXES:
        return SYLLABLE_FIXES[word]
    word = re.sub(r"^y(?=[aeiou])", "", word)          # the y in "you", "yeah" is a consonant
    n = len(_VOWEL_RUN.findall(word))
    if n > 1:
        if re.search(r"[^aeiouy]e$", word) and not re.search(r"[^aeiouy]le$", word):
            n -= 1                                     # silent final e: "love", "make"
        elif word.endswith("ed") and not word.endswith(("ted", "ded")):
            n -= 1                                     # "loved", "played"
        elif (word.endswith("es") and not word.endswith(("ses", "xes", "zes", "ches", "shes",
                                                         "ces", "ges"))
              and not re.search(r"[^aeiouy]les$", word)):
            n -= 1                                     # "makes", "goes"
    n += len(re.findall(r"(?<![tcsgxq])(?:ia|io)", word))      # "media", "radio"; not "nation"
    if len(word) > 3 and word.endswith("ing") and word[-4] in "aeiouy":
        n += 1                                         # "going", "playing", "seeing"
    return max(1, n)


def syllables(word, fixes=None):
    """How many taps a sung word probably takes. Punctuation is ignored, hyphens split.
    Each Chinese character counts as one (erhua like 花儿 is the exception: skip the extra tap).
    `fixes` ({"desire": 3}) beat the built-in list; they match the whole word or a hyphen part."""
    han = len(_HAN.findall(word))                      # Chinese: one character, one syllable
    cleaned = word.lower().replace("'", "").replace("\u2019", "")
    parts = re.findall(r"[a-z]+", cleaned)
    if not parts:
        return han or 1                                # "&", "...", "2x": still one tap
    whole = "".join(parts)
    if fixes and whole in fixes:
        return fixes[whole] + han
    return sum(_part_syllables(p, fixes) for p in parts) + han


class SyllableTaps:
    """Tap once per sung syllable. The first tap on a word writes its <time>; each
    further tap is saved after the word as a {time}. Undo steps back one tap.
    """

    def __init__(self):
        self.fixes = {}                    # word -> syllables, set by the editor before each tap
        self.reset()

    def reset(self):
        self.left, self.total, self.at, self.log = 0, 0, None, []

    def _state(self):
        return self.left, self.total, self.at

    def tap(self, rows, t):
        """-> (rows, True if the tap was used)."""
        before = self._state()
        if self.left > 0:
            rows = list(rows)
            i, at = self.at
            tag = WORD_TAG.match(rows[i], at)
            if tag:
                end = _word_end(rows[i], tag.end())
                rows[i] = rows[i][:end] + "{" + stamp(t) + "}" + rows[i][end:]
            self.left -= 1
            self.log.append(("syllable", before))
            return rows, True
        found = find_next(rows, True)
        if not found:
            return rows, False
        rows, ok = tap(rows, t, True)
        if ok:
            self.total = syllables(found[2], self.fixes)
            self.left = self.total - 1
            self.at = found[:2]
            self.log.append(("tag", before))
        return rows, ok

    def finish_word(self):
        """The word was shorter than counted: the next tap starts the next word."""
        if self.left <= 0:
            return False
        self.log.append(("finish", self._state()))
        self.left = 0
        return True

    def undo(self, rows):
        if not self.log:
            return undo(rows, True)
        kind, (self.left, self.total, self.at) = self.log.pop()
        if kind == "tag":
            return undo(rows, True)
        if kind == "syllable":
            rows = list(rows)
            i, at = self.at
            tag = WORD_TAG.match(rows[i], at)
            if tag:
                later = list(SYL_TAG.finditer(rows[i], tag.end(), _word_end(rows[i], tag.end())))
                if later:
                    rows[i] = rows[i][:later[-1].start()] + rows[i][later[-1].end():]
        return rows


# ---- LRC files ----

def shift_rows(rows, delta):
    """Add `delta` seconds to every time in the rows."""
    def moved(match):
        return f"[{stamp(max(0.0, seconds(match) + delta))}]"

    def moved_word(match):
        return f"<{stamp(max(0.0, seconds(match) + delta))}>"

    def moved_syllable(match):
        return "{" + stamp(max(0.0, seconds(match) + delta)) + "}"
    out = []
    for row in rows:
        head = LINE_TAG.match(row)
        cut = head.end() if head else 0
        first = STAMP.sub(moved, row[:cut]) if head else ""
        out.append(first + SYL_TAG.sub(moved_syllable, WORD_TAG.sub(moved_word, row[cut:])))
    return out


_ODD_STAMP = re.compile(r"([\[<])(\d+):(\d{1,2}):(\d{1,2})(?:\.(\d+))?([\]>])")


def _standard_stamp(match):
    """[mm:ss:cc] and [h:mm:ss.xx] -> [mm:ss.xx]. A dot means hours; no dot means the
    last number is hundredths of a second."""
    opener, a, b, c, fraction, closer = match.groups()
    if (opener, closer) not in (("[", "]"), ("<", ">")):
        return match.group(0)
    if fraction is not None:
        total = int(a) * 3600 + int(b) * 60 + int(c) + float("0." + fraction)
    else:
        total = int(a) * 60 + int(b) + int(c) / 10 ** len(c)
    return f"{opener}{stamp(total)}{closer}"


def from_lrc(text):
    """LRC or enhanced-LRC text -> editor rows. Tags like [ar:] are dropped;
    [offset:] is applied to the times."""
    rows, shift = [], 0.0
    for raw in text.splitlines():
        row = _ODD_STAMP.sub(_standard_stamp, raw.rstrip())
        found = OFFSET_TAG.match(row)
        if found:
            shift = -int(found.group(1)) / 1000
        elif LINE_TAG.match(row) or not META_TAG.match(row):
            rows.append(row)
    return shift_rows(rows, shift) if shift else rows


def to_lrc(rows, title="", artist=""):
    """Editor rows -> LRC text. Rows that were never timed are left out."""
    out = []
    if title:
        out.append(f"[ti:{title}]")
    if artist:
        out.append(f"[ar:{artist}]")
    for row in rows:
        row = SYL_TAG.sub("", row)                  # LRC has no syllable times
        if OFFSET_TAG.match(row):
            continue
        if LINE_TAG.match(row):
            out.append(row.strip())
        else:
            tag = WORD_TAG.search(row)
            if tag:
                out.append(f"[{stamp(seconds(tag))}] {row.strip()}")
    return "\n".join(out) + "\n"


def read_text(path):
    """-> (text, encoding used). UTF-8 (with or without a BOM) or UTF-16 with a BOM first; then
    ENCODING if one is set; last Windows-1252, which accepts any byte and is right for most
    Western files. There is deliberately no guessing: on short lyric files a detector is wrong
    more often than this. Old Chinese/Japanese/Korean files need ENCODING ("gbk", "shift_jis",
    "cp949"), set as "lrc_encoding" in the config."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    if ENCODING:
        try:
            return raw.decode(ENCODING), ENCODING
        except (UnicodeDecodeError, LookupError):
            pass
    return raw.decode("cp1252", errors="replace"), "cp1252"


def data_dir():
    """~/.local/share/pleione (or $XDG_DATA_HOME/pleione): sidecars and drafts
    for read-only music folders, the tag cache, editor drafts."""
    root = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(root, "pleione")


_told = set()


def fallback_name(path, suffix=""):
    """A stable file name for a song's sidecar inside the data dir (used when the
    music folder is read-only). Survives the folder being renamed? No — it is
    keyed to the absolute path, which is exactly why the sidecar next to the
    audio is tried first: that one travels with the file."""
    import hashlib
    digest = hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:12]
    return f"{os.path.splitext(os.path.basename(path))[0]}-{digest}{suffix}.lrc"


def sidecar_candidates(path, suffix="", fallback_dir=None, artist=None, title=None):
    """Candidate LRC paths in priority order: exact basename, tagged display name,
    then the same names in a sibling lyrics/ folder and the private fallback directory."""
    folder = os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    names = [stem + suffix + ".lrc"]
    if artist and title:
        # A slash or path separator in a tag must never escape the lyrics folder.
        def safe(part):
            return " ".join(str(part).replace("/", " ").replace("\\", " ").split()).strip(" .")
        display = " - ".join(part for part in (safe(artist), safe(title)) if part)
        if display and display + suffix + ".lrc" not in names:
            names.append(display + suffix + ".lrc")
    candidates = [os.path.join(folder, name) for name in names]
    candidates.extend(os.path.join(folder, "lyrics", name) for name in names)
    if fallback_dir:
        candidates.append(os.path.join(fallback_dir, fallback_name(path, suffix)))
    # Keep order while removing duplicate paths (e.g. a folder literally named lyrics).
    return list(dict.fromkeys(candidates))


def read_sidecar(path, suffix="", fallback_dir=None, artist=None, title=None):
    """Rows from a matching song LRC, next to it, in lyrics/, or in the fallback dir.
    The editor's own row format is a superset of enhanced LRC, so word- and
    syllable-level times written by the editor survive the round trip."""
    for name in sidecar_candidates(path, suffix, fallback_dir, artist, title):
        try:
            text, encoding = read_text(name)
        except OSError:
            continue
        if encoding != "utf-8" and name not in _told:
            _told.add(name)
            print(f"Lyrics: {name} is not UTF-8; read it as {encoding}. "
                  f'If the text looks wrong, set "lrc_encoding" in the config.', file=sys.stderr)
        rows = from_lrc(text)
        if any(LINE_TAG.match(r) or WORD_TAG.search(r) for r in rows):
            return rows
    return None


def write_sidecar(path, rows, suffix="", fallback_dir=None):
    """Write `rows` to a song's .lrc. -> the file used, or None if nowhere was writable.
    Empty rows remove a sidecar the app would have written (an absent file means
    "no lyrics", same as an empty entry in pleione.json did)."""
    rows = [r for r in rows if r.strip()]
    for name in sidecar_candidates(path, suffix, fallback_dir):
        try:
            if not rows:
                if os.path.exists(name):
                    os.remove(name)
                continue                     # maybe it lives in the other candidate: keep looking
            parent = os.path.dirname(name)
            if parent and not os.path.isdir(parent):
                os.makedirs(parent, exist_ok=True)
            with open(name + ".tmp", "w", encoding="utf-8") as f:
                f.write("\n".join(rows) + "\n")
            os.replace(name + ".tmp", name)
            return name
        except OSError:
            continue
    return None


def sidecar(path, suffix="", fallback_dir=None):
    """Rows from song.lrc next to song.mp3 (or the fallback dir), or None."""
    return read_sidecar(path, suffix, fallback_dir)
