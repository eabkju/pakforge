"""Identify package formats and read metadata without installing anything."""

from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .util import (
    PakforgeError,
    first_version_token,
    guess_version,
    human_size,
    strip_package_suffix,
    which,
)

# Human readable labels for every supported kind.
KIND_LABELS = {
    "deb": "Debian package (.deb)",
    "rpm": "RPM package (.rpm)",
    "appimage": "AppImage",
    "snap": "Snap package (.snap)",
    "flatpak": "Flatpak bundle",
    "flatpakref": "Flatpak reference",
    "flatpakrepo": "Flatpak repository",
    "tarball": "Tar archive",
    "zip": "Zip archive",
    "7z": "7-Zip archive",
    "rar": "RAR archive",
    "run": "Self-extracting installer",
    "script": "Installer script",
}

SUPPORTED_EXTENSIONS = (
    ".deb",
    ".rpm",
    ".AppImage",
    ".snap",
    ".flatpak",
    ".flatpakref",
    ".flatpakrepo",
    ".tar.gz",
    ".tgz",
    ".tar.xz",
    ".txz",
    ".tar.bz2",
    ".tbz2",
    ".tar.zst",
    ".tzst",
    ".tar",
    ".zip",
    ".7z",
    ".rar",
    ".run",
    ".bin",
    ".sh",
)

ARCHIVE_SUFFIXES = (
    ".tar.gz",
    ".tar.xz",
    ".tar.bz2",
    ".tar.zst",
    ".tar.lz",
    ".tar.lzma",
    ".tgz",
    ".txz",
    ".tbz2",
    ".tbz",
    ".tzst",
    ".tar",
)

_SUPPORTED_HINT = ", ".join(SUPPORTED_EXTENSIONS)


@dataclass
class PackageInfo:
    path: Path
    kind: str
    name: str
    version: str = ""
    arch: str = ""
    description: str = ""
    size: int = 0
    extra: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)

    @property
    def size_human(self) -> str:
        return human_size(self.size)

    def as_dict(self) -> dict:
        return {
            "path": str(self.path),
            "kind": self.kind,
            "label": self.label,
            "name": self.name,
            "version": self.version,
            "arch": self.arch,
            "description": self.description,
            "size": self.size,
            "size_human": self.size_human,
            "extra": self.extra,
        }


def _read_magic(path: Path, count: int = 16) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read(count)
    except OSError as exc:
        raise PakforgeError(f"Cannot read {path}: {exc.strerror or exc}") from exc


def _is_elf(magic: bytes) -> bool:
    return magic.startswith(b"\x7fELF")


def _is_shell_script(magic: bytes) -> bool:
    if magic.startswith(b"#!"):
        return True
    return False


def _archive_kind_by_suffix(lower_name: str) -> str | None:
    if lower_name.endswith((".zip",)):
        return "zip"
    if lower_name.endswith((".7z",)):
        return "7z"
    if lower_name.endswith((".rar",)):
        return "rar"
    if lower_name.endswith(ARCHIVE_SUFFIXES):
        return "tarball"
    return None


def _archive_kind_by_magic(magic: bytes, lower_name: str) -> str | None:
    if magic.startswith(b"PK\x03\x04") or magic.startswith(b"PK\x05\x06"):
        return "zip" if not lower_name.endswith(ARCHIVE_SUFFIXES) else "tarball"
    if magic.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if magic.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if magic.startswith((b"\x1f\x8b", b"\xfd7zXZ\x00", b"BZh", b"\x28\xb5\x2f\xfd")):
        # Compressed streams are treated as tarballs; tar will tell us if not.
        return "tarball"
    if magic.startswith(b"hsqs") and lower_name.endswith(".snap"):
        return "snap"
    if len(magic) >= 12 and magic[4:8] in (b"hsqs", b"sqsh"):
        # SquashFS embedded at offset 0 is handled above; keep room for variants.
        return "snap" if lower_name.endswith(".snap") else None
    return None


