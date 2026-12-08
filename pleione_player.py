#!/usr/bin/env python3
"""Pleione player: a round desktop music player for Xfce.

Keep pleione_ring.py, pleione_lyrics.py and pleione_editor.py in the same folder.

Circle       click to open; click again to play/pause
             middle-click play/pause, scroll for volume, drag to move
Open bar     previous, forward 10 s, next, settings, close
             click or drag the thin line along the bottom lip to seek
Shift+scroll seek 5 s per notch
Right-click  menu (settings, find song, ...)
Media keys   work through MPRIS (playerctl, Xfce panel plugins)
New song     a small bar pops out with its title and artist
Lyrics       shown above the open bar; add them with ... > Edit songs and lyrics

Song names come from the file's tags, or an "Artist - Title" file name.
To override them, put pleione.json in your music folder:

{
  "track01.mp3": {"title": "Song name", "artist": "Artist name"},
  "Albums/track02.flac": "Artist name"
}
"""
import json
import math
import os
import random
import re
import shutil
import signal
import sys
from collections import defaultdict

import cairo
import gi
import numpy as np

for name, version in (("Gtk", "3.0"), ("Gdk", "3.0"), ("Gst", "1.0"),
                      ("Pango", "1.0"), ("PangoCairo", "1.0"), ("GdkPixbuf", "2.0")):
    gi.require_version(name, version)
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gst, Gtk, Pango, PangoCairo

import pleione_beats as pb
import pleione_editor
import pleione_gst
import pleione_lyrics as ly
import pleione_order
import pleione_picker
import pleione_ring as pr
import pleione_settings
import pleione_tags

try:
    import pleione_mpris
except Exception as _error:                      # media-key support is optional
    pleione_mpris = None
    print(f"MPRIS is off: {_error}", file=sys.stderr)

Gst.init(None)
try:
    pleione_gst.prefer_libav_aiff()      # avoid the known repeated-AIFF stall when gst-libav is present
except Exception as error:               # tolerate minimal GStreamer stubs and partial installations
    pleione_gst.log(f"AIFF demuxer preference was not changed: {error}", level="WARNING", echo=False)

PAD = 170                        # empty margin right of, above and below the design, so tall kiai bars are never cut off
W, H = 890 + PAD, 300 + 2 * PAD
CX, CY = 740, 150 + PAD
R = pr.RADIUS
REACH = 676                      # how far the bar slides out
PEEK_REACH = 380                 # the smaller new-song bar
PEEK_TIME = 4.0                  # seconds it stays out
META = "pleione.json"
PULSE_FROM = 0.15                # bass level where the circle starts to pulse
PULSE_FULL = 0.65                # bass level that gives the biggest pulse
PULSE_SIZE = 0.18                # biggest pulse: 0.18 = the circle shrinks by 18% (negative pulses outward)
BEAT_STRENGTH = 0.3              # the steady BPM pulse, compared with the biggest one
BASS_STRENGTH = 1.0              # bass pulse multiplier
BEAT_ATTACK = 0.035              # seconds for the BPM pulse to reach full strength
BEAT_DECAY = 0.13                # seconds for the BPM pulse to fade
BASS_ATTACK = 0.035              # seconds for the bass pulse to catch up
BASS_DECAY = 0.13                # seconds for the bass pulse to fade
LYRIC_SIZE = 21                  # lyric text size in pixels
LYRIC_WIDTH = 540                # lyric box width in pixels
PREVIEW_TIME = 2.5               # seconds before a line appears that its faint preview shows (0 = off)
LYRIC_SWEEP = 1                  # 1: colour sweeps across the word being sung
LYRIC_SYLLABLES = 0              # 1: light lyrics one syllable at a time, 0: word by word
BAR_BOB = 4.0                    # pixels the open bar shrinks at full pulse
GLOW_SIZE = 30                   # px the circle's glow reaches on each beat of a drop (0 = off)
GLOW_ALPHA = 1.0                 # glow brightness at the circle's edge
GLOW_ATTACK = 0.012              # seconds for the glow to snap on at the beat
GLOW_DECAY = 0.11                # seconds for it to fade (keep under one beat)
GLOW_LAYERS = 8                  # stacked strokes that fake the blur; 4 is cheaper, 12 smoother
GLOW_BAR_SCALE = 0.55            # the open bar's glow reach, as a share of the circle's
SWEEP_ALPHA = 0.7                # diagonal shine across the open bar (0 = off)
SWEEP_WIDTH = 46                 # width of the main shine stripe in pixels
SWEEP_ANGLE = 28                 # lean of the shine in degrees (0 = straight up and down)
SWEEP_BEATS = 2.0                # beats between shines: 2 = half time, 1 = every beat
SWEEP_TIME = 0.28                # seconds one shine takes to cross the bar
SWEEP_SNAP = 2.0                 # 1 = steady speed; higher = it whips across, then eases out
STAR_COUNT = 9                   # stars thrown out of the circle at each half-time beat of a drop (0 = off)
STAR_SPEED = 380                 # how fast the quickest star leaves, in pixels per second
STAR_LIFE = 0.85                 # seconds a star lasts
STAR_SIZE = 11                   # biggest star, in pixels from centre to tip
PREVIEW_BELOW = 1                # 1: the coming lyric sits under the current line, 0: above it
DROP_ATTACK = 0.08               # seconds to ease into a drop (glow, sweep, tall bars)
DROP_RELEASE = 0.35              # seconds to ease out of it
PROGRESS_ARC = 3.0               # song progress ring inside the circle, in pixels (0 = off)
IDLE_CLOSE = 4.0                 # seconds without the mouse before closing
PALETTE_SCROLL_SPEED = 0.035     # passive lava-colour drift, cycles per second
PALETTE_HIT_LEVEL = 0.23         # amplitude threshold for tall spectrum bars
PALETTE_HIT_COUNT = 6            # how many tall bars must cross the threshold
PALETTE_PUSH = 0.35              # extra scroll velocity from a qualifying bar hit
PALETTE_BLOB_ALPHA = 0.62        # opacity of the soft, moving colour blobs
TYPES = (".mp3", ".flac", ".ogg", ".oga", ".opus", ".wav", ".m4a", ".aac",
         ".wma", ".aiff", ".aif", ".wv", ".ape", ".mka", ".m4b")
CONFIG = os.path.join(GLib.get_user_config_dir(), "pleione-player", "config.json")
TAG_CACHE = os.path.join(ly.data_dir(), "tags.json")   # tag index: names before anything plays
BUTTONS = {"prev": CX - 412, "forward": CX - 331, "next": CX - 252,
           "menu": CX - 169, "close": CX - 88}
DELAYS = {"menu": .06, "next": .10, "forward": .14, "prev": .18,
          "close": .22, "text": .24}


def clamp(v):
    return max(0.0, min(1.0, v))


def ease_out(v):
    return 1 - (1 - clamp(v)) ** 3


def ease_back(v):                # slight overshoot, then settle
    v = clamp(v) - 1
    return 1 + v * v * (2.0 * v + 1.0)


def rgb(cr, hexcode, alpha=1.0):
    cr.set_source_rgba(*(int(hexcode[i:i + 2], 16) / 255 for i in (0, 2, 4)), alpha)


def hex_colour(colour):
    return "".join(f"{max(0, min(255, round(c * 255))):02X}" for c in colour)


def mix_colour(a, b, amount):
    amount = clamp(amount)
    return tuple(x * (1 - amount) + y * amount for x, y in zip(a, b))


def _greyer_hex(hexcode, strength=0.65, dim=0.30):
    r, g, b = (int(hexcode[i:i + 2], 16) / 255 for i in (0, 2, 4))
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    target = luma * (1.0 - dim)
    return hex_colour((
        r * (1.0 - strength) + target * strength,
        g * (1.0 - strength) + target * strength,
        b * (1.0 - strength) + target * strength,
    ))


