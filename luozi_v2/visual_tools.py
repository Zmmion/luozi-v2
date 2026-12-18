"""Vision fallback tool for Luozi v2: screenshot -> vision model -> real click.

``visual_click`` exists for controls that have **no DOM selector and no UIA
representation** - the evaluation fixture ``eval/web/canvas.html`` draws its
「启动」/「重置」buttons inside an HTML ``<canvas>``, so DOM tools cannot find
them.  It is a fallback, not the primary interaction path: normal DOM buttons
must keep using ``browser_click``; UIA controls must keep using ``uia_click``.

Flow of ``visual_click``
------------------------
1. **Safety gate (before any screenshot or model call).**  This ToolBox must
   own a live Playwright/Edge browser session (opened via ``browser_open``);
   the Edge window belonging to that session is located by the Edge PIDs the
   browser session spawned (title keywords only as a last-resort fallback).
   If it is not the foreground window we focus it and require the foreground
   to actually become that Edge window.  DSH / Notepad / any other window
   being in front causes a refusal - the tool never clicks on applications it
   does not own.  This version deliberately supports only pages of the
   ToolBox's own Edge session (not arbitrary self-drawn desktop apps).
2. **Capture** the primary screen at physical resolution (``mss``, fallback
   ``PIL.ImageGrab``).  The process is made DPI-aware first: on this 150% DPI
   machine the physical screen is 2560x1600 while DPI-virtualized metrics
   report 1707x1067, so screenshot pixels, window bounds and ``SetCursorPos``
   are all physical pixels here.
3. Ask an OpenAI-compatible Chat Completions vision model to locate the
   centre of ``target``.  The screenshot is sent as
   ``data:image/png;base64,...``.  Default model ``gui-plus-2026-02-26``;
   on any transport / HTTP / parse / range failure it automatically falls
   back to ``qwen3-vl-plus`` (``LUOZI_V2_VISUAL_MODEL`` or the ``model``
   argument override the primary model).  The prompt asks for one JSON object
   ``{"x": <0..1000>, "y": <0..1000>}`` (x right, y down, relative to the
   whole screenshot).
4. Parse tolerantly: ``x``/``y`` numbers or ``[a, b]`` ranges (range centre),
   ``{"point": [x, y]}``, ``{"bbox": [x1,y1,x2,y2]}``, top-level arrays,
   fenced JSON, or ``x=..., y=...`` in prose; all numbers must be in 0..1000.
5. Map normalised -> physical pixel: ``px = left + x/1000*width`` (clamped),
   ``py = top + y/1000*height``.
6. Re-check that the foreground is still our Edge window and that the point
   lies inside that window's bounds; otherwise abort **without clicking**.
7. Click once with ``SetCursorPos`` + ``mouse_event(LEFTDOWN/LEFTUP)``; wait
   0.8 s.
8. **Evidence:** capture again and compute the pixel-diff ratio; read the
   browser page text/url before and after through the Playwright session.

Result semantics
----------------
``ok=True``      the model returned a valid point in 0..1000 and the real
                 mouse click was dispatched (or, on failure, ``ok=False`` with
                 a readable Chinese ``error``).
``verified=True`` the click was dispatched **and** an observable change was
                 detected: the browser page text/url changed (for the Canvas
                 page: ``未启动`` -> ``已启动``), or the screen diff exceeded
                 a small noise threshold.  It means "the click had an
                 observable effect", **not** that the intended business goal
                 was achieved: a click on empty canvas changes the state to
                 ``未点中按钮`` too.  The planner must still call
                 ``browser_read`` / ``observe`` to confirm the business state.

``data`` (on success) contains::

    target, model, model_requested, fallback_used, models_tried, attempts,
    point_norm {x,y}, point_px {x,y}, screen {width,height,left,top,backend},
    image_size {width,height}, changed, before_after_diff, changed_pixels,
    screen_changed, dom_changed, changed_basis, verified_basis,
    raw_model_reply, window {hwnd,title}, window_bounds, click,
    page_before {title,url,text}, page_after {title,url,text}, elapsed_ms

Screenshots are kept only in memory (never written to disk); only the raw
model reply text is recorded.  The API key is never logged or returned.
"""

from __future__ import annotations

import base64
import ctypes
import io
import json
import math
import os
import re
import time
from typing import Any, Callable, Sequence

from . import _winhelp as W
from .llm import LLMClient, LLMError, load_api_key

DEFAULT_VISUAL_MODEL = "gui-plus-2026-02-26"
FALLBACK_VISUAL_MODEL = "qwen3-vl-plus"
ENV_VISUAL_MODEL = "LUOZI_V2_VISUAL_MODEL"
DEFAULT_TIMEOUT = 30.0
MIN_TIMEOUT = 3.0
MAX_TIMEOUT = 120.0
MAX_TARGET_CHARS = 300
DEFAULT_SETTLE_SECONDS = 0.8
DEFAULT_FOCUS_SETTLE_SECONDS = 0.25
# Screen-diff heuristic: a few hundred changed pixels (channel delta > 16).
# Captured before/after frames on a static page can differ by a little UI
# noise (caret/clock/taskbar); the DOM text comparison is the primary evidence
# for browser pages, the pixel diff is a secondary signal for non-DOM changes.
SCREEN_CHANGE_MIN_PIXELS = 300
PIXEL_DELTA_THRESHOLD = 16
# Title keywords accepted only as a last-resort window-ownership fallback when
# Edge PID tracking yields no candidates (the browser session must still be
# live and owned by this ToolBox).
_VISUAL_TITLE_KEYWORDS = (
    "Visual Canvas",
    "评测商城",
    "机械键盘",
    "个人资料",
    "维护通知",
    "Luozi v2",
)
TOOL_NAMES: tuple[str, ...] = ("visual_click",)


