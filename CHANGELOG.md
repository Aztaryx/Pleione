# Changelog

Changes are recorded here for tagged releases. Until the first public version is tagged, development changes are grouped under `Unreleased`.

## Unreleased

- Licensed the project under the MIT License; removed `LICENSE-STATUS.md` and updated the README, release checklist and third-party notices.
- Added the Pleione logo and icon set (`assets/`).
- Added `install.sh`, which installs a menu entry and icons for the current user (`--uninstall` removes them).
- Added optional ReplayGain track/album normalisation and settings.
- Expanded supported filename extensions and improved user-facing GStreamer playback errors.
- Added flexible LRC sidecar discovery and cached embedded timed lyrics.
- Completed MPRIS metadata, seek notifications, and stop behaviour.
- Added command-line file/folder opening, drag-and-drop, and immediate persistence for selected playback settings.
- Added regression checks and release documentation.
- Live GStreamer, MPRIS, GUI, and compositor verification remains outstanding; see [P1 implementation notes](docs/P1_IMPLEMENTATION.md).
