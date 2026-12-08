#!/usr/bin/env python3
"""Pleione ring visualizer.

The bar logic is a Python/Cairo port of osu.Game/Screens/Menu/LogoVisualisation.cs
from https://github.com/ppy/osu

Copyright (c) ppy Pty Ltd <contact@ppy.sh>. Original licence (MIT):

Copyright (c) 2025 ppy Pty Ltd <contact@ppy.sh>.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

Run:  python3 pleione_ring.py          react to whatever the PC is playing
      python3 pleione_ring.py --demo   fake beat, no audio needed
Quit with right-click (or Ctrl+C in the terminal). Drag with the left button.
"""
import math
import signal
import subprocess
import sys
import threading
import time

import cairo
import numpy as np

# Values from the original
INDEX_CHANGE = 5            # bars the spectrum rotates by on each update
BARS = 200                  # bars per rotation
ROUNDS = 5                  # overlapping copies around the circle
DECAY_PER_MS = 0.0024
UPDATE_MS = 50
ALPHA = 0.2
KIAI_OFF = 0.5              # bar height outside a drop (the original's calm setting)
KIAI_ON = 1.0               # bar height inside a marked drop (the original's kiai setting)

# Tuned for this widget: change these to taste
BAR_LENGTH = 140            # pixels at full amplitude (600 in the original's units)
TRIM = 3                    # pixels cut off every bar, so no bright rim builds up
GAIN = 1.0                  # raise if the ring looks too quiet
RADIUS = 56
WINDOW = 360
FRAME_MS = 16               # use 33 for about 30 FPS on a weak PC
COLOR = (0xC9 / 255, 0xB8 / 255, 1.0)
FAST_AA = True              # cheaper edge smoothing for the bars (about half the drawing time); False = softest edges


class RingVisualizer:
    def __init__(self):
        self.amps = np.zeros(BARS)
        self.offset = 0
        self.kiai = 0.0         # 0 = calm, 1 = kiai; the player eases it in and out

    def set_bar_count(self, count):
        """Resize the internal spectrum buffer when the settings change BARS."""
        count = max(1, int(count))
        if len(self.amps) != count:
            old = self.amps
            self.amps = np.zeros(count)
            keep = min(len(old), count)
            self.amps[:keep] = old[:keep]
        self.offset %= count

    def update(self, spectrum):
        """Call every UPDATE_MS with 256 amplitudes in the range 0..1."""
        self.set_bar_count(BARS)
        values = np.asarray(spectrum[:BARS])
        if len(values) < BARS:
            values = np.pad(values, (0, BARS - len(values)))
        level = KIAI_OFF + (KIAI_ON - KIAI_OFF) * min(1.0, max(0.0, self.kiai))
        target = np.roll(values, -self.offset) * level
        self.amps = np.maximum(self.amps, np.clip(target, 0, 1))
        self.offset = (self.offset + INDEX_CHANGE) % BARS

    def decay(self, elapsed_ms):
        self.amps -= elapsed_ms * DECAY_PER_MS * (self.amps + 0.03)
        np.maximum(self.amps, 0, out=self.amps)

    def draw(self, cr, cx, cy, radius):
        half = radius * math.sqrt(2 * (1 - math.cos(math.radians(360 / BARS)))) / 2
        live = np.nonzero(self.amps * BAR_LENGTH > TRIM)[0]
        cr.save()
        if FAST_AA:
            cr.set_antialias(cairo.ANTIALIAS_FAST)
        cr.set_operator(cairo.OPERATOR_ADD)
        cr.set_source_rgba(*COLOR, ALPHA)
        for j in range(ROUNDS):
            for i in live:
                a = math.radians(i / BARS * 360 + j * 360 / ROUNDS)
                c, s = math.cos(a), math.sin(a)
                x, y = cx + c * radius, cy + s * radius
                bx, by = -s * half, c * half
                length = BAR_LENGTH * self.amps[i] - TRIM
                lx, ly = c * length, s * length
                cr.move_to(x - bx, y - by)
                cr.line_to(x - bx + lx, y - by + ly)
                cr.line_to(x + bx + lx, y + by + ly)
                cr.line_to(x + bx, y + by)
                cr.close_path()
            cr.fill()   # one fill per round, so the rounds add up
        cr.restore()


def draw_star(cr, cx, cy, radius):
    cr.arc(cx, cy, radius, 0, 2 * math.pi)
    cr.set_source_rgb(0x1A / 255, 0x22 / 255, 0x38 / 255)
    cr.fill_preserve()
    cr.set_source_rgb(0x7A / 255, 0x68 / 255, 0xB0 / 255)
    cr.set_line_width(1.5)
    cr.stroke()
    long, short = radius * 0.6, radius * 0.1
    points = [(0, -long), (short, -short), (long, 0), (short, short),
              (0, long), (-short, short), (-long, 0), (-short, -short)]
    for x, y in points:
        cr.line_to(cx + x, cy + y)
    cr.close_path()
    cr.set_source_rgb(*COLOR)
    cr.fill()
    cr.arc(cx, cy, radius * 0.11, 0, 2 * math.pi)
    cr.set_source_rgb(1, 1, 1)
    cr.fill()


