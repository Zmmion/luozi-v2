"""Tests for luozi_v2.tools (deterministic Windows tool layer).

Fast unit tests (no real UI; well under 10s)::

    D:\\APP\\deepseek\\许愿池\\luozi\\.venv\\Scripts\\python.exe -m unittest tests.test_tools -v

Real desktop tests (open/close the real Calculator and Explorer, ~25-40s) are
opt-in so the normal unit test run stays fast and does not depend on the
desktop::

    $env:LUOZI_V2_REAL_UI = "1"
    python -m unittest tests.test_tools -v

Real tests are read-only except for the Calculator window they open/type in,
the Explorer windows they open, and closing *their own* owned windows in
``tearDown`` (``ToolBox.cleanup``).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from luozi_v2 import tools as T  # noqa: E402
from luozi_v2.tools import (  # noqa: E402
    ToolArgError,
    ToolBox,
    calculator_eval,
    normalize_app,
    normalize_expression,
    redact_sensitive,
    safe_eval,
)

UNIFORM_KEYS = {"ok", "verified", "summary", "data", "error"}
REAL_UI = os.environ.get("LUOZI_V2_REAL_UI") == "1"
WORK_DIR = r"D:\APP\deepseek\许愿池\_work"


def assert_uniform(testcase: unittest.TestCase, result: object) -> dict:
    """Assert the unified execute() result contract and return the result."""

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
    # must be JSON serialisable (tool results are fed back to the planner as JSON)
    json.dumps(result, ensure_ascii=False)
    return result


# ---------------------------------------------------------------------------
# pure arithmetic
# ---------------------------------------------------------------------------


class SafeArithmeticTests(unittest.TestCase):
    def test_standard_precedence(self):
        cases = {
            "25*4-10": 90,
            "12+34": 46,
            "2+3*4": 14,
            "(2+3)*4": 20,
            "2*(3+4)": 14,
            "-5+3": -2,
            "5--3": 8,
            "1.5+2.25": 3.75,
            "100/4": 25,
            "7*8": 56,
            "9+10": 19,
            "48/6": 8,
            "50-8": 42,
            "23+19": 42,
            "+5": 5,
            "--5": 5,
        }
        for expr, expected in cases.items():
            with self.subTest(expr=expr):
                self.assertEqual(safe_eval(expr), expected)
        self.assertAlmostEqual(safe_eval("10/3"), 10 / 3, places=12)
        self.assertAlmostEqual(safe_eval("0.1+0.2"), 0.3, places=12)
        self.assertEqual(safe_eval(" 7 * 8 "), 56)
        self.assertEqual(safe_eval("2*(3+4)-5"), 9)

    def test_calculator_standard_mode_is_left_to_right(self):
        # Windows 11 Calculator Standard mode evaluates immediately, left to
        # right, and ignores parentheses.  The real desktop probe confirmed:
        # 2+3*4 -> 20, 2*(3+4) -> 10, (10+5)/3 -> 5.
        self.assertEqual(calculator_eval("2+3*4"), 20)
        self.assertEqual(calculator_eval("2*(3+4)"), 10)
        self.assertEqual(calculator_eval("(10+5)/3"), 5)
        self.assertEqual(calculator_eval("25*4-10"), 90)
        self.assertEqual(calculator_eval("12+34"), 46)
        self.assertEqual(calculator_eval("-5+3"), -2)
        self.assertEqual(calculator_eval("5*-3"), -15)
        self.assertEqual(calculator_eval("0-3.5*2"), -7)
        self.assertAlmostEqual(calculator_eval("10/3"), 10 / 3, places=12)

    def test_fullwidth_operators_and_whitespace(self):
        self.assertEqual(normalize_expression(" 25 × 4 − 10 "), "25*4-10")
        self.assertEqual(normalize_expression("（10＋5）÷3"), "(10+5)/3")
        self.assertEqual(safe_eval("25×4−10"), 90)
        self.assertEqual(calculator_eval("100÷4"), 25)
        self.assertEqual(calculator_eval("12 ＋ 34"), 46)

    def test_rejects_non_arithmetic_input(self):
        bad = [
            "__import__('os').system('calc')",
            "open('x')",
            "1+abc",
            "2**10",
            "10%3",
            "10//3",
            "abs(-1)",
            "1e3",
            "0x10",
            "1;2",
            "1,000+2",
            "[1]+[2]",
            "1 if 1 else 2",
            "1==1",
            "not 1",
            "~1",
            "1<<2",
            "1&2",
            "1|2",
            "1^2",
            "1.2.3",
            "",
            "   ",
            "1+",
            "()",
            "(1+2",
            "1+2)",
            "*5",
            "5+*2",
        ]
        for expr in bad:
            with self.subTest(expr=expr):
                with self.assertRaises(ToolArgError):
                    safe_eval(expr)
        for expr in (None, 123, 1.5, [], {}, True):
            with self.subTest(expr=expr):
                with self.assertRaises(ToolArgError):
                    safe_eval(expr)  # type: ignore[arg-type]
        with self.assertRaises(ToolArgError):
            safe_eval("x" * 200)

    def test_division_by_zero_and_overflow(self):
        # literal division by zero fails in both evaluators
        for expr in ("1/0", "0/0", "5/0"):
            with self.subTest(expr=expr):
                with self.assertRaises(ToolArgError):
                    safe_eval(expr)
                with self.assertRaises(ToolArgError):
                    calculator_eval(expr)
        # standard precedence sees a zero denominator here...
        for expr in ("5/(2-2)", "1/(0.5-0.5)"):
            with self.subTest(expr=expr):
                with self.assertRaises(ToolArgError):
                    safe_eval(expr)
        # ...while Calculator Standard mode ignores parentheses and evaluates
        # left-to-right, so 5/(2-2) is really 5 / 2 - 2 = 0.5 there.
        self.assertEqual(calculator_eval("5/(2-2)"), 0.5)
        with self.assertRaises(ToolArgError):
            safe_eval("9" * 120 + "*" + "9" * 120)
        with self.assertRaises(ToolArgError):
            calculator_eval("9" * 120 + "*" + "9" * 120)

    def test_rejects_mutating_or_boolean_nodes(self):
        # AST whitelist: no names, calls, attributes, comparisons, power, etc.
        for expr in ("True", "False", "None", "1 and 2", "(lambda: 1)()", "a.b", "1 if True else 2"):
            with self.subTest(expr=expr):
                with self.assertRaises(ToolArgError):
                    safe_eval(expr)


class DisplayAndFormatTests(unittest.TestCase):
    def test_format_number(self):
        self.assertEqual(T._format_number(90), "90")
        self.assertEqual(T._format_number(46), "46")
        self.assertEqual(T._format_number(-5), "-5")
        self.assertEqual(T._format_number(25.0), "25")
        self.assertEqual(T._format_number(3.75), "3.75")
        self.assertEqual(T._format_number(10 / 3), "3.3333333333")
        self.assertEqual(T._format_number(-0.0), "0")

    def test_display_matches(self):
        good = [
            ("90", 90),
            ("46", 46.0),
            ("-5", -5),
            ("\u22125", -5),
            ("1,234", 1234),
            ("3.333333333333333", 10 / 3),
            ("0.3333333333333333", 1 / 3),
            ("3.75", 3.75),
            ("0", 0),
            ("0", 0.0),
            ("1.5e+30", 1.5e30),
        ]
        for display, expected in good:
            with self.subTest(display=display, expected=expected):
                self.assertTrue(T._display_matches(display, expected))
        bad = [
            ("", 0),
            ("错误", 1),
            ("Error", 1),
            ("abc", 1),
            ("90", 91),
            ("0.33", 1 / 3),
            ("46", 45),
            ("", 0.0),
            (None, 0),
        ]
        for display, expected in bad:
            with self.subTest(display=display, expected=expected):
                self.assertFalse(T._display_matches(display, expected))

    def test_button_plan_for_fallback(self):
        self.assertEqual(
            T._expression_to_button_ids("12+34"),
            [
                "clearButton",
                "num1Button",
                "num2Button",
                "plusButton",
                "num3Button",
                "num4Button",
                "equalButton",
            ],
        )
        self.assertEqual(
            T._expression_to_button_ids("-5+3"),
            ["clearButton", "num5Button", "negateButton", "plusButton", "num3Button", "equalButton"],
        )
        self.assertEqual(
            T._expression_to_button_ids("5-10"),
            ["clearButton", "num5Button", "minusButton", "num1Button", "num0Button", "equalButton"],
        )
        self.assertEqual(
            T._expression_to_button_ids("1.5+2.25"),
            [
                "clearButton",
                "num1Button",
                "decimalSeparatorButton",
                "num5Button",
                "plusButton",
                "num2Button",
                "decimalSeparatorButton",
                "num2Button",
                "num5Button",
                "equalButton",
            ],
        )
        self.assertEqual(
            T._expression_to_button_ids("10/3"),
            ["clearButton", "num1Button", "num0Button", "divideButton", "num3Button", "equalButton"],
        )
        # Standard mode has no parenthesis buttons -> caller falls back to keyboard.
        self.assertIsNone(T._expression_to_button_ids("2*(3+4)"))
        self.assertIsNone(T._expression_to_button_ids("(10+5)/3"))


class AppAliasAndRedactionTests(unittest.TestCase):
    def test_normalize_app_aliases(self):
        cases = {
            "计算器": "calculator",
            "Calculator": "calculator",
            "calc": "calculator",
            "calc.exe": "calculator",
            "Windows 计算器": "calculator",
            "文件资源管理器": "explorer",
            "资源管理器": "explorer",
            "explorer.exe": "explorer",
            "File Explorer": "explorer",
            "微信": "wechat",
            "WeChat": "wechat",
            "weixin.exe": "wechat",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_app(raw), expected)

    def test_normalize_app_rejects_unknown(self):
        for raw in ("", "   ", "记事本", "notepad.exe", "Chrome", None, 123, "计算器；关机"):
            with self.subTest(raw=raw):
                with self.assertRaises(ToolArgError):
                    normalize_app(raw)

    def test_redact_sensitive(self):
        text = (
            "api_key=sk-abcdefghijklmnop123456; Authorization: Bearer abcdefgh12345678; "
            "密码：hunter2; token: zzzzzzzz9999; 普通文本 计算器 90"
        )
        safe = redact_sensitive(text)
        self.assertNotIn("sk-abcdefghijklmnop123456", safe)
        self.assertNotIn("abcdefgh12345678", safe)
        self.assertNotIn("hunter2", safe)
        self.assertNotIn("zzzzzzzz9999", safe)
        self.assertIn("计算器", safe)
        self.assertIn("90", safe)
        self.assertEqual(redact_sensitive(None), "")
        self.assertEqual(redact_sensitive(""), "")


# ---------------------------------------------------------------------------
# filesystem tools (temporary directories; no UI)
# ---------------------------------------------------------------------------


class FileListingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="luozi_v2_tools_")
        self.base = Path(self._tmp.name)
        self.dir = self.base / "目录 with space"
        self.dir.mkdir()
        for name in ("a.py", "B.py", "notes.txt", "中文文件.py", "archive.tar.gz", "z_script.PY"):
            (self.dir / name).write_text("x", encoding="utf-8")
        (self.dir / "subdir.py").mkdir()  # directory that looks like a .py file
        (self.dir / "nested").mkdir()
        (self.dir / "nested" / "inner.py").write_text("y", encoding="utf-8")
        self.tb = ToolBox()
        self.py_all = ["a.py", "B.py", "z_script.PY", "中文文件.py"]

    def tearDown(self):
        self._tmp.cleanup()

    def test_list_all_files_excludes_directories_and_sorts(self):
        r = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.dir)}))
        self.assertTrue(r["ok"])
        self.assertTrue(r["verified"])
        self.assertIsNone(r["error"])
        self.assertEqual(r["data"]["path"], os.path.normpath(str(self.dir)))
        expected = sorted(
            ["a.py", "B.py", "notes.txt", "中文文件.py", "archive.tar.gz", "z_script.PY"], key=str.casefold
        )
        self.assertEqual(r["data"]["files"], expected)
        self.assertEqual(r["data"]["total"], len(expected))
        self.assertIsNone(r["data"]["extension"])
        self.assertNotIn("subdir.py", r["data"]["files"])
        self.assertNotIn("nested", r["data"]["files"])
        self.assertNotIn("inner.py", r["data"]["files"])
        # read-only: nothing was created or modified
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), sorted(
            ["a.py", "B.py", "notes.txt", "中文文件.py", "archive.tar.gz", "z_script.PY", "subdir.py", "nested"]
        ))

    def test_extension_filter_variants(self):
        expected = sorted(self.py_all, key=str.casefold)
        for ext in (".py", "py", "*.py", ".PY", "Py"):
            with self.subTest(ext=ext):
                r = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.dir), "extension": ext}))
                self.assertTrue(r["ok"] and r["verified"])
                self.assertEqual(r["data"]["files"], expected)
                self.assertEqual(r["data"]["total"], 4)
                self.assertEqual(r["data"]["extension"], ".py")
        r = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.dir), "extension": ".txt"}))
        self.assertEqual(r["data"]["files"], ["notes.txt"])
        r = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.dir), "extension": ".json"}))
        self.assertEqual(r["data"]["files"], [])
        self.assertEqual(r["data"]["total"], 0)
        self.assertTrue(r["ok"] and r["verified"])
        for empty_ext in (None, ""):
            r = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.dir), "extension": empty_ext}))
            self.assertEqual(len(r["data"]["files"]), 6)

    def test_custom_tar_gz_extension(self):
        r = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.dir), "extension": ".tar.gz"}))
        self.assertEqual(r["data"]["files"], ["archive.tar.gz"])

    def test_explorer_list_open_false_is_filesystem_only(self):
        r = assert_uniform(
            self, self.tb.execute("explorer_list", {"path": str(self.dir), "extension": ".py", "open": False})
        )
        self.assertTrue(r["ok"] and r["verified"])
        self.assertEqual(r["data"]["files"], sorted(self.py_all, key=str.casefold))
        self.assertEqual(r["data"]["total"], 4)
        self.assertFalse(r["data"]["ui_verified"])
        self.assertIsNone(r["data"]["window"])
        self.assertFalse(r["data"]["open"])
        self.assertEqual(self.tb.owned_hwnds, set())
        # string booleans are coerced (LLM JSON sometimes quotes them)
        r2 = assert_uniform(
            self, self.tb.execute("explorer_list", {"path": str(self.dir), "extension": ".py", "open": "false"})
        )
        self.assertTrue(r2["ok"])
        self.assertFalse(r2["data"]["open"])

    def test_chinese_directory(self):
        chinese_dir = self.base / "中文目录"
        chinese_dir.mkdir()
        (chinese_dir / "报告.py").write_text("z", encoding="utf-8")
        (chinese_dir / "数据.txt").write_text("d", encoding="utf-8")
        r = assert_uniform(self, self.tb.execute("list_files", {"path": str(chinese_dir)}))
        self.assertTrue(r["ok"] and r["verified"])
        self.assertEqual(r["data"]["path"], os.path.normpath(str(chinese_dir)))
        self.assertEqual(r["data"]["files"], ["报告.py", "数据.txt"])
        r = assert_uniform(self, self.tb.execute("list_files", {"path": str(chinese_dir), "extension": ".py"}))
        self.assertEqual(r["data"]["files"], ["报告.py"])

    def test_invalid_paths_rejected(self):
        relative = "luozi-v2\\tests"
        missing = str(self.base / "does-not-exist")
        a_file = str(self.dir / "a.py")
        cases = [
            ("list_files", {"path": relative}),
            ("list_files", {"path": missing}),
            ("list_files", {"path": a_file}),
            ("list_files", {"path": ""}),
            ("list_files", {"path": "   "}),
            ("list_files", {"path": 123}),
            ("list_files", {}),
            ("explorer_list", {"path": relative}),
            ("explorer_list", {"path": missing}),
            ("explorer_list", {"path": a_file}),
        ]
        for tool, args in cases:
            with self.subTest(tool=tool, args=args):
                r = assert_uniform(self, self.tb.execute(tool, args))
                self.assertFalse(r["ok"])
                self.assertFalse(r["verified"])
                self.assertTrue(r["error"])
                self.assertEqual(self.tb.owned_hwnds, set())
                self.assertEqual(self.tb._owned_apps, {})

    def test_invalid_extension_rejected(self):
        for ext in ("a/b", r"a\b", "p*y", ".", ".py; rm -rf /", 123, ["py"]):
            with self.subTest(ext=ext):
                r = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.dir), "extension": ext}))
                self.assertFalse(r["ok"])
                self.assertTrue(r["error"])

    def test_trace_jsonl_written_and_sanitised(self):
        trace_dir = self.base / "traces"
        tb = ToolBox(trace_dir=trace_dir)
        r = tb.execute("list_files", {"path": str(self.dir), "extension": ".py"})
        self.assertTrue(r["ok"])
        tb.execute("no_such_tool", {"api_key": "sk-topsecret12345678"})
        trace_file = trace_dir / "tools_trace.jsonl"
        self.assertTrue(trace_file.is_file())
        lines = trace_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        first, second = (json.loads(line) for line in lines)
        self.assertEqual(first["tool"], "list_files")
        self.assertTrue(first["ok"] and first["verified"])
        self.assertIsInstance(first["elapsed_ms"], int)
        self.assertGreaterEqual(first["elapsed_ms"], 0)
        self.assertEqual(first["args"]["extension"], ".py")
        self.assertEqual(second["tool"], "no_such_tool")
        self.assertFalse(second["ok"])
        self.assertTrue(second["error"])
        raw = trace_file.read_text(encoding="utf-8")
        self.assertNotIn("sk-topsecret12345678", raw)
        self.assertIn("sk-***", raw)


# ---------------------------------------------------------------------------
# unified result contract + argument validation (no real UI interaction)
# ---------------------------------------------------------------------------


class ToolContractTests(unittest.TestCase):
    def setUp(self):
        self.tb = ToolBox()

    def test_toolbox_surface(self):
        self.assertIsInstance(self.tb.owned_hwnds, set)
        self.assertEqual(self.tb.owned_hwnds, set())
        self.assertTrue(callable(self.tb.execute))
        self.assertTrue(callable(self.tb.observe))
        self.assertTrue(callable(self.tb.cleanup))
        self.assertIsNone(self.tb.trace_dir)
        # exactly the documented 31 tools are registered (13 core + 5 sandbox + 9 browser + visual_click + wechat_enter + wechat_open_chat + desktop_click)
        self.assertEqual(
            set(T.TOOL_NAMES),
            {
                "get_state",
                "list_windows",
                "open_app",
                "close_app",
                "calculator_compute",
                "explorer_list",
                "list_files",
                "read_text",
                "write_text",
                "append_text",
                "rename_path",
                "delete_path",
                "browser_open",
                "browser_read",
                "browser_fill",
                "browser_select",
                "browser_click",
                "browser_close",
                "browser_new_window",
                "browser_maximize",
                "browser_pages",
                "visual_click",
                "wechat_enter",
                "wechat_open_chat",
                "desktop_click",
                "read_window",
                "press_keys",
                "type_text",
                "uia_find",
                "uia_click",
                "uia_set_text",
            },
        )
        self.assertEqual(set(T._TOOL_HANDLERS), set(T.TOOL_NAMES))
        self.assertEqual(len(T.TOOL_NAMES), 31)
        # the default sandbox root is <luozi-v2>/_sandbox (resolved)
        self.assertEqual(self.tb._sandbox_root, (ROOT / "_sandbox").resolve())

    def test_unknown_tool_is_uniform_error(self):
        r = assert_uniform(self, self.tb.execute("definitely_not_a_tool", {"x": 1}))
        self.assertFalse(r["ok"])
        self.assertFalse(r["verified"])
        self.assertIn("未知工具", r["summary"])
        self.assertIn("calculator_compute", r["data"]["available"])
        self.assertEqual(self.tb.owned_hwnds, set())

    def test_bad_name_and_bad_args_type(self):
        for name, args in ((None, {}), ("", {}), ("   ", {}), (123, {})):
            with self.subTest(name=name):
                r = assert_uniform(self, self.tb.execute(name, args))  # type: ignore[arg-type]
                self.assertFalse(r["ok"])
        for args in (["not", "a", "dict"], "not a dict", 5, True):
            with self.subTest(args=args):
                r = assert_uniform(self, self.tb.execute("list_files", args))  # type: ignore[arg-type]
                self.assertFalse(r["ok"])
                self.assertIn("dict", r["error"])

    def test_missing_required_args(self):
        cases = [
            ("open_app", {}),
            ("close_app", {}),
            ("calculator_compute", {}),
            ("explorer_list", {}),
            ("list_files", {}),
            ("press_keys", {}),
            ("type_text", {}),
            ("uia_find", {}),
            ("uia_click", {}),
            ("uia_set_text", {}),
        ]
        for tool, args in cases:
            with self.subTest(tool=tool):
                r = assert_uniform(self, self.tb.execute(tool, args))
                self.assertFalse(r["ok"])
                self.assertFalse(r["verified"])
                self.assertTrue(r["error"])
                self.assertEqual(self.tb.owned_hwnds, set())

    def test_invalid_values_never_reach_the_desktop(self):
        cases = [
            ("calculator_compute", {"expression": 123}),
            ("calculator_compute", {"expression": ""}),
            ("calculator_compute", {"expression": "1+abc"}),
            ("calculator_compute", {"expression": "__import__('os').system('calc')"}),
            ("calculator_compute", {"expression": "1/0"}),
            ("calculator_compute", {"expression": "2**10"}),
            ("calculator_compute", {"expression": "9" * 200}),
            ("calculator_compute", {"expression": "1+2", "keep_open": "maybe"}),
            ("open_app", {"app": "不存在的应用"}),
            ("open_app", {"app": "ZzzNotepadNotInstalled"}),
            ("open_app", {"app": "ZzzNoSuchApp.exe"}),
            ("open_app", {"app": ""}),
            ("open_app", {"app": 123}),
            ("close_app", {"app": "notepad.exe"}),
            ("close_app", {"app": "记事本"}),
            ("close_app", {"app": "计算器", "owned_only": "maybe"}),
            ("close_app", {"app": "计算器", "force": "maybe"}),
            ("press_keys", {"keys": "ctrl+bogus"}),
            ("press_keys", {"keys": "bogus"}),
            ("press_keys", {"keys": ""}),
            ("press_keys", {"keys": "   "}),
            ("press_keys", {"keys": "ctrl+shift"}),
            ("press_keys", {"keys": "ctrl+alt+notakey"}),
            ("press_keys", {"keys": 123}),
            ("type_text", {"text": ""}),
            ("type_text", {"text": 5}),
            ("type_text", {"text": "x" * 5000}),
            ("uia_find", {"name": "x", "window": "__no_such_window_xyz__"}),
            ("uia_find", {"name": "x", "window": ""}),
            ("uia_find", {"name": "x", "exact": "maybe"}),
            ("uia_click", {"name": "x", "window": "__no_such_window_xyz__"}),
            ("uia_click", {"name": "x", "control_type": 5}),
            ("uia_set_text", {"name": "x"}),
            ("uia_set_text", {"name": "x", "text": 5}),
            ("uia_set_text", {"name": "x", "text": "y", "window": "__no_such_window_xyz__"}),
            ("read_window", {"target": "__no_such_window_xyz__"}),
            ("read_window", {"target": 123456789}),
            ("read_window", {"target": ""}),
            ("read_window", {"target": True}),
            ("explorer_list", {"path": "relative\\dir"}),
            ("explorer_list", {"path": r"D:\APP\deepseek\许愿池\_work", "open": "maybe"}),
        ]
        for tool, args in cases:
            with self.subTest(tool=tool, args=args):
                r = assert_uniform(self, self.tb.execute(tool, args))
                self.assertFalse(r["ok"], f"{tool} {args} should fail without touching the desktop")
                self.assertFalse(r["verified"])
                self.assertTrue(r["error"])
        # none of these may have opened/adopted a window
        self.assertEqual(self.tb.owned_hwnds, set())
        self.assertEqual(self.tb._owned_apps, {})

    def test_invalid_window_reference_types(self):
        for tool, extra in (("read_window", {"target": []}), ("uia_find", {"name": "x", "window": []})):
            with self.subTest(tool=tool):
                r = assert_uniform(self, self.tb.execute(tool, extra))
                self.assertFalse(r["ok"])
                self.assertIn("窗口", r["error"])

    def test_list_windows_observation_shape(self):
        r = assert_uniform(self, self.tb.execute("list_windows"))
        self.assertTrue(r["ok"])
        self.assertTrue(r["verified"])
        self.assertIsInstance(r["data"]["windows"], list)
        for window in r["data"]["windows"]:
            self.assertIsInstance(window["hwnd"], int)
            self.assertIsInstance(window["title"], str)
            self.assertIsInstance(window["pid"], int)
            self.assertTrue(window["title"].strip())
        # lenient about unknown extra args (LLM may add harmless fields)
        r2 = assert_uniform(self, self.tb.execute("list_windows", {"unexpected": 1}))
        self.assertTrue(r2["ok"])

    def test_cleanup_with_nothing_owned_is_safe_noop(self):
        r = assert_uniform(self, self.tb.cleanup())
        self.assertTrue(r["ok"])
        self.assertTrue(r["verified"])
        self.assertEqual(r["data"]["closed"], [])
        self.assertEqual(r["data"]["remaining"], [])
        self.assertEqual(self.tb.owned_hwnds, set())

    def test_cleanup_rejects_bad_apps_argument(self):
        r = assert_uniform(self, self.tb.cleanup("计算器"))  # type: ignore[arg-type]
        self.assertFalse(r["ok"])
        r = assert_uniform(self, self.tb.cleanup(["记事本"]))
        self.assertFalse(r["ok"])


# ---------------------------------------------------------------------------
# real desktop tests (opt-in; require the real Windows Calculator / Explorer)
# ---------------------------------------------------------------------------


def _calc_windows(tb: ToolBox) -> list[dict]:
    r = tb.execute("list_windows")
    if not r["ok"]:
        return []
    return [
        w
        for w in r["data"]["windows"]
        if "计算器" in w["title"] or "calculator" in w["title"].casefold()
    ]


def _explorer_windows(tb: ToolBox) -> list[dict]:
    from luozi_v2 import _winhelp as W

    return [w for w in W.list_windows() if w.get("class_name") in ("CabinetWClass", "ExploreWClass")]


@unittest.skipUnless(REAL_UI, "real desktop test: set LUOZI_V2_REAL_UI=1 to run")
class RealDesktopTests(unittest.TestCase):
    """Drives the real Windows 11 Calculator and Explorer windows."""

    def setUp(self):
        self.tb = ToolBox()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        try:
            self.tb.cleanup()
        except Exception:
            pass

    def test_01_calculator_sequence_real(self):
        t0 = time.perf_counter()
        r1 = assert_uniform(self, self.tb.execute("calculator_compute", {"expression": "25*4-10"}))
        self.assertTrue(r1["ok"], r1)
        self.assertTrue(r1["verified"], r1)
        self.assertEqual(r1["data"]["display"], "90")
        self.assertEqual(r1["data"]["expected"], "90")
        self.assertEqual(r1["data"]["expression"], "25*4-10")
        self.assertGreater(r1["data"]["window"]["hwnd"], 0)
        self.assertIn(r1["data"]["window"]["hwnd"], self.tb.owned_hwnds)
        self.assertTrue(_calc_windows(self.tb), "calculator window should exist while keep_open=true")
        # second consecutive call must clear the previous calculation itself
        r2 = assert_uniform(self, self.tb.execute("calculator_compute", {"expression": "12+34"}))
        self.assertTrue(r2["ok"], r2)
        self.assertTrue(r2["verified"], r2)
        self.assertEqual(r2["data"]["display"], "46")
        self.assertEqual(r2["data"]["expected"], "46")
        elapsed = time.perf_counter() - t0
        print(f"\n[real] calculator_compute 25*4-10 -> {r1['data']['display']} ; 12+34 -> {r2['data']['display']} "
              f"({elapsed:.2f}s total, methods={r1['data']['method']},{r2['data']['method']})")

    def test_02_calculator_decimals_negative_division_real(self):
        cases = [
            ("10/3", None),  # checked numerically below
            ("1.5+2.25", "3.75"),
            ("5-10", "-5"),
            ("100/4", "25"),
            ("7*8", "56"),
            ("9+10", "19"),
            ("48/6", "8"),
        ]
        for expr, expected_display in cases:
            with self.subTest(expr=expr):
                r = assert_uniform(self, self.tb.execute("calculator_compute", {"expression": expr}))
                self.assertTrue(r["ok"], r)
                self.assertTrue(r["verified"], r)
                if expected_display is not None:
                    self.assertEqual(r["data"]["display"], expected_display)
                else:
                    self.assertTrue(r["data"]["display"].startswith("3.333333333333"), r["data"]["display"])
                    self.assertEqual(r["data"]["expected"], "3.3333333333")

    def test_03_calculator_precedence_and_parentheses_real(self):
        # Windows 11 Calculator Standard mode is immediate-execution: document
        # the real behaviour in the result instead of claiming math precedence.
        r = assert_uniform(self, self.tb.execute("calculator_compute", {"expression": "2+3*4"}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        self.assertEqual(r["data"]["display"], "20")
        self.assertEqual(r["data"]["expected"], "20")
        self.assertEqual(r["data"]["expected_math"], "14")
        self.assertTrue(r["data"]["precedence_sensitive"])
        self.assertIn("note", r["data"])
        r2 = assert_uniform(self, self.tb.execute("calculator_compute", {"expression": "(10+5)/3"}))
        self.assertTrue(r2["ok"] and r2["verified"], r2)
        self.assertEqual(r2["data"]["display"], "5")
        r3 = assert_uniform(self, self.tb.execute("calculator_compute", {"expression": "2*(3+4)"}))
        self.assertTrue(r3["ok"] and r3["verified"], r3)
        self.assertEqual(r3["data"]["display"], "10")

    def test_04_calculator_keep_open_false_real(self):
        r = assert_uniform(self, self.tb.execute("calculator_compute", {"expression": "48/6", "keep_open": False}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        self.assertEqual(r["data"]["display"], "8")
        self.assertTrue(r["data"]["closed"])
        self.assertEqual(_calc_windows(self.tb), [])
        hwnd = r["data"]["window"]["hwnd"]
        self.assertNotIn(hwnd, self.tb.owned_hwnds)

    def test_05_open_and_close_calculator_real(self):
        r = assert_uniform(self, self.tb.execute("open_app", {"app": "计算器"}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        hwnd = r["data"]["window"]["hwnd"]
        self.assertIn(hwnd, self.tb.owned_hwnds)
        self.assertTrue(_calc_windows(self.tb))
        c = assert_uniform(self, self.tb.execute("close_app", {"app": "计算器"}))
        self.assertTrue(c["ok"], c)
        self.assertTrue(c["verified"], c)
        self.assertEqual(c["data"]["remaining"], [])
        self.assertIn(hwnd, [item["hwnd"] for item in c["data"]["closed"]])
        self.assertNotIn(hwnd, self.tb.owned_hwnds)
        self.assertEqual(_calc_windows(self.tb), [])
        # closing again is an idempotent success
        c2 = assert_uniform(self, self.tb.execute("close_app", {"app": "计算器"}))
        self.assertTrue(c2["ok"] and c2["verified"], c2)
        self.assertEqual(c2["data"]["closed"], [])
        self.assertEqual(c2["data"]["remaining"], [])

    def test_06_explorer_list_work_real(self):
        expected = sorted(
            (entry.name for entry in os.scandir(WORK_DIR) if entry.is_file() and entry.name.casefold().endswith(".py")),
            key=str.casefold,
        )
        self.assertGreater(len(expected), 0, "fixture directory _work should contain .py files")
        t0 = time.perf_counter()
        r = assert_uniform(self, self.tb.execute("explorer_list", {"path": WORK_DIR, "extension": ".py"}))
        elapsed = time.perf_counter() - t0
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        self.assertTrue(r["data"]["ui_verified"], r)
        self.assertEqual(r["data"]["files"], expected)
        self.assertEqual(r["data"]["total"], len(expected))
        self.assertEqual(r["data"]["ui_missing_files"], [])
        self.assertEqual(r["data"]["ui_matched"], expected)
        window = r["data"]["window"]
        self.assertIsNotNone(window)
        hwnd = window["hwnd"]
        self.assertIn(hwnd, self.tb.owned_hwnds)
        self.assertTrue(r["data"]["owned"])
        self.assertIn("_work", window["title"])
        print(f"\n[real] explorer_list {WORK_DIR} .py -> {len(expected)} files, ui_verified={r['data']['ui_verified']}, "
              f"hwnd={hwnd}, {elapsed:.2f}s")
        # close only our own explorer window(s); verify none of ours remain
        c = assert_uniform(self, self.tb.execute("close_app", {"app": "文件资源管理器", "owned_only": True}))
        self.assertTrue(c["ok"], c)
        self.assertTrue(c["verified"], c)
        self.assertEqual(c["data"]["remaining"], [])
        self.assertIn(hwnd, [item["hwnd"] for item in c["data"]["closed"]])
        self.assertNotIn(hwnd, self.tb.owned_hwnds)
        from luozi_v2 import _winhelp as W

        self.assertFalse(W.is_window(hwnd) and W.is_window_visible(hwnd))

    def test_07_open_explorer_then_explorer_list_then_close_owned_real(self):
        from luozi_v2 import _winhelp as W

        baseline = {w["hwnd"] for w in _explorer_windows(self.tb)}
        r = assert_uniform(self, self.tb.execute("open_app", {"app": "文件资源管理器"}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        self.assertEqual(r["data"]["app"], "explorer")
        opened_hwnd = r["data"]["window"]["hwnd"]
        self.assertIn(opened_hwnd, self.tb.owned_hwnds)
        self.assertTrue(self.tb.owned_hwnds)
        expected = sorted(
            (entry.name for entry in os.scandir(WORK_DIR) if entry.is_file() and entry.name.casefold().endswith(".py")),
            key=str.casefold,
        )
        r2 = assert_uniform(self, self.tb.execute("explorer_list", {"path": WORK_DIR, "extension": ".py", "open": True}))
        self.assertTrue(r2["ok"], r2)
        self.assertTrue(r2["verified"], r2)
        self.assertTrue(r2["data"]["ui_verified"], r2)
        self.assertEqual(r2["data"]["files"], expected)
        used_hwnd = r2["data"]["window"]["hwnd"]
        self.assertIn(used_hwnd, self.tb.owned_hwnds)
        c = assert_uniform(self, self.tb.execute("close_app", {"app": "文件资源管理器", "owned_only": True}))
        self.assertTrue(c["ok"], c)
        self.assertTrue(c["verified"], c)
        self.assertEqual(c["data"]["remaining"], [])
        for hwnd in (opened_hwnd, used_hwnd):
            self.assertFalse(W.is_window(hwnd) and W.is_window_visible(hwnd))
        # pre-existing (non-owned) explorer windows, if any, must not be closed
        remaining = {w["hwnd"] for w in _explorer_windows(self.tb)}
        self.assertTrue(remaining <= baseline, f"non-owned explorer windows were touched: {remaining - baseline}")
        self.assertEqual(self.tb.owned_hwnds, set())

    def test_08_list_files_opens_no_window_real(self):
        before = {w["hwnd"] for w in _explorer_windows(self.tb)}
        r = assert_uniform(self, self.tb.execute("list_files", {"path": WORK_DIR, "extension": ".py"}))
        self.assertTrue(r["ok"] and r["verified"], r)
        expected = sorted(
            (entry.name for entry in os.scandir(WORK_DIR) if entry.is_file() and entry.name.casefold().endswith(".py")),
            key=str.casefold,
        )
        self.assertEqual(r["data"]["files"], expected)
        after = {w["hwnd"] for w in _explorer_windows(self.tb)}
        self.assertEqual(before, after, "list_files must not open any window")
        self.assertEqual(self.tb.owned_hwnds, set())

    def test_09_cleanup_closes_only_owned_real(self):
        r = assert_uniform(self, self.tb.execute("open_app", {"app": "计算器"}))
        self.assertTrue(r["ok"], r)
        calc_hwnd = r["data"]["window"]["hwnd"]
        r2 = assert_uniform(self, self.tb.execute("explorer_list", {"path": WORK_DIR, "extension": ".py"}))
        self.assertTrue(r2["ok"], r2)
        exp_hwnd = r2["data"]["window"]["hwnd"]
        self.assertTrue({calc_hwnd, exp_hwnd} <= self.tb.owned_hwnds)
        cleaned = assert_uniform(self, self.tb.cleanup())
        self.assertTrue(cleaned["ok"], cleaned)
        self.assertTrue(cleaned["verified"], cleaned)
        self.assertEqual(cleaned["data"]["remaining"], [])
        closed_hwnds = {item["hwnd"] for item in cleaned["data"]["closed"]}
        self.assertIn(calc_hwnd, closed_hwnds)
        self.assertIn(exp_hwnd, closed_hwnds)
        self.assertEqual(self.tb.owned_hwnds, set())
        self.assertEqual(_calc_windows(self.tb), [])

    def test_10_uia_find_click_set_text_on_calculator_real(self):
        # UIA find on the real calculator
        r = assert_uniform(self, self.tb.execute("open_app", {"app": "计算器"}))
        self.assertTrue(r["ok"], r)
        hwnd = r["data"]["window"]["hwnd"]
        f = assert_uniform(
            self,
            self.tb.execute(
                "uia_find",
                {"name": "加", "control_type": "Button", "window": "计算器", "exact": True},
            ),
        )
        self.assertTrue(f["ok"] and f["verified"], f)
        self.assertGreaterEqual(f["data"]["count"], 1)
        match = f["data"]["matches"][0]
        self.assertEqual(match["control_type"], "ButtonControl")
        self.assertEqual(match["name"], "加")
        self.assertTrue(match["automation_id"])
        self.assertIn("rect", match)
        # click the real "清除" (clear) button via Invoke
        c = assert_uniform(self, self.tb.execute("uia_click", {"name": "清除", "control_type": "Button", "window": "计算器", "exact": True}))
        self.assertTrue(c["ok"], c)
        self.assertFalse(c["verified"])  # generic click intentionally makes no business assertion
        self.assertIn(c["data"]["method"], ("invoke", "click"))
        self.assertEqual(c["data"]["clicked"]["name"], "清除")
        # keep the window owned by this toolbox so tearDown/cleanup closes it
        self.assertIn(hwnd, self.tb.owned_hwnds)

    def test_11_calculator_close_unowned_explicit_real(self):
        # close_app(owned_only=False) for calculator is allowed to close any calc window
        r = self.tb.execute("calculator_compute", {"expression": "1+2"})
        self.assertTrue(r["ok"] and r["verified"], r)
        hwnd = r["data"]["window"]["hwnd"]
        c = assert_uniform(self, self.tb.execute("close_app", {"app": "计算器", "owned_only": False}))
        self.assertTrue(c["ok"], c)
        self.assertTrue(c["verified"], c)
        self.assertEqual(_calc_windows(self.tb), [])
        self.assertNotIn(hwnd, self.tb.owned_hwnds)

    def test_12_observe_real(self):
        self.tb.execute("open_app", {"app": "计算器"})
        t0 = time.perf_counter()
        obs = self.tb.observe(max_chars=1500)
        elapsed = time.perf_counter() - t0
        self.assertIsInstance(obs, dict)
        self.assertIn("foreground", obs)
        self.assertIn("windows", obs)
        self.assertIn("uia", obs)
        self.assertIn("hwnd", obs["foreground"])
        self.assertIn("title", obs["foreground"])
        self.assertIn("pid", obs["foreground"])
        self.assertIsInstance(obs["windows"], list)
        for window in obs["windows"]:
            self.assertIn("hwnd", window)
            self.assertIn("title", window)
            self.assertIn("pid", window)
        self.assertNotIn("sk-", obs["uia"])
        self.assertTrue(obs["uia_ok"], obs.get("uia_error"))
        self.assertGreater(len(obs["uia"]), 0)
        self.assertLessEqual(len(obs["uia"]), 1500)
        print(f"\n[real] observe(1500) on calculator: {elapsed:.2f}s, {len(obs['uia'])} chars uia")


if __name__ == "__main__":
    unittest.main(verbosity=2)