def _mix_hex(hex_a, hex_b, amount):
    a = tuple(int(hex_a[i:i + 2], 16) / 255 for i in (0, 2, 4))
    b = tuple(int(hex_b[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return hex_colour(mix_colour(a, b, amount))


def _luminous_wax_colour(colour):
    """Keep very dark cover colours luminous enough to glow like lit wax."""
    r, g, b = colour
    peak = max(r, g, b)
    if peak < 1e-4:
        return (0.42, 0.44, 0.56)
    if peak < 0.45:
        scale = min(3.2, (0.45 / peak) ** 0.72)
        r, g, b = min(1.0, r * scale), min(1.0, g * scale), min(1.0, b * scale)
    return (r, g, b)


class LavaBlob:
    """An individual drifting wax blob inside a lava-lamp chamber."""

    def __init__(self, x, y, vx, vy, radius, colour, seed, drift_dir):
        self.x = float(x)
        self.y = float(y)
        self.vx = float(vx)
        self.vy = float(vy)
        self.radius = float(radius)
        self.curr_rgb = tuple(float(c) for c in colour)
        self.start_rgb = self.curr_rgb
        self.target_rgb = self.curr_rgb
        self.colour_blend = 1.0

        # Individual thermal buoyancy cycle (0 = cool/sinking, 1 = warm/rising).
        self.heat = 0.5 + 0.4 * math.sin(seed * 2.13)
        self.thermal_rate = 0.24 + 0.16 * ((math.sin(seed * 3.71) + 1.0) * 0.5)
        self.buoyancy = 0.55 + 0.45 * ((math.cos(seed * 1.93) + 1.0) * 0.5)

        # Individual harmonic wander phases wrapped strictly modulo 2*pi.
        self.phase_a = (seed * 1.7) % (2.0 * math.pi)
        self.phase_b = (seed * 2.9) % (2.0 * math.pi)
        self.freq_a = 0.55 + 0.42 * ((math.sin(seed * 5.1) + 1.0) * 0.5)
        self.freq_b = 0.38 + 0.34 * ((math.cos(seed * 4.3) + 1.0) * 0.5)

        # Horizontal convection sense and circular swirl direction.
        self.drift_target = 1.0 if drift_dir >= 0.0 else -1.0
        self.drift_dir = self.drift_target
        self.drift_speed = 0.42 + 0.38 * ((math.sin(seed * 6.3) + 1.0) * 0.5)
        sign = 1.0 if int(round(seed * 10)) % 2 == 0 else -1.0
        self.swirl = sign * (0.28 + 0.22 * ((math.cos(seed * 2.7) + 1.0) * 0.5))

        self.pulse = 0.0
        self.dir_x = self.drift_dir
        self.dir_y = 0.0


class LavaLamp:
    """Perpetual, no-cut metaball lava-lamp simulation and Cairo rasterizer."""

    def __init__(self, circular=False, count=None):
        self.circular = bool(circular)
        self.aspect = 1.0 if self.circular else (REACH + 108.0) / 108.0
        self.count = count or (6 if self.circular else 12)
        self.blobs = []
        self._grid_size = None
        self._gx = None
        self._gy = None
        self._argb = None
        self._argb_bytes = None
        self._surface = None
        self._populate()

    def _populate(self):
        if self.circular:
            radii = (0.42, 0.36, 0.32, 0.28, 0.24, 0.21)
        else:
            radii = (0.64, 0.58, 0.54, 0.50, 0.46, 0.43,
                     0.40, 0.37, 0.34, 0.31, 0.28, 0.25)
        spine = max(0.0, self.aspect - 1.0)
        default_colour = (0.55, 0.48, 0.76)
        self.blobs = []
        for i in range(self.count):
            r = radii[i % len(radii)]
            seed = (i + 1) * 1.61803398875
            if self.circular:
                angle = i * (2.0 * math.pi / self.count) + 0.35
                dist = 0.28 + 0.24 * ((i % 3) / 2.0)
                x = dist * math.cos(angle)
                y = dist * math.sin(angle)
                vx = -0.18 * math.sin(angle)
                vy = 0.18 * math.cos(angle)
                drift_dir = 1.0 if i % 2 == 0 else -1.0
            else:
                frac = (i + 0.5) / self.count
                x = (-spine + 0.3) + frac * max(0.2, 2.0 * (spine - 0.3))
                y = 0.44 * math.sin(seed * 2.3)
                drift_dir = 1.0 if i % 2 == 0 else -1.0
                vx = drift_dir * (0.30 + 0.12 * (i % 3))
                vy = 0.16 * math.cos(seed * 1.7)
            self.blobs.append(
                LavaBlob(x, y, vx, vy, r, default_colour, seed, drift_dir)
            )
        # Warm up so blobs start naturally dispersed and mid-convection.
        for _ in range(48):
            self.step(0.05, 1.0)

    def set_palette(self, colours, snap=False):
        if not colours:
            return
        wax = [_luminous_wax_colour(c) for c in colours]
        for i, blob in enumerate(self.blobs):
            target = wax[i % len(wax)]
            if snap:
                blob.start_rgb = target
                blob.curr_rgb = target
                blob.target_rgb = target
                blob.colour_blend = 1.0
            else:
                blob.start_rgb = blob.curr_rgb
                blob.target_rgb = target
                blob.colour_blend = 0.0

    def impulse(self, strength):
        strength = max(0.0, min(2.0, float(strength)))
        if strength <= 0.0:
            return
        for i, b in enumerate(self.blobs):
            b.pulse = min(1.0, b.pulse + 0.35 * strength)
            kick = 0.28 * strength * (0.7 + 0.6 * ((i % 3) / 2.0))
            b.vy += (-1.0 if b.heat >= 0.5 else 1.0) * kick * 0.75
            b.vx += b.drift_dir * kick * (0.35 if self.circular else 0.55)

    def step(self, dt, speed_scale):
        dt = min(0.1, max(0.0, float(dt)))
        for b in self.blobs:
            if b.colour_blend < 1.0:
                b.colour_blend = min(1.0, b.colour_blend + dt / 0.45)
                b.curr_rgb = mix_colour(b.start_rgb, b.target_rgb, ease_out(b.colour_blend))
            if b.pulse > 0.0:
                b.pulse *= math.exp(-dt / 0.28)
                if b.pulse < 1e-4:
                    b.pulse = 0.0

        sim_dt = dt * max(0.0, float(speed_scale))
        if sim_dt <= 1e-6:
            return

        steps = max(1, min(16, int(math.ceil(sim_dt / 0.025))))
        h = sim_dt / steps
        two_pi = 2.0 * math.pi
        spine = max(0.0, self.aspect - 1.0)
        n = len(self.blobs)

        for _ in range(steps):
            forces_x = [0.0] * n
            forces_y = [0.0] * n
            for i, b in enumerate(self.blobs):
                b.phase_a = (b.phase_a + h * b.freq_a) % two_pi
                b.phase_b = (b.phase_b + h * b.freq_b) % two_pi

                if b.y > 0.22:
                    b.heat = min(1.0, b.heat + h * b.thermal_rate * (0.7 + 0.8 * (b.y - 0.22)))
                elif b.y < -0.22:
                    b.heat = max(0.0, b.heat - h * b.thermal_rate * (0.7 + 0.8 * (-b.y - 0.22)))
                else:
                    b.heat = clamp(b.heat + h * 0.05 * math.sin(b.phase_b))

                ax = 0.34 * math.sin(b.phase_a) + 0.16 * math.cos(b.phase_b)
                ay = -(b.heat - 0.5) * 1.45 * b.buoyancy + 0.22 * math.cos(2.0 * b.phase_a + b.phase_b)

                if spine <= 0.0:
                    r_center = math.hypot(b.x, b.y)
                    if r_center > 0.02:
                        tx, ty = -b.y / r_center, b.x / r_center
                        ax += tx * b.swirl * 0.42
                        ay += ty * b.swirl * 0.42
                else:
                    if b.x > spine - 0.25:
                        b.drift_target = -1.0
                    elif b.x < -(spine - 0.25):
                        b.drift_target = 1.0
                    b.drift_dir += (b.drift_target - b.drift_dir) * min(1.0, h * 2.2)
                    ax += b.drift_dir * b.drift_speed * 0.85

                forces_x[i] = ax
                forces_y[i] = ay

            for i in range(n):
                bi = self.blobs[i]
                bi.vx += forces_x[i] * h
                bi.vy += forces_y[i] * h
                for j in range(i + 1, n):
                    bj = self.blobs[j]
                    dx = bj.x - bi.x
                    dy = bj.y - bi.y
                    dist2 = dx * dx + dy * dy
                    min_core = (bi.radius + bj.radius) * 0.62
                    if dist2 < min_core * min_core:
                        dist = math.sqrt(dist2)
                        if dist > 1e-4:
                            nx, ny = dx / dist, dy / dist
                        else:
                            ang = i * 1.7 + j * 2.3
                            nx, ny = math.cos(ang), math.sin(ang)
                        overlap = (min_core - dist) / max(0.05, min_core)
                        push = overlap * overlap * 1.9
                        swirl = 0.45 * overlap * (1.0 if (i + j) % 2 == 0 else -1.0)
                        fx = (-nx * push - ny * swirl) * h
                        fy = (-ny * push + nx * swirl) * h
                        bi.vx += fx
                        bi.vy += fy
                        bj.vx -= fx
                        bj.vy -= fy

            drag = math.exp(-h * 1.85)
            dir_blend = min(1.0, h * 4.0)
            for b in self.blobs:
                b.vx *= drag
                b.vy *= drag
                b.x += b.vx * h
                b.y += b.vy * h

                sx = max(-spine, min(spine, b.x))
                wx = b.x - sx
                wy = b.y
                wdist = math.hypot(wx, wy)
                eff_r = b.radius * (1.0 + 0.18 * b.pulse)
                wall_limit = max(0.18, 1.0 - eff_r * 0.55)
                if wdist > wall_limit and wdist > 1e-5:
                    nx, ny = wx / wdist, wy / wdist
                    pen = wdist - wall_limit
                    b.vx -= nx * pen * 6.5 * h
                    b.vy -= ny * pen * 6.5 * h
                    v_out = b.vx * nx + b.vy * ny
                    if v_out > 0.0:
                        b.vx -= nx * v_out * min(1.0, 4.0 * h)
                        b.vy -= ny * v_out * min(1.0, 4.0 * h)
                    hard_limit = max(0.20, 1.0 - eff_r * 0.15)
                    if wdist > hard_limit:
                        b.x = sx + nx * hard_limit
                        b.y = ny * hard_limit

                spd = math.hypot(b.vx, b.vy)
                if spd > 2.2:
                    scale = 2.2 / spd
                    b.vx *= scale
                    b.vy *= scale
                    spd = 2.2

                if spd > 0.05:
                    tx, ty = b.vx / spd, b.vy / spd
                else:
                    tx, ty = 0.0, 1.0
                dx_dir = b.dir_x + (tx - b.dir_x) * dir_blend
                dy_dir = b.dir_y + (ty - b.dir_y) * dir_blend
                dnorm = math.hypot(dx_dir, dy_dir)
                if dnorm > 1e-4:
                    b.dir_x, b.dir_y = dx_dir / dnorm, dy_dir / dnorm

    def _ensure_surface(self, width, height):
        if self.circular:
            gh = max(32, min(72, round(height * 0.55)))
            gw = gh
        else:
            gw, gh = 240, 36
        if self._grid_size == (gw, gh):
            return gw, gh
        self._grid_size = (gw, gh)
        xs = (np.arange(gw, dtype=np.float32) + np.float32(0.5)) * np.float32(2.0 * self.aspect / gw) - np.float32(self.aspect)
        ys = (np.arange(gh, dtype=np.float32) + np.float32(0.5)) * np.float32(2.0 / gh) - np.float32(1.0)
        self._gx, self._gy = np.meshgrid(xs, ys)
        self._argb = np.empty((gh, gw), dtype=np.uint32)
        self._argb_bytes = self._argb.view(np.uint8).ravel()
        self._surface = cairo.ImageSurface.create_for_data(
            self._argb_bytes, cairo.FORMAT_ARGB32, gw, gh, gw * 4
        )
        return gw, gh

    def render(self, cr, left, top, width, height, global_alpha):
        n = len(self.blobs)
        if n == 0 or global_alpha <= 0.001 or width <= 1 or height <= 1:
            return
        gw, gh = self._ensure_surface(width, height)

        bx = np.empty((n, 1, 1), dtype=np.float32)
        by = np.empty((n, 1, 1), dtype=np.float32)
        ux = np.empty((n, 1, 1), dtype=np.float32)
        uy = np.empty((n, 1, 1), dtype=np.float32)
        inv_rp = np.empty((n, 1, 1), dtype=np.float32)
        inv_rq = np.empty((n, 1, 1), dtype=np.float32)
        cr_v = np.empty((n, 1, 1), dtype=np.float32)
        cg_v = np.empty((n, 1, 1), dtype=np.float32)
        cb_v = np.empty((n, 1, 1), dtype=np.float32)

        for i, b in enumerate(self.blobs):
            spd = math.hypot(b.vx, b.vy)
            stretch = 1.0 + min(0.28, 0.28 * spd) + 0.06 * math.sin(2.0 * b.phase_a + b.phase_b)
            eff_r = b.radius * (1.0 + 0.16 * b.pulse + 0.04 * math.sin(b.phase_b))
            reach = max(0.08, eff_r * 2.0)
            bx[i, 0, 0] = b.x
            by[i, 0, 0] = b.y
            ux[i, 0, 0] = b.dir_x
            uy[i, 0, 0] = b.dir_y
            inv_rp[i, 0, 0] = 1.0 / (reach * stretch)
            inv_rq[i, 0, 0] = stretch / reach
            cr_v[i, 0, 0] = b.curr_rgb[0]
            cg_v[i, 0, 0] = b.curr_rgb[1]
            cb_v[i, 0, 0] = b.curr_rgb[2]

        dx = self._gx[None, :, :] - bx
        dy = self._gy[None, :, :] - by
        par = dx * ux + dy * uy
        perp = -dx * uy + dy * ux
        u_par = par * inv_rp
        u_perp = perp * inv_rq
        q = u_par * u_par + u_perp * u_perp
        f = np.maximum(np.float32(0.0), np.float32(1.0) - q)
        f = f * f * f

        field = f.sum(axis=0)
        w = f * f
        w_sum = np.maximum(w.sum(axis=0), np.float32(1e-6))
        out_r = (w * cr_v).sum(axis=0) / w_sum
        out_g = (w * cg_v).sum(axis=0) / w_sum
        out_b = (w * cb_v).sum(axis=0) / w_sum

        t_edge = np.clip((field - np.float32(0.29)) * np.float32(1.0 / 0.13), np.float32(0.0), np.float32(1.0))
        body_alpha = t_edge * t_edge * (np.float32(3.0) - np.float32(2.0) * t_edge)

        t_glow = np.clip((field - np.float32(0.06)) * np.float32(1.0 / 0.32), np.float32(0.0), np.float32(1.0))
        glow_alpha = t_glow * t_glow * np.float32(0.16)

        alpha = np.maximum(body_alpha, glow_alpha) * np.float32(clamp(global_alpha))

        core = np.clip((field - np.float32(0.38)) * np.float32(1.0 / 0.85), np.float32(0.0), np.float32(1.0))
        core = core * core * (np.float32(3.0) - np.float32(2.0) * core)

        grad_x = np.zeros_like(field)
        grad_y = np.zeros_like(field)
        grad_x[:, 1:-1] = (field[:, 2:] - field[:, :-2]) * np.float32(gw / (4.0 * self.aspect))
        grad_y[1:-1, :] = (field[2:, :] - field[:-2, :]) * np.float32(gh / 4.0)

        rim_band = body_alpha * (np.float32(1.0) - np.float32(0.72) * core)
        light = grad_y * np.float32(0.85) + grad_x * np.float32(0.45)
        sheen = np.clip(light * np.float32(0.38), np.float32(0.0), np.float32(1.0)) * rim_band
        shade = np.clip(-light * np.float32(0.28), np.float32(0.0), np.float32(0.25)) * rim_band

        glow_lift = np.float32(0.08) * core + np.float32(0.11) * sheen
        shade_mul = np.float32(1.0) - np.float32(0.18) * shade
        out_r = np.clip(out_r * shade_mul + glow_lift * (np.float32(1.0) - out_r * shade_mul), np.float32(0.0), np.float32(1.0))
        out_g = np.clip(out_g * shade_mul + glow_lift * (np.float32(1.0) - out_g * shade_mul), np.float32(0.0), np.float32(1.0))
        out_b = np.clip(out_b * shade_mul + glow_lift * (np.float32(1.0) - out_b * shade_mul), np.float32(0.0), np.float32(1.0))

        self._surface.flush()
        a_f = np.clip(alpha, np.float32(0.0), np.float32(1.0))
        a_u8 = (a_f * np.float32(255.0) + np.float32(0.5)).astype(np.uint32)
        r_u8 = np.minimum(a_u8, (out_r * a_f * np.float32(255.0) + np.float32(0.5)).astype(np.uint32))
        g_u8 = np.minimum(a_u8, (out_g * a_f * np.float32(255.0) + np.float32(0.5)).astype(np.uint32))
        b_u8 = np.minimum(a_u8, (out_b * a_f * np.float32(255.0) + np.float32(0.5)).astype(np.uint32))
        self._argb[:, :] = (a_u8 << 24) | (r_u8 << 16) | (g_u8 << 8) | b_u8
        self._surface.mark_dirty()

        cr.save()
        cr.translate(left, top)
        cr.scale(width / gw, height / gh)
        cr.set_source_surface(self._surface, 0, 0)
        pat = cr.get_source()
        pat.set_filter(cairo.FILTER_BILINEAR)
        pat.set_extend(cairo.EXTEND_PAD)
        cr.paint()
        cr.restore()


def palette_from_pixels(pixbuf):
    """Choose a dominant colour and distinct supporting colours from a pixbuf."""
    width, height = pixbuf.get_width(), pixbuf.get_height()
    channels, stride = pixbuf.get_n_channels(), pixbuf.get_rowstride()
    raw = pixbuf.get_pixels()
    buckets = defaultdict(lambda: [0, 0, 0, 0])
    # Quantize to 5 bits/channel: enough detail for a palette, without allowing
    # tiny JPEG variations to turn into hundreds of nearly identical colours.
    for y in range(height):
        row = y * stride
        for x in range(width):
            offset = row + x * channels
            r, g, b = raw[offset], raw[offset + 1], raw[offset + 2]
            if channels >= 4 and raw[offset + 3] < 160:
                continue
            # Ignore almost-black and almost-white pixels when possible; they
            # are useful as backgrounds but poor moving blobs.
            brightness = max(r, g, b)
            if brightness < 18 or min(r, g, b) > 246:
                continue
            key = (r >> 3, g >> 3, b >> 3)
            bucket = buckets[key]
            bucket[0] += 1
            bucket[1] += r
            bucket[2] += g
            bucket[3] += b

    if not buckets:
        # Monochrome or very dark covers still get a usable palette.
        for y in range(height):
            row = y * stride
            for x in range(width):
                offset = row + x * channels
                if channels >= 4 and raw[offset + 3] < 160:
                    continue
                r, g, b = raw[offset], raw[offset + 1], raw[offset + 2]
                key = (r >> 3, g >> 3, b >> 3)
                bucket = buckets[key]
                bucket[0] += 1
                bucket[1] += r
                bucket[2] += g
                bucket[3] += b

    candidates = []
    for count, rs, gs, bs in buckets.values():
        colour = (rs / count / 255, gs / count / 255, bs / count / 255)
        saturation = (max(colour) - min(colour)) / max(.06, max(colour))
        candidates.append((count, colour, saturation))
    candidates.sort(key=lambda item: item[0], reverse=True)
    candidates = candidates[:64]
    if not candidates:
        return [(0.55, 0.48, 0.76), (0.25, 0.62, 0.78), (0.88, 0.39, 0.34)]

    chosen = [candidates[0][1]]
    remaining = candidates[1:]
    while remaining and len(chosen) < 5:
        best_index, best_score = 0, -1
        for index, (count, colour, saturation) in enumerate(remaining):
            distance = min(math.sqrt(sum((a - b) ** 2 for a, b in zip(colour, picked)))
                           for picked in chosen)
            # Frequency anchors the palette; saturation and colour distance
            # reward genuinely different minor colours instead of near-duplicates.
            score = (count ** .38) * (.4 + saturation) * (.25 + min(1.0, distance / .42))
            if score > best_score:
                best_index, best_score = index, score
        _count, colour, _sat = remaining.pop(best_index)
        chosen.append(colour)

    while len(chosen) < 3:
        source = chosen[len(chosen) % max(1, len(chosen) - 1)]
        chosen.append(mix_colour(source, (1, 1, 1), .28 + .12 * len(chosen)))
    return chosen


def extract_cover_palette(data):
    """Decode embedded album art using GdkPixbuf and return up to five colours."""
    if not data:
        return None
    loader = None
    try:
        loader = GdkPixbuf.PixbufLoader.new()
        loader.write(data)
        loader.close()
        pixbuf = loader.get_pixbuf()
        if pixbuf is None:
            return None
        width, height = pixbuf.get_width(), pixbuf.get_height()
        scale = min(1.0, 72.0 / max(width, height))
        if scale < 1.0:
            pixbuf = pixbuf.scale_simple(max(1, round(width * scale)),
                                         max(1, round(height * scale)),
                                         GdkPixbuf.InterpType.BILINEAR)
        return palette_from_pixels(pixbuf) if pixbuf is not None else None
    except Exception as error:
        print(f"Could not read embedded album artwork: {error}", file=sys.stderr)
        return None


def natural_key(text):
    """Sort key where 'Track 2' comes before 'Track 10' (case-insensitive)."""
    return [int(part) if part.isdigit() else part
            for part in re.split(r"(\d+)", text.lower())]


def scan(folder, tags=None):
    """Every audio file under `folder`, albums in playing order.

    Sort by folder, then disc and track number from the tag index when known
    (falling back to the file name), so a fully tagged library plays in real
    album order even when the files are named "01 - ..."."""
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        found += [os.path.join(root, f) for f in files
                  if f.lower().endswith(TYPES) and not f.startswith(".")]

    def order(path):
        album = os.path.relpath(os.path.dirname(path), folder)
        entry = (tags or {}).get(os.path.abspath(path)) or {}
        disc, track = entry.get("disc") or 0, entry.get("track") or 0
        return (natural_key("" if album == "." else album), disc, track,
                natural_key(os.path.basename(path)), path)
    return sorted(found, key=order)


def from_filename(path):
    """Guess (title, artist) from names like '03. Artist - Title.mp3'."""
    stem = os.path.splitext(os.path.basename(path))[0]
    clean = re.sub(r"^(\d{1,3}\s*[._-]\s+|0\d\s+)", "", stem)
    artist, dash, title = clean.partition(" - ")
    if dash and title.strip() and not artist.strip().isdigit():
        return title.strip(), artist.strip()
    return clean.strip() or stem, "Unknown artist"      # no artist found: still drop the "01 - "


# What each saved setting may hold: (kind, low, high) for numbers, (kind, choices) for words.
SETTING_RULES = {
    "volume": ("num", 0.0, 1.0), "gain": ("num", 0.1, 6.0), "size": ("num", 0.4, 2.5),
    "lyric_hold": ("num", 1, 60), "tap_delay": ("num", 0, 500), "last_pos": ("num", 0.0, 1e7),
    "shuffle": ("bool",), "keep_open": ("bool",), "resume": ("bool",), "gapless": ("bool",),
    "audio_monitor": ("bool",),
    "repeat": ("choice", ("off", "all", "one")), "extended_limits": ("bool",),
    "replaygain": ("bool",), "rg_mode": ("choice", ("track", "album")),
    "rg_preamp": ("num", -12.0, 12.0), "rg_fallback": ("num", -12.0, 12.0),
    "folder": ("path",), "last_track": ("str",), "lrc_encoding": ("str",),
}


# The same numbers when Extended Limits is on in the saved config.
EXTENDED_RULES = {"size": ("num", 0.1, 8.0), "lyric_hold": ("num", 0, 1e6)}


def clean_settings(saved, defaults):
    """Check a loaded config. -> (settings that are safe to use, list of problems found).

    A hand-edited or older config (say "volume": "loud") must never stop the player
    from starting: anything wrong falls back to the default and is reported.
    Keys with no rule here (theme, tuning, position...) are checked where they are used.
    """
    good, problems = {}, []
    wide = saved.get("extended_limits") is True
    for key, value in saved.items():
        rule = (EXTENDED_RULES.get(key) if wide else None) or SETTING_RULES.get(key)
        if rule is None:
            good[key] = value
            continue
        fixed = None
        kind = rule[0]
        if kind == "num" and not isinstance(value, bool):
            try:
                number = float(value)
                if math.isfinite(number):
                    number = max(rule[1], min(rule[2], number))
                    fixed = int(round(number)) if isinstance(defaults.get(key), int) else number
            except (TypeError, ValueError):
                pass
        elif kind == "bool":
            if isinstance(value, bool):
                fixed = value
            elif value in (0, 1) and not isinstance(value, str):
                fixed = bool(value)
        elif kind == "choice" and value in rule[1]:
            fixed = value
        elif kind == "path" and isinstance(value, str) and value.strip():
            fixed = os.path.expanduser(value)
        elif kind == "str" and isinstance(value, str):
            fixed = value
        if fixed is None:
            problems.append(f"{key}={value!r} is not valid; using {defaults.get(key)!r}")
        else:
            good[key] = fixed
            if kind == "num" and fixed != value:
                problems.append(f"{key}={value!r} was adjusted to {fixed!r}")
    return good, problems


def load_meta(folder):
    try:
        with open(os.path.join(folder, META), encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("the file must start with { and end with }")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        print(f"Ignoring {META}: {error}", file=sys.stderr)
        return {}


class Player:
    def __init__(self, settings, sink=None, tag_cache=None):
        self.s = settings
        self.bin = Gst.ElementFactory.make("playbin", None)
        if self.bin is None:
            sys.exit("GStreamer playbin missing: sudo apt install gstreamer1.0-plugins-base")
        if sink:
            self.bin.set_property("audio-sink", Gst.ElementFactory.make(sink, None))
        self.bin.set_property("video-sink", Gst.ElementFactory.make("fakesink", None))
        # The same audio-filter handles both pitch-preserving slow playback and optional
        # ReplayGain. rgvolume reads the current stream's tags, including at gapless handovers.
        if self.s.get("replaygain") and not pleione_gst.have_replaygain():
            self.s["replaygain"] = False
            pleione_gst.log("ReplayGain is unavailable: install GStreamer's rgvolume plugin.",
                            level="WARNING", echo=False)
        self.audio_filter, self.rgvolume = pleione_gst.make_audio_filter(
            bool(self.s.get("replaygain", False)))
        if self.audio_filter is not None:
            self.bin.set_property("audio-filter", self.audio_filter)
        pleione_gst.configure_replaygain(
            self.rgvolume, self.s.get("rg_mode", "track"),
            self.s.get("rg_preamp", 0.0), self.s.get("rg_fallback", 0.0))
        self.rate, self.rate_applied = 1.0, True                  # the editor can slow the song down
        bus = self.bin.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self.on_message)
        self.bin.connect("about-to-finish", self.on_about_to_finish)   # gapless: see below
        self.queued = None                          # (index, path) of a song handed to GStreamer early
        self.tracks, self.index = [], 0
        self.playing, self.failures = False, 0
        self.on_change, self.on_library, self.on_seek, self.on_error = None, None, None, None
        self.hold = False
        self.stopped = False
        self.missing_plugin = None
        self.album = ""
        self.stopped_duration = 0.0
        self.tags, self.fixed, self.bpm, self.beat_offset, self.lyrics = {}, {}, 0.0, 0.0, []
        self.drops = []                             # [[start, end], ...] seconds, from pleione.json
        self.tempo = pb.TempoMap()                  # beat grid, with the song's tempo changes
        self.events = pb.EventTrack()               # hand-tapped glow / slide / burst events
        self.lyrics2 = []                           # the (parentheses) track, drawn under the main line
        self.song_fixes = {}                        # this song's syllable counts
        self.base = ("", "")
        self.cover_data, self.cover_priority, self.on_art = None, 0, None
        self.pending_seek = 0.0
        self.order = pleione_order.PlayOrder()    # one list with a cursor: back/forward, honest shuffle
        self.tag_cache = tag_cache if isinstance(tag_cache, dict) else {}  # cached tags before first play
        self.set_volume(self.s["volume"])
        self.load_folder(self.s["folder"])
        self.resume()

    def resume(self):
        """Start on the song (and place) where the last session ended."""
        if not (self.s.get("resume", True) and self.tracks and self.s.get("last_track")):
            return
        for i, path in enumerate(self.tracks):
            if os.path.relpath(path, self.s["folder"]) == self.s["last_track"]:
                self.order.reset(len(self.tracks), i)   # Previous from the resumed song works
                self.open(i, False)
                try:
                    self.pending_seek = max(0.0, float(self.s.get("last_pos", 0) or 0))
                except (TypeError, ValueError):
                    self.pending_seek = 0.0
                break

    def load_folder(self, folder):
        if not folder:                              # a cleared chooser gives None
            return
        self.bin.set_state(Gst.State.NULL)
        self.queued = None
        self.s["folder"] = folder
        self.meta = load_meta(folder)
        self.tracks, self.index, self.playing = scan(folder, self.tag_cache), 0, False
        self.stopped = False
        self.order.reset(len(self.tracks))
        self.pending_seek, self.lyrics, self.bpm, self.drops = 0.0, [], 0.0, []
        self.tempo, self.events = pb.TempoMap(), pb.EventTrack()
        self.lyrics2 = []
        if self.tracks:
            self.open(0, False)
        else:
            self.cover_data, self.cover_priority = None, 0
            if self.on_art:
                self.on_art(None, 0)
            self.title, self.artist = "No music found", "Use ... to pick a folder"
        if self.on_library:                         # windows that list the songs refresh themselves
            self.on_library()

    def open(self, index, play):
        self.pending_seek = 0.0
        new_song = index % len(self.tracks) != self.index
        self.index = index % len(self.tracks)
        path = self.tracks[self.index]
        self.base, self.tags = from_filename(path), {}
        self.album = ""
        self.stopped_duration = 0.0
        self.missing_plugin = None
        self.stopped = False
        self.cover_data, self.cover_priority = None, 0
        if self.on_art:
            self.on_art(None, 0)
        self.apply_meta()
        self.bin.set_state(Gst.State.NULL)
        self.queued = None                          # NULL has stopped the streaming thread, so this sticks
        self.bin.set_property("uri", Gst.filename_to_uri(path))
        self.rate_applied = self.rate == 1.0     # a new file starts at normal speed until re-seeked
        self.playing = play
        self.bin.set_state(Gst.State.PLAYING if play else Gst.State.PAUSED)
        if play and new_song and self.on_change:
            self.on_change()

    def apply_meta(self):
        """Names, BPM and lyrics for the current song, from pleione.json."""
        path = self.tracks[self.index]
        relative = os.path.relpath(path, self.s["folder"])
        entry = self.meta.get(relative, self.meta.get(os.path.basename(path), {}))
        if isinstance(entry, str):
            entry = {"artist": entry}
        elif not isinstance(entry, dict):
            entry = {}
        self.fixed = {k: str(entry[k]) for k in ("title", "artist") if entry.get(k)}
        fixes = entry.get("syllables")
        self.song_fixes = fixes if isinstance(fixes, dict) else {}
        try:
            self.bpm = max(0.0, float(entry.get("bpm", 0)))
            self.beat_offset = float(entry.get("beat_offset", 0))
        except (TypeError, ValueError):
            self.bpm = self.beat_offset = 0.0
        self.drops = ly.clean_drops(entry.get("drops"))
        self.tempo = pb.TempoMap(self.bpm, self.beat_offset, entry.get("bpm_changes"))
        self.events = pb.EventTrack(entry.get("events"), entry.get("events_mode"))
        title, artist = self.label_for(path)
        side = ly.read_sidecar(path, fallback_dir=ly.data_dir(), artist=artist, title=title)
        if side:                                    # song.lrc (or the data-dir fallback) wins
            self.lyrics = ly.parse(side)
        else:
            rows = entry.get("lyrics")
            if isinstance(rows, list) and any(str(r).strip() for r in rows):
                self.lyrics = ly.parse([str(r) for r in rows])
            else:
                # Embedded lyrics are commonly unsynchronised. Only display them when the
                # tag itself contains LRC/enhanced-LRC timestamps; inventing timings would lie.
                tagged = self.tag_cache.get(os.path.abspath(path), {}).get("lyrics")
                embedded = ly.from_lrc(str(tagged)) if tagged else []
                self.lyrics = ly.parse(embedded) if embedded and any(
                    re.match(r"^\s*\[\d{1,3}:\d{2}(?:[.:]\d+)?\]", row)
                    or re.search(r"<\d{1,3}:\d{2}(?:[.:]\d+)?", row)
                    for row in embedded) else []
        side2 = ly.read_sidecar(path, ".parens", ly.data_dir(), artist=artist, title=title)
        if side2:
            self.lyrics2 = ly.parse(side2)
        else:
            rows2 = entry.get("lyrics2")
            self.lyrics2 = ly.parse([str(r) for r in rows2]) \
                if isinstance(rows2, list) and any(str(r).strip() for r in rows2) else []
        self.name()

    def name(self):
        cached = {}
        if self.tracks:
            entry = self.tag_cache.get(os.path.abspath(self.tracks[self.index]))
            if entry:
                cached = {k: entry[k] for k in ("title", "artist") if entry.get(k)}
        merged = {"title": self.base[0], "artist": self.base[1],
                  **cached, **self.tags, **self.fixed}
        self.title, self.artist = merged["title"], merged["artist"]
        self.album = str(self.tags.get("album") or cached.get("album") or "")

    def reload_meta(self):
        self.meta = load_meta(self.s["folder"])
        if self.tracks:
            self.apply_meta()

    def progress(self):
        ok, length = self.bin.query_duration(Gst.Format.TIME)
        return clamp(self.position() * Gst.SECOND / length) if ok and length > 0 else 0

    def duration(self):
        if self.stopped:
            return self.stopped_duration
        ok, length = self.bin.query_duration(Gst.Format.TIME)
        return length / Gst.SECOND if ok and length > 0 else 0.0

    @staticmethod
    def clock(seconds):
        total = max(0, round(seconds))
        mins, secs = divmod(total, 60)
        hours, mins = divmod(mins, 60)
        return f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"

    def duration_text(self):
        length = self.duration()
        return self.clock(length) if length else "--:--"

    def time_text(self):
        """'1:23 / 3:45'"""
        return f"{self.clock(self.position())} / {self.duration_text()}"

    def label_for(self, path):
        """(title, artist) for any track: file name < tags < pleione.json overrides."""
        title, artist = from_filename(path)
        entry = self.tag_cache.get(os.path.abspath(path))
        if entry:
            title = str(entry.get("title") or title)
            artist = str(entry.get("artist") or artist)
        relative = os.path.relpath(path, self.s["folder"])
        meta = self.meta.get(relative, self.meta.get(os.path.basename(path), {}))
        if isinstance(meta, str):
            meta = {"artist": meta}
        if isinstance(meta, dict):
            title, artist = str(meta.get("title") or title), str(meta.get("artist") or artist)
        return title, artist

    def play_index(self, index):
        if not self.tracks:
            return
        index %= len(self.tracks)
        self.order.pick(index, len(self.tracks), self.s["shuffle"])   # an explicit choice, like a link
        self.open(index, True)

    def toggle(self):
        if self.tracks:
            if self.stopped:
                self.open(self.index, True)
                return
            self.playing = not self.playing
            self.bin.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)

    def stop(self):
        """Stop playback while retaining the selected track and library."""
        self.stopped_duration = self.duration()
        self.stopped = True                 # ignore any terminal bus message racing the NULL transition
        self.bin.set_state(Gst.State.NULL)
        self.queued = None
        self.pending_seek = 0.0
        self.rate_applied = True
        self.playing = False
        if self.on_seek:
            self.on_seek(0.0)

    def set_replaygain(self, enabled=None, mode=None, preamp=None, fallback=None):
        """Apply loudness settings. Only enabling/disabling swaps the filter; gain changes
        update rgvolume in place so turning a dial does not restart the song."""
        was_enabled = bool(self.s.get("replaygain", False))
        if enabled is not None:
            requested = bool(enabled)
            if requested and not pleione_gst.have_replaygain():
                self.s["replaygain"] = False
                pleione_gst.log("ReplayGain was not enabled because rgvolume is unavailable.",
                                level="WARNING", echo=False)
            else:
                self.s["replaygain"] = requested
        if mode in ("track", "album"):
            self.s["rg_mode"] = mode
        if preamp is not None:
            self.s["rg_preamp"] = float(preamp)
        if fallback is not None:
            self.s["rg_fallback"] = float(fallback)

        enabled_now = bool(self.s.get("replaygain", False))
        if enabled is None or enabled_now == was_enabled:
            pleione_gst.configure_replaygain(
                self.rgvolume, self.s.get("rg_mode", "track"),
                self.s.get("rg_preamp", 0.0), self.s.get("rg_fallback", 0.0))
            return

        was_playing = bool(self.playing)
        position = self.position() if self.tracks and not self.stopped else 0.0
        self.queued = None
        self.bin.set_state(Gst.State.NULL)
        try:
            self.bin.get_state(5 * Gst.SECOND)
        except Exception:
            pass
        self.audio_filter, self.rgvolume = pleione_gst.make_audio_filter(enabled_now)
        if self.audio_filter is not None:
            self.bin.set_property("audio-filter", self.audio_filter)
        pleione_gst.configure_replaygain(
            self.rgvolume, self.s.get("rg_mode", "track"),
            self.s.get("rg_preamp", 0.0), self.s.get("rg_fallback", 0.0))
        if self.tracks and not self.stopped:
            self.bin.set_property("uri", Gst.filename_to_uri(self.tracks[self.index]))
            self.pending_seek = position
            self.rate_applied = self.rate == 1.0
            self.playing = was_playing
            self.bin.set_state(Gst.State.PLAYING if was_playing else Gst.State.PAUSED)

    # ---- gapless playback ----
    # Near the end of a song GStreamer asks (about-to-finish) what comes next. If we answer then,
    # by setting the new uri, it joins the two songs with no pause. That question arrives on
    # GStreamer's own thread, so on_about_to_finish only *chooses* and hands over the file; the
    # player's own state (index, names, lyrics, play order) is updated on the main thread when the new
    # song actually starts (STREAM_START -> gapless_advance). Anything unusual (the editor is open,
    # the song is slowed down, the list ended) simply declines and the old path runs: EOS -> next().
    def next_index(self):
        """The song that follows this one when it ends by itself, or None to stop here.
        Mirrors next(automatic=True) without moving the cursor."""
        if not self.tracks:
            return None
        return self.order.peek_next(len(self.tracks), self.s["shuffle"], self.s["repeat"], True)

    def on_about_to_finish(self, _bin):
        try:
            if not self.s.get("gapless", True) or self.hold or self.rate != 1.0:
                return
            index = self.next_index()
            if index is None:
                return
            path = self.tracks[index]
            self.queued = (index, path)
            self.bin.set_property("uri", Gst.filename_to_uri(path))
        except Exception as error:                  # never let a hiccup kill the streaming thread
            self.queued = None
            print(f"Gapless playback skipped: {error}", file=sys.stderr)

    def gapless_advance(self, index, path):
        """The song handed over early has started. Update everything open() would have, but leave
        the pipeline alone: it is already playing it."""
        if not (0 <= index < len(self.tracks) and self.tracks[index] == path):
            if path not in self.tracks:             # the list changed underneath us; nothing to line up
                return
            index = self.tracks.index(path)
        new_song = index != self.index              # repeat-one plays the same song again
        if new_song:
            self.order.commit_next(index, len(self.tracks), self.s["shuffle"])
        self.index = index
        self.pending_seek, self.failures = 0.0, 0
        self.stopped = False
        self.stopped_duration = 0.0
        self.missing_plugin = None
        self.album = ""
        self.base, self.tags = from_filename(path), {}
        self.cover_data, self.cover_priority = None, 0
        if self.on_art:
            self.on_art(None, 0)
        self.apply_meta()
        if new_song and self.on_change:
            self.on_change()

    def next(self, automatic=False):
        if not self.tracks:
            return
        if automatic and self.s["repeat"] == "one":
            return self.open(self.index, True)
        new = self.order.next(len(self.tracks), self.s["shuffle"], self.s["repeat"], automatic)
        if new is None:
            return self.open(0, False)              # repeat off, everything has played
        self.open(new, self.playing or automatic)

    def previous(self):
        if not self.tracks:
            return
        if self.position() > 3:
            return self.seek(0)
        new = self.order.back()
        self.open(self.index - 1 if new is None else new, self.playing)

    def position(self):
        if self.stopped:
            return 0.0
        ok, value = self.bin.query_position(Gst.Format.TIME)
        return value / Gst.SECOND if ok else 0

    def bpm_now(self):
        """The BPM at the playhead, across tempo changes (0 where there is no beat)."""
        return self.tempo.bpm_at(self.position())

    def in_drop(self):
        """True while the playhead is inside a marked drop."""
        if not (self.playing and self.drops):
            return False
        t = self.position()
        return any(a <= t < b for a, b in self.drops)

    def seek(self, seconds):
        if not self.tracks or self.stopped:
            return
        # A seek is also what carries the playback rate, so every seek restates it.
        self.rate_applied = True
        target = max(0.0, float(seconds))
        ok = self.bin.seek(self.rate, Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE,
                           Gst.SeekType.SET, int(target * Gst.SECOND), Gst.SeekType.NONE, -1)
        if ok and self.on_seek:
            self.on_seek(target)

    def set_rate(self, rate):
        """Play at `rate` times normal speed (1.0 = normal). Positions stay in song time."""
        self.rate = float(rate)
        if self.tracks:
            self.seek(self.position())

    def seek_by(self, delta):
        length = self.duration()
        target = self.position() + delta
        self.seek(min(target, max(0.0, length - 0.5)) if length else target)

    def forward(self):
        if not self.tracks:
            return
        ok, length = self.bin.query_duration(Gst.Format.TIME)
        target = self.position() + 10
        if ok and target >= length / Gst.SECOND:
            self.next()
        else:
            self.seek(target)

    def set_volume(self, value):
        self.s["volume"] = round(clamp(value), 2)
        self.bin.set_property("volume", self.s["volume"])

    @staticmethod
    def _sample_from_tags(tags, tag_name):
        """Get a Gst.Sample from a tag list across PyGObject API versions."""
        for method_name, args in (("get_sample", (tag_name,)),
                                  ("get_value_index", (tag_name, 0)),
                                  ("get_value", (tag_name,))):
            getter = getattr(tags, method_name, None)
            if getter is None:
                continue
            try:
                value = getter(*args)
            except Exception:
                continue
            if isinstance(value, tuple):
                value = next((part for part in reversed(value)
                              if callable(getattr(part, "get_buffer", None))), None)
            if callable(getattr(value, "get_buffer", None)):
                return value
        return None

    def _read_cover_tags(self, tags):
        # Preview art may be sent first; full-resolution image tags win later.
        for tag_name, priority in (("preview-image", 1), ("image", 2)):
            if priority < self.cover_priority:
                continue
            sample = self._sample_from_tags(tags, tag_name)
            if sample is None:
                continue
            try:
                buffer = sample.get_buffer()
                if buffer is None:
                    continue
                data = buffer.extract_dup(0, buffer.get_size())
            except Exception:
                continue
            if data:
                self.cover_data, self.cover_priority = data, priority
                if self.on_art:
                    self.on_art(data, priority)

    def on_message(self, _, msg):
        if self.stopped and msg.type in (Gst.MessageType.EOS, Gst.MessageType.STREAM_START,
                                         Gst.MessageType.ERROR, Gst.MessageType.TAG,
                                         Gst.MessageType.ELEMENT, Gst.MessageType.ASYNC_DONE):
            return
        if msg.type == Gst.MessageType.EOS:
            if self.hold:                     # the editor is open
                self.playing = False
                self.bin.set_state(Gst.State.PAUSED)
                self.seek(0)
            else:
                self.next(automatic=True)
        elif msg.type == Gst.MessageType.STREAM_START:
            if self.queued is not None:             # the song we handed over early is now playing
                (index, path), self.queued = self.queued, None
                self.gapless_advance(index, path)
        elif msg.type == Gst.MessageType.ELEMENT:
            self.missing_plugin = pleione_gst.missing_description(msg) or self.missing_plugin
        elif msg.type == Gst.MessageType.TAG:
            tags = msg.parse_tag()
            self._read_cover_tags(tags)
            for key in ("title", "artist", "album"):
                ok, value = tags.get_string(key)
                if ok and value.strip():
                    self.tags[key] = value.strip()
                    self.name()
        elif msg.type == Gst.MessageType.ASYNC_DONE:
            self.failures = 0
            if self.pending_seek:                 # resume position, once the file is ready
                wanted, self.pending_seek = self.pending_seek, 0.0
                self.seek(wanted)
            elif not self.rate_applied:           # new song while slowed down: restate the rate once
                self.seek(self.position())
        elif msg.type == Gst.MessageType.ERROR:
            if self.queued is not None:             # it was the early-queued song that failed
                (index, path), self.queued = self.queued, None
                self.index = index if index < len(self.tracks) and self.tracks[index] == path else self.index
            error, debug = msg.parse_error()
            short, detail = pleione_gst.explain(error, debug, self.missing_plugin)
            path = self.tracks[self.index] if self.tracks else "(no selected track)"
            pleione_gst.log(
                f"Could not play {path}: {detail}; GStreamer: {error.message}; debug: {debug}",
                level="ERROR")
            if self.on_error:
                self.on_error(short, detail, path)
            self.failures += 1
            if self.failures < min(len(self.tracks), 20):
                self.open(self.index + 1, self.playing)
            else:
                self.bin.set_state(Gst.State.NULL)
                self.playing = False
                self.stopped = True
                self.title, self.artist = "Can't play these files", short


class App:
    DEFAULT_THEME = {
        "body": "1A2238", "border": "7A68B0", "accent": "C9B8FF",
        "highlight": "FFFFFF", "title": "E8EEF9", "artist": "AEB8D0",
        "ring": "C9B8FF", "lyric_bg": "12182B",
        "lyric_dark": "6E668F", "lyric_lit": "F4EFFF",
    }

    def __init__(self, sink=None, listen=True):
        self.s = {"folder": GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
                  or os.path.expanduser("~/Music"),
                  "volume": 0.8, "shuffle": False, "repeat": "all", "gain": 1.0,
                  "keep_open": False, "lyric_hold": 5, "size": 1.0,
                  "resume": True, "gapless": True, "audio_monitor": False,
                  "replaygain": False, "rg_mode": "track",
                  "rg_preamp": 0.0, "rg_fallback": 0.0,
                  "last_track": "", "last_pos": 0.0, "tap_delay": 100}
        saved, problems = {}, []
        try:
            with open(CONFIG, encoding="utf-8") as f:
                saved = json.load(f)
            if not isinstance(saved, dict):
                raise ValueError("the file must hold one { ... } object")
            saved, problems = clean_settings(saved, self.s)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:          # unreadable or not JSON: start clean
            saved, problems = {}, [f"could not read {CONFIG}: {error}"]
        if problems:                                    # keep the original: the next save replaces it
            for line in problems:
                print(f"Settings: {line}", file=sys.stderr)
            try:
                shutil.copyfile(CONFIG, CONFIG + ".bad")
                print(f"Settings: a copy of the original is in {CONFIG}.bad", file=sys.stderr)
            except OSError:
                pass
        self.s.update(saved)

        ly.ENCODING = str(self.s.get("lrc_encoding") or "")     # for non-UTF-8 .lrc files, e.g. "gbk"

        self.theme = dict(self.DEFAULT_THEME)
        saved_theme = self.s.get("theme", {})
        if isinstance(saved_theme, dict):
            for key, raw in saved_theme.items():
                candidate = str(raw).lstrip("#").upper()
                if (key in self.theme and len(candidate) == 6
                        and all(char in "0123456789ABCDEF" for char in candidate)):
                    self.theme[key] = candidate
        self.manual_theme = dict(self.theme)
        stored_overrides = self.s.get("theme_overrides")
        if isinstance(stored_overrides, list):
            self.theme_overrides = {key for key in stored_overrides if key in self.theme}
        else:
            self.theme_overrides = {key for key in self.theme
                                    if self.theme[key] != self.DEFAULT_THEME[key]}

        # Capture source defaults before restoring any saved tuning values.
        self.tuning_defaults = {}
        self.tuning_modules = {}
        for spec in pleione_settings.SPECS:
            name = spec[1]
            module = self.module_of(name)
            self.tuning_modules[name] = module
            self.tuning_defaults.setdefault(name, getattr(module, name))
        saved_tuning = self.s.get("tuning", {})
        if not isinstance(saved_tuning, dict):
            saved_tuning = self.s["tuning"] = {}
        if isinstance(saved_tuning, dict):
            for name, value in saved_tuning.items():
                if name in self.tuning_defaults:
                    self.set_tuning(name, value, save=False)

        # Keep the older quick-menu setting compatible with the detailed Ring tab.
        if "GAIN" not in saved_tuning:
            pr.GAIN = self.s.get("gain", pr.GAIN)
        self.s["gain"] = pr.GAIN
        self.apply_theme()

        self.tag_cache = pleione_tags.load_cache(TAG_CACHE)   # names before anything plays
        self.player = Player(self.s, sink, self.tag_cache)
        self.ring = pr.RingVisualizer()
        self.audio = None
        if listen and self.s["audio_monitor"]:
            self.start_audio_monitor()
        self.circle_lamp = LavaLamp(circular=True)
        self.bar_lamp = LavaLamp(circular=False)
        self.palette_colors = []
        self.palette_active = False
        self.palette_presence = 0.0
        self.palette_kick = 0.0
        self.palette_high_active = False
        self.palette_last_hit = -10.0
        self.player.on_art = self.on_cover_image
        if self.player.cover_data:
            self.on_cover_image(self.player.cover_data, self.player.cover_priority)
            if self.palette_active:
                self.palette_presence = 1.0
        self.open_, self.changed, self.start_e = False, -10.0, 0.0
        self.obscured = False
        self.hover, self.last_seen, self.menu = False, 0.0, None
        self.press, self.notice, self.notice_until = None, "", 0.0
        self.peek_start, self.from_peek = None, False
        self.kick, self.pulse, self.editor, self.settings = 0.0, 0.0, None, None
        self.drop = 0.0                             # 0..1, eased: 1 while a marked drop plays
        self.stars, self.star_k = [], None          # flying stars, and which half-time beat spawned the last
        self.event_t = None                         # song time at the last frame, to catch tapped bursts
        self.picker, self.mpris = None, None
        self.vol_until, self.scrub, self.last_scrub, self.frame_n = 0.0, False, 0.0, 0
        self.seek_scroll, self.seek_scroll_at = 0.0, 0.0       # Shift+scroll, added up between events
        self.quitting, self.raised = False, False
        self.tag_scanner = None
        self.player.on_change = self.peek
        self.player.on_library = self.library_changed
        self.player.on_error = self.playback_error
        self.last, self.next_update, self.shape = self.now(), 0.0, None
        self.frame_source = None
        self.build_window()
        GLib.timeout_add_seconds(45, self.autosave)
        if pleione_mpris:
            try:
                self.mpris = pleione_mpris.Mpris(self)
                self.player.on_seek = self.mpris.emit_seeked
            except Exception as error:
                print(f"MPRIS is off: {error}", file=sys.stderr)
        self.start_tag_scan()

    @staticmethod
    def now():
        return GLib.get_monotonic_time() / 1e6

    # ---- settings model shared with pleione_settings.py ----
    def module_of(self, name):
        """Return the module that owns a tunable setting."""
        for module in (sys.modules[__name__], pr, ly):
            if hasattr(module, name):
                return module
        raise AttributeError(f"Unknown Pleione setting: {name}")

    def default_of(self, name):
        """Return the original source default, even after a saved override."""
        if name not in self.tuning_defaults:
            module = self.module_of(name)
            self.tuning_modules[name] = module
            self.tuning_defaults[name] = getattr(module, name)
        return self.tuning_defaults[name]

    def set_tuning(self, name, value, save=True):
        """Apply a live tuning value and update dependent player objects."""
        module = self.tuning_modules.get(name) or self.module_of(name)
        default = self.default_of(name)
        try:
            value = float(value)
            if not math.isfinite(value):
                return
            if isinstance(default, int) and not isinstance(default, bool):
                value = int(round(value))
            # Clamp restored config too; old or hand-edited config must not break a renderer.
            spec = next((item for item in pleione_settings.SPECS if item[1] == name), None)
            if spec is not None:
                lo, hi = pleione_settings.limits(name, spec[3], spec[4], bool(self.s.get("extended_limits")))
                value = max(lo, min(hi, value))
                if isinstance(default, int) and not isinstance(default, bool):
                    value = int(value)
        except (TypeError, ValueError, OverflowError):
            return
        setattr(module, name, value)
        if not isinstance(self.s.get("tuning"), dict):
            self.s["tuning"] = {}
        self.s["tuning"][name] = value

        if name == "GAIN":
            self.s["gain"] = value
        elif name == "RADIUS":
            global R
            R = value
            if hasattr(self, "shape"):
                self.shape = None
        elif name == "BARS" and hasattr(self, "ring"):
            self.ring.set_bar_count(value)
        elif name == "FRAME_MS" and hasattr(self, "win"):
            if self.frame_source is not None:
                GLib.source_remove(self.frame_source)
            self.frame_ms_current = value
            self.frame_source = GLib.timeout_add(value, self.tick)
        if hasattr(self, "settings") and self.settings is not None:
            self.settings.update_performance_warning()
        if save and hasattr(self, "settings") and self.settings is not None:
            # Keep the visible control synchronized when a value is changed elsewhere.
            for tab_updaters in self.settings.updaters.values():
                for refresh in tab_updaters:
                    refresh()

    def set_extended(self, on):
        """Extended Limits: lift (or restore) the caps on the settings. Turning it off pulls
        every value back inside its normal range."""
        self.s["extended_limits"] = bool(on)
        for name in self.tuning_modules:
            self.set_tuning(name, getattr(self.tuning_modules[name], name), save=False)
        if not on:
            self.s["lyric_hold"] = max(1, min(60, self.s["lyric_hold"]))
            if not .4 <= self.s["size"] <= 2.5:
                self.resize(max(.4, min(2.5, self.s["size"])))
        if self.settings is not None:
            self.settings.refit()
        if self.editor is not None:
            self.editor.apply_limits()

    def change_folder(self, folder):
        """Switch music folder from anywhere (menu, settings, editor), with the same follow-up every time."""
        if not folder:
            return
        self.player.load_folder(folder)
        self.start_tag_scan()
        self.save()

    def reset_tuning(self, names, colors=False):
        if colors:
            self.manual_theme = dict(self.DEFAULT_THEME)
            self.theme_overrides.clear()
            self.s["theme"] = dict(self.manual_theme)
            self.s["theme_overrides"] = []
            self.theme = dict(self.manual_theme)
            if self.palette_active:
                self._apply_palette_theme()
            self.apply_theme()
            return
        for name in names:
            self.set_tuning(name, self.default_of(name))

    def set_color(self, key, value):
        if key not in self.theme:
            return
        value = str(value).lstrip("#").upper()
        if len(value) != 6 or any(c not in "0123456789ABCDEF" for c in value):
            return
        self.manual_theme[key] = value
        self.theme_overrides.add(key)
        self.s["theme"] = dict(self.manual_theme)
        self.s["theme_overrides"] = sorted(self.theme_overrides)
        self.theme[key] = value
        self.apply_theme()

    def _apply_palette_theme(self):
        """Use the artwork's dominant/minor colours while preserving manual overrides."""
        if not self.palette_colors:
            self.theme = dict(self.manual_theme)
            return
        dark = (0.035, 0.045, 0.07)
        major = self.palette_colors[0]
        minor = self.palette_colors[1 % len(self.palette_colors)]
        tertiary = self.palette_colors[2 % len(self.palette_colors)]
        body = mix_colour(major, dark, .80)
        border = mix_colour(major, (1, 1, 1), .20)
        accent = mix_colour(minor, (1, 1, 1), .12)
        ring = mix_colour(major, minor, .22)
        lyric_bg = mix_colour(body, (0.015, 0.02, 0.035), .48)
        artist = mix_colour(tertiary, (1, 1, 1), .66)
        generated = {
            "body": hex_colour(body), "border": hex_colour(border),
            "accent": hex_colour(accent), "highlight": "FFFFFF",
            "title": "F7F8FF", "artist": hex_colour(artist),
            "ring": hex_colour(ring), "lyric_bg": hex_colour(lyric_bg),
            "lyric_dark": hex_colour(mix_colour(minor, (1, 1, 1), .35)),
            "lyric_lit": "FFFFFF",
        }
        for key in self.theme_overrides:
            if key in self.manual_theme:
                generated[key] = self.manual_theme[key]
        self.theme = generated

    def on_cover_image(self, data, priority=0):
        """Switch the active colour scheme when the current track supplies cover art."""
        palette = extract_cover_palette(data) if data else None
        if data and not palette:
            # A malformed/URI-only image tag must not erase a usable preview image.
            return
        if palette:
            snap = self.palette_presence <= 0.05
            self.palette_colors = palette
            self.palette_active = True
            self.palette_high_active = False
            self.circle_lamp.set_palette(palette, snap=snap)
            self.bar_lamp.set_palette(palette, snap=snap)
            self._apply_palette_theme()
        else:
            self.palette_colors = []
            self.palette_active = False
            self.palette_high_active = False
            self.theme = dict(self.manual_theme)
        self.apply_theme()

    def update_palette_motion(self, spectrum, seconds, now):
        """Drift continuously; enough tall spectrum bars crossing the threshold add an impulse."""
        dt = max(0.0, min(0.1, float(seconds)))
        target = 1.0 if self.palette_active else 0.0
        fade_rate = dt / 0.22
        if self.palette_presence < target:
            self.palette_presence = min(target, self.palette_presence + fade_rate)
        elif self.palette_presence > target:
            self.palette_presence = max(target, self.palette_presence - fade_rate)

        if self.palette_active and spectrum is not None:
            try:
                bars = spectrum[:min(pr.BARS, len(spectrum))]
                hits = sum(1 for value in bars if float(value) >= PALETTE_HIT_LEVEL)
            except (TypeError, ValueError):
                hits = 0
            if hits >= PALETTE_HIT_COUNT and not self.palette_high_active:
                if now - self.palette_last_hit >= .16:
                    self.palette_kick = min(3.0, self.palette_kick + PALETTE_PUSH)
                    self.circle_lamp.impulse(PALETTE_PUSH)
                    self.bar_lamp.impulse(PALETTE_PUSH)
                    self.palette_last_hit = now
                self.palette_high_active = True
            elif hits < max(1, PALETTE_HIT_COUNT // 2):
                self.palette_high_active = False

        self.palette_kick *= math.exp(-dt / .42)

        if self.palette_presence > 0.0 or self.palette_active:
            sim_rate = (max(0.0, float(PALETTE_SCROLL_SPEED)) / 0.035
                        + min(4.5, max(0.0, float(self.palette_kick)) * 3.2))
            self.circle_lamp.step(dt, sim_rate)
            self.bar_lamp.step(dt, sim_rate)

    def draw_lava_blobs(self, cr, left, top, width, height, circular=False):
        """Paint drifting, merging metaball wax blobs inside a clipped surface."""
        alpha = clamp(PALETTE_BLOB_ALPHA) * self.palette_presence
        if alpha <= 0.001 or width <= 0 or height <= 0:
            return
        lamp = self.circle_lamp if circular else self.bar_lamp
        lamp.render(cr, left, top, width, height, alpha)

    def apply_theme(self):
        """Push theme colours into modules and redraw the player."""
        def rgb_tuple(hexcode):
            return tuple(int(hexcode[i:i + 2], 16) / 255 for i in (0, 2, 4))
        pr.COLOR = rgb_tuple(self.theme["ring"])
        if getattr(self, "settings", None) is not None:
            self.settings.restyle()
        if hasattr(self, "win"):
            self.win.queue_draw()

    def open_settings(self):
        if self.settings is None:
            self.settings = pleione_settings.SettingsWindow(self)
        else:
            self.settings.present()

    # ---- animation ----
    def extent(self):
        t = self.now() - self.changed
        if self.open_:
            return self.start_e + (1 - self.start_e) * ease_back(t / .36)
        return self.start_e * (1 - ease_out((t - .08) / .24))

    def peek(self):
        if not self.open_:
            self.peek_start = self.now()

    def peek_extent(self):
        if self.peek_start is None:
            return 0.0
        t = self.now() - self.peek_start
        if t < PEEK_TIME:
            return ease_back(t / .36)
        if t > PEEK_TIME + .24:
            self.peek_start = None
            return 0.0
        return 1 - ease_out((t - PEEK_TIME) / .24)

    def feel_bass(self, spectrum, seconds):
        """The louder the low end, the bigger the pulse."""
        level = float(max(spectrum[:4]))             # roughly everything under 300 Hz
        span = max(1e-9, PULSE_FULL - PULSE_FROM)
        strength = clamp((level - PULSE_FROM) / span) * BASS_STRENGTH
        self.kick = max(strength, self.kick * math.exp(-seconds / max(.001, BASS_DECAY)))
        blend = 1 - math.exp(-seconds / max(.001, BASS_ATTACK))
        self.pulse += (self.kick - self.pulse) * blend

    def sample(self):
        """(song time, (bpm, beats so far, seconds since the last beat) or None) while playing, else None.
        Taken once per frame, so every effect in the frame sees the same moment."""
        p = self.player
        if not p.playing:
            return None
        t = p.position()
        return t, p.tempo.at(t)

    def beat(self, smp):
        """A weaker, steady pulse that follows the song's BPM."""
        if not (smp and smp[1]):
            return 0.0
        since = smp[1][2]
        attack = max(.001, BEAT_ATTACK)
        return BEAT_STRENGTH * min(1.0, since / attack) * math.exp(-max(0, since - attack) / max(.001, BEAT_DECAY))

    def ease_drop(self, seconds):
        target = 1.0 if self.player.in_drop() else 0.0
        tau = DROP_ATTACK if target > self.drop else DROP_RELEASE
        self.drop += (target - self.drop) * (1 - math.exp(-seconds / max(.001, tau)))
        if abs(self.drop - target) < .002:
            self.drop = target
        self.ring.kiai = self.drop

    @staticmethod
    def glow_curve(seconds):
        """Snap-on, fade-out level of one glow, `seconds` after its beat or tap."""
        attack = max(.001, GLOW_ATTACK)
        swell = min(1.0, seconds / attack)
        return swell * math.exp(-max(0.0, seconds - attack) / max(.001, GLOW_DECAY))

    def beat_glow(self, smp):
        """Glow level now: on every beat inside a drop, plus any tapped glow events (0 otherwise)."""
        if smp is None or GLOW_SIZE <= 0:
            return 0.0
        t, tempo = smp
        events = self.player.events
        level = 0.0
        if tempo and self.drop >= .01 and not events.replaces:
            level = self.drop * self.glow_curve(tempo[2])
        tapped = events.since("glow", t, max(.05, GLOW_ATTACK) + 12 * max(.001, GLOW_DECAY))
        if tapped is not None:
            level = max(level, self.glow_curve(tapped))
        return level

    def sweeps(self, smp):
        """The shines to draw now, as (seconds since it fired, strength): drop beats and tapped slides."""
        if smp is None or SWEEP_ALPHA <= 0:
            return []
        t, tempo = smp
        events = self.player.events
        out = []
        if tempo and self.drop > .01 and not events.replaces:
            out.append(((tempo[1] % max(.05, SWEEP_BEATS)) * 60.0 / tempo[0], self.drop))
        tapped = events.since("slide", t, max(.05, SWEEP_TIME))
        if tapped is not None:
            out.append((tapped, 1.0))
        return out

    def draw_glow(self, cr, level):
        """A halo around the circle: stacked wide-to-narrow strokes, no blur.

        Painted over the ring bars (not added to them), so it still shows when the
        bars are bright, in the accent colour with a lighter rim on the circle itself."""
        n = max(1, int(GLOW_LAYERS))
        edge = min(1.0, GLOW_ALPHA * level)
        halo = min(.8, edge)                        # never fully solid, or the falloff disappears
        each = 1 - (1 - halo) ** (1.0 / n)          # n layers pile up to `halo` at the rim
        cr.save()
        for i in range(n):
            reach = GLOW_SIZE * (n - i) / n
            cr.new_path()
            cr.arc(CX, CY, R, 0, 2 * math.pi)
            cr.set_line_width(2 * reach + 1.5)
            rgb(cr, self.theme["accent"], each)
            cr.stroke()
        r, g, b = (int(self.theme["accent"][i:i + 2], 16) / 255 for i in (0, 2, 4))
        cr.new_path()
        cr.arc(CX, CY, R, 0, 2 * math.pi)
        cr.set_line_width(3.0 + 4.0 * level)
        cr.set_source_rgba(r + (1 - r) * .55, g + (1 - g) * .55, b + (1 - b) * .55, edge)
        cr.stroke()
        cr.restore()

    def draw_sweep(self, cr, x0, x1, cy, half, seconds, level):
        """A crisp diagonal shine (a wide stripe and a thin one) that whips across the bar,
        from the circle outward, then rests until the next half-time beat or tapped slide.
        `seconds` is the time since it fired, `level` how strong it is (1 for a tapped one)."""
        u = seconds / max(.05, SWEEP_TIME)
        if u >= 1.0:
            return
        u = 1 - (1 - u) ** max(1.0, SWEEP_SNAP)        # fast off the line, easing out
        band = max(6.0, SWEEP_WIDTH)
        gap, thin = band * .3, band * .28
        total = band + gap + thin
        slant = 2 * half * math.tan(math.radians(max(0.0, min(60.0, SWEEP_ANGLE))))
        left = x1 - u * (x1 - x0 + total + slant)      # starts off the circle end, finishes off the far end
        r, g, b = (int(self.theme["border"][i:i + 2], 16) / 255 for i in (0, 2, 4))
        r, g, b = r + (1 - r) * .7, g + (1 - g) * .7, b + (1 - b) * .7        # mostly white
        top, bottom = cy - half, cy + half
        cr.save()
        cr.set_operator(cairo.OPERATOR_ADD)
        for offset, width, strength in ((0.0, band, 1.0), (band + gap, thin, .75)):
            a = SWEEP_ALPHA * level * strength
            cr.new_path()
            cr.move_to(left + offset + slant, top)
            cr.line_to(left + offset + slant + width, top)
            cr.line_to(left + offset + width, bottom)
            cr.line_to(left + offset, bottom)
            cr.close_path()
            cr.set_source_rgba(r, g, b, a)
            cr.fill()
        cr.restore()

    def update_stars(self, now):
        """Throw a burst of stars out of the circle on every half-time beat of a drop,
        and on every tapped burst event."""
        smp = self.sample()
        if smp is None:
            self.star_k, self.event_t = None, None
        else:
            t, tempo = smp
            events = self.player.events
            if STAR_COUNT > 0:
                if tempo and self.drop > .05 and not events.replaces:
                    period = max(.05, SWEEP_BEATS)
                    k = math.floor(tempo[1] / period)
                    fresh = (tempo[1] % period) * 60.0 / tempo[0] < .15       # just after a beat
                    if (self.star_k is None and fresh) or (self.star_k is not None and k > self.star_k):
                        self.spawn_stars(now)
                    self.star_k = k
                else:
                    self.star_k = None
                if self.event_t is not None and 0 < t - self.event_t < .5:   # a jump or seek fires nothing
                    for _ in range(min(4, events.fired("burst", self.event_t, t))):
                        self.spawn_stars(now)
            else:
                self.star_k = None
            self.event_t = t
        if self.stars:
            self.stars = [s for s in self.stars if now - s[0] < s[1]]

    def spawn_stars(self, now):
        count = max(1, min(500, int(STAR_COUNT)))
        base = random.uniform(0, 2 * math.pi)
        for i in range(count):
            angle = base + i * 2 * math.pi / count + random.uniform(-.28, .28)
            self.stars.append((now, STAR_LIFE * random.uniform(.75, 1.1), angle,
                               STAR_SPEED * random.uniform(.5, 1.0), STAR_SIZE * random.uniform(.5, 1.0),
                               random.uniform(-3.0, 3.0), random.uniform(0, math.pi)))

    def draw_stars(self, cr):
        if not self.stars:
            return
        now = self.now()
        r, g, b = (int(self.theme["accent"][i:i + 2], 16) / 255 for i in (0, 2, 4))
        r, g, b = r + (1 - r) * .6, g + (1 - g) * .6, b + (1 - b) * .6
        cr.save()
        for born, life, angle, speed, size, spin, rot in self.stars:
            age = now - born
            if not 0 <= age < life:
                continue
            u = age / life
            dist = R + 6 + speed * life * .5 * (1 - (1 - u) ** 2)       # leaves at `speed`, slows to a stop
            tip = size * (1 - .45 * u)
            waist = tip * .22
            cr.save()
            cr.translate(CX + math.cos(angle) * dist, CY + math.sin(angle) * dist)
            cr.rotate(rot + spin * age)
            self.polygon(cr, (0, -tip), (waist, -waist), (tip, 0), (waist, waist),
                         (0, tip), (-waist, waist), (-tip, 0), (-waist, -waist))
            cr.set_source_rgba(r, g, b, (1 - u) ** .7)
            cr.fill()
            cr.restore()
        cr.restore()

    def draw_bar_glow(self, cr, make_path, level):
        """The same halo as the circle's, traced around a bar shape (`make_path` draws its outline)."""
        n = max(1, int(GLOW_LAYERS))
        reach_max = GLOW_SIZE * GLOW_BAR_SCALE
        if reach_max <= 0:
            return
        edge = min(1.0, GLOW_ALPHA * level)
        each = 1 - (1 - min(.8, edge)) ** (1.0 / n)
        cr.save()
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for i in range(n):
            cr.new_path()
            make_path()
            cr.set_line_width(2 * reach_max * (n - i) / n + 1.5)
            rgb(cr, self.theme["accent"], each)
            cr.stroke()
        r, g, b = (int(self.theme["accent"][i:i + 2], 16) / 255 for i in (0, 2, 4))
        cr.new_path()
        make_path()
        cr.set_line_width(2.0 + 2.5 * level)
        cr.set_source_rgba(r + (1 - r) * .55, g + (1 - g) * .55, b + (1 - b) * .55, edge)
        cr.stroke()
        cr.restore()
        cr.new_path()

    @staticmethod
    def build_markup(words, t, lit_col, dark_col, lit_paren, dark_paren, mask=None):
        """Pango markup for one line: sung words bright, the rest dim, (brackets) greyer."""
        depth, parts = 0, []
        for wi, (word, when) in enumerate(words):
            if wi:
                parts.append(" ")
            sung = t >= when if mask is None else bool(mask >> wi & 1)
            base_col = lit_col if sung else dark_col
            paren_col = lit_paren if sung else dark_paren
            chunks, buf = [], []
            buf_in_paren = depth > 0
            for ch in word:
                if ch == "(":
                    if depth == 0 and buf:
                        chunks.append(("".join(buf), False))
                        buf = []
                    depth += 1
                    buf.append(ch)
                    buf_in_paren = True
                elif ch == ")":
                    buf.append(ch)
                    if depth > 0:
                        depth -= 1
                    if depth == 0:
                        chunks.append(("".join(buf), True))
                        buf = []
                        buf_in_paren = False
                else:
                    if (depth > 0) != buf_in_paren and buf:
                        chunks.append(("".join(buf), buf_in_paren))
                        buf = []
                        buf_in_paren = depth > 0
                    buf.append(ch)
            if buf:
                chunks.append(("".join(buf), buf_in_paren))
            for chunk, in_paren in chunks:
                col = paren_col if in_paren else base_col
                parts.append(f'<span foreground="#{col}">{GLib.markup_escape_text(chunk)}</span>')
        return "".join(parts)

    def lyric_markup(self, line, t, lit_col, dark_col, lit_paren, dark_paren, mask=None):
        """build_markup, cached on the line: it only changes when a word lights up.
        `mask` (bit i = word i is lit) overrides the time."""
        if mask is None:
            mask = 0
            for i, (_word, when) in enumerate(line.words):
                if t >= when:
                    mask |= 1 << i
        cache = line.__dict__.setdefault("_markup", {})
        key = (mask, lit_col, dark_col, lit_paren, dark_paren)
        markup = cache.get(key)
        if markup is None:
            if len(cache) > 64:
                cache.clear()
            markup = cache[key] = self.build_markup(line.words, t, lit_col, dark_col,
                                                    lit_paren, dark_paren, mask)
        return markup

    @staticmethod
    def lyric_font(size):
        font = Pango.FontDescription("Jost, Sans")
        font.set_absolute_size(size * Pango.SCALE)
        return font

    def lyric_layout(self, cr, markup, size, width):
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(self.lyric_font(size))
        layout.set_width(int(width) * Pango.SCALE)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_height(-2)                        # at most two rows
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        layout.set_alignment(Pango.Alignment.CENTER)
        layout.set_markup(markup, -1)
        return layout

    def lyric_width(self, cr, line, size):
        """Width for a line. A line that needs two rows gets the narrowest width that
        still fits in two, so the rows come out even instead of one long row and one
        lonely word. Cached on the line."""
        cache = line.__dict__.setdefault("_wrap", {})
        key = (size, LYRIC_WIDTH)
        width = cache.get(key)
        if width is None:
            if len(cache) > 8:
                cache.clear()
            probe = PangoCairo.create_layout(cr)
            probe.set_font_description(self.lyric_font(size))
            probe.set_wrap(Pango.WrapMode.WORD_CHAR)
            probe.set_text(" ".join(word for word, _ in line.words), -1)
            probe.set_width(LYRIC_WIDTH * Pango.SCALE)
            width = LYRIC_WIDTH
            if probe.get_line_count() == 2:
                low, high = 60, LYRIC_WIDTH
                while high - low > 3:
                    mid = (low + high) // 2
                    probe.set_width(mid * Pango.SCALE)
                    if probe.get_line_count() <= 2:
                        high = mid
                    else:
                        low = mid
                width = high + 2
            cache[key] = width
        return width

    @staticmethod
    def word_spans(line):
        """(first byte, end byte, bytes in the last character) of each word in the laid-out text."""
        spans = line.__dict__.get("_spans")
        if spans is None:
            spans, position = [], 0
            for word, _ in line.words:
                size = len(word.encode())
                spans.append((position, position + size, len(word[-1].encode()) if word else 0))
                position += size + 1                  # the space between words
            line.__dict__["_spans"] = spans
        return spans

    def sweep_rect(self, layout, line, index):
        """-> (x0, y, x1, height) in pixels of word `index`, or None if it wraps over two rows."""
        start, end, last = self.word_spans(line)[index]
        first, final = layout.index_to_pos(start), layout.index_to_pos(max(start, end - last))
        if first.y != final.y:
            return None
        x0, x1 = first.x / Pango.SCALE, (final.x + final.width) / Pango.SCALE
        if x1 <= x0:
            return None
        return x0, first.y / Pango.SCALE, x1, first.height / Pango.SCALE

    def syllable_reach(self, layout, line, index, rect, piece):
        """How much of word `index` is lit (0..1) while one of its syllables fills."""
        word, start = line.words[index][0], self.word_spans(line)[index][0]
        x0, _, x1, _ = rect

        def edge(chars):
            if chars >= len(word):
                return x1
            return layout.index_to_pos(start + len(word[:chars].encode())).x / Pango.SCALE
        first, end, fraction = piece
        left, right = edge(first), edge(end)
        return clamp((left + (right - left) * fraction - x0) / (x1 - x0))

    def lyric_scale(self, cr, main, paren):
        """1.0, or smaller when the newest line and its (parentheses) line would not fit
        in their shared box above the bar (the window is only so tall). Cached per pair of lines."""
        key = (id(main), id(paren), getattr(main, "start", None), LYRIC_SIZE, LYRIC_WIDTH)
        cached = self.__dict__.get("_fit")
        if cached and cached[0] == key:
            return cached[1]
        room = (CY - PAD - 62) - (13 if getattr(main, "section", None) else 3)   # the section tab needs a little more
        for scale in (1.0, .9, .8, .7):
            used = 0
            for line, base in ((main, LYRIC_SIZE), (paren, LYRIC_SIZE * .8)):
                if line is None:
                    continue
                size = round(base * scale)
                layout = self.lyric_layout(cr, GLib.markup_escape_text(" ".join(w for w, _ in line.words)),
                                           size, self.lyric_width(cr, line, size))
                used += layout.get_pixel_extents()[1].height
            if used + 12 <= room:                                  # one box: 12 of padding
                break
        self.__dict__["_fit"] = (key, scale)
        return scale

    def draw_section_chip(self, cr, name, x, y):
        """A small [Verse 1] tab sitting on the top edge of the lyric box."""
        colour = _mix_hex(self.theme["lyric_dark"], self.theme["lyric_lit"], .4)
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(self.lyric_font(11.5))
        layout.set_width(260 * Pango.SCALE)
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        layout.set_markup(f'<span foreground="#{colour}" letter_spacing="1400">'
                          f'{GLib.markup_escape_text(name.upper())}</span>', -1)
        ink = layout.get_pixel_extents()[1]
        pad, r = 9, (ink.height + 4) / 2
        cr.new_sub_path()
        cr.arc(x + r, y, r, .5 * math.pi, 1.5 * math.pi)
        cr.arc(x + ink.width + 2 * pad - r, y, r, -.5 * math.pi, .5 * math.pi)
        cr.close_path()
        rgb(cr, _mix_hex(self.theme["lyric_bg"], self.theme["lyric_lit"], .14), .98)
        cr.fill_preserve()
        rgb(cr, self.theme["lyric_dark"], .3)
        cr.set_line_width(1)
        cr.stroke()
        cr.move_to(x + pad, y - ink.height / 2)
        PangoCairo.show_layout(cr, layout)

    def draw_lyrics(self, cr, alpha):
        t = self.player.position()
        hold = self.s["lyric_hold"]
        layers = ly.views(self.player.lyrics, t, hold)
        side = ly.views(self.player.lyrics2, t, hold)                   # the (parentheses) track
        ahead = ly.upcoming_line(self.player.lyrics, t) if PREVIEW_TIME > 0 else None
        if ahead and ahead[1] > PREVIEW_TIME:
            ahead = None
        if not (layers or side or ahead) or alpha <= 0:
            return

        lit_col = self.theme["lyric_lit"]
        dark_col = self.theme["lyric_dark"]
        lit_paren = _greyer_hex(lit_col, 0.68, 0.34)
        dark_paren = _greyer_hex(dark_col, 0.65, 0.26)

        fixes = {}                                    # syllable counts: every song's, then this one's
        for source in (self.s.get("syllable_fixes"), self.player.song_fixes):
            if isinstance(source, dict):
                fixes.update(source)

        def prepare(line, size, lit, dark, lit_p, dark_p, kind, age, opacity):
            width = self.lyric_width(cr, line, size)
            piece = None
            if kind == "ghost":
                mask, active, frac = 0, None, 0.0
            elif LYRIC_SYLLABLES:
                mask, active, piece = ly.syllable_state(line, t, bool(LYRIC_SWEEP), fixes)
                frac = 0.0
            else:
                mask, active, frac = ly.sweep_state(line.words, t, bool(LYRIC_SWEEP))
            layout = self.lyric_layout(cr, self.lyric_markup(line, t, lit, dark, lit_p, dark_p, mask),
                                       size, width)
            sweep = None
            if active is not None:
                # The same text with the word lit, shown only up to how far the word has got.
                lit_layout = self.lyric_layout(
                    cr, self.lyric_markup(line, t, lit, dark, lit_p, dark_p, mask | 1 << active), size, width)
                rect = self.sweep_rect(layout, line, active)
                if rect:
                    if piece:
                        frac = self.syllable_reach(layout, line, active, rect, piece)
                    sweep = (lit_layout, rect, frac)
                else:
                    layout = lit_layout                  # a word split over two rows lights at once
            return {"layout": layout, "ink": layout.get_pixel_extents()[1], "width": width,
                    "sweep": sweep, "kind": kind, "line": line, "age": age, "opacity": opacity}

        scale = self.lyric_scale(cr, layers[-1][0] if layers else None, side[-1][0] if side else None)
        prepared = []
        for line, age, opacity in layers[-2:]:
            prepared.append(prepare(line, round(LYRIC_SIZE * scale), lit_col, dark_col, lit_paren, dark_paren,
                                    "main", age, opacity))
        for line, age, opacity in side[-1:]:                  # the (parentheses) track: smaller, greyer
            prepared.append(prepare(line, round(LYRIC_SIZE * .8 * scale), lit_paren, dark_paren, lit_paren,
                                    dark_paren, "paren", age, opacity))
        if ahead:                                         # a faint preview of the coming line, on top
            line, seconds = ahead
            fade = ease_out((PREVIEW_TIME - seconds) / .4)
            prepared.insert(0, prepare(line, round(LYRIC_SIZE * .75 * scale), dark_col, dark_col, dark_paren,
                                       dark_paren, "ghost", 1.0, fade * .5))

        # The (parentheses) line shares the newest main line's box, right under its words.
        newest = next((i for i in reversed(prepared) if i["kind"] == "main"), None)
        echo = next((i for i in prepared if i["kind"] == "paren"), None)
        if newest and echo:
            prepared.remove(echo)

        middle = CX - 440
        below = bool(PREVIEW_BELOW) and PREVIEW_TIME > 0
        lift = round(LYRIC_SIZE * .75 * scale * 1.35) + 20 if below else 0     # room for the preview underneath
        bottom = slot = CY - 62 - lift
        placements = []
        # Most recent line occupies the normal position; an outgoing line is
        # placed directly above it only for the duration of its fade.
        for item in reversed(prepared):
            if below and item["kind"] == "ghost":
                continue                                  # placed under the line below
            box = self.lyric_box(item, echo if item is newest else None, clamp(alpha))
            top = bottom - box["height"]
            if item["kind"] == "ghost" and top < 4:
                continue                                  # no room left above the other lines
            placements.append((item, box, top, bottom))
            bottom = top - 8
        if below:
            ghost = next((i for i in prepared if i["kind"] == "ghost"), None)
            if ghost:
                box = self.lyric_box(ghost, None, clamp(alpha))
                placements.append((ghost, box, slot + 8, slot + 8 + box["height"]))

        for item, box, top, bottom in reversed(placements):
            width, r = box["width"], 16
            left = middle - width / 2
            cr.push_group()
            cr.translate(middle, bottom + box["rise"])
            cr.scale(box["pop"], box["pop"])
            cr.translate(-middle, -bottom)
            cr.new_sub_path()
            for x, y, start in ((left + width - r, top + r, -.5), (left + width - r, bottom - r, 0),
                                (left + r, bottom - r, .5), (left + r, top + r, 1)):
                cr.arc(x, y, r, start * math.pi, (start + .5) * math.pi)
            cr.close_path()
            rgb(cr, self.theme["lyric_bg"], .94)
            cr.fill_preserve()
            cr.save()
            cr.clip()                                     # keeps the words inside while the box grows
            for row, offset, shade in box["rows"]:
                cr.push_group()
                self.draw_lyric_text(cr, row, middle - row["width"] / 2, top + 6 + offset)
                cr.pop_group_to_source()
                cr.paint_with_alpha(clamp(shade))
            cr.restore()
            cr.new_path()
            section = getattr(item["line"], "section", None)
            if item is newest and section and top >= 12:
                self.draw_section_chip(cr, section, left + 14, top)
            cr.pop_group_to_source()
            cr.paint_with_alpha(box["paint"])

    @staticmethod
    def lyric_box(item, echo, alpha):
        """Size, motion and text rows of one lyric box. `echo` is the (parentheses)
        line sharing it, or None. Either line can arrive or leave first: the box
        grows and shrinks around whichever is there."""
        ink, age, opacity = item["ink"], item["age"], item["opacity"]
        if item["kind"] == "ghost":
            return {"width": ink.width + 36, "height": ink.height + 12, "pop": 1.0,
                    "rise": 10 * (1 - opacity / .5), "paint": alpha * opacity, "rows": [(item, 0, 1.0)]}
        if echo is None:
            return {"width": ink.width + 36, "height": ink.height + 12,
                    "pop": .82 + .18 * ease_back(age / .3),
                    "rise": 16 * (1 - ease_out(age / .3)) - 8 * (1 - opacity),
                    "paint": alpha * opacity * ease_out(age / .08), "rows": [(item, 0, 1.0)]}
        lead = max(.001, opacity, echo["opacity"])
        joined = echo["age"] > age + .15                  # the main line arrived under a running echo
        older = echo["age"] if joined else age
        if joined:                                        # open up room above; the echo stays solid
            main_part, main_shade = ease_out(age / .15), ease_out(age / .08)
            echo_part, echo_shade = 1.0, 1.0
        else:                                             # the echo unfolds below the main words
            main_part, main_shade = 1.0, 1.0
            echo_part, echo_shade = ease_out(echo["age"] / .2), ease_out(echo["age"] / .15)
        main_part *= opacity / lead
        main_shade *= opacity / lead
        echo_part *= echo["opacity"] / lead
        echo_shade *= echo["opacity"] / lead
        wide, echo_wide = ink.width, echo["ink"].width
        above = ink.height * main_part
        return {"width": 36 + max(echo_wide * echo_part, echo_wide * (1 - main_part) + wide * main_part),
                "height": 12 + above + echo["ink"].height * echo_part,
                "pop": .82 + .18 * ease_back(older / .3),
                "rise": 16 * (1 - ease_out(older / .3)) - 8 * (1 - lead),
                "paint": alpha * lead * ease_out(older / .08),
                # the main words ride on top of the echo, so the two never overlap mid-resize
                "rows": [(item, above - ink.height, main_shade), (echo, above, echo_shade)]}

    @staticmethod
    def draw_lyric_text(cr, item, x, y):
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, item["layout"])
        if item["sweep"]:
            lit_layout, (x0, dy, x1, h), frac = item["sweep"]
            cr.save()
            cr.rectangle(x + x0, y + dy, (x1 - x0) * frac, h)
            cr.clip()
            cr.move_to(x, y)
            PangoCairo.show_layout(cr, lit_layout)
            cr.restore()

    def set_open(self, value):
        if value != self.open_:
            self.start_e = self.extent()
            self.from_peek = False
            if value and self.peek_start is not None:    # grow out of the small bar
                self.start_e = max(self.start_e, self.peek_extent() * PEEK_REACH / REACH)
                self.peek_start, self.from_peek = None, True
            self.open_, self.changed = value, self.now()
            self.last_seen = self.now()

    def alpha(self, key):
        t = self.now() - self.changed
        if self.open_:
            return ease_out((t - DELAYS[key]) / .18)
        return self.start_e and clamp(1 - t / .1)

    def morph(self):
        t = self.now() - self.changed
        return ease_out((t - .02) / .2) if self.open_ else self.start_e and 1 - ease_out((t - .05) / .2)

    # ---- drawing ----
    def text(self, cr, string, y, size, colour, alpha, medium=False, x=CX - 678, width=226):
        layout = PangoCairo.create_layout(cr)
        font = Pango.FontDescription("Jost, Sans")
        font.set_absolute_size(size * Pango.SCALE)
        if medium:
            font.set_weight(Pango.Weight.MEDIUM)
        layout.set_font_description(font)
        layout.set_single_paragraph_mode(True)
        layout.set_text(string, -1)
        full = layout.get_pixel_size()[0]
        scrolling = full > width and self.hover
        shift = (self.now() * 30) % (full + 48) if scrolling else 0.0
        if not scrolling:
            layout.set_width(width * Pango.SCALE)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
        cr.save()
        cr.rectangle(x - 2, y - 4, width + 6, size * 2)
        cr.clip()

        def paint_text(ox, oy):
            if scrolling:
                for offset in (-shift, full + 48 - shift):
                    cr.move_to(x + offset + ox, y + oy)
                    PangoCairo.show_layout(cr, layout)
            else:
                cr.move_to(x + ox, y + oy)
                PangoCairo.show_layout(cr, layout)

        cr.set_source_rgba(0, 0, 0, 0.34 * alpha)
        for hx, hy in ((-0.8, 0.0), (0.8, 0.0), (0.0, -0.8), (0.0, 1.0)):
            paint_text(hx, hy)
        cr.set_source_rgba(0, 0, 0, 0.70 * alpha)
        paint_text(1.4, 2.2)
        rgb(cr, colour, alpha)
        paint_text(0.0, 0.0)
        cr.restore()

    @staticmethod
    def polygon(cr, *points):
        cr.new_sub_path()
        for p in points:
            cr.line_to(*p)
        cr.close_path()

    def icon(self, cr, key, x, y, alpha):
        tri = self.polygon

        def build_path(ix, iy):
            if key == "prev":
                cr.rectangle(ix - 15, iy - 11, 4, 22)
                tri(cr, (ix + 13, iy - 11), (ix + 13, iy + 11), (ix - 7, iy))
            elif key == "next":
                cr.rectangle(ix + 11, iy - 11, 4, 22)
                tri(cr, (ix - 13, iy - 11), (ix + 7, iy), (ix - 13, iy + 11))
            elif key == "forward":
                tri(cr, (ix - 19, iy - 11), (ix, iy), (ix - 19, iy + 11))
                tri(cr, (ix, iy - 11), (ix + 19, iy), (ix, iy + 11))
            else:
                for dx in (-13, 0, 13):
                    cr.new_sub_path()
                    cr.arc(ix + dx, iy, 3.5, 0, 2 * math.pi)

        if key == "close":
            cr.save()
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            for ox, oy, lw, is_fg in ((1.5, 2.5, 3.4, False), (0.0, 0.0, 5.6, False), (0.0, 0.0, 3.0, True)):
                ix, iy = x + ox, y + oy
                cr.set_line_width(lw)
                if is_fg:
                    rgb(cr, self.theme["accent"], alpha)
                else:
                    cr.set_source_rgba(0, 0, 0, (0.72 if ox else 0.45) * alpha)
                cr.move_to(ix - 9, iy - 9)
                cr.line_to(ix + 9, iy + 9)
                cr.move_to(ix + 9, iy - 9)
                cr.line_to(ix - 9, iy + 9)
                cr.stroke()
            cr.restore()
            return

        cr.set_source_rgba(0, 0, 0, 0.70 * alpha)
        build_path(x + 1.5, y + 2.5)
        cr.fill()

        cr.save()
        build_path(x, y)
        cr.set_source_rgba(0, 0, 0, 0.48 * alpha)
        cr.set_line_width(3.2)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke_preserve()
        rgb(cr, self.theme["accent"], alpha)
        cr.fill()
        cr.restore()

    def bar_layout(self):
        margin = max(6.0, min(10.0, R * 0.18))
        usable_top = CY - R + margin
        usable_bot = CY + R - margin
        total_h = max(24.0, usable_bot - usable_top)
        upper_h = round(total_h * 0.67)
        half = upper_h / 2.0
        pill_cy = usable_top + half
        dx_max = math.sqrt(max(0.0, R * R - (R - margin) ** 2))
        bot_right = CX - max(8.0, dx_max * 0.35)
        return half, pill_cy, usable_bot, bot_right

    @staticmethod
    def bottom_lip(cr, left_x, right_x, top_y, bottom_y, radius=16):
        r = min(radius, max(1.0, (bottom_y - top_y) * 0.45), max(1.0, (right_x - left_x) * 0.45))
        cr.new_sub_path()
        cr.move_to(left_x, top_y)
        cr.line_to(right_x, top_y)
        cr.line_to(right_x, bottom_y)
        cr.arc(left_x + r, bottom_y - r, r, math.pi / 2, math.pi)
        cr.close_path()

    def draw(self, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        e = max(0.0, self.extent())
        small = self.peek_extent()
        smp = self.sample()
        pulse = max(self.pulse, self.beat(smp))
        glow = self.beat_glow(smp)
        shines = self.sweeps(smp)
        bob = max(-30.0, min(200.0, -BAR_BOB * pulse))      # the open bar pulls in a little on the beat
        if e > .002:
            target_half, target_cy, usable_bot, bot_right = self.bar_layout()
            half, pill_cy = target_half, target_cy
            if self.open_ and self.from_peek:
                t_open = ease_out((self.now() - self.changed) / .2)
                half = 36.0 + (target_half - 36.0) * t_open
                pill_cy = CY + (target_cy - CY) * t_open
            upper_reach = REACH + (54.0 - half)
            left = CX - upper_reach * e
            drop = ease_out(clamp((e - .12) / .78))
            bot_left = CX - 648.0 * e
            if glow > .004:                          # the whole open bar glows with the circle
                self.draw_bar_glow(cr, lambda: self.pill(cr, left, half + bob, pill_cy), glow)
            if drop > .01 and bot_right - bot_left > 24.0:
                bot_top = pill_cy
                lip_base = pill_cy + half
                bot_bottom = lip_base + max(0.0, usable_bot - lip_base) * drop
                if glow > .004:
                    self.draw_bar_glow(cr, lambda: self.bottom_lip(cr, bot_left, bot_right, bot_top, bot_bottom), glow)
                self.bottom_lip(cr, bot_left, bot_right, bot_top, bot_bottom)
                body_rgb = tuple(int(self.theme["body"][i:i + 2], 16) / 255 for i in (0, 2, 4))
                lip_rgb = mix_colour(body_rgb, (0.01, 0.015, 0.03), 0.40)
                cr.set_source_rgba(*lip_rgb, .97)
                cr.fill_preserve()
                rgb(cr, self.theme["border"])
                cr.set_line_width(1.5)
                cr.stroke()
                a_bot = self.alpha("text") * drop
                if a_bot > .01:
                    cr.save()
                    cr.new_path()
                    self.bottom_lip(cr, bot_left, bot_right, bot_top, bot_bottom)
                    cr.clip()
                    track_h = 3.0                  # progress line; click or drag it to seek
                    cr.rectangle(bot_left, bot_bottom - track_h, bot_right - bot_left, track_h)
                    rgb(cr, self.theme["border"], .25 * a_bot)
                    cr.fill()
                    cr.rectangle(bot_left, bot_bottom - track_h,
                                 (bot_right - bot_left) * self.player.progress(), track_h)
                    rgb(cr, self.theme["accent"], .9 * a_bot)
                    cr.fill()
                    second = self.notice if self.now() < self.notice_until else self.player.artist
                    bot_col = _mix_hex(self.theme["artist"], self.theme["title"], 0.42)
                    lip_h = max(14.0, usable_bot - lip_base)
                    bot_y = lip_base + max(2.0, (lip_h - 17.0) * 0.5) - (1.0 - drop) * 8.0
                    self.text(cr, second, bot_y, 14.5, bot_col, a_bot, False, CX - 618, 250)
                    self.text(cr, self.player.time_text(), bot_y, 14.5, bot_col, a_bot, False, CX - 348, 128)
                    bpm_val = self.player.bpm_now()
                    bpm_str = (f"{int(bpm_val) if bpm_val == int(bpm_val) else round(bpm_val, 1)} BPM"
                               if bpm_val > 0 else "-- BPM")
                    self.text(cr, bpm_str, bot_y, 14.5, bot_col,
                              a_bot * (1.0 if bpm_val > 0 else 0.72), False, CX - 218, 120)
                    cr.restore()
            hb = half + bob
            self.pill(cr, left, hb, pill_cy)
            rgb(cr, self.theme["body"], .97)
            cr.fill_preserve()
            if self.palette_presence > .002:
                cr.save()
                cr.new_path()
                self.pill(cr, left, hb, pill_cy)
                cr.clip()
                self.draw_lava_blobs(cr, CX - REACH - 54, pill_cy - hb,
                                     REACH + 108, 2 * hb, False)
                cr.restore()
            cr.save()
            cr.new_path()
            self.pill(cr, left, hb, pill_cy)
            cr.clip()
            start = left - hb
            cr.rectangle(start, pill_cy - hb, max(0, CX - R - start) * self.player.progress(), 2 * hb)
            rgb(cr, self.theme["border"], .38)
            cr.fill()
            for seconds, level in shines:
                self.draw_sweep(cr, left - hb, CX + hb, pill_cy, hb, seconds, level)
            cr.restore()
            self.pill(cr, left, hb, pill_cy)
            rgb(cr, self.theme["border"])
            cr.set_line_width(1.5)
            cr.stroke()
            cr.save()
            cr.rectangle(left - hb, pill_cy - hb, CX - left + hb, 2 * hb)
            cr.clip()
            a = self.alpha("text")
            if a:
                self.text(cr, self.player.title, pill_cy - 13, 21, self.theme["title"], a, True, CX - 678, 236)
            for key, x in BUTTONS.items():
                a = self.alpha(key)
                if a:
                    self.icon(cr, key, x + (1 - a) * 14, pill_cy, a)
            cr.restore()
        elif small > .002:
            self.pill(cr, CX - PEEK_REACH * small, 36 + bob)
            rgb(cr, self.theme["body"], .97)
            cr.fill_preserve()
            if self.palette_presence > .002:
                cr.save()
                cr.new_path()
                self.pill(cr, CX - PEEK_REACH * small, 36 + bob)
                cr.clip()
                self.draw_lava_blobs(cr, CX - REACH - 54, CY - 36 - bob,
                                     REACH + 108, 72 + 2 * bob, False)
                cr.restore()
            cr.new_path()
            self.pill(cr, CX - PEEK_REACH * small, 36 + bob)
            rgb(cr, self.theme["border"])
            cr.set_line_width(1.5)
            cr.stroke()
            t = self.now() - self.peek_start
            a = ease_out((t - .18) / .2) * clamp((PEEK_TIME - t) / .15)
            if a:
                x = CX - PEEK_REACH - 8
                self.text(cr, self.player.title, CY - 24, 19, self.theme["title"], a, True, x, 270)
                self.text(cr, self.player.artist, CY + 4, 14, self.theme["artist"], a, False, x, 270)
        if self.open_ and (self.player.lyrics or self.player.lyrics2):
            self.draw_lyrics(cr, self.alpha("text"))
        cr.save()
        cr.translate(CX, CY)
        squeeze = max(.05, 1 - PULSE_SIZE * pulse)         # the circle pulses inwards
        cr.scale(squeeze, squeeze)
        cr.translate(-CX, -CY)
        self.ring.draw(cr, CX, CY, R)
        if glow > .004:
            self.draw_glow(cr, glow)
        cr.arc(CX, CY, R, 0, 2 * math.pi)
        rgb(cr, self.theme["body"])
        cr.fill_preserve()
        if self.palette_presence > .002:
            cr.save()
            cr.new_path()
            cr.arc(CX, CY, R, 0, 2 * math.pi)
            cr.clip()
            self.draw_lava_blobs(cr, CX - R, CY - R, 2 * R, 2 * R, True)
            cr.restore()
        cr.new_path()
        cr.arc(CX, CY, R, 0, 2 * math.pi)
        rgb(cr, self.theme["border"])
        cr.set_line_width(1.5)
        cr.stroke()
        if PROGRESS_ARC > 0 and self.player.tracks:       # song progress, just inside the border
            arc_r = max(4.0, R - 3.0 - PROGRESS_ARC / 2)
            cr.save()
            cr.set_line_width(PROGRESS_ARC)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.new_path()
            cr.arc(CX, CY, arc_r, 0, 2 * math.pi)
            rgb(cr, self.theme["border"], .28)
            cr.stroke()
            done = self.player.progress()
            if done > .002:
                cr.new_path()
                cr.arc(CX, CY, arc_r, -.5 * math.pi, (-.5 + 2 * min(1.0, done)) * math.pi)
                rgb(cr, self.theme["accent"], .95)
                cr.stroke()
            cr.restore()
        m = clamp(self.morph())
        if m < 1:
            cr.save()
            cr.translate(CX + 1.5, CY + 2.5)
            cr.rotate(math.pi / 2 * m)
            cr.scale(1 - .6 * m, 1 - .6 * m)
            self.polygon(cr, (0, -34), (5, -5), (34, 0), (5, 5), (0, 34), (-5, 5), (-34, 0), (-5, -5))
            cr.set_source_rgba(0, 0, 0, 0.70 * (1 - m))
            cr.fill()
            cr.restore()

            cr.save()
            cr.translate(CX, CY)
            cr.rotate(math.pi / 2 * m)
            cr.scale(1 - .6 * m, 1 - .6 * m)
            self.polygon(cr, (0, -34), (5, -5), (34, 0), (5, 5), (0, 34), (-5, 5), (-34, 0), (-5, -5))
            cr.set_source_rgba(0, 0, 0, 0.48 * (1 - m))
            cr.set_line_width(3.0)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.stroke_preserve()
            rgb(cr, self.theme["accent"], 1 - m)
            cr.fill()
            cr.arc(0, 0, 6, 0, 2 * math.pi)
            rgb(cr, self.theme["highlight"], 1 - m)
            cr.fill()
            cr.restore()
        if m > 0:
            cr.save()
            cr.translate(CX + 1.5, CY + 2.5)
            cr.scale(.4 + .6 * m, .4 + .6 * m)
            if self.player.playing:
                cr.rectangle(-16, -20, 11, 40)
                cr.rectangle(5, -20, 11, 40)
            else:
                self.polygon(cr, (-12, -21), (22, 0), (-12, 21))
            cr.set_source_rgba(0, 0, 0, 0.70 * m)
            cr.fill()
            cr.restore()

            cr.save()
            cr.translate(CX, CY)
            cr.scale(.4 + .6 * m, .4 + .6 * m)
            if self.player.playing:
                cr.rectangle(-16, -20, 11, 40)
                cr.rectangle(5, -20, 11, 40)
            else:
                self.polygon(cr, (-12, -21), (22, 0), (-12, 21))
            cr.set_source_rgba(0, 0, 0, 0.48 * m)
            cr.set_line_width(3.2)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.stroke_preserve()
            rgb(cr, self.theme["accent"], m)
            cr.fill()
            cr.restore()
        cr.restore()
        self.draw_stars(cr)
        self.draw_volume(cr)
        t = self.now() - self.changed
        if self.open_ and t < .35:
            cr.arc(CX, CY, R + t * 120, 0, 2 * math.pi)
            rgb(cr, self.theme["highlight"], .6 * (1 - t / .35))
            cr.set_line_width(1)
            cr.stroke()

    def draw_volume(self, cr):
        """A ring around the circle that shows the volume for a moment after it changes."""
        left = self.vol_until - self.now()
        if left <= 0:
            return
        a = clamp(left / .3)
        level = clamp(self.s["volume"])
        cr.save()
        cr.new_path()
        cr.arc(CX, CY, R - 6, 0, 2 * math.pi)
        rgb(cr, self.theme["body"], .9 * a)
        cr.fill()
        cr.set_line_width(4)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.new_path()
        cr.arc(CX, CY, R + 7, 0, 2 * math.pi)
        rgb(cr, self.theme["border"], .30 * a)
        cr.stroke()
        if level > 0:
            cr.new_path()
            cr.arc(CX, CY, R + 7, -math.pi / 2, -math.pi / 2 + 2 * math.pi * level)
            rgb(cr, self.theme["accent"], a)
            cr.stroke()
        layout = PangoCairo.create_layout(cr)
        font = Pango.FontDescription("Jost, Sans")
        font.set_absolute_size(26 * Pango.SCALE)
        font.set_weight(Pango.Weight.MEDIUM)
        layout.set_font_description(font)
        layout.set_width((2 * R) * Pango.SCALE)
        layout.set_alignment(Pango.Alignment.CENTER)
        layout.set_text(f"{round(level * 100)}", -1)
        height = layout.get_pixel_size()[1]
        cr.move_to(CX - R, CY - height / 2)
        rgb(cr, self.theme["title"], a)
        PangoCairo.show_layout(cr, layout)
        cr.restore()

    def show_volume(self):
        self.vol_until = self.now() + 1.2

    @staticmethod
    def pill(cr, left, half, cy=CY):
        cr.new_sub_path()
        cr.arc(left, cy, half, math.pi / 2, 3 * math.pi / 2)
        cr.arc(CX, cy, half, -math.pi / 2, math.pi / 2)
        cr.close_path()

    # ---- window and input ----
    def build_window(self):
        w = self.win = Gtk.Window(title="Pleione player")
        k = self.s["size"]
        width, height = round(W * k), round(H * k)
        w.set_default_size(width, height)
        w.set_resizable(False)
        w.set_size_request(width, height)
        w.set_decorated(False)
        w.set_keep_below(True)
        w.set_skip_taskbar_hint(True)
        w.set_skip_pager_hint(True)
        w.stick()
        w.set_app_paintable(True)
        visual = w.get_screen().get_rgba_visual()
        if visual:
            w.set_visual(visual)
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        area = monitor.get_workarea()
        default = (area.x + area.width - width + round(PAD * k),
                   area.y + area.height - height + round((40 + PAD) * k))
        try:
            x, y = (int(v) for v in self.s.get("position", default))
        except (TypeError, ValueError):
            x, y = default
        if self.s.get("pad", 0) != PAD:           # margin changed: slide the window so the circle stays put
            y -= round((PAD - self.s.get("pad", 0)) * k)
            self.s["pad"], self.s["moved"] = PAD, True
        # If a monitor was unplugged, the saved spot may be off-screen with no way back.
        mid = (x + round(CX * k), y + round(CY * k))
        seen = False
        for i in range(display.get_n_monitors()):
            g = display.get_monitor(i).get_geometry()
            seen = seen or (g.x <= mid[0] < g.x + g.width and g.y <= mid[1] < g.y + g.height)
        if not seen:
            x, y = default
        w.move(x, y)
        w.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                     Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK |
                     Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK |
                     Gdk.EventMask.VISIBILITY_NOTIFY_MASK)
        w.connect("draw", lambda _, cr: cr.scale(self.s["size"], self.s["size"]) or self.draw(cr) or True)
        w.connect("button-press-event", self.on_press)
        w.connect("button-release-event", self.on_release)
        w.connect("motion-notify-event", self.on_motion)
        w.connect("enter-notify-event", lambda *_: setattr(self, "hover", True))
        w.connect("leave-notify-event", self.on_leave)
        w.connect("visibility-notify-event", self.on_visibility)
        w.connect("scroll-event", self.on_scroll)
        w.drag_dest_set(Gtk.DestDefaults.ALL, [Gtk.TargetEntry.new("text/uri-list", 0, 0)],
                        Gdk.DragAction.COPY)
        w.connect("drag-data-received", self.on_drag_data_received)
        w.connect("delete-event", lambda *_: self.quit() or True)
        w.show_all()
        self.frame_ms_current = pr.FRAME_MS
        self.frame_source = GLib.timeout_add(self.frame_ms_current, self.tick)

    def _set_frame_interval(self, milliseconds):
        milliseconds = max(8, int(milliseconds))
        if milliseconds == getattr(self, "frame_ms_current", None) or self.frame_source is None:
            return
        GLib.source_remove(self.frame_source)
        self.frame_ms_current = milliseconds
        self.frame_source = GLib.timeout_add(milliseconds, self.tick)

    def on_visibility(self, _window, event):
        fully = event.state == Gdk.VisibilityState.FULLY_OBSCURED
        changed = fully != self.obscured
        self.obscured = fully
        if changed and not fully:
            self.win.queue_draw()
        return False

    def on_drag_data_received(self, _widget, context, _x, _y, selection, _info, timestamp):
        """Open audio files/folders dropped onto the circle."""
        success = False
        application = self.win.get_application()
        for uri in selection.get_uris() if selection else []:
            try:
                path = Gio.File.new_for_uri(uri).get_path()
            except Exception:
                path = None
            if not path:
                continue
            if os.path.isdir(path):
                self.change_folder(os.path.abspath(path))
                success = True
            elif os.path.isfile(path) and path.lower().endswith(TYPES):
                if application and hasattr(application, "play_file"):
                    application.play_file(os.path.abspath(path))
                else:
                    if os.path.dirname(path) != self.s["folder"]:
                        self.change_folder(os.path.dirname(path))
                    if path in self.player.tracks:
                        self.player.play_index(self.player.tracks.index(path))
                success = True
        Gtk.drag_finish(context, success, False, timestamp)

    def update_shape(self):
        """Only the circle (and a bar that is out) catch clicks."""
        k = self.s["size"]
        state = (self.open_, self.peek_start is not None, k)
        if self.shape == state:
            return
        self.shape = state
        region = cairo.Region()

        def add(x, y, width, height):
            region.union(cairo.RectangleInt(int(x * k), int(y * k),
                                            math.ceil(width * k), math.ceil(height * k)))
        for dy in range(-R, R):
            half = int(math.sqrt(max(0, R * R - dy * dy)))
            add(CX - half, CY + dy, 2 * half + 1, 1)
        if self.open_:
            half, pill_cy, usable_bot, bot_right = self.bar_layout()
            upper_reach = REACH + (54.0 - half)
            add(CX - upper_reach - half, pill_cy - half, upper_reach + half, 2 * half)
            add(CX - 648, pill_cy + half, bot_right - (CX - 648), usable_bot - (pill_cy + half))
        elif state[1]:
            add(CX - PEEK_REACH - 36, CY - 36, PEEK_REACH + 36, 72)
        self.win.input_shape_combine_region(region)

    def start_audio_monitor(self):
        try:
            self.audio = pr.SystemAudio()
        except FileNotFoundError:
            print("Ring is off: sudo apt install pulseaudio-utils", file=sys.stderr)

    def set_audio_monitor(self, enabled):
        self.s["audio_monitor"] = bool(enabled)
        if self.s["audio_monitor"]:
            if self.audio is None:
                self.start_audio_monitor()
        elif self.audio is not None:
            self.audio.close()
            self.audio = None
        self.save()

    def tick(self):
        now = self.now()
        self.ring.decay((now - self.last) * 1000)
        self.ease_drop(now - self.last)
        self.update_stars(now)
        if self.audio:
            self.feel_bass(self.audio.latest, now - self.last)
        self.update_palette_motion(self.audio.latest if self.audio else None,
                                   now - self.last, now)
        self.last = now
        if now >= self.next_update:
            if self.audio:
                self.ring.update(self.audio.take())
            self.next_update = now + pr.UPDATE_MS / 1000
        if self.hover and self.peek_start is not None and .6 < now - self.peek_start < PEEK_TIME:
            self.peek_start = now - .6              # stay out while the mouse is on it
        if self.hover or self.menu or self.s["keep_open"]:
            self.last_seen = now
        elif (self.open_ and not (self.player.lyrics or self.player.lyrics2)
              and now - self.last_seen > IDLE_CLOSE):
            self.set_open(False)
        self.update_shape()
        if self.mpris:
            self.mpris.poll()
        # Paused with nothing moving: redraw at a quarter rate to save CPU on an always-on widget.
        self.frame_n += 1
        quiet = (not self.player.playing and not self.open_ and self.peek_start is None
                 and now >= self.vol_until and now - self.changed > .7
                 and self.pulse < .002 and self.drop < .002 and not self.stars
                 and float(self.ring.amps.max()) < .002)
        if not self.obscured and (not quiet or self.frame_n % 4 == 0):
            self.win.queue_draw()
        # A fully covered widget does not need 60 Hz work. When visible but idle,
        # target 30 Hz; active animation keeps the configured frame time.
        interval = 100 if self.obscured else (33 if quiet else pr.FRAME_MS)
        self._set_frame_interval(interval)
        return True

    def playback_error(self, short, detail, path):
        """Show a readable failure in the widget; the full GStreamer detail is in the log."""
        self.notice = short
        self.notice_until = self.now() + 5.0

    def autosave(self):
        self.save()
        return True

    def on_leave(self, _, event):
        if event.detail != Gdk.NotifyType.INFERIOR:
            self.hover = False

    def on_press(self, _, event):
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return
        if event.button == 3:
            self.show_menu(event)
        elif event.button == 2:
            self.player.toggle()
        elif event.button == 1:
            k = self.s["size"]
            if self.in_lip(event.x / k, event.y / k):
                self.scrub = True
                self.scrub_to(event.x / k, True)
            else:
                self.press = (event.x, event.y, event.x_root, event.y_root)

    def in_lip(self, x, y):
        """The bottom strip of the open bar, where the progress line is."""
        if not self.open_ or self.extent() < .9:
            return False
        half, pill_cy, usable_bot, bot_right = self.bar_layout()
        return CX - 648 <= x <= bot_right and pill_cy + half <= y <= usable_bot

    def scrub_to(self, x, force=False):
        now = self.now()
        if not force and now - self.last_scrub < .06:
            return
        self.last_scrub = now
        _half, _cy, _bot, bot_right = self.bar_layout()
        length = self.player.duration()
        if length:
            self.player.seek(clamp((x - (CX - 648)) / (bot_right - (CX - 648))) * length)

    def on_motion(self, _, event):
        self.hover = True
        if self.scrub:
            self.scrub_to(event.x / self.s["size"])
            return
        if self.press and math.hypot(event.x_root - self.press[2], event.y_root - self.press[3]) > 6:
            self.press = None
            self.win.begin_move_drag(1, int(event.x_root), int(event.y_root), event.time)
            self.s["moved"] = True

    def on_release(self, _, event):
        if event.button == 1 and self.scrub:
            self.scrub = False
            self.scrub_to(event.x / self.s["size"], True)
            return
        if event.button == 1 and self.press:
            self.press = None
            k = self.s["size"]
            self.click(event.x / k, event.y / k, event)

    def click(self, x, y, event=None):
        if math.hypot(x - CX, y - CY) <= R:
            if self.open_:
                self.player.toggle()
            else:
                self.set_open(True)
        elif not self.open_:
            if self.peek_start is not None and CX - PEEK_REACH - 36 <= x < CX and abs(y - CY) <= 36:
                self.set_open(True)
        else:
            half, pill_cy, _usable_bot, _bot_right = self.bar_layout()
            for key, bx in BUTTONS.items():
                if abs(x - bx) <= 32 and abs(y - pill_cy) <= max(24, half):
                    if key == "menu":
                        self.show_menu(event)
                    elif key == "close":
                        self.set_open(False)
                    else:
                        {"prev": self.player.previous, "forward": self.player.forward,
                         "next": self.player.next}[key]()

    def on_scroll(self, _, event):
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        up, down = Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN
        if event.direction == Gdk.ScrollDirection.SMOOTH:        # touchpads and free-spinning wheels
            _ok, dx, dy = event.get_scroll_deltas()
            notches = -(dy or (dx if shift else 0.0))             # X may turn Shift+wheel sideways
        else:                                                     # one click of an ordinary wheel = 1
            sides = {Gdk.ScrollDirection.LEFT: 1.0, Gdk.ScrollDirection.RIGHT: -1.0} if shift else {}
            notches = {up: 1.0, down: -1.0, **sides}.get(event.direction, 0.0)
        if not notches:
            return
        now = self.now()
        if shift:
            # A touchpad swipe sends dozens of tiny events. Add them up and seek 5 s per whole
            # notch, so a swipe moves about as far as the same distance on a wheel.
            if now - self.seek_scroll_at > .4 or self.seek_scroll * notches < 0:
                self.seek_scroll = 0.0
            self.seek_scroll_at = now
            self.seek_scroll += notches
            whole = int(self.seek_scroll + (1e-6 if self.seek_scroll > 0 else -1e-6))   # toward zero
            if not whole:
                return
            self.seek_scroll -= whole
            self.player.seek_by(5 * whole)
            self.notice = self.player.time_text()
        else:
            self.player.set_volume(self.s["volume"] + notches * .05)
            self.notice = f"Volume {round(self.s['volume'] * 100)}%"
            self.show_volume()
        self.notice_until = now + 1.5

    # ---- settings ----
    def make_menu(self):
        menu = Gtk.Menu()

        def item(parent, label, action):
            entry = Gtk.MenuItem(label=label)
            entry.connect("activate", lambda *_: action())
            parent.append(entry)

        def choices(label, key, options, apply):
            top, sub, group = Gtk.MenuItem(label=label), Gtk.Menu(), None
            for text, value in options:
                entry = Gtk.RadioMenuItem.new_with_label_from_widget(group, text)
                group = group or entry
                entry.set_active(self.s[key] == value)
                entry.connect("toggled", lambda w, v=value: w.get_active() and apply(v))
                sub.append(entry)
            top.set_submenu(sub)
            menu.append(top)

        item(menu, "Settings...", self.open_settings)
        item(menu, "Find song...", self.find_song)
        item(menu, "Edit songs and lyrics...", self.edit)
        item(menu, "Music folder...", self.pick_folder)
        item(menu, "Rescan folder", self.rescan)
        item(menu, "Open playback log...", self.show_log)
        item(menu, "Show music folder in file manager", self.show_folder)
        choices("Volume", "volume", [(f"{v}%", v / 100) for v in (20, 40, 60, 80, 100)],
                lambda v: (self.player.set_volume(v), self.save()))
        shuffle = Gtk.CheckMenuItem(label="Shuffle")
        shuffle.set_active(self.s["shuffle"])
        shuffle.connect("toggled", lambda w: (self.s.update(shuffle=w.get_active()), self.save()))
        menu.append(shuffle)
        keep = Gtk.CheckMenuItem(label="Keep bar open")
        keep.set_active(self.s["keep_open"])
        keep.connect("toggled", lambda w: (self.s.update(keep_open=w.get_active()), self.save()))
        menu.append(keep)
        choices("Repeat", "repeat", [("Off", "off"), ("All", "all"), ("One song", "one")],
                lambda v: (self.s.update(repeat=v), self.save()))

        choices("Lyrics fade after", "lyric_hold",
                [(f"{v} seconds", v) for v in (2, 3, 5, 8, 12)],
                lambda v: (self.s.update(lyric_hold=v), self.save()))

        choices("Size", "size", [(f"{round(v * 100)}%", v) for v in (.5, .65, .8, 1.0, 1.25, 1.5)],
                self.resize)

        def gain(v):
            self.set_tuning("GAIN", v)
        choices("Ring sensitivity", "gain",
                [("Low", 0.6), ("Normal", 1.0), ("High", 1.8), ("Very high", 3.0)], gain)
        menu.append(Gtk.SeparatorMenuItem())
        item(menu, "Quit", self.quit)
        menu.show_all()
        return menu

    def library_changed(self):
        """The song list was rebuilt (rescan, new folder): refresh windows that show it."""
        if self.picker is not None:
            self.picker.fill()

    # ---- tag index: real names and album order before anything plays ----
    def start_tag_scan(self):
        """(Re)scan the library's tags in the background; cached files are skipped."""
        if not self.player.tracks:
            return
        if self.tag_scanner is None:
            self.tag_scanner = pleione_tags.Scanner(self.s["folder"], self.tag_cache,
                                                    on_update=self.tag_updated,
                                                    on_done=self.tags_scanned)
        else:
            self.tag_scanner.folder = self.s["folder"]
            self.tag_scanner.on_done = self.tags_scanned
        self.tag_scanner.start(self.player.tracks)

    def tag_updated(self, path, entry):
        if self.picker is not None:
            self.picker.refresh_row(path)
        if self.player.tracks and self.player.tracks[self.player.index] == path:
            self.player.apply_meta()        # embedded lyrics/album become available after the scan

    def tags_scanned(self, changed):
        pleione_tags.save_cache(TAG_CACHE, self.tag_cache)
        if changed:
            self.resort_tracks()

    def resort_tracks(self):
        """The scan learned disc/track numbers: re-sort into real album order,
        keeping the current song and the played history in place."""
        p = self.player
        if not p.tracks:
            return
        old = list(p.tracks)
        new = scan(p.s["folder"], self.tag_cache)
        if new == old:
            return
        current = old[p.index]
        p.tracks = new
        p.index = new.index(current) if current in new else 0
        p.order.resequence(old, new)
        if p.on_library:
            p.on_library()

    # ---- getting the widget back (hotkey, MPRIS Raise, launcher click) ----
    def present_main(self):
        """Raise the widget above other windows. It lives keep_below and off the taskbar,
        so flip keep_below off first; it stays off while the widget is up front."""
        self.raised = True
        self.win.set_keep_below(False)
        self.win.present()
        gdk_window = self.win.get_window()
        if gdk_window:
            gdk_window.raise_()

    def send_back(self):
        self.raised = False
        self.win.set_keep_below(True)

    def toggle_present(self):
        """The hotkey/tray command: front and back again."""
        if self.raised:
            self.send_back()
        else:
            self.present_main()

    def find_song(self):
        if self.picker is None:
            self.picker = pleione_picker.Picker(self)
        self.picker.present()

    def show_log(self):
        """Open the detailed GStreamer log in the user's default text viewer."""
        path = pleione_gst.log_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if not os.path.exists(path):
                open(path, "a", encoding="utf-8").close()
            Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(path, None), None)
        except (OSError, GLib.Error) as error:
            print(f"Could not open the playback log: {error}", file=sys.stderr)

    def show_folder(self):
        try:
            Gio.AppInfo.launch_default_for_uri(GLib.filename_to_uri(self.s["folder"], None), None)
        except GLib.Error as error:
            print(f"Could not open the folder: {error.message}", file=sys.stderr)

    def edit(self):
        if self.editor is None:
            self.editor = pleione_editor.Editor(self)
        self.editor.present()

    def resize(self, k):
        """Change size while the circle stays where it is."""
        old = self.s["size"]
        x, y = self.win.get_position()
        self.s["size"], self.s["moved"] = k, True
        self.win.set_size_request(round(W * k), round(H * k))
        self.win.resize(round(W * k), round(H * k))
        self.win.move(round(x + CX * (old - k)), round(y + CY * (old - k)))

    def rescan(self):
        if self.editor:
            self.editor.save_if_changed()
        self.player.load_folder(self.s["folder"])
        self.start_tag_scan()
        if self.editor:
            self.editor.fill()

    def show_menu(self, event):
        self.menu = self.make_menu()
        self.menu.connect("deactivate", lambda *_: setattr(self, "menu", None))
        self.menu.popup_at_pointer(event)

    def pick_folder(self):
        if self.editor:                             # use the editor's folder button instead
            return self.editor.present()
        dialog = Gtk.FileChooserDialog(title="Choose your music folder",
                                       action=Gtk.FileChooserAction.SELECT_FOLDER)
        dialog.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Use folder", Gtk.ResponseType.OK)
        dialog.set_current_folder(self.s["folder"])
        if dialog.run() == Gtk.ResponseType.OK:
            self.change_folder(dialog.get_filename())
        dialog.destroy()

    def save(self):
        if self.s.pop("moved", False):
            self.s["position"] = list(self.win.get_position())
        self.s["theme"] = dict(self.manual_theme)
        self.s["theme_overrides"] = sorted(self.theme_overrides)
        p = self.player
        if p.tracks:
            self.s["last_track"] = os.path.relpath(p.tracks[p.index], self.s["folder"])
            pos, length = p.position(), p.duration()
            self.s["last_pos"] = round(pos, 1) if length and 3 < pos < length - 5 else 0.0
        try:
            os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
            with open(CONFIG + ".tmp", "w") as f:        # write, then swap: a crash can't half-write it
                json.dump(self.s, f, indent=2)
            os.replace(CONFIG + ".tmp", CONFIG)
        except OSError as error:
            print(f"Could not save settings: {error}", file=sys.stderr)

    def quit(self, force=False):
        """Shut down. `force` (SIGTERM/SIGINT/SIGHUP path) never refuses: if the
        editor cannot save (broken pleione.json, user said no), its current state
        is written to a draft instead, so logout never stalls."""
        if self.quitting:
            return
        if self.editor and not self.editor.save_if_changed(force=force):
            return self.editor.present()
        self.quitting = True
        self.save()
        if self.mpris:
            self.mpris.close()
        self.player.bin.set_state(Gst.State.NULL)
        if self.frame_source is not None:
            GLib.source_remove(self.frame_source)
            self.frame_source = None
        if self.audio:
            self.audio.close()
        application = self.win.get_application()
        if application:
            application.quit()
        else:
            Gtk.main_quit()


class PleioneApplication(Gtk.Application):
    """One instance only: a second launch hands its command line to the running
    player (--toggle, --next, --play-pause, --quit, or files/folders to play)."""

    def __init__(self):
        super().__init__(application_id="org.pleione.player",
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.holder = App()
        self.add_window(self.holder.win)

    def do_activate(self):
        self.holder.present_main()      # a launcher click raises the widget

    def do_command_line(self, cmdline):
        args = cmdline.get_arguments()[1:]
        if not args:
            self.activate()
            return 0
        for arg in args:
            self.handle_arg(arg)
        return 0

    def handle_arg(self, arg):
        app, p = self.holder, self.holder.player
        if arg == "--toggle":
            app.toggle_present()
        elif arg == "--next":
            p.next()
        elif arg == "--previous":
            p.previous()
        elif arg == "--play-pause":
            p.toggle()
        elif arg == "--raise":
            app.present_main()
        elif arg == "--quit":
            GLib.idle_add(lambda: (app.quit(), False)[1])
        elif os.path.isdir(arg):
            p.load_folder(os.path.abspath(arg))
            app.start_tag_scan()
            app.save()
        elif os.path.isfile(arg):
            self.play_file(os.path.abspath(arg))
        else:
            print(f"Pleione: unknown argument {arg!r}", file=sys.stderr)

    def play_file(self, path):
        """Open-with / drag-and-drop: make sure the song's folder is loaded, then play it."""
        p = self.holder.player
        if path not in p.tracks:
            p.load_folder(os.path.dirname(path))
            self.holder.start_tag_scan()
        if path in p.tracks:
            p.play_index(p.tracks.index(path))


def main():
    application = PleioneApplication()

    def stop():
        application.holder.quit(force=True)   # a signal never waits on a dialog
        return True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):   # TERM/HUP: logout, shutdown
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, stop)
    application.run(sys.argv)


if __name__ == "__main__":
    main()