def detect_kind(path: Path) -> str:
    """Return the internal kind string for *path*, or raise PakforgeError."""
    lower = path.name.lower()
    magic = _read_magic(path, 32)

    if magic.startswith(b"!<arch>\n"):
        # Debian packages are ar archives that start with debian-binary.
        head = _read_magic(path, 128)
        if b"debian-binary" in head:
            return "deb"
    if lower.endswith(".deb"):
        return "deb"
    if magic.startswith(b"\xed\xab\xee\xdb") or lower.endswith(".rpm"):
        return "rpm"

    if lower.endswith(".flatpakref"):
        return "flatpakref"
    if lower.endswith(".flatpakrepo"):
        return "flatpakrepo"
    if magic.startswith(b"hsqs") or lower.endswith(".snap"):
        if lower.endswith(".snap"):
            return "snap"
    if lower.endswith(".flatpak"):
        return "flatpak"
    if lower.endswith(".appimage"):
        if _is_elf(magic) or magic.startswith(b"#!"):
            return "appimage"
        raise PakforgeError("This .AppImage file is not a valid executable.")

    if lower.endswith(".run"):
        if _is_elf(magic) or _is_shell_script(magic):
            return "run"
        return "run"
    if lower.endswith(".bin"):
        return "run" if _is_elf(magic) else "script"
    if lower.endswith(".sh"):
        return "script"

    kind = _archive_kind_by_suffix(lower)
    if kind:
        return kind

    kind = _archive_kind_by_magic(magic, lower)
    if kind:
        return kind

    if _is_shell_script(magic):
        return "script"

    raise PakforgeError(
        f"Unsupported package format: {path.name}. Supported formats: {_SUPPORTED_HINT}"
    )


def _parse_deb_control(text: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    current = None
    for line in text.splitlines():
        if line[:1] in (" ", "\t") and current:
            fields[current] += "\n" + line.strip()
            continue
        match = re.match(r"^([A-Za-z0-9][A-Za-z0-9-]*):\s?(.*)$", line)
        if match:
            current = match.group(1)
            fields[current] = match.group(2).strip()
    return fields


def _deb_info(path: Path, info: PackageInfo) -> None:
    if not which("dpkg-deb"):
        info.name = strip_package_suffix(path.name)
        return
    try:
        from .util import run

        proc = run(["dpkg-deb", "-f", str(path)], check=False)
        fields = _parse_deb_control(proc.stdout or "")
    except PakforgeError:
        fields = {}
    if not fields:
        info.name = strip_package_suffix(path.name)
        info.description = "Debian package"
        return
    info.name = fields.get("Package") or strip_package_suffix(path.name)
    info.version = fields.get("Version", "")
    info.arch = fields.get("Architecture", "")
    desc = fields.get("Description", "")
    if desc:
        lines = desc.splitlines()
        info.description = lines[0]
        if len(lines) > 1:
            info.extra["description_long"] = "\n".join(lines[1:]).strip()
    info.extra["depends"] = fields.get("Depends", "")
    info.extra["maintainer"] = fields.get("Maintainer", "")
    info.extra["homepage"] = fields.get("Homepage", "")
    installed_size = fields.get("Installed-Size", "")
    if installed_size.isdigit():
        info.extra["installed_size"] = human_size(int(installed_size) * 1024)
    info.extra["human_name"] = fields.get("Package", "")


def _rpm_info(path: Path, info: PackageInfo) -> None:
    stem = strip_package_suffix(path.name)
    info.name = stem
    info.version = guess_version(path.name)
    if not which("rpm"):
        return
    try:
        from .util import run

        proc = run(["rpm", "-qp", "--nosignature", "--qf", "%{NAME}\n%{VERSION}-%{RELEASE}\n%{ARCH}\n%{SUMMARY}\n%{SIZE}", str(path)], check=False)
    except PakforgeError:
        return
    if proc.returncode != 0:
        return
    lines = (proc.stdout or "").splitlines()
    if len(lines) >= 5:
        info.name = lines[0] or info.name
        info.version = lines[1]
        info.arch = lines[2]
        info.description = lines[3]
        if lines[4].isdigit():
            info.extra["installed_size"] = human_size(int(lines[4]))


def _parse_flatpakref(path: Path) -> dict[str, str]:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # Flatpak keys are case-sensitive (Name, Title, ...)
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError):
        return {}
    for section in parser.sections():
        if section.strip().lower() in ("flatpak ref", "flatpak repo", "flatpak"):
            return dict(parser.items(section))
    # Some refs are key=value without a section header.
    data: dict[str, str] = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line and not line.strip().startswith(("#", "[")):
                key, value = line.split("=", 1)
                data[key.strip()] = value.strip()
    except OSError:
        pass
    return data


def _field(data: dict[str, str], key: str) -> str:
    """Case-insensitive lookup for Flatpak reference fields."""
    return data.get(key) or data.get(key.lower(), "")


