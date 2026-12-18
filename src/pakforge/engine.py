"""The headless installation engine.

Everything in this module works without a GUI and without importing GTK.
System-wide operations must run as root; the CLI and GUI elevate a worker
process before calling into here.
"""

from __future__ import annotations

import os
import re
import shutil
import tarfile
import tempfile
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import desktop
from .detect import KIND_LABELS, PackageInfo, detect, _parse_deb_control
from .util import (
    PakforgeError,
    ensure_root,
    read_json,
    run,
    run_stream,
    run_stream_checked,
    shlex_join,
    slugify,
    strip_package_suffix,
    which,
    write_json_atomic,
)

MANIFEST_VERSION = 1
SKIP_DIRS = {
    "lib",
    "lib32",
    "lib64",
    "share",
    "include",
    "doc",
    "docs",
    "man",
    "locale",
    "translations",
    "resources",
    "plugins",
    "python",
    "perl",
    "node_modules",
    "__pycache__",
}


@dataclass(frozen=True)
class Scope:
    name: str
    opt: Path
    bin: Path
    applications: Path
    icons: Path
    manifests: Path

    @classmethod
    def get(cls, name: str = "system") -> "Scope":
        if name not in ("system", "user"):
            raise PakforgeError(f"Unknown install scope: {name}")
        if name == "user":
            home = Path.home()
            data_home = Path(os.environ.get("XDG_DATA_HOME", home / ".local/share"))
            return cls(
                name="user",
                opt=home / ".local/opt",
                bin=home / ".local/bin",
                applications=data_home / "applications",
                icons=data_home / "icons/hicolor",
                manifests=data_home / "pakforge/manifests",
            )
        return cls(
            name="system",
            opt=Path("/opt"),
            bin=Path("/usr/local/bin"),
            applications=Path("/usr/share/applications"),
            icons=Path("/usr/share/icons/hicolor"),
            manifests=Path("/var/lib/pakforge/manifests"),
        )


@dataclass
class Manifest:
    id: str
    kind: str
    name: str
    scope: str = "system"
    version: str = ""
    arch: str = ""
    source: str = ""
    package: str = ""
    root: str = ""
    desktop: str = ""
    icon: str = ""
    binaries: list[str] = field(default_factory=list)
    installed_at: str = ""
    notes: str = ""
    manifest_version: int = MANIFEST_VERSION

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Manifest":
        allowed = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in allowed})


# ---------------------------------------------------------------------------
# Manifest storage


def _manifest_path(scope: Scope, package_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,80}", package_id or ""):
        raise PakforgeError(f"Invalid package id: {package_id!r}")
    return scope.manifests / f"{package_id}.json"


def load_manifest(package_id: str, scope_name: str = "system") -> Manifest | None:
    scope = Scope.get(scope_name)
    path = _manifest_path(scope, package_id)
    data = read_json(path)
    if not isinstance(data, dict):
        return None
    try:
        return Manifest.from_dict(data)
    except TypeError:
        return None


def save_manifest(manifest: Manifest) -> Path:
    scope = Scope.get(manifest.scope)
    path = _manifest_path(scope, manifest.id)
    write_json_atomic(path, manifest.to_dict())
    return path


def delete_manifest(manifest: Manifest) -> None:
    try:
        _manifest_path(Scope.get(manifest.scope), manifest.id).unlink()
    except FileNotFoundError:
        pass


def list_installed(scope_name: str | None = None) -> list[Manifest]:
    scopes = [scope_name] if scope_name else ["system", "user"]
    result: list[Manifest] = []
    for name in scopes:
        scope = Scope.get(name)
        if not scope.manifests.is_dir():
            continue
        for path in sorted(scope.manifests.glob("*.json")):
            data = read_json(path)
            if not isinstance(data, dict):
                continue
            try:
                manifest = Manifest.from_dict(data)
            except TypeError:
                continue
            if manifest.scope != name:
                manifest.scope = name
            result.append(manifest)
    result.sort(key=lambda m: (m.installed_at or "", m.name.lower()), reverse=True)
    return result


