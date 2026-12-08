# Pleione: road to "feels finished"

The goal is a dependable, polished GTK desktop music player. The current scope
prioritises playback reliability, lyric safety, and desktop integration. Distro
packaging, Wayland support, and accessibility work are not current goals.

Some original findings refer to the alpha reviewed on 2026-12-06.
Effort: **S** under an hour, **M** an evening, **L** a weekend.
Tags: `[ran]` = reproduced by running the code, `[read]` = found by reading it.

---

## P0: fix first (these bite in daily use)

### Getting it back
- [x] **Summon / toggle when covered** `[read]` **M**
  The alpha window used `keep_below` and was hidden from the taskbar. Once a window covers it, only media keys remain.
  *Fix:* add a tray icon (StatusNotifier) or a `pleione --toggle` command bound to a hotkey; make MPRIS `Raise` actually present the window.
- [x] **Single instance** `[read]` **M**
  Launching twice makes two players sharing one config; the second silently loses media keys .
  *Fix:* move `App` onto `Gtk.Application` with an application id. Gives single instance, `--toggle/--next/--quit`, and file arguments in one change.

### Library
- [x] **Album order is scrambled** `[ran]` **S**
  `scan()` sorts by file name only , so two albums interleave: A/01, B/01, B/02, A/02.
  *Fix:* sort by `(folder, disc, track, name)` at minimum.
- [x] **Track number stays in the title** `[ran]` **S**
  `01 - Song.mp3` displays as "01 - Song" because the filename parser returned the uncleaned stem instead of the cleaned title.
  *Fix:* `return clean, "Unknown artist"`.
- [x] **Read tags up front, not after playback starts** `[read]` **M-L**
  Titles/artists only arrive via GStreamer TAG messages once a song plays, and Find searches file names only. Names change mid-use and search misses tagged songs.
  *Fix:* background scan with `GstPbutils.Discoverer` (or mutagen), cached by path + mtime; use it in the picker and for sorting.

### Never lose data
- [x] **Validate config on load** `[read]` **S**
  `self.s.update(saved)`  trusts everything. `"volume": "loud"` crashes startup in `clamp()`; same for `size`.
  *Fix:* per-key type/range check against defaults; on failure rename to `config.json.bad` and start clean. Add `config_version`.
- [x] **Lyrics: stop overwriting good data** `[read]` **S**
  If `pleione.json` is broken, saving moves it to `.bak` and writes a file with only the edited song . Next broken save clobbers the `.bak`.
  *Fix:* refuse to save, show the parse error with line number, offer "open file". Keep rotating timestamped backups.
- [x] **Autosave editor drafts** `[read]` **S**
  A crash mid-timing loses the session. Write a draft to `~/.local/share/pleione/drafts/` every ~30 s, offer restore on next open.
- [x] **Lyrics storage location** `[read]` **M**
  Everything lives in `pleione.json` inside the music folder: breaks on read-only folders, orphaned on rename.
  *Fix:* write a per-song `.lrc` next to the audio; fall back to `~/.local/share/pleione/` when not writable.
- [x] **Never refuse SIGTERM** `[read]` **S**
  If the editor can't save, `quit()` bails and the signal handler stays armed, so logout stalls. Save a draft instead and exit.

### Controls that misbehave
- [x] **Shift+scroll seeks 5 s per event** `[read]` **S**
  Touchpads/hi-res wheels fire dozens per swipe .
  ```python
  self._acc += dy
  if abs(self._acc) >= 1:
      self.player.seek_by(5 * (1 if self._acc > 0 else -1))
      self._acc = 0
  ```
- [x] **Find window plays the wrong song after Rescan** `[read]` **S**
  Rows hold stale indices. Rebuild or close the picker on rescan.
- [x] **Shuffle history** `[read]` **M**
  Songs picked via Find/Previous stay in the "play once" bag, and Previous then Next picks a new random song instead of returning.
  *Fix:* one play-order list with a cursor (browser back/forward model); shuffle regenerates only the unplayed remainder.

---

## P1: polish (what makes it feel finished)

### Playback
- [x] **Gapless playback** `[read]` **M**
  Done via `about-to-finish` + a STREAM_START hand-over (Settings > General > Gapless playback to turn off). **Written but not yet run against real audio**: listen across an album, a live album, repeat-one and shuffle before trusting it. Manual Next/Previous/Find still cut in directly, by design.
- [x] **ReplayGain / loudness normalisation** **M**
  `audio-filter` is already used by `scaletempo`, so wrap `rgvolume` + `scaletempo` in a small `Gst.Bin`.
