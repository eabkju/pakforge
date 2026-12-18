#!/usr/bin/env python3
"""Create small dummy packages used by PakForge's integration tests.

Usage: python3 tests/make_fixtures.py <output-dir>
"""

from __future__ import annotations

import base64
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zipfile
import zlib
from pathlib import Path


def make_png(width: int = 32, height: int = 32) -> bytes:
    """Create a tiny valid RGBA PNG with a simple two-colour pattern."""
    rows = bytearray()
    for y in range(height):
        rows.append(0)  # filter type None
        for x in range(width):
            if (x // 8 + y // 8) % 2 == 0:
                rows += bytes((106, 92, 255, 255))
            else:
                rows += bytes((26, 169, 214, 255))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(rows), 9))
        + chunk(b"IEND", b"")
    )


def write_file(path: Path, content: str | bytes, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_bytes(content)
    if executable:
        path.chmod(0o755)


def desktop_entry(name: str, exec_line: str, icon: str, comment: str) -> str:
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={name}\n"
        f"Comment={comment}\n"
        f"Exec={exec_line}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Utility;\n"
    )


def make_deb(out: Path) -> Path:
    name = "pakit-hello"
    root = Path(tempfile.mkdtemp(prefix="pakit-deb-"))
    app = root / "pkg"
    control = app / "DEBIAN/control"
    write_file(
        control,
        "Package: pakit-hello\n"
        "Version: 1.0\n"
        "Section: utils\n"
        "Priority: optional\n"
        "Architecture: all\n"
        "Maintainer: PakForge Tests <tests@example.invalid>\n"
        "Description: PakForge test package\n"
        " A tiny package used to test installing .deb files.\n",
    )
    write_file(
        app / f"usr/bin/{name}",
        "#!/bin/sh\necho 'pakit-hello works'\n",
        executable=True,
    )
    write_file(
        app / f"usr/share/applications/{name}.desktop",
        desktop_entry("Pakit Hello", name, "utilities-terminal", "PakForge test package"),
    )
    target = out / f"{name}_1.0_all.deb"
    subprocess.run(
        ["dpkg-deb", "--build", "--root-owner-group", str(app), str(target)],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    shutil.rmtree(root)
    return target


def _add_tree_to_tar(tar: tarfile.TarFile, root: Path) -> None:
    for path in sorted(root.rglob("*")):
        arcname = str(Path(root.name) / path.relative_to(root))
        info = tar.gettarinfo(str(path), arcname=arcname)
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        if path.is_file():
            with open(path, "rb") as fh:
                tar.addfile(info, fh)
        else:
            tar.addfile(info)


def make_tarball(out: Path) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="pakit-tar-"))
    app = tmp / "PakitTar-1.0"
    write_file(
        app / "bin/pakit-tar",
        "#!/bin/sh\necho 'Pakit Tar works'\n",
        executable=True,
    )
    write_file(app / "pakit-tar.png", make_png())
    write_file(
        app / "pakit-tar.desktop",
        desktop_entry("Pakit Tar", "pakit-tar %U", "pakit-tar", "Test app from a tar archive"),
    )
    target = out / "PakitTar-1.0.tar.gz"
    with tarfile.open(target, "w:gz") as tar:
        _add_tree_to_tar(tar, app)
    shutil.rmtree(tmp)
    return target


def make_zip(out: Path) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="pakit-zip-"))
    app = tmp / "PakitZip-2.1"
    write_file(
        app / "pakit-zip",
        "#!/bin/sh\necho 'Pakit Zip works'\n",
        executable=True,
    )
    write_file(app / "pakit-zip.png", make_png())
    write_file(
        app / "pakit-zip.desktop",
        desktop_entry("Pakit Zip", "pakit-zip", "pakit-zip", "Test app from a zip archive"),
    )
    target = out / "PakitZip-2.1.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(app.rglob("*")):
            arcname = str(path.relative_to(tmp))
            if path.is_dir():
                zf.writestr(arcname + "/", "")
            else:
                info = zipfile.ZipInfo(arcname)
                info.external_attr = (path.stat().st_mode & 0xFFFF) << 16
                zf.writestr(info, path.read_bytes())
    shutil.rmtree(tmp)
    return target


APPIMAGE_MOCK = r"""#!/bin/sh
# Mock AppImage used by PakForge tests. Supports only --appimage-extract.
if [ "${1:-}" = "--appimage-extract" ]; then
    rm -rf squashfs-root
    mkdir -p squashfs-root/bin
    cat > squashfs-root/AppRun <<'RUN'
#!/bin/sh
echo "Pakit App works"
RUN
    chmod +x squashfs-root/AppRun
    cat > squashfs-root/pakit-app.desktop <<'DESK'
[Desktop Entry]
Type=Application
Name=Pakit App
Comment=Test app extracted from a mock AppImage
Exec=AppRun
Icon=pakit-app
Terminal=false
Categories=Utility;
DESK
    printf %s "__ICON_B64__" | base64 -d > squashfs-root/.DirIcon
    printf %s "__ICON_B64__" | base64 -d > squashfs-root/pakit-app.png
    exit 0
fi
echo "Pakit App works"
"""


def make_appimage(out: Path) -> Path:
    target = out / "PakitApp-3.0.AppImage"
    encoded = base64.b64encode(make_png()).decode()
    write_file(target, APPIMAGE_MOCK.replace("__ICON_B64__", encoded), executable=True)
    return target


def make_script(out: Path) -> Path:
    target = out / "pakit-script-1.0.sh"
    content = (
        "#!/bin/sh\n"
        "set -eu\n"
        'echo "Pakit script installer running as uid $(id -u)"\n'
        'MARKER="${PAKIT_SCRIPT_MARKER:-/tmp/pakit-script-marker}"\n'
        'mkdir -p "$MARKER"\n'
        'echo installed > "$MARKER/installed"\n'
        'echo "Pakit script installer finished"\n'
    )
    write_file(target, content, executable=True)
    return target


def make_fixtures(out_dir: str | os.PathLike) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fixtures = {
        "deb": make_deb(out),
        "tarball": make_tarball(out),
        "zip": make_zip(out),
        "appimage": make_appimage(out),
        "script": make_script(out),
    }
    # A plain text file with an unsupported extension, for negative tests.
    write_file(out / "unsupported.exe", b"MZ\x90\x00 not a linux package")
    return fixtures


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    for kind, path in make_fixtures(sys.argv[1]).items():
        print(f"{kind}: {path}")
