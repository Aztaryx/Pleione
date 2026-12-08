"""Play order: one list with a cursor, browser back/forward style.

Shuffle is "play everything once, in random order" and never forgets where it
came from: Previous walks the cursor back through what actually played, and
Next after Previous returns to the same song instead of drawing a new random
one. Songs picked explicitly (Find, the editor) truncate the unused remainder
and continue from there, like clicking a link mid-history.
"""
import random


class PlayOrder:
    def __init__(self):
        self.order = []            # track indices, oldest first; the current song is order[cursor]
        self.cursor = -1

    def __len__(self):
        return len(self.order)

    def reset(self, count, current=0):
        """A new library: play it in list order, starting on `current`."""
        self.order = list(range(count))
        self.cursor = current if 0 <= current < count else -1

    def current(self):
        return self.order[self.cursor] if 0 <= self.cursor < len(self.order) else None

    def played(self):
        """The played prefix (what Previous can walk back through)."""
        return self.order[:self.cursor + 1] if self.cursor >= 0 else []

    def _extend(self, count, shuffle):
        """Append the songs not in the list yet; start a fresh cycle when all have played."""
        rest = [i for i in range(count) if i not in self.order]
        if not rest and count:
            current = self.current()
            rest = [i for i in range(count) if i != current]
            if not rest and count == 1:
                rest = [current]
            if shuffle and len(rest) > 1:
                random.shuffle(rest)
            self.order = []          # a full cycle has played: the new one replaces it
            self.cursor = -1
        elif shuffle and len(rest) > 1:
            random.shuffle(rest)
        self.order.extend(rest)

    def next(self, count, shuffle, repeat, automatic):
        """-> the following song's index, moving the cursor; None to stop here."""
        if not count:
            return None
        if repeat == "one":
            return self.current()
        if self.cursor + 1 >= len(self.order):
            if repeat == "off" and automatic and len(self.order) >= count:
                return None         # everything has played once: stop
            before = len(self.order)
            self._extend(count, shuffle)
            if len(self.order) == before:
                return None
        self.cursor += 1
        return self.order[self.cursor]

    def peek_next(self, count, shuffle, repeat, automatic):
        """Like next(), but without moving the cursor (gapless hand-over).
        Any extension it needs is made for real, so a later commit_next() sticks."""
        if not count:
            return None
        if repeat == "one":
            return self.current()
        if self.cursor + 1 < len(self.order):
            return self.order[self.cursor + 1]
        if repeat == "off" and automatic and len(self.order) >= count:
            return None
        self._extend(count, shuffle)
        return self.order[self.cursor + 1] if self.cursor + 1 < len(self.order) else None

    def commit_next(self, index, count=0, shuffle=False):
        """gapless_advance: the peeked song has started; land the cursor on it."""
        if self.cursor + 1 < len(self.order) and self.order[self.cursor + 1] == index:
            self.cursor += 1
        else:
            self.pick(index, count, shuffle)

    def previous_index(self, count):
        """-> the song before the current one (cursor unchanged; see back())."""
        if self.cursor > 0:
            return self.order[self.cursor - 1]
        return None

    def back(self):
        """-> the song before the current one, moving the cursor; None at the start."""
        if self.cursor > 0:
            self.cursor -= 1
            return self.order[self.cursor]
        return None

    def pick(self, index, count=None, shuffle=False):
        """An explicit choice (Find, editor, resume): drop the unused remainder and
        continue from the pick — in list order after it, so Next behaves as if you
        had jumped there in the first place."""
        index = int(index)
        if self.current() == index:
            return
        if self.cursor + 1 < len(self.order) and self.order[self.cursor + 1] == index:
            self.cursor += 1                      # the very song that was up next
            return
        played = set(self.order[:self.cursor + 1])
        if count:
            if index not in played and 0 <= index < count:
                forward = [i for i in range(index + 1, count) if i not in played]
                backward = [i for i in range(0, index) if i not in played]
                rest = forward + backward
            else:
                rest = [i for i in range(count) if i not in played and i != index]
            if shuffle and len(rest) > 1:
                random.shuffle(rest)
            self.order = self.order[:self.cursor + 1] + [index] + rest
        else:
            self.order = self.order[:self.cursor + 1] + [index]
        self.cursor += 1

    def resequence(self, old_tracks, new_tracks):
        """After a re-sort: carry the order over to the new positions, same songs."""
        if not old_tracks:
            self.reset(len(new_tracks))
            return
        position = {path: i for i, path in enumerate(new_tracks)}
        current = None
        if 0 <= self.cursor < len(self.order):
            old = self.order[self.cursor]
            if 0 <= old < len(old_tracks):
                current = position.get(old_tracks[old])
        mapped = []
        for i in self.order:
            if 0 <= i < len(old_tracks):
                target = position.get(old_tracks[i])
                if target is not None:
                    mapped.append(target)
        seen = set(mapped)
        rest = [i for i in range(len(new_tracks)) if i not in seen]
        self.order = mapped + rest
        self.cursor = self.order.index(current) if current in seen else min(len(mapped) - 1, 0)
