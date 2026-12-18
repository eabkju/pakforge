"""Command-line interface, GUI launcher and privileged worker entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .detect import PackageInfo, detect
from .engine import Manifest, install_package, list_installed, uninstall_package
from .elevate import run_install, run_uninstall
from .util import (
    APP_NAME,
    APP_VERSION,
    PakforgeError,
    have_display,
    python_has_gtk,
    write_json_atomic,
)

COMMANDS = ("install", "uninstall", "list", "info", "gui", "help")


# ---------------------------------------------------------------------------
# Worker (runs as root for system installs, invoked by elevate.py)


def _worker_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="pakforge _worker", add_help=False)
    parser.add_argument("--action", choices=("install", "uninstall"), required=True)
    parser.add_argument("--scope", choices=("system", "user"), required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--file")
    parser.add_argument("--id")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args(argv)

    def log(line: str = "") -> None:
        print(line, flush=True)

    result: dict = {"ok": False, "error": "Nothing was done."}
    try:
        if args.action == "install":
            if not args.file:
                raise PakforgeError("No package file was given to the worker.")
            manifest = install_package(args.file, args.scope, log=log, assume_yes=args.yes)
        else:
            if not args.id:
                raise PakforgeError("No package id was given to the worker.")
            manifest = uninstall_package(args.id, args.scope, log=log)
        result = {"ok": True, "manifest": manifest.to_dict()}
    except PakforgeError as exc:
        log(f"ERROR: {exc}")
        result = {"ok": False, "error": str(exc)}
    except Exception as exc:  # keep the GUI/CLI informed even on bugs
        log(f"ERROR: unexpected failure: {exc}")
        result = {"ok": False, "error": f"Unexpected failure: {exc}"}

    try:
        write_json_atomic(Path(args.result), result)
    except OSError as exc:
        log(f"ERROR: could not write result file: {exc}")
    return 0 if result.get("ok") else 1


# ---------------------------------------------------------------------------
# Helpers


def _confirm(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    try:
        answer = input(f"{question} [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ("y", "yes")


def _print_info(info: PackageInfo) -> None:
    print(f"  Name:        {info.name}")
    if info.version:
        print(f"  Version:     {info.version}")
    print(f"  Format:      {info.label}")
    if info.arch:
        print(f"  Architecture:{' ' + info.arch}")
    print(f"  Size:        {info.size_human}")
    if info.description:
        print(f"  Description: {info.description}")
    if info.extra.get("homepage"):
        print(f"  Homepage:    {info.extra['homepage']}")


def _manifest_line(manifest: Manifest) -> str:
    bits = [manifest.kind_label]
    if manifest.version:
        bits.append(manifest.version)
    bits.append(manifest.scope)
    if manifest.installed_at:
        bits.append(manifest.installed_at[:10])
    return " · ".join(bits)


# ---------------------------------------------------------------------------
# Subcommands


def cmd_install(args: argparse.Namespace) -> int:
    scope = "user" if args.user else "system"
    failed = 0
    for file in args.files:
        try:
            info = detect(file)
            print(f"\n{info.label}: {info.path.name} ({info.size_human})")
            if info.kind in ("deb", "rpm", "snap") and scope == "user":
                print("Note: this format installs system-wide; using system scope.")
                scope_for_file = "system"
            else:
                scope_for_file = scope

            assume_yes = bool(args.yes)
            if info.kind in ("script", "run") and not assume_yes:
                if not _confirm(
                    f"{info.path.name} is an executable installer that will run with "
                    "administrator privileges. Only continue if you trust its source. Continue?"
                ):
                    print("Skipped (not confirmed). Use --yes to allow unattended installs.")
                    failed += 1
                    continue
                assume_yes = True

            manifest = run_install(
                file,
                scope_for_file,
                elevate="auto",
                gui=False,
                log=lambda line: print(line, flush=True),
                assume_yes=assume_yes,
            )
            print(f"Installed as '{manifest.id}'.")
        except PakforgeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    scope = "user" if args.user else "system"
    try:
        manifest = next(
            (
                m
                for m in list_installed(scope)
                if m.id == args.id
            ),
            None,
        )
        if manifest is None:
            # Fall back to searching both scopes so `pakforge uninstall ID` just works.
            manifest = next((m for m in list_installed() if m.id == args.id), None)
        if manifest is None:
            raise PakforgeError(f"No PakForge installation found with id '{args.id}'")
        scope = manifest.scope
        if not args.yes and not _confirm(f"Uninstall {manifest.name} ({manifest.id})?"):
            print("Cancelled.")
            return 1
        run_uninstall(
            manifest.id,
            scope,
            elevate="auto",
            gui=False,
            log=lambda line: print(line, flush=True),
        )
        print(f"Removed '{manifest.id}'.")
        return 0
    except PakforgeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def cmd_list(args: argparse.Namespace) -> int:
    manifests = list_installed()
    if args.json:
        import json

        print(json.dumps([m.to_dict() for m in manifests], indent=2))
        return 0
    if not manifests:
        print("No software has been installed with PakForge yet.")
        return 0
    rows = [("ID", "NAME", "FORMAT", "VERSION", "SCOPE", "INSTALLED")]
    for m in manifests:
        rows.append(
            (
                m.id,
                m.name,
                m.kind,
                m.version or "-",
                m.scope,
                (m.installed_at or "-")[:19].replace("T", " "),
            )
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    try:
        info = detect(args.file)
    except PakforgeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        import json

        print(json.dumps(info.as_dict(), indent=2))
        return 0
    print(f"{info.path}")
    _print_info(info)
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    return _launch_gui(list(args.files or []))


# ---------------------------------------------------------------------------
# GUI launch


def _launch_gui(files: list[str]) -> int:
    if not python_has_gtk():
        print(
            "The PakForge GUI needs GTK 4 and libadwaita. Install them with:\n"
            "  sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1",
            file=sys.stderr,
        )
        return 1
    if not have_display():
        print(
            "No graphical display found. Use the command line instead, for example:\n"
            "  pakforge install <package-file>",
            file=sys.stderr,
        )
        return 1
    from .gui import main as gui_main

    return gui_main(files)


# ---------------------------------------------------------------------------
# Argument parsing


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pakforge",
        description=(
            f"{APP_NAME} {APP_VERSION} — install .deb, .rpm, AppImage, tar.gz, zip, "
            "snap, flatpak, .run and .sh packages on Debian and show them in your app list."
        ),
        epilog=(
            "Without a command, PakForge opens its graphical installer. "
            "Passing a package file directly also opens the GUI with that file selected. "
            "Examples:\n"
            "  pakforge                                  open the graphical installer\n"
            "  pakforge ~/Downloads/app.deb              open the GUI with app.deb\n"
            "  pakforge install app.tar.gz               install from the terminal\n"
            "  pakforge install --user app.AppImage      install for the current user only\n"
            "  pakforge list                             show packages installed by PakForge\n"
            "  pakforge uninstall <id>                   uninstall a package by id"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p_install = sub.add_parser(
        "install", help="install one or more package files",
        description="Install packages. System-wide installs use sudo (or run as root).",
    )
    p_install.add_argument("files", nargs="+", metavar="FILE", help="package file(s) to install")
    scope_group = p_install.add_mutually_exclusive_group()
    scope_group.add_argument("--user", action="store_true", help="install for the current user only")
    scope_group.add_argument("--system", action="store_true", help="install system-wide (default)")
    p_install.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation (needed for .run/.sh)")
    p_install.set_defaults(func=cmd_install)

    p_uninstall = sub.add_parser("uninstall", help="remove a package installed by PakForge")
    p_uninstall.add_argument("id", metavar="ID", help="package id shown by 'pakforge list'")
    scope_group = p_uninstall.add_mutually_exclusive_group()
    scope_group.add_argument("--user", action="store_true", help="look in the current user's installs")
    scope_group.add_argument("--system", action="store_true", help="look in system installs")
    p_uninstall.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p_uninstall.set_defaults(func=cmd_uninstall)

    p_list = sub.add_parser("list", help="list software installed with PakForge")
    p_list.add_argument("--json", action="store_true", help="machine-readable output")
    p_list.set_defaults(func=cmd_list)

    p_info = sub.add_parser("info", help="show information about a package file")
    p_info.add_argument("file", metavar="FILE")
    p_info.add_argument("--json", action="store_true", help="machine-readable output")
    p_info.set_defaults(func=cmd_info)

    p_gui = sub.add_parser("gui", help="open the graphical installer (optionally with files)")
    p_gui.add_argument("files", nargs="*", metavar="FILE")
    p_gui.set_defaults(func=cmd_gui)

    sub.add_parser("help", help="show this help message")
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    if argv and argv[0] == "_worker":
        return _worker_main(argv[1:])

    # `pakforge file.deb` opens the GUI with that file, just like double-clicking.
    if argv and not argv[0].startswith("-") and argv[0] not in COMMANDS:
        files = [a for a in argv if not a.startswith("-")]
        for f in files:
            if not Path(f).expanduser().exists():
                print(f"Error: file not found: {f}", file=sys.stderr)
                return 1
        return _launch_gui(files)

    parser = build_parser()
    if not argv:
        return _launch_gui([])
    args = parser.parse_args(argv)
    if args.command in (None, "help"):
        parser.print_help()
        return 0
    return int(args.func(args) or 0)


__all__ = ["main", "build_parser"]
