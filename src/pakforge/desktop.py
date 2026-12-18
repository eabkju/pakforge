"""Desktop entry, icon and application-menu integration."""

from __future__ import annotations

import configparser
import os
import re
import shutil
import subprocess
from pathlib import Path

from .util import PakforgeError, run, slugify, which

DESKTOP_MAIN_KEYS = (
    "Type",
    "Version",
    "Name",
    "GenericName",
    "Comment",
    "Exec",
    "TryExec",
    "Icon",
    "Terminal",
    "Categories",
    "MimeType",
    "Keywords",
    "StartupNotify",
    "StartupWMClass",
    "Path",
    "NoDisplay",
    "Hidden",
    "OnlyShowIn",
    "NotShowIn",
)


def parse_desktop_file(path: str | os.PathLike) -> dict[str, str]:
    """Parse the [Desktop Entry] group of a .desktop file."""
    path = Path(path)
    parser = configparser.RawConfigParser(interpolation=None, strict=False, delimiters=("=",))
    parser.optionxform = str  # keep key case
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return {}
    if not parser.has_section("Desktop Entry"):
        return {}
    return {key: value for key, value in parser.items("Desktop Entry")}


def find_desktop_file(root: str | os.PathLike) -> Path | None:
    """Find the most relevant .desktop file inside an unpacked application."""
    root = Path(root)
    direct = sorted(root.glob("*.desktop"))
    if direct:
        return direct[0]
    for sub in ("share/applications", "usr/share/applications", "applications"):
        folder = root / sub
        if folder.is_dir():
            found = sorted(folder.glob("*.desktop"))
            if found:
                return found[0]
    found = sorted(root.rglob("*.desktop"))
    # Ignore translations and documentation copies.
    found = [p for p in found if "locale" not in p.parts and "doc" not in p.parts]
    return found[0] if found else None


def _split_exec(exec_line: str) -> list[str]:
    import shlex

    try:
        return shlex.split(exec_line)
    except ValueError:
        return exec_line.split()


def rewrite_exec(exec_line: str, binary: Path) -> str:
    """Point a desktop Exec line at an absolute binary, keeping arguments."""
    import shlex

    tokens = _split_exec(exec_line)
    if not tokens:
        return shlex.quote(str(binary))
    index = 0
    # Skip env assignments and wrappers such as `env` or `sh -c` is left intact.
    while index < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[index]):
        index += 1
    if index < len(tokens) and os.path.basename(tokens[index]) == "env":
        index += 1
        while index < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[index]):
            index += 1
    if index >= len(tokens):
        return shlex.quote(str(binary))
    tokens[index] = str(binary)
    return " ".join(shlex.quote(token) for token in tokens)


def _icon_extension(path: Path) -> str | None:
    suffix = path.suffix.lower()
    if suffix in (".png", ".svg", ".xpm"):
        return suffix
    try:
        head = path.read_bytes()[:512]
    except OSError:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if b"<svg" in head:
        return ".svg"
    return None


def find_icon(root: str | os.PathLike, desktop: dict[str, str] | None, slug: str) -> Path | None:
    """Locate the best icon inside an unpacked application directory."""
    root = Path(root)
    candidates: list[Path] = []

    dir_icon = root / ".DirIcon"
    if dir_icon.exists():
        candidates.append(dir_icon)

    if desktop:
        icon_value = desktop.get("Icon", "").strip()
        if icon_value:
            icon_path = Path(icon_value)
            if icon_path.is_absolute() and icon_path.exists():
                candidates.append(icon_path)
            else:
                name = Path(icon_value).stem
                for pattern in (f"{name}.png", f"{name}.svg", f"{name}.xpm"):
                    for base in (root, root / "share/icons", root / "usr/share/icons"):
                        if base.is_dir():
                            candidates.extend(sorted(base.rglob(pattern)))
                if not any(candidates):
                    candidates.extend(sorted(root.rglob(f"{name}.*"))[:5])

    for pattern in (f"{slug}.png", f"{slug}.svg", f"{slug}.xpm", "*.png", "*.svg"):
        candidates.extend(sorted(root.glob(pattern)))
        apps = root / "share/icons/hicolor"
        if apps.is_dir():
            candidates.extend(sorted(apps.rglob(pattern)))

    valid: list[Path] = []
    for candidate in candidates:
        try:
            if candidate.is_file() and _icon_extension(candidate):
                valid.append(candidate)
        except OSError:
            continue
    if not valid:
        return None

    def score(path: Path) -> tuple[int, int]:
        ext = _icon_extension(path) or ""
        weight = {".svg": 3, ".png": 2, ".xpm": 1}.get(ext, 0)
        text = str(path)
        for token, bonus in (("512x512", 50), ("256x256", 40), ("128x128", 30), ("scalable", 20), (".DirIcon", 60)):
            if token in text:
                weight += bonus
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        return (weight, size)

    return max(valid, key=score)


