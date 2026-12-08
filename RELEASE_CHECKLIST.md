# First public release checklist

This tree is prepared for Git, but it is not yet a fully licensed or desktop-verified public release.

## Before making the repository public

- [ ] Choose a project-wide license and add its text as `LICENSE` (see `LICENSE-STATUS.md`).
- [ ] Confirm the right to publish all original source files and preserve third-party notices.
- [ ] Review the README's platform scope, dependencies, data locations, and feature descriptions.
- [ ] Check the staged diff for personal music metadata, lyric files, drafts, local configuration, logs, credentials, and private paths.

## Before creating a version tag

- [ ] Run `make test` as a normal unprivileged user.
- [ ] Run `python3 test_gst.py` on a machine with GStreamer, PyGObject, the relevant plugins, NumPy, and `ffmpeg`.
- [ ] Test actual playback: normal and live albums, gapless transitions, repeat-one, shuffle, and ReplayGain track/album changes.
- [ ] Test GUI launch, file opening, drag-and-drop, MPRIS media controls, and redraw/visibility behaviour on the supported desktop session.
- [ ] Update `CHANGELOG.md` with the version and known limitations, then create a Git tag.

The current implementation notes document which checks have and have not been completed: `docs/P1_IMPLEMENTATION.md`.
