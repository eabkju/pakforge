#!/bin/sh
# Install PakForge system-wide on Debian (trixie or newer).
# Usage: sudo ./install.sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run as root: sudo ./install.sh" >&2
    exit 1
fi

DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

if [ "${PAKFORGE_SKIP_DEPS:-0}" != "1" ] && command -v apt-get >/dev/null 2>&1; then
    echo "Ensuring runtime dependencies are installed (set PAKFORGE_SKIP_DEPS=1 to skip)…"
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 pkexec \
        desktop-file-utils shared-mime-info >/dev/null
fi

install -d /usr/lib/pakforge/pakforge
install -m 644 "$DIR"/src/pakforge/*.py /usr/lib/pakforge/pakforge/
install -m 755 "$DIR"/packaging/pakforge-launcher /usr/bin/pakforge

install -d /usr/share/applications /usr/share/metainfo /usr/share/mime/packages \
    /usr/share/polkit-1/actions /usr/share/icons/hicolor/scalable/apps \
    /usr/share/doc/pakforge
install -m 644 "$DIR"/data/io.github.eabkju.PakForge.desktop /usr/share/applications/
install -m 644 "$DIR"/data/io.github.eabkju.PakForge.metainfo.xml /usr/share/metainfo/
install -m 644 "$DIR"/data/io.github.eabkju.PakForge.policy /usr/share/polkit-1/actions/
install -m 644 "$DIR"/data/mime/pakforge.xml /usr/share/mime/packages/
install -m 644 "$DIR"/data/icons/hicolor/scalable/apps/io.github.eabkju.PakForge.svg \
    /usr/share/icons/hicolor/scalable/apps/
install -m 644 "$DIR"/README.md "$DIR"/LICENSE /usr/share/doc/pakforge/

if command -v update-mime-database >/dev/null 2>&1; then
    update-mime-database /usr/share/mime >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi

echo "PakForge installed."
echo "  Launch it from your application menu, or run:  pakforge"
echo "  Open a package directly with:                  pakforge /path/to/package.deb"
