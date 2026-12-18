"""Offline tests for the Luozi v2 realtime voice front desk.

Everything here is deterministic and offline: a scripted fake realtime client
replaces the Qwen WebSocket, and a fake Orchestrator replaces the planner /
ToolBox.  The real live run (SAPI WAV -> Qwen Realtime -> real Orchestrator)
is documented in the task report; it is not part of this offline suite.

Covers:
* front-desk session instructions / tools=[] / no tool execution surface;
* realtime event -> partial/final transcript bookkeeping;
* final transcript -> Orchestrator -> answer output;
* single task at a time, audio paused while executing, speech ignored;
* block orchestrator runs off the event loop (receiver still works);
* Graceful stop closes capture + WS promptly even if the task is blocked;
* --audio-file WAV stream full chain (fake realtime + fake Orchestrator);
* --transcribe-only, --text debug injection, exit codes / JSON summary;
* 16 kHz WAV loader (identity, resample, stereo down-mix, validation).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

import luozi_v2.llm as llm_mod
import luozi_v2.orchestrator as orchestrator_mod
import luozi_v2.planner as planner_mod
from luozi_v2 import voice
from luozi_v2.voice import (
    Console,
    VoiceFrontDesk,
    WavFileSource,
    build_parser,
    format_step,
    load_wav_as_16k,
    main,
    normalize_orchestrator_result,
    result_lines,
)
from luozi_v2.voice_realtime import (
    REALTIME_MODEL,
    TRANSCRIPTION_MODEL,
    VOICE_INSTRUCTIONS,
    TranscriptTracker,
    VoiceRealtimeClient,
    build_session_payload,
)

# ---------------------------------------------------------------------------
# helpers / fakes
# ---------------------------------------------------------------------------


def write_wav(path: str | Path, *, seconds: float = 0.3, rate: int = 16_000, channels: int = 1, sampwidth: int = 2, value: int | None = None) -> str:
    """Write a tiny PCM WAV.  ``value=None`` writes a quiet synthetic tone."""
    n = int(seconds * rate)
    if sampwidth != 2:
        # only needed for the invalid-format test
        frames = bytes([128]) * (n * channels)
    else:
        t = np.arange(n, dtype=np.float32) / float(rate)
        if value is None:
            x = (np.sin(2 * np.pi * 220 * t) * 6000).astype("<i2")
        else:
            x = np.full(n, int(value), dtype="<i2")
        if channels == 2:
            x = np.repeat(x, 2)
        frames = x.tobytes()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(rate)
        wf.writeframes(frames)
    return str(path)


async def wait_until(predicate, timeout: float = 4.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


class FakeClient:
    """Scripted realtime client; events are pushed via ``emit`` and audio recorded."""

    def __init__(self, **kwargs) -> None:
        self.init_kwargs = dict(kwargs)
        self.events: asyncio.Queue = asyncio.Queue()
        self.sent_audio: list[tuple[float, bytes]] = []
        self.connected = 0
        self.closed = 0
        self.connect_error: BaseException | None = None

    async def connect(self) -> None:
        if self.connect_error is not None:
            raise self.connect_error
        self.connected += 1

    async def send_audio(self, pcm: bytes) -> None:
        self.sent_audio.append((time.monotonic(), bytes(pcm)))

    async def recv(self):
        item = await self.events.get()
        if isinstance(item, BaseException):
            raise item
        return item

    async def close(self) -> None:
        self.closed += 1

    def emit(self, event) -> None:
        self.events.put_nowait(event)


class ScriptedRealtimeClient(FakeClient):
    """Fake realtime that emits scripted events once N audio bytes were sent."""

    def __init__(self, script, **kwargs) -> None:
        super().__init__(**kwargs)
        self.script = list(script)
        self._bytes = 0
        self._fired: set[int] = set()

    async def send_audio(self, pcm: bytes) -> None:
        await super().send_audio(pcm)
        self._bytes += len(pcm)
        for i, item in enumerate(self.script):
            if i in self._fired:
                continue
            if self._bytes >= int(item.get("after_bytes", 0)):
                self._fired.add(i)
                for ev in item.get("events", []):
                    self.emit(ev)


class FakeOrchestrator:
    """Blocking fake Orchestrator; ``run`` executes in the daemon worker thread."""

    def __init__(
        self,
        result: dict | None = None,
        *,
        results: list[dict] | None = None,
        gate: threading.Event | None = None,
        on_start=None,
        delay: float = 0.0,
        exceptions: list[BaseException | None] | None = None,
        model: str = "fake-planner",
        trace_writer: bool = False,
    ) -> None:
        self.result = result or {"success": True, "answer": "OK", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None}
        self.results = list(results or [])
        self.exceptions = list(exceptions or [])
        self.gate = gate
        self.on_start = on_start
        self.delay = delay
        self.model = model
        self.calls: list[dict] = []
        self.started = threading.Event()
        self.finished = threading.Event()
        self._lock = threading.Lock()

    def run(self, task, prior_turns=None):
        with self._lock:
            self.calls.append({"task": task, "prior_turns": list(prior_turns or []), "thread": threading.current_thread().name})
        self.started.set()
        if self.on_start is not None:
            try:
                self.on_start(task)
            except Exception:
                pass
        if self.gate is not None:
            self.gate.wait(timeout=10)
        if self.delay:
            time.sleep(self.delay)
        try:
            if self.exceptions:
                exc = self.exceptions.pop(0)
                if exc is not None:
                    raise exc
            res = self.results.pop(0) if self.results else self.result
            return dict(res)
        finally:
            self.finished.set()


class ScriptedSource:
    """In-memory audio source with explicit pause/resume tracking."""

    kind = "scripted"

    def __init__(self, chunks: list[bytes] | None = None, *, interval: float = 0.01, endless: bool = True) -> None:
        self.name = "scripted"
        self.chunks_in = list(chunks or [b"\x00\x02" * 1600])
        self.interval = float(interval)
        self.endless = bool(endless)
        self.paused = False
        self.pause_calls = 0
        self.resume_calls = 0
        self.started = False
        self.stopped = False
        self.yielded = 0

    async def start(self) -> None:
        self.started = True

    def pause(self) -> None:
        self.paused = True
        self.pause_calls += 1

    def resume(self) -> None:
        self.paused = False
        self.resume_calls += 1

    async def chunks(self):
        i = 0
        while not self.stopped:
            if self.paused:
                await asyncio.sleep(0.005)
                continue
            if not self.endless and i >= len(self.chunks_in):
                return
            chunk = self.chunks_in[i % len(self.chunks_in)]
            i += 1
            self.yielded += 1
            yield chunk
            await asyncio.sleep(self.interval)

    async def stop(self) -> None:
        self.stopped = True


def completed(transcript: str, item_id: str = "item-1") -> dict:
    return {"type": "conversation.item.input_audio_transcription.completed", "item_id": item_id, "transcript": transcript}


def delta(text: str = "", stash: str = "", item_id: str = "item-1") -> dict:
    return {"type": "conversation.item.input_audio_transcription.delta", "item_id": item_id, "text": text, "stash": stash}


def make_console(lines: list[str], **kwargs) -> Console:
    return Console(write=lines.append, **kwargs)


def make_desk(client, source, orchestrator=None, lines=None, **kwargs) -> VoiceFrontDesk:
    lines = lines if lines is not None else []
    return VoiceFrontDesk(
        client=client,
        source=source,
        orchestrator=orchestrator,
        console=make_console(lines),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1. session config / safety invariants
# ---------------------------------------------------------------------------


class SessionConfigTests(unittest.TestCase):
    def test_instructions_are_front_desk_only(self):
        text = VOICE_INSTRUCTIONS
        for needed in ["语音前厅", "只负责听写", "绝对不要调用任何工具", "不要操作电脑", "绝对不要回答任务本身", "Orchestrator"]:
            self.assertIn(needed, text)
        # explicitly tells the model not to act as the task solver
        self.assertIn("不要计算", text)
        self.assertIn("不要声称已经打开应用或完成任务", text)

    def test_session_payload_has_no_tools_and_no_auto_tool_choice(self):
        with mock.patch.dict(os.environ, {"LUOZI_VOICE_VAD_TYPE": "", "LUOZI_VOICE_VAD_SILENCE_MS": "", "LUOZI_VOICE_VAD_THRESHOLD": ""}):
            payload = build_session_payload()
        self.assertEqual(payload["type"], "session.update")
        session = payload["session"]
        self.assertEqual(session["instructions"], VOICE_INSTRUCTIONS)
        # No tools are advertised to the realtime model, and tool_choice is not auto.
        self.assertEqual(session["tools"], [])
        self.assertEqual(session["tool_choice"], "none")
        self.assertNotIn("tool_call", json.dumps(session, ensure_ascii=False).lower().replace("tool_choice", ""))
        self.assertEqual(session["modalities"], ["text"])
        # default VAD: server_vad/800 keeps one multi-clause command as ONE utterance
        self.assertEqual(session["turn_detection"]["type"], "server_vad")
        self.assertEqual(session["turn_detection"]["silence_duration_ms"], 800)
        self.assertEqual(session["turn_detection"]["threshold"], 0.2)
        self.assertEqual(session["input_audio_transcription"]["model"], TRANSCRIPTION_MODEL)

    def test_vad_override_and_clamping(self):
        sem = build_session_payload(vad_type="semantic_vad", vad_silence_ms=50, vad_threshold=5)["session"]["turn_detection"]
        self.assertEqual(sem["type"], "semantic_vad")
        self.assertEqual(sem["silence_duration_ms"], 150)
        self.assertEqual(sem["threshold"], 1.0)
        bad = build_session_payload(vad_type="nonsense", vad_silence_ms=99999, vad_threshold=-3)["session"]["turn_detection"]
        self.assertEqual(bad["type"], "server_vad")
        self.assertEqual(bad["silence_duration_ms"], 3000)
        self.assertEqual(bad["threshold"], 0.0)
        with mock.patch.dict(os.environ, {"LUOZI_VOICE_VAD_TYPE": "semantic_vad", "LUOZI_VOICE_VAD_SILENCE_MS": "450", "LUOZI_VOICE_VAD_THRESHOLD": "0.35"}):
            env = build_session_payload()["session"]["turn_detection"]
        self.assertEqual(env["type"], "semantic_vad")
        self.assertEqual(env["silence_duration_ms"], 450)
        self.assertEqual(env["threshold"], 0.35)

    def test_client_url_repr_and_no_key_leak(self):
        client = VoiceRealtimeClient("sk-very-secret-test-key", model=REALTIME_MODEL)
        self.assertNotIn("sk-very-secret-test-key", repr(client))
        self.assertNotIn("sk-", client.url())
        self.assertTrue(client.url().startswith("wss://"))
        self.assertIn("/realtime?model=", client.url())
        self.assertEqual(client.session_payload["session"]["tools"], [])
        self.assertEqual(client.session_payload["session"]["instructions"], VOICE_INSTRUCTIONS)
        # http base -> ws
        self.assertTrue(VoiceRealtimeClient("k", base_url="http://example.test/api-ws/v1").url().startswith("ws://example.test/api-ws/v1/realtime?model="))
        with self.assertRaises(ValueError):
            VoiceRealtimeClient("")

    def test_client_has_no_tool_or_screen_surface(self):
        client = VoiceRealtimeClient("k")
        for forbidden in ["send_tool_result", "send_frame", "send_text", "request_response", "execute", "click", "type_text", "run_tool"]:
            self.assertFalse(hasattr(client, forbidden), f"voice realtime client must not expose {forbidden}")
        for allowed in ["connect", "send_audio", "commit_audio", "recv", "close", "url", "is_open"]:
            self.assertTrue(hasattr(client, allowed), allowed)


# ---------------------------------------------------------------------------
# 2. event -> transcript
# ---------------------------------------------------------------------------


class TranscriptTrackerTests(unittest.TestCase):
    def test_partial_then_final(self):
        t = TranscriptTracker()
        ev = t.feed(delta(text="", stash="打开"))
        self.assertEqual(ev.kind, "transcript_partial")
        self.assertEqual(ev.partial, "打开")
        self.assertEqual(t.partial, "打开")
        ev = t.feed(delta(text="打开计算器", stash="，计算"))
        self.assertEqual(ev.partial, "打开计算器，计算")
        ev = t.feed(completed("打开计算器，计算十二加三十四，告诉我结果。"))
        self.assertEqual(ev.kind, "transcript_final")
        self.assertEqual(ev.text, "打开计算器，计算十二加三十四，告诉我结果。")
        self.assertEqual(t.partial, "")
        self.assertEqual([f["text"] for f in t.finals], ["打开计算器，计算十二加三十四，告诉我结果。"])

    def test_empty_completed_is_not_a_final(self):
        t = TranscriptTracker()
        ev = t.feed(completed("   "))
        self.assertEqual(ev.kind, "transcript_final")
        self.assertEqual(ev.text, "")
        self.assertEqual(t.finals, [])

    def test_assistant_text_is_kept_separate_from_user_finals(self):
        t = TranscriptTracker()
        t.feed({"type": "response.text.delta", "response_id": "r1", "delta": "好的"})
        t.feed({"type": "response.text.delta", "response_id": "r1", "delta": "，我来处理。"})
        ev = t.feed({"type": "response.text.done", "response_id": "r1", "text": "好的，我来处理。"})
        self.assertEqual(ev.kind, "assistant_done")
        self.assertEqual(ev.text, "好的，我来处理。")
        self.assertEqual(t.assistant_text, "好的，我来处理。")
        self.assertEqual(t.finals, [])
        self.assertEqual(t.partial, "")

    def test_function_call_events_are_only_recorded_never_executed(self):
        t = TranscriptTracker()
        ev = t.feed({"type": "response.function_call_arguments.done", "name": "open_app", "call_id": "c1", "arguments": '{"app":"计算器"}'})
        self.assertEqual(ev.kind, "tool_call_attempt")
        self.assertEqual(ev.name, "open_app")
        ev2 = t.feed({"type": "response.output_item.done", "item": {"type": "function_call", "name": "click", "call_id": "c2", "arguments": "{}"}})
        self.assertEqual(ev2.kind, "tool_call_attempt")
        self.assertEqual([a["name"] for a in t.tool_call_attempts], ["open_app", "click"])
        self.assertEqual(t.finals, [])

    def test_error_and_transcription_failed(self):
        t = TranscriptTracker()
        ev = t.feed({"type": "error", "error": {"message": "bad gateway"}})
        self.assertEqual(ev.kind, "error")
        self.assertEqual(ev.message, "bad gateway")
        ev = t.feed({"type": "conversation.item.input_audio_transcription.failed", "error": "asr down"})
        self.assertEqual(ev.kind, "transcript_failed")
        self.assertEqual(ev.message, "asr down")
        self.assertEqual(t.errors, ["bad gateway", "asr down"])

    def test_non_dict_and_unknown_events_are_safe(self):
        t = TranscriptTracker()
        self.assertEqual(t.feed("garbage").kind, "other")
        self.assertEqual(t.feed({"type": "response.audio.delta", "delta": "xxxx"}).kind, "other")
        self.assertEqual(t.feed({"type": "session.updated"}).kind, "session")


# ---------------------------------------------------------------------------
# 3. front desk state machine (offline fakes)
# ---------------------------------------------------------------------------


class FrontDeskTests(unittest.IsolatedAsyncioTestCase):
    async def test_final_transcript_runs_orchestrator_then_prints_answer(self):
        client = FakeClient()
        lines: list[str] = []
        orch = FakeOrchestrator(result={"success": True, "answer": "12 + 34 = 46", "steps": 1, "elapsed_s": 0.1, "trace": None, "error": None})
        source = ScriptedSource(endless=True)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: client.connected == 1 and source.started and desk.listening and len(client.sent_audio) >= 2))

        client.emit({"type": "session.updated", "session": {}})
        client.emit({"type": "input_audio_buffer.speech_started"})
        client.emit(delta(stash="打开计算器"))
        await asyncio.sleep(0.05)
        self.assertIn("[正在听] 检测到语音，正在转写…", lines)
        # partials are not printed by default
        self.assertFalse(any(line.startswith("[正在听] 打开") for line in lines))
        client.emit(completed("打开计算器，计算 12 加 34，告诉我结果。"))
        self.assertTrue(await wait_until(lambda: not desk.executing and len(desk._turns) == 1 and desk.listening))
        self.assertEqual(orch.calls[0]["task"], "打开计算器，计算 12 加 34，告诉我结果。")
        self.assertTrue(orch.calls[0]["thread"].startswith("luozi-voice-orchestrator"))
        joined = "\n".join(lines)
        for expected in [
            "[正在听] 实时语音前厅已连接（只做听写，不控制桌面；任务由 v2 Orchestrator 执行）",
            "[前厅] 会话配置已生效：tools=[]、tool_choice=none",
            "[听到] 打开计算器，计算 12 加 34，告诉我结果。",
            "[正在执行] 打开计算器，计算 12 加 34，告诉我结果。",
            "[继续监听] 任务执行期间继续听",
            "[结果] 12 + 34 = 46",
            "[统计] success=true steps=1 elapsed=0.1s",
            "[正在听] 任务结束，恢复监听（已完成 1 轮）。",
        ]:
            self.assertIn(expected, joined, expected)

        desk.stop()
        summary = await asyncio.wait_for(run_task, timeout=3)
        self.assertTrue(summary["success"])
        self.assertEqual(summary["reason"], "stopped")
        self.assertEqual(len(summary["turns"]), 1)
        self.assertEqual(summary["turns"][0]["answer"], "12 + 34 = 46")
        self.assertEqual(summary["transcripts"], ["打开计算器，计算 12 加 34，告诉我结果。"])
        self.assertTrue(summary["queue_enabled"])
        self.assertEqual(summary["queued_tasks"], [])
        self.assertEqual(summary["queue_dropped"], [])
        self.assertEqual(summary["ignored_while_executing"], [])
        self.assertGreaterEqual(client.closed, 1)
        self.assertTrue(source.stopped)

    async def test_no_queue_pauses_audio_and_ignores_new_speech_while_executing(self):
        client = FakeClient()
        lines: list[str] = []
        gate = threading.Event()
        loop = asyncio.get_running_loop()

        def on_start(task):
            # While the orchestrator is blocked, emit a second final in another thread
            loop.call_soon_threadsafe(
                client.emit,
                completed("顺便打开记事本，清空内容", item_id="item-2"),
            )
            loop.call_soon_threadsafe(client.emit, {"type": "error", "error": {"message": "接收循环仍然活着"}})

        orch = FakeOrchestrator(
            result={"success": True, "answer": "12 + 34 = 46", "steps": 1, "elapsed_s": 0.2, "trace": None, "error": None},
            gate=gate,
            on_start=on_start,
        )
        source = ScriptedSource(endless=True, interval=0.01)
        # Legacy behaviour: --no-queue pauses the source + ignores speech while executing.
        desk = make_desk(client, source, orch, lines, settle_s=0.05, queue_tasks=False)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: client.connected == 1 and source.started and desk.listening and len(client.sent_audio) >= 3))

        client.emit(completed("打开计算器，计算 12 加 34，告诉我结果。"))
        self.assertTrue(await wait_until(lambda: desk.executing and orch.started.is_set()))
        self.assertTrue(desk._source.paused)
        self.assertGreaterEqual(source.pause_calls, 1)
        # Let the second final + error event be received by the event loop while the task blocks.
        await asyncio.sleep(0.2)
        sent_while_executing = len(client.sent_audio)
        self.assertGreaterEqual(sent_while_executing, 3)
        await asyncio.sleep(0.25)
        # No audio is sent while executing, and the second final did NOT start another task.
        self.assertEqual(len(client.sent_audio), sent_while_executing)
        self.assertEqual(len(orch.calls), 1)
        self.assertTrue(desk.executing)
        self.assertFalse(desk.listening)
        self.assertIn("[实时错误] 接收循环仍然活着", "\n".join(lines))
        self.assertIn("[忽略] 任务执行中，已暂停监听", "\n".join(lines))

        gate.set()
        self.assertTrue(await wait_until(lambda: not desk.executing and len(desk._turns) == 1 and desk.listening))
        await asyncio.sleep(0.2)
        self.assertEqual(len(orch.calls), 1)
        self.assertGreater(len(client.sent_audio), sent_while_executing)
        self.assertFalse(source.paused)
        self.assertEqual(desk.summary()["ignored_while_executing"], ["顺便打开记事本，清空内容"])
        self.assertIn("顺便打开记事本", "\n".join(lines))
        joined = "\n".join(lines)
        self.assertIn("[结果] 12 + 34 = 46", joined)
        self.assertIn("[正在听] 任务结束，恢复监听（已完成 1 轮）。", joined)

        desk.stop()
        summary = await asyncio.wait_for(run_task, timeout=3)
        self.assertEqual(len(summary["turns"]), 1)
        self.assertEqual(summary["transcripts"], ["打开计算器，计算 12 加 34，告诉我结果。"])
        self.assertFalse(summary["queue_enabled"])
        self.assertEqual(summary["queued_tasks"], [])
        self.assertEqual(summary["queue_dropped"], [])
        self.assertEqual(summary["ignored_while_executing"], ["顺便打开记事本，清空内容"])

    async def test_queue_next_tasks_while_executing_then_runs_fifo_with_context(self):
        client = FakeClient()
        lines: list[str] = []
        gate = threading.Event()
        loop = asyncio.get_running_loop()

        def on_start(task):
            if task != "第一件事":
                return
            # While task 1 is blocked in the worker thread, two more instructions arrive.
            loop.call_soon_threadsafe(client.emit, delta(stash="正在说第二件"))
            loop.call_soon_threadsafe(client.emit, {"type": "input_audio_buffer.speech_started"})
            loop.call_soon_threadsafe(client.emit, completed("第二件事", item_id="i2"))
            loop.call_soon_threadsafe(client.emit, completed("第三件事", item_id="i3"))

        orch = FakeOrchestrator(
            results=[
                {"success": True, "answer": "第一件完成", "steps": 1, "elapsed_s": 0.1, "trace": None, "error": None},
                {"success": True, "answer": "第二件完成", "steps": 2, "elapsed_s": 0.2, "trace": None, "error": None},
                {"success": True, "answer": "第三件完成", "steps": 3, "elapsed_s": 0.3, "trace": None, "error": None},
            ],
            gate=gate,
            on_start=on_start,
        )
        source = ScriptedSource(endless=True, interval=0.01)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: client.connected == 1 and source.started and desk.listening and len(client.sent_audio) >= 3))

        client.emit(completed("第一件事", item_id="i1"))
        self.assertTrue(await wait_until(lambda: desk.executing and orch.started.is_set()))
        # Default queue mode: listening continues while executing.
        self.assertFalse(source.paused)
        self.assertEqual(source.pause_calls, 0)
        self.assertTrue(await wait_until(lambda: len(desk._queued) == 2))
        sent_now = len(client.sent_audio)
        await asyncio.sleep(0.25)
        self.assertGreater(len(client.sent_audio), sent_now, "microphone audio must keep flowing while a task executes")
        self.assertTrue(desk.executing)
        self.assertEqual(len(orch.calls), 1)
        joined = "\n".join(lines)
        self.assertIn("[继续监听] 任务执行期间继续听", joined)
        self.assertNotIn("[暂停监听]", joined)
        self.assertIn("[排队] 已记住下一个任务（当前完成后自动执行）：第二件事（待执行 1 条）", joined)
        self.assertIn("[排队] 已记住下一个任务（当前完成后自动执行）：第三件事（待执行 2 条）", joined)
        # partials and speech_started are not displayed during execution
        self.assertNotIn("正在说第二件", joined)
        self.assertEqual(joined.count("[正在听] 检测到语音，正在转写…"), 0)

        gate.set()
        self.assertTrue(await wait_until(lambda: len(desk._turns) == 3 and not desk.executing and desk.listening))
        self.assertEqual([c["task"] for c in orch.calls], ["第一件事", "第二件事", "第三件事"])
        self.assertEqual([t["answer"] for t in desk._turns], ["第一件完成", "第二件完成", "第三件完成"])
        self.assertEqual([t["transcript"] for t in desk._turns], ["第一件事", "第二件事", "第三件事"])
        self.assertEqual([t["turn"] for t in desk._turns], [1, 2, 3])
        # prior_turns: task 2 sees task 1, task 3 sees tasks 1+2.
        self.assertEqual([p["task"] for p in orch.calls[1]["prior_turns"]], ["第一件事"])
        self.assertEqual(orch.calls[1]["prior_turns"][0]["answer"], "第一件完成")
        self.assertEqual([p["task"] for p in orch.calls[2]["prior_turns"]], ["第一件事", "第二件事"])
        self.assertEqual(desk._transcripts, ["第一件事", "第二件事", "第三件事"])
        joined = "\n".join(lines)
        self.assertIn("[排队执行] 执行下一个任务（第 1 条排队）：第二件事", joined)
        self.assertIn("[排队执行] 执行下一个任务（第 2 条排队）：第三件事", joined)
        self.assertIn("[结果] 第三件完成", joined)
        self.assertIn("[正在听] 任务结束，恢复监听（已完成 3 轮）。", joined)

        summary_before = desk.summary()
        self.assertTrue(summary_before["queue_enabled"])
        self.assertEqual(summary_before["ignored_while_executing"], [])
        self.assertEqual(summary_before["queue_dropped"], [])
        queued = summary_before["queued_tasks"]
        self.assertEqual([q["text"] for q in queued], ["第二件事", "第三件事"])
        self.assertEqual([q["order"] for q in queued], [1, 2])
        self.assertEqual([q["executed"] for q in queued], [True, True])
        self.assertEqual([q["turn"] for q in queued], [2, 3])
        self.assertEqual([q["success"] for q in queued], [True, True])
        self.assertEqual([q["dropped"] for q in queued], [False, False])
        self.assertIsInstance(queued[0]["queued_at"], float)

        desk.stop()
        summary = await asyncio.wait_for(run_task, timeout=3)
        self.assertTrue(summary["success"])
        self.assertEqual(len(summary["turns"]), 3)
        self.assertEqual(summary["queue_enabled"], True)
        self.assertEqual(len(summary["queued_tasks"]), 2)

    async def test_queue_respects_max_turns_and_drops_overflow(self):
        client = FakeClient()
        lines: list[str] = []
        gate = threading.Event()
        loop = asyncio.get_running_loop()

        def on_start(task):
            if task != "第一件事":
                return
            loop.call_soon_threadsafe(client.emit, completed("第二件事", item_id="i2"))
            loop.call_soon_threadsafe(client.emit, completed("第三件事", item_id="i3"))

        orch = FakeOrchestrator(
            results=[
                {"success": True, "answer": "A1", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None},
                {"success": True, "answer": "A2", "steps": 2, "elapsed_s": 0.05, "trace": None, "error": None},
                {"success": True, "answer": "A3", "steps": 3, "elapsed_s": 0.05, "trace": None, "error": None},
            ],
            gate=gate,
            on_start=on_start,
        )
        source = ScriptedSource(endless=True, interval=0.01)
        desk = make_desk(client, source, orch, lines, settle_s=0.05, max_turns=2)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(completed("第一件事", item_id="i1"))
        self.assertTrue(await wait_until(lambda: desk.executing and orch.started.is_set()))
        # Second is queued (planned = 1 running + 1 queued = 2 == cap); third is refused.
        self.assertTrue(await wait_until(lambda: len(desk._queued) == 1 and len(desk._queue_dropped) == 1))
        self.assertEqual(desk._queued[0]["text"], "第二件事")
        self.assertEqual(desk._queue_dropped, ["第三件事"])
        self.assertIn("[忽略] 已达到 --max-turns=2，不再记住新任务：第三件事", "\n".join(lines))
        gate.set()
        summary = await asyncio.wait_for(run_task, timeout=4)
        self.assertEqual(summary["reason"], "max_turns")
        self.assertEqual(summary["exit_code"], 0)
        self.assertEqual([c["task"] for c in orch.calls], ["第一件事", "第二件事"])
        self.assertEqual([t["answer"] for t in summary["turns"]], ["A1", "A2"])
        self.assertEqual(summary["queue_dropped"], ["第三件事"])
        self.assertEqual(summary["ignored_while_executing"], [])
        queued = summary["queued_tasks"]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["text"], "第二件事")
        self.assertEqual(queued[0]["order"], 1)
        self.assertEqual(queued[0]["executed"], True)
        self.assertEqual(queued[0]["turn"], 2)
        self.assertEqual(queued[0]["success"], True)
        self.assertEqual(summary["transcripts"], ["第一件事", "第二件事"])
        await asyncio.sleep(0.1)
        self.assertEqual(len(orch.calls), 2)
        self.assertGreaterEqual(client.closed, 1)
        self.assertTrue(source.stopped)

    async def test_failed_task_still_runs_queued_next_task(self):
        client = FakeClient()
        lines: list[str] = []
        gate = threading.Event()
        loop = asyncio.get_running_loop()

        def on_start(task):
            if task == "第一件会失败的事":
                loop.call_soon_threadsafe(client.emit, completed("第二件会成功的事", item_id="i2"))

        orch = FakeOrchestrator(
            results=[{"success": True, "answer": "第二次成功", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None}],
            exceptions=[RuntimeError("first failed")],
            gate=gate,
            on_start=on_start,
        )
        source = ScriptedSource(endless=True, interval=0.01)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(completed("第一件会失败的事", item_id="i1"))
        self.assertTrue(await wait_until(lambda: desk.executing and orch.started.is_set() and len(desk._queued) == 1))
        gate.set()
        self.assertTrue(await wait_until(lambda: len(desk._turns) == 2 and not desk.executing and desk.listening))
        joined = "\n".join(lines)
        self.assertIn("[任务失败] RuntimeError: first failed", joined)
        self.assertIn("[排队执行] 执行下一个任务（第 1 条排队）：第二件会成功的事", joined)
        self.assertIn("[结果] 第二次成功", joined)
        self.assertEqual([c["task"] for c in orch.calls], ["第一件会失败的事", "第二件会成功的事"])
        self.assertFalse(desk._turns[0]["success"])
        self.assertTrue(desk._turns[1]["success"])
        # The failed turn is still passed as context to the queued task.
        self.assertEqual(orch.calls[1]["prior_turns"][0]["task"], "第一件会失败的事")
        self.assertFalse(orch.calls[1]["prior_turns"][0]["success"])
        queued = desk.summary()["queued_tasks"]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["executed"], True)
        self.assertEqual(queued[0]["success"], True)
        self.assertEqual(queued[0]["turn"], 2)
        self.assertNotIn("error", queued[0])
        desk.stop()
        summary = await asyncio.wait_for(run_task, timeout=3)
        self.assertEqual(len(summary["turns"]), 2)
        self.assertFalse(summary["success"])  # one turn honestly failed
        self.assertTrue(summary["turns"][1]["success"])
        self.assertEqual(summary["queue_dropped"], [])

    async def test_stop_with_pending_queue_does_not_execute_queued_tasks(self):
        client = FakeClient()
        lines: list[str] = []
        gate = threading.Event()
        loop = asyncio.get_running_loop()

        def on_start(task):
            if task == "正在跑的任务":
                loop.call_soon_threadsafe(client.emit, completed("排队一", item_id="i2"))
                loop.call_soon_threadsafe(client.emit, completed("排队二", item_id="i3"))

        orch = FakeOrchestrator(gate=gate, on_start=on_start)
        source = ScriptedSource(endless=True, interval=0.01)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(completed("正在跑的任务", item_id="i1"))
        self.assertTrue(await wait_until(lambda: desk.executing and orch.started.is_set() and len(desk._queued) == 2))
        t0 = time.monotonic()
        desk.stop()
        summary = await asyncio.wait_for(run_task, timeout=2.0)
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertEqual(summary["reason"], "stopped")
        self.assertEqual(len(orch.calls), 1)  # queued tasks never started
        self.assertEqual(len(summary["turns"]), 1)
        self.assertTrue(summary["turns"][0]["cancelled"])
        self.assertEqual(summary["queue_dropped"], ["排队一", "排队二"])
        queued = summary["queued_tasks"]
        self.assertEqual([q["text"] for q in queued], ["排队一", "排队二"])
        self.assertTrue(all(q["dropped"] and not q["executed"] for q in queued))
        self.assertEqual([q["drop_reason"] for q in queued], ["stopped", "stopped"])
        joined = "\n".join(lines)
        self.assertIn("[停止] 已放弃 2 条排队任务（stopped）：排队一；排队二", joined)
        self.assertEqual(summary["ignored_while_executing"], [])
        gate.set()
        self.assertTrue(orch.finished.wait(timeout=3))
        await asyncio.sleep(0.1)
        self.assertEqual(len(orch.calls), 1)

    async def test_orchestrator_exception_is_reported_and_listening_resumes(self):
        client = FakeClient()
        lines: list[str] = []
        orch = FakeOrchestrator(
            results=[{"success": True, "answer": "第二次成功了", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None}],
            exceptions=[RuntimeError("planner exploded")],
        )
        source = ScriptedSource(endless=True)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(completed("做点事", item_id="i1"))
        self.assertTrue(await wait_until(lambda: len(desk._turns) == 1 and not desk.executing))
        self.assertTrue(await wait_until(lambda: desk.listening))
        joined = "\n".join(lines)
        self.assertIn("[结果] （任务未成功，无文本答案）", joined)
        self.assertIn("[任务失败] RuntimeError: planner exploded", joined)
        self.assertIn("[正在听] 任务结束，恢复监听（已完成 1 轮）。", joined)
        self.assertFalse(desk._turns[0]["success"])
        self.assertEqual(desk._turns[0]["error"], "RuntimeError: planner exploded")

        # A later utterance still works and receives the failed previous turn as context.
        client.emit(completed("再来一次", item_id="i2"))
        self.assertTrue(await wait_until(lambda: len(desk._turns) == 2 and len(orch.calls) == 2 and not desk.executing))
        self.assertTrue(desk._turns[1]["success"])
        self.assertEqual(orch.calls[1]["task"], "再来一次")
        self.assertEqual(orch.calls[1]["prior_turns"][0]["task"], "做点事")
        self.assertFalse(orch.calls[1]["prior_turns"][0]["success"])
        desk.stop()
        summary = await asyncio.wait_for(run_task, timeout=3)
        self.assertEqual(len(summary["turns"]), 2)
        self.assertFalse(summary["success"])  # one turn honestly failed

    async def test_max_turns_stops_after_cap_and_no_extra_task(self):
        client = FakeClient()
        lines: list[str] = []
        orch = FakeOrchestrator(result={"success": True, "answer": "好的", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None})
        source = ScriptedSource(endless=True)
        desk = make_desk(client, source, orch, lines, settle_s=0.05, max_turns=2)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(completed("第一件事", item_id="i1"))
        self.assertTrue(await wait_until(lambda: len(desk._turns) == 1 and not desk.executing and desk.listening))
        client.emit(completed("第二件事", item_id="i2"))
        summary = await asyncio.wait_for(run_task, timeout=4)
        self.assertEqual(summary["reason"], "max_turns")
        self.assertEqual(summary["exit_code"], 0)
        self.assertEqual(len(summary["turns"]), 2)
        self.assertEqual([c["task"] for c in orch.calls], ["第一件事", "第二件事"])
        self.assertGreaterEqual(client.closed, 1)
        self.assertTrue(source.stopped)
        self.assertTrue(summary["success"])
        # the cap turn should not claim listening resumed
        self.assertEqual("\n".join(lines).count("[正在听] 任务结束，恢复监听"), 1)

    async def test_stop_during_blocked_task_closes_capture_and_ws_promptly(self):
        client = FakeClient()
        lines: list[str] = []
        gate = threading.Event()
        orch = FakeOrchestrator(gate=gate)
        source = ScriptedSource(endless=True)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(completed("一个很慢的任务", item_id="i1"))
        self.assertTrue(await wait_until(lambda: desk.executing and orch.started.is_set()))
        t0 = time.monotonic()
        desk.stop()
        summary = await asyncio.wait_for(run_task, timeout=2.0)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 1.5, "stop() must not wait for the blocked orchestrator thread")
        self.assertEqual(summary["reason"], "stopped")
        self.assertGreaterEqual(client.closed, 1)
        self.assertTrue(source.stopped)
        self.assertEqual(len(summary["turns"]), 1)
        self.assertTrue(summary["turns"][0]["cancelled"])
        self.assertFalse(summary["turns"][0]["success"])
        # The worker thread is released afterwards so the test process is clean.
        gate.set()
        self.assertTrue(orch.finished.wait(timeout=3))

    async def test_receiver_disconnect_is_fatal_and_cleans_up(self):
        client = FakeClient()
        lines: list[str] = []
        orch = FakeOrchestrator()
        source = ScriptedSource(endless=True)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(ConnectionError("socket gone"))
        summary = await asyncio.wait_for(run_task, timeout=3)
        self.assertEqual(summary["exit_code"], 1)
        self.assertEqual(summary["reason"], "error")
        self.assertIn("实时连接中断", summary["fatal_error"])
        self.assertIn("socket gone", summary["fatal_error"])
        self.assertGreaterEqual(client.closed, 1)
        self.assertTrue(source.stopped)
        self.assertEqual(summary["turns"], [])

    async def test_transcribe_only_prints_transcripts_without_orchestrator(self):
        client = FakeClient()
        lines: list[str] = []
        orch = FakeOrchestrator()
        source = ScriptedSource(chunks=[b"\x00\x01" * 800] * 4, interval=0.01, endless=False)
        desk = VoiceFrontDesk(client=client, source=source, orchestrator=None, console=make_console(lines), transcribe_only=True, settle_s=0.05, no_speech_grace_s=0.4)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and source.started))
        client.emit(delta(stash="你好"))
        await asyncio.sleep(0.02)
        client.emit(completed("第一条指令", item_id="i1"))
        client.emit(completed("第二条指令", item_id="i2"))
        summary = await asyncio.wait_for(run_task, timeout=4)
        self.assertEqual(summary["mode"], "transcribe-only")
        self.assertEqual(summary["reason"], "eof")
        self.assertEqual(summary["exit_code"], 0)
        self.assertTrue(summary["success"])
        self.assertEqual(summary["transcripts"], ["第一条指令", "第二条指令"])
        self.assertEqual(summary["turns"], [])
        self.assertEqual(orch.calls, [])
        joined = "\n".join(lines)
        self.assertIn("[听到] 第一条指令", joined)
        self.assertIn("[听到] 第二条指令", joined)
        self.assertNotIn("[正在执行]", joined)
        self.assertIn("--transcribe-only", joined)
        self.assertGreaterEqual(client.closed, 1)

    async def test_tool_call_attempt_from_realtime_is_never_executed(self):
        client = FakeClient()
        lines: list[str] = []
        orch = FakeOrchestrator()
        source = ScriptedSource(endless=True)
        desk = make_desk(client, source, orch, lines, settle_s=0.05)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit({"type": "response.function_call_arguments.done", "name": "open_app", "call_id": "c1", "arguments": '{"app":"记事本"}'})
        client.emit({"type": "response.text.done", "response_id": "r1", "text": "好的，我来处理。"})
        await asyncio.sleep(0.15)
        joined = "\n".join(lines)
        self.assertIn("[前厅安全] 实时模型试图调用工具「open_app」", joined)
        self.assertIn("绝不执行", joined)
        self.assertIn("[前厅确认] 好的，我来处理。", joined)
        self.assertEqual(orch.calls, [])  # no task was started by the tool attempt or the ack
        self.assertEqual(desk.summary()["tool_call_attempts"], 1)
        self.assertEqual(desk.summary()["acks"], ["好的，我来处理。"])
        desk.stop()
        await asyncio.wait_for(run_task, timeout=3)

    async def test_non_tty_partials_only_when_requested(self):
        client = FakeClient()
        lines: list[str] = []
        orch = FakeOrchestrator()
        source = ScriptedSource(endless=True)
        desk = make_desk(client, source, orch, lines, settle_s=0.05, show_partials=True)
        run_task = asyncio.create_task(desk.run())
        self.assertTrue(await wait_until(lambda: desk.listening and len(client.sent_audio) >= 1))
        client.emit(delta(stash="打开"))
        self.assertTrue(await wait_until(lambda: any("打开" in line for line in lines)))
        await asyncio.sleep(0.3)  # partial display is throttled (0.25 s)
        client.emit(delta(text="打开计算", stash="器"))
        await asyncio.sleep(0.1)
        self.assertTrue(any("[正在听] 打开计算器" in line for line in lines))
        client.emit(completed("打开计算器。", item_id="i1"))
        self.assertTrue(await wait_until(lambda: len(desk._turns) == 1 and not desk.executing))
        desk.stop()
        await asyncio.wait_for(run_task, timeout=3)


# ---------------------------------------------------------------------------
# 4. WAV loader / WavFileSource
# ---------------------------------------------------------------------------


class WavLoaderTests(unittest.TestCase):
    def test_16k_mono_identity(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mono16k.wav"
            write_wav(p, seconds=0.1, rate=16_000, channels=1)
            raw = load_wav_as_16k(p)
            with wave.open(str(p), "rb") as wf:
                expected = wf.readframes(wf.getnframes())
            self.assertEqual(raw, expected)
            self.assertEqual(len(raw), int(0.1 * 16_000) * 2)

    def test_22050_mono_is_resampled_to_16k(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sapi22k.wav"
            write_wav(p, seconds=0.5, rate=22_050, channels=1)
            raw = load_wav_as_16k(p)
            n = len(raw) // 2
            self.assertAlmostEqual(n, round(int(0.5 * 22_050) * 16_000 / 22_050), delta=2)
            x = np.frombuffer(raw, dtype="<i2")
            self.assertGreater(int(np.max(np.abs(x.astype(np.int32)))), 1000)

    def test_stereo_is_downmixed(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "stereo.wav"
            with wave.open(str(p), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(16_000)
                wf.writeframes(np.array([1000, 3000, 2000, 4000], dtype="<i2").tobytes())
            raw = load_wav_as_16k(p)
            self.assertEqual(list(np.frombuffer(raw, dtype="<i2")), [2000, 3000])

    def test_missing_and_bad_format(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                load_wav_as_16k(Path(td) / "missing.wav")
            p8 = Path(td) / "8bit.wav"
            write_wav(p8, seconds=0.05, sampwidth=1)
            with self.assertRaises(ValueError) as ctx:
                load_wav_as_16k(p8)
            self.assertIn("16-bit", str(ctx.exception))
            bad = Path(td) / "notwav.wav"
            bad.write_bytes(b"not a wav file at all")
            with self.assertRaises(Exception):
                load_wav_as_16k(bad)


class WavSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_streams_pcm_then_tail_silence(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_wav(Path(td) / "tone.wav", seconds=0.1, rate=16_000)
            src = WavFileSource(p, block_ms=20, speed=0.0, tail_silence_ms=60)
            await src.start()
            chunks = [c async for c in src.chunks()]
            await src.stop()
            # 100 ms of audio + 60 ms of silence at 20 ms per chunk => 8 chunks
            self.assertEqual(len(chunks), 8)
            self.assertEqual(src.speech_pcm_bytes, 3200)
            self.assertEqual(len(b"".join(chunks)), 3200 + 60 * 16 * 2)
            self.assertEqual(b"".join(chunks)[-1920:], b"\x00" * 1920)
            self.assertEqual(src.chunks_yielded, 8)

    async def test_pause_holds_file_replay_until_resume(self):
        with tempfile.TemporaryDirectory() as td:
            p = write_wav(Path(td) / "tone.wav", seconds=0.2, rate=16_000)
            src = WavFileSource(p, block_ms=20, speed=0.0, tail_silence_ms=0)
            await src.start()
            gen = src.chunks()
            first = await gen.__anext__()
            self.assertEqual(len(first), 640)
            src.pause()
            pending = asyncio.create_task(gen.__anext__())
            await asyncio.sleep(0.15)
            self.assertFalse(pending.done(), "paused WAV replay must not yield the next chunk")
            src.resume()
            nxt = await asyncio.wait_for(pending, timeout=1.0)
            self.assertTrue(nxt)
            await gen.aclose()
            await src.stop()

    async def test_empty_wav_raises(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "empty.wav"
            with wave.open(str(p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16_000)
                wf.writeframes(b"")
            src = WavFileSource(p, tail_silence_ms=0)
            with self.assertRaises(ValueError):
                await src.start()


# ---------------------------------------------------------------------------
# 5. helpers
# ---------------------------------------------------------------------------


class HelperTests(unittest.TestCase):
    def test_normalize_result_tolerates_minimal_or_bad(self):
        x = normalize_orchestrator_result({"success": True, "answer": "46", "steps": "2", "elapsed_s": "1.5", "trace": "t.json", "model": "m"})
        self.assertEqual(x["success"], True)
        self.assertEqual(x["answer"], "46")
        self.assertEqual(x["steps"], 2)
        self.assertEqual(x["elapsed_s"], 1.5)
        self.assertEqual(x["trace"], "t.json")
        self.assertIsNone(x["error"])
        n = normalize_orchestrator_result("not a dict")
        self.assertFalse(n["success"])
        self.assertIn("非 dict", n["error"])
        bad = normalize_orchestrator_result({"steps": "abc", "elapsed_s": None})
        self.assertEqual(bad["steps"], 0)
        self.assertEqual(bad["elapsed_s"], 0.0)

    def test_format_step(self):
        self.assertIn("open_app", format_step({"kind": "tool", "turn": 1, "tool": "open_app", "ok": True, "verified": True, "elapsed_s": 0.3, "summary": "已打开计算器"}))
        self.assertIn("finish success=True", format_step({"kind": "finish", "turn": 3, "success": True, "elapsed_s": 0.2}))
        self.assertIn("ask_user", format_step({"kind": "ask_user", "turn": 1, "question": "要算哪个式子？"}))
        self.assertIn("finish 被拒", format_step({"kind": "finish_rejected", "turn": 1, "error": "no tool evidence"}))
        self.assertIn("规划输出无效", format_step({"kind": "planner_error", "turn": 1, "error": "bad json"}))
        self.assertIsNone(format_step({"kind": "unknown"}))
        self.assertIsNone(format_step("garbage"))

    def test_result_lines(self):
        ok = result_lines({"success": True, "answer": "46", "steps": 1, "elapsed_s": 0.5, "trace": None})
        self.assertEqual(ok[0], "[结果] 46")
        self.assertIn("success=true", ok[1])
        failed = result_lines({"success": False, "answer": "没做成", "error": "boom", "steps": 0, "elapsed_s": 1.0, "trace": "x"})
        self.assertEqual(failed[0], "[结果] 没做成")
        self.assertEqual(failed[1], "[任务失败] boom")
        empty = result_lines({"success": False, "answer": "", "error": None, "steps": 0, "elapsed_s": 0.0, "trace": None})
        self.assertIn("任务未成功，无文本答案", empty[0])

    def test_parser_defaults_and_modes(self):
        a = build_parser().parse_args([])
        self.assertEqual(a.max_turns, 0)
        self.assertFalse(a.transcribe_only)
        self.assertEqual(a.realtime_model, REALTIME_MODEL)
        self.assertIsNone(a.model)
        self.assertIsNone(a.text)
        self.assertIsNone(a.audio_file)
        # New defaults: queue follow-ups while executing; never auto-cleanup.
        self.assertFalse(a.no_queue)
        self.assertFalse(a.cleanup)
        self.assertFalse(a.keep_open)
        b = build_parser().parse_args(["--model", "qwen3.8-flash", "--audio-file", "x.wav", "--transcribe-only", "--max-turns", "2"])
        self.assertEqual(b.model, "qwen3.8-flash")
        self.assertTrue(b.transcribe_only)
        self.assertEqual(b.max_turns, 2)
        c = build_parser().parse_args(["--no-queue", "--cleanup", "--keep-open"])
        self.assertTrue(c.no_queue)
        self.assertTrue(c.cleanup)
        self.assertTrue(c.keep_open)

    def test_tty_partial_rewrites_in_place_and_is_cleared_by_next_line(self):
        writes: list[str] = []
        console = Console(write=writes.append, tty=True, show_partials=True)
        console.partial("打开计算器")
        self.assertTrue(writes[-1].startswith("\r[正在听] 打开计算器"))
        console.partial("打开计算器，计算")
        self.assertIn("\r[正在听] 打开计算器，计算", writes[-1])
        console.partial("打开计算器")  # shorter: must pad to erase the previous longer text
        self.assertTrue(writes[-1].endswith(" "))
        console.line("[听到] 打开计算器，计算十二加三十四。")
        self.assertEqual(writes[-1], "[听到] 打开计算器，计算十二加三十四。")
        self.assertTrue(writes[-2].startswith("\r") and writes[-2].endswith("\r"))  # clear line
        # disabled partials: nothing written
        before = len(writes)
        quiet = Console(write=writes.append, tty=True, show_partials=False)
        quiet.partial("不应该显示")
        self.assertEqual(len(writes), before)


class ToolBoxWiringTests(unittest.TestCase):
    """voice._make_orchestrator -> ToolBox(auto_cleanup=...) wiring (offline mocks)."""

    def _make(self, box_cls, *, cleanup: bool):
        captured: dict = {}

        class FakeLLM:
            def __init__(self, **kw):
                captured["llm"] = kw

        class FakePlanner:
            def __init__(self, **kw):
                captured["planner"] = kw

        class FakeOrch:
            def __init__(self, toolbox, planner, **kw):
                captured["orch"] = {"toolbox": toolbox, "planner": planner, **kw}
                self.model = kw.get("model")

        tools_mod = types.ModuleType("luozi_v2.tools")
        tools_mod.ToolBox = box_cls  # type: ignore[attr-defined]
        argv = ["--model", "qwen3.8-flash"] + (["--cleanup"] if cleanup else [])
        args = build_parser().parse_args(argv)
        with mock.patch.dict(sys.modules, {"luozi_v2.tools": tools_mod}), \
                mock.patch.object(llm_mod, "load_api_key", return_value="sk-test-not-real"), \
                mock.patch.object(llm_mod, "LLMClient", FakeLLM), \
                mock.patch.object(planner_mod, "Planner", FakePlanner), \
                mock.patch.object(orchestrator_mod, "Orchestrator", FakeOrch):
            orch, box, model = voice._make_orchestrator(args, trace_dir="trace-dir", console=Console(write=lambda s: None), factory=None)
        return orch, box, model, captured

    def test_toolbox_gets_auto_cleanup_false_by_default_and_true_with_cleanup(self):
        seen: list[dict] = []

        class NewBox:
            def __init__(self, *, trace_dir=None, auto_cleanup=False):
                seen.append({"trace_dir": trace_dir, "auto_cleanup": auto_cleanup})

        _orch, box, model, captured = self._make(NewBox, cleanup=False)
        self.assertIsInstance(box, NewBox)
        self.assertEqual(seen, [{"trace_dir": "trace-dir", "auto_cleanup": False}])
        self.assertEqual(model, "qwen3.8-flash")
        self.assertEqual(captured["llm"]["model"], "qwen3.8-flash")
        self.assertEqual(captured["planner"]["model"], "qwen3.8-flash")
        self.assertIs(captured["orch"]["toolbox"], box)
        self.assertEqual(captured["orch"]["model"], "qwen3.8-flash")
        self.assertEqual(captured["orch"]["max_steps"], 8)
        self.assertEqual(captured["orch"]["trace_dir"], "trace-dir")
        self.assertTrue(callable(captured["orch"]["on_step"]))

        _orch2, box2, _model2, _captured2 = self._make(NewBox, cleanup=True)
        self.assertIsInstance(box2, NewBox)
        self.assertEqual(seen[-1], {"trace_dir": "trace-dir", "auto_cleanup": True})

    def test_old_toolbox_without_auto_cleanup_still_constructs(self):
        seen: list[dict] = []

        class OldBox:
            def __init__(self, *, trace_dir=None):
                seen.append({"trace_dir": trace_dir})

        _orch, box, _model, _captured = self._make(OldBox, cleanup=True)
        self.assertIsInstance(box, OldBox)
        # The signature was inspected first, so no failing first call is made.
        self.assertEqual(seen, [{"trace_dir": "trace-dir"}])


# ---------------------------------------------------------------------------
# 6. CLI with injected fakes: --audio-file / --text / --transcribe-only
# ---------------------------------------------------------------------------


class _BaseCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.td = Path(self._td.name)
        self.lines: list[str] = []

    def tearDown(self) -> None:
        self._td.cleanup()

    def run_main(self, argv: list[str], *, orch=None, client=None, orchestrator_factory=None, client_factory=None) -> tuple[int, dict | None]:
        lines = self.lines
        if orchestrator_factory is None:
            orchestrator_factory = (lambda **kw: orch) if orch is not None else None
        if client_factory is None:
            client_factory = (lambda **kw: client) if client is not None else None
        rc = main(argv, orchestrator_factory=orchestrator_factory, client_factory=client_factory, out=lines.append)
        summary = None
        for line in reversed(lines):
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if isinstance(obj, dict) and "exit_code" in obj and "turns" in obj:
                summary = obj
                break
        return rc, summary

    @staticmethod
    def base_argv(wav: str) -> list[str]:
        return [
            "--audio-file", wav,
            "--model", "qwen3.8-flash",
            "--json",
            "--block-ms", "50",
            "--file-speed", "0",
            "--tail-silence-ms", "100",
            "--settle-s", "0.15",
            "--no-speech-grace-s", "0.8",
        ]


class AudioFileCliTests(_BaseCliTests):
    def test_audio_file_full_chain_with_fake_realtime_and_fake_orchestrator(self):
        wav = write_wav(self.td / "cmd.wav", seconds=0.35, rate=16_000)
        task = "打开计算器，计算 12 加 34，告诉我结果。"
        script = [{"after_bytes": 3200, "events": [delta(stash="打开计算器"), completed(task)]}]
        client = ScriptedRealtimeClient(script)
        orch = FakeOrchestrator(
            result={"success": True, "answer": "12 + 34 = 46", "steps": 1, "elapsed_s": 0.3, "trace": None, "error": None},
            model="qwen3.8-flash",
        )
        rc, summary = self.run_main(self.base_argv(wav), orch=orch, client=client)
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        self.assertIsNotNone(summary, joined)
        self.assertEqual(summary["mode"], "audio-file")
        self.assertTrue(summary["success"])
        self.assertEqual(summary["reason"], "eof")
        self.assertEqual(summary["exit_code"], 0)
        self.assertEqual(summary["transcripts"], [task])
        self.assertEqual(len(summary["turns"]), 1)
        self.assertEqual(summary["turns"][0]["transcript"], task)
        self.assertEqual(summary["turns"][0]["answer"], "12 + 34 = 46")
        self.assertEqual(summary["turns"][0]["success"], True)
        self.assertEqual(summary["turns"][0]["model"], "qwen3.8-flash")
        self.assertTrue(summary["queue_enabled"])
        self.assertEqual(summary["queued_tasks"], [])
        self.assertEqual(summary["queue_dropped"], [])
        self.assertEqual(summary["ignored_while_executing"], [])
        self.assertEqual(orch.calls[0]["task"], task)
        self.assertGreaterEqual(client.connected, 1)
        self.assertGreaterEqual(client.closed, 1)
        self.assertGreater(summary["audio_chunks_sent"], 0)
        self.assertGreater(summary["audio_seconds_sent"], 0.35)
        self.assertIsNotNone(summary["first_final_s"])
        for expected in [
            "[正在听] 正在回放 wav[cmd.wav] 到实时语音前厅",
            f"[听到] {task}",
            f"[正在执行] {task}",
            "[继续监听] 任务执行期间继续听",
            "[结果] 12 + 34 = 46",
            "[完成] 已处理 1 个任务（reason=eof）；本次语音前厅结束。",
        ]:
            self.assertIn(expected, joined, expected)
        self.assertNotIn("[清理]", joined)  # cleanup is opt-in (--cleanup)
        # The JSON summary is the last stdout line.
        self.assertTrue(self.lines[-1].startswith("{") and self.lines[-1].endswith("}"))
        self.assertEqual(json.loads(self.lines[-1])["turns"][0]["answer"], "12 + 34 = 46")

    def test_audio_file_transcribe_only_never_builds_or_uses_orchestrator(self):
        wav = write_wav(self.td / "cmd.wav", seconds=0.3, rate=16_000)
        task = "告诉我当前最前面是什么窗口。"
        client = ScriptedRealtimeClient([{"after_bytes": 3200, "events": [completed(task)]}])
        called = []

        def boom_factory(**kw):
            called.append(kw)
            raise AssertionError("transcribe-only must not build an Orchestrator")

        rc, summary = self.run_main(self.base_argv(wav) + ["--transcribe-only"], client=client, orchestrator_factory=boom_factory)
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        self.assertEqual(called, [])
        self.assertIsNotNone(summary, joined)
        self.assertEqual(summary["mode"], "transcribe-only")
        self.assertTrue(summary["success"])
        self.assertEqual(summary["transcripts"], [task])
        self.assertEqual(summary["turns"], [])
        self.assertEqual(summary["reason"], "eof")
        self.assertIn(f"[听到] {task}", joined)
        self.assertNotIn("[正在执行]", joined)
        self.assertIn("[完成] 仅转写模式：共转写 1 条指令；未调用 Orchestrator，未操作桌面。", joined)
        self.assertGreaterEqual(client.closed, 1)

    def test_audio_file_without_speech_exits_2_with_no_task(self):
        wav = write_wav(self.td / "silence.wav", seconds=0.15, rate=16_000, value=0)
        client = ScriptedRealtimeClient([])  # never emits any transcript
        orch = FakeOrchestrator()
        argv = self.base_argv(wav) + ["--no-speech-grace-s", "0.25", "--settle-s", "0.05"]
        rc, summary = self.run_main(argv, orch=orch, client=client)
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 2, joined)
        self.assertIsNotNone(summary, joined)
        self.assertEqual(summary["reason"], "no_speech")
        self.assertEqual(summary["exit_code"], 2)
        self.assertFalse(summary["success"])
        self.assertEqual(summary["turns"], [])
        self.assertEqual(orch.calls, [])
        self.assertIn("[提示] 没有识别到任何语音指令；未执行任务。", joined)
        self.assertGreaterEqual(client.closed, 1)

    def test_audio_file_no_queue_ignores_extra_final_and_respects_max_turns(self):
        wav = write_wav(self.td / "two.wav", seconds=0.6, rate=16_000)
        script = [
            {"after_bytes": 1600, "events": [completed("打开计算器，计算 12 加 34。", item_id="i1")]},
            {"after_bytes": 3200, "events": [completed("再打开记事本。", item_id="i2")]},
        ]
        client = ScriptedRealtimeClient(script)
        gate = threading.Event()
        orch = FakeOrchestrator(
            result={"success": True, "answer": "46", "steps": 1, "elapsed_s": 0.1, "trace": None, "error": None},
            gate=gate,
        )
        # --no-queue restores the legacy behaviour: speech during execution is ignored.
        argv = self.base_argv(wav) + ["--max-turns", "1", "--no-queue"]
        # file-speed 0 sends every chunk before the first final is processed, so the
        # second final is guaranteed to arrive while the (gated) task is executing.
        result: dict[str, object] = {}

        def drive():
            result["value"] = self.run_main(argv, orch=orch, client=client)

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        self.assertTrue(orch.started.wait(timeout=4), "orchestrator did not start")
        time.sleep(0.15)  # let the second final arrive while executing
        gate.set()
        t.join(timeout=6)
        self.assertFalse(t.is_alive(), "CLI did not exit after the task")
        rc, summary = result["value"]  # type: ignore[misc]
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        self.assertIsNotNone(summary, joined)
        self.assertEqual(len(orch.calls), 1)
        self.assertEqual(orch.calls[0]["task"], "打开计算器，计算 12 加 34。")
        self.assertEqual(summary["reason"], "max_turns")
        self.assertEqual(len(summary["turns"]), 1)
        self.assertFalse(summary["queue_enabled"])
        self.assertEqual(summary["queued_tasks"], [])
        self.assertEqual(summary["queue_dropped"], [])
        self.assertEqual(summary["ignored_while_executing"], ["再打开记事本。"])
        self.assertIn("[忽略] 任务执行中，已暂停监听", joined)
        self.assertIn("[暂停监听]", joined)
        self.assertNotIn("[排队]", joined)
        self.assertGreaterEqual(client.closed, 1)

    def test_cleanup_is_opt_in_and_keep_open_is_compatible(self):
        class Box:
            def __init__(self):
                self.calls = 0

            def cleanup(self):
                self.calls += 1
                return {"ok": True, "summary": f"已清理本实例拥有的窗口 1 个（第{self.calls}次）", "data": {"closed": [{"hwnd": 1}]}}

        def run(extra_args: list[str] | None = None, name: str = "cmd.wav"):
            wav = write_wav(self.td / name, seconds=0.3, rate=16_000)
            client = ScriptedRealtimeClient([{"after_bytes": 3200, "events": [completed("打开计算器，计算 12 加 34。")]}])
            box = Box()
            orch = FakeOrchestrator(model="qwen3.8-flash")
            orch.box = box
            rc, summary = self.run_main(self.base_argv(wav) + list(extra_args or []), orchestrator_factory=lambda **kw: orch, client=client)
            self.assertEqual(rc, 0, "\n".join(self.lines))
            self.assertTrue(summary["success"])
            return box, summary, "\n".join(self.lines)

        # NEW DEFAULT: apps stay open -- neither per-task nor exit cleanup runs.
        box, summary, joined = run()
        self.assertEqual(box.calls, 0, "default must NOT call ToolBox.cleanup() at all")
        self.assertNotIn("[清理]", joined)
        self.assertTrue(summary["queue_enabled"])

        # --keep-open is a backwards-compatible no-op: still no cleanup.
        self.lines.clear()
        box2, summary2, joined2 = run(["--keep-open"], name="cmd2.wav")
        self.assertEqual(box2.calls, 0, "--keep-open must not clean anything")
        self.assertNotIn("[清理]", joined2)

        # --cleanup is explicit opt-in: per-task cleanup + exit cleanup.
        self.lines.clear()
        box3, summary3, joined3 = run(["--cleanup"], name="cmd3.wav")
        self.assertEqual(box3.calls, 2, "--cleanup => per-task cleanup + exit cleanup")
        self.assertIn("[清理] 已清理本实例拥有的窗口 1 个（第1次）", joined3)

        # --cleanup wins over the compatibility flag.
        self.lines.clear()
        box4, summary4, joined4 = run(["--cleanup", "--keep-open"], name="cmd4.wav")
        self.assertEqual(box4.calls, 2, "explicit --cleanup wins over --keep-open")

    def _two_utterance_run(self, *, extra_args: list[str], name: str):
        """Run a 2-utterance WAV where the 2nd final is heard while task 1 executes."""
        wav = write_wav(self.td / name, seconds=0.8, rate=16_000)
        first, second = "打开计算器，计算 12 加 34。", "再打开微信。"
        script = [
            {"after_bytes": 1600, "events": [completed(first, item_id="i1")]},
            {"after_bytes": 4800, "events": [completed(second, item_id="i2")]},
        ]
        client = ScriptedRealtimeClient(script)
        gate = threading.Event()
        orch = FakeOrchestrator(
            results=[
                {"success": True, "answer": "第一轮答案：46", "steps": 2, "elapsed_s": 0.1, "trace": None, "error": None},
                {"success": True, "answer": "第二轮答案：已打开", "steps": 1, "elapsed_s": 0.2, "trace": None, "error": None},
            ],
            gate=gate,
            model="qwen3.8-flash",
        )
        argv = self.base_argv(wav) + extra_args
        out: dict[str, object] = {}

        def drive():
            out["value"] = self.run_main(argv, orch=orch, client=client)

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        self.assertTrue(orch.started.wait(timeout=4), "orchestrator did not start")
        # file-speed 0 means the whole WAV (and both finals) was delivered before
        # task 1 started; give the event loop time to queue the 2nd final.
        time.sleep(0.2)
        gate.set()
        t.join(timeout=8)
        self.assertFalse(t.is_alive(), "CLI did not exit after both tasks")
        rc, summary = out["value"]  # type: ignore[misc]
        return rc, summary, "\n".join(self.lines), orch, client, first, second

    def test_audio_file_two_utterances_queue_second_while_first_executes_then_eof(self):
        self.lines.clear()
        rc, summary, joined, orch, client, first, second = self._two_utterance_run(extra_args=[], name="two.wav")
        self.assertEqual(rc, 0, joined)
        self.assertIsNotNone(summary, joined)
        self.assertEqual(summary["reason"], "eof")
        self.assertEqual(summary["exit_code"], 0)
        self.assertTrue(summary["success"])
        self.assertTrue(summary["queue_enabled"])
        self.assertEqual(summary["transcripts"], [first, second])
        self.assertEqual([t["transcript"] for t in summary["turns"]], [first, second])
        self.assertEqual([t["answer"] for t in summary["turns"]], ["第一轮答案：46", "第二轮答案：已打开"])
        self.assertEqual([c["task"] for c in orch.calls], [first, second])
        # Task 2 received task 1 as prior context.
        self.assertEqual([p["task"] for p in orch.calls[1]["prior_turns"]], [first])
        self.assertEqual(orch.calls[1]["prior_turns"][0]["answer"], "第一轮答案：46")
        # The 2nd final was queued (not started concurrently / not ignored).
        self.assertIn(f"[排队] 已记住下一个任务（当前完成后自动执行）：{second}（待执行 1 条）", joined)
        self.assertIn(f"[排队执行] 执行下一个任务（第 1 条排队）：{second}", joined)
        self.assertIn("[结果] 第一轮答案：46", joined)
        self.assertIn("[结果] 第二轮答案：已打开", joined)
        self.assertIn("[完成] 已处理 2 个任务（reason=eof）；本次语音前厅结束。", joined)
        self.assertNotIn("[忽略]", joined)
        self.assertNotIn("[暂停监听]", joined)
        self.assertIn("[继续监听] 任务执行期间继续听", joined)
        # WAV replay was never paused: all chunks of the 0.8s WAV + 0.1s tail were sent.
        self.assertEqual(summary["audio_chunks_sent"], 18)
        self.assertAlmostEqual(summary["audio_seconds_sent"], 0.9, delta=0.11)
        self.assertGreaterEqual(client.closed, 1)
        queued = summary["queued_tasks"]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["text"], second)
        self.assertEqual(queued[0]["order"], 1)
        self.assertEqual(queued[0]["executed"], True)
        self.assertEqual(queued[0]["turn"], 2)
        self.assertEqual(queued[0]["success"], True)
        self.assertEqual(queued[0]["dropped"], False)
        self.assertIsInstance(queued[0]["queued_at"], float)
        self.assertEqual(summary["queue_dropped"], [])
        self.assertEqual(summary["ignored_while_executing"], [])
        self.assertGreaterEqual(orch.started.wait(timeout=1), True)
        self.assertTrue(orch.finished.is_set())

    def test_audio_file_two_utterances_with_max_turns_2(self):
        """Mimics the planned real run: two_readonly.wav --max-turns 2."""
        self.lines.clear()
        rc, summary, joined, orch, client, first, second = self._two_utterance_run(extra_args=["--max-turns", "2"], name="two_cap.wav")
        self.assertEqual(rc, 0, joined)
        self.assertEqual(summary["reason"], "max_turns")
        self.assertEqual(summary["exit_code"], 0)
        self.assertTrue(summary["success"])
        self.assertEqual(summary["transcripts"], [first, second])
        self.assertEqual([t["answer"] for t in summary["turns"]], ["第一轮答案：46", "第二轮答案：已打开"])
        self.assertEqual([c["task"] for c in orch.calls], [first, second])
        self.assertEqual(len(summary["queued_tasks"]), 1)
        self.assertEqual(summary["queued_tasks"][0]["turn"], 2)
        self.assertEqual(summary["queued_tasks"][0]["executed"], True)
        self.assertEqual(summary["queue_dropped"], [])
        self.assertIn("[完成] 已处理 2 个任务（reason=max_turns）；本次语音前厅结束。", joined)
        self.assertNotIn("[忽略]", joined)
        self.assertNotIn("[清理]", joined)  # no cleanup by default
        self.assertGreaterEqual(client.closed, 1)

    def test_audio_file_keeps_replaying_wav_while_task_executes(self):
        """Real-time paced WAV replay must NOT pause while a task is running."""
        wav = write_wav(self.td / "paced.wav", seconds=0.8, rate=16_000)
        first, second = "第一句话。", "第二句话。"
        script = [
            {"after_bytes": 1600, "events": [completed(first, item_id="i1")]},
            {"after_bytes": 4800, "events": [completed(second, item_id="i2")]},
        ]
        client = ScriptedRealtimeClient(script)
        gate = threading.Event()
        orch = FakeOrchestrator(
            results=[
                {"success": True, "answer": "A1", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None},
                {"success": True, "answer": "A2", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None},
            ],
            gate=gate,
            model="qwen3.8-flash",
        )
        # base argv uses --file-speed 0; the later value wins => real-time paced replay.
        argv = self.base_argv(wav) + ["--file-speed", "1.0"]
        out: dict[str, object] = {}

        def drive():
            out["value"] = self.run_main(argv, orch=orch, client=client)

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        self.assertTrue(orch.started.wait(timeout=4), "orchestrator did not start")
        at_start = len(client.sent_audio)
        self.assertLess(at_start, 18, "pump should still be replaying when task 1 starts")
        time.sleep(0.3)  # task 1 is blocked on the gate; WAV replay must continue
        during = len(client.sent_audio)
        self.assertGreater(during, at_start, "WAV replay must continue while task 1 executes")
        self.assertTrue(orch.calls and len(orch.calls) == 1)
        gate.set()
        t.join(timeout=8)
        self.assertFalse(t.is_alive(), "CLI did not exit")
        rc, summary = out["value"]  # type: ignore[misc]
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        # the whole WAV (0.8 s + 0.1 s tail = 18 x 50 ms chunks) was sent, none held back
        self.assertEqual(summary["audio_chunks_sent"], 18)
        self.assertEqual([c["task"] for c in orch.calls], [first, second])
        self.assertEqual([t["answer"] for t in summary["turns"]], ["A1", "A2"])
        self.assertEqual(len(summary["queued_tasks"]), 1)
        self.assertEqual(summary["queued_tasks"][0]["text"], second)
        self.assertEqual(summary["queued_tasks"][0]["executed"], True)
        self.assertEqual(summary["queue_dropped"], [])
        self.assertIn(f"[排队] 已记住下一个任务（当前完成后自动执行）：{second}（待执行 1 条）", joined)
        self.assertIn(f"[排队执行] 执行下一个任务（第 1 条排队）：{second}", joined)
        self.assertEqual(summary["reason"], "eof")

    def test_audio_file_third_final_over_cap_is_dropped_not_queued(self):
        wav = write_wav(self.td / "three.wav", seconds=1.0, rate=16_000)
        script = [
            {"after_bytes": 1600, "events": [completed("第一件事", item_id="i1")]},
            {"after_bytes": 3200, "events": [completed("第二件事", item_id="i2"), completed("第三件事", item_id="i3")]},
        ]
        client = ScriptedRealtimeClient(script)
        gate = threading.Event()
        orch = FakeOrchestrator(
            results=[
                {"success": True, "answer": "A1", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None},
                {"success": True, "answer": "A2", "steps": 1, "elapsed_s": 0.05, "trace": None, "error": None},
            ],
            gate=gate,
            model="qwen3.8-flash",
        )
        out: dict[str, object] = {}

        def drive():
            out["value"] = self.run_main(self.base_argv(wav) + ["--max-turns", "2"], orch=orch, client=client)

        t = threading.Thread(target=drive, daemon=True)
        t.start()
        self.assertTrue(orch.started.wait(timeout=4))
        time.sleep(0.2)
        gate.set()
        t.join(timeout=8)
        self.assertFalse(t.is_alive())
        rc, summary = out["value"]  # type: ignore[misc]
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        self.assertEqual([c["task"] for c in orch.calls], ["第一件事", "第二件事"])
        self.assertEqual([t["answer"] for t in summary["turns"]], ["A1", "A2"])
        self.assertEqual(summary["reason"], "max_turns")
        self.assertEqual(summary["queue_dropped"], ["第三件事"])
        self.assertEqual(summary["ignored_while_executing"], [])
        self.assertIn("[忽略] 已达到 --max-turns=2，不再记住新任务：第三件事", joined)
        self.assertEqual(len(summary["queued_tasks"]), 1)
        self.assertEqual(summary["queued_tasks"][0]["text"], "第二件事")
        self.assertEqual(summary["queued_tasks"][0]["executed"], True)

    def test_audio_file_two_utterances_no_queue_ignores_second_during_task(self):
        self.lines.clear()
        rc, summary, joined, orch, client, first, second = self._two_utterance_run(extra_args=["--no-queue", "--max-turns", "1"], name="two_noq.wav")
        self.assertEqual(rc, 0, joined)
        self.assertEqual(summary["reason"], "max_turns")
        self.assertFalse(summary["queue_enabled"])
        self.assertEqual(summary["queued_tasks"], [])
        self.assertEqual(summary["queue_dropped"], [])
        self.assertEqual([c["task"] for c in orch.calls], [first])
        self.assertEqual(len(summary["turns"]), 1)
        self.assertEqual(summary["ignored_while_executing"], [second])
        self.assertIn("[暂停监听]", joined)
        self.assertIn("[忽略] 任务执行中，已暂停监听", joined)
        self.assertNotIn("[排队]", joined)
    def test_invalid_or_missing_wav_returns_1(self):
        rc, _ = self.run_main(["--audio-file", str(self.td / "nope.wav")])
        self.assertEqual(rc, 1)
        self.assertIn("[错误] 找不到音频文件", "\n".join(self.lines))

        bad = self.td / "bad.wav"
        bad.write_bytes(b"definitely not wav")
        client = ScriptedRealtimeClient([])
        rc, summary = self.run_main(self.base_argv(str(bad)), orch=FakeOrchestrator(), client=client)
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 1, joined)
        self.assertIsNotNone(summary, joined)
        self.assertEqual(summary["exit_code"], 1)
        self.assertEqual(summary["reason"], "error")
        self.assertIn("语音前厅启动失败", summary["fatal_error"])
        self.assertGreaterEqual(client.closed, 1)

    def test_connect_failure_returns_1(self):
        wav = write_wav(self.td / "x.wav", seconds=0.1, rate=16_000)
        client = ScriptedRealtimeClient([])
        client.connect_error = OSError("dns down")
        rc, summary = self.run_main(self.base_argv(wav), orch=FakeOrchestrator(), client=client)
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 1, joined)
        self.assertIsNotNone(summary, joined)
        self.assertEqual(summary["exit_code"], 1)
        self.assertIn("dns down", summary["fatal_error"])
        self.assertIn("[错误]", joined)


class TextModeCliTests(_BaseCliTests):
    def test_text_mode_uses_orchestrator_and_is_labeled_as_debug(self):
        orch = FakeOrchestrator(result={"success": True, "answer": "当前前台是计算器", "steps": 1, "elapsed_s": 0.2, "trace": None, "error": None})
        rc, summary = self.run_main(["--text", "告诉我当前前台是什么窗口", "--model", "qwen3.8-flash", "--json"], orch=orch)
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        self.assertIsNotNone(summary, joined)
        self.assertEqual(summary["mode"], "text")
        self.assertTrue(summary["success"])
        self.assertEqual(summary["turns"][0]["answer"], "当前前台是计算器")
        self.assertEqual(orch.calls[0]["task"], "告诉我当前前台是什么窗口")
        self.assertIn("[调试] 文本注入（不经过语音/实时前厅", joined)
        self.assertIn("[正在执行] 告诉我当前前台是什么窗口", joined)
        self.assertIn("[结果] 当前前台是计算器", joined)
        self.assertNotIn("[听到]", joined)

    def test_text_mode_orchestrator_failure_is_reported(self):
        orch = FakeOrchestrator(exceptions=[RuntimeError("no planner")])
        rc, summary = self.run_main(["--text", "随便做点什么", "--json"], orch=orch)
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        self.assertIsNotNone(summary, joined)
        self.assertFalse(summary["success"])
        self.assertIn("[任务失败] RuntimeError: no planner", joined)
        self.assertEqual(summary["turns"][0]["error"], "RuntimeError: no planner")

    def test_text_cannot_be_combined_with_voice_inputs(self):
        rc, _ = self.run_main(["--text", "你好", "--transcribe-only"])
        self.assertEqual(rc, 2)
        self.assertIn("--text 不能与", "\n".join(self.lines))

    def test_empty_text_is_rejected(self):
        rc, _ = self.run_main(["--text", "   "])
        self.assertEqual(rc, 2)
        self.assertIn("--text 不能为空", "\n".join(self.lines))

    def test_text_mode_cleanup_only_with_cleanup_flag(self):
        cleaned: list[bool] = []

        class Box:
            def cleanup(self):
                cleaned.append(True)
                return {"ok": True, "summary": "已清理本实例拥有的窗口 1 个", "data": {"closed": [{"hwnd": 1}]}}

        class Orch:
            model = "fake-flash"

            def __init__(self):
                self.box = Box()
                self.calls = []

            def run(self, task, prior_turns=None):
                self.calls.append(task)
                return {"success": True, "answer": "46", "steps": 2, "elapsed_s": 1.25, "trace": None, "error": None, "model": "fake-flash"}

        # Default: no cleanup call, even at exit (apps stay open).
        orch = Orch()
        rc, summary = self.run_main(["--text", "打开计算器，计算 12 加 34", "--json"], orchestrator_factory=lambda **kw: (orch, orch.box))
        joined = "\n".join(self.lines)
        self.assertEqual(rc, 0, joined)
        self.assertEqual(cleaned, [])
        self.assertNotIn("[清理]", joined)
        self.assertFalse(summary["queue_enabled"])
        self.assertEqual(summary["queued_tasks"], [])
        self.assertEqual(summary["turns"][0]["steps"], 2)
        self.assertEqual(summary["turns"][0]["elapsed_s"], 1.25)

        # Explicit --cleanup: the exit cleanup runs exactly once.
        self.lines.clear()
        orch2 = Orch()
        rc2, summary2 = self.run_main(["--text", "打开计算器，计算 12 加 34", "--json", "--cleanup"], orchestrator_factory=lambda **kw: (orch2, orch2.box))
        joined2 = "\n".join(self.lines)
        self.assertEqual(rc2, 0, joined2)
        self.assertEqual(cleaned, [True])
        self.assertIn("[清理] 已清理本实例拥有的窗口 1 个", joined2)
        self.assertEqual(summary2["model"], "fake-flash")


if __name__ == "__main__":
    unittest.main()
