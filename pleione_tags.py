"""Tag index: song names from the files' own tags, before anything plays.

Titles and artists used to arrive only via GStreamer TAG messages once a song
started playing, so the library showed file-name guesses and Find could not see
tagged songs. This module scans in the background with GstPbutils.Discoverer and
caches the result by absolute path + file mtime in a JSON file, so a rescan of
an unchanged library costs nothing.

The cache helpers at the top are pure (no GTK/GStreamer import) so they can
be tested on their own; the Scanner below needs GstPbutils.
"""
import json
import os
import sys

try:
    import gi
    gi.require_version("Gst", "1.0")
    gi.require_version("GstPbutils", "1.0")
    from gi.repository import GLib, Gst, GstPbutils
except (ImportError, ValueError):
    GLib = Gst = GstPbutils = None

FIELDS = ("title", "artist", "album", "disc", "track", "lyrics")


def load_cache(path):
    """-> {absolute path: {title, artist, album, disc, track, mtime}}; missing/broken file -> {}."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("the file must hold one { ... } object")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        print(f"Ignoring the tag cache: {error}", file=sys.stderr)
        return {}
    good = {}
    for key, entry in data.items():
        if isinstance(key, str) and isinstance(entry, dict) \
                and isinstance(entry.get("mtime"), (int, float)):
            # Preserve absent keys in older caches; callers use .get() for optional tags.
            good[key] = {name: entry[name] for name in FIELDS if name in entry} | {"mtime": entry["mtime"]}
    return good


def save_cache(path, cache):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=1, ensure_ascii=False)
        os.replace(path + ".tmp", path)
    except OSError as error:
        print(f"Could not save the tag cache: {error}", file=sys.stderr)


def fresh_entry(cache, path, mtime):
    """The cached tags for `path`, or None if missing or the file changed since."""
    entry = cache.get(path)
    if entry and entry.get("mtime") == mtime:
        return entry
    return None


class Scanner:
    """Background tag reader. start() queues paths and feeds them to one
    GstPbutils.Discoverer; on_update fires for every song read, on_done once at
    the end. Safe to start again any time: files already cached (same mtime)
    are skipped."""

    def __init__(self, folder, cache, on_update=None, on_done=None):
        self.folder, self.cache = folder, cache
        self.on_update, self.on_done = on_update, on_done
        self.pending, self.discoverer = [], None
        self.active = False
        if GstPbutils is not None:
            try:
                self.discoverer = GstPbutils.Discoverer.new(8 * Gst.SECOND)
                self.discoverer.connect("discovered", self.on_discovered)
                self.discoverer.connect("finished", self.on_finished)
                self.discoverer.start()
            except Exception as error:
                print(f"Tag scanning is off: {error}", file=sys.stderr)
                self.discoverer = None

    def start(self, paths):
        if self.discoverer is None:
            if self.on_done:
                self.on_done(False)
            return
        self.pending = []
        for path in paths:
            try:
                mtime = os.path.getmtime(path)
            except OSError:
                continue
            if fresh_entry(self.cache, path, mtime):
                continue
            self.pending.append((path, os.path.relpath(path, self.folder), mtime))
        if self.pending:
            self.active = True
            for path, _relative, _mtime in self.pending:
                self.discoverer.discover_uri_async(Gst.filename_to_uri(path))
        elif self.on_done:
            self.on_done(False)

    def on_discovered(self, _discoverer, info, error):
        try:
            uri = info.get_uri()
            path = Gst.uri_get_location(uri) if uri else None
        except Exception:
            return
        match = next((item for item in self.pending if item[0] == path), None)
        if match is None:
            return
        path, _relative, mtime = match
        entry = {"title": None, "artist": None, "album": None, "disc": None, "track": None,
                 "lyrics": None}
        if error is None:
            try:
                tags = info.get_tags()
                for name in ("title", "artist", "album", "lyrics"):
                    try:
                        ok, value = tags.get_string(name)
                    except Exception:
                        ok, value = False, None
                    if ok:
                        entry[name] = value
                for name, tag in (("disc", "album-disc-number"), ("disc", "disc-number"),
                                  ("track", "track-number")):
                    ok, value = tags.get_uint(tag)
                    if ok and entry[name] is None:
                        entry[name] = value
            except Exception:
                pass
        entry["mtime"] = mtime
        # The cache and the UI callbacks live on the main thread; the discoverer
        # signals arrive on its own thread.
        GLib.idle_add(lambda: (self._store(path, entry), False)[1])

    def _store(self, path, entry):
        self.cache[path] = entry
        if self.on_update:
            self.on_update(path, entry)

    def on_finished(self, *_):
        self.active = False
        try:
            self.discoverer.stop()
            self.discoverer.start()                 # ready for the next rescan
        except Exception:
            pass
        if self.on_done:
            GLib.idle_add(lambda: (self.on_done(True), False)[1])
