#!/usr/bin/env python3
"""Headless GUI smoke test for PakForge.

Run it with a display, for example:
    xvfb-run -a env GTK_A11Y=none python3 tests/gui_smoke.py

It generates fixtures, checks loading states, then performs a user-scoped
AppImage install and uninstall through the GUI's own code path.
"""

from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import make_fixtures as fx  # noqa: E402
from gi.repository import GLib  # noqa: E402
from pakforge.engine import list_installed  # noqa: E402
from pakforge.gui import PakForgeApplication  # noqa: E402


def main() -> int:
    tmp = tempfile.TemporaryDirectory(prefix="pakforge-gui-smoke-")
    fixtures = fx.make_fixtures(tmp.name)
    app = PakForgeApplication()
    state = {"phase": "load", "ok": False, "manifest": None, "deadline": 45}

    def fail(message: str) -> bool:
        print(f"GUI SMOKE FAILED: {message}", flush=True)
        app.quit()
        return False

    def tick() -> bool:
        try:
            if state["phase"] == "done":
                return False
            window = app.window
            if window is None:
                return True

            if state["phase"] == "load":
                window.load_file(str(fixtures["tarball"]))
                assert window.current_info is not None
                assert window.current_info.kind == "tarball"
                assert window.details_group.get_visible()
                assert window.scope_group.get_visible()
                assert window.scope_row.get_sensitive()
                assert window.install_button.get_sensitive()
                assert window.install_button.get_label() == "Install Package"
                assert window.row_name.get_subtitle() == "PakitTar"
                print("GUI: tarball details OK", flush=True)

                window.load_file(str(fixtures["script"]))
                assert window.install_button.get_label() == "Run Installer…"
                print("GUI: script trust label OK", flush=True)

                window.load_file(str(fixtures["deb"]))
                assert not window.scope_row.get_sensitive()
                assert window.install_button.get_label() == "Install Package"
                print("GUI: deb system-only scope OK", flush=True)

                window.load_file(str(fixtures["appimage"]))
                window.scope_row.set_selected(1)  # Only me
                state["phase"] = "installing"
                window._start_install()
                return True

            if state["phase"] == "installing":
                if window.installing:
                    return True
                assert window._installed_current, "GUI install did not complete"
                assert window.banner.get_revealed()
                source = str(fixtures["appimage"].resolve())
                matches = [
                    m
                    for m in list_installed("user")
                    if m.kind == "appimage" and m.source == source
                ]
                assert len(matches) == 1, f"expected one manifest, got {len(matches)}"
                manifest = matches[0]
                state["manifest"] = manifest
                assert window.installed_group.get_visible()
                assert len(window._installed_rows) >= 1
                print(f"GUI: installed {manifest.name} as {manifest.id}", flush=True)
                state["phase"] = "uninstalling"
                window._do_uninstall(manifest)
                return True

            if state["phase"] == "uninstalling":
                if window.installing:
                    return True
                manifest = state["manifest"]
                assert manifest is not None
                remaining = [
                    m
                    for m in list_installed("user")
                    if m.id == manifest.id and m.kind == "appimage"
                ]
                assert not remaining, "manifest still present after GUI uninstall"
                assert window.install_button.get_sensitive()
                assert window.install_button.get_label() == "Install Package"
                state["ok"] = True
                state["phase"] = "done"
                print("GUI SMOKE OK", flush=True)
                app.quit()
                return False
        except Exception:
            traceback.print_exc()
            state["phase"] = "done"
            app.quit()
            return False
        return True

    GLib.timeout_add(300, tick)

    def on_deadline() -> bool:
        if state["phase"] != "done":
            print("GUI SMOKE FAILED: timeout", flush=True)
            state["phase"] = "done"
            app.quit()
        return False

    GLib.timeout_add_seconds(state["deadline"], on_deadline)
    app.run(["pakforge"])
    tmp.cleanup()
    return 0 if state["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
