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

    def test_wechat_ui_state_classifier(self):
        self.assertEqual(tools._wechat_ui_state("微信 | 进入微信 | 切换账号 | 仅传输文件"), "landing")
        self.assertEqual(tools._wechat_ui_state("微信 | 正在进入 | 关闭"), "entering")
        self.assertEqual(tools._wechat_ui_state("微信 | 聊天 | 通讯录 | 收藏"), "main")
        self.assertEqual(tools._wechat_ui_state("微信\nWeixin\nMMUIRenderSubWindowHW"), "main_skeleton")
        self.assertEqual(tools._wechat_ui_state("微信 | 聊天 | 进入微信"), "landing")
        self.assertEqual(tools._wechat_ui_state(""), "unknown")

    def test_chat_name_normalisation_and_matching(self):
        from luozi_v2.window_vision import chat_names_match, normalize_chat_name

        self.assertEqual(normalize_chat_name("打开丹的聊天框"), "丹")
        self.assertEqual(normalize_chat_name("打开电赛小组的聊天框"), "电赛小组")
        self.assertEqual(normalize_chat_name("丹的聊天框"), "丹")
        self.assertEqual(normalize_chat_name("「电赛小组」"), "电赛小组")
        self.assertEqual(normalize_chat_name("电赛小组 (4)"), "电赛小组")
        self.assertTrue(chat_names_match("丹", "丹 (1)"))
        self.assertTrue(chat_names_match("电赛小组", "电赛小组 (4)"))
        self.assertTrue(chat_names_match("电赛小组", "电赛小组"))
        self.assertFalse(chat_names_match("丹", "电赛小组"))
        self.assertFalse(chat_names_match("", "丹"))

    def test_keep_open_is_default_and_atexit_skips_non_auto_boxes(self):
        from luozi_v2.tools import ToolBox

        tb = ToolBox()
        self.assertFalse(tb.auto_cleanup, "default must keep apps open after task/exit")
        tb2 = ToolBox(auto_cleanup=True)
        self.assertTrue(tb2.auto_cleanup)

        class FakeBox:
            def __init__(self, auto):
                self.auto_cleanup = auto
                self.owned_hwnds = {123}
                self.called = 0

            def _has_browser_activity(self):
                return False

            def cleanup(self):
                self.called += 1
                return {"ok": True}

        fake = FakeBox(False)
        tools._LIVE_TOOLBOXES.add(fake)
        try:
            tools._cleanup_at_exit()
            self.assertEqual(fake.called, 0, "default no-cleanup ToolBox must not be closed at exit")
            fake.auto_cleanup = True
            tools._cleanup_at_exit()
            self.assertEqual(fake.called, 1, "explicit auto_cleanup=True still closes at exit")
        finally:
            tools._LIVE_TOOLBOXES.discard(fake)


if __name__ == "__main__":
    unittest.main()
