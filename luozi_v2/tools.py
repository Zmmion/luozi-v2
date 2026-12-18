"""Luozi v2 deterministic Windows tool layer.

The planner (a strong LLM) never clicks pixels; it emits structured tool
calls and this module performs them deterministically and reports *verified*
state assertions:

* Win32 (ctypes) for window enumeration / foreground / focus / close;
* UI Automation (``uiautomation``) for reading, finding, clicking and setting
  text, executed on a dedicated worker thread with per-call timeouts;
* the filesystem for directory listings (never modified);
* a safe AST-based arithmetic evaluator (no ``eval``) plus real keystrokes
  into the Windows 11 Calculator, verified against the UIA display value.

Public API
----------
``ToolBox(trace_dir=None)``
    ``execute(name, args=None) -> dict``  unified result
    ``observe(max_chars=3000) -> dict``   foreground + windows + foreground UIA text
    ``cleanup(apps=None) -> dict``        close windows owned by this instance
    ``owned_hwnds: set[int]``             hwnds opened/adopted by this instance

Unified ``execute`` result::

    {"ok": bool, "verified": bool, "summary": str, "data": {...}, "error": str|None}

``ok`` means the operation was carried out without error.  ``verified`` is a
real post-condition assertion (foreground == target window, calculator display
== expected value, no visible window left after close, ...); it is never set
optimistically.  Tools whose effect cannot be asserted deterministically
(``press_keys``, ``type_text``, ``uia_click``) return ``verified=False`` and say
so in the summary.
"""

from __future__ import annotations

import ast
import atexit
import datetime as _dt
import hashlib
import json
import math
import os
import re
import threading
import time
import weakref
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import _winhelp as W
from .browser_tools import BrowserTools
from .visual_tools import VisualTools, click_physical
from .window_vision import (
    chat_names_match,
    locate_target_on_screen,
    normalize_chat_name,
    read_wechat_chat,
)

DEFAULT_MAX_CHARS = 3000
MAX_MAX_CHARS = 20000
UIA_READ_TIMEOUT = 6.0
EXPLORER_UI_MAX_CHARS = 40000
MAX_EXPRESSION_CHARS = 120
MAX_TYPE_TEXT_CHARS = 4000
SANDBOX_ENV = "LUOZI_V2_SANDBOX"
TRASH_DIR_NAME = ".trash"
MAX_SANDBOX_TEXT_CHARS = 500_000
DEFAULT_READ_MAX_CHARS = 20_000
MAX_READ_MAX_CHARS = 200_000
OBSERVE_BROWSER_TEXT_LIMIT = 1200

TOOL_NAMES: tuple[str, ...] = (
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
)

_TOOL_HANDLERS: dict[str, str] = {
    "get_state": "_tool_get_state",
    "list_windows": "_tool_list_windows",
    "open_app": "_tool_open_app",
    "close_app": "_tool_close_app",
    "calculator_compute": "_tool_calculator_compute",
    "explorer_list": "_tool_explorer_list",
    "list_files": "_tool_list_files",
    "read_text": "_tool_read_text",
    "write_text": "_tool_write_text",
    "append_text": "_tool_append_text",
    "rename_path": "_tool_rename_path",
    "delete_path": "_tool_delete_path",
    "browser_open": "_tool_browser_open",
    "browser_read": "_tool_browser_read",
    "browser_fill": "_tool_browser_fill",
    "browser_select": "_tool_browser_select",
    "browser_click": "_tool_browser_click",
    "browser_close": "_tool_browser_close",
    "browser_new_window": "_tool_browser_new_window",
    "browser_maximize": "_tool_browser_maximize",
    "browser_pages": "_tool_browser_pages",
    "visual_click": "_tool_visual_click",
    "wechat_enter": "_tool_wechat_enter",
    "wechat_open_chat": "_tool_wechat_open_chat",
    "desktop_click": "_tool_desktop_click",
    "read_window": "_tool_read_window",
    "press_keys": "_tool_press_keys",
    "type_text": "_tool_type_text",
    "uia_find": "_tool_uia_find",
    "uia_click": "_tool_uia_click",
    "uia_set_text": "_tool_uia_set_text",
}

_APP_LABELS = {"calculator": "计算器", "explorer": "文件资源管理器", "wechat": "微信"}

_APP_ALIASES = {
    "计算器": "calculator",
    "calculator": "calculator",
    "calc": "calculator",
    "windows计算器": "calculator",
    "微软计算器": "calculator",
    "计算器应用": "calculator",
    "文件资源管理器": "explorer",
    "资源管理器": "explorer",
    "explorer": "explorer",
    "fileexplorer": "explorer",
    "windows资源管理器": "explorer",
    "windows文件资源管理器": "explorer",
    "文件管理器": "explorer",
    "文件浏览器": "explorer",
    "微信": "wechat",
    "wechat": "wechat",
    "weixin": "wechat",
    "微信电脑版": "wechat",
    "微信pc版": "wechat",
    "wechatpc": "wechat",
}

_BROWSER_CLASSES = {"Chrome_WidgetWin_1", "MozillaWindowClass", "IEFrame", "WebView2"}
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


class ToolArgError(ValueError):
    """Invalid or missing tool argument (reported as ok=False, never raised to caller)."""


# ---------------------------------------------------------------------------
# unified result helpers
# ---------------------------------------------------------------------------


def _result(ok: bool, verified: bool, summary: str, data: dict | None = None, error: str | None = None) -> dict:
    ok = bool(ok)
    if not ok:
        verified = False
        if not error:
            error = str(summary or "工具执行失败")
    else:
        error = None
        verified = bool(verified)
    summary_text = str(summary or "").strip()
    if not summary_text:
        summary_text = str(error) if error else ("完成" if ok else "失败")
    return {
        "ok": ok,
        "verified": verified,
        "summary": summary_text,
        "data": data if isinstance(data, dict) else {},
        "error": error,
    }


def _as_bool(value: Any, key: str, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        token = value.strip().lower()
        if token in ("true", "1", "yes", "y", "on", "是"):
            return True
        if token in ("false", "0", "no", "n", "off", "否"):
            return False
    raise ToolArgError(f"参数 {key} 必须是布尔值（true/false），收到：{value!r}")


def _get_bool(args: dict, key: str, default: bool) -> bool:
    if key not in args:
        return default
    return _as_bool(args.get(key), key, default)


def _get_int(args: dict, key: str, default: int, low: int, high: int) -> int:
    if key not in args or args[key] is None:
        return default
    value = args[key]
    if isinstance(value, bool):
        raise ToolArgError(f"参数 {key} 必须是整数，收到布尔值")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int):
        raise ToolArgError(f"参数 {key} 必须是整数，收到：{value!r}")
    if value < low or value > high:
        raise ToolArgError(f"参数 {key} 超出范围 [{low}, {high}]：{value}")
    return value


def _get_str(
    args: dict,
    key: str,
    *,
    required: bool = True,
    default: str | None = None,
    allow_empty: bool = False,
    max_len: int | None = None,
) -> str | None:
    if key not in args or args.get(key) is None:
        if required:
            raise ToolArgError(f"缺少必填参数 {key}")
        return default
    value = args[key]
    if not isinstance(value, str):
        raise ToolArgError(f"参数 {key} 必须是字符串，收到：{type(value).__name__}")
    if max_len is not None and len(value) > max_len:
        raise ToolArgError(f"参数 {key} 过长（最多 {max_len} 个字符）")
    if not allow_empty and not value.strip():
        raise ToolArgError(f"参数 {key} 不能为空")
    return value


def _get_optional_text(args: dict, key: str) -> str | None:
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolArgError(f"参数 {key} 必须是字符串或 null，收到：{type(value).__name__}")
    text = value.strip()
    return text or None


def _window_ref(args: dict, key: str) -> str | int | None:
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, bool):
        raise ToolArgError(f"参数 {key} 必须是窗口标题（字符串）、hwnd（整数）或 null")
    if isinstance(value, int):
        if value <= 0:
            raise ToolArgError(f"参数 {key} 的 hwnd 必须是正整数")
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ToolArgError(f"参数 {key} 不能为空字符串（省略或 null 表示当前前台窗口）")
        if len(text) > 200:
            raise ToolArgError(f"参数 {key} 过长（最多 200 字符）")
        return text
    raise ToolArgError(f"参数 {key} 必须是窗口标题（字符串）、hwnd（整数）或 null")


# ---------------------------------------------------------------------------
# secret redaction / trace sanitising
# ---------------------------------------------------------------------------

_SECRET_PATTERNS = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1***"),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|access[_-]?key|secret|token|password|passwd|pwd|密码|密钥)\s*[:=：]\s*)[^\s,;，；]{4,}"
        ),
        r"\1***",
    ),
)


def redact_sensitive(text: Any) -> str:
    """Best-effort redaction of API keys / tokens / passwords from observed text."""

    if text is None:
        return ""
    value = text if isinstance(text, str) else str(text)
    if not value:
        return ""
    out = value
    for pattern, replacement in _SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def _sanitize_for_trace(value: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "…"
    if isinstance(value, str):
        safe = redact_sensitive(value)
        return safe if len(safe) <= 200 else safe[:200] + "…"
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_sanitize_for_trace(item, depth + 1) for item in list(value)[:20]]
    if isinstance(value, dict):
        return {str(key): _sanitize_for_trace(item, depth + 1) for key, item in list(value.items())[:20]}
    return redact_sensitive(str(value))[:200]


# ---------------------------------------------------------------------------
# safe arithmetic (AST only; no eval)
# ---------------------------------------------------------------------------

_ALLOWED_EXPR_RE = re.compile(r"^[0-9+\-*/().\s]+$")
_EXPR_TRANSLATION = str.maketrans(
    {
        "×": "*",
        "＊": "*",
        "÷": "/",
        "／": "/",
        "−": "-",
        "－": "-",
        "–": "-",
        "—": "-",
        "＋": "+",
        "（": "(",
        "）": ")",
        "．": ".",
    }
)
_BINARY_SYMBOLS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}


def normalize_expression(expression: Any) -> str:
    """Validate + normalise an arithmetic expression (ASCII operators, no spaces)."""

    if not isinstance(expression, str):
        raise ToolArgError("expression 必须是字符串，如 25*4-10")
    raw = expression.strip()
    if not raw:
        raise ToolArgError("expression 不能为空")
    raw = raw.translate(_EXPR_TRANSLATION)
    expr = "".join(raw.split())
    if len(expr) > MAX_EXPRESSION_CHARS:
        raise ToolArgError(f"expression 过长（最多 {MAX_EXPRESSION_CHARS} 个字符）")
    if not _ALLOWED_EXPR_RE.match(expr):
        raise ToolArgError("expression 只允许数字、小数点、+ - * / 和括号（不支持字母、百分号、乘方、取模等）")
    return expr


def _parse_expression(expr: str) -> ast.Expression:
    try:
        return ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ToolArgError(f"表达式语法错误：{exc.msg or exc}") from exc
    except (ValueError, MemoryError, RecursionError) as exc:
        raise ToolArgError(f"表达式无法解析：{exc}") from exc


def _check_number_value(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ToolArgError("表达式只能包含数字常量")
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise ToolArgError("不支持非有限数字")
    return value


def _eval_standard(node: ast.AST) -> Any:
    """Evaluate with ordinary mathematical precedence (used for ``expected_math``)."""

    if isinstance(node, ast.Expression):
        return _eval_standard(node.body)
    if isinstance(node, ast.Constant):
        return _check_number_value(node.value)
    if isinstance(node, ast.UnaryOp):
        value = _eval_standard(node.operand)
        if isinstance(node.op, ast.UAdd):
            return +value
        if isinstance(node.op, ast.USub):
            return -value
        raise ToolArgError("只允许正负号一元运算")
    if isinstance(node, ast.BinOp):
        left = _eval_standard(node.left)
        right = _eval_standard(node.right)
        op = type(node.op)
        try:
            if op is ast.Add:
                result = left + right
            elif op is ast.Sub:
                result = left - right
            elif op is ast.Mult:
                result = left * right
            elif op is ast.Div:
                if right == 0:
                    raise ToolArgError("除数不能为 0")
                result = left / right
            else:
                raise ToolArgError("只允许 + - * / 运算（不支持乘方、取模、整除等）")
        except OverflowError as exc:
            raise ToolArgError("结果超出可表示范围") from exc
        return _guard_result(result)
    raise ToolArgError(f"表达式包含不允许的语法：{type(node).__name__}")


def _flatten_sequential(node: ast.AST, out: list[tuple[str, Any]]) -> None:
    """Flatten the AST in reading order, mirroring Windows Calculator's standard mode.

    Windows 11 Calculator in Standard mode is an immediate-execution calculator:
    it applies operators left-to-right (``2+3*4`` -> 20) and ignores parentheses
    (``2*(3+4)`` -> 10).  An in-order flatten of the AST reproduces exactly that
    sequence of operands/operators while still rejecting any disallowed syntax.
    """

    if isinstance(node, ast.Expression):
        _flatten_sequential(node.body, out)
        return
    if isinstance(node, ast.Constant):
        out.append(("num", _check_number_value(node.value)))
        return
    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.UAdd, ast.USub)):
            raise ToolArgError("只允许正负号一元运算")
        start = len(out)
        _flatten_sequential(node.operand, out)
        if isinstance(node.op, ast.USub):
            for index in range(start, len(out)):
                if out[index][0] == "num":
                    out[index] = ("num", -out[index][1])
                    break
            else:  # pragma: no cover - grammar guarantees a number
                raise ToolArgError("一元负号位置无效")
        return
    if isinstance(node, ast.BinOp):
        symbol = _BINARY_SYMBOLS.get(type(node.op))
        if symbol is None:
            raise ToolArgError("只允许 + - * / 运算（不支持乘方、取模、整除等）")
        _flatten_sequential(node.left, out)
        out.append(("op", symbol))
        _flatten_sequential(node.right, out)
        return
    raise ToolArgError(f"表达式包含不允许的语法：{type(node).__name__}")


def _guard_result(result: Any) -> Any:
    if isinstance(result, float):
        if math.isnan(result) or math.isinf(result):
            raise ToolArgError("结果超出可表示范围")
    if isinstance(result, int) and abs(result) > 10**100:
        raise ToolArgError("结果过大，超出计算器可显示范围")
    if abs(result) > 1e300:
        raise ToolArgError("结果过大，超出计算器可显示范围")
    return result


def _apply_operator(acc: Any, symbol: str, value: Any) -> Any:
    try:
        if symbol == "+":
            result = acc + value
        elif symbol == "-":
            result = acc - value
        elif symbol == "*":
            result = acc * value
        elif symbol == "/":
            if value == 0:
                raise ToolArgError("除数不能为 0")
            result = acc / value
        else:  # pragma: no cover - symbols are validated earlier
            raise ToolArgError(f"不支持的运算符：{symbol}")
    except OverflowError as exc:
        raise ToolArgError("结果超出可表示范围") from exc
    return _guard_result(result)