class VisualArgError(ValueError):
    """Invalid ``visual_click`` argument (reported as ok=False)."""


class VisualParseError(ValueError):
    """The vision model reply could not be parsed into a valid 0..1000 point."""


class VisualError(RuntimeError):
    """Capture / click / safety failure inside the visual fallback."""


# ---------------------------------------------------------------------------
# result helper
# ---------------------------------------------------------------------------


def _mk_result(ok: bool, verified: bool, summary: str, data: dict | None = None, error: str | None = None) -> dict:
    ok = bool(ok)
    if not ok:
        verified = False
        if not error:
            error = str(summary or "视觉兜底执行失败")
    else:
        error = None
        verified = bool(verified)
    text = str(summary or "").strip()
    if not text:
        text = str(error) if error else ("完成" if ok else "失败")
    return {
        "ok": ok,
        "verified": verified,
        "summary": text,
        "data": data if isinstance(data, dict) else {},
        "error": error if not ok else None,
    }


# ---------------------------------------------------------------------------
# tolerant parsing of visual point replies
# ---------------------------------------------------------------------------

_NUM_PAT = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        text = value.strip().rstrip("%")
        if re.fullmatch(_NUM_PAT, text):
            try:
                number = float(text)
            except (TypeError, ValueError):
                return None
            return number if math.isfinite(number) else None
    return None


def _numbers(value: Any, depth: int = 0) -> list[float]:
    """Flatten nested numeric values/lists (``[a,b]``, ``[[a,b]]``, ...)."""

    if depth > 6:
        return []
    out: list[float] = []
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, (list, tuple)):
                out.extend(_numbers(item, depth + 1))
            else:
                number = _to_float(item)
                if number is not None:
                    out.append(number)
    else:
        number = _to_float(value)
        if number is not None:
            out.append(number)
    return out


def _check_range(number: float) -> float:
    if not math.isfinite(number) or number < 0.0 or number > 1000.0:
        raise VisualParseError(f"坐标超出 0..1000 范围：{number!r}（归一化坐标必须在 0 到 1000 之间）")
    return number


def _validated_point(x: float, y: float) -> dict:
    x = _check_range(float(x))
    y = _check_range(float(y))
    return {"x": round(x, 3), "y": round(y, 3)}


def _pair_from_raw(xraw: Any, yraw: Any) -> dict | None:
    xs = _numbers(xraw)
    ys = _numbers(yraw)
    if not xs or not ys:
        return None
    for number in xs + ys:
        _check_range(number)
    x = xs[0] if len(xs) == 1 else (min(xs) + max(xs)) / 2.0
    y = ys[0] if len(ys) == 1 else (min(ys) + max(ys)) / 2.0
    return _validated_point(x, y)


def _from_sequence(seq: Sequence[Any]) -> dict | None:
    nums = _numbers(seq)
    if len(nums) == 2:
        return _validated_point(nums[0], nums[1])
    if len(nums) == 4:
        for number in nums:
            _check_range(number)
        x1, y1, x2, y2 = nums
        return _validated_point((x1 + x2) / 2.0, (y1 + y2) / 2.0)
    return None


def _from_any(obj: Any) -> dict | None:
    if isinstance(obj, dict):
        return _from_dict(obj)
    if isinstance(obj, (list, tuple)):
        nums = _numbers(obj)
        if len(nums) in (2, 4):
            return _from_sequence(obj)
        for item in obj[:8]:
            found = _from_any(item)
            if found is not None:
                return found
        return None
    return None


def _from_dict(obj: dict) -> dict | None:
    lower: dict[str, Any] = {}
    for key, value in obj.items():
        lower[str(key).strip().lower()] = value
    # 1) direct x / y (numbers, or [a, b] ranges -> range centre)
    if "x" in lower and "y" in lower:
        found = _pair_from_raw(lower["x"], lower["y"])
        if found is not None:
            return found
    if "x" in lower and "y" not in lower:
        # e.g. {"x": [512, 300]} as a single point pair
        nums = _numbers(lower["x"])
        if len(nums) == 2:
            return _validated_point(nums[0], nums[1])
    # 2) point / center / coordinates / target variants
    for key in (
        "point",
        "center",
        "centre",
        "coordinates",
        "coordinate",
        "coord",
        "coords",
        "pos",
        "position",
        "location",
        "click",
        "click_point",
        "target_point",
        "clicked_point",
        "target",
    ):
        if key in lower:
            value = lower[key]
            if isinstance(value, (dict, list, tuple)):
                found = _from_any(value)
                if found is not None:
                    return found
    # 3) bbox / rect variants -> centre
    for key in ("bbox", "box", "rect", "rectangle", "bounds", "region"):
        if key in lower:
            nums = _numbers(lower[key])
            if len(nums) in (2, 4):
                found = _from_sequence(nums)
                if found is not None:
                    return found
    # 4) list of candidate points -> first valid
    for key in ("points", "candidates", "results"):
        value = lower.get(key)
        if isinstance(value, (list, tuple)) and value:
            for item in value[:8]:
                found = _from_any(item)
                if found is not None:
                    return found
    # 5) nested result containers
    for key in ("result", "data", "answer", "output", "response", "payload"):
        value = lower.get(key)
        if isinstance(value, (dict, list, tuple)) and not any(
            k in lower for k in ("x", "y", "point", "center", "bbox")
        ):
            found = _from_any(value)
            if found is not None:
                return found
    return None


