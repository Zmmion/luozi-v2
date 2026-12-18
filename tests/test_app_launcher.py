"""Offline tests for generic app launch resolution (no real launching)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from luozi_v2.app_launcher import resolve_app_launch


class AppLauncherTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="luozi_v2_apps_")
        base = Path(self._td.name)
        self.menu = base / "menu"
        self.desktop = base / "desktop"
        (self.menu / "夸克").mkdir(parents=True)
        (self.desktop).mkdir(parents=True)
        (self.menu / "夸克" / "卸载夸克.lnk").write_bytes(b"uninstall")
        (self.menu / "夸克" / "夸克.lnk").write_bytes(b"app")
        (self.menu / "夸克" / "夸克网盘.lnk").write_bytes(b"cloud")
        (self.desktop / "夸克.lnk").write_bytes(b"desktop-app")
        self.roots = [("start-menu-user", self.menu), ("desktop-user", self.desktop)]

    def tearDown(self):
        self._td.cleanup()

    def test_exact_shortcut_wins_and_uninstaller_excluded(self):
        r = resolve_app_launch("夸克", roots=self.roots)
        self.assertIsNotNone(r)
        self.assertEqual(r["kind"], "lnk")
        self.assertEqual(Path(r["path"]).name, "夸克.lnk")
        self.assertEqual(r["source"], "start-menu-user")
        self.assertNotIn("卸载", r["name"])

    def test_partial_name_resolves_to_startswith_candidate(self):
        r = resolve_app_launch("夸克网", roots=self.roots)
        self.assertIsNotNone(r)
        self.assertEqual(Path(r["path"]).name, "夸克网盘.lnk")

    def test_desktop_fallback_when_not_in_menu(self):
        (self.menu / "夸克" / "夸克.lnk").unlink()
        (self.menu / "夸克" / "夸克网盘.lnk").unlink()
        r = resolve_app_launch("夸克", roots=self.roots)
        self.assertIsNotNone(r)
        self.assertEqual(r["source"], "desktop-user")
        self.assertEqual(Path(r["path"]).name, "夸克.lnk")

    def test_only_uninstaller_present_returns_none(self):
        (self.menu / "夸克" / "夸克.lnk").unlink()
        (self.menu / "夸克" / "夸克网盘.lnk").unlink()
        (self.desktop / "夸克.lnk").unlink()
        self.assertIsNone(resolve_app_launch("夸克", roots=self.roots))

    def test_explicit_exe_or_shortcut_path(self):
        exe = self.menu / "夸克" / "quark.exe"
        exe.write_bytes(b"fake-exe")
        r = resolve_app_launch(str(exe), roots=self.roots)
        self.assertIsNotNone(r)
        self.assertEqual(r["kind"], "exe")
        self.assertEqual(Path(r["path"]), exe.resolve())
        r2 = resolve_app_launch(str(self.desktop / "夸克.lnk"), roots=self.roots)
        self.assertIsNotNone(r2)
        self.assertEqual(r2["kind"], "lnk")

    def test_missing_app_returns_none(self):
        self.assertIsNone(resolve_app_launch("ZzzNoSuchApp", roots=self.roots))
        self.assertIsNone(resolve_app_launch("", roots=self.roots))
        self.assertIsNone(resolve_app_launch("卸载夸克", roots=self.roots))

    def test_trailing_app_suffix_is_handled(self):
        (self.menu / "夸克" / "夸克网盘.lnk").unlink()
        r = resolve_app_launch("夸克应用", roots=self.roots)
        self.assertIsNotNone(r)
        self.assertEqual(Path(r["path"]).name, "夸克.lnk")


if __name__ == "__main__":
    unittest.main()
