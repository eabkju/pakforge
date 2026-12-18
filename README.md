# PakForge

**A desktop package installer for Debian and other Linux systems.** Open or drop a package file, PakForge installs it, creates a launcher with icon, and registers it in your application list so you can start it like any other app. Everything it installs can be uninstalled again from the **Installed** page.

[![CI](https://github.com/eabkju/pakforge/actions/workflows/ci.yml/badge.svg)](https://github.com/eabkju/pakforge/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

![PakForge install window](docs/screenshots/install.png)

Built for **Debian 13 (trixie)** with Python 3, GTK 4 and libadwaita. Works on other modern Debian/Ubuntu-based distributions as well.

## Features

- **One app for many formats** — `.deb`, AppImage, tarballs, `.zip`, `.7z`, `.rar`, `.snap`, Flatpak, `.rpm`, `.run`, `.bin` and `.sh` installers.
- **Drop or open** — drag a package onto the window, use **Choose Package…**, or right-click a file and pick *Open With → PakForge*.
- **Registers apps in the app list** — installs a freedesktop `.desktop` entry, icon and command shortcut, then refreshes the desktop, icon and MIME caches.
- **AppImage without FUSE** — AppImages are extracted, so they run on systems that only ship libfuse3.
- **Smart archive handling** — tarballs and zip files are inspected for `.desktop` files, icons and executables; `Exec=`, `Icon=`, `TryExec=` and working directory are rewritten to the installed location.
- **Two install scopes** — system-wide (`/opt`, `/usr/local/bin`, `/usr/share/applications`) or per-user (`~/.local/...`).
- **Uninstall from the GUI or CLI** — PakForge keeps a manifest of everything it installs.
- **Polkit integration** — GUI installations authenticate through `pkexec` with a dedicated polkit action; the CLI uses `sudo` (or root directly).
- **Headless CLI** — the same engine is available as `pakforge install`, `uninstall`, `list` and `info`, with `--json` output.

## Screenshots

| Install | Installed apps |
| --- | --- |
| ![Install page](docs/screenshots/install.png) | ![Installed page](docs/screenshots/installed.png) |

## Supported formats

| Format | Extensions | What PakForge does | Needs |
| --- | --- | --- | --- |
| Debian package | `.deb` | Installs with `apt-get install ./file.deb`, resolving dependencies | `apt`, `dpkg` |
| AppImage | `.AppImage` | Extracts the AppImage into `/opt/<id>` (or `~/.local/opt/<id>`), creates a launcher for `AppRun` | — |
| Tar archive | `.tar.gz`, `.tgz`, `.tar.xz`, `.txz`, `.tar.bz2`, `.tbz2`, `.tar.zst`, `.tzst`, `.tar`, `.tar.lz`, `.tar.lzma` | Extracts safely, reads the bundled `.desktop` file, installs icon and app, links the main executable into `/usr/local/bin` (or `~/.local/bin`) | `zstd` for `.tar.zst` |
| Zip | `.zip` | Same as tar archives; executable permissions are restored from the zip metadata | — |
| 7-Zip | `.7z` | Extracts and installs like a tar archive | `7zip` |
| RAR | `.rar` | Extracts and installs like a tar archive | `unrar-free` or `libarchive-tools` |
| Snap | `.snap` | `snap install --dangerous` | `snapd` |
| Flatpak | `.flatpak`, `.flatpakref`, `.flatpakrepo` | `flatpak install` (system or user scope) | `flatpak` |
| RPM | `.rpm` | Converts to a `.deb` with `alien` and installs it with `apt-get` | `alien`, `rpm` |
| Self-extracting installer | `.run`, `.bin` | Runs the installer as administrator | explicit confirmation |
| Shell installer | `.sh` | Runs the script with `/bin/sh` as administrator | explicit confirmation |

> **Trust warning:** `.run`, `.bin` and `.sh` installers execute arbitrary code with administrator privileges, and package maintainer scripts in `.deb`/`.rpm` do the same. PakForge asks for confirmation before running executable installers. Only install files from sources you trust.

Not supported: Arch Linux packages (`.pkg.tar.zst`), Gentoo builds, Windows/macOS installers, or raw source code. Tarballs without an executable are installed as application data and reported as "no launcher detected".

## Install

### Requirements

- Debian 13 (trixie) or a recent Debian/Ubuntu derivative with GTK 4 and libadwaita ≥ 1.5
- Python ≥ 3.11, `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`
- `pkexec` (polkit) for graphical authentication, `desktop-file-utils` and `shared-mime-info`

### From a release `.deb`

Download `pakforge_1.0.0_all.deb` from [Releases](https://github.com/eabkju/pakforge/releases) and install it:

```sh
sudo apt install ./pakforge_1.0.0_all.deb
```

Or build it yourself:

```sh
sudo apt install dpkg-deb
make deb
sudo apt install ./dist/pakforge_1.0.0_all.deb
```

### From source with the install script

```sh
git clone https://github.com/eabkju/pakforge.git
cd pakforge
sudo ./install.sh
```

`install.sh` installs the required apt dependencies, copies PakForge to `/usr/lib/pakforge`, adds `/usr/bin/pakforge`, the desktop entry, icon, AppStream metadata, MIME types and the polkit policy. Set `PAKFORGE_SKIP_DEPS=1` to skip the apt step.

### Run from the source tree without installing

```sh
sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 pkexec
./pakforge                 # opens the GUI
./pakforge file.tar.gz     # opens the GUI with a package selected
```

## Usage

### Graphical app

Open **PakForge** from your application menu and either drop a package onto the window or click **Choose Package…**. The details card shows what was detected; pick **All users (system)** or **Only me (current user)** where supported and click **Install** (or **Run Installer…** for `.run`/`.sh`).

- Opening a package from a file manager: right-click → **Open With…** → **PakForge**. PakForge registers MIME associations for `.deb`, `.rpm`, `.AppImage`, `.snap`, Flatpak files, tar/zip/7z/rar archives, `.run`, `.bin` and `.sh`.
- Packaged `.deb`/`.rpm`/`.snap` installs are system-wide only. Flatpak, AppImage, archives and installers support both scopes.
- After installation the app should appear in your desktop's application list/grid. If a desktop environment caches icons aggressively, log out and back in once.
- The **Installed** page lists everything PakForge installed with a trash button to uninstall it. Uninstalling a `.deb` uses `apt-get remove` and leaves automatically installed dependencies and config files in place.

### Command line

```sh
pakforge                                   # open the GUI
pakforge ./app.deb                         # open the GUI with app.deb loaded
pakforge install ./app.deb ./tool.tar.gz   # install one or more packages
pakforge install --user ./Pakit.AppImage   # install for the current user only
pakforge install --yes ./installer.run     # allow an installer script unattended
pakforge uninstall <id>                    # uninstall by id shown in 'pakforge list'
pakforge uninstall --user <id>             # uninstall a per-user package
pakforge list                              # table of installed packages
pakforge list --json                       # machine-readable output
pakforge info ./package.zip                # show detected metadata
```

System-wide CLI installs use `sudo`; per-user installs never elevate.

### Where files go

| | System scope (`--system`, default) | User scope (`--user`) |
| --- | --- | --- |
| Application files | `/opt/<id>/` | `~/.local/opt/<id>/` |
| Command shortcut | `/usr/local/bin/<name>` | `~/.local/bin/<name>` |
| Desktop entry | `/usr/share/applications/<id>.desktop` | `~/.local/share/applications/<id>.desktop` |
| Icon | `/usr/share/icons/hicolor/.../<id>.*` | `~/.local/share/icons/hicolor/.../<id>.*` |
| PakForge manifest | `/var/lib/pakforge/manifests/<id>.json` | `~/.local/share/pakforge/manifests/<id>.json` |

`.deb`, `.rpm`, `.snap` and system Flatpaks are managed by their native package managers; PakForge only stores a manifest pointing at the package name/ID.

### Remove PakForge itself

```sh
sudo ./uninstall.sh
# or, if installed from the .deb:
sudo apt remove pakforge
```

Apps installed with PakForge stay installed. Remove them first from the Installed page or with `pakforge uninstall`. Manifests are kept so a reinstall of PakForge remembers them.

## How it works

```text
pakforge (launcher)
└── pakforge.cli           argument parsing, CLI commands, worker entry point
    ├── pakforge.gui       GTK 4 + libadwaita window (imported only for the GUI)
    ├── pakforge.elevate   runs the engine in a worker subprocess via pkexec/sudo
    ├── pakforge.engine    install/uninstall logic, manifests, cache refresh
    ├── pakforge.detect    format detection and metadata extraction
    ├── pakforge.desktop   .desktop parsing/rewriting and icon installation
    └── pakforge.util      helpers and constants
```

- **Elevation:** the GUI starts a worker (`pakforge _worker …`) through `pkexec`. A polkit action (`io.github.eabkju.PakForge.install`) provides a friendly authentication prompt and keeps credentials for the session. The CLI uses `sudo`. Per-user installs run directly as the current user.
- **Archive safety:** tar archives are extracted with Python `tarfile`'s `data` filter, which rejects absolute paths, `..` traversal, device nodes, setuid bits and links escaping the destination. Zip entries are validated before extraction. ZIP permissions are restored from the archive metadata.
- **Launcher detection:** if an archive contains a `.desktop` file, its name, comment, categories, MIME types and arguments are preserved while `Exec`, `TryExec`, `Path` and `Icon` are pointed at the installed copy. Otherwise PakForge looks for the best executable (ELF or script with shebang) matching the app name, preferring `bin/` and `usr/bin/`.
- **Icons:** `.DirIcon`, the `Icon=` target, or PNG/SVG files named like the app are installed into the hicolor theme.
- **Registration:** PakForge runs `update-desktop-database`, `gtk-update-icon-cache` and `update-mime-database` after install/uninstall as appropriate.

### Limitations

- Tarball/zip apps are installed by heuristic; an app whose launcher needs special environment variables or a wrapper script may need a manual `.desktop` edit.
- `.rpm` support via `alien` is a convenience, not a full RPM dependency resolver.
- Installer scripts (`.run`, `.sh`) can create arbitrary files that PakForge cannot track; uninstalling only removes the copied installer.
- Flatpak system installs are run with `--system` from the elevated worker.
- No download support: PakForge installs local files only.

## Development

```sh
# unit tests (no root, no display)
make test

# import/compile checks (pyflakes optional)
make lint

# GUI smoke test under Xvfb (loads packages, installs/uninstalls an AppImage for the current user)
sudo apt install xvfb
make test-gui

# full end-to-end test: installs dummy packages system-wide with sudo and removes them
make integration

# build a .deb of PakForge itself
make deb
```

Test fixtures are generated by `tests/make_fixtures.py`: a dummy `.deb` (built with `dpkg-deb`), tar.gz and zip apps, a mock `.AppImage` that supports `--appimage-extract`, and a sample installer script. No third-party test packages are needed.

```text
src/pakforge/         application source
data/                 desktop entry, AppStream metadata, icon, MIME types, polkit policy
packaging/            installed launcher and .deb builder
tests/                unit tests, fixtures, GUI smoke test, integration script
docs/screenshots/     screenshots used in this README
install.sh            install from a source checkout
uninstall.sh          remove an installed copy
Makefile              common development tasks
```

Pull requests are welcome. CI runs compile/import checks, unit tests, metadata validation and the GUI smoke test on Ubuntu 24.04, and builds the `.deb` artifact.

## License

MIT — see [LICENSE](LICENSE).