def _eval_sequential(node: ast.AST) -> Any:
    tokens: list[tuple[str, Any]] = []
    _flatten_sequential(node, tokens)
    acc: Any = None
    pending: str | None = None
    for kind, value in tokens:
        if kind == "num":
            if acc is None:
                acc = value
            elif pending is not None:
                acc = _apply_operator(acc, pending, value)
                pending = None
            else:
                raise ToolArgError("表达式语法错误：相邻数字之间缺少运算符")
        else:
            if acc is None or pending is not None:
                raise ToolArgError("表达式语法错误：运算符位置无效")
            pending = value
    if pending is not None or acc is None:
        raise ToolArgError("表达式不完整")
    return _guard_result(acc)


def safe_eval(expression: str) -> int | float:
    """Safely evaluate with standard mathematical precedence (AST whitelist only)."""

    expr = normalize_expression(expression)
    return _eval_standard(_parse_expression(expr))


def calculator_eval(expression: str) -> int | float:
    """Evaluate using Windows Calculator Standard-mode (left-to-right) semantics."""

    expr = normalize_expression(expression)
    return _eval_sequential(_parse_expression(expr))


def _format_number(value: Any) -> str:
    """Format an expected value for humans/JSON (integer -> '90', float -> trimmed)."""

    if isinstance(value, bool):
        raise ToolArgError("不支持布尔值")
    if isinstance(value, int):
        return str(value)
    number = float(value)
    if number == 0:
        return "0"
    if number.is_integer() and abs(number) < 1e16:
        return str(int(number))
    if abs(number) >= 1e16 or abs(number) < 1e-9:
        return f"{number:.10g}"
    text = f"{number:.10f}".rstrip("0").rstrip(".")
    return text or "0"


_NUM_DISPLAY_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _clean_display(display: Any) -> str:
    if display is None:
        return ""
    text = str(display).strip()
    for bad, good in (("\u2212", "-"), ("\u2013", "-"), ("\u2014", "-"), (",", ""), (" ", ""), ("\u00a0", "")):
        text = text.replace(bad, good)
    return text


def _display_matches(display: Any, expected: Any) -> bool:
    """Compare Calculator's display text with the expected numeric value."""

    text = _clean_display(display)
    if not text or not _NUM_DISPLAY_RE.match(text):
        return False
    try:
        shown = Decimal(text)
        want = Decimal(expected) if isinstance(expected, int) else Decimal(str(float(expected)))
    except (InvalidOperation, ValueError, TypeError):
        return False
    if not shown.is_finite() or not want.is_finite():
        return False
    diff = abs(shown - want)
    if isinstance(expected, int):
        return diff <= Decimal("0.000001")
    tolerance = max(Decimal("0.000001"), abs(want) * Decimal("5e-15"))
    return diff <= tolerance


def _values_close(left: Any, right: Any) -> bool:
    try:
        return math.isclose(float(left), float(right), rel_tol=1e-9, abs_tol=1e-9)
    except Exception:
        return left == right


def _expression_to_button_ids(expression: str) -> list[str] | None:
    """Map an expression to Calculator AutomationIds for the UIA-button fallback.

    Standard mode has no parenthesis buttons, so expressions containing ``(``
    or ``)`` return ``None`` (caller retries via keyboard instead).
    """

    expr = normalize_expression(expression)
    tokens = re.findall(r"\d+(?:\.\d+)?|\.\d+|[+\-*/()]", expr)
    if "".join(tokens) != expr or not tokens:
        return None
    ids: list[str] = ["clearButton"]
    prev: str | None = None
    pending_neg = False
    for token in tokens:
        if token in ("(", ")"):
            return None
        if token in "+-*/":
            unary = prev is None or prev in "+-*/"
            if unary:
                if token == "-":
                    pending_neg = True
                elif token == "+":
                    pass
                else:
                    return None
                prev = token
                continue
            ids.append({"+": "plusButton", "-": "minusButton", "*": "multiplyButton", "/": "divideButton"}[token])
            prev = token
            pending_neg = False
            continue
        for ch in token:
            ids.append(f"num{ch}Button" if ch.isdigit() else "decimalSeparatorButton")
        if pending_neg:
            ids.append("negateButton")
            pending_neg = False
        prev = token
    if prev is None or prev in "+-*/" or pending_neg:
        return None
    ids.append("equalButton")
    return ids


# ---------------------------------------------------------------------------
# paths / files
# ---------------------------------------------------------------------------


def _resolve_directory(raw: Any, key: str = "path") -> str:
    if not isinstance(raw, str):
        raise ToolArgError(f"缺少必填参数 {key}（目录的绝对路径字符串）")
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        raise ToolArgError(f"参数 {key} 不能为空")
    if len(text) > 1024:
        raise ToolArgError(f"参数 {key} 过长")
    if not os.path.isabs(text):
        raise ToolArgError(f"{key} 必须是绝对路径：{raw!r}")
    try:
        path = os.path.normpath(os.path.abspath(text))
    except (OSError, ValueError) as exc:
        raise ToolArgError(f"路径无效：{raw!r}（{exc}）") from exc
    if not os.path.exists(path):
        raise ToolArgError(f"路径不存在：{path}")
    if not os.path.isdir(path):
        raise ToolArgError(f"路径不是目录：{path}")
    return path