def _json_candidates(text: str) -> list[str]:
    """Extract candidate JSON snippets (fences, balanced objects/arrays, raw)."""

    raw = text.strip()
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        item = item.strip()
        if item and item not in seen and len(out) < 24:
            seen.add(item)
            out.append(item)

    for block in re.findall(r"```[A-Za-z0-9_-]*\s*(.*?)```", raw, flags=re.S):
        _add(block)
    if raw.startswith("```"):
        stripped = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", raw)
        stripped = re.sub(r"\s*```\s*$", "", stripped)
        _add(stripped)
    _add(raw)
    for opener, closer in (("{", "}"), ("[", "]")):
        start = raw.find(opener)
        while start != -1 and len(out) < 24:
            depth = 0
            in_str = False
            escaped = False
            end = -1
            for index in range(start, len(raw)):
                char = raw[index]
                if in_str:
                    if escaped:
                        escaped = False
                    elif char == "\\":
                        escaped = True
                    elif char == '"':
                        in_str = False
                    continue
                if char == '"':
                    in_str = True
                elif char == opener:
                    depth += 1
                elif char == closer:
                    depth -= 1
                    if depth == 0:
                        end = index
                        break
            if end != -1:
                _add(raw[start : end + 1])
            start = raw.find(opener, start + 1)
    return out


_COORD_KEYS = {
    "x",
    "y",
    "point",
    "center",
    "centre",
    "coordinates",
    "coordinate",
    "coord",
    "coords",
    "pos",
    "position",
    "location",
    "click",
    "click_point",
    "target_point",
    "clicked_point",
    "target",
    "bbox",
    "box",
    "rect",
    "rectangle",
    "bounds",
    "region",
    "points",
    "candidates",
}


def _looks_coordinate_like(obj: Any) -> bool:
    """True when parsed JSON clearly tried to answer with coordinates."""

    if isinstance(obj, dict):
        lower = {str(key).strip().lower() for key in obj}
        return bool(lower & _COORD_KEYS)
    if isinstance(obj, (list, tuple)):
        return len(_numbers(obj)) in (2, 4)
    return False


def parse_visual_point(reply: Any) -> dict:
    """Parse a vision-model reply into ``{"x": float, "y": float}`` in 0..1000.

    Accepts dict x/y numbers or [a,b] ranges (range centre), point/center/bbox
    arrays, top-level arrays, fenced JSON and JSON embedded in prose, plus a
    regex fallback for ``x=..., y=...`` / ``(x, y)``.  Raises
    :class:`VisualParseError` when no valid point in 0..1000 can be found.
    """

    if isinstance(reply, dict):
        found = _from_any(reply)
        if found is not None:
            return found
        raise VisualParseError("回复 JSON 中没有可用的 x/y 坐标（需要 0..1000 的 x、y）")
    if isinstance(reply, (list, tuple)):
        found = _from_any(reply)
        if found is not None:
            return found
        raise VisualParseError("回复数组中没有可用的 x/y 坐标（需要 0..1000 的 x、y）")
    if not isinstance(reply, str):
        raise VisualParseError("视觉模型回复类型无效（期望字符串）")
    raw = reply.strip()
    if not raw:
        raise VisualParseError("视觉模型回复为空")
    errors: list[str] = []
    coordinate_like = False
    for candidate in _json_candidates(raw):
        if coordinate_like and errors:
            # Already saw coordinate-shaped JSON with invalid values; do not
            # pick a nested "(a, b)" array out of that invalid structure.
            break
        try:
            obj = json.loads(candidate)
        except Exception:
            continue
        try:
            found = _from_any(obj)
        except VisualParseError as exc:
            errors.append(str(exc))
            coordinate_like = True
            continue
        if found is not None:
            return found
        if _looks_coordinate_like(obj):
            coordinate_like = True
    if errors and coordinate_like:
        # The model did return coordinate-shaped JSON, but the values were
        # invalid (e.g. out of 0..1000).  Do not let the regex fallbacks pick
        # a random "(a, b)" out of the invalid structure.
        snippet = re.sub(r"\s+", " ", raw)[:160]
        raise VisualParseError(f"{errors[0]}；回复片段：{snippet}")
    # The real gui-plus / qwen3-vl replies occasionally drop their JSON
    # brackets, e.g. ``{"x": 176, 392}`` / ``{"x": 337, 389, "y": 394}``
    # (meaning the point (176, 392) / (337, 389)).  Treat the first two
    # numbers after "x" as the (x, y) pair for these malformed variants.
    try:
        match = re.search(
            r"""(?is)["']?x["']?\s*[:=：]\s*(""" + _NUM_PAT + r""")\s*[,，]\s*(""" + _NUM_PAT + r""")(?!\s*\])""",
            raw,
        )
        if match:
            return _validated_point(float(match.group(1)), float(match.group(2)))
    except VisualParseError as exc:
        errors.append(str(exc))
    # ``{"x": [a, b]}`` (single bracketed pair, possibly with trailing junk)
    try:
        match = re.search(
            r"""(?is)["']?x["']?\s*[:=：]\s*\[\s*(""" + _NUM_PAT + r""")\s*[,，]\s*(""" + _NUM_PAT + r""")\s*\]""",
            raw,
        )
        if match:
            return _validated_point(float(match.group(1)), float(match.group(2)))
    except VisualParseError as exc:
        errors.append(str(exc))
    # regex fallback 1: x=500, y=300 / "x": 500 ... "y": 300 (non-JSON prose)
    try:
        match = re.search(
            r"(?is)\bx\s*[:=：]\s*(" + _NUM_PAT + r")\b.*?\by\s*[:=：]\s*(" + _NUM_PAT + r")\b",
            raw,
        )
        if match:
            return _validated_point(float(match.group(1)), float(match.group(2)))
    except VisualParseError as exc:
        errors.append(str(exc))
    # regex fallback 2: a bare pair "(500, 300)" / "[500, 300]" / "（500，300）"
    try:
        match = re.search(
            r"[\[\(（]\s*(" + _NUM_PAT + r")\s*[,，]\s*(" + _NUM_PAT + r")\s*[\]\)）]",
            raw,
        )
        if match:
            return _validated_point(float(match.group(1)), float(match.group(2)))
    except VisualParseError as exc:
        errors.append(str(exc))
    detail = ("；" + errors[0]) if errors else ""
    snippet = re.sub(r"\s+", " ", raw)[:160]
    raise VisualParseError(f"无法从视觉模型回复中解析出合法坐标（需要 0..1000 的 x、y）{detail}；回复片段：{snippet}")