def install_icon(source: Path, icons_root: Path, slug: str) -> Path | None:
    """Copy an icon into the hicolor theme and return the installed path."""
    ext = _icon_extension(source)
    if ext is None:
        return None
    if ext == ".svg":
        dest_dir = icons_root / "scalable" / "apps"
    elif ext == ".xpm":
        dest_dir = icons_root / "48x48" / "apps"
    else:
        dest_dir = icons_root / "256x256" / "apps"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{slug}{ext}"
    try:
        if source.is_symlink():
            source = source.resolve()
        shutil.copy2(source, dest)
    except OSError as exc:
        raise PakforgeError(f"Could not install icon: {exc}") from exc
    os.chmod(dest, 0o644)
    return dest


def write_desktop_file(path: Path, data: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["[Desktop Entry]"]
    written = set()
    for key in DESKTOP_MAIN_KEYS:
        value = data.get(key)
        if value is None or value == "":
            continue
        lines.append(f"{key}={value}")
        written.add(key)
    # Localized keys such as Name[de] and any custom X- keys.
    for key in sorted(data):
        if key in written or key.startswith("_"):
            continue
        value = data[key]
        if value is None or value == "":
            continue
        lines.append(f"{key}={value}")
    lines.append("")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def install_desktop_entry(
    *,
    applications_dir: Path,
    slug: str,
    name: str,
    exec_line: str,
    icon: str,
    comment: str = "",
    categories: str = "Utility;",
    terminal: bool = False,
    mime_types: str = "",
    working_dir: Path | None = None,
    template: dict[str, str] | None = None,
    extra: dict[str, str] | None = None,
) -> Path:
    """Write a launcher into the applications directory."""
    data: dict[str, str] = dict(template or {})
    tokens = _split_exec(exec_line)
    try_exec = tokens[0] if tokens else ""
    data.update(
        {
            "Type": "Application",
            "Version": "1.0",
            "Name": template.get("Name") if template and template.get("Name") else name,
            "Comment": template.get("Comment") if template and template.get("Comment") else comment,
            "Exec": exec_line,
            "TryExec": try_exec,
            "Icon": icon,
            "Terminal": "true" if (terminal or data.get("Terminal") == "true") else "false",
            "Categories": template.get("Categories") if template and template.get("Categories") else categories,
            "StartupNotify": "true",
            "X-PakForge-Id": slug,
            "X-PakForge-Managed": "true",
        }
    )
    if mime_types:
        data["MimeType"] = mime_types
    if working_dir:
        data["Path"] = str(working_dir)
    # A hidden/template-only entry must become visible once installed.
    for hidden_key in ("NoDisplay", "Hidden", "Actions", "DBusActivatable"):
        data.pop(hidden_key, None)
    if extra:
        data.update(extra)
    dest = applications_dir / f"{slug}.desktop"
    write_desktop_file(dest, data)
    return dest


def refresh_caches(applications_dir: Path | None = None, icons_root: Path | None = None) -> None:
    """Best-effort refresh of the desktop database and icon cache."""
    if applications_dir and applications_dir.is_dir() and which("update-desktop-database"):
        subprocess.run(
            ["update-desktop-database", "-q", str(applications_dir)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    if icons_root and icons_root.is_dir() and which("gtk-update-icon-cache"):
        subprocess.run(
            ["gtk-update-icon-cache", "-q", "-t", "-f", str(icons_root)],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def remove_desktop_entry(desktop_file: str | os.PathLike) -> None:
    path = Path(desktop_file)
    try:
        if path.is_file() or path.is_symlink():
            path.unlink()
    except OSError:
        pass


def desktop_file_for_id(applications_dir: Path, slug: str) -> Path:
    return applications_dir / f"{slug}.desktop"


def make_slug(name: str, opt_dir: Path) -> str:
    """Choose a slug that does not collide with an existing install."""
    base = slugify(name)
    candidate = base
    counter = 2
    while (opt_dir / candidate).exists() or (opt_dir / candidate).is_symlink():
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def is_managed_desktop_file(path: Path) -> bool:
    data = parse_desktop_file(path)
    return data.get("X-PakForge-Managed") == "true"


def desktop_id(slug: str) -> str:
    return f"{slug}.desktop"


def validate_desktop_file(path: Path) -> list[str]:
    if not which("desktop-file-validate"):
        return []
    proc = run(["desktop-file-validate", str(path)], check=False)
    if proc.returncode == 0:
        return []
    return [line for line in (proc.stdout or "").splitlines() if line.strip()]
