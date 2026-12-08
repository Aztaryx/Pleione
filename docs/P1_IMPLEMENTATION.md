# Pleione P1 implementation notes

Implemented in this pass:

- ReplayGain track/album mode, pre-amp and fallback gain using `rgvolume` + `rglimiter` + `scaletempo`. The filter is rebuilt only when the feature is enabled/disabled; gain controls update the live `rgvolume` element. When `rgvolume` is missing, the setting is disabled and the playback log records why.
- Added `.wma`, `.aiff`, `.aif`, `.wv`, `.ape`, `.mka`, and `.m4b` to the library scanner. The AIFF demuxer preference workaround is applied when both relevant plugins are present.
- GStreamer errors are converted to a short on-widget explanation and full error/debug details are written to `~/.local/state/pleione/log`. The context menu now has **Open playback log...**.
- Lyrics lookup tries the audio basename, `Artist - Title`, and matching names under a sibling `lyrics/` folder. Embedded `lyrics` tags are cached by the tag scanner; only content with LRC/enhanced-LRC timestamps is displayed.
- MPRIS metadata includes album and a cached artwork URL; seeking emits `Seeked`; `Stop` moves the pipeline to `NULL` while preserving the selected track and duration.
- GTK drag-and-drop accepts audio files and folders. Existing `Gtk.Application` command-line/open-with support was retained.
- Shuffle/repeat/keep-open and loudness controls save immediately. Heavy ring configurations show an estimated frame-cost warning in Settings.
- Covered redraws are suppressed when GDK reports `FULLY_OBSCURED`; the timer backs off while covered and runs at about 30 fps when visible but idle. This remains unchecked in the TODO until verified under the target compositor.

## Verification

Passed in this container:

- `python3 -m py_compile *.py`
- `python3 test_beats.py`
- `python3 test_scan_sort.py`
- `python3 test_player_order.py`
- `python3 test_p1.py`
- `python3 test_pleione_p0.py` (run as an unprivileged user so the read-only-folder fallback test is meaningful)

Not run here: `test_gst.py` and all real playback / MPRIS / GUI / compositor checks. This environment has no PyGObject (`gi`) or GStreamer installation. Run `python3 test_gst.py` on the target Linux desktop with PyGObject, GStreamer, `numpy`, and `ffmpeg` installed. Then listen through a normal album and live album, repeat-one, shuffle, ReplayGain track/album transitions, and verify DnD/MPRIS/visibility.

## Deliberately not changed without measurement

The three ring-latency items remain open: measure the click-to-ring delay first, then adjust the desktop-capture buffers; pre-analysed read-ahead for Pleione's own audio is a separate pipeline and needs real seek/decode testing. This container has no running desktop audio sink or OBS session, so inventing a latency number or changing the 30 ms capture default would contradict the TODO's measure-first instruction.
