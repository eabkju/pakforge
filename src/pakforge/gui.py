"""GTK 4 / libadwaita graphical interface for PakForge."""

from __future__ import annotations

import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .detect import PackageInfo, detect  # noqa: E402
from .elevate import run_install, run_uninstall  # noqa: E402
from .engine import Manifest, list_installed  # noqa: E402
from .util import (  # noqa: E402
    APP_ID,
    APP_NAME,
    APP_SUMMARY,
    APP_VERSION,
    APP_WEBSITE,
    PakforgeError,
)

CSS = b"""
.drop-area {
    border: 2px dashed alpha(currentColor, 0.25);
    border-radius: 16px;
    padding: 22px 20px;
    transition: border-color 150ms ease, background-color 150ms ease;
}
.drop-area.dragover {
    border-color: @accent_bg_color;
    background-color: alpha(@accent_bg_color, 0.08);
}
.package-icon {
    border-radius: 18px;
}
"""

FILE_PATTERNS = (
    "*.deb",
    "*.rpm",
    "*.AppImage",
    "*.appimage",
    "*.snap",
    "*.flatpak",
    "*.flatpakref",
    "*.flatpakrepo",
    "*.tar.gz",
    "*.tgz",
    "*.tar.xz",
    "*.txz",
    "*.tar.bz2",
    "*.tbz2",
    "*.tar.zst",
    "*.tzst",
    "*.tar",
    "*.zip",
    "*.7z",
    "*.rar",
    "*.run",
    "*.bin",
    "*.sh",
)


def _scope_text(manifest: Manifest) -> str:
    bits = [manifest.kind_label]
    if manifest.version:
        bits.append(manifest.version)
    bits.append("all users" if manifest.scope == "system" else "only me")
    if manifest.installed_at:
        bits.append(manifest.installed_at[:10])
    return " · ".join(bits)


class PakForgeWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(
            application=app,
            title=APP_NAME,
            default_width=960,
            default_height=940,
            icon_name=APP_ID,
        )
        self.current_info: PackageInfo | None = None
        self.installing = False
        self._installed_current = False
        self._current_manifest: tuple[str, str] | None = None
        self._installed_rows: list[Gtk.Widget] = []

        self._build_actions(app)
        self._build_ui()
        self._build_css()
        self.refresh_installed()

    # ------------------------------------------------------------------ UI

    def _build_actions(self, app: Adw.Application) -> None:
        open_action = Gio.SimpleAction.new("open", None)
        open_action.connect("activate", lambda *_: self.choose_file())
        self.add_action(open_action)
        app.set_accels_for_action("win.open", ["<primary>o"])

        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", lambda *_: self.show_about())
        self.add_action(about_action)

    def _build_css(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _build_ui(self) -> None:
        self.toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()

        self.open_button = Gtk.Button(
            icon_name="document-open-symbolic",
            tooltip_text="Choose a package (Ctrl+O)",
        )
        self.open_button.connect("clicked", lambda *_: self.choose_file())
        header.pack_start(self.open_button)

        self.stack = Adw.ViewStack()
        self.switcher = Adw.ViewSwitcher()
        self.switcher.set_stack(self.stack)
        self.switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(self.switcher)

        menu = Gio.Menu()
        menu.append("About PakForge", "win.about")
        menu.append("Quit", "app.quit")
        menu_button = Gtk.MenuButton(
            icon_name="open-menu-symbolic",
            menu_model=menu,
            tooltip_text="Main menu",
            primary=True,
        )
        header.pack_end(menu_button)
        self.toolbar.add_top_bar(header)

        self.banner = Adw.Banner(title="")
        self.banner.set_button_label("Show installed")
        self.banner.connect("button-clicked", lambda *_: self.stack.set_visible_child_name("installed"))
        self.toolbar.add_top_bar(self.banner)

        self.stack.add_titled(self._build_install_page(), "install", "Install")
        self.stack.add_titled(self._build_installed_page(), "installed", "Installed")
        self.stack.connect("notify::visible-child", self._on_page_changed)

        self.toolbar.set_content(self.stack)
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.toolbar)
        self.set_content(self.toast_overlay)
        self.set_default_widget(self.open_button)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        drop.connect("enter", lambda *_: self.drop_area.add_css_class("dragover"))
        drop.connect("leave", lambda *_: self.drop_area.remove_css_class("dragover"))
        self.add_controller(drop)

    def _build_install_page(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        clamp = Adw.Clamp(
            maximum_size=780,
            tightening_threshold=520,
            margin_top=20,
            margin_bottom=20,
            margin_start=18,
            margin_end=18,
        )
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        # Drop area / hero
        self.drop_area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.drop_area.add_css_class("drop-area")

        icon = Gtk.Image(icon_name=APP_ID, pixel_size=96)
        icon.add_css_class("package-icon")
        self.drop_area.append(icon)

        title = Gtk.Label(label="Drop a package to install", css_classes=["title-1"])
        self.drop_area.append(title)

        subtitle = Gtk.Label(
            label="PakForge installs it and adds it to your application menu",
            css_classes=["dim-label"],
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        self.drop_area.append(subtitle)

        formats = Gtk.Label(
            label=".deb  ·  .AppImage  ·  .tar.gz  ·  .zip  ·  .snap  ·  .flatpak  ·  .rpm  ·  .run  ·  .sh",
            css_classes=["caption", "dim-label"],
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        formats.set_margin_top(2)
        self.drop_area.append(formats)

        self.choose_button = Gtk.Button(
            label="Choose Package…",
            halign=Gtk.Align.CENTER,
            css_classes=["suggested-action", "pill"],
        )
        self.choose_button.set_margin_top(10)
        self.choose_button.connect("clicked", lambda *_: self.choose_file())
        self.drop_area.append(self.choose_button)
        content.append(self.drop_area)

        # Selected package details
        self.details_group = Adw.PreferencesGroup(title="Selected package")
        self.row_name = Adw.ActionRow(title="Name")
        self.row_version = Adw.ActionRow(title="Version")
        self.row_format = Adw.ActionRow(title="Format")
        self.row_size = Adw.ActionRow(title="Size")
        self.row_description = Adw.ActionRow(title="Description")
        self.row_description.set_subtitle_lines(4)
        for row in (
            self.row_name,
            self.row_version,
            self.row_format,
            self.row_size,
            self.row_description,
        ):
            self.details_group.add(row)
        self.details_group.set_visible(False)
        content.append(self.details_group)

        # Target scope
        self.scope_group = Adw.PreferencesGroup(title="Installation target")
        self.scope_row = Adw.ComboRow(title="Install for")
        self.scope_model = Gtk.StringList.new(
            ["All users (system)", "Only me (current user)"]
        )
        self.scope_row.set_model(self.scope_model)
        self.scope_row.set_selected(0)
        self.scope_group.add(self.scope_row)
        self.scope_group.set_visible(False)
        content.append(self.scope_group)

        # Install button row
        self.action_box = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=12,
            halign=Gtk.Align.CENTER,
        )
        self.install_spinner = Gtk.Spinner(visible=False, valign=Gtk.Align.CENTER)
        self.install_button = Gtk.Button(
            label="Install Package",
            css_classes=["suggested-action", "pill"],
        )
        self.install_button.connect("clicked", lambda *_: self._start_install())
        self.action_box.append(self.install_spinner)
        self.action_box.append(self.install_button)
        self.action_box.set_visible(False)
        content.append(self.action_box)

        # Log
        self.log_expander = Gtk.Expander(label="Installation log")
        self.log_view = Gtk.TextView(
            editable=False,
            cursor_visible=False,
            monospace=True,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            top_margin=10,
            bottom_margin=10,
            left_margin=12,
            right_margin=12,
        )
        self.log_buffer = self.log_view.get_buffer()
        self.log_scroll = Gtk.ScrolledWindow(
            min_content_height=220,
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
            propagate_natural_height=False,
        )
        self.log_scroll.set_child(self.log_view)
        self.log_expander.set_child(self.log_scroll)
        self.log_expander.set_visible(False)
        content.append(self.log_expander)

        clamp.set_child(content)
        scroll.set_child(clamp)
        return scroll

    def _build_installed_page(self) -> Gtk.Widget:
        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        clamp = Adw.Clamp(
            maximum_size=760,
            margin_top=24,
            margin_bottom=24,
            margin_start=18,
            margin_end=18,
        )
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)

        self.installed_status = Adw.StatusPage(
            icon_name=APP_ID,
            title="No installs yet",
            description="Packages you install with PakForge will appear here. "
            "Installed apps are also registered in your application menu.",
        )
        box.append(self.installed_status)

        self.installed_group = Adw.PreferencesGroup(
            title="Installed with PakForge",
            description="Remove an app here to delete its files, command shortcut and menu entry.",
        )
        self.installed_group.set_visible(False)
        box.append(self.installed_group)

        clamp.set_child(box)
        scroll.set_child(clamp)
        return scroll

    # --------------------------------------------------------------- helpers

    def _toast(self, message: str) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(4)
        self.toast_overlay.add_toast(toast)

    def _append_log(self, text: str) -> bool:
        if not text:
            return False
        try:
            self.log_buffer.insert(self.log_buffer.get_end_iter(), text)
            GLib.idle_add(self._scroll_log_end)
        except Exception:
            pass
        return False

    def _scroll_log_end(self) -> bool:
        try:
            adj = self.log_scroll.get_vadjustment()
            adj.set_value(adj.get_upper())
        except Exception:
            pass
        return False

    def _clear_log(self) -> None:
        self.log_buffer.set_text("")

    def _show_error(self, heading: str, body: str) -> None:
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("ok", "OK")
        dialog.set_default_response("ok")
        dialog.set_close_response("ok")
        dialog.present(self)

    def _on_page_changed(self, *_args) -> None:
        if self.stack.get_visible_child_name() == "installed":
            self.refresh_installed()

    # ------------------------------------------------------------ file input

    def choose_file(self) -> None:
        if self.installing:
            self._toast("An installation is already running.")
            return
        dialog = Gtk.FileDialog(title="Choose a package to install", modal=True)
        package_filter = Gtk.FileFilter()
        package_filter.set_name("Software packages")
        for pattern in FILE_PATTERNS:
            package_filter.add_pattern(pattern)
        all_filter = Gtk.FileFilter()
        all_filter.set_name("All files")
        all_filter.add_pattern("*")

        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(package_filter)
        filters.append(all_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(package_filter)
        dialog.open(self, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelled
        if gfile is not None and gfile.get_path():
            self.load_file(gfile.get_path())

    def _on_drop(self, _target, value, _x, _y) -> bool:
        self.drop_area.remove_css_class("dragover")
        try:
            files = value.get_files()
        except Exception:
            files = []
        if not files:
            return False
        path = files[0].get_path()
        if not path:
            self._toast("Only local files can be installed.")
            return False
        self.load_file(path)
        return True

    def load_file(self, path: str) -> None:
        if self.installing:
            self._toast("Please wait until the current installation finishes.")
            return
        try:
            info = detect(path)
        except PakforgeError as exc:
            self._show_error("Cannot open package", str(exc))
            return

        self.current_info = info
        self._installed_current = False
        self._current_manifest = None

        description = info.description or "—"
        if info.extra.get("description_long"):
            description = f"{description}\n{info.extra['description_long']}"
        self.row_name.set_subtitle(info.name)
        self.row_version.set_subtitle(info.version or "—")
        self.row_format.set_subtitle(info.label)
        self.row_size.set_subtitle(info.size_human)
        self.row_description.set_subtitle(description)
        self.row_description.set_visible(bool(info.description or info.extra.get("description_long")))

        locked = info.kind in ("deb", "rpm", "snap")
        self.scope_row.set_selected(0)
        self.scope_row.set_sensitive(not locked)
        if locked:
            self.scope_group.set_description(
                "This package format installs system-wide. It appears in the app list for all users."
            )
        else:
            self.scope_group.set_description(
                "“All users” asks for administrator authentication. “Only me” installs under your home folder."
            )

        needs_trust = bool(info.extra.get("needs_trust"))
        self.install_button.set_label("Run Installer…" if needs_trust else "Install Package")
        self.install_button.set_sensitive(True)
        for css_class in ("suggested-action", "destructive-action"):
            self.install_button.remove_css_class(css_class)
        self.install_button.add_css_class(
            "destructive-action" if needs_trust else "suggested-action"
        )

        self._clear_log()
        self.log_expander.set_visible(False)
        self.log_expander.set_expanded(False)
        self.banner.set_revealed(False)
        self.details_group.set_visible(True)
        self.scope_group.set_visible(True)
        self.action_box.set_visible(True)
        self.stack.set_visible_child_name("install")

    # -------------------------------------------------------------- installing

    def _start_install(self) -> None:
        if self.installing or self.current_info is None or self._installed_current:
            return
        info = self.current_info
        if info.extra.get("needs_trust"):
            body = (
                f"{info.path.name} is an executable installer. Running it gives the "
                "installer full administrator access to this computer. Only continue "
                "if you downloaded it from a source you trust."
            )
            if info.kind == "script":
                body = (
                    f"{info.path.name} is a shell script that will run with administrator "
                    "privileges. Only continue if you downloaded it from a source you trust."
                )
            dialog = Adw.AlertDialog(heading="Run this installer?", body=body)
            dialog.add_response("cancel", "Cancel")
            dialog.add_response("run", "Run Installer")
            dialog.set_response_appearance("run", Adw.ResponseAppearance.DESTRUCTIVE)
            dialog.set_default_response("cancel")
            dialog.set_close_response("cancel")
            dialog.connect(
                "response",
                lambda _d, response: self._do_install(True) if response == "run" else None,
            )
            dialog.present(self)
            return
        self._do_install(False)

    def _do_install(self, assume_yes: bool) -> None:
        info = self.current_info
        if info is None or self.installing:
            return
        scope = "user" if self.scope_row.get_selected() == 1 else "system"
        self.installing = True
        self.install_button.set_sensitive(False)
        self.install_button.set_label("Installing…")
        self.install_spinner.set_visible(True)
        self.install_spinner.start()
        self.log_expander.set_visible(True)
        self.log_expander.set_expanded(True)
        self._clear_log()
        self.banner.set_revealed(False)

        def log_from_worker(line: str) -> None:
            GLib.idle_add(self._append_log, line + "\n")

        def work() -> None:
            try:
                manifest = run_install(
                    info.path,
                    scope,
                    elevate="pkexec",
                    gui=True,
                    log=log_from_worker,
                    assume_yes=assume_yes,
                )
            except Exception as exc:  # deliver every failure to the UI
                GLib.idle_add(self._install_done, None, str(exc))
            else:
                GLib.idle_add(self._install_done, manifest, None)

        threading.Thread(target=work, daemon=True).start()

    def _install_done(self, manifest: Manifest | None, error: str | None) -> bool:
        self.installing = False
        self.install_spinner.stop()
        self.install_spinner.set_visible(False)
        self.install_button.set_sensitive(True)

        if error or manifest is None:
            message = error or "The installation failed."
            self.install_button.set_label("Try Again")
            self._append_log(f"\nERROR: {message}\n")
            self.log_expander.set_expanded(True)
            self._toast("Installation failed")
            self._show_error("Installation failed", message)
            return False

        self._installed_current = True
        self._current_manifest = (manifest.id, manifest.scope)
        self.install_button.set_label("Installed")
        self.install_button.set_sensitive(False)
        has_launcher = bool(manifest.desktop) or manifest.kind in ("deb", "rpm", "snap", "flatpak")
        if has_launcher:
            self.banner.set_title(f"{manifest.name} is installed — look for it in your app list.")
            self._toast(f"{manifest.name} installed")
        else:
            self.banner.set_title(f"{manifest.name} is installed, but no launcher could be detected.")
            self._toast(f"{manifest.name} installed (no launcher detected)")
        self.banner.set_revealed(True)
        self.refresh_installed()
        return False

    # -------------------------------------------------------------- uninstall

    def refresh_installed(self) -> None:
        for row in self._installed_rows:
            self.installed_group.remove(row)
        self._installed_rows.clear()
        manifests = list_installed()
        self.installed_status.set_visible(not manifests)
        self.installed_group.set_visible(bool(manifests))
        for manifest in manifests:
            row = Adw.ActionRow(title=manifest.name, subtitle=_scope_text(manifest))
            row.set_subtitle_selectable(False)
            if manifest.notes:
                row.set_tooltip_text(manifest.notes)
            prefix = Gtk.Image(icon_name=APP_ID, pixel_size=32, valign=Gtk.Align.CENTER)
            row.add_prefix(prefix)
            button = Gtk.Button(
                icon_name="user-trash-symbolic",
                tooltip_text=f"Uninstall {manifest.name}",
                valign=Gtk.Align.CENTER,
                css_classes=["flat"],
            )
            button.connect("clicked", lambda _b, m=manifest: self._confirm_uninstall(m))
            row.add_suffix(button)
            self.installed_group.add(row)
            self._installed_rows.append(row)

    def _confirm_uninstall(self, manifest: Manifest) -> None:
        if self.installing:
            self._toast("An installation is already running.")
            return
        scope_note = (
            "This removes the app system-wide and needs administrator authentication."
            if manifest.scope == "system"
            else "This removes the app from your user account."
        )
        body = f"{manifest.name} ({manifest.kind_label}) will be uninstalled. {scope_note}"
        if manifest.kind == "deb":
            body = (
                f"The Debian package “{manifest.package}” will be removed with apt. "
                "Configuration files and automatically installed dependencies are kept."
            )
        dialog = Adw.AlertDialog(heading=f"Uninstall {manifest.name}?", body=body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("uninstall", "Uninstall")
        dialog.set_response_appearance("uninstall", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_uninstall_response, manifest)
        dialog.present(self)

    def _on_uninstall_response(self, _dialog, response: str, manifest: Manifest) -> None:
        if response == "uninstall":
            self._do_uninstall(manifest)

    def _do_uninstall(self, manifest: Manifest) -> None:
        self.installing = True
        self.log_expander.set_visible(True)
        self.log_expander.set_expanded(True)
        self._clear_log()
        self.banner.set_revealed(False)

        def log_from_worker(line: str) -> None:
            GLib.idle_add(self._append_log, line + "\n")

        def work() -> None:
            try:
                run_uninstall(
                    manifest.id,
                    manifest.scope,
                    elevate="pkexec",
                    gui=True,
                    log=log_from_worker,
                )
            except Exception as exc:
                GLib.idle_add(self._uninstall_done, manifest, str(exc))
            else:
                GLib.idle_add(self._uninstall_done, manifest, None)

        threading.Thread(target=work, daemon=True).start()

    def _uninstall_done(self, manifest: Manifest, error: str | None) -> bool:
        self.installing = False
        if error:
            self._append_log(f"\nERROR: {error}\n")
            self._toast("Uninstall failed")
            self._show_error("Uninstall failed", error)
        else:
            self._toast(f"{manifest.name} uninstalled")
            if self._current_manifest == (manifest.id, manifest.scope):
                self._installed_current = False
                self._current_manifest = None
                self.install_button.set_sensitive(self.current_info is not None)
                self.install_button.set_label("Install Package")
                self.install_button.remove_css_class("destructive-action")
                self.install_button.add_css_class("suggested-action")
        self.refresh_installed()
        return False

    # ------------------------------------------------------------------ about

    def show_about(self) -> None:
        about = Adw.AboutDialog(
            application_name=APP_NAME,
            application_icon=APP_ID,
            developer_name="eabkju",
            version=APP_VERSION,
            comments=APP_SUMMARY + ".",
            website=APP_WEBSITE,
            issue_url=f"{APP_WEBSITE}/issues",
            license_type=Gtk.License.MIT_X11,
            copyright="© 2026 eabkju",
            developers=["eabkju"],
        )
        about.present(self)


class PakForgeApplication(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self.window: PakForgeWindow | None = None
        self.connect("startup", self._on_startup)
        self.connect("activate", self._on_activate)
        self.connect("open", self._on_open)

    def _on_startup(self, _app) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            theme = Gtk.IconTheme.get_for_display(display)
            # Development convenience: use the icon straight from the source tree.
            dev_icons = Path(__file__).resolve().parent.parent.parent / "data" / "icons"
            if dev_icons.is_dir():
                theme.add_search_path(str(dev_icons))
        self.set_accels_for_action("app.quit", ["<primary>q"])

    def _ensure_window(self) -> PakForgeWindow:
        if self.window is None:
            self.window = PakForgeWindow(self)
            self.window.connect("close-request", self._on_close_request)
        return self.window

    def _on_close_request(self, _window) -> bool:
        # Let the window close; worker processes finish on their own.
        return False

    def _on_activate(self, _app) -> None:
        window = self._ensure_window()
        window.present()

    def _on_open(self, _app, files, _n_files, _hint) -> None:
        window = self._ensure_window()
        window.present()
        if files:
            path = files[0].get_path()
            if path:
                window.load_file(path)


def main(files: list[str] | None = None) -> int:
    app = PakForgeApplication()
    argv = ["pakforge", *(files or [])]
    return int(app.run(argv) or 0)


__all__ = ["main", "PakForgeApplication", "PakForgeWindow"]
