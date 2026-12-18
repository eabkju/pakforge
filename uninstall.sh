#!/bin/sh
# Remove PakForge itself. Apps installed with PakForge are kept;
# remove them from the Installed page or with `pakforge uninstall` before running this.
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run as root: sudo ./uninstall.sh" >&2
    exit 1
fi

rm -rf /usr/lib/pakforge /usr/share/doc/pakforge
rm -f /usr/bin/pakforge \
    /usr/share/applications/io.github.eabkju.PakForge.desktop \
    /usr/share/metainfo/io.github.eabkju.PakForge.metainfo.xml \
    /usr/share/mime/packages/pakforge.xml \
    /usr/share/polkit-1/actions/io.github.eabkju.PakForge.policy \
    /usr/share/icons/hicolor/scalable/apps/io.github.eabkju.PakForge.svg

if command -v update-mime-database >/dev/null 2>&1; then
    update-mime-database /usr/share/mime >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi

echo "PakForge uninstalled."
echo "Apps installed with PakForge and their manifests in /var/lib/pakforge / ~/.local/share/pakforge are kept."
