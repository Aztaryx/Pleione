#!/bin/sh
# Install Pleione as a desktop app for the current user: menu entry plus icons.
# The player keeps running from this folder, so don't move or delete it afterwards
# (or re-run this script from the new location).
#
#   ./install.sh              install
#   ./install.sh --uninstall  remove the menu entry and icons
#
# Everything goes under ~/.local/share, nothing needs root.

set -eu

APPDIR=$(cd "$(dirname "$0")" && pwd)
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS="$DATA/applications"
ICONS="$DATA/icons/hicolor"
SIZES="16 32 48 64 128 256 512"

refresh_caches() {
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" 2>/dev/null || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$ICONS" 2>/dev/null || true
}

if [ "${1:-}" = "--uninstall" ]; then
    rm -f "$APPS/org.pleione.player.desktop" "$APPS/pleione.desktop"
    for s in $SIZES; do rm -f "$ICONS/${s}x${s}/apps/pleione.png"; done
    rm -f "$ICONS/scalable/apps/pleione.svg"
    refresh_caches
    echo "Removed Pleione's menu entry and icons."
    exit 0
fi

if [ ! -f "$APPDIR/pleione_player.py" ]; then
    echo "pleione_player.py not found next to install.sh ($APPDIR)." >&2
    exit 1
fi

# Paths with a double quote or backslash would break the Exec= line.
case "$APPDIR" in
    *\"*|*\\*) echo "Please move Pleione to a folder without quotes or backslashes in its path." >&2; exit 1 ;;
esac

mkdir -p "$APPS" "$ICONS/scalable/apps"
for s in $SIZES; do
    src="$APPDIR/assets/pleione-$s.png"
    [ -f "$src" ] || { echo "Missing $src" >&2; exit 1; }
    mkdir -p "$ICONS/${s}x${s}/apps"
    cp "$src" "$ICONS/${s}x${s}/apps/pleione.png"
done
cp "$APPDIR/assets/pleione-icon.svg" "$ICONS/scalable/apps/pleione.svg"

# '|' as the sed delimiter so slashes in the path are fine.
sed "s|@APPDIR@|$APPDIR|g" "$APPDIR/org.pleione.player.desktop.in" > "$APPS/org.pleione.player.desktop"
chmod 644 "$APPS/org.pleione.player.desktop"
rm -f "$APPS/pleione.desktop"   # name used by an earlier draft

if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$APPS/org.pleione.player.desktop" || echo "Warning: desktop-file-validate reported problems." >&2
fi
refresh_caches

echo "Installed. Look for \"Pleione\" in your app menu (it can take a moment to appear)."
echo "Launching from: $APPDIR"
