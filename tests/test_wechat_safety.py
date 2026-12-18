"""Regression tests: never launch/treat WeChat's uninstaller as WeChat."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from luozi_v2 import tools


class WechatSafetyTests(unittest.TestCase):
    def test_uninstaller_title_is_never_wechat(self):
        self.assertTrue(tools._looks_like_uninstaller("卸载微信"))
        self.assertTrue(tools._looks_like_uninstaller("Uninstall WeChat"))
        self.assertFalse(tools._looks_like_uninstaller("微信"))
        self.assertFalse(tools._app_matches("wechat", {"title": "卸载微信", "class_name": ""}, "Uninstall.exe"))
        self.assertTrue(tools._app_matches("wechat", {"title": "微信", "class_name": ""}, "Weixin.exe"))
        self.assertTrue(tools._app_matches("wechat", {"title": "微信", "class_name": "WeChatMainWndForPC"}, "Weixin.exe"))

    def test_resolver_skips_uninstall_shortcut_and_prefers_exact_app(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            appdata = base / "Roaming"
            progdata = base / "ProgramData"
            # Uninstaller appears first alphabetically and contains 微信 in its name.
            d = progdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "微信"
            d.mkdir(parents=True)
            (d / "卸载微信.lnk").write_bytes(b"fake-uninstaller-lnk")
            (d / "微信.lnk").write_bytes(b"fake-wechat-lnk")
            empty = base / "empty"
            empty.mkdir()
            env = {
                "ProgramFiles": str(empty),
                "ProgramFiles(x86)": str(empty),
                "LOCALAPPDATA": str(empty),
                "APPDATA": str(appdata),
                "ProgramData": str(progdata),
            }
            with patch.dict(os.environ, env, clear=False):
                resolved = tools._resolve_wechat_launch()
            self.assertIsNotNone(resolved)
            kind, path = resolved
            self.assertEqual(kind, "lnk")
            self.assertEqual(Path(path).name, "微信.lnk")
            self.assertNotIn("卸载", Path(path).name)

    def test_only_uninstaller_shortcut_present_returns_none(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            d = base / "ProgramData" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "微信"
            d.mkdir(parents=True)
            (d / "卸载微信.lnk").write_bytes(b"fake-uninstaller-lnk")
            empty = base / "empty"
            empty.mkdir()
            env = {
                "ProgramFiles": str(empty),
                "ProgramFiles(x86)": str(empty),
                "LOCALAPPDATA": str(empty),
                "APPDATA": str(empty),
                "ProgramData": str(base / "ProgramData"),
            }
            with patch.dict(os.environ, env, clear=False):
                self.assertIsNone(tools._resolve_wechat_launch())


if __name__ == "__main__":
    unittest.main()
