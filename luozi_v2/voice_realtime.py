"""Qwen Realtime client for the Luozi v2 voice front desk (ears only).

The realtime model used here is a *transcription front desk*, not an agent:

* it receives 16 kHz mono PCM16 microphone audio (or a WAV replayed as a stream);
* server-side VAD + ASR produce the user transcript, delivered as
  ``conversation.item.input_audio_transcription.completed``;
* it is NOT given any tools (``tools: []``), no screen frames and no way to
  execute anything.  Even if the model were to emit a function call, this
  module only *records* the attempt and never executes it;
* the only downstream consumer of the transcript is
  :class:`luozi_v2.orchestrator.Orchestrator`, which owns the planner and all
  deterministic Windows tools.

The API key is only ever sent in the WebSocket ``Authorization`` header; it is
never logged, traced or embedded in a URL.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import ssl
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

REALTIME_MODEL = "qwen3.8-omni-flash-realtime"
DEFAULT_BASE = "https://cn-beijing.maas.qianwenaiapi.com/api-ws/v1"
TRANSCRIPTION_MODEL = "qwen3-asr-flash-realtime"
MIC_RATE = 16_000

#: System instructions for the ears-only front desk.  This text is the only
#: place that tells the realtime model what it is allowed to do; the real
#: enforcement is structural (no tools, no screen, transcript-only consumer).
VOICE_INSTRUCTIONS = """你是「落子 Luozi」的语音前厅，只负责听写用户指令并简短确认。

