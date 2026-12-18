"""Desktop-window vision helpers (WeChat / arbitrary foreground windows).

WeChat's main UI is custom drawn: UIA only exposes a window skeleton, so
``uia_find``/``read_window`` cannot see chats or buttons.  These helpers use
a screen screenshot + the gateway's vision models:

* :func:`locate_target_on_screen` -> normalised point -> physical pixel
  (``gui-plus-2026-02-26`` primary, ``qwen3-vl-plus`` fallback);
* :func:`read_wechat_chat` -> read the currently open WeChat chat title from
  a fresh screenshot (``qwen3-vl-plus``) to verify an opened chat.

No screenshots are written to disk.  No policy gate here: the caller decides
which window/action is wanted (wechat_open_chat / desktop_click tools).
"""

from __future__ import annotations

import base64
import io
import json
import re
import time
from typing import Any

import requests

from .llm import DEFAULT_BASE_URL, extract_json_object, load_api_key
from .visual_tools import (
    build_visual_prompt,
    capture_primary_screen,
    map_normalized_to_pixel,
    parse_visual_point,
)

LOCATE_MODELS = ("gui-plus-2026-02-26", "qwen3-vl-plus")
READ_CHAT_MODELS = ("qwen3-vl-plus", "gui-plus-2026-02-26")


def _image_data_url(img: Any) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _content_text(message: Any) -> str:
    content = message.get("content") if isinstance(message, dict) else message
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        return "\n".join(parts)
    return str(content or "")


def call_vision_model(
    model: str,
    prompt: str,
    img: Any,
    *,
    max_tokens: int = 220,
    timeout: float = 45.0,
    key: str | None = None,
) -> str:
    """Call an OpenAI-compatible vision model with a PNG image + text prompt."""

    api_key = key or load_api_key()
    if not api_key:
        raise RuntimeError("未配置 DASHSCOPE_API_KEY，无法调用视觉模型")
    base = (DEFAULT_BASE_URL or "").rstrip("/")
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": _image_data_url(img)}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "max_tokens": int(max_tokens),
        "temperature": 0,
    }
    resp = requests.post(
        base + "/chat/completions",
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        json=body,
        timeout=float(timeout),
    )
    if not resp.ok:
        raise RuntimeError(f"视觉模型 {model} HTTP {resp.status_code}: {resp.text[:160]}")
    data = resp.json()
    choices = data.get("choices") if isinstance(data, dict) else None
    if not choices:
        raise RuntimeError(f"视觉模型 {model} 无 choices: {str(data)[:160]}")
    return _content_text(choices[0].get("message") or choices[0]).strip()


def locate_target_on_screen(
    target: str,
    *,
    models: tuple[str, ...] | list[str] | None = None,
    timeout: float = 45.0,
) -> dict[str, Any]:
    """Screenshot the primary screen and locate ``target``; return pixels + metadata."""

    target = str(target or "").strip()
    if not target:
        raise ValueError("target 不能为空")
    img, screen = capture_primary_screen()
    width, height = int(img.size[0]), int(img.size[1])
    prompt = build_visual_prompt(target, width, height)
    env_model = str(__import__("os").environ.get("LUOZI_V2_VISUAL_MODEL") or "").strip()
    model_list = list(models or [])
    if not model_list:
        model_list = ([env_model] if env_model else []) + [m for m in LOCATE_MODELS if m != env_model]
    errors: list[str] = []
    for model in model_list:
        try:
            raw = call_vision_model(model, prompt, img, max_tokens=180, timeout=timeout)
            point = parse_visual_point(raw)
            px = map_normalized_to_pixel(
                point["x"], point["y"], width, height,
                left=int(screen.get("left") or 0), top=int(screen.get("top") or 0),
            )
            return {
                "ok": True,
                "target": target,
                "model": model,
                "raw_reply": raw[:300],
                "point_norm": {"x": point["x"], "y": point["y"]},
                "point_px": {"x": int(px["x"]), "y": int(px["y"])},
                "screen": {"left": int(screen.get("left") or 0), "top": int(screen.get("top") or 0), "width": width, "height": height},
                "errors": errors,
            }
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{model}: {type(exc).__name__}: {exc}")
    raise RuntimeError("视觉定位失败：" + "；".join(errors))


def read_wechat_chat(*, models: tuple[str, ...] | list[str] | None = None, timeout: float = 45.0) -> dict[str, Any]:
    """Read the currently open WeChat chat title from a fresh screenshot."""

    img, screen = capture_primary_screen()
    prompt = (
        "这是一张 Windows 桌面截图，画面中有微信窗口。请识别：微信当前打开的聊天对象名称是什么？"
        "看聊天区域顶部标题，或左侧聊天列表中绿色高亮的会话；名称里的群人数如“(4)”可以忽略。"
        '如果微信还停在搜索界面/没有打开任何聊天，请回答 null。只输出 JSON：{"chat":"名称或null"}。'
    )
    errors: list[str] = []
    for model in list(models or READ_CHAT_MODELS):
        try:
            raw = call_vision_model(model, prompt, img, max_tokens=120, timeout=timeout)
            obj: dict[str, Any] | None = None
            m = re.search(r"\{[\s\S]*\}", raw)
            for candidate in (raw, m.group(0) if m else ""):
                if not candidate:
                    continue
                try:
                    got = extract_json_object(candidate)
                    if isinstance(got, dict):
                        obj = got
                        break
                except Exception:  # noqa: BLE001
                    continue
            if obj is None:
                raise RuntimeError(f"无法解析模型回复: {raw[:120]!r}")
            chat = obj.get("chat")
            if isinstance(chat, str):
                chat = chat.strip()
            if chat in ("", "null", "None", "无", "未知"):
                chat = None
            return {"ok": True, "chat": chat, "model": model, "raw_reply": raw[:240], "screen": screen, "errors": errors}
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{model}: {type(exc).__name__}: {exc}")
    raise RuntimeError("读取当前微信聊天失败：" + "；".join(errors))


def normalize_chat_name(name: Any) -> str:
    """Normalise a spoken chat name for search/compare (strip quotes/suffix/count)."""

    text = str(name or "").strip().strip("「」『』\"'“”‘’ ")
    text = re.sub(r"[（(]\s*\d+\s*[)）]\s*$", "", text).strip()
    text = re.sub(r"^(请|帮我|麻烦)?\s*(打开|点击|点开|进入|切换到|切到|选择|看看)\s*", "", text).strip()
    text = re.sub(r"(的)?(聊天框|聊天窗口|聊天|会话|群聊)$", "", text).strip()
    return text


def chat_names_match(requested: Any, actual: Any) -> bool:
    """True if the opened chat title reasonably matches the requested name."""

    req = normalize_chat_name(requested).casefold()
    got = normalize_chat_name(actual).casefold()
    if not req or not got:
        return False
    if req == got or req in got or got in req:
        return True
    import difflib

    return difflib.SequenceMatcher(None, req, got).ratio() >= 0.7