def _unique_id(base: str, scope: Scope) -> str:
    base = slugify(base)
    candidate = base
    counter = 2
    while _manifest_path(scope, candidate).exists():
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def _id_for_package(base: str, scope: Scope, kind: str, package: str) -> str:
    """Reuse an existing id when upgrading a managed package."""
    if package:
        for manifest in list_installed(scope.name):
            if manifest.kind == kind and manifest.package == package:
                return manifest.id
    return _unique_id(base, scope)


# ---------------------------------------------------------------------------
# Generic helpers


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_elf(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"\x7fELF"
    except OSError:
        return False


def _has_shebang(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(2) == b"#!"
    except OSError:
        return False


def _looks_executable(path: Path) -> bool:
    return _is_elf(path) or _has_shebang(path)


def _deb_control(path: Path) -> dict[str, str]:
    proc = run(["dpkg-deb", "-f", str(path)], check=False)
    return _parse_deb_control(proc.stdout or "")


def _install_deb_file(path: Path, scope: Scope, log) -> tuple[str, str, str, str]:
    """Install a .deb with apt and return (package, version, arch, description)."""
    fields = _deb_control(path)
    package = fields.get("Package", "").strip()
    if not package:
        raise PakforgeError(f"Could not read package name from {path.name}")
    version = fields.get("Version", "")
    arch = fields.get("Architecture", "")
    description = fields.get("Description", "").splitlines()[0] if fields.get("Description") else ""

    env = os.environ.copy()
    env["DEBIAN_FRONTEND"] = "noninteractive"
    env["APT_LISTCHANGES_FRONTEND"] = "none"
    log(f"Installing {package} {version} ({arch}) with apt…")
    run_stream_checked(
        [
            "apt-get",
            "install",
            "-y",
            "-o",
            "Dpkg::Options::=--force-confdef",
            "-o",
            "Dpkg::Options::=--force-confold",
            str(path.resolve()),
        ],
        log,
        env=env,
        error=f"apt could not install {path.name}",
    )

    query = run(["dpkg-query", "-W", "-f=${Status}", package], check=False)
    if "install ok installed" not in (query.stdout or ""):
        raise PakforgeError(f"{package} did not reach the installed state")
    desktop.refresh_caches(scope.applications, scope.icons)
    return package, version, arch, description


def _fix_permissions(root: Path) -> None:
    """Make sure the current user can actually read and execute the app."""
    try:
        os.chmod(root, 0o755)
    except OSError:
        pass
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for name in list(dirnames):
            path = current / name
            if path.is_symlink():
                dirnames.remove(name)
                continue
            try:
                path.chmod(path.lstat().st_mode | 0o755)
            except OSError:
                pass
        for name in filenames:
            path = current / name
            if path.is_symlink():
                continue
            try:
                mode = path.lstat().st_mode
                extra = 0o644 | (0o111 if mode & 0o111 else 0)
                path.chmod(mode | extra)
            except OSError:
                pass


def _is_zstd(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"\x28\xb5\x2f\xfd"
    except OSError:
        return False


def _extract_tar(path: Path, dest: Path, log) -> None:
    """Extract a tar archive safely using tarfile's data filter."""
    log(f"Extracting {path.name}…")
    source = path
    decompressed: Path | None = None
    try:
        if _is_zstd(path):
            if not which("zstd"):
                raise PakforgeError("zstd is required to extract this archive: sudo apt install zstd")
            decompressed = dest / ".pakforge-archive.tar"
            run_stream_checked(
                ["zstd", "-d", "-q", "-o", str(decompressed), str(path.resolve())],
                log,
                error=f"Could not decompress {path.name}",
            )
            source = decompressed
        try:
            with tarfile.open(source, mode="r:*") as archive:
                archive.extractall(dest, filter="data")
        except (tarfile.TarError, EOFError, OSError) as exc:
            raise PakforgeError(f"Could not extract {path.name}: {exc}") from exc
    finally:
        if decompressed is not None:
            try:
                decompressed.unlink()
            except OSError:
                pass


def _safe_zip_dest(base: Path, member: str) -> Path:
    target = (base / member).resolve()
    base_resolved = base.resolve()
    if target != base_resolved and base_resolved not in target.parents:
        raise PakforgeError(f"Archive contains an unsafe path: {member}")
    return target


def _extract_zip(path: Path, dest: Path, log) -> None:
    log(f"Extracting {path.name}…")
    try:
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                _safe_zip_dest(dest, member.filename)
            archive.extractall(dest)
            # zipfile does not restore Unix permissions; put the executable bits back.
            for member in archive.infolist():
                mode = (member.external_attr >> 16) & 0o777
                if not mode:
                    continue
                target = Path(dest) / member.filename
                if target.is_file() and not target.is_symlink():
                    try:
                        target.chmod(mode)
                    except OSError:
                        pass
    except (zipfile.BadZipFile, OSError) as exc:
        raise PakforgeError(f"Could not extract {path.name}: {exc}") from exc


def _extract_7z(path: Path, dest: Path, log) -> None:
    if not which("7z"):
        raise PakforgeError("7-Zip archives require the '7zip' package. Install it with: sudo apt install 7zip")
    run_stream_checked(
        ["7z", "x", "-y", f"-o{dest}", str(path.resolve())],
        log,
        error=f"Could not extract {path.name}",
    )


def _extract_rar(path: Path, dest: Path, log) -> None:
    tool = which("unrar") or which("unrar-free") or which("bsdtar")
    if not tool:
        raise PakforgeError("RAR archives require 'unrar-free' or 'libarchive-tools'. Install one of them first.")
    if Path(tool).name == "bsdtar":
        cmd = [tool, "-xf", str(path.resolve()), "-C", str(dest)]
    else:
        cmd = [tool, "x", "-y", str(path.resolve()), f"{dest}/"]
    run_stream_checked(cmd, log, error=f"Could not extract {path.name}")


def _app_root(extract_dir: Path) -> Path:
    entries = [
        p
        for p in extract_dir.iterdir()
        if p.name not in ("__MACOSX", ".DS_Store", "._.DS_Store")
    ]
    if len(entries) == 1 and entries[0].is_dir() and not entries[0].is_symlink():
        return entries[0]
    return extract_dir


def _choose_executable(root: Path, slug: str, display_name: str) -> Path | None:
    candidates: list[tuple[int, Path]] = []
    for path in root.rglob("*"):
        try:
            if not path.is_file():
                continue
            rel = path.relative_to(root)
            if any(part in SKIP_DIRS for part in rel.parts[:-1]):
                continue
            if path.suffix.lower() in (
                ".so",
                ".a",
                ".h",
                ".hpp",
                ".pyc",
                ".pyo",
                ".desktop",
                ".png",
                ".svg",
                ".xpm",
                ".txt",
                ".md",
                ".json",
            ):
                continue
            mode = path.stat().st_mode
            lost_exec_bit = not (mode & 0o111)
            # Archives sometimes lose executable bits; accept ELF and shebang files.
            if lost_exec_bit and not _looks_executable(path):
                continue
        except OSError:
            continue

        score = -5 if lost_exec_bit else 0
        name = path.name.lower()
        if rel.parts[0] == "bin" or rel.parts[:2] == ("usr", "bin"):
            score += 30
        if len(rel.parts) == 1:
            score += 10
        if name == slug:
            score += 50
        normalized = name.replace("-", "").replace("_", "")
        if slug.replace("-", "") and slug.replace("-", "") in normalized:
            score += 18
        if display_name and display_name.lower().replace(" ", "") in normalized:
            score += 10
        if name in ("apprun", "start", "launch", "run", "app"):
            score += 15
        if name.endswith((".sh", ".py", ".pl", ".rb")):
            score -= 8
        if _is_elf(path):
            score += 8
        score -= len(rel.parts)
        candidates.append((score, path))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], len(str(item[1])), str(item[1])))
    return candidates[0][1]