# ---------------------------------------------------------------------------
# coordinate mapping / prompt / screen helpers
# ---------------------------------------------------------------------------


def map_normalized_to_pixel(
    x: Any,
    y: Any,
    width: int,
    height: int,
    *,
    left: int = 0,
    top: int = 0,
) -> dict:
    """Map a normalised 0..1000 point to a physical screen pixel.

    ``px = left + x/1000 * width``, ``py = top + y/1000 * height`` (rounded and
    clamped to the screen rectangle).  ``left``/``top`` are the primary
    monitor's physical origin (0,0 on a single-monitor setup).
    """

    try:
        nx = float(x)
        ny = float(y)
        w = int(width)
        h = int(height)
        lx = int(left)
        ty = int(top)
    except (TypeError, ValueError) as exc:
        raise VisualArgError(f"坐标映射参数无效：{exc}") from exc
    if not (math.isfinite(nx) and math.isfinite(ny)):
        raise VisualParseError("归一化坐标不是有限数字")
    if nx < 0.0 or nx > 1000.0 or ny < 0.0 or ny > 1000.0:
        raise VisualParseError(f"归一化坐标超出 0..1000：x={nx}, y={ny}")
    if w <= 0 or h <= 0:
        raise VisualParseError(f"屏幕尺寸无效：{w}x{h}")
    px = int(round(lx + nx * w / 1000.0))
    py = int(round(ty + ny * h / 1000.0))
    px = max(lx, min(lx + w - 1, px))
    py = max(ty, min(ty + h - 1, py))
    return {"x": px, "y": py}


def build_visual_prompt(target: str, width: int, height: int) -> str:
    """Prompt asking for the target's centre as JSON {x, y} in 0..1000."""

    return (
        f"这是一张电脑屏幕截图，整张图片宽 {int(width)} 像素、高 {int(height)} 像素。\n"
        f"请在这张截图中找到目标控件的中心点：{target}。\n"
        '请只输出一个 JSON 对象，格式为 {"x": 整数, "y": 整数}：'
        "其中 x、y 是目标中心点相对整张截图宽高的归一化坐标，取值范围 0 到 1000"
        "（x 向右增大，y 向下增大；左上角为 (0, 0)，右下角为 (1000, 1000)）。\n"
        "不要输出任何解释、markdown 代码块或其它文字。"
    )


def ensure_dpi_aware() -> bool:
    """Make this process DPI-aware so screenshots / SetCursorPos use physical pixels."""

    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        try:
            # PER_MONITOR_AWARE_V2 = -4; ignore failures on older Windows.
            user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            pass
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass
        return True
    except Exception:
        return False


def capture_primary_screen() -> tuple[Any, dict]:
    """Capture the primary screen at physical resolution.

    Returns ``(PIL.Image RGB, screen_dict)``; tries ``mss`` first, then
    ``PIL.ImageGrab``.  The screen dict has ``left, top, width, height, backend``.
    """

    ensure_dpi_aware()
    try:
        import mss as _mss  # type: ignore[import-not-found]

        factory = getattr(_mss, "MSS", None) or _mss.mss
        with factory() as sct:
            monitors = list(sct.monitors)
            mon = monitors[1] if len(monitors) > 1 else monitors[0]
            shot = sct.grab(mon)
            from PIL import Image

            image = Image.frombytes("RGB", shot.size, shot.rgb)
            return image, {
                "left": int(mon.get("left", 0)),
                "top": int(mon.get("top", 0)),
                "width": int(mon.get("width", image.width)),
                "height": int(mon.get("height", image.height)),
                "backend": "mss",
            }
    except Exception:
        pass
    try:
        from PIL import ImageGrab

        image = ImageGrab.grab().convert("RGB")
        return image, {"left": 0, "top": 0, "width": image.width, "height": image.height, "backend": "PIL.ImageGrab"}
    except Exception as exc:  # noqa: BLE001
        raise VisualError(f"截取主屏失败：{type(exc).__name__}: {exc}") from exc


def encode_png_base64(image: Any) -> str:
    """Encode a PIL image as PNG base64 (no data-URL prefix)."""

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def screen_diff(before: Any, after: Any, *, pixel_threshold: int = PIXEL_DELTA_THRESHOLD) -> dict:
    """Pixel difference between two same-size PIL images (before/after click).

    A pixel counts as changed when any RGB channel differs by more than
    ``pixel_threshold``.  ``changed`` is True when at least
    ``SCREEN_CHANGE_MIN_PIXELS`` pixels changed (small noise guard).
    """

    threshold = max(0, int(pixel_threshold))
    base = {
        "changed": False,
        "changed_pixels": 0,
        "diff_ratio": 0.0,
        "pixel_threshold": threshold,
        "comparable": False,
    }
    if before is None or after is None:
        return {**base, "error": "缺少 before/after 截图"}
    try:
        from PIL import ImageChops

        if before.size != after.size:
            total = int(before.size[0]) * int(before.size[1])
            return {
                "changed": total > 0,
                "changed_pixels": total,
                "diff_ratio": 1.0 if total else 0.0,
                "pixel_threshold": threshold,
                "comparable": False,
            }
        difference = ImageChops.difference(before.convert("RGB"), after.convert("RGB"))
        red, green, blue = difference.split()
        maximum = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        histogram = maximum.histogram()
        changed_pixels = int(sum(histogram[threshold + 1 :]))
        total = int(before.size[0]) * int(before.size[1])
        ratio = (changed_pixels / total) if total else 0.0
        return {
            "changed": bool(changed_pixels >= SCREEN_CHANGE_MIN_PIXELS),
            "changed_pixels": changed_pixels,
            "diff_ratio": round(ratio, 6),
            "pixel_threshold": threshold,
            "comparable": True,
        }
    except Exception as exc:  # noqa: BLE001
        return {**base, "error": f"{type(exc).__name__}: {exc}"}


