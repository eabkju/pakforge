#!/bin/sh
# End-to-end integration test for PakForge.
#
# Installs the dummy fixtures system-wide (needs sudo), checks that apps,
# icons, menu entries and manifests appear, then uninstalls everything.
# Run as a regular user with sudo available:
#     ./tests/integration.sh
set -eu

if [ "$(id -u)" -eq 0 ]; then
    echo "Run this as a regular user with sudo available, not as root." >&2
    exit 1
fi

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PAK="$ROOT/pakforge"
export PAKFORGE_BIN="$PAK"
FIX=$(mktemp -d /tmp/pakforge-integration.XXXXXX)

list_manifests() {
    python3 - "$FIX" "$1" <<'PY'
import json, os, subprocess, sys
fix, mode = sys.argv[1], sys.argv[2]
bin_path = os.environ["PAKFORGE_BIN"]
out = subprocess.run([bin_path, "list", "--json"], capture_output=True, text=True, check=False).stdout
try:
    data = json.loads(out)
except Exception:
    data = []
mine = [m for m in data if str(m.get("source", "")).startswith(fix)]
if mode == "cleanup":
    for m in mine:
        print(f'{m["scope"]} {m["id"]}')
elif mode == "verify":
    kinds = sorted(m["kind"] for m in mine)
    assert kinds == ["appimage", "deb", "script", "tarball", "tarball", "zip"], kinds
    user = [m for m in mine if m["scope"] == "user"]
    assert len(user) == 1 and user[0]["kind"] == "tarball", user
    print("manifests OK:", ", ".join(f'{m["id"]}({m["scope"]})' for m in mine))
elif mode == "paths":
    for m in mine:
        for key in ("root", "desktop", "icon"):
            if m.get(key):
                print(m[key])
        for binary in m.get("binaries") or []:
            print(binary)
elif mode == "empty":
    assert not mine, mine
    print("cleanup OK")
PY
}

cleanup() {
    list_manifests cleanup 2>/dev/null | while read -r scope id; do
        if [ -n "${scope:-}" ] && [ -n "${id:-}" ]; then
            if [ "$scope" = "user" ]; then
                "$PAK" uninstall --yes --user "$id" >/dev/null 2>&1 || true
            else
                "$PAK" uninstall --yes "$id" >/dev/null 2>&1 || true
            fi
        fi
    done
    rm -rf "$FIX"
}
trap cleanup EXIT INT TERM

python3 "$ROOT/tests/make_fixtures.py" "$FIX"

echo "== Installing system-wide fixtures"
"$PAK" install --yes \
    "$FIX/pakit-hello_1.0_all.deb" \
    "$FIX/PakitTar-1.0.tar.gz" \
    "$FIX/PakitZip-2.1.zip" \
    "$FIX/PakitApp-3.0.AppImage" \
    "$FIX/pakit-script-1.0.sh" >"$FIX/system.log" 2>&1

echo "== Installing user-scoped fixture"
"$PAK" install --user "$FIX/PakitTar-1.0.tar.gz" >"$FIX/user.log" 2>&1

check() {
    if [ ! -e "$1" ]; then
        echo "FAIL: missing $1" >&2
        exit 1
    fi
}

check /usr/bin/pakit-hello
check /usr/share/applications/pakit-hello.desktop
check /opt/pakit-tar/bin/pakit-tar
check /usr/local/bin/pakit-tar
check /usr/share/applications/pakit-tar.desktop
check /usr/share/icons/hicolor/256x256/apps/pakit-tar.png
check /opt/pakit-zip/pakit-zip
check /usr/local/bin/pakit-zip
check /usr/share/applications/pakit-zip.desktop
check /opt/pakit-app/AppRun
check /usr/local/bin/pakit-app
check /usr/share/applications/pakit-app.desktop
check /usr/share/icons/hicolor/256x256/apps/pakit-app.png
check /opt/pakit-script/pakit-script-1.0.sh
check "$HOME/.local/opt/pakit-tar/bin/pakit-tar"
check "$HOME/.local/bin/pakit-tar"
check "$HOME/.local/share/applications/pakit-tar.desktop"
check "$HOME/.local/share/icons/hicolor/256x256/apps/pakit-tar.png"

for entry in /usr/share/applications/pakit-*.desktop \
    "$HOME/.local/share/applications/pakit-tar.desktop"; do
    if command -v desktop-file-validate >/dev/null 2>&1; then
        desktop-file-validate "$entry"
    fi
done

[ "$(cat /tmp/pakit-script-marker/installed 2>/dev/null || true)" = "installed" ] || {
    echo "FAIL: installer script did not run" >&2
    exit 1
}
[ "$(/usr/local/bin/pakit-tar)" = "Pakit Tar works" ] || { echo "FAIL: pakit-tar command" >&2; exit 1; }
[ "$(/usr/local/bin/pakit-zip)" = "Pakit Zip works" ] || { echo "FAIL: pakit-zip command" >&2; exit 1; }
[ "$(/usr/local/bin/pakit-app)" = "Pakit App works" ] || { echo "FAIL: pakit-app command" >&2; exit 1; }

echo "== Checking manifests and scopes"
list_manifests verify

echo "== Uninstalling fixtures"
list_manifests cleanup >"$FIX/uninstall.list"
list_manifests paths >"$FIX/installed-paths.txt"
while read -r scope id; do
    [ -n "${scope:-}" ] || continue
    if [ "$scope" = "user" ]; then
        "$PAK" uninstall --yes --user "$id" >"$FIX/uninstall.log" 2>&1
    else
        "$PAK" uninstall --yes "$id" >"$FIX/uninstall.log" 2>&1
    fi
done < "$FIX/uninstall.list"

echo "== Checking cleanup"
while IFS= read -r path; do
    [ -n "$path" ] || continue
    if [ -e "$path" ] || [ -L "$path" ]; then
        echo "FAIL: leftover $path" >&2
        exit 1
    fi
done < "$FIX/installed-paths.txt"

list_manifests empty
echo "Integration test OK"
