"""Privilege elevation and running the engine in a separate worker process."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from .engine import Manifest
from .util import PakforgeError, is_root, read_json, run_stream, which

INSTALLED_PREFIX = Path("/usr/lib/pakforge")
INSTALLED_LAUNCHER = Path("/usr/bin/pakforge")
PKEXEC_POLICY = Path("/usr/share/polkit-1/actions/io.github.eabkju.PakForge.policy")


def _module_root() -> Path:
    # .../src/pakforge/elevate.py -> .../src ; /usr/lib/pakforge/pakforge/elevate.py -> /usr/lib/pakforge
    return Path(__file__).resolve().parent.parent


def worker_command(args: list[str], elevate: str = "auto", gui: bool = False) -> list[str]:
    """Build the (possibly elevated) command that runs the engine worker."""
    installed = (
        INSTALLED_LAUNCHER.exists()
        and (INSTALLED_PREFIX / "pakforge" / "__init__.py").exists()
    )
    if installed:
        base = [str(INSTALLED_LAUNCHER), "_worker", *args]
        env_prefix: list[str] = []
    else:
        base = [sys.executable, "-B", "-u", "-m", "pakforge", "_worker", *args]
        env_prefix = [f"PYTHONPATH={_module_root()}"]

    if is_root() or elevate == "direct":
        if env_prefix:
            return ["env", *env_prefix, *base]
        return base

    mode = elevate
    if mode == "auto":
        mode = "pkexec" if gui else "sudo"

    if mode == "pkexec":
        if not which("pkexec"):
            raise PakforgeError(
                "pkexec is not installed, so PakForge cannot ask for administrator "
                "privileges. Install it with: sudo apt install pkexec"
            )
        if env_prefix:
            return ["pkexec", "env", *env_prefix, *base]
        return ["pkexec", *base]
    if mode == "sudo":
        if not which("sudo"):
            raise PakforgeError("sudo is not installed; run PakForge as root instead.")
        if env_prefix:
            return ["sudo", "env", *env_prefix, *base]
        return ["sudo", *base]
    raise PakforgeError(f"Unknown elevation mode: {mode}")


def _run_worker(args: list[str], scope: str, elevate: str, gui: bool, log) -> dict:
    fd, result_path = tempfile.mkstemp(prefix="pakforge-result-", suffix=".json")
    os.close(fd)
    os.chmod(result_path, 0o666)
    # User-scoped installs must never be elevated, or they would land in root's home.
    mode = "direct" if scope == "user" else elevate
    cmd = worker_command([*args, "--scope", scope, "--result", result_path], elevate=mode, gui=gui)
    try:
        code = run_stream(cmd, log)
        data = read_json(Path(result_path))
    finally:
        try:
            os.unlink(result_path)
        except OSError:
            pass
    if not isinstance(data, dict):
        if code in (126, 127):
            raise PakforgeError(
                "Administrator authentication was cancelled or not granted. Nothing was changed."
            )
        raise PakforgeError(
            "The installer helper stopped unexpectedly"
            + (f" (exit code {code})" if code else "")
            + "."
        )
    if not data.get("ok"):
        raise PakforgeError(data.get("error") or "The operation failed.")
    return data


def run_install(
    path: str | os.PathLike,
    scope: str = "system",
    *,
    elevate: str = "auto",
    gui: bool = False,
    log=None,
    assume_yes: bool = False,
) -> Manifest:
    """Install *path* through a worker process, elevating when needed."""
    if log is None:
        log = print
    args = ["--action", "install", "--file", str(Path(path).expanduser().absolute())]
    if assume_yes:
        args.append("--yes")
    data = _run_worker(args, scope=scope, elevate=elevate, gui=gui, log=log)
    return Manifest.from_dict(data["manifest"])


def run_uninstall(
    package_id: str,
    scope: str = "system",
    *,
    elevate: str = "auto",
    gui: bool = False,
    log=None,
) -> Manifest:
    if log is None:
        log = print
    args = ["--action", "uninstall", "--id", package_id]
    data = _run_worker(args, scope=scope, elevate=elevate, gui=gui, log=log)
    return Manifest.from_dict(data["manifest"])


__all__ = ["worker_command", "run_install", "run_uninstall", "Manifest"]
