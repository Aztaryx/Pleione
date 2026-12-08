# Contributing

Thanks for taking an interest in Pleione. The project is currently a small, flat Python source tree; keep the application modules together unless a packaging change is made deliberately and tested across all imports and launch paths.

## Before sending a change

- Keep changes focused and explain user-visible behaviour changes.
- Add or update a regression check when changing pure logic.
- Run `make test` and `python3 -m py_compile *.py`.
- For playback, tag discovery, lyrics, MPRIS, drag-and-drop, or visualizer changes, state which real desktop checks you ran and which remain unverified.
- Do not include personal music, configuration, cache, lyric drafts, playback logs, or private paths in commits.
- Preserve third-party notices and document any newly introduced dependencies or copied code.

## Reporting issues

Include your distribution, Python version, GTK and GStreamer versions, relevant installed GStreamer plugin sets, and the smallest reproducible example. Remove private file paths and personal metadata from logs before posting them.

For playback failures, attach the relevant excerpt from `~/.local/state/pleione/log` (or the path selected by `XDG_STATE_HOME`) after reviewing it for private information.
