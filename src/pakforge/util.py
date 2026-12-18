"""Shared helpers for PakForge."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

APP_ID = "io.github.eabkju.PakForge"
APP_NAME = "PakForge"
APP_VERSION = "1.0.0"
APP_SUMMARY = "Install .deb, AppImage, tar.gz and other Linux packages"
APP_WEBSITE = "https://github.com/eabkju/pakforge"


class PakforgeError(Exception):
    """An error that should be shown to the user as-is."""


def which(name: str) -> str | None:
    return shutil.which(name)


def human_size(num: float) -> str:
    """Format a byte count in a compact human readable way."""
    if num < 0:
        return "0 B"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if num < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(num)} B"
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TiB"


def slugify(text: str, fallback: str = "package") -> str:
    """Turn an arbitrary application name into a safe file name fragment."""
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    # Keep identifiers reasonably short for file systems and desktop IDs.
    text = text[:64].strip("-")
    return text or fallback


def strip_package_suffix(filename: str) -> str:
    """Remove a known package/archive extension from a file name."""
    name = os.path.basename(filename)
    suffixes = (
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
        ".AppImage",
        ".appimage",
        ".flatpakref",
        ".flatpakrepo",
        ".flatpak",
        ".snap",
        ".deb",
        ".rpm",
        ".zip",
        ".7z",
        ".rar",
        ".run",
        ".bin",
        ".sh",
        ".tar",
    )
    lower = name.lower()
    for suffix in suffixes:
        if lower.endswith(suffix.lower()) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


def guess_version(filename: str) -> str:
    """Best-effort version guess from a file name like foo-1.2.3-linux-x64."""
    stem = strip_package_suffix(filename)
    match = re.search(r"[-_][vV]?(\d+(?:\.\d+)+)", stem)
    return match.group(1) if match else ""


def first_version_token(filename: str) -> str:
    """Return the leading name part before a version-looking component."""
    stem = strip_package_suffix(filename)
    return re.split(r"[-_][vV]?\d", stem, maxsplit=1)[0] or stem


def shlex_join(args: list[str]) -> str:
    return " ".join(shlex.quote(str(a)) for a in args)


def run(
    cmd: list[str],
    *,
    check: bool = True,
    capture: bool = True,
    cwd: str | os.PathLike | None = None,
    env: dict[str, str] | None = None,
    text: bool = True,
) -> subprocess.CompletedProcess:
    """Run a command. Stdout/stderr are captured as text unless told otherwise."""
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            stdout=subprocess.PIPE if capture else None,
            stderr=subprocess.PIPE if capture else None,
            cwd=cwd,
            env=env,
            text=text,
        )
    except FileNotFoundError as exc:
        raise PakforgeError(f"Required program not found: {cmd[0]}") from exc
    if check and proc.returncode != 0:
        detail = ""
        if capture:
            detail = (proc.stderr or proc.stdout or "").strip()
        raise PakforgeError(
            f"Command failed ({proc.returncode}): {shlex_join(cmd)}"
            + (f"\n{detail}" if detail else "")
        )
    return proc


def run_stream(
    cmd: list[str],
    log,
    *,
    cwd: str | os.PathLike | None = None,
    env: dict[str, str] | None = None,
) -> int:
    """Run a command, forwarding each output line to ``log``. Returns exit code."""
    log(f"$ {shlex_join(cmd)}")
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=cwd,
            env=env,
            text=True,
            errors="replace",
            bufsize=1,
        )
    except FileNotFoundError as exc:
        raise PakforgeError(f"Required program not found: {cmd[0]}") from exc
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            log(line.rstrip("\n"))
    finally:
        proc.stdout.close()
    return proc.wait()


def run_stream_checked(
    cmd: list[str],
    log,
    *,
    cwd: str | os.PathLike | None = None,
    env: dict[str, str] | None = None,
    error: str = "Command failed",
) -> None:
    code = run_stream(cmd, log, cwd=cwd, env=env)
    if code != 0:
        raise PakforgeError(f"{error} (exit code {code})")


def read_json(path: Path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json_atomic(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".pakforge-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def is_root() -> bool:
    return os.geteuid() == 0


def ensure_root(scope: str) -> None:
    if scope == "system" and not is_root():
        raise PakforgeError(
            "Installing for all users requires administrator privileges. "
            "Run PakForge with sudo or choose 'Only me' in the app."
        )


def have_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def python_has_gtk() -> bool:
    try:
        import gi  # noqa: F401

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except (ImportError, ValueError):
        return False


__all__ = [
    "APP_ID",
    "APP_NAME",
    "APP_SUMMARY",
    "APP_VERSION",
    "APP_WEBSITE",
    "PakforgeError",
    "which",
    "human_size",
    "slugify",
    "strip_package_suffix",
    "guess_version",
    "first_version_token",
    "shlex_join",
    "run",
    "run_stream",
    "run_stream_checked",
    "read_json",
    "write_json_atomic",
    "is_root",
    "ensure_root",
    "have_display",
    "python_has_gtk",
]