def _link_binary(scope: Scope, binary: Path, slug: str, log) -> Path | None:
    scope.bin.mkdir(parents=True, exist_ok=True)
    link_name = slug if binary.name in ("AppRun", "app", "run", "start") else binary.name
    link = scope.bin / link_name
    if link.exists() or link.is_symlink():
        try:
            if link.resolve() == binary.resolve():
                return link
        except OSError:
            pass
        log(f"Note: {link} already exists, not creating a command shortcut.")
        return None
    try:
        link.symlink_to(binary)
    except OSError as exc:
        log(f"Note: could not create {link}: {exc}")
        return None
    log(f"Command available as: {link_name}")
    return link


def _tree_manifest(
    *,
    package_id: str,
    kind: str,
    info: PackageInfo,
    scope: Scope,
    dest: Path,
    display_name: str,
    version: str,
    desktop_dest: Path | None,
    icon_path: Path | None,
    link: Path | None,
    notes: str = "",
) -> Manifest:
    return Manifest(
        id=package_id,
        kind=kind,
        name=display_name,
        scope=scope.name,
        version=version,
        arch=info.arch,
        source=str(info.path),
        root=str(dest),
        desktop=str(desktop_dest) if desktop_dest else "",
        icon=str(icon_path) if icon_path else "",
        binaries=[str(link)] if link else [],
        installed_at=_now(),
        notes=notes,
    )