def click_physical(px: int, py: int) -> dict:
    """Move the real cursor to ``(px, py)`` and click the left mouse button once."""

    if os.name != "nt":
        raise VisualError("真实鼠标点击仅支持 Windows")
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t, ctypes.c_size_t]
    user32.mouse_event.restype = None
    if not bool(user32.SetCursorPos(int(px), int(py))):
        raise VisualError(f"SetCursorPos 无法把光标移动到 ({px}, {py})")
    time.sleep(0.08)
    cursor: dict | None = None
    try:
        point = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(point)):
            cursor = {"x": int(point.x), "y": int(point.y)}
    except Exception:
        cursor = None
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
    time.sleep(0.06)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
    time.sleep(0.02)
    return {
        "method": "SetCursorPos+mouse_event",
        "moved": True,
        "cursor_after_move": cursor,
        "left_down": True,
        "left_up": True,
    }


# ---------------------------------------------------------------------------
# VisualTools
# ---------------------------------------------------------------------------


class VisualTools:
    """Implements the ``visual_click`` tool (screenshot -> model -> real click).

    Dependencies are injectable for offline unit tests (``transport`` for the
    Chat Completions call, plus capture/click/window/focus/foreground hooks);
    in production all of them default to the real implementations above.
    """

    def __init__(
        self,
        *,
        browser: Any = None,
        transport: Any = None,
        api_key: str | None = None,
        base: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        default_model: str | None = None,
        fallback_model: str = FALLBACK_VISUAL_MODEL,
        capture_fn: Callable[[], tuple[Any, dict]] | None = None,
        click_fn: Callable[[int, int], dict] | None = None,
        windows_fn: Callable[[], list[dict]] | None = None,
        focus_fn: Callable[..., bool] | None = None,
        foreground_fn: Callable[[], int] | None = None,
        window_info_fn: Callable[[int], dict] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        clock_fn: Callable[[], float] | None = None,
        settle_seconds: float = DEFAULT_SETTLE_SECONDS,
        focus_settle_seconds: float = DEFAULT_FOCUS_SETTLE_SECONDS,
    ) -> None:
        self.browser = browser
        self._transport = transport
        self._api_key = api_key  # None -> load_api_key() at call time; "" -> explicitly no key
        self._base = base
        self._default_timeout = float(timeout)
        self._default_model = default_model
        self._fallback_model = fallback_model
        self._capture = capture_fn or capture_primary_screen
        self._click = click_fn or click_physical
        self._windows = windows_fn or W.list_windows
        self._focus = focus_fn or (lambda hwnd, timeout=2.5: W.focus_window(hwnd, timeout))
        self._foreground = foreground_fn or W.foreground_hwnd
        self._window_info = window_info_fn or (lambda hwnd: W.window_info(hwnd))
        self._sleep = sleep_fn or time.sleep
        self._clock = clock_fn or time.perf_counter
        self._settle = float(settle_seconds)
        self._focus_settle = float(focus_settle_seconds)

    # -- public --------------------------------------------------------------

    def execute(self, args: dict | None = None) -> dict:
        """Run ``visual_click``; always returns the unified result dict."""

        started = self._clock()
        data: dict[str, Any] = {
            "tool": "visual_click",
            "target": "",
            "model": None,
            "model_requested": None,
            "fallback_used": False,
            "models_tried": [],
            "attempts": [],
            "point_norm": None,
            "point_px": None,
            "screen": None,
            "image_size": None,
            "changed": False,
            "before_after_diff": 0.0,
            "changed_pixels": 0,
            "screen_changed": False,
            "dom_changed": False,
            "raw_model_reply": "",
            "window": None,
        }
        if args is None:
            args = {}
        if not isinstance(args, dict):
            msg = f"参数必须是 JSON 对象（dict），收到：{type(args).__name__}"
            return _mk_result(False, False, msg, data, msg)
        try:
            target = self._validate_target(args.get("target"))
            timeout = self._validate_timeout(args.get("timeout"))
            primary, models = self._resolve_models(args.get("model"))
            data["target"] = target
            data["model_requested"] = primary
            data["model"] = primary
            data["models_tried"] = list(models)
        except VisualArgError as exc:
            msg = f"参数错误：{exc}"
            data["elapsed_ms"] = int((self._clock() - started) * 1000)
            return _mk_result(False, False, msg, data, str(exc))
        try:
            return self._run(target, primary, models, timeout, data, started)
        except VisualArgError as exc:
            msg = f"参数错误：{exc}"
            data["elapsed_ms"] = int((self._clock() - started) * 1000)
            return _mk_result(False, False, msg, data, str(exc))
        except Exception as exc:  # noqa: BLE001 - never raise to the planner
            msg = f"visual_click 执行失败：{type(exc).__name__}: {exc}"
            data["elapsed_ms"] = int((self._clock() - started) * 1000)
            return _mk_result(False, False, msg, data, f"{type(exc).__name__}: {exc}")

    # -- argument validation --------------------------------------------------

    @staticmethod
    def _validate_target(raw: Any) -> str:
        if raw is None:
            raise VisualArgError("缺少必填参数 target（目标控件的清晰视觉描述，如：蓝底白字的「启动」按钮）")
        if not isinstance(raw, str):
            raise VisualArgError("target 必须是字符串（目标控件的视觉描述）")
        target = raw.strip()
        if not target:
            raise VisualArgError("target 不能为空（请描述要点击的控件外观/文字）")
        if len(target) > MAX_TARGET_CHARS:
            raise VisualArgError(f"target 过长（最多 {MAX_TARGET_CHARS} 个字符）")
        return target

    def _validate_timeout(self, raw: Any) -> float:
        if raw is None:
            return self._default_timeout
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise VisualArgError(f"timeout 必须是数字（秒），收到：{raw!r}")
        value = float(raw)
        if not math.isfinite(value):
            raise VisualArgError("timeout 必须是有限数字")
        if value < MIN_TIMEOUT or value > MAX_TIMEOUT:
            raise VisualArgError(f"timeout 超出范围 [{int(MIN_TIMEOUT)}, {int(MAX_TIMEOUT)}] 秒：{value}")
        return value

    def _resolve_models(self, arg_model: Any) -> tuple[str, list[str]]:
        env_model = (os.environ.get(ENV_VISUAL_MODEL) or "").strip()
        if arg_model is not None:
            if not isinstance(arg_model, str) or not arg_model.strip():
                raise VisualArgError("model 必须是非空字符串（如 gui-plus-2026-02-26）")
            primary = arg_model.strip()
        elif env_model:
            primary = env_model
        else:
            primary = (self._default_model or DEFAULT_VISUAL_MODEL).strip()
        if len(primary) > 100:
            raise VisualArgError("model 名称过长")
        models = [primary]
        fallback = (self._fallback_model or "").strip()
        if fallback and fallback != primary:
            models.append(fallback)
        return primary, models

    def _resolve_key(self) -> str:
        if self._api_key is not None:
            return str(self._api_key).strip()
        try:
            return str(load_api_key() or "").strip()
        except Exception:
            return ""

    # -- small helpers ---------------------------------------------------------

    def _safe_foreground(self) -> int:
        try:
            return int(self._foreground() or 0)
        except Exception:
            return 0

    @staticmethod
    def _page_excerpt(info: Any) -> dict:
        info = info if isinstance(info, dict) else {}
        return {
            "title": str(info.get("title") or ""),
            "url": str(info.get("url") or ""),
            "text": str(info.get("text") or "")[:400],
        }

    @staticmethod
    def _title_allowed(title: str) -> bool:
        text = str(title or "")
        return any(keyword in text for keyword in _VISUAL_TITLE_KEYWORDS)

    def _fail(self, data: dict, message: str, started: float, error: str | None = None) -> dict:
        data["elapsed_ms"] = int((self._clock() - started) * 1000)
        return _mk_result(False, False, message, data, error or message)

    def _chat(self, model: str, key: str, prompt: str, data_url: str, timeout: float) -> dict:
        client = LLMClient(
            api_key=key,
            model=model,
            base=self._base,
            timeout=timeout,
            transport=self._transport,
        )
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": prompt},
                ],
            }
        ]
        return client.chat(messages, max_tokens=300, temperature=0.0, timeout=timeout)

    # -- main flow -------------------------------------------------------------

    def _run(
        self,
        target: str,
        primary: str,
        models: list[str],
        timeout: float,
        data: dict,
        started: float,
    ) -> dict:
        browser = self.browser
        live = False
        try:
            live = bool(browser is not None and browser.is_live())
        except Exception:
            live = False
        if not live:
            msg = (
                "visual_click 仅用于本任务自己打开的浏览器页面（例如 Canvas 自绘按钮）：当前没有活动的浏览器会话；"
                "请先调用 browser_open 打开评测页。已拒绝执行，不会截屏、调用模型或点击桌面/其它应用"
            )
            return self._fail(data, msg, started)

        # -- read current page (before) and locate our Edge window
        try:
            page_before_full = browser.observe(max_text=1200)
        except Exception as exc:  # noqa: BLE001
            page_before_full = None
            return self._fail(data, f"读取当前浏览器页面失败：{type(exc).__name__}: {exc}", started)
        if not isinstance(page_before_full, dict) or page_before_full.get("error"):
            detail = page_before_full.get("error") if isinstance(page_before_full, dict) else "无页面信息"
            return self._fail(data, f"当前浏览器页面不可读，无法确认目标页面：{detail}；已取消", started)
        page_before = self._page_excerpt(page_before_full)
        data["page_before"] = page_before
        owned_pids: set[int] = set()
        try:
            owned_pids = {int(pid) for pid in (browser.active_edge_pids() or [])}
        except Exception:
            owned_pids = set()
        try:
            windows = list(self._windows() or [])
        except Exception as exc:  # noqa: BLE001
            return self._fail(data, f"枚举窗口失败：{type(exc).__name__}: {exc}", started)
        candidates = [w for w in windows if int(w.get("pid") or 0) in owned_pids]
        if not candidates:
            # Only when Edge PID tracking is unavailable: accept an unmistakably
            # evaluation-page title while our browser session is live.
            candidates = [w for w in windows if self._title_allowed(str(w.get("title") or ""))]
            if not candidates:
                msg = (
                    "找不到本次浏览器会话对应的 Edge 窗口（可能已被关闭，或窗口不属于本任务）；"
                    "为避免误点其它窗口，已取消 visual_click"
                )
                return self._fail(data, msg, started)
        fg = self._safe_foreground()
        pick = next((w for w in candidates if int(w.get("hwnd") or 0) == fg), None)
        if pick is None:
            page_title = str(page_before_full.get("title") or "").strip()
            if page_title:
                pick = next((w for w in candidates if page_title in str(w.get("title") or "")), None)
        if pick is None:
            pick = candidates[0]
        hwnd = int(pick.get("hwnd") or 0)
        if hwnd <= 0:
            return self._fail(data, "无法确定本任务 Edge 窗口的句柄；已取消 visual_click", started)
        window_title = str(pick.get("title") or "")
        data["window"] = {"hwnd": hwnd, "title": window_title}
        # -- ensure our Edge window is foreground (never click over DSH/others)
        if fg != hwnd:
            focused = False
            try:
                focused = bool(self._focus(hwnd, 2.5))
            except Exception:
                focused = False
            self._sleep(self._focus_settle)
            if not focused or self._safe_foreground() != hwnd:
                current = self._safe_foreground()
                msg = (
                    f"未能把本任务的 Edge 窗口「{window_title}」(hwnd={hwnd}) 切到前台"
                    f"（当前前台 hwnd={current}）；为避免误点其它窗口，已取消 visual_click"
                )
                return self._fail(data, msg, started)
        else:
            self._sleep(self._focus_settle)
        if self._safe_foreground() != hwnd:
            msg = (
                f"等待后前台窗口不是本任务的 Edge 窗口（当前 hwnd={self._safe_foreground()}，期望 {hwnd}）；"
                "为避免误点其它窗口，已取消 visual_click"
            )
            return self._fail(data, msg, started)

        key = self._resolve_key()
        if not key:
            msg = (
                "未配置视觉模型 API Key（DASHSCOPE_API_KEY / Windows 凭据管理器中的 Luozi Key）；"
                "无法调用视觉模型，未截屏/未点击。请先配置 Key 或改用 DOM/UIA 工具"
            )
            return self._fail(data, msg, started)

        # -- capture the primary screen (physical pixels)
        try:
            before_img, screen = self._capture()
        except Exception as exc:  # noqa: BLE001
            return self._fail(data, f"截取主屏失败：{type(exc).__name__}: {exc}", started)
        if before_img is None:
            return self._fail(data, "截取主屏失败：未得到截图图像", started)
        try:
            width = int(screen.get("width") or before_img.width)
            height = int(screen.get("height") or before_img.height)
            left = int(screen.get("left") or 0)
            top = int(screen.get("top") or 0)
        except Exception as exc:  # noqa: BLE001
            return self._fail(data, f"截图尺寸信息无效：{exc}", started)
        if width <= 0 or height <= 0:
            return self._fail(data, f"截图尺寸无效：{width}x{height}", started)
        data["screen"] = {
            "width": width,
            "height": height,
            "left": left,
            "top": top,
            "backend": str(screen.get("backend") or ""),
        }
        data["image_size"] = {"width": int(before_img.width), "height": int(before_img.height)}
        try:
            data_url = "data:image/png;base64," + encode_png_base64(before_img)
        except Exception as exc:  # noqa: BLE001
            return self._fail(data, f"编码截图 PNG 失败：{type(exc).__name__}: {exc}", started)

        prompt = build_visual_prompt(target, width, height)

        # -- ask the vision model (primary, then fallback)
        attempts: list[dict] = []
        chosen: dict | None = None
        for model in models:
            attempt: dict[str, Any] = {
                "model": model,
                "ok": False,
                "latency_ms": None,
                "error": None,
                "raw_reply": "",
                "point_norm": None,
            }
            try:
                meta = self._chat(model, key, prompt, data_url, timeout)
                content = str(meta.get("content") or "")
                attempt["latency_ms"] = int(meta.get("latency_ms") or 0)
                attempt["raw_reply"] = content[:600]
                if content:
                    data["raw_model_reply"] = content[:800]
                try:
                    point = parse_visual_point(content)
                except VisualParseError as exc:
                    attempt["error"] = f"回复解析失败：{exc}"
                    attempts.append(attempt)
                    continue
                attempt["ok"] = True
                attempt["point_norm"] = point
                attempts.append(attempt)
                chosen = {
                    "model": model,
                    "content": content,
                    "point": point,
                    "latency_ms": attempt["latency_ms"],
                    "usage": meta.get("usage"),
                }
                break
            except LLMError as exc:
                attempt["error"] = f"模型调用失败：{exc}"
                attempts.append(attempt)
                continue
            except Exception as exc:  # noqa: BLE001
                attempt["error"] = f"模型调用异常：{type(exc).__name__}: {exc}"
                attempts.append(attempt)
                continue
        data["attempts"] = attempts
        if chosen is None:
            details = "；".join(f"{a['model']}: {a['error']}" for a in attempts)[:500]
            msg = f"视觉模型未能定位目标「{target}」（已尝试 {len(attempts)} 个模型）：{details or '未知错误'}；未点击"
            return self._fail(data, msg, started)

        data["model"] = chosen["model"]
        data["fallback_used"] = bool(chosen["model"] != primary)
        data["raw_model_reply"] = str(chosen["content"])[:800]
        point = chosen["point"]
        data["point_norm"] = {"x": point["x"], "y": point["y"]}

        # -- map to physical pixel
        try:
            pixel = map_normalized_to_pixel(point["x"], point["y"], width, height, left=left, top=top)
        except Exception as exc:  # noqa: BLE001
            return self._fail(data, f"归一化坐标映射失败：{exc}", started)
        px = int(pixel["x"])
        py = int(pixel["y"])
        data["point_px"] = {"x": px, "y": py}

        # -- final safety checks immediately before clicking
        try:
            info = self._window_info(hwnd) or {}
        except Exception:
            info = {}
        bounds = info.get("bounds") if isinstance(info, dict) else None
        if isinstance(bounds, dict):
            try:
                bw = int(bounds.get("width") or 0)
                bh = int(bounds.get("height") or 0)
                bx = int(bounds.get("x") or 0)
                by = int(bounds.get("y") or 0)
            except Exception:
                bw = bh = 0
                bx = by = 0
            if bw > 0 and bh > 0:
                data["window_bounds"] = {"x": bx, "y": by, "width": bw, "height": bh}
                if not (bx <= px < bx + bw and by <= py < by + bh):
                    msg = (
                        f"视觉模型给出的点 ({px},{py}) 落在目标 Edge 窗口范围"
                        f"（x={bx}..{bx + bw - 1}, y={by}..{by + bh - 1}）之外；"
                        "为避免误点其它应用/区域，已取消点击"
                    )
                    return self._fail(data, msg, started)
        if self._safe_foreground() != hwnd:
            try:
                self._focus(hwnd, 1.5)
            except Exception:
                pass
            self._sleep(0.12)
            if self._safe_foreground() != hwnd:
                msg = (
                    f"定位完成后前台窗口已不是本任务的 Edge 窗口（当前 hwnd={self._safe_foreground()}，期望 {hwnd}）；"
                    "为避免误点其它窗口，已取消点击"
                )
                return self._fail(data, msg, started)

        # -- click once for real
        try:
            click_info = self._click(px, py)
            if not isinstance(click_info, dict):
                click_info = {"method": "custom", "result": click_info}
        except Exception as exc:  # noqa: BLE001
            return self._fail(data, f"点击派发失败（{px},{py}）：{type(exc).__name__}: {exc}", started)
        data["click"] = click_info
        self._sleep(self._settle)

        # -- evidence: after-screenshot diff + browser page before/after
        diff: dict[str, Any] = {
            "changed": False,
            "changed_pixels": 0,
            "diff_ratio": 0.0,
            "pixel_threshold": PIXEL_DELTA_THRESHOLD,
            "comparable": False,
        }
        try:
            after_img, _screen_after = self._capture()
            if after_img is not None:
                diff = screen_diff(before_img, after_img)
        except Exception as exc:  # noqa: BLE001
            diff = {**diff, "error": f"{type(exc).__name__}: {exc}"}
        page_after_full: Any = None
        try:
            page_after_full = browser.observe(max_text=1200)
        except Exception:
            page_after_full = None
        page_after = (
            self._page_excerpt(page_after_full)
            if isinstance(page_after_full, dict) and not page_after_full.get("error")
            else None
        )
        before_text = str((page_before_full or {}).get("text") or "")
        after_text = str((page_after_full or {}).get("text") or "") if isinstance(page_after_full, dict) else ""
        before_url = str((page_before_full or {}).get("url") or "")
        after_url = str((page_after_full or {}).get("url") or "") if isinstance(page_after_full, dict) else ""
        dom_changed = bool(page_after is not None and (after_text != before_text or after_url != before_url))
        screen_changed = bool(diff.get("changed"))
        changed = bool(dom_changed or screen_changed)
        data.update(
            {
                "page_after": page_after,
                "before_after_diff": float(diff.get("diff_ratio") or 0.0),
                "changed_pixels": int(diff.get("changed_pixels") or 0),
                "pixel_threshold": int(diff.get("pixel_threshold") or PIXEL_DELTA_THRESHOLD),
                "screen_changed": screen_changed,
                "dom_changed": dom_changed,
                "changed": changed,
            }
        )
        if isinstance(diff.get("error"), str):
            data["diff_error"] = diff["error"]
        basis: list[str] = []
        if dom_changed:
            basis.append("浏览器页面文本/URL 发生变化")
        if screen_changed:
            basis.append(
                f"前后截图有 {data['changed_pixels']} 个像素变化（比例 {data['before_after_diff']:.4%}）"
            )
        data["changed_basis"] = basis or ["none"]
        data["elapsed_ms"] = int((self._clock() - started) * 1000)

        fallback_note = f"（{primary} 失败后回退）" if data["fallback_used"] else ""
        point_text = f"({point['x']:.0f}, {point['y']:.0f})"
        if changed:
            data["verified_basis"] = "点击已派发 + " + "；".join(basis)
            summary = (
                f"已用视觉模型 {chosen['model']}{fallback_note} 定位「{target}」：归一化坐标 {point_text} → "
                f"物理像素 ({px},{py})（屏幕 {width}×{height}）；已派发真实鼠标左键单击，并观察到变化："
                f"{'；'.join(basis)}。这不代表业务目标已达成，请再用 browser_read / observe 确认页面状态"
            )
            return _mk_result(True, True, summary, data)
        data["verified_basis"] = "点击已派发，但未检测到页面或屏幕变化"
        summary = (
            f"已用视觉模型 {chosen['model']}{fallback_note} 定位「{target}」：归一化坐标 {point_text} → "
            f"物理像素 ({px},{py})；已派发真实鼠标左键单击，但未检测到页面文本或屏幕画面变化"
            "（可能未点中目标）；ok=True 仅表示点击已派发，请用 browser_read / observe 核实页面状态"
        )
        return _mk_result(True, False, summary, data)


__all__ = [
    "VisualTools",
    "VisualArgError",
    "VisualParseError",
    "VisualError",
    "TOOL_NAMES",
    "DEFAULT_VISUAL_MODEL",
    "FALLBACK_VISUAL_MODEL",
    "ENV_VISUAL_MODEL",
    "SCREEN_CHANGE_MIN_PIXELS",
    "parse_visual_point",
    "map_normalized_to_pixel",
    "build_visual_prompt",
    "screen_diff",
    "capture_primary_screen",
    "click_physical",
    "ensure_dpi_aware",
    "encode_png_base64",
]