- [x] **More formats** **S**
  Add `.wma .aiff .aif .wv .ape .mka .m4b` to `TYPES` (player.py:85). Some need gst-libav.
- [x] **Show real errors** `[read]` **S**
  "Can't play these files / See the terminal" (player.py:934) helps nobody launching from a menu. Log to `~/.local/state/pleione/log` and surface the actual GStreamer cause (e.g. missing plugin).

### Lyrics
- [x] **LRC encodings** `[read]` **S**
  Done: UTF-8/UTF-16 first, then Windows-1252, with a stderr note. No auto-guessing for Chinese/Japanese/Korean (a detector was wrong more often on short files): set `"lrc_encoding": "gbk"` (or `shift_jis`, `cp949`) in the config for those.
- [x] **More timestamp formats** `[ran]` **S**
  `[00:12:30]` and `[1:02:03.00]` are silently dropped by the parser. Accept both.
- [x] **Match lyrics files more loosely** **S**
  Only `same-name.lrc` is found. Also try `Artist - Title.lrc` and a `lyrics/` subfolder.
- [x] **Read embedded lyrics tags** **M**
  The tag index now caches embedded `lyrics` strings and displays them when they contain LRC/enhanced-LRC timestamps. Unsynchronised text is deliberately not assigned invented timings.

### Performance
- [x] **Cheaper ring** `[ran]` **S**
  Ring draw is ~15 ms/frame at default settings with all bars lit (~7 ms with a realistic spectrum) in my sandbox; lava blobs are only 0.5-2.2 ms. A vectorised rewrite gave **no** gain (the cost is cairo rasterising ~1000 AA quads); `cr.set_antialias(cairo.ANTIALIAS_FAST)` **halved** it.
- [ ] **Don't draw when hidden** `[read]` **M**
  Code now suppresses redraws when GDK reports `FULLY_OBSCURED`, slows the timer to 100 ms while covered, and uses ~30 fps when visible but idle. Still verify `visibility-notify-event` under the target compositor before checking this off.
- [x] **Warn on heavy settings** **S**
  `BARS x ROUNDS` at 256 x 12 costs ~54 ms/frame. Show a warning in Settings or cap it.

### Ring latency (RTR = the ring reacting to desktop audio)
The ring listens to a copy of all desktop output via `parec` (ring.py:178), so it can only react *after* the sound exists. Adding up the constants gives roughly 55-65 ms (estimate, not measured): `--latency-msec=30` + a 512-sample chunk (~12 ms) + Hann window centre (~6 ms) + frame timer/compositing (~8-16 ms). Two separate fixes, because the two audio sources are different problems:

- [ ] **Measure first** **S**
  Play a click track, screen-record the widget with OBS, count frames between the click and the ring flash. Do it before and after each change below. A wired USB device typically adds little; what is left is the sink buffer (PipeWire/PulseAudio, typically tens of ms), which makes the ring run early, while the capture path makes it run late. The two partly cancel, so measure rather than guess.
- [ ] **Pre-analysed ring for Pleione's own audio (read-ahead)** **M-L**
  Pleione knows which file it is playing, so it does not need to eavesdrop. A background GStreamer pipeline (appsink into numpy, not the playback one) decodes the track ahead of the playhead, runs the existing `spectrum_of()` per frame, and caches a few MB per song (4 min at 60 fps x 200 bars as uint8 is about 3 MB). The ring looks up `position + offset_ms` instead of reading a capture, so the delay drops from ~60 ms to about one frame.
  - Windowed like a video preload: stay ~30 s ahead of the playhead, restart analysis from the new position after a seek outside the analysed region.
  - Pre-analyse `next_index()` while the current song ends, so gapless advances start with data ready.
  - First ~0.2-0.3 s after a manual jump has no data yet: fade in, or briefly fall back to live capture.
  - Offset setting in ms, **negative allowed** (lets the ring lead the beat, or compensate for the sink buffer). Live capture can never do this.
  - Setting: **Ring source = Pleione (in sync) / Desktop (RTR)**, default Pleione. Keep the `parec` path as the Desktop option.
  - Needs testing against real audio (decode + seek handling is the risky part).
