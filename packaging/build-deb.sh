#!/bin/sh
# Build a Debian package for PakForge itself: dist/pakforge_<version>_all.deb
set -eu

DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VERSION=$("$DIR/pakforge" --version | awk '{print $2}')
ARCH=all
STAGE=$(mktemp -d /tmp/pakforge-deb.XXXXXX)
trap 'rm -rf "$STAGE"' EXIT

install -d "$STAGE/DEBIAN" \
    "$STAGE/usr/lib/pakforge/pakforge" \
    "$STAGE/usr/bin" \
    "$STAGE/usr/share/applications" \
    "$STAGE/usr/share/metainfo" \
    "$STAGE/usr/share/mime/packages" \
    "$STAGE/usr/share/polkit-1/actions" \
    "$STAGE/usr/share/icons/hicolor/scalable/apps" \
    "$STAGE/usr/share/doc/pakforge"

install -m 644 "$DIR"/src/pakforge/*.py "$STAGE/usr/lib/pakforge/pakforge/"
install -m 755 "$DIR"/packaging/pakforge-launcher "$STAGE/usr/bin/pakforge"
install -m 644 "$DIR"/data/io.github.eabkju.PakForge.desktop "$STAGE/usr/share/applications/"
install -m 644 "$DIR"/data/io.github.eabkju.PakForge.metainfo.xml "$STAGE/usr/share/metainfo/"
install -m 644 "$DIR"/data/io.github.eabkju.PakForge.policy "$STAGE/usr/share/polkit-1/actions/"
install -m 644 "$DIR"/data/mime/pakforge.xml "$STAGE/usr/share/mime/packages/"
install -m 644 "$DIR"/data/icons/hicolor/scalable/apps/io.github.eabkju.PakForge.svg \
    "$STAGE/usr/share/icons/hicolor/scalable/apps/"
install -m 644 "$DIR"/README.md "$DIR"/LICENSE "$STAGE/usr/share/doc/pakforge/"

SIZE=$(du -sk "$STAGE/usr" | cut -f1)
cat >"$STAGE/DEBIAN/control" <<EOF
Package: pakforge
Version: $VERSION
Section: admin
Priority: optional
Architecture: $ARCH
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, pkexec, desktop-file-utils, shared-mime-info
Recommends: zstd, unzip
Suggests: alien, flatpak, snapd, 7zip, unrar-free
Installed-Size: $SIZE
Maintainer: eabkju <eabkju@users.noreply.github.com>
Homepage: https://github.com/eabkju/pakforge
Description: desktop installer for .deb, AppImage, tar.gz and other Linux packages
 PakForge installs software package files from a graphical application or the
 command line, registers installed applications in the desktop application
 list, and can uninstall them again.
EOF

cat >"$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    if command -v update-mime-database >/dev/null 2>&1; then
        update-mime-database /usr/share/mime >/dev/null 2>&1 || true
    fi
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    fi
fi
exit 0
EOF

cat >"$STAGE/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
    if command -v update-mime-database >/dev/null 2>&1; then
        update-mime-database /usr/share/mime >/dev/null 2>&1 || true
    fi
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q /usr/share/applications || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
    fi
fi
exit 0
EOF
chmod 755 "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"

(
    cd "$STAGE"
    find usr -type f -exec md5sum {} + >DEBIAN/md5sums
)

mkdir -p "$DIR/dist"
TARGET="$DIR/dist/pakforge_${VERSION}_${ARCH}.deb"
dpkg-deb --build --root-owner-group "$STAGE" "$TARGET" >/dev/null
echo "Built $TARGET"