def _normalize_extension(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolArgError(f"参数 extension 必须是字符串（如 .py）或 null，收到：{type(value).__name__}")
    text = value.strip()
    if not text:
        return None
    text = text.replace("\\", "/")
    if "/" in text or ":" in text or "*" in text[1:]:
        raise ToolArgError(f"参数 extension 只能是扩展名（如 .py），不能包含路径或通配符：{value!r}")
    if text.startswith("*"):
        text = text[1:]
    if not text.startswith("."):
        text = "." + text
    if len(text) < 2 or len(text) > 32 or text == ".":
        raise ToolArgError(f"参数 extension 无效：{value!r}（示例：.py）")
    return text.casefold()


def _scan_directory(path: str, extension: str | None) -> list[str]:
    try:
        entries = list(os.scandir(path))
    except OSError as exc:
        raise ToolArgError(f"读取目录失败：{path}（{exc}）") from exc
    names: list[str] = []
    for entry in entries:
        try:
            if not entry.is_file():
                continue
        except OSError:
            continue
        name = entry.name
        if extension is not None and not name.casefold().endswith(extension):
            continue
        names.append(name)
    names.sort(key=lambda item: (item.casefold(), item))
    return names


# ---------------------------------------------------------------------------
# file sandbox helpers (all sandbox tools are confined to ``_sandbox``)
# ---------------------------------------------------------------------------


def _path_is_within(path_resolved: str, root_resolved: str) -> bool:
    """True when ``path_resolved`` is the root or below it (case-insensitive on Windows)."""

    try:
        return os.path.commonpath(
            [os.path.normcase(path_resolved), os.path.normcase(root_resolved)]
        ) == os.path.normcase(root_resolved)
    except ValueError:
        return False


def _resolve_sandbox_root(sandbox_root: Any = None) -> Path:
    """Resolve the sandbox root (constructor argument > env > ``<v2>/_sandbox``)."""

    raw = sandbox_root if sandbox_root not in (None, "") else (os.environ.get(SANDBOX_ENV) or "")
    if raw not in (None, ""):
        root = Path(str(raw)).expanduser()
    else:
        root = Path(__file__).resolve().parent.parent / "_sandbox"
    try:
        root = root.resolve()
    except (OSError, RuntimeError) as exc:
        raise ToolArgError(f"无法解析沙盒目录 {raw!r}：{exc}") from exc
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ToolArgError(f"无法创建沙盒目录 {root}：{exc}") from exc
    if not root.is_dir():
        raise ToolArgError(f"沙盒根路径不是目录：{root}")
    return root


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint(path: Path) -> dict:
    """Content fingerprint used to verify rename/soft-delete preserved the data."""

    if path.is_dir():
        files: list[dict] = []
        for dirpath, dirnames, filenames in os.walk(str(path)):
            dirnames.sort()
            filenames.sort()
            for filename in filenames:
                child = Path(dirpath) / filename
                try:
                    rel = os.path.relpath(str(child), str(path)).replace("\\", "/")
                    files.append({"rel": rel, "size": child.stat().st_size, "sha256": _file_sha256(child)})
                except OSError as exc:
                    files.append({"rel": filename, "error": str(exc)})
                if len(files) > 5000:
                    break
            if len(files) > 5000:
                break
        return {"kind": "dir", "files": files}
    return {"kind": "file", "size": path.stat().st_size, "sha256": _file_sha256(path)}


def _read_exact_text(path: Path) -> str:
    """Read UTF-8 text without newline translation (round-trips what write_text wrote)."""

    with open(path, "r", encoding="utf-8", newline="") as handle:
        return handle.read()


def _write_exact_text(path: Path, text: str) -> None:
    """Write UTF-8 text without newline translation (``\\n`` is stored verbatim)."""

    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def _looks_like_uninstaller(title: Any) -> bool:
    """True for uninstall/repair dialogs; NEVER treat these as the target app."""
    folded = str(title or "").casefold()
    return any(token in folded for token in ("卸载", "uninstall", "修复安装", "repair install", "repair uninstall"))


def _wechat_ui_state(text: Any) -> str:
    """Classify WeChat's landing/entering/main UI from its UIA text (read-only)."""
    t = str(text or "")
    if "进入微信" not in t and any(k in t for k in ("通讯录", "聊天", "文件传输助手", "朋友圈", "收藏")):
        return "main"
    if "正在进入" in t:
        return "entering"
    if "进入微信" in t or "切换账号" in t:
        return "landing"
    # WeChat's main window (after entering) exposes only this UIA skeleton,
    # not chat text.  Treat it as the main UI: the landing button is gone.
    if "MMUIRenderSubWindowHW" in t and ("微信" in t or "Weixin" in t or "WeChat" in t):
        return "main_skeleton"
    return "unknown"


def _resolve_wechat_launch() -> tuple[str, str] | None:
    """Locate a WeChat executable or Start Menu shortcut (``("exe"|"lnk", path)``)."""

    roots = [
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LOCALAPPDATA"),
        os.environ.get("APPDATA"),
    ]
    relatives = [
        r"Tencent\WeChat\WeChat.exe",
        r"Tencent\Weixin\Weixin.exe",
        r"Tencent\WeChat\WeChat.exe",
        r"Programs\WeChat\WeChat.exe",
    ]
    seen: set[str] = set()
    for root in roots:
        if not root:
            continue
        for rel in relatives:
            candidate = os.path.join(root, rel)
            key = candidate.casefold()
            if key in seen:
                continue
            seen.add(key)
            if os.path.isfile(candidate):
                return ("exe", candidate)
    menu_roots = [
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
    ]
    candidates: list[tuple[int, str]] = []
    for base in menu_roots:
        if not base or not os.path.isdir(base):
            continue
        for dirpath, _dirnames, filenames in os.walk(base):
            for filename in filenames:
                if not filename.casefold().endswith(".lnk"):
                    continue
                folded = filename.casefold()
                # Never launch an uninstaller/repair shortcut: "卸载微信.lnk"
                # contains "微信" and previously got picked as the app.
                if _looks_like_uninstaller(filename):
                    continue
                if any(token in folded for token in ("微信", "wechat", "weixin")):
                    stem = os.path.splitext(filename)[0].strip().casefold()
                    score = 0 if stem in {"微信", "wechat", "weixin", "微信电脑版", "wechatpc"} else 1
                    candidates.append((score, os.path.join(dirpath, filename)))
    if candidates:
        candidates.sort(key=lambda item: item[0])
        return ("lnk", candidates[0][1])
    return None


def _app_matches(key: str, window: dict, process_name: str = "") -> bool:
    """Classify a visible window as calculator / explorer / wechat."""

    title = str(window.get("title") or "")
    folded = title.casefold()
    class_name = str(window.get("class_name") or "")
    pname = (process_name or "").casefold()
    if _looks_like_uninstaller(title):
        return False
    if key == "calculator":
        if pname in ("calculatorapp.exe", "calculator.exe", "calc.exe"):
            return True
        if ("计算器" in title or "calculator" in folded) and class_name not in _BROWSER_CLASSES:
            return True
        return False
    if key == "explorer":
        if class_name in ("CabinetWClass", "ExploreWClass"):
            return True
        if class_name in _SHELL_CLASSES or class_name in _BROWSER_CLASSES:
            return False
        return "文件资源管理器" in title or "file explorer" in folded
    if key == "wechat":
        if pname in ("wechat.exe", "weixin.exe"):
            return True
        if class_name in ("WeChatMainWndForPC", "WeChatLoginWndForPC"):
            return True
        if class_name in _BROWSER_CLASSES or class_name in _SHELL_CLASSES or class_name in (
            "CabinetWClass",
            "ExploreWClass",
            "ApplicationFrameWindow",
        ):
            return False
        return "微信" in title or "wechat" in folded or "weixin" in folded
    return False


def normalize_app(value: Any) -> str:
    """Map app names / aliases / executable names to calculator|explorer|wechat."""

    if not isinstance(value, str) or not value.strip():
        raise ToolArgError("app 必须是非空字符串，如：计算器 / 文件资源管理器 / 微信")
    raw = value.strip().strip("\"'")
    if len(raw) > 80:
        raise ToolArgError("app 名称过长")
    key = raw.casefold()
    for ch in (" ", "_", "-", "\t"):
        key = key.replace(ch, "")
    if key in _APP_ALIASES:
        return _APP_ALIASES[key]
    if key.endswith(".exe"):
        stripped = key[: -len(".exe")]
        if stripped in _APP_ALIASES:
            return _APP_ALIASES[stripped]
        if stripped in ("calculatorapp", "calculator", "calc"):
            return "calculator"
        if stripped in ("wechat", "weixin"):
            return "wechat"
        if stripped in ("explorer",):
            return "explorer"
    raise ToolArgError(
        f"不支持的应用：{value!r}；只支持 计算器（calculator/calc）、文件资源管理器（explorer）、微信（WeChat/Weixin）"
    )


# ---------------------------------------------------------------------------
# atexit safety net: close windows this process still owns on normal exit
# ---------------------------------------------------------------------------

_LIVE_TOOLBOXES: "weakref.WeakSet[ToolBox]" = weakref.WeakSet()
_ATEXIT_LOCK = threading.Lock()
_ATEXIT_REGISTERED = False


def _cleanup_at_exit() -> None:
    try:
        boxes = list(_LIVE_TOOLBOXES)
    except Exception:
        return
    for box in boxes:
        try:
            if not bool(getattr(box, "auto_cleanup", True)):
                continue
            if box.owned_hwnds or box._has_browser_activity():
                box.cleanup()
        except BaseException:  # noqa: BLE001 - never raise during interpreter shutdown
            pass


def _register_atexit(box: "ToolBox") -> None:
    global _ATEXIT_REGISTERED
    try:
        _LIVE_TOOLBOXES.add(box)
        with _ATEXIT_LOCK:
            if not _ATEXIT_REGISTERED:
                atexit.register(_cleanup_at_exit)
                _ATEXIT_REGISTERED = True
    except Exception:
        pass


# ---------------------------------------------------------------------------
# ToolBox
# ---------------------------------------------------------------------------


class ToolBox:
    """Deterministic Windows tools for the Luozi v2 planner.

    ``owned_hwnds`` holds every window this instance launched or adopted
    (calculator / explorer / wechat).  ``cleanup()`` only ever closes those
    owned windows; it never touches unrelated applications (DSH, Notepad, ...).
    It also closes the Playwright/Edge browser session started by this
    instance.  File sandbox tools (``read_text`` / ``write_text`` /
    ``append_text`` / ``rename_path`` / ``delete_path``) are confined to
    ``sandbox_root`` (default ``<v2>/_sandbox``; env ``LUOZI_V2_SANDBOX``).
    """

    def __init__(self, *, trace_dir: Any = None, sandbox_root: Any = None, auto_cleanup: bool = False) -> None:
        self.trace_dir: Path | None = None
        if trace_dir not in (None, ""):
            try:
                self.trace_dir = Path(trace_dir)
            except Exception:
                self.trace_dir = None
        self.owned_hwnds: set[int] = set()
        self._owned_apps: dict[int, str] = {}
        self._sandbox_root: Path = _resolve_sandbox_root(sandbox_root)
        self._browser = BrowserTools()
        self._visual = VisualTools(browser=self._browser)
        self._lock = threading.RLock()
        self._trace_lock = threading.Lock()
        self.auto_cleanup = bool(auto_cleanup)
        if self.auto_cleanup:
            _register_atexit(self)

    def _has_browser_activity(self) -> bool:
        try:
            return bool(self._browser.has_activity())
        except Exception:
            return False

    # ------------------------------------------------------------------ API

    def execute(self, name: str, args: dict | None = None) -> dict:
        """Execute one tool and return the unified result dict (never raises)."""

        started = time.perf_counter()
        tool_name = name.strip() if isinstance(name, str) else name
        try:
            if not isinstance(name, str) or not name.strip():
                result = _result(False, False, "缺少工具名称", {"tool": None}, "name 必须是非空字符串")
            else:
                tool = tool_name
                handler = _TOOL_HANDLERS.get(tool)  # type: ignore[arg-type]
                if handler is None:
                    message = f"未知工具：{tool}；可用工具：{', '.join(TOOL_NAMES)}"
                    result = _result(False, False, message, {"tool": tool, "available": list(TOOL_NAMES)}, message)
                elif args is not None and not isinstance(args, dict):
                    message = f"参数必须是 JSON 对象（dict），收到：{type(args).__name__}"
                    result = _result(False, False, message, {"tool": tool}, message)
                else:
                    with self._lock:
                        raw_result = getattr(self, handler)(dict(args or {}))
                    if (
                        not isinstance(raw_result, dict)
                        or "ok" not in raw_result
                        or "verified" not in raw_result
                        or "summary" not in raw_result
                    ):
                        message = f"工具 {tool} 返回了无效的结果结构"
                        result = _result(False, False, message, {"tool": tool}, message)
                    else:
                        ok = bool(raw_result.get("ok"))
                        verified = bool(raw_result.get("verified")) and ok
                        data = raw_result.get("data")
                        error = raw_result.get("error")
                        summary = str(raw_result.get("summary") or "")
                        if not ok and not error:
                            error = summary or "工具执行失败"
                        if ok:
                            error = None
                        result = {
                            "ok": ok,
                            "verified": verified,
                            "summary": summary or (str(error) if error else ("完成" if ok else "失败")),
                            "data": data if isinstance(data, dict) else {},
                            "error": error if not ok else None,
                        }
        except ToolArgError as exc:
            message = f"参数错误：{exc}"
            result = _result(False, False, message, {"tool": tool_name if isinstance(tool_name, str) else None}, str(exc))
        except W.WinHelpError as exc:
            message = f"Windows 工具失败：{exc}"
            result = _result(False, False, message, {"tool": tool_name if isinstance(tool_name, str) else None}, str(exc))
        except Exception as exc:  # noqa: BLE001 - tools never leak exceptions to the planner
            message = f"工具执行失败：{type(exc).__name__}: {exc}"
            result = _result(
                False,
                False,
                message,
                {"tool": tool_name if isinstance(tool_name, str) else None},
                f"{type(exc).__name__}: {exc}",
            )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        self._trace(name, args, result, elapsed_ms)
        return result

    def observe(self, *, max_chars: int = DEFAULT_MAX_CHARS) -> dict:
        """Read-only observation: foreground window, visible windows, foreground UIA text.

        Never changes the desktop.  UIA text is truncated to ``max_chars`` and
        passed through :func:`redact_sensitive`; password controls are skipped
        by the extractor.  A UIA failure does not raise: ``uia`` is ``""`` and
        ``uia_error`` explains why.
        """

        try:
            limit = max(0, min(int(max_chars), MAX_MAX_CHARS))
        except Exception:
            limit = DEFAULT_MAX_CHARS
        with self._lock:
            state = self._collect_state(limit)
            browser = self._browser.observe(max_text=OBSERVE_BROWSER_TEXT_LIMIT)
        summary = self._state_summary(state)
        if isinstance(browser, dict) and (browser.get("title") or browser.get("url")):
            summary += f"；当前浏览器页面：{browser.get('title') or browser.get('url')}"
        observation = {
            "ok": True,
            "summary": summary,
            "foreground": state["foreground"],
            "windows": state["windows"],
            "uia": state["uia"],
            "uia_ok": state["uia_ok"],
            "uia_error": state["uia_error"],
            "max_chars": limit,
            "ts": time.time(),
        }
        if browser is not None:
            observation["browser"] = browser
        return observation

    def cleanup(self, apps: list[str] | None = None) -> dict:
        """Close windows owned by this instance and the browser it started.

        Only hwnds recorded in ``owned_hwnds`` are eligible - pre-existing user
        windows and unrelated apps are never closed.  ``apps=None`` cleans all
        owned app types; otherwise only the listed ones (aliases accepted).
        The Playwright/Edge browser session owned by this ToolBox (if any) is
        always closed and verified to have no Edge process left behind.
        """

        started = time.perf_counter()
        try:
            if apps is not None and (not isinstance(apps, (list, tuple, set))):
                raise ToolArgError("apps 必须是应用名列表或 null")
            with self._lock:
                browser_result: dict | None = None
                try:
                    if self._browser.is_live() or self._browser.has_residual():
                        browser_result = self._browser.close()
                except Exception as exc:  # noqa: BLE001
                    message = f"关闭浏览器失败：{type(exc).__name__}: {exc}"
                    browser_result = _result(False, False, message, {}, message)
                self._prune_owned()
                keys: list[str] = []
                if apps is None:
                    for key in self._owned_apps.values():
                        if key not in keys:
                            keys.append(key)
                    order = {"calculator": 0, "explorer": 1, "wechat": 2}
                    keys.sort(key=lambda item: order.get(item, 9))
                else:
                    for item in apps:
                        key = normalize_app(item)
                        if key not in keys:
                            keys.append(key)
                all_closed: list[dict] = []
                all_remaining: list[dict] = []
                per_app: dict[str, dict] = {}
                for key in keys:
                    has_owned = any(app == key for app in self._owned_apps.values())
                    if not has_owned:
                        per_app[key] = {"ok": True, "closed": [], "remaining": []}
                        continue
                    result = self._close_app(key, owned_only=True, force=True)
                    closed = list(result["data"].get("closed") or [])
                    remaining = list(result["data"].get("remaining") or [])
                    per_app[key] = {"ok": bool(result["ok"]), "closed": closed, "remaining": remaining}
                    all_closed.extend(closed)
                    all_remaining.extend(remaining)
                browser_ok = True if browser_result is None else bool(browser_result.get("ok"))
                verified = len(all_remaining) == 0 and browser_ok
                data = {"apps": keys, "closed": all_closed, "remaining": all_remaining, "results": per_app}
                if browser_result is not None:
                    bdata = browser_result.get("data") if isinstance(browser_result.get("data"), dict) else {}
                    data["browser"] = {
                        "ok": bool(browser_result.get("ok")),
                        "closed": bool(bdata.get("closed", browser_ok)),
                        "remaining_edge_pids": list(bdata.get("remaining_edge_pids") or []),
                        "summary": str(browser_result.get("summary") or ""),
                    }
                if verified:
                    if all_closed:
                        summary = f"已清理本实例拥有的窗口 {len(all_closed)} 个（hwnd={', '.join(str(c['hwnd']) for c in all_closed)}）；无残留"
                    else:
                        summary = "没有需要清理的本实例窗口（未关闭任何其它窗口）"
                    if browser_result is not None:
                        summary += "；浏览器已关闭，无本实例 Edge 残留"
                    result = _result(True, True, summary, data)
                else:
                    problems: list[str] = []
                    if all_remaining:
                        problems.append(
                            f"仍有 {len(all_remaining)} 个本实例窗口残留（hwnd={', '.join(str(c['hwnd']) for c in all_remaining)}）"
                        )
                    if not browser_ok:
                        detail = str(browser_result.get("error") or "") if browser_result else ""
                        problems.append("浏览器关闭未通过验证" + (f"：{detail}" if detail else ""))
                    message = "清理后" + "；".join(problems) if problems else "清理未通过验证"
                    result = _result(False, False, message, data, message)
        except ToolArgError as exc:
            message = f"参数错误：{exc}"
            result = _result(False, False, message, {"apps": apps if isinstance(apps, list) else None}, str(exc))
        except Exception as exc:  # noqa: BLE001
            message = f"清理失败：{type(exc).__name__}: {exc}"
            result = _result(False, False, message, {}, f"{type(exc).__name__}: {exc}")
        self._trace("cleanup", {"apps": apps}, result, (time.perf_counter() - started) * 1000.0)
        return result

    # -------------------------------------------------------------- internals

    def _trace(self, name: Any, args: Any, result: dict, elapsed_ms: float) -> None:
        if self.trace_dir is None:
            return
        try:
            self.trace_dir.mkdir(parents=True, exist_ok=True)
            record = {
                "ts": _dt.datetime.now().isoformat(timespec="milliseconds"),
                "tool": str(name),
                "args": _sanitize_for_trace(args if isinstance(args, dict) else {}),
                "ok": bool(result.get("ok")),
                "verified": bool(result.get("verified")),
                "summary": redact_sensitive(str(result.get("summary") or ""))[:500],
                "error": redact_sensitive(str(result.get("error")))[:500] if result.get("error") else None,
                "elapsed_ms": int(elapsed_ms),
            }
            line = json.dumps(record, ensure_ascii=False)
            with self._trace_lock:
                with open(self.trace_dir / "tools_trace.jsonl", "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
        except Exception:
            pass

    def _collect_state(self, max_chars: int) -> dict:
        windows_full = W.list_windows()
        fg = W.foreground_window()
        fg_brief = {
            "hwnd": int(fg.get("hwnd") or 0),
            "title": str(fg.get("title") or ""),
            "pid": int(fg.get("pid") or 0),
        }
        windows = [
            {
                "hwnd": int(w["hwnd"]),
                "title": str(w.get("title") or ""),
                "pid": int(w.get("pid") or 0),
                "bounds": w.get("bounds") or {"x": 0, "y": 0, "width": 0, "height": 0},
                "is_foreground": bool(w.get("is_foreground")),
            }
            for w in windows_full
        ]
        uia = ""
        uia_ok = False
        uia_error: str | None = None
        if fg_brief["hwnd"] and max_chars > 0:
            try:
                uia = W.uia_read_text(fg_brief["hwnd"], max_chars=max_chars, timeout=UIA_READ_TIMEOUT)
                uia = redact_sensitive(uia)
                uia_ok = True
            except Exception as exc:  # noqa: BLE001 - observation degrades gracefully
                uia_error = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
        return {
            "foreground": fg_brief,
            "windows": windows,
            "uia": uia,
            "uia_ok": uia_ok,
            "uia_error": uia_error,
        }

    @staticmethod
    def _state_summary(state: dict) -> str:
        fg = state["foreground"]
        title = fg.get("title") or "（无标题）"
        text = f"前台窗口：{title}（hwnd={fg.get('hwnd', 0)}，pid={fg.get('pid', 0)}）；可见窗口 {len(state['windows'])} 个"
        if state.get("uia_ok"):
            text += f"；已读取前台 UIA 文本 {len(state.get('uia') or '')} 字"
        else:
            text += "；前台 UIA 文本不可用"
            if state.get("uia_error"):
                text += f"（{state['uia_error']}）"
        return text

    def _prune_owned(self) -> None:
        for hwnd in list(self.owned_hwnds):
            if not (W.is_window(hwnd) and W.is_window_visible(hwnd)):
                self.owned_hwnds.discard(hwnd)
                self._owned_apps.pop(hwnd, None)
        for hwnd in list(self._owned_apps):
            if hwnd not in self.owned_hwnds:
                self._owned_apps.pop(hwnd, None)

    def _adopt_owned(self, hwnd: int, key: str) -> None:
        handle = int(hwnd)
        self.owned_hwnds.add(handle)
        self._owned_apps[handle] = key

    def _app_windows(self, key: str, windows: list[dict] | None = None) -> list[dict]:
        wins = windows if windows is not None else W.list_windows()
        pnames: dict[int, str] = {}
        out: list[dict] = []
        for window in wins:
            pid = int(window.get("pid") or 0)
            if pid not in pnames:
                pnames[pid] = W.process_name(pid)
            if _app_matches(key, window, pnames[pid]):
                out.append(window)
        return out

    def _launch_app(self, key: str) -> None:
        if key == "calculator":
            try:
                W.spawn_detached(["calc.exe"])
            except Exception as first:
                try:
                    os.startfile("calc.exe")  # type: ignore[attr-defined]
                except Exception as second:
                    raise W.WinHelpError(f"启动计算器失败：{first}；备用方式也失败：{second}") from second
            return
        if key == "explorer":
            try:
                W.spawn_detached(["explorer.exe"])
            except Exception as first:
                try:
                    W.spawn_detached(["explorer.exe"], cwd=os.environ.get("WINDIR"))
                except Exception as second:
                    raise W.WinHelpError(f"启动文件资源管理器失败：{first}；备用方式也失败：{second}") from second
            return
        if key == "wechat":
            target = _resolve_wechat_launch()
            if target is None:
                raise W.WinHelpError(
                    "未找到微信可执行文件或开始菜单快捷方式（已检查常见安装目录与开始菜单）；无法启动微信"
                )
            kind, path = target
            if kind == "exe":
                W.spawn_detached([path], cwd=os.path.dirname(path))
            else:
                os.startfile(path)  # type: ignore[attr-defined]
            return
        raise ToolArgError(f"不支持的应用：{key!r}")

    def _open_app(self, key: str, timeout: float = 12.0) -> dict:
        """Launch or focus ``key``; returns a dict shaped like a tool result."""

        label = _APP_LABELS[key]
        before = W.list_windows()
        before_ids = {int(w["hwnd"]) for w in before}
        existing = self._app_windows(key, before)
        if existing:
            target = existing[0]
            hwnd = int(target["hwnd"])
            focus_ok = W.foreground_hwnd() == hwnd or W.focus_window(hwnd, 2.5)
            relaunched = False
            if key == "wechat" and not focus_ok:
                # A WeChat main window can be tucked behind/tray with a stale
                # skeleton; launching the shortcut again restores it.  Try that
                # once before reporting a focus failure.
                try:
                    self._launch_app("wechat")
                    relaunched = True
                except Exception:  # noqa: BLE001
                    pass
                deadline2 = time.monotonic() + 4.5
                while time.monotonic() < deadline2:
                    time.sleep(0.35)
                    wins2 = self._app_windows("wechat")
                    fg2 = W.foreground_hwnd()
                    cand = next((w for w in wins2 if int(w["hwnd"]) == fg2), None)
                    if cand is not None:
                        hwnd = int(cand["hwnd"])
                        focus_ok = True
                        break
                    if wins2:
                        try:
                            if W.focus_window(int(wins2[0]["hwnd"]), 1.2):
                                hwnd = int(wins2[0]["hwnd"])
                                focus_ok = True
                                break
                        except Exception:  # noqa: BLE001
                            pass
            fresh = W.window_info(hwnd)
            window = {"hwnd": hwnd, "title": str(fresh.get("title") or target.get("title") or "")}
            data = {"app": key, "window": window, "already_running": True, "foreground": bool(focus_ok), "relaunched": relaunched}
            if focus_ok:
                self._adopt_owned(hwnd, key)
                summary = f"{label}已在运行，已聚焦窗口「{window['title']}」（hwnd={hwnd}）"
                return {"ok": True, "verified": True, "summary": summary, "data": data, "error": None}
            message = f"找到{label}窗口「{window['title']}」但未能切到前台（hwnd={hwnd}）"
            return {"ok": False, "verified": False, "summary": message, "data": data, "error": message}

        try:
            self._launch_app(key)
        except Exception as exc:  # noqa: BLE001
            message = f"启动{label}失败：{exc}"
            data = {"app": key, "window": None, "already_running": False}
            return {"ok": False, "verified": False, "summary": message, "data": data, "error": str(exc)}

        deadline = time.monotonic() + max(1.0, float(timeout))
        target: dict | None = None
        while time.monotonic() < deadline:
            now = W.list_windows()
            matches = self._app_windows(key, now)
            if matches:
                new = [w for w in matches if int(w["hwnd"]) not in before_ids]
                fg_hwnd = W.foreground_hwnd()
                pool = new or matches
                target = next((w for w in pool if int(w["hwnd"]) == fg_hwnd), pool[0])
                break
            time.sleep(0.15)
        if target is None:
            message = f"已尝试启动{label}，但在 {timeout:g} 秒内未发现其窗口"
            data = {"app": key, "window": None, "already_running": False}
            return {"ok": False, "verified": False, "summary": message, "data": data, "error": message}
        hwnd = int(target["hwnd"])
        # We launched it: record ownership even if focus verification fails so cleanup can close it.
        self._adopt_owned(hwnd, key)
        focus_ok = W.wait_foreground(hwnd, 3.0) or W.focus_window(hwnd, 2.0)
        time.sleep(0.2)
        if not (W.is_window(hwnd) and W.is_window_visible(hwnd)):
            self.owned_hwnds.discard(hwnd)
            self._owned_apps.pop(hwnd, None)
            message = f"已启动{label}，但窗口在验证前消失"
            return {
                "ok": False,
                "verified": False,
                "summary": message,
                "data": {"app": key, "window": None, "already_running": False},
                "error": message,
            }
        fresh = W.window_info(hwnd)
        window = {"hwnd": hwnd, "title": str(fresh.get("title") or "")}
        if _looks_like_uninstaller(window["title"]):
            # Safety guard: a wrong shortcut (e.g. "卸载微信") must never be
            # reported as a successful app launch, and must not stay open.
            try:
                W.post_close(hwnd)
                time.sleep(0.35)
                if W.is_window(hwnd) and W.is_window_visible(hwnd):
                    try:
                        W.uia_close_window(hwnd, timeout=2.0)
                    except Exception:
                        pass
                self.owned_hwnds.discard(hwnd)
                self._owned_apps.pop(hwnd, None)
            except Exception:
                pass
            message = f"误启动了卸载/修复程序窗口「{window['title']}」，已立即关闭并拒绝视为打开{label}。"
            return {
                "ok": False,
                "verified": False,
                "summary": message,
                "data": {"app": key, "window": window, "already_running": False, "safety_abort": "uninstaller_window"},
                "error": message,
            }
        data = {"app": key, "window": window, "already_running": False, "foreground": bool(focus_ok)}
        if focus_ok:
            summary = f"已启动{label}并验证前台窗口「{window['title']}」（hwnd={hwnd}）"
            return {"ok": True, "verified": True, "summary": summary, "data": data, "error": None}
        message = f"已启动{label}窗口「{window['title']}」但未能切到前台（hwnd={hwnd}）"
        return {"ok": False, "verified": False, "summary": message, "data": data, "error": message}

    # ----------------------------------------------------------- close app

    def _wait_gone(self, in_scope: Any, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            if not in_scope():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.08)

    def _force_kill_processes(self, key: str) -> list[dict]:
        if key == "calculator":
            target_names = {"calculatorapp.exe", "calculator.exe", "calc.exe"}
        elif key == "wechat":
            target_names = {"wechat.exe", "weixin.exe"}
        else:
            # explorer.exe is the Windows shell: never terminate it.
            return []
        killed: list[dict] = []
        for proc in W.list_processes():
            name = str(proc.get("name") or "")
            if name.casefold() in target_names:
                if W.terminate_process(int(proc["pid"])):
                    killed.append({"pid": int(proc["pid"]), "name": name})
        return killed

    def _close_app(self, key: str, *, owned_only: bool, force: bool, wait: float = 3.0) -> dict:
        label = _APP_LABELS[key]
        self._prune_owned()
        owned_scope = {hwnd for hwnd, app in self._owned_apps.items() if app == key}
        if owned_only:
            initial: list[dict] = []
            for hwnd in sorted(owned_scope):
                if W.is_window(hwnd) and W.is_window_visible(hwnd):
                    initial.append({"hwnd": int(hwnd), "title": W.window_title(hwnd)})
        else:
            initial = [
                {"hwnd": int(w["hwnd"]), "title": str(w.get("title") or "")} for w in self._app_windows(key)
            ]
        initial_ids = [c["hwnd"] for c in initial]
        initial_set = set(initial_ids)
        others = [w for w in self._app_windows(key) if int(w["hwnd"]) not in initial_set] if owned_only else []

        def in_scope() -> list[int]:
            return [h for h in initial_ids if W.is_window(h) and W.is_window_visible(h)]

        killed: list[dict] = []
        if initial_ids:
            for hwnd in in_scope():
                W.post_close(hwnd)
            self._wait_gone(in_scope, wait)
            remaining_now = in_scope()
            if remaining_now:
                for hwnd in remaining_now:
                    W.post_close(hwnd)
                    time.sleep(0.04)
                self._wait_gone(in_scope, 2.0)
            remaining_now = in_scope()
            if remaining_now:
                for hwnd in remaining_now:
                    W.uia_close_window(hwnd, timeout=2.0)
                self._wait_gone(in_scope, 1.5)
            remaining_now = in_scope()
            if remaining_now and force and key in ("calculator", "wechat"):
                killed = self._force_kill_processes(key)
                self._wait_gone(in_scope, 2.0)

        remaining_ids = set(in_scope())
        remaining = [
            {"hwnd": c["hwnd"], "title": W.window_title(c["hwnd"]) or c["title"]}
            for c in initial
            if c["hwnd"] in remaining_ids
        ]
        closed = [{"hwnd": c["hwnd"], "title": c["title"]} for c in initial if c["hwnd"] not in remaining_ids]
        for item in closed:
            self.owned_hwnds.discard(item["hwnd"])
            self._owned_apps.pop(item["hwnd"], None)
        self._prune_owned()
        verified = len(remaining) == 0
        other_note = f"；保留 {len(others)} 个非本实例的{label}窗口" if others else ""
        data = {
            "app": key,
            "owned_only": bool(owned_only),
            "force": bool(force),
            "closed": closed,
            "remaining": remaining,
            "other_windows": len(others),
            "killed_processes": killed,
        }
        if not initial:
            scope = "本实例拥有的" if owned_only else ""
            summary = f"未发现{scope}{label}窗口（已是关闭状态）" + other_note
            return {"ok": True, "verified": True, "summary": summary, "data": data, "error": None}
        if verified:
            summary = (
                f"已关闭{label}窗口 {len(closed)} 个（hwnd={', '.join(str(c['hwnd']) for c in closed)}）；"
                f"验证无残留可见窗口" + other_note
            )
            return {"ok": True, "verified": True, "summary": summary, "data": data, "error": None}
        if key == "explorer":
            hint = "（不会终止 explorer.exe 外壳进程；可稍后重试或手动关闭该窗口）"
        elif force:
            hint = "（已尝试结束进程但仍残留）"
        else:
            hint = "（可尝试 force=true 结束进程）"
        summary = (
            f"已关闭 {len(closed)} 个{label}窗口，仍有 {len(remaining)} 个残留"
            f"（hwnd={', '.join(str(c['hwnd']) for c in remaining)}）{hint}"
        )
        return {
            "ok": False,
            "verified": False,
            "summary": summary,
            "data": data,
            "error": f"仍有 {len(remaining)} 个{label}窗口未关闭{hint}",
        }

    # ----------------------------------------------------------- tool: state

    def _tool_get_state(self, args: dict) -> dict:
        limit = _get_int(args, "max_chars", DEFAULT_MAX_CHARS, 0, MAX_MAX_CHARS)
        state = self._collect_state(limit)
        fg = state["foreground"]
        verified = bool(fg.get("hwnd") and W.is_window(int(fg["hwnd"])))
        data = {
            "foreground": fg,
            "windows": state["windows"],
            "uia": state["uia"],
            "uia_ok": state["uia_ok"],
            "uia_error": state["uia_error"],
        }
        summary = self._state_summary(state)
        browser = self._browser.observe(max_text=OBSERVE_BROWSER_TEXT_LIMIT)
        if browser is not None:
            data["browser"] = browser
            if browser.get("title") or browser.get("url"):
                summary += f"；当前浏览器页面：{browser.get('title') or browser.get('url')}"
        return _result(True, verified, summary, data)

    def _tool_list_windows(self, args: dict) -> dict:
        windows = W.list_windows()
        brief = [
            {
                "hwnd": int(w["hwnd"]),
                "title": str(w.get("title") or ""),
                "pid": int(w.get("pid") or 0),
                "bounds": w.get("bounds") or {"x": 0, "y": 0, "width": 0, "height": 0},
                "is_foreground": bool(w.get("is_foreground")),
            }
            for w in windows
        ]
        titles = "；".join(w["title"] for w in brief[:6])
        summary = f"当前可见窗口 {len(brief)} 个" + (f"：{titles}" if titles else "")
        return _result(True, True, summary, {"windows": brief})

    def _tool_read_window(self, args: dict) -> dict:
        target = _window_ref(args, "target")
        limit = _get_int(args, "max_chars", DEFAULT_MAX_CHARS, 0, MAX_MAX_CHARS)
        window = W.find_window(target)
        if window is None:
            message = "未找到前台窗口" if target is None else f"未找到标题匹配 {target!r} 的可见窗口"
            return _result(False, False, message, {"target": target, "text": ""}, message)
        hwnd = int(window["hwnd"])
        title = str(window.get("title") or "")
        try:
            text = W.uia_read_text(hwnd, max_chars=limit, timeout=UIA_READ_TIMEOUT)
        except Exception as exc:  # noqa: BLE001
            message = f"读取窗口「{title}」UIA 文本失败：{exc}"
            return _result(False, False, message, {"hwnd": hwnd, "title": title, "text": ""}, str(exc))
        text = redact_sensitive(text)
        data = {
            "hwnd": hwnd,
            "title": title,
            "text": text,
            "chars": len(text),
            "truncated": bool(limit > 0 and len(text) >= limit),
        }
        return _result(True, True, f"已读取窗口「{title}」（hwnd={hwnd}）的 UIA 文本 {len(text)} 字", data)

    # ----------------------------------------------------------- tool: apps

    def _tool_open_app(self, args: dict) -> dict:
        timeout = _get_int(args, "timeout", 12, 1, 60)
        raw_app = args.get("app")
        try:
            key = normalize_app(raw_app)
        except ToolArgError:
            # Not one of the deterministic apps (计算器/资源管理器/微信):
            # resolve arbitrary apps via Start Menu/Desktop shortcuts, App Paths
            # or PATH (e.g. 夸克), launch and wait for a real new window.
            from .app_launcher import launch_generic_app

            name = raw_app.strip() if isinstance(raw_app, str) else ""
            result = launch_generic_app(name, timeout=float(timeout))
            return _result(result["ok"], result["verified"], result["summary"], result["data"], result["error"])
        result = self._open_app(key, timeout=float(timeout))
        return _result(result["ok"], result["verified"], result["summary"], result["data"], result["error"])

    def _tool_close_app(self, args: dict) -> dict:
        key = normalize_app(args.get("app"))
        default_owned = key == "explorer"
        owned_only = _get_bool(args, "owned_only", default_owned)
        force = _get_bool(args, "force", False)
        result = self._close_app(key, owned_only=owned_only, force=force)
        return _result(result["ok"], result["verified"], result["summary"], result["data"], result["error"])

    # ------------------------------------------------------- tool: calculator

    def _calc_read_stable(self, hwnd: int, expected_value: Any, timeout: float = 3.5) -> tuple[dict, bool]:
        """Poll the Calculator UIA display until it matches or settles."""

        empty = {"expression": "", "results": "", "output": "", "text_container": "", "display": ""}
        deadline = time.monotonic() + max(0.5, float(timeout))
        last: dict | None = None
        last_display: str | None = None
        stable_since: float | None = None
        while time.monotonic() < deadline:
            try:
                state = W.uia_read_calc(hwnd, timeout=2.5)
            except W.UiaBusyError:
                time.sleep(0.15)
                continue
            except W.UiaTimeoutError:
                break
            except W.UiaError:
                time.sleep(0.15)
                continue
            display = str(state.get("display") or "")
            if _display_matches(display, expected_value):
                return state, True
            if display and display == last_display:
                if stable_since is None:
                    stable_since = time.monotonic()
                elif time.monotonic() - stable_since >= 0.5:
                    return state, False
            else:
                last_display = display
                stable_since = None
            last = state
            time.sleep(0.12)
        if last is not None:
            return last, _display_matches(str(last.get("display") or ""), expected_value)
        try:
            state = W.uia_read_calc(hwnd, timeout=2.0)
        except Exception:  # noqa: BLE001
            state = dict(empty)
        return state, _display_matches(str(state.get("display") or ""), expected_value)

    def _calc_attempt_keyboard(self, hwnd: int, expr: str, expected_value: Any) -> tuple[dict, bool, str]:
        empty = {"expression": "", "results": "", "output": "", "text_container": "", "display": ""}
        if W.foreground_hwnd() != int(hwnd):
            if not W.focus_window(int(hwnd), 2.5):
                return dict(empty), False, "未能将计算器窗口切到前台"
        try:
            W.send_key_combo("escape", settle=0.02)
        except Exception as exc:  # noqa: BLE001
            return dict(empty), False, f"发送 Esc 失败：{exc}"
        time.sleep(0.22)
        cleared = False
        try:
            cleared_state = W.uia_read_calc(hwnd, timeout=2.5)
            cleared = str(cleared_state.get("display") or "").strip() in ("0", "")
        except Exception:  # noqa: BLE001
            cleared = False
        if not cleared:
            try:
                W.uia_invoke_ids(hwnd, ["clearButton"], timeout=4.0)
                time.sleep(0.25)
                cleared_state = W.uia_read_calc(hwnd, timeout=2.5)
                cleared = str(cleared_state.get("display") or "").strip() in ("0", "")
            except Exception:  # noqa: BLE001
                pass
        if W.foreground_hwnd() != int(hwnd):
            W.focus_window(int(hwnd), 2.0)
        try:
            W.send_text(expr, interval=0.035)
            time.sleep(0.18)
            W.send_key_combo("enter", settle=0.02)
        except Exception as exc:  # noqa: BLE001
            return dict(empty), False, f"发送表达式按键失败：{exc}"
        state, matched = self._calc_read_stable(hwnd, expected_value, timeout=3.5)
        ui_expr = str(state.get("expression") or "")
        ui_done = "=" in ui_expr or "＝" in ui_expr
        note = ("cleared" if cleared else "clear_unconfirmed") + ("" if ui_done else ";no_equals_in_ui")
        return state, bool(matched and ui_done), note

    def _calc_attempt_buttons(self, hwnd: int, expr: str, expected_value: Any) -> tuple[dict, bool, str] | None:
        ids = _expression_to_button_ids(expr)
        if ids is None:
            return None
        empty = {"expression": "", "results": "", "output": "", "text_container": "", "display": ""}
        if W.foreground_hwnd() != int(hwnd):
            W.focus_window(int(hwnd), 2.0)
        try:
            results = W.uia_invoke_ids(hwnd, ids, timeout=20.0)
        except Exception as exc:  # noqa: BLE001
            return dict(empty), False, f"UIA 按钮操作失败：{exc}"
        failed = [str(r.get("id")) for r in results if not r.get("ok")]
        time.sleep(0.25)
        state, matched = self._calc_read_stable(hwnd, expected_value, timeout=3.5)
        ui_expr = str(state.get("expression") or "")
        ui_done = "=" in ui_expr or "＝" in ui_expr
        note = "" if not failed else "button_failures:" + ",".join(failed[:4])
        return state, bool(matched and ui_done and not failed), note

    def _tool_calculator_compute(self, args: dict) -> dict:
        if "expression" not in args or args.get("expression") is None:
            raise ToolArgError("缺少必填参数 expression（字符串表达式，如 25*4-10）")
        raw_expression = args.get("expression")
        expr = normalize_expression(raw_expression)
        tree = _parse_expression(expr)
        expected_calc = _eval_sequential(tree)
        expected_math = _eval_standard(tree)
        expected_str = _format_number(expected_calc)
        math_str = _format_number(expected_math)
        precedence_sensitive = not _values_close(expected_calc, expected_math)
        keep_open = _get_bool(args, "keep_open", True)

        opened = self._open_app("calculator", timeout=12.0)
        window = opened["data"].get("window") if isinstance(opened.get("data"), dict) else None
        if not opened.get("ok") or not window:
            message = f"无法启动或聚焦计算器：{opened.get('error') or opened.get('summary')}"
            data = {"expression": expr, "expected": expected_str, "expected_math": math_str, "display": "", "window": None}
            return _result(False, False, message, data, message)
        hwnd = int(window["hwnd"])

        attempts: list[dict] = []
        state: dict = {"expression": "", "results": "", "output": "", "text_container": "", "display": ""}
        method = ""
        ok_calc = False

        state, good, note = self._calc_attempt_keyboard(hwnd, expr, expected_calc)
        attempts.append(
            {
                "method": "keyboard",
                "display": str(state.get("display") or ""),
                "ui_expression": str(state.get("expression") or ""),
                "ok": bool(good),
                "note": note,
            }
        )
        if good:
            ok_calc = True
            method = "keyboard"
        else:
            fallback = self._calc_attempt_buttons(hwnd, expr, expected_calc)
            if fallback is None:
                fallback = self._calc_attempt_keyboard(hwnd, expr, expected_calc)
                fb_method = "keyboard_retry"
            else:
                fb_method = "uia_buttons"
            fb_state, fb_good, fb_note = fallback
            attempts.append(
                {
                    "method": fb_method,
                    "display": str(fb_state.get("display") or ""),
                    "ui_expression": str(fb_state.get("expression") or ""),
                    "ok": bool(fb_good),
                    "note": fb_note,
                }
            )
            if fb_good or fb_state.get("display") or fb_state.get("expression"):
                state = fb_state
            if fb_good:
                ok_calc = True
                method = fb_method

        display = str(state.get("display") or "")
        ui_expression = str(state.get("expression") or "")
        ui_results = str(state.get("results") or "")
        still_alive = bool(W.is_window(hwnd) and W.is_window_visible(hwnd))
        title = W.window_info(hwnd).get("title") if still_alive else str(window.get("title") or "")
        data: dict[str, Any] = {
            "expression": expr,
            "expected": expected_str,
            "expected_math": math_str,
            "display": display,
            "window": {"hwnd": hwnd, "title": str(title or "")},
            "method": method if ok_calc else (attempts[-1]["method"] if attempts else ""),
            "attempts": attempts,
            "ui_expression": ui_expression,
            "ui_results": ui_results,
            "precedence_sensitive": bool(precedence_sensitive),
            "already_running": bool(opened["data"].get("already_running")),
            "keep_open": bool(keep_open),
            "closed": False,
        }
        if ok_calc and precedence_sensitive:
            data["note"] = (
                f"Windows 计算器标准模式按从左到右顺序求值（不按数学优先级）；数学优先级结果应为 {math_str}，"
                f"计算器实际显示 {display}。"
            )

        if not ok_calc:
            if not _display_matches(display, expected_calc):
                error = f"计算器显示 {display!r} 与期望 {expected_str} 不一致"
            else:
                error = "计算器未显示已完成的表达式（界面缺少 '='），无法确认计算完成"
            summary = f"计算器计算 {expr} 未通过核验：显示 {display or '（空）'}，期望 {expected_str}（已尝试 {len(attempts)} 次）"
            if not keep_open:
                try:
                    self._close_app("calculator", owned_only=True, force=False)
                except Exception:  # noqa: BLE001
                    pass
            return _result(False, False, summary, data, error)

        summary = f"计算器计算 {expr}：显示 {display}，与期望 {expected_str} 一致（已核验）"
        if method == "uia_buttons":
            summary += "；键盘输入未通过，已改用 UIA 按钮重试成功"
        elif method == "keyboard_retry":
            summary += "；首次键盘输入未通过，已重试成功"
        if precedence_sensitive:
            summary += f"；注：数学优先级结果为 {math_str}，Windows 计算器标准模式按从左到右求值"

        if not keep_open:
            close_result = self._close_app("calculator", owned_only=True, force=False, wait=3.0)
            closed_now = bool(close_result.get("verified"))
            data["closed"] = closed_now
            data["close"] = {
                "closed": list(close_result["data"].get("closed") or []),
                "remaining": list(close_result["data"].get("remaining") or []),
                "ok": bool(close_result["ok"]),
            }
            if closed_now:
                summary += "；已关闭计算器窗口"
            else:
                error = "计算结果已核验，但 keep_open=false 时未能关闭计算器窗口"
                summary += "；但未能关闭计算器窗口"
                return _result(False, False, summary, data, error)
        return _result(True, True, summary, data)

    # -------------------------------------------------------- tool: explorer

    def _open_explorer_path(self, path: str, files: Sequence[str], timeout: float = 15.0) -> dict:
        before = W.list_windows()
        before_ids = {int(w["hwnd"]) for w in before}
        basename = os.path.basename(os.path.normpath(path))
        pfold = path.casefold()
        bfold = basename.casefold() if basename else ""

        def title_hit(window: dict) -> bool:
            title = str(window.get("title") or "").casefold()
            return bool((bfold and bfold in title) or (pfold and pfold in title))

        def explorer_windows(wins: list[dict]) -> list[dict]:
            out: list[dict] = []
            pnames: dict[int, str] = {}
            for window in wins:
                pid = int(window.get("pid") or 0)
                if pid not in pnames:
                    pnames[pid] = W.process_name(pid)
                if _app_matches("explorer", window, pnames[pid]):
                    out.append(window)
            return out

        try:
            W.spawn_detached(["explorer.exe", path])
        except Exception as first:  # noqa: BLE001
            try:
                os.startfile(path)  # type: ignore[attr-defined]
            except Exception as second:
                return {"ok": False, "window": None, "error": f"启动 explorer.exe 失败：{first}；os.startfile 也失败：{second}"}

        deadline = time.monotonic() + max(2.0, float(timeout))
        new_grace = max(3.0, float(timeout) * 0.45)
        target: dict | None = None
        while time.monotonic() < deadline:
            now = W.list_windows()
            exp = explorer_windows(now)
            fg_hwnd = W.foreground_hwnd()
            hits = [w for w in exp if title_hit(w)]
            if hits:
                hits.sort(
                    key=lambda w: (
                        0 if int(w["hwnd"]) == fg_hwnd else 1,
                        0 if int(w["hwnd"]) not in before_ids else 1,
                    )
                )
                pick = hits[0]
                time.sleep(0.45)
                if W.is_window(int(pick["hwnd"])) and W.is_window_visible(int(pick["hwnd"])):
                    target = W.window_info(int(pick["hwnd"]))
                    break
                continue
            new = [w for w in exp if int(w["hwnd"]) not in before_ids]
            if new and time.monotonic() >= deadline - new_grace:
                pick = next((w for w in new if int(w["hwnd"]) == fg_hwnd), new[0])
                time.sleep(0.45)
                if W.is_window(int(pick["hwnd"])) and W.is_window_visible(int(pick["hwnd"])):
                    target = W.window_info(int(pick["hwnd"]))
                    break
            time.sleep(0.15)
        if target is None:
            fg = W.foreground_window()
            if fg.get("hwnd") and _app_matches("explorer", fg, W.process_name(int(fg.get("pid") or 0))):
                target = fg
        if target is None:
            return {"ok": False, "window": None, "error": f"启动 explorer.exe 后未在 {timeout:g} 秒内找到目标资源管理器窗口（路径：{path}）"}

        hwnd = int(target["hwnd"])
        is_new = hwnd not in before_ids
        was_owned = hwnd in self.owned_hwnds and self._owned_apps.get(hwnd) == "explorer"
        if is_new or was_owned:
            self._adopt_owned(hwnd, "explorer")
        fg_ok = W.wait_foreground(hwnd, 2.0) or W.focus_window(hwnd, 2.0)
        markers = [path, basename or path]
        try:
            ver = W.uia_explorer_verify(
                hwnd,
                list(files),
                markers,
                max_chars=EXPLORER_UI_MAX_CHARS,
                timeout=16.0,
            )
        except Exception as exc:  # noqa: BLE001
            ver = {
                "missing": list(files),
                "matched": [],
                "path_seen": False,
                "scrolled": False,
                "rounds": 0,
                "names_count": 0,
                "error": f"{type(exc).__name__}: {exc}",
            }
        still_open = bool(W.is_window(hwnd) and W.is_window_visible(hwnd))
        fresh = W.window_info(hwnd) if still_open else target
        title = str(fresh.get("title") or "")
        title_path_ok = bool((bfold and bfold in title.casefold()) or (pfold and pfold in title.casefold()))
        path_seen = bool(ver.get("path_seen")) or title_path_ok
        missing = list(ver.get("missing") or [])
        missing_set = set(missing)
        matched = [name for name in files if name not in missing_set]
        ui_verified = bool(still_open and path_seen and not missing)
        ok = bool(still_open and fg_ok and path_seen)
        verified = bool(ok and ui_verified)
        owned = bool(hwnd in self.owned_hwnds and self._owned_apps.get(hwnd) == "explorer")
        result = {
            "ok": ok,
            "verified": verified,
            "ui_verified": ui_verified,
            "window": {"hwnd": hwnd, "title": title},
            "path_seen": path_seen,
            "fg_ok": bool(fg_ok),
            "missing": missing,
            "matched": matched,
            "scrolled": bool(ver.get("scrolled")),
            "rounds": int(ver.get("rounds") or 0),
            "owned": owned,
            "reused_existing": bool(not is_new and not was_owned),
        }
        if not ok:
            if not still_open:
                error = "资源管理器窗口在验证前已关闭"
            elif not fg_ok:
                error = "资源管理器窗口未能切到前台"
            else:
                error = "未能在资源管理器标题或 UIA 文本中确认目标路径"
            result["error"] = error
        return result

    def _tool_explorer_list(self, args: dict) -> dict:
        path = _resolve_directory(args.get("path"))
        extension = _normalize_extension(args.get("extension"))
        open_flag = _get_bool(args, "open", True)
        files = _scan_directory(path, extension)
        data: dict[str, Any] = {
            "path": path,
            "extension": extension,
            "files": files,
            "total": len(files),
            "ui_verified": False,
            "window": None,
            "open": bool(open_flag),
        }
        preview = "、".join(files[:8]) + ("…" if len(files) > 8 else "")
        label = extension or "文件"
        if not open_flag:
            summary = f"列出目录 {path}：{len(files)} 个{label}" + (f"（{preview}）" if preview else "")
            data["ui_verified"] = False
            return _result(True, True, summary, data)

        opened = self._open_explorer_path(path, files, timeout=15.0)
        window = opened.get("window")
        data["window"] = window
        data["ui_verified"] = bool(opened.get("ui_verified"))
        data["foreground"] = bool(opened.get("fg_ok"))
        data["ui_path_verified"] = bool(opened.get("path_seen"))
        data["ui_missing_files"] = list(opened.get("missing") or [])
        data["ui_matched"] = list(opened.get("matched") or [])
        data["scrolled"] = bool(opened.get("scrolled"))
        data["owned"] = bool(opened.get("owned"))
        data["reused_existing"] = bool(opened.get("reused_existing"))
        if not opened.get("ok"):
            error = str(opened.get("error") or "打开资源管理器窗口失败")
            summary = f"列出目录 {path}：{len(files)} 个{label}；但资源管理器窗口未通过验证：{error}"
            return _result(False, False, summary, data, error)

        hwnd = window["hwnd"] if isinstance(window, dict) else 0
        missing = list(data["ui_missing_files"])
        reused_note = "；复用已有资源管理器窗口（非本实例创建，未纳入 owned_hwnds）" if data.get("reused_existing") else ""
        if opened.get("verified"):
            summary = (
                f"已在资源管理器打开 {path}（hwnd={hwnd}）；文件系统列出 {len(files)} 个{label}；"
                f"UIA 已核对路径与全部 {len(files)} 个文件名"
                + ("（列表经滚动采集）" if data.get("scrolled") else "")
                + reused_note
            )
            return _result(True, True, summary, data)

        if missing:
            shown = "、".join(missing[:6]) + ("…" if len(missing) > 6 else "")
            summary = (
                f"已在资源管理器打开 {path}（hwnd={hwnd}）；文件系统列出 {len(files)} 个{label}；"
                f"但 UIA 文本只核对到 {len(files) - len(missing)}/{len(files)} 个文件名，未找到：{shown}"
                + reused_note
            )
            return _result(True, False, summary, data)
        error = "未能在资源管理器标题或 UIA 文本中确认目标路径"
        summary = f"已打开资源管理器窗口（hwnd={hwnd}），但{error}；文件系统列出 {len(files)} 个{label}"
        return _result(False, False, summary, data, error)

    # ----------------------------------------------------------- tool: files

    def _tool_list_files(self, args: dict) -> dict:
        path = _resolve_directory(args.get("path"))
        extension = _normalize_extension(args.get("extension"))
        files = _scan_directory(path, extension)
        data = {"path": path, "extension": extension, "files": files, "total": len(files)}
        preview = "、".join(files[:8]) + ("…" if len(files) > 8 else "")
        summary = f"目录 {path} 下有 {len(files)} 个{extension or '文件'}" + (f"：{preview}" if preview else "")
        return _result(True, True, summary, data)

    # ---------------------------------------------------- tool: file sandbox

    def _sandbox_path(self, raw: Any, *, key: str = "path", allow_root: bool = False) -> Path:
        """Resolve ``raw`` to a canonical path strictly inside this toolbox's sandbox.

        Rejects: non-strings, relative paths, any ``..`` segment, absolute paths
        outside the root, the root itself (for file operations), and symlinks
        whose real target escapes the sandbox.  Returns the resolved target path
        (``os.path.realpath``) so all filesystem operations act on the checked
        location.
        """

        root = self._sandbox_root
        if not isinstance(raw, str):
            raise ToolArgError(f"缺少必填参数 {key}（沙盒内的绝对路径字符串）")
        text = raw.strip()
        if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
            text = text[1:-1].strip()
        if not text:
            raise ToolArgError(f"参数 {key} 不能为空")
        if len(text) > 1024:
            raise ToolArgError(f"参数 {key} 过长（最多 1024 字符）")
        if "\x00" in text:
            raise ToolArgError(f"参数 {key} 含非法字符")
        if not os.path.isabs(text):
            raise ToolArgError(f"{key} 必须是沙盒内的绝对路径：{raw!r}（沙盒根：{root}）")
        if any(part == ".." for part in re.split(r"[\\/]+", text)):
            raise ToolArgError(f"路径越界：{key} 不允许包含 '..'（只允许沙盒 {root} 内的路径）")
        try:
            candidate = os.path.abspath(text)
            resolved = os.path.realpath(candidate)
        except (OSError, ValueError) as exc:
            raise ToolArgError(f"路径无效：{raw!r}（{exc}）") from exc
        root_res = str(root)
        if not _path_is_within(resolved, root_res):
            raise ToolArgError(f"路径越界：只允许操作沙盒目录 {root} 内的路径，拒绝 {raw!r}")
        target = Path(resolved)
        if not allow_root and os.path.normcase(resolved) == os.path.normcase(root_res):
            raise ToolArgError(f"{key} 不能是沙盒根目录 {root} 本身，必须是其中的文件")
        return target

    def _tool_read_text(self, args: dict) -> dict:
        path = self._sandbox_path(args.get("path"), key="path")
        limit = _get_int(args, "max_chars", DEFAULT_READ_MAX_CHARS, 1, MAX_READ_MAX_CHARS)
        if not os.path.lexists(str(path)):
            message = f"文件不存在：{path}"
            return _result(False, False, message, {"path": str(path), "text": "", "chars": 0}, message)
        if not path.is_file():
            message = f"路径不是普通文件（可能是目录）：{path}"
            return _result(False, False, message, {"path": str(path), "text": "", "chars": 0}, message)
        try:
            raw_bytes = path.read_bytes()
        except OSError as exc:
            message = f"读取文件失败：{path}（{exc}）"
            return _result(False, False, message, {"path": str(path), "text": "", "chars": 0}, message)
        try:
            full_text = raw_bytes.decode("utf-8")
            lossy = False
        except UnicodeDecodeError:
            full_text = raw_bytes.decode("utf-8", errors="replace")
            lossy = True
        truncated = len(full_text) > limit
        text = full_text[:limit] if truncated else full_text
        data = {
            "path": str(path),
            "text": text,
            "chars": len(text),
            "total_chars": len(full_text),
            "truncated": bool(truncated),
            "encoding": "utf-8",
            "lossy": bool(lossy),
        }
        summary = f"已读取沙盒文件 {path}：共 {len(full_text)} 字" + (
            f"，按 max_chars 返回前 {len(text)} 字" if truncated else ""
        ) + ("（文件含非 UTF-8 字节，已替换显示）" if lossy else "")
        return _result(True, True, summary, data)

    def _tool_write_text(self, args: dict) -> dict:
        if "text" not in args or args.get("text") is None:
            raise ToolArgError("缺少必填参数 text（要写入的完整文本）")
        text = args.get("text")
        if not isinstance(text, str):
            raise ToolArgError("text 必须是字符串")
        if len(text) > MAX_SANDBOX_TEXT_CHARS:
            raise ToolArgError(f"text 过长（最多 {MAX_SANDBOX_TEXT_CHARS} 个字符）")
        overwrite = _get_bool(args, "overwrite", False)
        path = self._sandbox_path(args.get("path"), key="path")
        if path.is_dir():
            message = f"目标路径是目录，不能写入：{path}"
            return _result(False, False, message, {"path": str(path)}, message)
        existed = os.path.lexists(str(path))
        if existed and not overwrite:
            message = f"文件已存在：{path}；如确需覆盖，请显式传入 overwrite=true（本次未修改文件）"
            return _result(
                False,
                False,
                message,
                {"path": str(path), "exists": True, "created": False, "overwrote": False, "exists_guard": True},
                message,
            )
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _write_exact_text(path, text)
            readback = _read_exact_text(path)
        except (OSError, UnicodeError) as exc:
            message = f"写入文件失败：{path}（{exc}）"
            return _result(False, False, message, {"path": str(path), "verified_content": False}, message)
        verified_content = bool(readback == text)
        file_bytes = len(readback.encode("utf-8"))
        data = {
            "path": str(path),
            "bytes": file_bytes,
            "chars": len(readback),
            "verified_content": bool(verified_content),
            "created": bool(not existed),
            "overwrote": bool(existed),
        }
        if not verified_content:
            message = f"写入后回读内容与写入不一致：{path}"
            return _result(False, False, message, data, message)
        summary = (
            f"已{'覆盖写入' if existed else '新建并写入'}沙盒文件 {path}（{file_bytes} 字节）；"
            "回读内容与写入完全一致（已核验）"
        )
        return _result(True, True, summary, data)

    def _tool_append_text(self, args: dict) -> dict:
        if "text" not in args or args.get("text") is None:
            raise ToolArgError("缺少必填参数 text（要追加的文本）")
        text = args.get("text")
        if not isinstance(text, str):
            raise ToolArgError("text 必须是字符串")
        if len(text) > MAX_SANDBOX_TEXT_CHARS:
            raise ToolArgError(f"text 过长（最多 {MAX_SANDBOX_TEXT_CHARS} 个字符）")
        path = self._sandbox_path(args.get("path"), key="path")
        if path.is_dir():
            message = f"目标路径是目录，不能追加：{path}"
            return _result(False, False, message, {"path": str(path), "text": "", "bytes": 0}, message)
        existed = os.path.lexists(str(path))
        existing = ""
        if existed:
            try:
                existing = _read_exact_text(path)
            except UnicodeDecodeError:
                message = f"现有文件不是有效的 UTF-8 文本，拒绝追加以免损坏：{path}"
                return _result(False, False, message, {"path": str(path), "text": "", "bytes": 0}, message)
            except OSError as exc:
                message = f"读取现有文件失败：{path}（{exc}）"
                return _result(False, False, message, {"path": str(path), "text": "", "bytes": 0}, message)
        addition = text
        newline_before = False
        newline_after = False
        if existing and not existing.endswith(("\n", "\r")):
            addition = "\n" + addition
            newline_before = True
        if addition and not addition.endswith("\n"):
            addition = addition + "\n"
            newline_after = True
        new_text = existing + addition
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _write_exact_text(path, new_text)
            readback = _read_exact_text(path)
        except (OSError, UnicodeError) as exc:
            message = f"追加写入失败：{path}（{exc}）"
            return _result(False, False, message, {"path": str(path), "text": "", "bytes": 0}, message)
        verified_content = bool(readback == new_text)
        file_bytes = len(readback.encode("utf-8"))
        data = {
            "path": str(path),
            "bytes": file_bytes,
            "text": readback,
            "chars": len(readback),
            "appended": addition,
            "created": bool(not existed),
            "normalized_newline": bool(newline_before or newline_after),
            "verified_content": bool(verified_content),
        }
        if not verified_content:
            message = f"追加后回读内容与期望不一致：{path}"
            return _result(False, False, message, data, message)
        summary = (
            f"已向沙盒文件 {path} 追加 {len(addition)} 个字符（现共 {len(readback)} 字/{file_bytes} 字节"
            + ("，已按需补齐换行" if data["normalized_newline"] else "")
            + "）；回读一致（已核验）"
        )
        return _result(True, True, summary, data)

    def _tool_rename_path(self, args: dict) -> dict:
        src = self._sandbox_path(args.get("src"), key="src")
        dst = self._sandbox_path(args.get("dst"), key="dst")
        if os.path.normcase(str(src)) == os.path.normcase(str(dst)):
            raise ToolArgError("src 与 dst 不能指向同一路径")
        if not os.path.lexists(str(src)):
            message = f"源路径不存在，无法重命名：{src}"
            return _result(False, False, message, {"src": str(src), "dst": str(dst)}, message)
        if os.path.lexists(str(dst)):
            message = f"目标路径已存在：{dst}；重命名不会覆盖已有文件"
            return _result(False, False, message, {"src": str(src), "dst": str(dst), "dst_exists": True}, message)
        try:
            is_dir = src.is_dir()
            before = _fingerprint(src)
        except OSError as exc:
            message = f"读取源路径内容失败：{src}（{exc}）"
            return _result(False, False, message, {"src": str(src), "dst": str(dst)}, message)
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(str(src), str(dst))
        except OSError as exc:
            message = f"重命名失败：{src} → {dst}（{exc}）"
            return _result(False, False, message, {"src": str(src), "dst": str(dst)}, message)
        src_gone = not os.path.lexists(str(src))
        dst_there = os.path.lexists(str(dst))
        after: dict | None = None
        if dst_there:
            try:
                after = _fingerprint(dst)
            except OSError:
                after = None
        verified_content = bool(src_gone and dst_there and before == after)
        data = {
            "src": str(src),
            "dst": str(dst),
            "verified_content": bool(verified_content),
            "src_removed": bool(src_gone),
            "dst_exists": bool(dst_there),
            "is_dir": bool(is_dir),
        }
        if not verified_content:
            message = f"重命名后校验失败：源已移除={src_gone}，目标存在={dst_there}，内容一致={before == after}"
            return _result(False, False, message, data, message)
        summary = f"已将 {src} 重命名为 {dst}；目标内容与源一致且源路径已不存在（已核验）"
        return _result(True, True, summary, data)

    def _tool_delete_path(self, args: dict) -> dict:
        path = self._sandbox_path(args.get("path"), key="path")
        root = self._sandbox_root
        trash_root = root / TRASH_DIR_NAME
        if os.path.normcase(str(path)) == os.path.normcase(str(trash_root.resolve())):
            raise ToolArgError(f"不能删除 {TRASH_DIR_NAME} 备份目录本身")
        if not os.path.lexists(str(path)):
            message = f"路径不存在，无法软删除：{path}"
            return _result(False, False, message, {"path": str(path), "deleted": False}, message)
        try:
            is_dir = path.is_dir()
            before = _fingerprint(path)
        except OSError as exc:
            message = f"读取待删除路径内容失败：{path}（{exc}）"
            return _result(False, False, message, {"path": str(path), "deleted": False}, message)
        try:
            trash_root.mkdir(parents=True, exist_ok=True)
            trash_real = Path(os.path.realpath(str(trash_root)))
            if not _path_is_within(str(trash_real), str(root)):
                message = f"备份目录 {trash_root} 解析后指向沙盒之外，拒绝执行软删除"
                return _result(False, False, message, {"path": str(path), "deleted": False}, message)
            if not trash_real.is_dir():
                message = f"备份路径不是目录：{trash_real}"
                return _result(False, False, message, {"path": str(path), "deleted": False}, message)
        except OSError as exc:
            message = f"创建 .trash 备份目录失败：{exc}"
            return _result(False, False, message, {"path": str(path), "deleted": False}, message)
        timestamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        base_name = path.name
        trash_path = trash_real / f"{base_name}.{timestamp}"
        counter = 1
        while os.path.lexists(str(trash_path)):
            trash_path = trash_real / f"{base_name}.{timestamp}-{counter}"
            counter += 1
        try:
            os.rename(str(path), str(trash_path))
        except OSError as exc:
            message = f"软删除（移动到 .trash）失败：{path}（{exc}）"
            return _result(False, False, message, {"path": str(path), "deleted": False}, message)
        original_gone = not os.path.lexists(str(path))
        trash_there = os.path.lexists(str(trash_path))
        after: dict | None = None
        if trash_there:
            try:
                after = _fingerprint(trash_path)
            except OSError:
                after = None
        verified_content = bool(original_gone and trash_there and before == after)
        data = {
            "path": str(path),
            "trash_path": str(trash_path),
            "deleted": bool(verified_content),
            "verified_content": bool(verified_content),
            "original_exists": bool(not original_gone),
            "trash_exists": bool(trash_there),
            "is_dir": bool(is_dir),
        }
        if not verified_content:
            message = f"软删除校验失败：原路径已移除={original_gone}，备份存在={trash_there}，内容一致={before == after}"
            return _result(False, False, message, data, message)
        summary = f"已软删除 {path}（原路径已不存在）；备份位于 {trash_path}，内容一致（已核验，未永久删除）"
        return _result(True, True, summary, data)

    # ------------------------------------------------------- tool: browser

    def _tool_browser_open(self, args: dict) -> dict:
        return self._browser.execute("browser_open", args)

    def _tool_browser_read(self, args: dict) -> dict:
        return self._browser.execute("browser_read", args)

    def _tool_browser_fill(self, args: dict) -> dict:
        return self._browser.execute("browser_fill", args)

    def _tool_browser_select(self, args: dict) -> dict:
        return self._browser.execute("browser_select", args)

    def _tool_browser_click(self, args: dict) -> dict:
        return self._browser.execute("browser_click", args)

    def _tool_browser_close(self, args: dict) -> dict:
        return self._browser.execute("browser_close", args)

    def _tool_browser_new_window(self, args: dict) -> dict:
        return self._browser.execute("browser_new_window", args)

    def _tool_browser_maximize(self, args: dict) -> dict:
        return self._browser.execute("browser_maximize", args)

    def _tool_browser_pages(self, args: dict) -> dict:
        return self._browser.execute("browser_pages", args)

    # -------------------------------------------------- tool: visual fallback

    def _tool_visual_click(self, args: dict) -> dict:
        """Vision fallback: screenshot -> vision model -> real click (Canvas-only use)."""
        return self._visual.execute(args)

    # --------------------------------------------------------- tool: input

    def _tool_press_keys(self, args: dict) -> dict:
        if "keys" not in args or args.get("keys") is None:
            raise ToolArgError("缺少必填参数 keys（如 escape / enter / ctrl+l / alt+tab）")
        keys = args.get("keys")
        if not isinstance(keys, str) or not keys.strip():
            raise ToolArgError("keys 必须是非空字符串，如 escape / enter / ctrl+l / alt+tab")
        keys = keys.strip()
        if len(keys) > 80:
            raise ToolArgError("keys 过长（最多 80 字符）")
        try:
            W.parse_key_combo(keys)
        except W.WinHelpError as exc:
            raise ToolArgError(str(exc)) from exc
        fg = W.foreground_window()
        fg_hwnd = int(fg.get("hwnd") or 0)
        if not fg_hwnd or not W.is_window(fg_hwnd):
            message = "当前没有可用的前台窗口，无法发送按键"
            return _result(False, False, message, {"keys": keys, "foreground": None}, message)
        fg_brief = {"hwnd": fg_hwnd, "title": str(fg.get("title") or "")}
        try:
            W.send_key_combo(keys)
        except Exception as exc:  # noqa: BLE001
            message = f"发送按键 {keys} 失败：{exc}"
            return _result(False, False, message, {"keys": keys, "foreground": fg_brief}, str(exc))
        time.sleep(0.05)
        data = {
            "keys": keys,
            "foreground": fg_brief,
            "verified": False,
            "note": "仅向当前前台窗口发送按键，未做状态断言；请用 get_state/read_window 观察效果",
        }
        summary = (
            f"已向前台窗口「{fg_brief['title'] or '（无标题）'}」发送按键 {keys}"
            "（通用输入，未做状态断言；请用 get_state/read_window 观察效果）"
        )
        return _result(True, False, summary, data)

    def _tool_type_text(self, args: dict) -> dict:
        if "text" not in args or args.get("text") is None:
            raise ToolArgError("缺少必填参数 text（要输入的文本）")
        text = args.get("text")
        if not isinstance(text, str):
            raise ToolArgError("text 必须是字符串")
        if not text:
            raise ToolArgError("text 不能为空字符串")
        if len(text) > MAX_TYPE_TEXT_CHARS:
            raise ToolArgError(f"text 过长（最多 {MAX_TYPE_TEXT_CHARS} 个字符）")
        fg = W.foreground_window()
        fg_hwnd = int(fg.get("hwnd") or 0)
        if not fg_hwnd or not W.is_window(fg_hwnd):
            message = "当前没有可用的前台窗口，无法输入文本"
            return _result(False, False, message, {"chars": len(text), "foreground": None}, message)
        fg_brief = {"hwnd": fg_hwnd, "title": str(fg.get("title") or "")}
        try:
            W.send_text(text, interval=0.01 if len(text) <= 200 else 0.005)
        except Exception as exc:  # noqa: BLE001
            message = f"输入文本失败：{exc}"
            return _result(False, False, message, {"chars": len(text), "foreground": fg_brief}, str(exc))
        time.sleep(0.05)
        preview = text.replace("\r", " ").replace("\n", "⏎")[:40]
        data = {
            "chars": len(text),
            "preview": preview,
            "foreground": fg_brief,
            "verified": False,
            "note": "仅向当前前台窗口输入文本，未做状态断言；请用 get_state/read_window 观察效果",
        }
        summary = (
            f"已向前台窗口「{fg_brief['title'] or '（无标题）'}」输入 {len(text)} 个字符"
            f"（{preview}{'…' if len(text) > 40 else ''}；通用输入，未做状态断言）"
        )
        return _result(True, False, summary, data)

    # ------------------------------------------------------- tool: UIA find

    def _resolve_window_for_tool(self, target: Any) -> tuple[dict | None, str | None]:
        window = W.find_window(target)
        if window is None:
            if target is None:
                return None, "未找到前台窗口"
            if isinstance(target, int):
                return None, f"未找到 hwnd={target} 的可见窗口"
            return None, f"未找到标题匹配 {target!r} 的可见窗口"
        return window, None

    def _tool_uia_find(self, args: dict) -> dict:
        name = _get_optional_text(args, "name")
        control_type = _get_optional_text(args, "control_type")
        automation_id = _get_optional_text(args, "automation_id")
        exact = _get_bool(args, "exact", False)
        max_results = _get_int(args, "max_results", 20, 1, 100)
        target = _window_ref(args, "window")
        if name is None and control_type is None and automation_id is None:
            raise ToolArgError("至少提供 name、control_type 或 automation_id 之一")
        window, reason = self._resolve_window_for_tool(target)
        if window is None:
            message = reason or "未找到目标窗口"
            return _result(False, False, message, {"window": None, "matches": []}, message)
        hwnd = int(window["hwnd"])
        window_brief = {"hwnd": hwnd, "title": str(window.get("title") or "")}
        try:
            matches = W.uia_find(
                hwnd,
                name=name,
                control_type=control_type,
                exact=exact,
                automation_id=automation_id,
                max_results=max_results,
                timeout=8.0,
            )
        except Exception as exc:  # noqa: BLE001
            message = f"在窗口「{window_brief['title']}」中查找 UIA 控件失败：{exc}"
            return _result(False, False, message, {"window": window_brief, "matches": []}, str(exc))
        data = {"window": window_brief, "matches": matches, "count": len(matches)}
        if matches:
            preview = "；".join(
                f"{m.get('control_type')}「{str(m.get('name') or '')[:40]}」" for m in matches[:5]
            )
            summary = f"在窗口「{window_brief['title']}」中找到 {len(matches)} 个匹配控件：{preview}"
        else:
            summary = (
                f"在窗口「{window_brief['title']}」中未找到匹配控件"
                f"（name={name!r}，control_type={control_type!r}，automation_id={automation_id!r}）"
            )
        # The result is a direct observation of the live UIA tree (zero matches is
        # itself a real, verified state), so verified=True when the search ran.
        return _result(True, True, summary, data)

    def _tool_uia_click(self, args: dict) -> dict:
        name = _get_optional_text(args, "name")
        control_type = _get_optional_text(args, "control_type")
        automation_id = _get_optional_text(args, "automation_id")
        exact = _get_bool(args, "exact", False)
        target = _window_ref(args, "window")
        if name is None and control_type is None and automation_id is None:
            raise ToolArgError("至少提供 name、control_type 或 automation_id 之一")
        window, reason = self._resolve_window_for_tool(target)
        if window is None:
            message = reason or "未找到目标窗口"
            return _result(False, False, message, {"window": None, "clicked": None}, message)
        hwnd = int(window["hwnd"])
        window_brief = {"hwnd": hwnd, "title": str(window.get("title") or "")}
        if W.foreground_hwnd() != hwnd:
            try:
                W.focus_window(hwnd, 1.8)
            except Exception:  # noqa: BLE001
                pass
        try:
            clicked = W.uia_click(
                hwnd,
                name=name,
                control_type=control_type,
                exact=exact,
                automation_id=automation_id,
                timeout=8.0,
            )
        except Exception as exc:  # noqa: BLE001
            message = f"点击控件失败：{exc}"
            return _result(False, False, message, {"window": window_brief, "clicked": None}, str(exc))
        method = str(clicked.get("method") or "")
        verb = "Invoke" if method == "invoke" else "Click"
        data = {
            "window": window_brief,
            "clicked": clicked,
            "method": method,
            "verified": False,
            "note": "已确认控件存在并成功派发点击/Invoke，但未断言业务状态；请用 get_state/read_window 观察结果",
        }
        summary = (
            f"已通过 {verb} 触发控件 {clicked.get('control_type')}「{clicked.get('name')}」"
            f"（hwnd={hwnd}）；控件存在且动作已派发，但未做业务状态断言，请用 get_state/read_window 观察结果"
        )
        return _result(True, False, summary, data)

    def _tool_wechat_enter(self, args: dict) -> dict:
        """Click WeChat's landing-page “进入微信” button with a REAL mouse click.

        WeChat reports ``ButtonControl 进入微信`` in UIA, but UIA Invoke does
        nothing for this custom-drawn button (observed: Invoke returns success
        yet the window stays on 进入微信 / 切换账号).  So this skill locates
        the button with UIA, focuses the WeChat window, sends a physical
        SetCursorPos + mouse_event left click at the button centre, then polls
        the UIA text until the main UI appears.  It only clicks this one entry
        button; it never reads/sends chats and never clicks message content.
        """

        raw_wait = args.get("wait_s", 25)
        try:
            wait_s = float(raw_wait)
        except (TypeError, ValueError):
            raise ToolArgError("wait_s 必须是数字（秒）")
        wait_s = max(3.0, min(90.0, wait_s))
        wins = self._app_windows("wechat")
        if not wins:
            message = "未找到微信窗口；请先调用 open_app 打开微信，再进入微信。"
            return _result(False, False, message, {"window": None, "state": "no_window"}, message)
        window = wins[0]
        hwnd = int(window["hwnd"])
        started = time.monotonic()
        data: dict[str, Any] = {
            "window_before": {"hwnd": hwnd, "title": str(window.get("title") or "")},
            "clicked_button": None,
            "point_px": None,
            "click": None,
            "state_before": "unknown",
            "state_after": "unknown",
            "waited_s": 0.0,
            "note": "wechat_enter 只点击欢迎页的「进入微信」按钮；不读取/不发送聊天消息。",
        }

        def _focus() -> bool:
            try:
                if W.foreground_hwnd() == hwnd:
                    return True
                W.focus_window(hwnd, 2.0)
                time.sleep(0.25)
                return W.foreground_hwnd() == hwnd
            except Exception:  # noqa: BLE001
                return False

        try:
            before_text = W.uia_read_text(hwnd, max_chars=2000, timeout=6.0)
        except Exception as exc:  # noqa: BLE001
            message = f"读取微信窗口状态失败：{exc}"
            return _result(False, False, message, data, str(exc))
        state_before = _wechat_ui_state(before_text)
        data["state_before"] = state_before

        if state_before in ("main", "main_skeleton"):
            data.update({"state_after": state_before, "already_entered": True})
            return _result(
                True,
                True,
                "微信已经处于主界面（无需再点「进入微信」）。",
                data,
            )

        button: dict[str, Any] | None = None
        if state_before != "entering":
            try:
                matches = W.uia_find(
                    hwnd,
                    name="进入微信",
                    control_type="Button",
                    exact=True,
                    max_results=5,
                    timeout=8.0,
                )
            except Exception as exc:  # noqa: BLE001
                message = f"在微信窗口中查找「进入微信」按钮失败：{exc}"
                return _result(False, False, message, data, str(exc))
            button = next(
                (m for m in matches if "Button" in str(m.get("control_type") or "")),
                matches[0] if matches else None,
            )
            if button is None:
                message = (
                    "微信窗口里没有找到可点击的「进入微信」按钮"
                    f"（当前 UIA 状态：{state_before}）；请先观察微信窗口或确认已登录。"
                )
                return _result(False, False, message, data, message)
            rect = button.get("rect") if isinstance(button.get("rect"), dict) else {}
            try:
                bx = float(rect.get("x")); by = float(rect.get("y"))
                bw = float(rect.get("width")); bh = float(rect.get("height"))
            except (TypeError, ValueError):
                bx = by = bw = bh = 0.0
            if bw <= 0 or bh <= 0:
                message = "「进入微信」按钮的 UIA 矩形无效，无法定位点击位置。"
                return _result(False, False, message, data, message)
            px = int(round(bx + bw / 2.0))
            py = int(round(by + bh / 2.0))
            if not _focus():
                message = "无法把微信窗口切到前台，已取消点击（避免误点其它窗口）。"
                return _result(False, False, message, data, message)
            # Re-read foreground immediately before the physical click.
            if W.foreground_hwnd() != hwnd:
                message = "点击前微信窗口失去前台，已取消点击（避免误点其它窗口）。"
                return _result(False, False, message, data, message)
            try:
                clicked = click_physical(px, py)
            except Exception as exc:  # noqa: BLE001
                message = f"向微信「进入微信」按钮发送真实鼠标点击失败：{exc}"
                return _result(False, False, message, data, str(exc))
            data.update(
                {
                    "clicked_button": {
                        "name": button.get("name"),
                        "control_type": button.get("control_type"),
                        "rect": rect,
                    },
                    "point_px": {"x": px, "y": py},
                    "click": clicked,
                }
            )
            time.sleep(0.5)
        else:
            data["note"] = "微信已显示「正在进入」，无需再次点击；等待主界面出现。"

        # Poll UIA text for the main UI.  WeChat may take several seconds to
        # load after “正在进入”; a fresh window can appear.
        deadline = time.monotonic() + wait_s
        last_state = state_before
        last_hwnd = hwnd
        last_title = str(window.get("title") or "")
        while time.monotonic() < deadline:
            try:
                cur_wins = self._app_windows("wechat")
                if cur_wins:
                    last_hwnd = int(cur_wins[0]["hwnd"])
                    last_title = str(cur_wins[0].get("title") or "")
                txt = W.uia_read_text(last_hwnd, max_chars=2000, timeout=6.0)
                last_state = _wechat_ui_state(txt)
            except Exception:  # noqa: BLE001
                last_state = "unknown"
            if last_state in ("main", "main_skeleton"):
                break
            time.sleep(0.6)
        data["state_after"] = last_state
        data["window_after"] = {"hwnd": last_hwnd, "title": last_title}
        data["waited_s"] = round(time.monotonic() - started, 2)
        if last_state in ("main", "main_skeleton"):
            return _result(
                True,
                True,
                f"已用真实鼠标点击微信「进入微信」按钮并确认进入主界面（{data['waited_s']}s）；"
                "主界面 UIA 只暴露窗口骨架属正常（微信自绘界面）。",
                data,
            )
        if last_state == "entering":
            message = (
                f"已用真实鼠标点击「进入微信」，微信显示「正在进入」，但等待 {wait_s:g}s 内尚未确认主界面"
                "（可能登录/加载较慢）；请观察微信窗口，不要重复狂点。"
            )
            return _result(True, False, message, data)
        message = (
            f"已用真实鼠标点击「进入微信」，但等待 {wait_s:g}s 后仍未见主界面（当前状态：{last_state}）；"
            "可能未点中、仍在登录或需要人工处理；请观察窗口后再决定是否重试。"
        )
        return _result(True, False, message, data)

    def _tool_wechat_open_chat(self, args: dict) -> dict:
        """Open/switch a WeChat chat by name using Ctrl+F search + real Enter,
        then verify the opened chat title with a fresh screenshot + vision model.

        WeChat's main UI UIA is only a skeleton; this uses keyboard search
        (verified working: Ctrl+F -> 丹 -> Enter opened 丹; 电赛小组 -> Enter
        opened 电赛小组(4)) and vision verification.  No policy restrictions.
        """

        raw_name = _get_optional_text(args, "name")
        if raw_name is None:
            raise ToolArgError("缺少必填参数 name（要打开/切换的聊天或联系人名称）")
        name = normalize_chat_name(raw_name)
        if not name:
            raise ToolArgError("name 不能为空")
        try:
            wait_s = max(3.0, min(60.0, float(args.get("wait_s", 10))))
        except (TypeError, ValueError):
            raise ToolArgError("wait_s 必须是数字（秒）")
        started = time.monotonic()
        data: dict[str, Any] = {
            "requested": name,
            "raw_name": raw_name,
            "actual_chat": None,
            "matched": False,
            "search_query": name,
            "state_before": "unknown",
            "vlm_model": None,
            "note": "通过 Ctrl+F 搜索并回车打开聊天；用截图+视觉模型确认当前聊天标题，不读取/不保存聊天消息。",
        }
        def _pick_wechat() -> dict[str, Any] | None:
            """Pick the main WeChat window among possible overlays (largest/foreground)."""
            ws = self._app_windows("wechat")
            if not ws:
                return None

            def _area(w: dict[str, Any]) -> float:
                b = w.get("bounds") if isinstance(w.get("bounds"), dict) else {}
                try:
                    return float(b.get("width") or 0) * float(b.get("height") or 0)
                except (TypeError, ValueError):
                    return 0.0

            fg = W.foreground_hwnd()
            return max(ws, key=lambda w: (int(w.get("hwnd") or 0) == fg, _area(w)))

        win0 = _pick_wechat()
        if win0 is None:
            message = "未找到微信窗口；请先调用 open_app 打开微信（必要时 wechat_enter 进入主界面）。"
            return _result(False, False, message, data, message)
        hwnd = int(win0["hwnd"])
        try:
            if W.foreground_hwnd() != hwnd:
                W.focus_window(hwnd, 2.0)
                time.sleep(0.3)
        except Exception:  # noqa: BLE001
            pass
        try:
            text = W.uia_read_text(hwnd, max_chars=2000, timeout=6.0)
            st = _wechat_ui_state(text)
        except Exception as exc:  # noqa: BLE001
            message = f"读取微信窗口状态失败：{exc}"
            return _result(False, False, message, data, str(exc))
        data["state_before"] = st
        if st == "landing":
            entered = self._tool_wechat_enter({"wait_s": 25})
            if not entered.get("ok") or not entered.get("verified"):
                message = "微信还在欢迎页，尝试进入主界面失败：" + str(entered.get("summary") or entered.get("error"))
                data["enter"] = entered.get("data")
                return _result(False, False, message, data)
            time.sleep(0.5)
        elif st == "entering":
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                time.sleep(0.5)
                w2 = self._app_windows("wechat")
                if w2:
                    hwnd = int(w2[0]["hwnd"])
                    try:
                        st = _wechat_ui_state(W.uia_read_text(hwnd, max_chars=1600, timeout=5.0))
                    except Exception:  # noqa: BLE001
                        st = "unknown"
                    if st in ("main", "main_skeleton"):
                        break
            if st not in ("main", "main_skeleton"):
                message = "微信仍在进入主界面，尚未能打开聊天；请稍后重试。"
                return _result(False, False, message, data)
        elif st not in ("main", "main_skeleton"):
            # State can read "unknown" while a search overlay / transient popup is
            # open, or when a second WeChat window (e.g. 搜一搜) is on top.
            # Escape overlays, re-pick the main window, and proceed if it is a
            # WeChat window with a main-ish size; do NOT block on transient UIA.
            for _ in range(2):
                try:
                    self._tool_press_keys({"keys": "escape"})
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(0.3)
            time.sleep(0.5)
            w2 = _pick_wechat()
            if w2 is not None:
                hwnd = int(w2["hwnd"])
                try:
                    W.focus_window(hwnd, 2.0)
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(0.25)
                try:
                    st = _wechat_ui_state(W.uia_read_text(hwnd, max_chars=1600, timeout=5.0))
                except Exception:  # noqa: BLE001
                    st = "unknown"
            if st == "landing":
                entered = self._tool_wechat_enter({"wait_s": 25})
                if not entered.get("ok") or not entered.get("verified"):
                    message = "微信在欢迎页，尝试进入主界面失败：" + str(entered.get("summary") or entered.get("error"))
                    return _result(False, False, message, data)
                time.sleep(0.5)
            # If still unknown/main_skeleton: proceed with keyboard search on the
            # largest WeChat window; the VLM verification after Enter will tell
            # us the actual chat and verified=False if it did not work.

        win1 = _pick_wechat()
        if win1 is None:
            message = "微信窗口在打开聊天前消失。"
            return _result(False, False, message, data)
        hwnd = int(win1["hwnd"])
        try:
            if W.foreground_hwnd() != hwnd:
                W.focus_window(hwnd, 2.5)
                time.sleep(0.35)
        except Exception:  # noqa: BLE001
            pass
        if W.foreground_hwnd() != hwnd:
            message = "无法把微信切到前台，已取消搜索/输入（避免把文字打进其它窗口）。"
            return _result(False, False, message, data)

        # Ctrl+F -> select all -> type name -> Enter (all verified manually).
        for keys, pause in (("ctrl+f", 0.4), ("ctrl+a", 0.15)):
            r = self._tool_press_keys({"keys": keys})
            if not r.get("ok"):
                message = f"向微信发送 {keys} 失败：{r.get('summary') or r.get('error')}"
                return _result(False, False, message, data)
            time.sleep(pause)
        r = self._tool_type_text({"text": name})
        if not r.get("ok"):
            message = f"在微信搜索框输入「{name}」失败：{r.get('summary') or r.get('error')}"
            return _result(False, False, message, data)
        time.sleep(1.25)
        r = self._tool_press_keys({"keys": "enter"})
        if not r.get("ok"):
            message = f"向微信发送 Enter 失败：{r.get('summary') or r.get('error')}"
            return _result(False, False, message, data)
        time.sleep(1.3)

        data["state_after"] = _wechat_ui_state(
            W.uia_read_text(hwnd, max_chars=1200, timeout=3.0)
        ) if W.is_window(hwnd) else "closed"
        try:
            vr = read_wechat_chat()
            actual = vr.get("chat")
            data["actual_chat"] = actual
            data["vlm_model"] = vr.get("model")
            data["vlm_raw_reply"] = vr.get("raw_reply")
            matched = chat_names_match(name, actual)
            data["matched"] = bool(matched)
            data["elapsed_s"] = round(time.monotonic() - started, 2)
            if matched:
                return _result(
                    True,
                    True,
                    f"已打开微信聊天「{actual}」（Ctrl+F 搜索「{name}」并回车；截图视觉确认当前聊天标题一致）。",
                    data,
                )
            message = (
                f"已在微信搜索「{name}」并回车，但截图视觉确认当前打开的聊天是「{actual or '未识别'}」，"
                "与目标名称不一致；可能名称不完全匹配或搜索结果不是目标，请换更完整的名称重试。"
            )
            return _result(True, False, message, data)
        except Exception as exc:  # noqa: BLE001
            data["elapsed_s"] = round(time.monotonic() - started, 2)
            message = (
                f"已发送 Ctrl+F 搜索「{name}」并回车，但视觉确认失败（{type(exc).__name__}: {exc}）；"
                "无法确认实际打开了哪个聊天，请观察微信窗口。"
            )
            return _result(True, False, message, data)

    def _tool_desktop_click(self, args: dict) -> dict:
        """Vision-based real click on ANY foreground/window (no browser needed).

        Screenshot -> vision model location -> SetCursorPos + mouse_event left
        click.  Intended for WeChat's custom-drawn UI and other UIA-invisible
        controls.  No policy gate; verified=True means the click was dispatched
        (business result must be observed/verified separately).
        """

        target = _get_optional_text(args, "target")
        if target is None:
            raise ToolArgError("缺少必填参数 target（要点击的控件视觉描述）")
        target = target.strip()
        if not target:
            raise ToolArgError("target 不能为空")
        try:
            wait_s = max(0.2, min(5.0, float(args.get("wait_s", 0.7))))
        except (TypeError, ValueError):
            raise ToolArgError("wait_s 必须是数字（秒）")
        data: dict[str, Any] = {"target": target, "window": None, "point_norm": None, "point_px": None, "click": None}
        win_ref = _window_ref(args, "window")
        if win_ref is not None:
            window, reason = self._resolve_window_for_tool(win_ref)
            if window is None:
                message = reason or "未找到目标窗口"
                return _result(False, False, message, data, message)
            hwnd = int(window["hwnd"])
            try:
                if W.foreground_hwnd() != hwnd:
                    W.focus_window(hwnd, 2.5)
                    time.sleep(0.35)
            except Exception:  # noqa: BLE001
                pass
            if W.foreground_hwnd() != hwnd:
                message = f"无法把窗口「{window.get('title')}」切到前台，已取消视觉点击。"
                return _result(False, False, message, data)
            data["window"] = {"hwnd": hwnd, "title": str(window.get("title") or "")}
        else:
            try:
                fg = W.foreground_window() if hasattr(W, "foreground_window") else None
            except Exception:  # noqa: BLE001
                fg = None
            data["window"] = {"hwnd": int(W.foreground_hwnd()), "title": str((fg or {}).get("title") or "")}
        try:
            loc = locate_target_on_screen(target)
        except Exception as exc:  # noqa: BLE001
            message = f"视觉定位「{target}」失败：{exc}"
            return _result(False, False, message, data, str(exc))
        px = loc["point_px"]
        data.update(
            {
                "model": loc.get("model"),
                "point_norm": loc.get("point_norm"),
                "point_px": px,
                "raw_reply": loc.get("raw_reply"),
                "screen": loc.get("screen"),
            }
        )
        try:
            clicked = click_physical(int(px["x"]), int(px["y"]))
            data["click"] = clicked
        except Exception as exc:  # noqa: BLE001
            message = f"视觉定位成功但真实鼠标点击失败：{exc}"
            return _result(False, False, message, data, str(exc))
        time.sleep(wait_s)
        data["note"] = "已发送真实鼠标点击；是否命中业务目标需用截图/桌面观察确认（verified 只表示点击已派发）。"
        return _result(
            True,
            True,
            f"已用视觉定位（{loc.get('model')}）并向「{target}」发送真实鼠标点击（{px['x']},{px['y']}）；请观察结果。",
            data,
        )

    def _tool_uia_set_text(self, args: dict) -> dict:
        if "text" not in args or args.get("text") is None:
            raise ToolArgError("缺少必填参数 text（要写入控件的文本）")
        text = args.get("text")
        if not isinstance(text, str):
            raise ToolArgError("text 必须是字符串")
        if len(text) > MAX_TYPE_TEXT_CHARS:
            raise ToolArgError(f"text 过长（最多 {MAX_TYPE_TEXT_CHARS} 个字符）")
        name = _get_optional_text(args, "name")
        control_type = _get_optional_text(args, "control_type")
        automation_id = _get_optional_text(args, "automation_id")
        exact = _get_bool(args, "exact", False)
        target = _window_ref(args, "window")
        if name is None and control_type is None and automation_id is None:
            raise ToolArgError("至少提供 name、control_type 或 automation_id 之一")
        window, reason = self._resolve_window_for_tool(target)
        if window is None:
            message = reason or "未找到目标窗口"
            return _result(False, False, message, {"window": None, "control": None}, message)
        hwnd = int(window["hwnd"])
        window_brief = {"hwnd": hwnd, "title": str(window.get("title") or "")}
        if W.foreground_hwnd() != hwnd:
            try:
                W.focus_window(hwnd, 1.8)
            except Exception:  # noqa: BLE001
                pass
        try:
            outcome = W.uia_set_text(
                hwnd,
                name=name,
                control_type=control_type,
                exact=exact,
                automation_id=automation_id,
                text=text,
                timeout=8.0,
            )
        except Exception as exc:  # noqa: BLE001
            message = f"设置控件文本失败：{exc}"
            return _result(False, False, message, {"window": window_brief, "control": None}, str(exc))
        control = outcome.get("control") if isinstance(outcome.get("control"), dict) else {}
        data = {
            "window": window_brief,
            "control": control,
            "method": outcome.get("method"),
            "readback": outcome.get("readback"),
            "text_chars": len(text),
            "verified": bool(outcome.get("verified")),
        }
        if not outcome.get("ok"):
            error = str(outcome.get("error") or "设置文本失败")
            summary = f"设置控件文本失败：{error}"
            return _result(False, False, summary, data, error)
        preview = text if len(text) <= 40 else text[:40] + "…"
        control_label = f"{control.get('control_type')}「{control.get('name')}」"
        if outcome.get("verified"):
            summary = f"已通过 ValuePattern 将控件 {control_label} 的文本设置为「{preview}」，回读一致（已核验）"
            return _result(True, True, summary, data)
        readback = outcome.get("readback")
        if readback is None:
            summary = f"已调用 ValuePattern.SetValue 设置控件 {control_label} 的文本，但无法回读验证"
            return _result(True, False, summary, data)
        error = f"回读文本与设置值不一致（可能被控件规范化或拒绝）；回读：{str(readback)[:80]!r}"
        summary = f"设置控件 {control_label} 的文本未通过回读核验：{error}"
        return _result(False, False, summary, data, error)


__all__ = [
    "ToolBox",
    "ToolArgError",
    "TOOL_NAMES",
    "DEFAULT_MAX_CHARS",
    "SANDBOX_ENV",
    "normalize_expression",
    "safe_eval",
    "calculator_eval",
    "redact_sensitive",
    "normalize_app",
]
