"""Minimal OpenAI-compatible chat client for the Luozi v2 planner.

No API key is ever logged or written to traces. The planner uses a strong
general/VLM chat model (default qwen3.8-max on the same gateway as v1); the
architecture keeps the model swappable so other models can be benchmarked.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import requests

DEFAULT_BASE_URL = "https://maas.qianwenaiapi.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen3.8-max"
ENV_MODEL = "LUOZI_V2_MODEL"
ENV_BASE_URL = "LUOZI_V2_BASE_URL"
ENV_API_KEY = "DASHSCOPE_API_KEY"


class LLMError(RuntimeError):
    pass


def load_api_key() -> str:
    """Env -> Windows user env -> Windows Credential Manager (service Luozi)."""
    key = (os.environ.get(ENV_API_KEY) or "").strip()
    if key:
        return key
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                value, _ = winreg.QueryValueEx(k, ENV_API_KEY)
            key = str(value).strip()
            if key:
                return key
        except Exception:
            pass
    try:
        import keyring

        key = str(keyring.get_password("Luozi", "DASHSCOPE_API_KEY") or "").strip()
        return key
    except Exception:
        return ""


def model_name(model: str | None = None) -> str:
    return str(model or os.environ.get(ENV_MODEL) or DEFAULT_MODEL).strip()


def base_url(base: str | None = None) -> str:
    raw = str(base or os.environ.get(ENV_BASE_URL) or DEFAULT_BASE_URL).strip().rstrip("/")
    if raw.endswith("/chat/completions"):
        raw = raw[: -len("/chat/completions")]
    return raw


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse the first JSON object from a model reply (tolerates fences)."""
    raw = str(text or "").strip()
    if not raw:
        raise LLMError("模型返回为空")
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```\s*$", "", raw)
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(raw[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    raise LLMError("模型输出不是合法 JSON 对象：" + raw[:160].replace("\n", " "))


class LLMClient:
    def __init__(
        self,
        api_key: str | None = None,
        *,
        model: str | None = None,
        base: str | None = None,
        timeout: float = 90.0,
        transport: Any = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else load_api_key()).strip()
        self.model = model_name(model)
        self.base = base_url(base)
        self.timeout = float(timeout)
        self._transport = transport
        self.last_usage: dict[str, Any] | None = None

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise LLMError("未配置 DASHSCOPE_API_KEY（或 Windows 凭据管理器中的 Luozi Key）。")
        headers = {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"}
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                if self._transport is not None:
                    resp = self._transport(self.base + "/chat/completions", headers=headers, json=payload, timeout=self.timeout)
                else:
                    resp = requests.post(self.base + "/chat/completions", headers=headers, json=payload, timeout=self.timeout)
                status = int(getattr(resp, "status_code", 500))
                if status == 429 or status >= 500:
                    raise LLMError(f"模型接口 HTTP {status}（限流或服务异常）")
                if status >= 400:
                    try:
                        detail = resp.json()
                        msg = str(detail.get("error", detail))[:200]
                    except Exception:
                        msg = str(getattr(resp, "text", ""))[:200]
                    raise LLMError(f"模型接口 HTTP {status}: {msg}")
                data = resp.json()
                if not isinstance(data, dict):
                    raise LLMError("模型接口返回非 JSON 对象")
                return data
            except LLMError:
                raise
            except Exception as exc:  # network error etc.
                last_err = exc
                if attempt == 0:
                    time.sleep(0.8)
                    continue
        raise LLMError(f"模型请求失败：{type(last_err).__name__}: {last_err}")

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 1400,
        temperature: float = 0.0,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": int(max_tokens),
            "stream": False,
        }
        started = time.monotonic()
        if timeout is not None:
            old, self.timeout = self.timeout, float(timeout)
        try:
            data = self._post(payload)
        finally:
            if timeout is not None:
                self.timeout = old
        elapsed_ms = int((time.monotonic() - started) * 1000)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("模型接口没有 choices")
        msg = choices[0].get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            content = "".join(str(p.get("text", "")) for p in content if isinstance(p, dict))
        content = str(content or "").strip()
        self.last_usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
        return {"content": content, "usage": self.last_usage, "latency_ms": elapsed_ms, "model": self.model, "finish_reason": choices[0].get("finish_reason")}

    def chat_json(
        self,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 1400,
        timeout: float | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Return (parsed_object, meta). Retries once on invalid JSON."""
        first = self.chat(messages, max_tokens=max_tokens, timeout=timeout)
        try:
            return extract_json_object(first["content"]), first
        except LLMError:
            repair = messages + [
                {"role": "assistant", "content": first["content"]},
                {"role": "user", "content": "上次输出不是合法 JSON。请只输出一个 JSON 对象，不要 markdown/代码块/解释。"},
            ]
            second = self.chat(repair, max_tokens=max_tokens, timeout=timeout)
            return extract_json_object(second["content"]), second