必须严格遵守：
1. 你的唯一职责是听清用户说的话，把它忠实转写成文本；可以回复一句极短的确认（如“好的，我来处理。”），不超过 15 个汉字。
2. 绝对不要调用任何工具或函数；不要操作电脑、鼠标、键盘、屏幕、文件或应用；你没有任何工具。
3. 绝对不要回答任务本身：不要计算、不要给出事实答案、不要讲操作步骤，也不要声称已经打开应用或完成任务。
4. 用户指令会由后台的 Luozi v2 Orchestrator（强规划模型 + 确定性工具）负责执行；你只负责听写，不要抢答。
5. 不要编造用户没有说过的话；听不清时可以简短说“没听清，请再说一遍”，不要猜测执行。
6. 用户只说完一句指令后，保持沉默即可；不要追问、不要闲聊、不要复述整句指令。
"""


# ---------------------------------------------------------------------------
# Session configuration
# ---------------------------------------------------------------------------


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(float(os.environ.get(name, "") or default))
    except (TypeError, ValueError):
        return default


#: Default VAD for the front desk.  The old v1 agent used ``semantic_vad``/300
#: because its realtime model was the actor.  A front desk must hear a whole
#: multi-clause command as ONE instruction, so we default to ``server_vad``
#: with an 800 ms hangover: real TTS/voice commands commonly pause 0.4-0.6 s at
#: commas (measured: 0.50 s inside a Huihui TTS WAV), while 800 ms still closes
#: a finished sentence promptly.  ``semantic_vad``/300 split the same WAV into
#: three separate commands in a live probe.  Override with
#: ``LUOZI_VOICE_VAD_TYPE`` / ``LUOZI_VOICE_VAD_SILENCE_MS``.
DEFAULT_VAD_TYPE = "server_vad"
DEFAULT_VAD_SILENCE_MS = 800


def _resolve_vad(vad_type: Any, vad_silence_ms: Any, vad_threshold: Any) -> tuple[str, int, float]:
    raw_type = str(vad_type if vad_type is not None else os.environ.get("LUOZI_VOICE_VAD_TYPE") or DEFAULT_VAD_TYPE).strip().lower()
    if raw_type not in {"server_vad", "semantic_vad", "semantic_vad_ec"}:
        raw_type = DEFAULT_VAD_TYPE
    silence = vad_silence_ms if vad_silence_ms is not None else _env_int("LUOZI_VOICE_VAD_SILENCE_MS", DEFAULT_VAD_SILENCE_MS)
    silence = max(150, min(3000, int(silence)))
    threshold = vad_threshold if vad_threshold is not None else _env_float("LUOZI_VOICE_VAD_THRESHOLD", 0.2)
    threshold = max(0.0, min(1.0, float(threshold)))
    return raw_type, silence, threshold


def build_session_payload(
    *,
    instructions: str | None = None,
    transcription_model: str = TRANSCRIPTION_MODEL,
    vad_type: str | None = None,
    vad_silence_ms: int | None = None,
    vad_threshold: float | None = None,
) -> dict[str, Any]:
    """Build the ``session.update`` event for the ears-only front desk.

    Deliberately has **no** ``tools`` entries and **no** ``tool_choice``.
    ``modalities`` is text-only (no spoken reply is generated or played).
    """

    resolved_type, silence, threshold = _resolve_vad(vad_type, vad_silence_ms, vad_threshold)
    session: dict[str, Any] = {
        "modalities": ["text"],
        "instructions": instructions if instructions is not None else VOICE_INSTRUCTIONS,
        "voice": "Tina",
        "input_audio_format": "pcm16",
        "output_audio_format": "pcm16",
        "turn_detection": {
            "type": resolved_type,
            "threshold": threshold,
            "prefix_padding_ms": 300,
            "silence_duration_ms": silence,
            "create_response": True,
            "interrupt_response": True,
        },
        "input_audio_transcription": {"model": transcription_model},
        # The realtime model is the ears, not the hands: never advertise tools.
        "tools": [],
        "tool_choice": "none",
    }
    return {"type": "session.update", "session": session}


# ---------------------------------------------------------------------------
# Event interpretation (pure, unit-testable)
# ---------------------------------------------------------------------------


@dataclass
class VoiceEvent:
    """Normalised view of one realtime server event."""

    kind: str
    text: str = ""
    item_id: str = ""
    partial: str = ""
    stash: str = ""
    name: str = ""
    message: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


def _merge_partial(old: str, new: str) -> str:
    """Merge partial transcription snapshots / increments (same as v1)."""
    if not new:
        return old
    if not old:
        return new
    if new.startswith(old):
        return new
    if old.startswith(new):
        return old
    if old.endswith(new):
        return old
    return old + new


class TranscriptTracker:
    """Turns raw realtime events into a clean stream of front-desk events.

    Only ``conversation.item.input_audio_transcription.completed`` is treated
    as an instruction.  Assistant text is kept separately as an optional
    acknowledgement, and function-call events are only recorded as security
    incidents (they are never executed here or anywhere downstream).
    """

    def __init__(self) -> None:
        self._user_partials: dict[str, str] = {}
        self._assistant_deltas: dict[str, str] = {}
        self.finals: list[dict[str, Any]] = []
        self.tool_call_attempts: list[dict[str, Any]] = []
        self.errors: list[str] = []
        self.partial: str = ""
        self.assistant_text: str = ""
        self.last_error: str = ""

    def reset_partial(self) -> None:
        self.partial = ""

    def feed(self, ev: Any) -> VoiceEvent:
        if not isinstance(ev, dict):
            return VoiceEvent(kind="other", raw={})
        kind = str(ev.get("type") or "")
        item_id = str(ev.get("item_id") or "")

        if kind in {"conversation.item.input_audio_transcription.delta", "conversation.item.input_audio_transcription.delta_text"}:
            text = str(ev.get("text") or ev.get("delta") or "")
            stash = str(ev.get("stash") or "")
            snapshot = (text + stash).strip()
            key = item_id or "current"
            merged = _merge_partial(self._user_partials.get(key, ""), snapshot)
            self._user_partials[key] = merged
            self.partial = merged
            return VoiceEvent(kind="transcript_partial", text=merged, partial=merged, item_id=item_id, raw=ev)

        if kind == "conversation.item.input_audio_transcription.completed":
            transcript = str(ev.get("transcript") or "").strip()
            key = item_id or "current"
            self._user_partials.pop(key, None)
            self.partial = ""
            if transcript:
                self.finals.append({"item_id": item_id, "text": transcript, "ts": time.time()})
            return VoiceEvent(kind="transcript_final", text=transcript, item_id=item_id, raw=ev)

        if kind == "conversation.item.input_audio_transcription.failed":
            err = ev.get("error") or ev.get("message") or "语音转写失败"
            if isinstance(err, dict):
                err = err.get("message") or err.get("code") or json.dumps(err, ensure_ascii=False)
            msg = str(err)[:400]
            self.errors.append(msg)
            self.last_error = msg
            return VoiceEvent(kind="transcript_failed", message=msg, item_id=item_id, raw=ev)

        if kind in {"response.text.delta", "response.output_text.delta"}:
            rid = str(ev.get("response_id") or ev.get("item_id") or item_id or "current")
            delta = str(ev.get("delta") or ev.get("text") or "")
            merged = self._assistant_deltas.get(rid, "") + delta
            self._assistant_deltas[rid] = merged
            self.assistant_text = merged
            return VoiceEvent(kind="assistant_delta", text=delta, item_id=item_id, raw=ev)

        if kind in {"response.text.done", "response.output_text.done"}:
            rid = str(ev.get("response_id") or ev.get("item_id") or item_id or "current")
            text = str(ev.get("text") or self._assistant_deltas.get(rid) or "").strip()
            self._assistant_deltas[rid] = text
            self.assistant_text = text
            return VoiceEvent(kind="assistant_done", text=text, item_id=item_id, raw=ev)

        if kind == "response.function_call_arguments.done":
            name = str(ev.get("name") or "")
            call_id = str(ev.get("call_id") or "")
            self.tool_call_attempts.append({"name": name, "call_id": call_id, "arguments": str(ev.get("arguments") or "")[:500], "ts": time.time()})
            return VoiceEvent(kind="tool_call_attempt", name=name, item_id=item_id, raw=ev)

        if kind in {"response.output_item.done", "response.output_item.added"}:
            item = ev.get("item")
            if isinstance(item, dict) and str(item.get("type") or "") == "function_call":
                name = str(item.get("name") or "")
                self.tool_call_attempts.append({"name": name, "call_id": str(item.get("call_id") or ""), "arguments": str(item.get("arguments") or "")[:500], "ts": time.time()})
                return VoiceEvent(kind="tool_call_attempt", name=name, item_id=item_id, raw=ev)
            return VoiceEvent(kind="other", item_id=item_id, raw=ev)

        if kind == "error":
            err = ev.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("code") or err)
            else:
                msg = str(err or "未知错误")
            msg = msg[:500]
            self.errors.append(msg)
            self.last_error = msg
            return VoiceEvent(kind="error", message=msg, raw=ev)

        if kind == "input_audio_buffer.speech_started":
            return VoiceEvent(kind="speech_started", item_id=item_id, raw=ev)
        if kind == "input_audio_buffer.speech_stopped":
            return VoiceEvent(kind="speech_stopped", item_id=item_id, raw=ev)
        if kind in {"session.created", "session.updated"}:
            return VoiceEvent(kind="session", text=kind, raw=ev)
        if kind == "response.done":
            return VoiceEvent(kind="response_done", raw=ev)
        return VoiceEvent(kind="other", raw=ev)


# ---------------------------------------------------------------------------
# WebSocket client
# ---------------------------------------------------------------------------


class VoiceRealtimeClient:
    """Minimal async WebSocket client for the Qwen realtime transcription desk.

    It intentionally exposes **no** tool/screen/action methods: only
    ``connect``, ``send_audio``, ``commit_audio``, ``recv`` and ``close``.
    """

    def __init__(
        self,
        api_key: str,
        model: str = REALTIME_MODEL,
        base_url: str = DEFAULT_BASE,
        *,
        instructions: str | None = None,
        transcription_model: str = TRANSCRIPTION_MODEL,
        vad_type: str | None = None,
        vad_silence_ms: int | None = None,
        vad_threshold: float | None = None,
        open_timeout: float = 12.0,
        max_size: int = 8 << 20,
    ) -> None:
        if not api_key:
            raise ValueError("DASHSCOPE_API_KEY is missing")
        self._api_key = str(api_key)
        self.model = str(model or REALTIME_MODEL)
        self.base_url = str(base_url or DEFAULT_BASE).rstrip("/")
        self.instructions = instructions if instructions is not None else VOICE_INSTRUCTIONS
        self.transcription_model = transcription_model
        self.vad_type = vad_type
        self.vad_silence_ms = vad_silence_ms
        self.vad_threshold = vad_threshold
        self.open_timeout = float(open_timeout)
        self.max_size = int(max_size)
        self._ws: Any = None
        self._lock = asyncio.Lock()
        self._seq = 0
        self.connected_at: float | None = None
        self.session_payload = build_session_payload(
            instructions=self.instructions,
            transcription_model=self.transcription_model,
            vad_type=self.vad_type,
            vad_silence_ms=self.vad_silence_ms,
            vad_threshold=self.vad_threshold,
        )

    # -- connection ---------------------------------------------------------
    def url(self) -> str:
        base = self.base_url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        return f"{base}/realtime?model={quote(self.model)}"

    def __repr__(self) -> str:  # never include the API key
        return f"VoiceRealtimeClient(model={self.model!r}, base_url={self.base_url!r})"

    async def connect(self) -> None:
        from websockets.asyncio.client import connect

        self._ws = await connect(
            self.url(),
            additional_headers={"Authorization": f"Bearer {self._api_key}"},
            max_size=self.max_size,
            ssl=ssl.create_default_context(),
            ping_interval=20,
            ping_timeout=20,
            close_timeout=3,
            open_timeout=self.open_timeout,
        )
        self.connected_at = time.time()
        await self._send(self.session_payload)

    def is_open(self) -> bool:
        if self._ws is None:
            return False
        try:
            from websockets.protocol import State

            return self._ws.state is State.OPEN
        except Exception:
            return True

    async def _send(self, payload: dict[str, Any]) -> None:
        if self._ws is None:
            raise RuntimeError("Realtime socket is not connected")
        message = dict(payload)
        self._seq += 1
        message.setdefault("event_id", f"event_luozi_voice_{int(time.time() * 1000)}_{self._seq}")
        data = json.dumps(message, ensure_ascii=False)
        async with self._lock:
            await self._ws.send(data)

    # -- audio --------------------------------------------------------------
    async def send_audio(self, pcm: bytes) -> None:
        """Append a chunk of 16 kHz mono PCM16 audio to the input buffer."""
        if not pcm:
            return
        await self._send({"type": "input_audio_buffer.append", "audio": base64.b64encode(pcm).decode("ascii")})

    async def commit_audio(self) -> None:
        """Ask the server to commit the current input buffer (manual fallback)."""
        await self._send({"type": "input_audio_buffer.commit"})

    # -- receive / close ----------------------------------------------------
    async def recv(self) -> dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("Realtime socket is not connected")
        raw = await self._ws.recv()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {"type": "raw", "data": data}

    async def close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass


__all__ = [
    "DEFAULT_BASE",
    "DEFAULT_VAD_SILENCE_MS",
    "DEFAULT_VAD_TYPE",
    "MIC_RATE",
    "REALTIME_MODEL",
    "TRANSCRIPTION_MODEL",
    "VOICE_INSTRUCTIONS",
    "TranscriptTracker",
    "VoiceEvent",
    "VoiceRealtimeClient",
    "build_session_payload",
]