def _install_tree(
    *,
    info: PackageInfo,
    root: Path,
    scope: Scope,
    kind: str,
    log,
) -> Manifest:
    desktop_path = desktop.find_desktop_file(root)
    desktop_data = desktop.parse_desktop_file(desktop_path) if desktop_path else {}

    display_name = desktop_data.get("Name") or info.name
    version = info.version
    slug = desktop.make_slug(display_name, scope.opt)
    dest = scope.opt / slug
    log(f"Installing application to {dest}…")
    scope.opt.mkdir(parents=True, exist_ok=True)
    shutil.copytree(root, dest, symlinks=True)
    _fix_permissions(dest)

    # The desktop file is copied with the tree; re-read it from the final path.
    rel_desktop = desktop_path.relative_to(root) if desktop_path else None
    installed_desktop = dest / rel_desktop if rel_desktop else None
    desktop_data = (
        desktop.parse_desktop_file(installed_desktop) if installed_desktop else {}
    )
    if desktop_data.get("Name"):
        display_name = desktop_data["Name"]

    binary = _choose_executable(dest, slug, display_name)
    if binary:
        try:
            if not (binary.stat().st_mode & 0o111):
                binary.chmod(binary.stat().st_mode | 0o755)
                log(f"Restored executable permission on {binary.name}.")
        except OSError:
            pass
        log(f"Detected launcher: {binary}")
    elif desktop_data.get("Exec"):
        log("No executable file found; keeping the original Exec command.")
    else:
        log("No executable or desktop file found; installing as application data.")

    icon_source = desktop.find_icon(dest, desktop_data, slug)
    icon_path = desktop.install_icon(icon_source, scope.icons, slug) if icon_source else None
    if icon_path:
        log(f"Installed icon: {icon_path}")
        icon_name = slug
    else:
        icon_name = desktop_data.get("Icon") or "application-x-executable"

    exec_line = ""
    if binary:
        original = desktop_data.get("Exec", "")
        exec_line = desktop.rewrite_exec(original, binary) if original else shlex_join([str(binary)])
    elif desktop_data.get("Exec"):
        exec_line = desktop_data["Exec"]
    else:
        exec_line = ""

    desktop_dest = None
    if exec_line:
        desktop_dest = desktop.install_desktop_entry(
            applications_dir=scope.applications,
            slug=slug,
            name=display_name,
            exec_line=exec_line,
            icon=icon_name,
            comment=desktop_data.get("Comment") or info.description,
            categories=desktop_data.get("Categories") or "Utility;",
            terminal=desktop_data.get("Terminal") == "true",
            mime_types=desktop_data.get("MimeType", ""),
            working_dir=dest,
            template=desktop_data,
            extra={
                "X-PakForge-Scope": scope.name,
                "X-PakForge-Version": version,
            },
        )
        log(f"Registered application menu entry: {desktop_dest.name}")

    link = _link_binary(scope, binary, slug, log) if binary else None
    desktop.refresh_caches(scope.applications, scope.icons)

    notes = ""
    if kind == "appimage":
        notes = "Extracted AppImage (no FUSE required)."
    if not exec_line:
        notes = (notes + " No launcher could be detected.").strip()

    return _tree_manifest(
        package_id=slug,
        kind=kind,
        info=info,
        scope=scope,
        dest=dest,
        display_name=display_name,
        version=version,
        desktop_dest=desktop_dest,
        icon_path=icon_path,
        link=link,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Per-format installers


def _install_deb(info: PackageInfo, scope: Scope, log) -> Manifest:
    package, version, arch, description = _install_deb_file(info.path, scope, log)
    manifest = Manifest(
        id=_id_for_package(package, scope, "deb", package),
        kind="deb",
        name=package,
        scope=scope.name,
        version=version,
        arch=arch,
        source=str(info.path),
        package=package,
        installed_at=_now(),
        notes=description,
    )
    log(f"Installed {package} {version}.")
    return manifest


def _install_rpm(info: PackageInfo, scope: Scope, log) -> Manifest:
    if not which("alien"):
        raise PakforgeError(
            "RPM support needs the 'alien' converter. Install it with: sudo apt install alien"
        )
    with tempfile.TemporaryDirectory(prefix="pakforge-rpm-") as tmp:
        log("Converting RPM to a Debian package with alien…")
        run_stream_checked(
            ["alien", "-d", "-k", "--scripts", str(info.path.resolve())],
            log,
            cwd=tmp,
            error=f"Could not convert {info.path.name}",
        )
        debs = sorted(Path(tmp).glob("*.deb"))
        if not debs:
            raise PakforgeError("alien did not produce a .deb package")
        package, version, arch, description = _install_deb_file(debs[0], scope, log)
    manifest = Manifest(
        id=_id_for_package(package, scope, "rpm", package),
        kind="rpm",
        name=package,
        scope=scope.name,
        version=version,
        arch=arch,
        source=str(info.path),
        package=package,
        installed_at=_now(),
        notes=("Converted from RPM with alien. " + description).strip(),
    )
    log(f"Installed {package} {version} (converted from RPM).")
    return manifest


def _extract_appimage(info: PackageInfo, log) -> Path | None:
    tmp = Path(tempfile.mkdtemp(prefix="pakforge-appimage-"))
    copy = tmp / "application.AppImage"
    try:
        shutil.copy2(info.path, copy)
        os.chmod(copy, 0o755)
        log("Extracting AppImage contents…")
        code = run_stream([str(copy), "--appimage-extract"], log, cwd=tmp)
        squash = tmp / "squashfs-root"
        if code == 0 and squash.is_dir():
            return squash
        log("AppImage extraction failed; falling back to direct execution.")
    except OSError as exc:
        log(f"AppImage extraction error: {exc}")
    shutil.rmtree(tmp, ignore_errors=True)
    return None


def _install_appimage(info: PackageInfo, scope: Scope, log) -> Manifest:
    squash = _extract_appimage(info, log)
    if squash is not None:
        try:
            manifest = _install_tree(info=info, root=squash, scope=scope, kind="appimage", log=log)
        finally:
            shutil.rmtree(squash.parent, ignore_errors=True)
        return manifest

    # Fallback: keep the AppImage itself. This needs libfuse2 on some systems.
    display_name = info.name
    slug = desktop.make_slug(display_name, scope.opt)
    dest = scope.opt / slug
    dest.mkdir(parents=True, exist_ok=False)
    target = dest / f"{slug}.AppImage"
    shutil.copy2(info.path, target)
    os.chmod(target, 0o755)
    icon_path = None
    desktop_dest = desktop.install_desktop_entry(
        applications_dir=scope.applications,
        slug=slug,
        name=display_name,
        exec_line=shlex_join([str(target)]),
        icon="application-x-executable",
        comment="AppImage application",
        categories="Utility;",
        working_dir=dest,
        extra={"X-PakForge-Scope": scope.name},
    )
    link = _link_binary(scope, target, slug, log)
    desktop.refresh_caches(scope.applications, scope.icons)
    return _tree_manifest(
        package_id=slug,
        kind="appimage",
        info=info,
        scope=scope,
        dest=dest,
        display_name=display_name,
        version=info.version,
        desktop_dest=desktop_dest,
        icon_path=icon_path,
        link=link,
        notes="Installed as a direct AppImage. libfuse2 may be required to run it.",
    )


def _install_snap(info: PackageInfo, scope: Scope, log) -> Manifest:
    if not which("snap"):
        raise PakforgeError(
            "Snap support needs snapd. Install it with: sudo apt install snapd"
        )
    log("Installing snap package…")
    run_stream_checked(
        ["snap", "install", "--dangerous", str(info.path.resolve())],
        log,
        error=f"Could not install {info.path.name}",
    )
    name = info.name or strip_package_suffix(info.path.name)
    manifest = Manifest(
        id=_id_for_package(name, scope, "snap", name),
        kind="snap",
        name=name,
        scope=scope.name,
        version=info.version,
        arch=info.arch,
        source=str(info.path),
        package=name,
        installed_at=_now(),
    )
    log(f"Installed snap: {name}")
    return manifest


def _flatpak_apps() -> set[str]:
    if not which("flatpak"):
        return set()
    proc = run(["flatpak", "list", "--app", "--columns=application"], check=False)
    return {line.strip() for line in (proc.stdout or "").splitlines() if line.strip()}


def _install_flatpak(info: PackageInfo, scope: Scope, log) -> Manifest:
    if not which("flatpak"):
        raise PakforgeError(
            "Flatpak support needs flatpak. Install it with: sudo apt install flatpak"
        )
    before = _flatpak_apps()
    scope_flag = "--system" if scope.name == "system" else "--user"
    log(f"Installing Flatpak application ({scope.name})…")
    captured: list[str] = []

    def capture(line: str) -> None:
        captured.append(line)
        log(line)

    run_stream_checked(
        ["flatpak", "install", scope_flag, "-y", "--noninteractive", str(info.path.resolve())],
        capture,
        error=f"Could not install {info.path.name}",
    )
    after = _flatpak_apps()
    new_apps = sorted(after - before)
    match = re.search(r"\bapp/([\w.-]+)/", "\n".join(captured))
    app_id = (
        info.extra.get("app_id")
        or (new_apps[0] if new_apps else "")
        or (match.group(1) if match else "")
        or info.name
    )
    name = info.name or app_id
    manifest = Manifest(
        id=_id_for_package(app_id, scope, "flatpak", app_id),
        kind="flatpak",
        name=name,
        scope=scope.name,
        version=info.version,
        arch=info.arch,
        source=str(info.path),
        package=app_id,
        installed_at=_now(),
        notes=f"Flatpak application ID: {app_id}" if app_id else "",
    )
    log(f"Installed Flatpak application: {app_id or name}")
    return manifest


def _install_script(info: PackageInfo, scope: Scope, log) -> Manifest:
    display_name = info.name
    slug = desktop.make_slug(display_name, scope.opt)
    dest = scope.opt / slug
    dest.mkdir(parents=True, exist_ok=False)
    target = dest / info.path.name
    shutil.copy2(info.path, target)
    os.chmod(target, 0o755)

    log(f"Running installer: {target}")
    if info.kind == "script" or info.path.suffix.lower() == ".sh":
        cmd = ["/bin/sh", str(target)]
    else:
        cmd = [str(target)]
    run_stream_checked(cmd, log, cwd=dest, error=f"Installer {info.path.name} failed")

    desktop.refresh_caches(scope.applications, scope.icons)
    return Manifest(
        id=slug,
        kind=info.kind,
        name=display_name,
        scope=scope.name,
        version=info.version,
        arch=info.arch,
        source=str(info.path),
        root=str(dest),
        installed_at=_now(),
        notes=(
            "Ran an executable installer. PakForge cannot track files created by the "
            "installer; uninstalling only removes the copy in /opt."
        ),
    )


# ---------------------------------------------------------------------------
# Public API


def install_package(
    path: str | os.PathLike,
    scope_name: str = "system",
    log=None,
    assume_yes: bool = False,
) -> Manifest:
    """Install a package. Must run as root for system-wide installs."""
    if log is None:
        log = print
    scope = Scope.get(scope_name)
    ensure_root(scope.name)
    info = detect(path)

    log(f"PakForge: {info.label}")
    log(f"Package: {info.name}" + (f" {info.version}" if info.version else ""))
    log(f"File: {info.path} ({info.size_human})")

    if info.kind == "deb":
        if scope.name != "system":
            raise PakforgeError("Debian packages can only be installed system-wide.")
        manifest = _install_deb(info, scope, log)
    elif info.kind == "rpm":
        if scope.name != "system":
            raise PakforgeError("RPM packages can only be installed system-wide.")
        manifest = _install_rpm(info, scope, log)
    elif info.kind == "appimage":
        manifest = _install_appimage(info, scope, log)
    elif info.kind == "snap":
        if scope.name != "system":
            raise PakforgeError("Snap packages can only be installed system-wide.")
        manifest = _install_snap(info, scope, log)
    elif info.kind in ("flatpak", "flatpakref", "flatpakrepo"):
        manifest = _install_flatpak(info, scope, log)
    elif info.kind in ("tarball", "zip", "7z", "rar"):
        extractor = {
            "tarball": _extract_tar,
            "zip": _extract_zip,
            "7z": _extract_7z,
            "rar": _extract_rar,
        }[info.kind]
        with tempfile.TemporaryDirectory(prefix="pakforge-extract-") as tmp:
            extractor(info.path, Path(tmp), log)
            root = _app_root(Path(tmp))
            manifest = _install_tree(
                info=info, root=root, scope=scope, kind=info.kind, log=log
            )
    elif info.kind in ("script", "run"):
        if not assume_yes:
            raise PakforgeError(
                "This package runs an executable installer. Re-run with confirmation "
                "if you trust its source."
            )
        manifest = _install_script(info, scope, log)
    else:
        raise PakforgeError(f"Unsupported package format: {info.kind}")

    save_manifest(manifest)
    log(f"✓ {manifest.name} installed successfully.")
    if manifest.desktop:
        log("It should now appear in your application menu.")
    return manifest


def uninstall_package(
    package_id: str,
    scope_name: str = "system",
    log=None,
) -> Manifest:
    """Uninstall a package previously installed through PakForge."""
    if log is None:
        log = print
    scope = Scope.get(scope_name)
    ensure_root(scope.name)
    manifest = load_manifest(package_id, scope.name)
    if manifest is None:
        raise PakforgeError(f"No PakForge installation found with id '{package_id}'")

    log(f"Uninstalling {manifest.name}…")
    if manifest.kind == "deb":
        run_stream_checked(
            ["apt-get", "remove", "-y", manifest.package],
            log,
            env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"},
            error=f"Could not remove {manifest.package}",
        )
    elif manifest.kind == "rpm":
        run_stream_checked(
            ["apt-get", "remove", "-y", manifest.package],
            log,
            env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"},
            error=f"Could not remove {manifest.package}",
        )
    elif manifest.kind == "snap":
        run_stream_checked(
            ["snap", "remove", manifest.package],
            log,
            error=f"Could not remove snap {manifest.package}",
        )
    elif manifest.kind == "flatpak":
        scope_flag = "--system" if scope.name == "system" else "--user"
        run_stream_checked(
            ["flatpak", "uninstall", scope_flag, "-y", manifest.package],
            log,
            error=f"Could not remove Flatpak {manifest.package}",
        )
    else:
        _remove_tree_install(manifest, scope, log)

    delete_manifest(manifest)
    desktop.refresh_caches(scope.applications, scope.icons)
    log(f"✓ {manifest.name} removed.")
    return manifest


def _remove_tree_install(manifest: Manifest, scope: Scope, log) -> None:
    if manifest.desktop:
        desktop.remove_desktop_entry(manifest.desktop)
        log(f"Removed menu entry: {manifest.desktop}")
    if manifest.icon:
        try:
            Path(manifest.icon).unlink()
            log(f"Removed icon: {manifest.icon}")
        except OSError:
            pass
    for link in manifest.binaries:
        path = Path(link)
        try:
            if path.is_symlink():
                path.unlink()
                log(f"Removed command shortcut: {path}")
        except OSError:
            pass

    if manifest.root:
        root = Path(manifest.root)
        try:
            root_resolved = root.resolve()
            opt_resolved = scope.opt.resolve()
            if root_resolved == opt_resolved or opt_resolved not in root_resolved.parents:
                raise PakforgeError(f"Refusing to remove unexpected path: {root}")
        except OSError:
            pass
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
            log(f"Removed application files: {root}")
    if manifest.kind in ("script", "run"):
        log("Note: files created by the installer script itself are not tracked.")
    desktop.refresh_caches(scope.applications, scope.icons)


__all__ = [
    "Scope",
    "Manifest",
    "install_package",
    "uninstall_package",
    "list_installed",
    "load_manifest",
    "save_manifest",
    "delete_manifest",
    "MANIFEST_VERSION",
]