def spectrum_of(samples):
    """512 samples -> 256 amplitudes, where a full-scale sine is about 1."""
    window = np.hanning(len(samples))
    mags = np.abs(np.fft.rfft(samples * window)) * 2 / window.sum()
    return np.clip(mags[:256] * GAIN, 0, 1)


def demo_spectrum(t):
    beat = math.exp(-(t % 0.5) * 9)
    x = np.arange(256)
    out = 0.75 * beat * np.exp(-x / 14)
    for k, centre in enumerate((30, 70, 125, 170)):
        out += 0.22 * abs(math.sin(t * (2.1 + k))) * np.exp(-((x - centre) / 7) ** 2)
    return out + 0.03 * np.random.random(256)


class SystemAudio:
    """Listens to the default output through parec (package pulseaudio-utils).

    * `latest`  is the newest 11 ms spectrum.
    * `take()`  returns the loudest value per bar since the last call, so a
                short kick between two ring updates is not missed.
    * If parec dies, or the default output device changes (headphones plugged
      in, Bluetooth connected), capture restarts by itself.
    """

    CHUNK = 512

    def __init__(self):
        self.latest = np.zeros(256)
        self.peak = np.zeros(256)
        self.lock = threading.Lock()
        self.closing = False
        self.restarting = False
        self.proc = self._spawn()               # FileNotFoundError here means no parec
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._watch_default_output, daemon=True).start()

    @staticmethod
    def _spawn():
        return subprocess.Popen(
            ["parec", "-d", "@DEFAULT_MONITOR@", "--format=float32le",
             "--channels=1", "--rate=44100", "--latency-msec=30"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def take(self):
        with self.lock:
            out, self.peak = self.peak, np.zeros(256)
        return out

    def close(self):
        self.closing = True
        try:
            self.proc.terminate()
        except OSError:
            pass

    def _read(self):
        size = self.CHUNK * 4
        warned = False
        while not self.closing:
            data = self.proc.stdout.read(size)
            if len(data) == size:
                spectrum = spectrum_of(np.frombuffer(data, dtype="<f4"))
                with self.lock:
                    self.peak = np.maximum(self.peak, spectrum)
                self.latest = spectrum
                continue
            self.latest = np.zeros(256)
            if self.closing:
                return
            if not self.restarting and not warned:
                print("Audio capture stopped; retrying. Try --demo to test the ring.", file=sys.stderr)
                warned = True
            self.restarting = False
            time.sleep(1.5)
            try:
                self.proc = self._spawn()
            except OSError:
                return

    def _watch_default_output(self):
        """parec binds to the output that is default when it starts, so follow changes."""
        def current():
            try:
                out = subprocess.run(["pactl", "get-default-sink"], capture_output=True,
                                     text=True, timeout=2)
                return out.stdout.strip() if out.returncode == 0 else None
            except (OSError, subprocess.SubprocessError):
                return None
        known = current()
        if known is None:
            return                               # no pactl: nothing to follow
        while not self.closing:
            time.sleep(3)
            now = current()
            if now and now != known:
                known = now
                self.restarting = True
                try:
                    self.proc.terminate()        # the reader thread starts a new one
                except OSError:
                    pass


def main():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk

    demo = "--demo" in sys.argv
    audio = None
    if not demo:
        try:
            audio = SystemAudio()
        except FileNotFoundError:
            sys.exit("parec not found. Install it: sudo apt install pulseaudio-utils")

    ring = RingVisualizer()
    win = Gtk.Window(title="Pleione ring")
    win.set_default_size(WINDOW, WINDOW)
    win.set_decorated(False)
    win.set_keep_below(True)
    win.set_skip_taskbar_hint(True)
    win.stick()
    win.set_app_paintable(True)
    visual = win.get_screen().get_rgba_visual()
    if visual:
        win.set_visual(visual)
    area = Gdk.Display.get_default().get_primary_monitor() or Gdk.Display.get_default().get_monitor(0)
    work = area.get_workarea()
    win.move(work.x + work.width - WINDOW, work.y + work.height - WINDOW)

    def on_draw(_, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        ring.draw(cr, WINDOW / 2, WINDOW / 2, RADIUS)
        draw_star(cr, WINDOW / 2, WINDOW / 2, RADIUS)
        return True

    def on_click(_, event):
        if event.button == 3:
            Gtk.main_quit()
        elif event.button == 1:
            win.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)

    start = last = GLib.get_monotonic_time()
    next_update = 0

    def tick():
        nonlocal last, next_update
        now = GLib.get_monotonic_time()
        ring.decay((now - last) / 1000)
        last = now
        if now >= next_update:
            ring.update(demo_spectrum((now - start) / 1e6) if demo else audio.take())
            next_update = now + UPDATE_MS * 1000
        win.queue_draw()
        return True

    win.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
    win.connect("draw", on_draw)
    win.connect("button-press-event", on_click)
    win.connect("destroy", Gtk.main_quit)
    GLib.timeout_add(FRAME_MS, tick)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, Gtk.main_quit)
    win.show_all()
    try:
        Gtk.main()
    finally:
        if audio:
            audio.close()


if __name__ == "__main__":
    main()