def _flatpak_info(path: Path, info: PackageInfo, kind: str) -> None:
    data = _parse_flatpakref(path)
    info.name = _field(data, "Title") or _field(data, "Name") or strip_package_suffix(path.name)
    info.extra["app_id"] = _field(data, "Name")
    info.extra["branch"] = _field(data, "Branch")
    info.extra["url"] = _field(data, "Url")
    info.description = _field(data, "Comment") or "Flatpak application"
    runtime = _field(data, "Runtime")
    if runtime:
        info.extra["runtime"] = runtime


def _snap_info(path: Path, info: PackageInfo) -> None:
    info.name = strip_package_suffix(path.name)
    info.version = guess_version(path.name)
    if not which("unsquashfs"):
        info.description = "Snap package"
        return
    try:
        from .util import run

        proc = run(["unsquashfs", "-cat", str(path), "meta/snap.yaml"], check=False)
    except PakforgeError:
        return
    if proc.returncode != 0:
        return
    text = proc.stdout or ""
    for key, attr in (("name", "name"), ("version", "version"), ("summary", "description")):
        match = re.search(rf"^{key}:\s*(.+)$", text, re.MULTILINE)
        if match:
            value = match.group(1).strip().strip("\"'")
            if attr == "name":
                info.name = value
            elif attr == "version":
                info.version = value
            elif attr == "description":
                info.description = value
    arch = re.search(r"^architectures:\s*\n\s*-\s*(\S+)", text, re.MULTILINE)
    if arch:
        info.arch = arch.group(1)


def _appimage_info(path: Path, info: PackageInfo) -> None:
    stem = strip_package_suffix(path.name)
    info.name = first_version_token(path.name) or stem
    info.version = guess_version(path.name)
    info.description = "AppImage portable application"


def _archive_info(path: Path, info: PackageInfo, kind: str) -> None:
    stem = strip_package_suffix(path.name)
    info.name = first_version_token(path.name) or stem
    info.version = guess_version(path.name)
    if kind == "tarball":
        info.description = "Tar archive - contents will be inspected during installation"
    elif kind == "zip":
        info.description = "Zip archive - contents will be inspected during installation"
    else:
        info.description = f"{KIND_LABELS.get(kind, kind)} - contents will be inspected during installation"


def detect(path: str | os.PathLike) -> PackageInfo:
    """Inspect *path* and return metadata. Never modifies the file."""
    p = Path(path).expanduser()
    try:
        p = p.resolve(strict=True)
    except FileNotFoundError as exc:
        raise PakforgeError(f"File not found: {path}") from exc
    except OSError as exc:
        raise PakforgeError(f"Cannot access {path}: {exc}") from exc
    if not p.is_file():
        raise PakforgeError(f"Not a regular file: {path}")

    size = p.stat().st_size
    if size == 0:
        raise PakforgeError(f"File is empty: {p.name}")

    kind = detect_kind(p)
    info = PackageInfo(path=p, kind=kind, name=strip_package_suffix(p.name), size=size)

    if kind == "deb":
        _deb_info(p, info)
    elif kind == "rpm":
        _rpm_info(p, info)
    elif kind == "appimage":
        _appimage_info(p, info)
    elif kind == "snap":
        _snap_info(p, info)
    elif kind in ("flatpak", "flatpakref", "flatpakrepo"):
        info.description = "Flatpak application"
        if kind in ("flatpakref", "flatpakrepo"):
            _flatpak_info(p, info, kind)
        else:
            info.name = first_version_token(p.name)
            info.extra["app_id"] = ""
    elif kind in ("tarball", "zip", "7z", "rar"):
        _archive_info(p, info, kind)
    elif kind in ("run", "script"):
        info.name = first_version_token(p.name) or strip_package_suffix(p.name)
        info.version = guess_version(p.name)
        info.description = (
            "Executable installer - runs with administrator privileges"
            if kind == "run"
            else "Shell installer script - runs with administrator privileges"
        )
        info.extra["needs_trust"] = True

    if not info.name:
        info.name = strip_package_suffix(p.name)
    info.extra.setdefault("executable", os.access(p, os.X_OK))
    return info


def is_installed_format(kind: str) -> bool:
    return kind in ("deb", "rpm", "snap", "flatpak")


__all__ = [
    "PackageInfo",
    "detect",
    "detect_kind",
    "KIND_LABELS",
    "SUPPORTED_EXTENSIONS",
    "is_installed_format",
]