- [ ] **Lower the latency of the Desktop (RTR) path** **S-M**
  Read-ahead cannot help here: other apps' audio is not known in advance, so only the buffers can shrink.
  - Lower `--latency-msec` from 30 to ~10-15; test for crackle or dropouts under load and keep it a setting.
  - Sliding-window FFT: read small chunks (~128 samples, ~3 ms) into a rolling 512-sample buffer and analyse on every hop, instead of waiting for a full 512 chunk. Keeps the same frequency resolution, saves ~9 ms.
  - Drive drawing from the frame clock (`add_tick_callback`) instead of `GLib.timeout_add(FRAME_MS)` so frames line up with the compositor.
  - Rough target: about half the current delay (estimate; confirm with the measurement above).
  - **Desktop-mode offset can only delay**, never advance (hold frames in a short queue). That is the right direction wherever the ring runs ahead of the sound (large sink buffer, or Bluetooth if I ever use it); on wired USB it may matter little.

### Desktop integration
- [x] **MPRIS completeness** `[read]` **S**
  Add `mpris:artUrl` and `xesam:album` (cover art in panels), emit `Seeked`, make `Stop` really stop.
- [x] **Open with / drag-and-drop** `[read]` **M**
  `main()` takes no arguments (player.py:2357). Double-clicking a file in Thunar does nothing. Falls out of the `Gtk.Application` change; add drop-on-circle too.
- [x] **Save settings on change** `[read]` **S**
  Menu toggles (shuffle, repeat) wait for the 45 s autosave; a hard kill loses them.

---

## P2: taste and UX

- [ ] **Click behaviour option**: click = play/pause, double-click or hover = open bar. Currently the first click opens, the second plays.
- [ ] **Settings presets**: Calm / Default / Club / Minimal, sliders with live preview, an "Advanced" tab for the rest, and a global "Reset all". Rename jargon (`KIAI_OFF` shows as "Bar height multiplier", "Bass threshold" etc.).
- [ ] **Editor layout**: about 25 buttons in five rows at 860 px. Group into Basic / Timing / Advanced, add a visible shortcut cheat-sheet. Add an off switch for the combo meter.
- [ ] **Menu**: split into Library and Playback submenus.
- [ ] **Bar auto-close rule**: it never auto-closes when a song has lyrics (`tick()`). Probably intentional; consider making it a visible setting.
- [ ] **Ring source option** (stretch): GStreamer `spectrum` element inside Pleione's own pipeline (no `parec`, only Pleione's audio, in sync), with system capture kept as a mode. Right now the ring also reacts to other apps, and lowering Pleione's volume shrinks it.
- [ ] **Tooltips** on the custom-drawn buttons via `query-tooltip`.

---

## Housekeeping

- [x] Short **README** in the folder: dependencies (`python3-gi`, `python3-cairo`, `python3-numpy`, GStreamer plugins good/bad/libav, `pulseaudio-utils` or `pipewire-pulse`), how to run, what the config and `pleione.json` contain, and "the ring listens to output audio, not the microphone".
- [ ] **`pleione.desktop`** launcher + icon, and an autostart entry.
- [ ] Turn the folder into a package (`pleione/__main__.py`) so imports stop depending on the working directory.
- [x] **Tests** for the pure functions (`from_filename`, `scan`, lyric `parse`, `from_lrc`/`to_lrc`). Cheapest safety net, and the parser findings above came from exactly this.
- [ ] `pyflakes` in a pre-commit hook; keep the repo in git.
- [ ] 8-hour soak test (CPU and memory) and a 20k-track library test before calling it done.

---

## Current non-goals

Distro packaging (.deb/AppImage/Flatpak), Wayland support, screen-reader/keyboard accessibility, multi-distro install testing, The **no-compositor fallback** is deferred: without compositing, the widget may show an opaque 890x300 box (original finding in `pleione_player.py`).

---

## Suggested development order

1. **One evening of quick wins (all S):** filename fix, scan sort, config validation, scroll accumulator, picker stale rows, LRC encodings + timestamp formats, `ANTIALIAS_FAST`.
2. **Then `Gtk.Application`:** unlocks single instance, toggle command, open-with, tray.
3. **Then the library/tag index:** unlocks real sorting, search, MPRIS art, embedded lyrics.
4. **Then lyrics storage + drafts + backups.**
5. **Then gapless (done), ReplayGain, shuffle history.**
5b. **Ring latency:** measure, then the cheap RTR buffer reductions, then the pre-analysed ring with the source switch.
6. **Then P2 taste items.**

## Definition of done

- [ ] A bad config, a broken `pleione.json`, or an undecodable `.lrc` never crashes or loses data.
- [ ] I can always get the player back within one keystroke.
- [ ] Albums play in order, with the right names, from the first second.
- [ ] Idle CPU use is negligible while covered or paused.
- [ ] One week of daily use without recurring usability regressions.
