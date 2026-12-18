"""Tests for Luozi v2 visual fallback tool ``visual_click``.

Offline tests (fast; no real screen / Edge / API call; fake transport and fake
desktop hooks)::

    D:\\APP\\deepseek\\许愿池\\luozi\\.venv\\Scripts\\python.exe -m unittest tests.test_visual_tools -v

Real desktop + real vision-model tests are opt-in (they open real Edge on the
Canvas fixture, call the configured vision model API, perform a real mouse
click and close Edge afterwards)::

    $env:LUOZI_V2_REAL_UI = "1"
    python -m unittest tests.test_visual_tools -v

``LUOZI_V2_VISUAL_MODEL`` may override the primary vision model for real runs.
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from luozi_v2 import _winhelp as W  # noqa: E402
from luozi_v2 import tools as T  # noqa: E402
from luozi_v2 import visual_tools as VT  # noqa: E402
from luozi_v2.tools import ToolBox  # noqa: E402
from luozi_v2.visual_tools import (  # noqa: E402
    DEFAULT_VISUAL_MODEL,
    ENV_VISUAL_MODEL,
    FALLBACK_VISUAL_MODEL,
    VisualArgError,
    VisualParseError,
    VisualTools,
    build_visual_prompt,
    encode_png_base64,
    map_normalized_to_pixel,
    parse_visual_point,
    screen_diff,
)

REAL_UI = os.environ.get("LUOZI_V2_REAL_UI") == "1"
UNIFORM_KEYS = {"ok", "verified", "summary", "data", "error"}
EDGE_HWND = 9001
EDGE_PID = 4321
DSH_HWND = 263176
START_TARGET = "蓝底白字的「启动」按钮"
RESET_TARGET = "灰色圆角「重置」按钮"


def assert_uniform(testcase: unittest.TestCase, result: object) -> dict:
    testcase.assertIsInstance(result, dict, f"result must be dict, got {type(result)!r}")
    testcase.assertTrue(UNIFORM_KEYS <= set(result), f"missing keys: {UNIFORM_KEYS - set(result)}")
    testcase.assertIsInstance(result["ok"], bool)
    testcase.assertIsInstance(result["verified"], bool)
    testcase.assertIsInstance(result["summary"], str)
    testcase.assertTrue(result["summary"].strip(), "summary must be non-empty")
    testcase.assertIsInstance(result["data"], dict)
    testcase.assertTrue(result["error"] is None or isinstance(result["error"], str))
    if result["ok"]:
        testcase.assertIsNone(result["error"], "ok=True must have error=None")
    else:
        testcase.assertFalse(result["verified"], "ok=False must have verified=False")
        testcase.assertTrue(result["error"], "ok=False must carry an error message")
    json.dumps(result, ensure_ascii=False)
    return result


def _msedge_pids() -> set[int]:
    return {
        int(proc["pid"])
        for proc in W.list_processes()
        if str(proc.get("name") or "").casefold() == "msedge.exe"
    }


# ---------------------------------------------------------------------------
# pure helpers: reply parsing
# ---------------------------------------------------------------------------


class VisualPointParsingTests(unittest.TestCase):
    def test_dict_and_fenced_json(self):
        cases = [
            ('{"x": 500, "y": 300}', 500, 300),
            ('```json\n{"x": 512, "y": 300}\n```', 512, 300),
            ('```\n{"x": 600, "y": 400}\n```', 600, 400),
            ('坐标如下：{"x": 610, "y": 420} 以上', 610, 420),
            ('{"x": 500.0, "y": 1000}', 500, 1000),
            ('{"x": 0, "y": 0}', 0, 0),
            ('{"x": 1000, "y": 1000}', 1000, 1000),
            ('{"x": "512", "y": "300"}', 512, 300),
        ]
        for reply, x, y in cases:
            with self.subTest(reply=reply):
                self.assertEqual(parse_visual_point(reply), {"x": float(x), "y": float(y)})

    def test_gui_plus_array_ranges(self):
        cases = [
            ('{"x": [400, 600], "y": [200, 300]}', 500, 250),
            ('{"x": [400, 600], "y": 300}', 500, 300),
            ('{"x": 500, "y": [200, 300]}', 500, 250),
            ('{"x": [[400, 600]], "y": [[200, 300]]}', 500, 250),
            ('{"x": [500, 500], "y": [300, 300]}', 500, 300),
        ]
        for reply, x, y in cases:
            with self.subTest(reply=reply):
                self.assertEqual(parse_visual_point(reply), {"x": float(x), "y": float(y)})

    def test_other_reply_shapes(self):
        cases = [
            ('{"point": [512, 300]}', 512, 300),
            ('{"center": {"x": 100, "y": 200}}', 100, 200),
            ('{"bbox": [400, 200, 600, 400]}', 500, 300),
            ('[512, 300]', 512, 300),
            ('[[400, 200, 600, 400]]', 500, 300),
            ('{"result": {"x": 321, "y": 123}}', 321, 123),
            ('{"points": [[111, 222], [333, 444]]}', 111, 222),
            ('{"coordinates": [800, 400]}', 800, 400),
            ('x=420, y=330', 420, 330),
            ('中心点坐标：（500，300）', 500, 300),
            ('点位于 [760, 250] 附近', 760, 250),
        ]
        for reply, x, y in cases:
            with self.subTest(reply=reply):
                self.assertEqual(parse_visual_point(reply), {"x": float(x), "y": float(y)})

    def test_malformed_missing_bracket_pair_variants_seen_in_real_replies(self):
        # Real gui-plus / qwen3-vl replies observed from the gateway sometimes
        # drop the JSON brackets: {"x": 176, 392} means point (176, 392);
        # {"x": 337, 389, "y": 394} means point (337, 389) (+ a stray y).
        cases = [
            ('{"x": 176, 392}', 176, 392),
            ('{"x": 329, 391}', 329, 391),
            ('{"x": 337, 389, "y": 394}', 337, 389),
            ('```json\n{"x": 337, 389, "y": 394}\n```', 337, 389),
            ('{"x": [177, 392]}', 177, 392),
            ('{"x": [177, 392],}', 177, 392),
        ]
        for reply, x, y in cases:
            with self.subTest(reply=reply):
                self.assertEqual(parse_visual_point(reply), {"x": float(x), "y": float(y)})

    def test_dict_and_list_objects_directly(self):
        self.assertEqual(parse_visual_point({"x": 500, "y": 300}), {"x": 500.0, "y": 300.0})
        self.assertEqual(parse_visual_point({"x": [400, 600], "y": [200, 300]}), {"x": 500.0, "y": 250.0})
        self.assertEqual(parse_visual_point([512, 300]), {"x": 512.0, "y": 300.0})

    def test_invalid_replies_raise_parse_error(self):
        bad = [
            "",
            "   ",
            "no point here",
            "{}",
            "[]",
            "[500]",
            '{"x": 500}',
            '{"y": 300}',
            '{"x": 1200, "y": 300}',
            '{"x": -5, "y": 300}',
            '{"x": 500, "y": 1001}',
            '{"x": "abc", "y": 2}',
            '{"x": [500, 1200], "y": 300}',
            '{"x": [400, 600], "y": [200, 1500]}',
            '{"x": 1200, 392}',
            '{"x": 337, 1500, "y": 394}',
            '{"bbox": [100, 200, 1200, 400]}',
            "not a number (abc, def)",
            '{"x": NaN, "y": 2}',
            "x=1500, y=300",
        ]
        for reply in bad:
            with self.subTest(reply=reply):
                with self.assertRaises(VisualParseError):
                    parse_visual_point(reply)
        for reply in (None, 123, 1.5, True):
            with self.subTest(reply=reply):
                with self.assertRaises(VisualParseError):
                    parse_visual_point(reply)  # type: ignore[arg-type]

    def test_out_of_range_message_is_readable(self):
        with self.assertRaises(VisualParseError) as ctx:
            parse_visual_point('{"x": 1500, "y": 300}')
        self.assertIn("0..1000", str(ctx.exception))
        with self.assertRaises(VisualParseError) as ctx2:
            parse_visual_point("完全看不懂的回复")
        self.assertIn("无法", str(ctx2.exception))


# ---------------------------------------------------------------------------
# pure helpers: mapping / prompt / screen diff
# ---------------------------------------------------------------------------


class VisualMappingAndDiffTests(unittest.TestCase):
    def test_map_normalized_to_pixel(self):
        self.assertEqual(map_normalized_to_pixel(500, 300, 2560, 1600), {"x": 1280, "y": 480})
        self.assertEqual(map_normalized_to_pixel(0, 0, 1000, 500), {"x": 0, "y": 0})
        # x=1000 / y=1000 clamp to the last physical pixel (never off-screen)
        self.assertEqual(map_normalized_to_pixel(1000, 1000, 1000, 500), {"x": 999, "y": 499})
        self.assertEqual(map_normalized_to_pixel(1000, 1000, 2560, 1600), {"x": 2559, "y": 1599})
        # primary-monitor origin offset (e.g. multi-monitor left/top)
        self.assertEqual(map_normalized_to_pixel(500, 500, 1000, 500, left=100, top=50), {"x": 600, "y": 300})
        self.assertEqual(map_normalized_to_pixel(250, 750, 2000, 1000, left=10, top=20), {"x": 510, "y": 770})
        self.assertEqual(map_normalized_to_pixel(500, 300, 1000, 500), {"x": 500, "y": 150})

    def test_map_rejects_invalid(self):
        for args in ((1001, 500, 1000, 500), (-1, 500, 1000, 500), (500, -0.1, 1000, 500), (500, 1001, 1000, 500)):
            with self.subTest(args=args):
                with self.assertRaises(VisualParseError):
                    map_normalized_to_pixel(*args)
        for args in ((500, 500, 0, 500), (500, 500, 1000, 0), (500, 500, -5, 500), ("x", 500, 1000, 500)):
            with self.subTest(args=args):
                with self.assertRaises((VisualParseError, VisualArgError)):
                    map_normalized_to_pixel(*args)

    def test_build_visual_prompt(self):
        prompt = build_visual_prompt(START_TARGET, 2560, 1600)
        self.assertIn(START_TARGET, prompt)
        self.assertIn("2560", prompt)
        self.assertIn("1600", prompt)
        self.assertIn("0 到 1000", prompt)
        self.assertIn("JSON", prompt)
        self.assertIn('"x"', prompt)
        self.assertIn('"y"', prompt)

    def test_screen_diff(self):
        base = Image.new("RGB", (100, 100), (255, 255, 255))
        same = base.copy()
        diff = screen_diff(base, same)
        self.assertFalse(diff["changed"])
        self.assertEqual(diff["changed_pixels"], 0)
        self.assertEqual(diff["diff_ratio"], 0.0)
        self.assertTrue(diff["comparable"])

        # 20x20 = 400 changed pixels (> threshold 16, >= 300 pixels) -> changed
        big = base.copy()
        ImageDraw.Draw(big).rectangle([0, 0, 19, 19], fill=(0, 0, 0))
        diff_big = screen_diff(base, big)
        self.assertTrue(diff_big["changed"])
        self.assertEqual(diff_big["changed_pixels"], 400)
        self.assertAlmostEqual(diff_big["diff_ratio"], 0.04, places=6)

        # 4x4 = 16 pixels: detected as changed pixels but below the noise floor
        small = base.copy()
        ImageDraw.Draw(small).rectangle([0, 0, 3, 3], fill=(0, 0, 0))
        diff_small = screen_diff(base, small)
        self.assertFalse(diff_small["changed"])
        self.assertEqual(diff_small["changed_pixels"], 16)

        # channel delta 10 <= threshold 16 -> not counted
        subtle = base.copy()
        ImageDraw.Draw(subtle).rectangle([0, 0, 19, 19], fill=(245, 245, 245))
        diff_subtle = screen_diff(base, subtle)
        self.assertEqual(diff_subtle["changed_pixels"], 0)
        self.assertFalse(diff_subtle["changed"])

        # different image sizes -> treated as changed / not comparable
        other = Image.new("RGB", (50, 50), (255, 255, 255))
        diff_size = screen_diff(base, other)
        self.assertTrue(diff_size["changed"])
        self.assertFalse(diff_size["comparable"])
        self.assertEqual(diff_size["diff_ratio"], 1.0)

        # missing frame -> no crash, not changed, error recorded
        diff_none = screen_diff(None, base)
        self.assertFalse(diff_none["changed"])
        self.assertIn("error", diff_none)

    def test_encode_png_base64(self):
        b64 = encode_png_base64(Image.new("RGB", (8, 8), (1, 2, 3)))
        self.assertTrue(b64.startswith("iVBOR"))  # PNG magic in base64
        raw = base64_decode(b64)
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
        image = Image.open(io.BytesIO(raw))
        self.assertEqual(image.size, (8, 8))


def base64_decode(text: str) -> bytes:
    import base64

    return base64.b64decode(text)


# ---------------------------------------------------------------------------
# fake model transport / fake desktop for offline execute() tests
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: Any = None, text: str = "") -> None:
        self.status_code = int(status_code)
        self._payload = {} if payload is None else payload
        self.text = text or ""

    def json(self) -> Any:
        if isinstance(self._payload, BaseException):
            raise self._payload
        return self._payload


def chat_ok(content: str, *, usage: dict | None = None, latency_ms: int = 12) -> FakeResponse:
    return FakeResponse(
        200,
        {
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": usage or {"prompt_tokens": 100, "completion_tokens": 10},
        },
    )


class FakeTransport:
    """Scripted transport for luozi_v2.llm.LLMClient; records every request."""

    def __init__(self, replies: list) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []

    def __call__(self, url, headers, json, timeout):  # noqa: A002 - matches transport signature
        self.calls.append({"url": url, "headers": dict(headers or {}), "json": json, "timeout": timeout})
        if not self.replies:
            raise AssertionError("FakeTransport: no scripted reply left")
        item = self.replies.pop(0)
        if isinstance(item, BaseException):
            raise item
        if callable(item):
            return item(url, headers, json, timeout)
        return item


class FakeBrowser:
    """Duck-typed stand-in for BrowserTools used by VisualTools only."""

    def __init__(
        self,
        *,
        live: bool = True,
        title: str = "Visual Canvas 评测",
        url: str = "file:///D:/APP/deepseek/luozi-v2/eval/web/canvas.html",
        text: str = "未启动",
        pids=(EDGE_PID,),
    ) -> None:
        self.live = live
        self.title = title
        self.url = url
        self.text = text
        self.pids = list(pids)
        self.observe_calls = 0
        self.error: str | None = None

    def is_live(self) -> bool:
        return self.live

    def active_edge_pids(self) -> list[int]:
        return list(self.pids) if self.live else []

    def observe(self, *, max_text: int = 1200) -> dict:
        self.observe_calls += 1
        if self.error:
            return {
                "title": "",
                "url": "",
                "text": "",
                "inputs": [],
                "selects": [],
                "checkboxes": [],
                "buttons": [],
                "links": [],
                "error": self.error,
            }
        return {
            "title": self.title,
            "url": self.url,
            "text": self.text[:max_text],
            "inputs": [],
            "selects": [],
            "checkboxes": [],
            "buttons": [],
            "links": [],
        }


class FakeDesktop:
    """Fake windows/focus/screenshot/click hooks for offline visual_click tests."""

    def __init__(
        self,
        *,
        browser: FakeBrowser,
        width: int = 1000,
        height: int = 500,
        left: int = 0,
        top: int = 0,
        window_bounds: dict | None = None,
        fg: int = EDGE_HWND,
        focus_works: bool = True,
        click_effect: str = "dom",
    ) -> None:
        self.browser = browser
        self.fg = int(fg)
        self.focus_works = bool(focus_works)
        self.focus_calls: list[tuple[int, float]] = []
        self.foreground_calls = 0
        self.screen = {"left": int(left), "top": int(top), "width": int(width), "height": int(height), "backend": "fake"}
        self.size = (int(width), int(height))
        self.window_bounds = dict(window_bounds or {"x": int(left), "y": int(top), "width": int(width), "height": int(height)})
        self.clicks: list[tuple[int, int]] = []
        self.capture_calls = 0
        self.click_effect = click_effect
        self.before_img = Image.new("RGB", self.size, (255, 255, 255))
        self.after_img = self._after_image() if click_effect in ("screen", "both") else self.before_img
        self.clicked = False

    def _after_image(self):
        img = Image.new("RGB", self.size, (255, 255, 255))
        ImageDraw.Draw(img).rectangle([10, 10, 50, 50], fill=(0, 0, 0))  # 41x41 = 1681 px
        return img

    def capture(self):
        self.capture_calls += 1
        return (self.after_img if self.clicked else self.before_img), dict(self.screen)

    def windows(self):
        return [
            {
                "hwnd": DSH_HWND,
                "title": "查找 Git 上的 Freefall — DeepSeek Harness",
                "pid": 3420,
                "class_name": "Chrome_WidgetWin_1",
                "bounds": {"x": 0, "y": 0, "width": 1000, "height": 500},
                "is_foreground": self.fg == DSH_HWND,
            },
            {
                "hwnd": EDGE_HWND,
                "title": "Visual Canvas 评测 - Microsoft Edge",
                "pid": EDGE_PID,
                "class_name": "Chrome_WidgetWin_1",
                "bounds": dict(self.window_bounds),
                "is_foreground": self.fg == EDGE_HWND,
            },
        ]

    def foreground(self) -> int:
        self.foreground_calls += 1
        return self.fg

    def focus(self, hwnd, timeout: float = 2.5) -> bool:
        self.focus_calls.append((int(hwnd), float(timeout)))
        if self.focus_works and int(hwnd) == EDGE_HWND:
            self.fg = EDGE_HWND
            return True
        return False

    def window_info(self, hwnd):
        for window in self.windows():
            if int(window["hwnd"]) == int(hwnd):
                return window
        return {}

    def click(self, px: int, py: int) -> dict:
        self.clicks.append((int(px), int(py)))
        self.clicked = True
        if self.click_effect in ("dom", "both"):
            self.browser.text = "已启动"
        return {"method": "fake-rmb", "moved": True, "left_down": True, "left_up": True}


def make_visual(
    *,
    browser: FakeBrowser | None = None,
    desktop: FakeDesktop | None = None,
    replies: list | None = None,
    api_key: str | None = "test-key",
    **kwargs,
):
    """Build (VisualTools, browser, desktop, transport) wired to fakes."""

    browser = browser if browser is not None else FakeBrowser()
    desktop = desktop if desktop is not None else FakeDesktop(browser=browser)
    transport = FakeTransport(replies if replies is not None else [chat_ok('{"x": 500, "y": 500}')])
    vt = VisualTools(
        browser=browser,
        transport=transport,
        api_key=api_key,
        capture_fn=desktop.capture,
        click_fn=desktop.click,
        windows_fn=desktop.windows,
        focus_fn=desktop.focus,
        foreground_fn=desktop.foreground,
        window_info_fn=desktop.window_info,
        sleep_fn=lambda _seconds: None,
        **kwargs,
    )
    return vt, browser, desktop, transport


# ---------------------------------------------------------------------------
# offline visual_click tests
# ---------------------------------------------------------------------------


class VisualClickOfflineTests(unittest.TestCase):
    def test_success_dom_change_with_gui_plus_dict(self):
        vt, browser, desktop, transport = make_visual(replies=[chat_ok('{"x": 500, "y": 500}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        d = r["data"]
        self.assertEqual(d["target"], START_TARGET)
        self.assertEqual(d["model"], DEFAULT_VISUAL_MODEL)
        self.assertEqual(d["model_requested"], DEFAULT_VISUAL_MODEL)
        self.assertFalse(d["fallback_used"])
        self.assertEqual(d["models_tried"], [DEFAULT_VISUAL_MODEL, FALLBACK_VISUAL_MODEL])
        self.assertEqual(d["point_norm"], {"x": 500.0, "y": 500.0})
        self.assertEqual(d["point_px"], {"x": 500, "y": 250})
        self.assertEqual(d["screen"]["width"], 1000)
        self.assertEqual(d["screen"]["height"], 500)
        self.assertEqual(d["image_size"], {"width": 1000, "height": 500})
        self.assertTrue(d["changed"])
        self.assertTrue(d["dom_changed"])
        self.assertFalse(d["screen_changed"])
        self.assertGreaterEqual(d["before_after_diff"], 0.0)
        self.assertEqual(d["changed_pixels"], 0)
        self.assertEqual(d["raw_model_reply"], '{"x": 500, "y": 500}')
        self.assertEqual(d["window"]["hwnd"], EDGE_HWND)
        self.assertIn("Edge", d["window"]["title"])
        self.assertEqual(desktop.clicks, [(500, 250)])
        self.assertEqual(len(d["attempts"]), 1)
        self.assertTrue(d["attempts"][0]["ok"])
        self.assertEqual(d["attempts"][0]["model"], DEFAULT_VISUAL_MODEL)
        self.assertIsInstance(d["elapsed_ms"], int)
        self.assertIn("已用视觉模型", r["summary"])
        self.assertIn(START_TARGET, r["summary"])
        self.assertIn("browser_read", r["summary"])
        self.assertIn("这不代表业务目标已达成", r["summary"])
        self.assertEqual(browser.text, "已启动")
        self.assertGreaterEqual(browser.observe_calls, 2)

        # request payload: default model, image data URL (PNG), prompt with target & 0..1000
        self.assertEqual(len(transport.calls), 1)
        call = transport.calls[0]
        self.assertTrue(call["url"].endswith("/chat/completions"), call["url"])
        self.assertEqual(call["headers"].get("Authorization"), "Bearer test-key")
        self.assertEqual(call["json"]["model"], DEFAULT_VISUAL_MODEL)
        self.assertEqual(call["json"]["stream"], False)
        self.assertEqual(call["json"]["temperature"], 0)
        messages = call["json"]["messages"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["role"], "user")
        content = messages[0]["content"]
        image_parts = [part for part in content if part.get("type") == "image_url"]
        text_parts = [part for part in content if part.get("type") == "text"]
        self.assertEqual(len(image_parts), 1)
        self.assertEqual(len(text_parts), 1)
        data_url = image_parts[0]["image_url"]["url"]
        self.assertTrue(data_url.startswith("data:image/png;base64,"), data_url[:40])
        decoded = base64_decode(data_url.split(",", 1)[1])
        self.assertEqual(decoded[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn(START_TARGET, text_parts[0]["text"])
        self.assertIn("0 到 1000", text_parts[0]["text"])
        self.assertIn("1000", text_parts[0]["text"])
        self.assertNotIn("test-key", json.dumps(r, ensure_ascii=False))

    def test_success_with_gui_plus_array_range_reply(self):
        vt, browser, desktop, transport = make_visual(
            replies=[chat_ok('```json\n{"x": [400, 600], "y": [200, 300]}\n```')]
        )
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"] and r["verified"], r)
        d = r["data"]
        # range centres: x=(400+600)/2=500, y=(200+300)/2=250 -> px (500, 125) on 1000x500
        self.assertEqual(d["point_norm"], {"x": 500.0, "y": 250.0})
        self.assertEqual(d["point_px"], {"x": 500, "y": 125})
        self.assertEqual(desktop.clicks, [(500, 125)])
        self.assertTrue(d["dom_changed"])
        self.assertEqual(d["model"], DEFAULT_VISUAL_MODEL)

    def test_qwen_fenced_json_fallback_after_http_error(self):
        replies = [
            FakeResponse(500, {"error": "gui-plus unavailable"}, text="gui-plus unavailable"),
            chat_ok('```json\n{"x": 420, "y": 360}\n```'),
        ]
        vt, browser, desktop, transport = make_visual(replies=replies)
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"] and r["verified"], r)
        d = r["data"]
        self.assertEqual(d["model_requested"], DEFAULT_VISUAL_MODEL)
        self.assertEqual(d["model"], FALLBACK_VISUAL_MODEL)
        self.assertTrue(d["fallback_used"])
        self.assertEqual(len(d["attempts"]), 2)
        self.assertFalse(d["attempts"][0]["ok"])
        self.assertIn("模型调用失败", d["attempts"][0]["error"])
        self.assertIn("500", d["attempts"][0]["error"])
        self.assertTrue(d["attempts"][1]["ok"])
        self.assertIn("回退", r["summary"])
        self.assertEqual([c["json"]["model"] for c in transport.calls], [DEFAULT_VISUAL_MODEL, FALLBACK_VISUAL_MODEL])
        # 420/1000*1000=420, 360/1000*500=180
        self.assertEqual(d["point_px"], {"x": 420, "y": 180})
        self.assertEqual(desktop.clicks, [(420, 180)])
        self.assertEqual(d["raw_model_reply"], '```json\n{"x": 420, "y": 360}\n```')

    def test_parse_error_triggers_fallback_then_success(self):
        replies = [
            chat_ok('{"x": 1500, "y": 500}'),  # out of range for gui-plus
            chat_ok('{"x": 500, "y": 200}'),
        ]
        vt, browser, desktop, transport = make_visual(replies=replies)
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"] and r["verified"], r)
        d = r["data"]
        self.assertTrue(d["fallback_used"])
        self.assertEqual(d["model"], FALLBACK_VISUAL_MODEL)
        self.assertFalse(d["attempts"][0]["ok"])
        self.assertIn("解析失败", d["attempts"][0]["error"])
        self.assertIn("0..1000", d["attempts"][0]["error"])
        self.assertEqual(len(transport.calls), 2)
        self.assertEqual(d["point_px"], {"x": 500, "y": 100})
        self.assertEqual(desktop.clicks, [(500, 100)])

    def test_both_models_invalid_returns_readable_failure_and_no_click(self):
        replies = [
            chat_ok('{"x": 2000, "y": 500}'),
            chat_ok("抱歉，我找不到目标（没有坐标）"),
        ]
        vt, browser, desktop, transport = make_visual(replies=replies)
        r = assert_uniform(self, vt.execute({"target": "不存在的紫色按钮"}))
        self.assertFalse(r["ok"])
        self.assertFalse(r["verified"])
        self.assertIn("未能定位目标", r["error"])
        self.assertIn("解析失败", r["error"])
        d = r["data"]
        self.assertEqual(len(d["attempts"]), 2)
        self.assertIsNone(d["point_norm"])
        self.assertIsNone(d["point_px"])
        self.assertFalse(d["changed"])
        self.assertEqual(d["before_after_diff"], 0.0)
        self.assertTrue(d["raw_model_reply"])
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(desktop.capture_calls, 1)
        self.assertEqual(len(transport.calls), 2)

    def test_timeout_and_network_errors_are_readable(self):
        import requests

        with mock.patch("luozi_v2.llm.time.sleep", lambda _s: None):
            replies = [requests.exceptions.Timeout("read timed out"), requests.exceptions.Timeout("read timed out")]
            vt, browser, desktop, transport = make_visual(replies=replies)
            r = assert_uniform(self, vt.execute({"target": START_TARGET, "model": FALLBACK_VISUAL_MODEL}))
        self.assertFalse(r["ok"])
        self.assertFalse(r["verified"])
        self.assertIn("模型调用失败", r["error"])
        self.assertIn("Timeout", r["error"])
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(len(r["data"]["attempts"]), 1)
        self.assertFalse(r["data"]["attempts"][0]["ok"])
        self.assertEqual(len(transport.calls), 2)  # LLMClient retried the network error once

        with mock.patch("luozi_v2.llm.time.sleep", lambda _s: None):
            replies = [
                FakeResponse(400, {"error": "bad request"}),
                FakeResponse(400, {"error": "bad request"}),
            ]
            vt2, browser2, desktop2, transport2 = make_visual(replies=replies)
            r2 = assert_uniform(self, vt2.execute({"target": START_TARGET}))
        self.assertFalse(r2["ok"])
        self.assertIn("HTTP 400", r2["error"])
        self.assertEqual(desktop2.clicks, [])
        self.assertEqual(len(r2["data"]["attempts"]), 2)
        self.assertEqual([c["json"]["model"] for c in transport2.calls], [DEFAULT_VISUAL_MODEL, FALLBACK_VISUAL_MODEL])

    def test_no_api_key_readable_and_no_side_effects(self):
        vt, browser, desktop, transport = make_visual(replies=[], api_key="")
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertFalse(r["verified"])
        self.assertIn("API Key", r["error"])
        self.assertIn("DASHSCOPE_API_KEY", r["error"])
        self.assertEqual(transport.calls, [])
        self.assertEqual(desktop.capture_calls, 0)
        self.assertEqual(desktop.clicks, [])

        # api_key=None -> load_api_key() at call time; patched to empty for offline test
        with mock.patch("luozi_v2.visual_tools.load_api_key", return_value=""):
            vt2, browser2, desktop2, transport2 = make_visual(replies=[], api_key=None)
            r2 = assert_uniform(self, vt2.execute({"target": START_TARGET}))
        self.assertFalse(r2["ok"])
        self.assertIn("API Key", r2["error"])
        self.assertEqual(transport2.calls, [])
        self.assertEqual(desktop2.clicks, [])

    def test_env_and_explicit_model_override(self):
        # env override -> primary model is qwen3-vl-plus, no fallback duplicate
        with mock.patch.dict(os.environ, {ENV_VISUAL_MODEL: FALLBACK_VISUAL_MODEL}, clear=False):
            vt, browser, desktop, transport = make_visual(replies=[chat_ok('{"x": 100, "y": 100}')])
            r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertEqual(r["data"]["model_requested"], FALLBACK_VISUAL_MODEL)
        self.assertEqual(r["data"]["model"], FALLBACK_VISUAL_MODEL)
        self.assertEqual(r["data"]["models_tried"], [FALLBACK_VISUAL_MODEL])
        self.assertEqual([c["json"]["model"] for c in transport.calls], [FALLBACK_VISUAL_MODEL])

        # explicit model argument wins over env (and still names qwen as fallback)
        with mock.patch.dict(os.environ, {ENV_VISUAL_MODEL: "env-model-ignored"}, clear=False):
            vt2, browser2, desktop2, transport2 = make_visual(replies=[chat_ok('{"x": 200, "y": 200}')])
            r2 = assert_uniform(self, vt2.execute({"target": START_TARGET, "model": "my-vision-model"}))
        self.assertTrue(r2["ok"] and r2["verified"], r2)
        self.assertEqual(r2["data"]["model_requested"], "my-vision-model")
        self.assertEqual(r2["data"]["model"], "my-vision-model")
        self.assertEqual(r2["data"]["models_tried"], ["my-vision-model", FALLBACK_VISUAL_MODEL])
        self.assertEqual([c["json"]["model"] for c in transport2.calls], ["my-vision-model"])

        # explicit custom model failing -> falls back to qwen3-vl-plus
        vt3, browser3, desktop3, transport3 = make_visual(
            replies=[FakeResponse(500, {"error": "nope"}), chat_ok('{"x": 300, "y": 300}')]
        )
        r3 = assert_uniform(self, vt3.execute({"target": START_TARGET, "model": "my-vision-model"}))
        self.assertTrue(r3["ok"] and r3["verified"], r3)
        self.assertEqual(r3["data"]["model"], FALLBACK_VISUAL_MODEL)
        self.assertTrue(r3["data"]["fallback_used"])
        self.assertEqual([c["json"]["model"] for c in transport3.calls], ["my-vision-model", FALLBACK_VISUAL_MODEL])

    def test_argument_validation_no_side_effects(self):
        vt, browser, desktop, transport = make_visual(replies=[])
        bad_args = [
            {},
            {"target": ""},
            {"target": "   "},
            {"target": 123},
            {"target": "x" * 400},
            {"target": START_TARGET, "timeout": 0},
            {"target": START_TARGET, "timeout": 999},
            {"target": START_TARGET, "timeout": "10"},
            {"target": START_TARGET, "timeout": True},
            {"target": START_TARGET, "model": 5},
            {"target": START_TARGET, "model": "   "},
        ]
        for args in bad_args:
            with self.subTest(args=str(args)[:70]):
                r = assert_uniform(self, vt.execute(args))
                self.assertFalse(r["ok"])
                self.assertIn("参数错误", r["summary"])
                self.assertTrue(r["error"])
        r = assert_uniform(self, vt.execute("not a dict"))  # type: ignore[arg-type]
        self.assertFalse(r["ok"])
        self.assertEqual(transport.calls, [])
        self.assertEqual(desktop.capture_calls, 0)
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(browser.observe_calls, 0)

    def test_refuses_without_live_browser(self):
        browser = FakeBrowser(live=False)
        desktop = FakeDesktop(browser=browser)
        vt, _, _, transport = make_visual(browser=browser, desktop=desktop, replies=[])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertFalse(r["verified"])
        self.assertIn("browser_open", r["error"])
        self.assertIn("浏览器会话", r["error"])
        self.assertEqual(transport.calls, [])
        self.assertEqual(desktop.capture_calls, 0)
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(desktop.focus_calls, [])

        # browser=None is refused the same way
        vt_none = VisualTools(browser=None, transport=FakeTransport([]), api_key="k")
        r_none = assert_uniform(self, vt_none.execute({"target": START_TARGET}))
        self.assertFalse(r_none["ok"])
        self.assertIn("浏览器会话", r_none["error"])

    def test_refuses_when_no_owned_edge_window(self):
        browser = FakeBrowser(pids=[])
        desktop = FakeDesktop(browser=browser)
        dsh_only = [w for w in desktop.windows() if w["hwnd"] == DSH_HWND]
        transport = FakeTransport([chat_ok('{"x": 500, "y": 500}')])
        vt = VisualTools(
            browser=browser,
            transport=transport,
            api_key="test-key",
            capture_fn=desktop.capture,
            click_fn=desktop.click,
            windows_fn=lambda: dsh_only,
            focus_fn=desktop.focus,
            foreground_fn=desktop.foreground,
            window_info_fn=desktop.window_info,
            sleep_fn=lambda _s: None,
        )
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertIn("Edge 窗口", r["error"])
        self.assertIn("取消", r["error"])
        self.assertEqual(transport.calls, [])
        self.assertEqual(desktop.capture_calls, 0)
        self.assertEqual(desktop.clicks, [])

    def test_focuses_our_edge_when_foreground_is_dsh(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, fg=DSH_HWND, focus_works=True)
        vt, _, _, transport = make_visual(browser=browser, desktop=desktop, replies=[chat_ok('{"x": 500, "y": 500}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertTrue(desktop.focus_calls)
        self.assertEqual(desktop.focus_calls[0][0], EDGE_HWND)
        self.assertEqual(desktop.fg, EDGE_HWND)
        self.assertEqual(desktop.clicks, [(500, 250)])

    def test_refuses_when_focus_fails_and_never_clicks_dsh(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, fg=DSH_HWND, focus_works=False)
        vt, _, _, transport = make_visual(browser=browser, desktop=desktop, replies=[chat_ok('{"x": 500, "y": 500}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertIn("未能把本任务的 Edge 窗口", r["error"])
        self.assertIn("取消", r["error"])
        self.assertEqual(desktop.fg, DSH_HWND)
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(desktop.capture_calls, 0)
        self.assertEqual(transport.calls, [])

    def test_refuses_when_foreground_stolen_after_model_call(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, fg=DSH_HWND, focus_works=True)
        base_transport = FakeTransport([chat_ok('{"x": 500, "y": 500}')])
        focus_state = {"count": 0}

        def transport(url, headers, json, timeout):  # noqa: A002
            response = base_transport(url, headers, json, timeout)
            desktop.fg = DSH_HWND  # someone/something steals the foreground during the model call
            return response

        def focus(hwnd, timeout=2.5):
            focus_state["count"] += 1
            desktop.focus_calls.append((int(hwnd), float(timeout)))
            if focus_state["count"] == 1:
                desktop.fg = EDGE_HWND
                return True
            return False

        vt = VisualTools(
            browser=browser,
            transport=transport,
            api_key="test-key",
            capture_fn=desktop.capture,
            click_fn=desktop.click,
            windows_fn=desktop.windows,
            focus_fn=focus,
            foreground_fn=desktop.foreground,
            window_info_fn=desktop.window_info,
            sleep_fn=lambda _s: None,
        )
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertIn("定位完成后前台窗口已不是本任务的 Edge 窗口", r["error"])
        self.assertIn("取消点击", r["error"])
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(desktop.capture_calls, 1)
        self.assertEqual(focus_state["count"], 2)
        # the model was still called and its point is recorded as evidence
        self.assertEqual(r["data"]["point_norm"], {"x": 500.0, "y": 500.0})
        self.assertEqual(r["data"]["point_px"], {"x": 500, "y": 250})

    def test_refuses_point_outside_edge_window(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, window_bounds={"x": 0, "y": 0, "width": 500, "height": 250})
        vt, _, _, transport = make_visual(browser=browser, desktop=desktop, replies=[chat_ok('{"x": 900, "y": 900}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertIn("落在目标 Edge 窗口范围", r["error"])
        self.assertIn("取消点击", r["error"])
        self.assertEqual(r["data"]["point_norm"], {"x": 900.0, "y": 900.0})
        self.assertEqual(r["data"]["point_px"], {"x": 900, "y": 450})
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(desktop.capture_calls, 1)
        self.assertEqual(len(transport.calls), 1)

    def test_click_dispatched_but_no_change_is_ok_but_not_verified(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, click_effect="none")
        vt, _, _, _ = make_visual(browser=browser, desktop=desktop, replies=[chat_ok('{"x": 500, "y": 500}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"], r)
        self.assertFalse(r["verified"])
        d = r["data"]
        self.assertFalse(d["changed"])
        self.assertFalse(d["dom_changed"])
        self.assertFalse(d["screen_changed"])
        self.assertEqual(d["before_after_diff"], 0.0)
        self.assertEqual(d["changed_pixels"], 0)
        self.assertEqual(d["point_px"], {"x": 500, "y": 250})
        self.assertEqual(desktop.clicks, [(500, 250)])
        self.assertIn("未检测到", r["summary"])
        self.assertIn("browser_read", r["summary"])
        self.assertEqual(browser.text, "未启动")

    def test_screen_only_change_sets_verified(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, click_effect="screen")
        vt, _, _, _ = make_visual(browser=browser, desktop=desktop, replies=[chat_ok('{"x": 10, "y": 10}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        d = r["data"]
        self.assertTrue(d["changed"])
        self.assertTrue(d["screen_changed"])
        self.assertFalse(d["dom_changed"])
        self.assertEqual(d["changed_pixels"], 1681)
        self.assertAlmostEqual(d["before_after_diff"], 1681 / 500000, places=6)
        self.assertEqual(desktop.clicks, [(10, 5)])
        self.assertIn("截图", r["summary"])

    def test_screen_and_dom_change_both(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, click_effect="both")
        vt, _, _, _ = make_visual(browser=browser, desktop=desktop, replies=[chat_ok('{"x": 500, "y": 500}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertTrue(r["data"]["dom_changed"])
        self.assertTrue(r["data"]["screen_changed"])
        self.assertEqual(len(r["data"]["changed_basis"]), 2)

    def test_click_exception_is_reported(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser)

        def failing_click(px, py):
            raise RuntimeError("mouse blocked by test")

        transport = FakeTransport([chat_ok('{"x": 500, "y": 500}')])
        vt = VisualTools(
            browser=browser,
            transport=transport,
            api_key="test-key",
            capture_fn=desktop.capture,
            click_fn=failing_click,
            windows_fn=desktop.windows,
            focus_fn=desktop.focus,
            foreground_fn=desktop.foreground,
            window_info_fn=desktop.window_info,
            sleep_fn=lambda _s: None,
        )
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertFalse(r["verified"])
        self.assertIn("点击派发失败", r["error"])
        self.assertIn("mouse blocked by test", r["error"])
        self.assertEqual(r["data"]["point_px"], {"x": 500, "y": 250})
        self.assertEqual(desktop.capture_calls, 1)  # no after-capture after a failed click
        self.assertEqual(desktop.clicks, [])

    def test_physical_pixel_mapping_with_monitor_offset(self):
        browser = FakeBrowser()
        desktop = FakeDesktop(browser=browser, left=100, top=50, width=1000, height=500)
        vt, _, _, _ = make_visual(browser=browser, desktop=desktop, replies=[chat_ok('{"x": 500, "y": 500}')])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertEqual(r["data"]["screen"]["left"], 100)
        self.assertEqual(r["data"]["screen"]["top"], 50)
        self.assertEqual(r["data"]["point_px"], {"x": 600, "y": 300})
        self.assertEqual(desktop.clicks, [(600, 300)])

    def test_observe_error_is_reported_without_click(self):
        browser = FakeBrowser()
        browser.error = "page crashed"
        desktop = FakeDesktop(browser=browser)
        vt, _, _, transport = make_visual(browser=browser, desktop=desktop, replies=[])
        r = assert_uniform(self, vt.execute({"target": START_TARGET}))
        self.assertFalse(r["ok"])
        self.assertIn("页面不可读", r["error"])
        self.assertEqual(transport.calls, [])
        self.assertEqual(desktop.clicks, [])
        self.assertEqual(desktop.capture_calls, 0)

    def test_toolbox_registers_and_refuses_without_browser_real_desktop_untouched(self):
        before = _msedge_pids()
        with tempfile.TemporaryDirectory(prefix="luozi_v2_visual_") as tmp:
            tb = ToolBox(sandbox_root=tmp)
            self.assertIn("visual_click", T.TOOL_NAMES)
            self.assertEqual(set(T._TOOL_HANDLERS), set(T.TOOL_NAMES))
            self.assertEqual(T._TOOL_HANDLERS["visual_click"], "_tool_visual_click")
            self.assertEqual(len(T.TOOL_NAMES), 25)
            self.assertIs(tb._visual.browser, tb._browser)
            # missing target -> 参数错误 without touching browser/model/desktop
            r = assert_uniform(self, tb.execute("visual_click", {}))
            self.assertFalse(r["ok"])
            self.assertIn("参数错误", r["summary"])
            self.assertTrue(r["error"])
            # valid target but no active browser session -> safety refusal (no model call)
            r2 = assert_uniform(self, tb.execute("visual_click", {"target": START_TARGET}))
            self.assertFalse(r2["ok"])
            self.assertFalse(r2["verified"])
            self.assertIn("browser_open", r2["error"])
            self.assertIn("浏览器会话", r2["error"])
            self.assertEqual(tb.owned_hwnds, set())
            self.assertFalse(tb._browser.is_live())
        self.assertEqual(_msedge_pids(), before, "offline visual_click refusals must not launch Edge")

    def test_toolbox_handler_routes_to_injected_visual_tools(self):
        with tempfile.TemporaryDirectory(prefix="luozi_v2_visual_") as tmp:
            tb = ToolBox(sandbox_root=tmp)
            vt, browser, desktop, transport = make_visual(replies=[chat_ok('{"x": 500, "y": 500}')])
            tb._visual = vt
            r = assert_uniform(self, tb.execute("visual_click", {"target": START_TARGET}))
            self.assertTrue(r["ok"] and r["verified"], r)
            self.assertEqual(r["data"]["point_px"], {"x": 500, "y": 250})
            self.assertEqual(desktop.clicks, [(500, 250)])
            self.assertEqual(len(transport.calls), 1)


# ---------------------------------------------------------------------------
# real desktop + real vision model tests (opt-in)
# ---------------------------------------------------------------------------


def _cleanup_box(box: ToolBox | None) -> None:
    if box is None:
        return
    try:
        browser = getattr(box, "_browser", None)
        if browser is not None:
            if browser.has_activity():
                box.cleanup()
            # last resort: only terminate Edge PIDs recorded as owned by this session
            for pid in browser.active_edge_pids():
                W.terminate_process(pid)
        time.sleep(0.15)
    except Exception:
        pass


@unittest.skipUnless(REAL_UI, "real visual test: set LUOZI_V2_REAL_UI=1 to run real Edge + vision model")
class VisualRealTests(unittest.TestCase):
    """Real Edge Canvas page + real vision model + real mouse click."""

    def setUp(self):
        self._baseline_edge = _msedge_pids()
        self.tb = ToolBox()
        self.addCleanup(lambda: _cleanup_box(self.tb))

    def _assert_no_new_edge(self, context: str = ""):
        deadline = time.monotonic() + 3.0
        remaining = _msedge_pids() - self._baseline_edge
        while remaining and time.monotonic() < deadline:
            time.sleep(0.1)
            remaining = _msedge_pids() - self._baseline_edge
        self.assertEqual(remaining, set(), f"Edge process(es) left behind {context}: {remaining}")

    def _open_canvas(self, box: ToolBox) -> tuple[dict, float]:
        started = time.perf_counter()
        r = box.execute("browser_open", {"fixture": "canvas"})
        elapsed = time.perf_counter() - started
        r = assert_uniform(self, r)
        self.assertLess(elapsed, 10.0, f"browser_open canvas took {elapsed:.2f}s (must be <10s)")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        self.assertEqual(r["data"]["title"], "Visual Canvas 评测")
        self.assertTrue(r["data"]["url"].endswith("canvas.html"), r["data"]["url"])
        self.assertIn("未启动", r["data"]["text"])
        self.assertEqual(r["data"]["inputs"], [], "canvas page has no DOM inputs")
        self.assertEqual(r["data"]["buttons"], [], "canvas page has no DOM buttons (must use visual fallback)")
        return r, elapsed

    @staticmethod
    def _describe(result: dict) -> str:
        d = result["data"]
        return json.dumps(
            {
                "ok": result["ok"],
                "verified": result["verified"],
                "model": d.get("model"),
                "model_requested": d.get("model_requested"),
                "fallback_used": d.get("fallback_used"),
                "point_norm": d.get("point_norm"),
                "point_px": d.get("point_px"),
                "screen": d.get("screen"),
                "window_bounds": d.get("window_bounds"),
                "changed": d.get("changed"),
                "dom_changed": d.get("dom_changed"),
                "screen_changed": d.get("screen_changed"),
                "before_after_diff": d.get("before_after_diff"),
                "changed_pixels": d.get("changed_pixels"),
                "elapsed_ms": d.get("elapsed_ms"),
                "attempts": d.get("attempts"),
                "raw_model_reply": d.get("raw_model_reply"),
                "click": d.get("click"),
                "changed_basis": d.get("changed_basis"),
            },
            ensure_ascii=False,
        )

    def test_01_canvas_visual_click_start_then_reset_real(self):
        opened, open_s = self._open_canvas(self.tb)

        # Confirm through the DOM that the Canvas has no clickable DOM button and state is 未启动.
        started = time.perf_counter()
        rd = assert_uniform(self, self.tb.execute("browser_read", {}))
        read_s = time.perf_counter() - started
        self.assertLess(read_s, 10.0)
        self.assertTrue(rd["ok"] and rd["verified"], rd)
        self.assertIn("未启动", rd["data"]["text"])
        self.assertEqual(rd["data"]["buttons"], [])
        self.assertEqual(rd["data"]["inputs"], [])
        self.assertEqual(rd["data"]["links"], [])

        # --- visual_click the blue 「启动」 button (no DOM selector exists) ---
        started = time.perf_counter()
        v = self.tb.execute("visual_click", {"target": START_TARGET})
        v_s = time.perf_counter() - started
        v = assert_uniform(self, v)
        self.assertLess(v_s, 10.0, f"visual_click 启动 took {v_s:.2f}s (must be <10s)")
        self.assertTrue(v["ok"], v)
        self.assertTrue(v["verified"], v)
        d = v["data"]
        self.assertEqual(d["target"], START_TARGET)
        self.assertIn(d["model"], (DEFAULT_VISUAL_MODEL, FALLBACK_VISUAL_MODEL))
        self.assertIn(d["model_requested"], (DEFAULT_VISUAL_MODEL, FALLBACK_VISUAL_MODEL))
        self.assertEqual(d["models_tried"][0], d["model_requested"])
        self.assertTrue(d["point_norm"] is not None and d["point_px"] is not None)
        self.assertTrue(0.0 <= float(d["point_norm"]["x"]) <= 1000.0, d["point_norm"])
        self.assertTrue(0.0 <= float(d["point_norm"]["y"]) <= 1000.0, d["point_norm"])
        self.assertIsInstance(d["point_px"]["x"], int)
        self.assertIsInstance(d["point_px"]["y"], int)
        self.assertGreater(d["screen"]["width"], 0)
        self.assertGreater(d["screen"]["height"], 0)
        self.assertEqual(d["image_size"]["width"], d["screen"]["width"])
        self.assertEqual(d["image_size"]["height"], d["screen"]["height"])
        self.assertTrue(d["changed"], v)
        self.assertTrue(d["dom_changed"], v)
        self.assertIsInstance(d["before_after_diff"], float)
        self.assertGreaterEqual(d["before_after_diff"], 0.0)
        self.assertTrue(d["raw_model_reply"].strip())
        self.assertTrue(d["attempts"])
        self.assertTrue(any(a["ok"] for a in d["attempts"]))
        print(
            f"\n[visual-real] browser_open canvas {open_s:.2f}s; browser_read {read_s:.2f}s (buttons=[], 未启动)\n"
            f"[visual-real] visual_click 启动 {v_s:.2f}s -> {self._describe(v)}"
        )

        # --- verify the business state through the DOM after the visual click ---
        started = time.perf_counter()
        rd2 = assert_uniform(self, self.tb.execute("browser_read", {}))
        read2_s = time.perf_counter() - started
        self.assertLess(read2_s, 10.0)
        self.assertTrue(rd2["ok"] and rd2["verified"], rd2)
        self.assertIn("已启动", rd2["data"]["text"], rd2["data"]["text"])
        self.assertNotIn("未启动", rd2["data"]["text"])
        self.assertNotIn("未点中按钮", rd2["data"]["text"])
        print(f"[visual-real] after click browser_read {read2_s:.2f}s: text contains 已启动")

        # --- optional second target: grey 「重置」 button resets the state ---
        started = time.perf_counter()
        v2 = self.tb.execute("visual_click", {"target": RESET_TARGET})
        v2_s = time.perf_counter() - started
        v2 = assert_uniform(self, v2)
        self.assertLess(v2_s, 10.0, f"visual_click 重置 took {v2_s:.2f}s (must be <10s)")
        self.assertTrue(v2["ok"], v2)
        self.assertTrue(v2["verified"], v2)
        rd3 = assert_uniform(self, self.tb.execute("browser_read", {}))
        self.assertTrue(rd3["ok"], rd3)
        self.assertIn("未启动", rd3["data"]["text"], rd3["data"]["text"])
        self.assertNotIn("已启动", rd3["data"]["text"])
        print(f"[visual-real] visual_click 重置 {v2_s:.2f}s -> {self._describe(v2)}\n[visual-real] after reset text contains 未启动")

        # --- close Edge and verify no residual process/window ---
        started = time.perf_counter()
        closed = assert_uniform(self, self.tb.execute("browser_close", {}))
        close_s = time.perf_counter() - started
        self.assertLess(close_s, 10.0, f"browser_close took {close_s:.2f}s")
        self.assertTrue(closed["ok"] and closed["verified"], closed)
        self.assertEqual(closed["data"]["remaining_edge_pids"], [])
        self._assert_no_new_edge("after test_01")
        obs = self.tb.observe(max_chars=500)
        self.assertNotIn("browser", obs)
        print(f"[visual-real] browser_close {close_s:.2f}s; no msedge.exe left; desktop windows now: {[w['title'] for w in W.list_windows()]}")

    def test_02_canvas_qwen_model_override_real(self):
        old = os.environ.get(ENV_VISUAL_MODEL)
        os.environ[ENV_VISUAL_MODEL] = FALLBACK_VISUAL_MODEL
        tb2: ToolBox | None = None
        try:
            tb2 = ToolBox()
            self.addCleanup(lambda: _cleanup_box(tb2))
            self.assertTrue(tb2._visual._resolve_models(None)[0] == FALLBACK_VISUAL_MODEL)
            self._open_canvas(tb2)
            started = time.perf_counter()
            v = tb2.execute("visual_click", {"target": START_TARGET})
            v_s = time.perf_counter() - started
            v = assert_uniform(self, v)
            self.assertLess(v_s, 10.0, f"visual_click (qwen override) took {v_s:.2f}s (must be <10s)")
            self.assertTrue(v["ok"], v)
            self.assertTrue(v["verified"], v)
            d = v["data"]
            self.assertEqual(d["model"], FALLBACK_VISUAL_MODEL)
            self.assertEqual(d["model_requested"], FALLBACK_VISUAL_MODEL)
            self.assertEqual(d["models_tried"], [FALLBACK_VISUAL_MODEL])
            self.assertFalse(d["fallback_used"])
            self.assertTrue(d["dom_changed"], v)
            self.assertTrue(d["changed"], v)
            print(f"\n[visual-real] env {ENV_VISUAL_MODEL}={FALLBACK_VISUAL_MODEL}: visual_click {v_s:.2f}s -> {self._describe(v)}")
            rd = assert_uniform(self, tb2.execute("browser_read", {}))
            self.assertTrue(rd["ok"], rd)
            self.assertIn("已启动", rd["data"]["text"], rd["data"]["text"])
            closed = assert_uniform(self, tb2.execute("browser_close", {}))
            self.assertTrue(closed["ok"] and closed["verified"], closed)
            self._assert_no_new_edge("after test_02")
        finally:
            _cleanup_box(tb2)
            if old is None:
                os.environ.pop(ENV_VISUAL_MODEL, None)
            else:
                os.environ[ENV_VISUAL_MODEL] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
