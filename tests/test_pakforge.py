"""Unit tests for PakForge that do not need root or a display."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
TESTS = Path(__file__).resolve().parent
for entry in (str(SRC), str(TESTS)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import make_fixtures as fx  # noqa: E402
from pakforge import desktop, detect, engine, util  # noqa: E402


class UtilTests(unittest.TestCase):
    def test_human_size(self):
        self.assertEqual(util.human_size(0), "0 B")
        self.assertEqual(util.human_size(512), "512 B")
        self.assertEqual(util.human_size(1024), "1.0 KiB")
        self.assertEqual(util.human_size(1536), "1.5 KiB")
        self.assertEqual(util.human_size(1024**2), "1.0 MiB")

    def test_slugify(self):
        self.assertEqual(util.slugify("Pakit Tar"), "pakit-tar")
        self.assertEqual(util.slugify("  Foo__Bar!!  "), "foo-bar")
        self.assertEqual(util.slugify(""), "package")
        self.assertEqual(util.slugify("!!!"), "package")

    def test_strip_package_suffix(self):
        self.assertEqual(util.strip_package_suffix("PakitTar-1.0.tar.gz"), "PakitTar-1.0")
        self.assertEqual(util.strip_package_suffix("App.AppImage"), "App")
        self.assertEqual(util.strip_package_suffix("foo.deb"), "foo")
        self.assertEqual(util.strip_package_suffix("archive.tar.zst"), "archive")
        self.assertEqual(util.strip_package_suffix("plain"), "plain")

    def test_guess_version(self):
        self.assertEqual(util.guess_version("PakitTar-1.0.tar.gz"), "1.0")
        self.assertEqual(util.guess_version("App-v2.3.4-x86_64.AppImage"), "2.3.4")
        self.assertEqual(util.guess_version("no-version"), "")

    def test_first_version_token(self):
        self.assertEqual(util.first_version_token("PakitTar-1.0.tar.gz"), "PakitTar")
        self.assertEqual(util.first_version_token("app-2.1.zip"), "app")
        self.assertEqual(util.first_version_token("name"), "name")

    def test_run_helpers(self):
        self.assertEqual(util.run(["true"]).returncode, 0)
        self.assertEqual(util.run(["false"], check=False).returncode, 1)
        with self.assertRaises(util.PakforgeError):
            util.run(["false"])
        with self.assertRaises(util.PakforgeError):
            util.run(["pakforge-definitely-not-a-command"])

        lines: list[str] = []
        code = util.run_stream(["/bin/sh", "-c", "echo hello; echo world"], lines.append)
        self.assertEqual(code, 0)
        self.assertEqual(lines[1:], ["hello", "world"])

    def test_json_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "data.json"
            util.write_json_atomic(path, {"a": 1, "b": ["x"]})
            self.assertEqual(util.read_json(path), {"a": 1, "b": ["x"]})
            self.assertEqual(util.read_json(Path(tmp) / "missing.json", "fallback"), "fallback")


class DetectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="pakforge-unit-")
        cls.fixtures = fx.make_fixtures(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_detect_kind_by_magic_and_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def make(name: str, data: bytes) -> Path:
                path = root / name
                path.write_bytes(data)
                return path

            deb = make("thing.deb", b"!<arch>\ndebian-binary   fake ar member")
            self.assertEqual(detect.detect_kind(deb), "deb")
            rpm = make("thing.rpm", b"\xed\xab\xee\xdb" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(rpm), "rpm")
            appimage = make("Thing.AppImage", b"#!/bin/sh\necho hi\n")
            self.assertEqual(detect.detect_kind(appimage), "appimage")
            snap = make("thing.snap", b"hsqs" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(snap), "snap")
            flatpakref = make("thing.flatpakref", b"[Flatpak Ref]\nName=org.example.App\n")
            self.assertEqual(detect.detect_kind(flatpakref), "flatpakref")
            flatpak = make("thing.flatpak", b"not really\n")
            self.assertEqual(detect.detect_kind(flatpak), "flatpak")
            gz = make("thing.tar.gz", b"\x1f\x8b" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(gz), "tarball")
            xz = make("thing.tar.xz", b"\xfd7zXZ\x00" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(xz), "tarball")
            zst = make("thing.tar.zst", b"\x28\xb5\x2f\xfd" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(zst), "tarball")
            zipf = make("thing.zip", b"PK\x03\x04" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(zipf), "zip")
            sevenz = make("thing.7z", b"7z\xbc\xaf\x27\x1c" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(sevenz), "7z")
            rar = make("thing.rar", b"Rar!\x1a\x07\x00" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(rar), "rar")
            run = make("setup.run", b"#!/bin/sh\nexit 0\n")
            self.assertEqual(detect.detect_kind(run), "run")
            run_elf = make("setup2.run", b"\x7fELF" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(run_elf), "run")
            sh = make("install.sh", b"#!/bin/sh\necho hi\n")
            self.assertEqual(detect.detect_kind(sh), "script")
            bin_elf = make("tool.bin", b"\x7fELF" + b"\0" * 32)
            self.assertEqual(detect.detect_kind(bin_elf), "run")
            bin_script = make("tool2.bin", b"#!/bin/sh\n")
            self.assertEqual(detect.detect_kind(bin_script), "script")

            unsupported = make("setup.exe", b"MZ" + b"\0" * 32)
            with self.assertRaises(util.PakforgeError):
                detect.detect_kind(unsupported)

    def test_detect_missing_file(self):
        with self.assertRaises(util.PakforgeError):
            detect.detect("/nonexistent/path/package.deb")

    def test_detect_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "empty.deb"
            path.write_bytes(b"")
            with self.assertRaises(util.PakforgeError):
                detect.detect(path)

    def test_detect_fixture_deb(self):
        info = detect.detect(self.fixtures["deb"])
        self.assertEqual(info.kind, "deb")
        self.assertEqual(info.name, "pakit-hello")
        self.assertEqual(info.version, "1.0")
        self.assertEqual(info.arch, "all")
        self.assertIn("PakForge test package", info.description)
        self.assertGreater(info.size, 0)

    def test_detect_fixture_appimage(self):
        info = detect.detect(self.fixtures["appimage"])
        self.assertEqual(info.kind, "appimage")
        self.assertTrue(info.name)
        self.assertEqual(info.version, "3.0")

    def test_detect_fixture_archives(self):
        tar = detect.detect(self.fixtures["tarball"])
        self.assertEqual(tar.kind, "tarball")
        zipped = detect.detect(self.fixtures["zip"])
        self.assertEqual(zipped.kind, "zip")
        script = detect.detect(self.fixtures["script"])
        self.assertEqual(script.kind, "script")
        self.assertTrue(script.extra.get("needs_trust"))

    def test_detect_fixture_unsupported(self):
        with self.assertRaises(util.PakforgeError):
            detect.detect(Path(self.tmp.name) / "unsupported.exe")

    def test_flatpakref_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "org.example.App.flatpakref"
            ref.write_text(
                "[Flatpak Ref]\nTitle=Example App\nName=org.example.App\n"
                "Branch=stable\nUrl=https://dl.flathub.org/repo/\n",
                encoding="utf-8",
            )
            info = detect.detect(ref)
            self.assertEqual(info.kind, "flatpakref")
            self.assertEqual(info.name, "Example App")
            self.assertEqual(info.extra.get("app_id"), "org.example.App")
            self.assertEqual(info.extra.get("branch"), "stable")


class DesktopTests(unittest.TestCase):
    def test_parse_and_rewrite_exec(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "app.desktop"
            path.write_text(
                "[Desktop Entry]\nType=Application\nName=Demo\nName[de]=Demo DE\n"
                "Exec=demo --flag %U\nIcon=demo\nCategories=Utility;\n",
                encoding="utf-8",
            )
            data = desktop.parse_desktop_file(path)
            self.assertEqual(data["Name"], "Demo")
            self.assertEqual(data["Name[de]"], "Demo DE")
            self.assertEqual(data["Exec"], "demo --flag %U")

        binary = Path("/opt/demo/bin/demo")
        self.assertEqual(
            desktop.rewrite_exec("demo --flag %U", binary),
            "/opt/demo/bin/demo --flag %U",
        )
        self.assertEqual(
            desktop.rewrite_exec("env FOO=1 demo --flag", binary),
            "env FOO=1 /opt/demo/bin/demo --flag",
        )
        spaced = Path("/opt/my app/demo")
        self.assertIn("'/opt/my app/demo'", desktop.rewrite_exec("demo", spaced))

    def test_install_desktop_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "applications"
            entry = desktop.install_desktop_entry(
                applications_dir=apps,
                slug="demo",
                name="Demo App",
                exec_line="/opt/demo/bin/demo %U",
                icon="demo",
                comment="A demo app",
                categories="Utility;",
                template={
                    "Type": "Application",
                    "Name": "Demo App",
                    "Comment": "Template comment",
                    "Exec": "old-command",
                    "Icon": "old-icon",
                    "NoDisplay": "true",
                    "Hidden": "true",
                    "Actions": "new-window",
                    "X-Custom": "kept",
                },
            )
            self.assertTrue(entry.name.endswith("demo.desktop"))
            data = desktop.parse_desktop_file(entry)
            self.assertEqual(data["Name"], "Demo App")
            self.assertEqual(data["Exec"], "/opt/demo/bin/demo %U")
            self.assertEqual(data["TryExec"], "/opt/demo/bin/demo")
            self.assertEqual(data["Icon"], "demo")
            self.assertEqual(data["X-PakForge-Managed"], "true")
            self.assertEqual(data["X-Custom"], "kept")
            for removed in ("NoDisplay", "Hidden", "Actions"):
                self.assertNotIn(removed, data)
            self.assertEqual(desktop.validate_desktop_file(entry), [])

    def test_find_desktop_and_icons(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            (root / "share/applications").mkdir(parents=True)
            (root / "share/applications/demo.desktop").write_text(
                "[Desktop Entry]\nType=Application\nName=Demo\nExec=demo\nIcon=demo\n",
                encoding="utf-8",
            )
            self.assertEqual(desktop.find_desktop_file(root).name, "demo.desktop")

            (root / "demo.png").write_bytes(fx.make_png())
            (root / ".DirIcon").write_bytes(fx.make_png())
            data = desktop.parse_desktop_file(root / "share/applications/demo.desktop")
            icon = desktop.find_icon(root, data, "demo")
            self.assertIsNotNone(icon)
            self.assertTrue(icon.exists())

            icons_root = Path(tmp) / "icons/hicolor"
            installed = desktop.install_icon(icon, icons_root, "demo")
            self.assertEqual(installed, icons_root / "256x256/apps/demo.png")
            self.assertTrue(installed.exists())

            svg_src = Path(tmp) / "demo.svg"
            svg_src.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
            installed_svg = desktop.install_icon(svg_src, icons_root, "demo")
            self.assertEqual(installed_svg, icons_root / "scalable/apps/demo.svg")

    def test_rewrite_exec_keeps_arguments_and_quotes_spaces(self):
        line = desktop.rewrite_exec("demo %F", Path("/opt/demo dir/demo"))
        self.assertEqual(line, "'/opt/demo dir/demo' %F")


class EngineHelperTests(unittest.TestCase):
    def test_app_root_single_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "App-1.0/bin").mkdir(parents=True)
            self.assertEqual(engine._app_root(root), root / "App-1.0")

            (root / "__MACOSX").mkdir()
            self.assertEqual(engine._app_root(root), root / "App-1.0")

            (root / "README").write_text("hi", encoding="utf-8")
            self.assertEqual(engine._app_root(root), root)

    def test_safe_zip_dest_blocks_traversal(self):
        base = Path("/tmp/pakforge-test-base")
        with self.assertRaises(util.PakforgeError):
            engine._safe_zip_dest(base, "../evil")
        with self.assertRaises(util.PakforgeError):
            engine._safe_zip_dest(base, "/etc/passwd")
        self.assertEqual(
            engine._safe_zip_dest(base, "app/bin/tool"), Path("/tmp/pakforge-test-base/app/bin/tool")
        )

    def test_choose_executable_prefers_bin_named_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Demo-1.0"
            (root / "bin").mkdir(parents=True)
            (root / "lib").mkdir()
            binary = root / "bin/demo"
            binary.write_text("#!/bin/sh\necho demo\n", encoding="utf-8")
            binary.chmod(0o755)
            other = root / "helper"
            other.write_text("#!/bin/sh\necho helper\n", encoding="utf-8")
            other.chmod(0o755)
            libfile = root / "lib/run"
            libfile.write_text("#!/bin/sh\n", encoding="utf-8")
            libfile.chmod(0o755)
            self.assertEqual(engine._choose_executable(root, "demo", "Demo"), binary)

    def test_choose_executable_finds_stripped_executable_bit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Demo"
            root.mkdir()
            binary = root / "demo"
            binary.write_text("#!/bin/sh\necho demo\n", encoding="utf-8")
            # No execute bit, as produced by some zip extractors.
            binary.chmod(0o644)
            self.assertEqual(engine._choose_executable(root, "demo", "Demo"), binary)

    def test_manifest_roundtrip(self):
        manifest = engine.Manifest(
            id="demo",
            kind="tarball",
            name="Demo",
            version="1.0",
            scope="user",
            root="/home/u/.local/opt/demo",
            binaries=["/home/u/.local/bin/demo"],
        )
        data = manifest.to_dict()
        data["unknown_future_field"] = True  # forward compatible
        restored = engine.Manifest.from_dict(data)
        self.assertEqual(restored.id, "demo")
        self.assertEqual(restored.scope, "user")
        self.assertEqual(restored.binaries, ["/home/u/.local/bin/demo"])

    def test_unique_id_and_manifest_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            scope = engine.Scope(
                name="system",
                opt=base / "opt",
                bin=base / "bin",
                applications=base / "applications",
                icons=base / "icons",
                manifests=base / "manifests",
            )
            scope.manifests.mkdir()
            self.assertEqual(engine._unique_id("Demo App", scope), "demo-app")
            (scope.manifests / "demo-app.json").write_text("{}", encoding="utf-8")
            self.assertEqual(engine._unique_id("Demo App", scope), "demo-app-2")
            with self.assertRaises(util.PakforgeError):
                engine._manifest_path(scope, "../escape")

    def test_scope_paths(self):
        user = engine.Scope.get("user")
        system = engine.Scope.get("system")
        self.assertTrue(str(user.opt).endswith("/.local/opt"))
        self.assertEqual(str(system.opt), "/opt")
        self.assertEqual(str(system.bin), "/usr/local/bin")
        self.assertEqual(str(system.applications), "/usr/share/applications")
        with self.assertRaises(util.PakforgeError):
            engine.Scope.get("bogus")

    def test_install_requires_root_for_system(self):
        if util.is_root():
            self.skipTest("running as root")
        with self.assertRaises(util.PakforgeError):
            engine.install_package("/nonexistent/file.deb", "system")


class CliParserTests(unittest.TestCase):
    def test_parser(self):
        from pakforge.cli import build_parser

        parser = build_parser()
        args = parser.parse_args(["install", "a.deb", "b.tar.gz", "--user"])
        self.assertEqual(args.command, "install")
        self.assertEqual(args.files, ["a.deb", "b.tar.gz"])
        self.assertTrue(args.user)
        self.assertFalse(args.yes)

        args = parser.parse_args(["uninstall", "demo", "--yes"])
        self.assertEqual(args.command, "uninstall")
        self.assertEqual(args.id, "demo")
        self.assertTrue(args.yes)

        args = parser.parse_args(["list", "--json"])
        self.assertTrue(args.json)
        args = parser.parse_args(["info", "x.deb", "--json"])
        self.assertTrue(args.json)

        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parser.parse_args(["install", "x.deb", "--user", "--system"])

    def test_worker_command_keeps_pythonpath_in_dev_mode(self):
        from pakforge import elevate

        cmd = elevate.worker_command(["--action", "uninstall", "--id", "x"], elevate="direct")
        self.assertIn("_worker", cmd)
        self.assertEqual(cmd[-1], "x")
        if not elevate.INSTALLED_LAUNCHER.exists():
            self.assertIn("env", cmd)
            self.assertTrue(any(str(arg).startswith("PYTHONPATH=") for arg in cmd))


if __name__ == "__main__":
    unittest.main()
