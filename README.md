# Pleione

<p align="center"><img src="assets/pleione-icon.svg" width="128" alt="Pleione logo"></p>

Pleione is a compact GTK 3 desktop music player for Linux, built around a small circular player and an expandable playback bar. It includes a lyric editor, a desktop-audio visualizer, library scanning, MPRIS media-key integration, and optional ReplayGain loudness normalisation.

> **Development status:** pre-release alpha. The P1 code changes have passed the headless regression checks listed below, but live GStreamer playback, MPRIS, drag-and-drop, and compositor behaviour still need verification on a real desktop. See [the P1 implementation notes](docs/P1_IMPLEMENTATION.md), [roadmap](docs/ROADMAP.md), and [first public release checklist](RELEASE_CHECKLIST.md).

## Features

- GTK 3 player with a compact circular interface and expandable controls.
- Audio library scanning with filename and tag-based track information.
- Gapless playback, shuffle history, repeat modes, and pitch-preserving tempo adjustment.
- Optional ReplayGain track/album normalisation, when the required GStreamer elements are installed.
- LRC lyrics display and editing, sidecar lyrics, embedded timed lyrics, and recoverable editor drafts.
- Optional desktop-audio visualizer that listens to the system's output monitor, not the microphone.
- MPRIS media controls and opening audio files or folders from the command line.

## Platform and scope

The current implementation targets a Linux desktop session with GTK 3 and a compositing X11 window manager. Wayland support, distro packages, and accessibility work are not currently included. The ring visualizer can capture system output through PulseAudio's monitor interface; it is not a microphone visualizer. Capture is off by default and can be enabled in Settings under Playback. PipeWire users need a PulseAudio-compatible service and the `parec` utility.

The project is currently a flat source tree, not an installable Python package. Keep the Python modules together and launch the player from this directory.

## Dependencies

The application requires:

- Python 3.9 or newer.
- PyGObject with GTK 3 and GStreamer introspection bindings.
- Pycairo and NumPy.
- GStreamer 1.x with the base, good, bad, ugly, and libav plugin sets for broad format support.
- `parec` for desktop-audio visualisation; `pactl` is used to follow default-output changes when available.

On Debian or Ubuntu, the following packages provide the usual runtime dependencies:

```sh
sudo apt install \
  python3 python3-gi python3-cairo python3-numpy \
  gir1.2-gtk-3.0 gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly \
  gstreamer1.0-libav pulseaudio-utils
```

Some codecs may need additional system packages or may not be available in your distribution's repositories. ReplayGain requires the GStreamer elements `rgvolume` and `rglimiter`; the player leaves ReplayGain unavailable when those elements are missing. The `ffmpeg` package is additionally needed to run all generated-audio checks in `test_gst.py`.

## Run

From the repository root:

```sh
python3 pleione_player.py
```

The first run uses the desktop Music folder when available. Choose or change the music folder from the player settings.

The single-instance command-line interface also accepts:

```sh
python3 pleione_player.py --toggle
python3 pleione_player.py --next
python3 pleione_player.py --previous
python3 pleione_player.py --play-pause
python3 pleione_player.py --raise
python3 pleione_player.py --quit
python3 pleione_player.py /path/to/song.flac
python3 pleione_player.py /path/to/album/
```

The standalone ring visualizer can be started separately:

```sh
python3 pleione_ring.py          # listen to desktop output
python3 pleione_ring.py --demo   # animated demo without audio capture
```

## Install as an app

To get a "Pleione" entry in your app menu, with the icon and right-click actions for play/pause, next, previous, show and quit:

```sh
./install.sh
```

This writes a `.desktop` file and icons under `~/.local/share` and needs no root. The player still runs from this folder, so if you move it, run `./install.sh` again from the new location. To remove the menu entry and icons:

```sh
./install.sh --uninstall
```

The menu entry also registers Pleione for common audio types, so it can be picked from a file manager's "Open with" list.

## User data

Pleione keeps application data outside the source tree:

- Settings: `${XDG_CONFIG_HOME:-~/.config}/pleione-player/config.json`
- Tag cache and lyric drafts: `${XDG_DATA_HOME:-~/.local/share}/pleione/`
- Playback log: `${XDG_STATE_HOME:-~/.local/state}/pleione/log`
- Song metadata: `pleione.json` in the selected music folder, where present.
- LRC files: normally alongside the audio file, with an application-data fallback when the folder is not writable.

Do not commit your personal music-folder `pleione.json`, lyric files, tag cache, drafts, or settings to this repository.

## Tests

The fast, headless regression checks do not require a running GTK desktop:

```sh
make test
```

Or run them individually:

```sh
python3 -m py_compile *.py
python3 test_beats.py
python3 test_scan_sort.py
python3 test_player_order.py
python3 test_pleione_p0.py
python3 test_p1.py
```

`test_gst.py` exercises real GStreamer pipelines and generated audio. Run it on a Linux system with PyGObject, GStreamer, the relevant plugins, NumPy, and `ffmpeg` installed:

```sh
python3 test_gst.py
```

The automated headless checks are not a substitute for listening tests. Before a tagged release, test ordinary albums, live albums, repeat-one, shuffle, gapless transitions, ReplayGain tag changes, file opening, drag-and-drop, MPRIS controls, and visibility behaviour on the target desktop.

## License

Pleione is released under the [MIT License](LICENSE). The adapted visualizer code in `pleione_ring.py` is also MIT and keeps its upstream osu! copyright notice; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
