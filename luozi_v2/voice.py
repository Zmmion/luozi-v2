"""Luozi v2 realtime voice front desk (语音前厅): ears -> Orchestrator -> text answer.

What this module does
---------------------
* Captures 16 kHz mono PCM16 microphone audio (or replays a 16 kHz WAV with
  ``--audio-file`` for tests / machines without a microphone).
* Streams it to the Qwen Realtime *transcription* front desk
  (:mod:`luozi_v2.voice_realtime`), which has **no tools**, no screen access and
  cannot execute anything.  Only the ASR ``...transcription.completed`` final
  transcript is used.
* Hands the final transcript to the existing v2 ``Orchestrator`` (strong
  planner + deterministic ``ToolBox`` tools) and prints the answer.  Blocking
  orchestrator work runs in a daemon thread while the event loop keeps
  draining realtime events and can still be stopped with Ctrl+C.
* One task executes at a time, but the front desk **keeps listening** while
  it runs: a new final transcript heard during execution is remembered in a
  FIFO queue (``[排队]``) and started automatically when the current task
  finishes (``[排队执行]``).  A failed task does not block the queue.  The
  audio stream (microphone or WAV replay) keeps flowing during execution;
  partial transcripts stay hidden and ``speech_started`` is not shown then.
  ``--no-queue`` restores the legacy behaviour (pause capture + ignore
  speech heard while executing).
* Applications stay open by default: ``ToolBox.cleanup()`` is **not** called
  per task or at exit unless ``--cleanup`` is given explicitly (``--keep-open``
  is kept as a backwards-compatible no-op).  Apps are then only closed when
  the task itself asks to close them.  ``--cleanup`` is opt-in for both the
  per-task and the exit cleanup (and sets ``ToolBox(auto_cleanup=True)``).
* ``--text "..."`` injects text directly into the same Orchestrator pipeline
  for debugging (honestly labelled; it does not touch voice).
* ``--transcribe-only`` validates the ASR front desk alone (no orchestrator,
  no desktop access).
* No TTS: the first version prints text only.  The realtime confirmation text
  is display-only and never used as the answer or executed.

Run (from ``luozi-v2``, using the shared Luozi venv)::

    python -m luozi_v2.voice --model qwen3.8-flash
    python -m luozi_v2.voice --model qwen3.8-flash --audio-file test.wav --json
    python -m luozi_v2.voice --model qwen3.8-flash --text "告诉我当前哪个窗口在最前面"
    python -m luozi_v2.voice --audio-file test.wav --transcribe-only

Exit codes: 0 flow completed (check ``success``/turns; a task may honestly
report failure), 1 infrastructure/connection/config error, 2 no speech was
recognised in the audio file, 130 stopped with Ctrl+C.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import time
import traceback
import wave
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from .voice_realtime import (
    DEFAULT_BASE,
    DEFAULT_VAD_SILENCE_MS,
    DEFAULT_VAD_TYPE,
    MIC_RATE,
    REALTIME_MODEL,
    TRANSCRIPTION_MODEL,
    VOICE_INSTRUCTIONS,
    TranscriptTracker,
    VoiceEvent,
    VoiceRealtimeClient,
)

__all__ = [
    "AudioCapture",
    "Console",
    "MicrophoneSource",
    "VoiceFrontDesk",
    "WavFileSource",
    "build_parser",
    "format_step",
    "load_wav_as_16k",
    "main",
    "normalize_orchestrator_result",
    "result_lines",
]

#: Directory (relative to the luozi-v2 project root) used for default traces.
_DEFAULT_TRACE_DIR = Path(__file__).resolve().parent.parent / "eval" / "out" / "traces"


# ===========================================================================
# WAV loading
# ===========================================================================


def load_wav_as_16k(path: str | Path) -> bytes:
    """Load a 16-bit PCM WAV and return 16 kHz mono little-endian PCM16 bytes.

    Accepts 16-bit PCM mono or stereo at any sample rate (SAPI writes 22.05 kHz
    mono); stereo is down-mixed and other rates are linearly resampled to
    16 kHz, matching the old v1 ``capture.load_wav_as_16k`` helper.
    """

    import numpy as np

    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"找不到音频文件：{p}")
    with wave.open(str(p), "rb") as wf:
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    if width != 2:
        raise ValueError(f"仅支持 16-bit PCM WAV（当前为 {width * 8}-bit）：{p.name}")
    if channels not in (1, 2):
        raise ValueError(f"仅支持单声道或双声道 WAV（当前 {channels} 声道）：{p.name}")
    if rate <= 0:
        raise ValueError(f"WAV 采样率无效：{rate}")
    x = np.frombuffer(frames, dtype="<i2").astype(np.float32)
    if channels == 2:
        usable = len(x) // 2 * 2
        x = x[:usable].reshape(-1, 2).mean(axis=1)
    if x.size == 0:
        return b""
    if rate != MIC_RATE:
        target = max(1, int(round(x.size * MIC_RATE / rate)))
        x = np.interp(np.linspace(0, x.size - 1, target), np.arange(x.size), x)
    return np.clip(np.round(x), -32768, 32767).astype("<i2").tobytes()


# ===========================================================================
# Audio sources
# ===========================================================================


class AudioCapture:
    """Default microphone -> 16 kHz mono PCM16 chunks (100 ms each).

    Adapted from v1 ``capture.py``.  The PortAudio callback runs on its own
    thread and only pushes bytes into the asyncio queue; while ``paused`` is
    set (a task is running) chunks are dropped immediately, and the queue is
    drained on pause/resume so stale speech is never sent to the realtime
    model after the task finishes.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[bytes],
        *,
        device: Any = None,
        rate: int = MIC_RATE,
        block_ms: int = 100,
        max_queue: int = 80,
    ) -> None:
        self.loop = loop
        self.queue = queue
        self.device = device
        self.rate = int(rate)
        self.block_ms = int(block_ms)
        self.max_queue = int(max_queue)
        self.stream: Any = None
        self.device_name = ""
        self.error: str | None = None
        self.dropped = 0
        self.paused = False
        self.chunks = 0

    def start(self) -> None:
        import sounddevice as sd

        try:
            if self.device in (None, ""):
                info = sd.query_devices(kind="input")
            else:
                info = sd.query_devices(self.device, kind="input")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"无法访问麦克风：{type(exc).__name__}: {exc}") from exc
        self.device_name = str((info or {}).get("name", "default microphone"))
        block = max(1, self.rate * self.block_ms // 1000)

        def callback(indata, frames, time_info, status) -> None:  # noqa: ANN001
            if status:
                self.error = str(status)
            if self.paused:
                self.dropped += 1
                return
            try:
                self.loop.call_soon_threadsafe(self._push, bytes(indata))
            except RuntimeError:
                pass

        try:
            self.stream = sd.InputStream(
                device=self.device if self.device not in (None, "") else None,
                samplerate=self.rate,
                channels=1,
                dtype="int16",
                blocksize=block,
                callback=callback,
            )
            self.stream.start()
        except Exception as exc:  # noqa: BLE001
            self.stream = None
            raise RuntimeError(f"无法打开麦克风（{self.device_name or self.device}）：{type(exc).__name__}: {exc}") from exc

    def _push(self, chunk: bytes) -> None:
        if self.paused:
            self.dropped += 1
            return
        if self.queue.qsize() > self.max_queue:  # more than ~8 s backlog: drop oldest
            try:
                self.queue.get_nowait()
                self.dropped += 1
            except asyncio.QueueEmpty:
                pass
        self.chunks += 1
        try:
            self.queue.put_nowait(chunk)
        except Exception:  # noqa: BLE001
            pass

    def _drain(self) -> int:
        n = 0
        while True:
            try:
                self.queue.get_nowait()
                n += 1
            except asyncio.QueueEmpty:
                break
        return n

    def pause(self) -> None:
        """Stop queueing microphone audio and drop anything already buffered."""
        self.paused = True
        self.dropped += self._drain()

    def resume(self) -> None:
        """Discard stale buffered audio and start queueing fresh chunks again."""
        self.dropped += self._drain()
        self.paused = False

    def stop(self) -> None:
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass


class MicrophoneSource:
    """Async audio source backed by :class:`AudioCapture`; never ends by itself."""

    kind = "microphone"

    def __init__(self, *, device: Any = None, rate: int = MIC_RATE, block_ms: int = 100, max_queue: int = 80) -> None:
        if isinstance(device, str) and device.strip().isdigit():
            device = int(device.strip())
        self.device = device
        self.rate = int(rate)
        self.block_ms = int(block_ms)
        self.max_queue = int(max_queue)
        self.name = "microphone"
        self.device_name = ""
        self.queue: asyncio.Queue[bytes] | None = None
        self._capture: AudioCapture | None = None
        self.started = False
        self.stopped = False

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self._capture = AudioCapture(loop, self.queue, device=self.device, rate=self.rate, block_ms=self.block_ms, max_queue=self.max_queue)
        await asyncio.to_thread(self._capture.start)
        self.device_name = self._capture.device_name
        self.name = f"microphone[{self.device_name}]"
        self.started = True

    def pause(self) -> None:
        if self._capture is not None:
            self._capture.pause()

    def resume(self) -> None:
        if self._capture is not None:
            self._capture.resume()

    @property
    def dropped(self) -> int:
        return int(self._capture.dropped) if self._capture is not None else 0

    async def chunks(self) -> AsyncIterator[bytes]:
        queue = self.queue
        assert queue is not None
        while True:
            yield await queue.get()

    async def stop(self) -> None:
        self.stopped = True
        cap, self._capture = self._capture, None
        if cap is not None:
            await asyncio.to_thread(cap.stop)


class WavFileSource:
    """Replay a WAV as a realtime 16 kHz PCM16 stream (for tests / no microphone).

    The file is streamed in ``block_ms`` chunks at ``speed`` x real time (1.0 =
    real time, matching what the microphone would deliver).  ``tail_silence_ms``
    of zeros is appended so server VAD can close the last utterance.  When a
    task starts the source is paused and the remaining audio is only sent after
    the task finishes and listening resumes.
    """

    kind = "audio-file"

    def __init__(
        self,
        path: str | Path,
        *,
        rate: int = MIC_RATE,
        block_ms: int = 100,
        speed: float = 1.0,
        tail_silence_ms: int = 1200,
    ) -> None:
        self.path = str(path)
        self.rate = int(rate)
        self.block_ms = int(block_ms)
        self.speed = float(speed)
        self.tail_silence_ms = int(tail_silence_ms)
        self.name = f"wav[{Path(self.path).name}]"
        self.device_name = ""
        self.pcm = b""
        self.speech_pcm_bytes = 0
        self.duration_s = 0.0
        self.chunks_yielded = 0
        self.started = False
        self.stopped = False
        self._paused = False
        self._resume_evt: asyncio.Event | None = None

    async def start(self) -> None:
        pcm = load_wav_as_16k(self.path)
        tail = b"\x00\x00" * int(self.rate * max(0, self.tail_silence_ms) / 1000)
        if not pcm and not tail:
            raise ValueError(f"WAV 中没有音频数据：{self.path}")
        self.speech_pcm_bytes = len(pcm)
        self.pcm = pcm + tail
        self.duration_s = round(len(self.pcm) / 2.0 / self.rate, 2)
        self._resume_evt = asyncio.Event()
        self._resume_evt.set()
        self._paused = False
        self.started = True

    def pause(self) -> None:
        self._paused = True
        if self._resume_evt is not None:
            self._resume_evt.clear()

    def resume(self) -> None:
        self._paused = False
        if self._resume_evt is not None:
            self._resume_evt.set()

    async def chunks(self) -> AsyncIterator[bytes]:
        step = max(2, self.rate * 2 * self.block_ms // 1000)
        step -= step % 2
        pcm = self.pcm
        for i in range(0, len(pcm), step):
            if self._paused and self._resume_evt is not None and not self.stopped:
                await self._resume_evt.wait()
            if self.stopped:
                return
            yield pcm[i : i + step]
            self.chunks_yielded += 1
            if self.speed > 0:
                await asyncio.sleep((self.block_ms / 1000.0) / self.speed)

    async def stop(self) -> None:
        self.stopped = True
        self._paused = True
        if self._resume_evt is not None:
            self._resume_evt.set()


# ===========================================================================
# Console output (thread-safe: orchestrator progress arrives from a worker thread)
# ===========================================================================


class Console:
    """Thread-safe line output; optionally renders in-place partial transcripts."""

    def __init__(self, write: Callable[[str], None] | None = None, *, tty: bool = False, show_partials: bool = False) -> None:
        self._write = write or (lambda s: print(s, flush=True))
        self._lock = threading.Lock()
        self.tty = bool(tty)
        self.show_partials = bool(show_partials)
        self._partial_width = 0
        self._partial_active = False

    def line(self, text: str) -> None:
        with self._lock:
            if self._partial_active:
                self._clear_locked()
            self._write(text)

    def partial(self, text: str) -> None:
        """Show a throttled partial transcript; TTY rewrites the line in place."""
        if not self.show_partials:
            return
        with self._lock:
            if self.tty:
                cleaned = " ".join(str(text).split())
                shown = f"[正在听] {cleaned}"
                width = _display_width(shown)
                pad = max(0, self._partial_width - width)
                self._write("\r" + shown + " " * pad)
                self._partial_width = width
                self._partial_active = True
            else:
                self._write(f"[正在听] {str(text).strip()}")

    def clear_partial(self) -> None:
        with self._lock:
            if self._partial_active:
                self._clear_locked()

    def _clear_locked(self) -> None:
        if self._partial_width:
            self._write("\r" + " " * self._partial_width + "\r")
        self._partial_width = 0
        self._partial_active = False


def _display_width(text: str) -> int:
    """Rough terminal cell width (CJK/full-width characters take two cells)."""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(text))


VOICE_UI_LANGUAGE = "中文（自动识别）"


def _emit_ui_event(sink: Callable[[dict[str, Any]], None] | None, event: dict[str, Any]) -> None:
    """Best-effort structured event for the desktop mini window (never raises)."""
    if sink is None:
        return
    try:
        sink(event)
    except Exception:  # noqa: BLE001 - UI sink must never break the voice loop
        pass


def make_ui_event_sink(path: str | Path) -> Callable[[dict[str, Any]], None]:
    """Build a thread-safe JSONL sink for the desktop mini window.

    Truncates ``path`` at creation; each event is one UTF-8 JSON line flushed
    immediately so the app can tail it while the voice process is running.
    """
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")
    except Exception:
        pass
    lock = threading.Lock()

    def sink(event: dict[str, Any]) -> None:
        try:
            line = json.dumps(event, ensure_ascii=False, default=str) + "\n"
            with lock:
                with open(target, "a", encoding="utf-8") as fh:
                    fh.write(line)
                    fh.flush()
        except Exception:
            pass

    return sink


# ===========================================================================
# Orchestrator result helpers
# ===========================================================================


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def normalize_orchestrator_result(result: Any) -> dict[str, Any]:
    """Normalise an Orchestrator.run() result (tolerant of minimal fakes)."""
    if not isinstance(result, dict):
        return {
            "success": False,
            "answer": "",
            "steps": 0,
            "elapsed_s": 0.0,
            "trace": None,
            "error": "Orchestrator 返回了非 dict 结果",
            "need_user": False,
            "model": None,
        }
    return {
        "success": bool(result.get("success")),
        "answer": str(result.get("answer") or ""),
        "steps": _to_int(result.get("steps")),
        "elapsed_s": _to_float(result.get("elapsed_s")),
        "trace": result.get("trace"),
        "error": result.get("error"),
        "need_user": bool(result.get("need_user")),
        "model": result.get("model"),
    }


def read_trace_tools(trace: Any) -> list[str]:
    """Best-effort extraction of tool names from an Orchestrator trace file."""
    if not trace:
        return []
    try:
        data = json.loads(Path(str(trace)).read_text(encoding="utf-8"))
        steps = data.get("trace") if isinstance(data, dict) else None
        if not isinstance(steps, list):
            return []
        return [str(s.get("tool")) for s in steps if isinstance(s, dict) and s.get("kind") == "tool"]
    except Exception:  # noqa: BLE001
        return []


def format_step(entry: Any) -> str | None:
    """Format one Orchestrator ``on_step`` event for the terminal; None = skip."""
    if not isinstance(entry, dict):
        return None
    kind = entry.get("kind")
    turn = entry.get("turn")
    elapsed = entry.get("elapsed_s")
    elapsed_text = f" ({elapsed}s)" if isinstance(elapsed, (int, float)) else ""
    if kind == "tool":
        return (
            f"[执行] 第{turn}步 {entry.get('tool')} ok={entry.get('ok')} verified={entry.get('verified')}"
            f"{elapsed_text} {str(entry.get('summary') or '')[:140]}"
        )
    if kind == "finish":
        return f"[执行] 第{turn}步 finish success={entry.get('success')}{elapsed_text}"
    if kind == "ask_user":
        return f"[执行] 第{turn}步 ask_user：{str(entry.get('question') or '')[:140]}"
    if kind == "finish_rejected":
        return f"[执行] 第{turn}步 finish 被拒：{str(entry.get('error') or '')[:120]}"
    if kind == "planner_error":
        return f"[执行] 第{turn}步 规划输出无效，重试：{str(entry.get('error') or '')[:120]}"
    if kind == "error":
        return f"[执行] 第{turn}步 错误：{str(entry.get('error') or '')[:140]}"
    return None


def result_lines(entry: dict[str, Any]) -> list[str]:
    """Human-readable result lines for one completed task entry."""
    lines: list[str] = []
    answer = str(entry.get("answer") or "").strip()
    if entry.get("success"):
        lines.append(f"[结果] {answer or '（任务完成，但没有返回文本答案）'}")
    else:
        lines.append(f"[结果] {answer}" if answer else "[结果] （任务未成功，无文本答案）")
        if entry.get("error"):
            lines.append(f"[任务失败] {entry['error']}")
    lines.append(
        f"[统计] success={str(bool(entry.get('success'))).lower()} steps={entry.get('steps', 0)} "
        f"elapsed={entry.get('elapsed_s', 0.0)}s trace={entry.get('trace') or '-'}"
    )
    return lines


def _emit_step(console: Console, entry: dict[str, Any]) -> None:
    line = format_step(entry)
    if line:
        console.line(line)


async def call_orchestrator_async(orchestrator: Any, task: str, *, prior_turns: list[dict[str, Any]] | None = None) -> Any:
    """Run the blocking ``orchestrator.run`` in a daemon thread, await the result.

    A daemon thread is used instead of the default executor so that a Ctrl+C
    during a slow task can shut the front desk down (capture/WS closed) without
    waiting for the current planner/tool call to finish; the process exits and
    the in-flight worker dies with it.  The event loop stays responsive to
    realtime events, stop and pings while the task runs.
    """

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[Any] = loop.create_future()
    prior = [dict(t) for t in (prior_turns or [])]

    def worker() -> None:
        try:
            result = orchestrator.run(task, prior_turns=prior)
        except BaseException as exc:  # noqa: BLE001 - forwarded to the awaiting coroutine
            # ``exc`` is cleared when the except block exits, so keep it in a
            # closure-safe local for the callback that runs later on the loop.
            error = exc

            def _fail() -> None:
                if not fut.done():
                    fut.set_exception(error)

            try:
                loop.call_soon_threadsafe(_fail)
            except RuntimeError:
                pass
        else:
            def _ok() -> None:
                if not fut.done():
                    fut.set_result(result)

            try:
                loop.call_soon_threadsafe(_ok)
            except RuntimeError:
                pass

    threading.Thread(target=worker, name="luozi-voice-orchestrator", daemon=True).start()
    try:
        return await fut
    except asyncio.CancelledError:
        # The caller stopped waiting (Ctrl+C / stop). The daemon worker may
        # finish later and set a result/exception on this future; consume it
        # so asyncio does not log "Future exception was never retrieved".
        def _consume(f: asyncio.Future[Any]) -> None:
            if not f.cancelled():
                f.exception()

        fut.add_done_callback(_consume)
        raise


# ===========================================================================
# Voice front desk state machine
# ===========================================================================


class VoiceFrontDesk:
    """Voice front desk: realtime transcript -> Orchestrator -> answer.

    Default (``queue_tasks=True``)::

        LISTENING --(final)--> EXECUTING --(done, queue empty)--> LISTENING
                          ^        |
                          |        +--(final during execution)--> FIFO queue
                          +--(done, queue non-empty)--> EXECUTING next queued task

    The microphone / WAV stream keeps flowing while a task executes; finals
    heard during execution are appended to ``self._queued`` and executed one
    by one in FIFO order after the current task ends (also after a failed
    task).  ``--no-queue`` restores the legacy behaviour: the source is
    paused/gated while executing and finals heard then are ignored.

    Applications are not closed automatically.  Set ``cleanup_each_turn=True``
    (CLI ``--cleanup``) to call ``ToolBox.cleanup()`` after every task; the CLI
    also calls it once at exit only when ``--cleanup`` is given.
    """

    def __init__(
        self,
        *,
        client: Any,
        source: Any,
        orchestrator: Any = None,
        console: Console | None = None,
        transcribe_only: bool = False,
        max_turns: int = 0,
        settle_s: float = 1.2,
        no_speech_grace_s: float = 10.0,
        queue_tasks: bool = True,
        cleanup_each_turn: bool = False,
        toolbox: Any = None,
        show_partials: bool = False,
        event_sink: Callable[[dict[str, Any]], None] | None = None,
        mode: str = "voice",
        plan_model: str = "",
        realtime_model: str = "",
        transcript_model: str = "",
    ) -> None:
        if not transcribe_only and orchestrator is None:
            raise ValueError("VoiceFrontDesk 需要 orchestrator（或设置 transcribe_only=True）")
        self._client = client
        self._source = source
        self._orchestrator = orchestrator
        self._console = console or Console()
        self._event_sink = event_sink
        self._transcribe_only = bool(transcribe_only)
        self._max_turns = max(0, int(max_turns or 0))
        self._settle_s = max(0.0, float(settle_s))
        self._no_speech_grace_s = max(0.0, float(no_speech_grace_s))
        self._queue_enabled = bool(queue_tasks)
        self._cleanup_each_turn = bool(cleanup_each_turn)
        self._toolbox = toolbox
        self._mode = mode
        self._plan_model = plan_model
        self._realtime_model = realtime_model
        self._transcript_model = transcript_model
        # The desk owns the decision (CLI passes --partials/--no-partials here);
        # always overwrite so --no-partials also works on a TTY Console.
        self._console.show_partials = bool(show_partials)

        self._tracker = TranscriptTracker()
        self._turns: list[dict[str, Any]] = []
        self._transcripts: list[str] = []
        self._ignored: list[str] = []
        self._acks: list[str] = []
        self._tool_call_attempts: list[dict[str, Any]] = []
        self._prior_turns: list[dict[str, Any]] = []
        # FIFO tasks remembered while another task is executing.
        self._queued: list[dict[str, Any]] = []
        self._queued_events: list[dict[str, Any]] = []
        self._queue_dropped: list[str] = []
        self._queue_order = 0

        self._done = asyncio.Event()
        self._listen_gate = asyncio.Event()
        self._listen_gate.set()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._started_at: float = 0.0
        self._stopping = False
        self._stop_requested = False
        self._completed = False
        self._shut_down = False
        self._exit_code = 0
        self._completion_reason: str | None = None
        self._fatal_error: str | None = None
        self._session_ready = False
        self._connected = False
        self._task: asyncio.Task[Any] | None = None
        self._pump_task: asyncio.Task[Any] | None = None
        self._receiver_task: asyncio.Task[Any] | None = None
        self._watcher_task: asyncio.Task[Any] | None = None
        self._executing = False
        self._task_seq = 0
        self._final_count = 0
        self._first_final_at: float | None = None
        self._audio_chunks_sent = 0
        self._audio_bytes_sent = 0
        self._input_done = False
        self._input_done_at = 0.0
        self._last_final_at = 0.0
        self._last_task_done_at = 0.0
        self._partial_last = ""
        self._partial_last_at = 0.0

    # ------------------------------------------------------------ properties
    @property
    def executing(self) -> bool:
        return self._executing

    @property
    def listening(self) -> bool:
        return self._connected and not self._executing and not self._stopping

    @property
    def finished(self) -> bool:
        return self._done.is_set()

    # --------------------------------------------------------------- helpers
    def _say(self, text: str) -> None:
        self._console.line(text)

    def _emit_ui(self, etype: str, **fields: Any) -> None:
        _emit_ui_event(self._event_sink, {"type": etype, **fields})

    def _welcome_line(self) -> str:
        if self._transcribe_only:
            return (
                "[正在听] 实时语音前厅已连接（--transcribe-only：只做听写与转写，不调用 Orchestrator、不操作桌面）。"
                "请说话；Ctrl+C 停止。"
            )
        if self._mode == "audio-file":
            src = getattr(self._source, "name", "wav")
            return f"[正在听] 正在回放 {src} 到实时语音前厅（只做听写；任务由 v2 Orchestrator 执行，前厅模型不能操作桌面）。"
        return (
            "[正在听] 实时语音前厅已连接（只做听写，不控制桌面；任务由 v2 Orchestrator 执行）。"
            "请说话；Ctrl+C 停止。"
        )

    def stop(self) -> None:
        """Ask the front desk to stop gracefully (idempotent; safe from other tasks)."""
        self._stop_requested = True
        self._done.set()

    # ---------------------------------------------------------- event intake
    def _handle_event(self, raw: Any) -> None:
        ev: VoiceEvent = self._tracker.feed(raw)
        kind = ev.kind

        if kind == "transcript_partial":
            if self._stopping or self._executing or self._task is not None:
                return
            text = ev.partial
            now = time.monotonic()
            if text and text != self._partial_last and now - self._partial_last_at >= 0.25:
                self._partial_last = text
                self._partial_last_at = now
                self._console.partial(text)
                self._emit_ui("voice_partial", text=text)
            return

        if kind == "transcript_final":
            self._console.clear_partial()
            self._partial_last = ""
            self._on_final(ev.text, ev.item_id)
            return

        if kind == "transcript_failed":
            self._console.clear_partial()
            self._say(f"[转写失败] {ev.message or '语音转写失败'}（请重试）")
            return

        if kind == "speech_started":
            if not self._transcribe_only and (self._executing or self._task is not None):
                return
            self._say("[正在听] 检测到语音，正在转写…")
            self._emit_ui("voice_speech_started")
            return

        if kind == "assistant_delta":
            return

        if kind == "assistant_done":
            text = str(ev.text or "").strip()
            if text:
                self._acks.append(text)
                shown = text if len(text) <= 60 else text[:60] + "…"
                self._say(f"[前厅确认] {shown}（仅确认，不参与任务执行/答案）")
                if len(text) > 60:
                    self._say("[前厅提醒] 前厅模型输出了较长文本，仅显示；它既不是任务答案，也不会被执行。")
            return

        if kind == "tool_call_attempt":
            self._tool_call_attempts.append({"name": ev.name, "raw": raw})
            self._say(f"[前厅安全] 实时模型试图调用工具「{ev.name or '?'}」——已忽略，绝不执行（前厅没有任何工具权限）。")
            return

        if kind == "error":
            self._say(f"[实时错误] {ev.message or '未知错误'}（前厅继续运行；若连接断开会自动退出）")
            return

        if kind == "session":
            if ev.text == "session.updated" and not self._session_ready:
                self._session_ready = True
                self._say("[前厅] 会话配置已生效：tools=[]、tool_choice=none，仅听写 + 文本确认，实时模型无法操作桌面。")
            return

        # response_done / other: nothing to display

    def _on_final(self, text: str, item_id: str = "") -> None:
        text = str(text or "").strip()
        if not text:
            self._say("[听到] （空转写，已忽略）")
            return
        if self._stopping or self._done.is_set():
            return
        now = time.monotonic()
        executing = self._executing or self._task is not None

        if self._transcribe_only:
            if self._max_turns > 0 and self._final_count >= self._max_turns:
                self._ignored.append(text)
                return
            self._final_count += 1
            self._last_final_at = now
            if self._first_final_at is None:
                self._first_final_at = now
            self._say(f"[听到] {text}")
            self._transcripts.append(text)
            self._emit_ui("voice_final", text=text, executing=False, queued=False, transcribe_only=True)
            if self._max_turns > 0 and self._final_count >= self._max_turns:
                self._complete("max_turns", 0)
            return

        # Safety guard: the cap is already reached while listening (normally
        # the desk has completed by then).  Never start or queue past the cap.
        if not executing and self._max_turns > 0 and len(self._turns) >= self._max_turns:
            self._ignored.append(text)
            return

        self._final_count += 1
        self._last_final_at = now
        if self._first_final_at is None:
            self._first_final_at = now
        self._say(f"[听到] {text}")

        if executing:
            if self._queue_enabled:
                # Planned tasks = finished + the running one + already queued.
                planned = len(self._turns) + 1 + len(self._queued)
                if self._max_turns > 0 and planned >= self._max_turns:
                    self._queue_dropped.append(text)
                    self._say(f"[忽略] 已达到 --max-turns={self._max_turns}，不再记住新任务：{text}")
                    return
                self._queue_order += 1
                event: dict[str, Any] = {
                    "order": self._queue_order,
                    "text": text,
                    "queued_at": round(time.time(), 3),
                    "turn": None,
                    "executed": False,
                    "success": None,
                    "cancelled": False,
                    "dropped": False,
                    "drop_reason": None,
                }
                self._queued.append(event)
                self._queued_events.append(event)
                self._say(f"[排队] 已记住下一个任务（当前完成后自动执行）：{text}（待执行 {len(self._queued)} 条）")
                self._emit_ui("voice_final", text=text, executing=True, queued=True, position=len(self._queued))
                self._emit_ui("voice_queued", text=text, position=len(self._queued))
                return
            # --no-queue: legacy behaviour, ignore speech heard during a task.
            self._ignored.append(text)
            self._say("[忽略] 任务执行中，已暂停监听；这条语音不会执行，也不会排队。")
            self._emit_ui("voice_final", text=text, executing=True, queued=False, ignored=True)
            return

        self._emit_ui("voice_final", text=text, executing=False, queued=False)
        self._transcripts.append(text)
        self._begin_task(text)

    # ------------------------------------------------------------- task flow
    def _begin_task(self, text: str) -> None:
        self._task_seq += 1
        self._executing = True
        if not self._queue_enabled:
            # Legacy --no-queue: pause capture + gate the audio pump while the
            # task runs so no new speech reaches the realtime model.
            self._listen_gate.clear()
            try:
                self._source.pause()
            except Exception:  # noqa: BLE001
                pass
        self._say(f"[正在执行] {text}")
        self._emit_ui("voice_task_start", task=text)
        self._emit_ui("voice_state", running=True, state="executing", task=text, queued=len(self._queued), language=VOICE_UI_LANGUAGE)
        if self._queue_enabled:
            self._say("[继续监听] 任务执行期间继续听；你说的话会记为下一个任务，当前完成后按顺序自动执行；Ctrl+C 停止。")
        else:
            self._say("[暂停监听] 任务执行期间不采集/不发送语音，新语音会被忽略；按 Ctrl+C 可停止。")
        self._task = asyncio.create_task(self._execute_task(text, self._task_seq), name=f"luozi-voice-task-{self._task_seq}")

    async def _execute_task(self, text: str, seq: int) -> None:
        started = time.monotonic()
        entry: dict[str, Any] = {
            "turn": seq,
            "transcript": text,
            "success": False,
            "answer": "",
            "steps": 0,
            "elapsed_s": 0.0,
            "trace": None,
            "error": None,
            "need_user": False,
            "model": self._plan_model,
            "cancelled": False,
        }
        try:
            try:
                result = await call_orchestrator_async(self._orchestrator, text, prior_turns=self._prior_turns)
            except asyncio.CancelledError:
                entry["cancelled"] = True
                entry["error"] = "已停止（未等待任务完成）"
                entry["elapsed_s"] = round(time.monotonic() - started, 2)
                self._turns.append(entry)
                raise
            except Exception as exc:  # noqa: BLE001
                entry["error"] = f"{type(exc).__name__}: {exc}"
                entry["elapsed_s"] = round(time.monotonic() - started, 2)
                self._turns.append(entry)
                self._prior_turns.append({"task": text, "answer": "", "success": False, "tools": []})
            else:
                norm = normalize_orchestrator_result(result)
                entry.update(norm)
                entry["elapsed_s"] = norm["elapsed_s"] or round(time.monotonic() - started, 2)
                if not entry.get("model"):
                    entry["model"] = self._plan_model
                self._turns.append(entry)
                self._prior_turns.append(
                    {
                        "task": text,
                        "answer": entry["answer"],
                        "success": entry["success"],
                        "tools": read_trace_tools(entry.get("trace")),
                    }
                )

            if entry.get("cancelled"):
                return
            for line in result_lines(entry):
                self._say(line)
            self._emit_ui(
                "voice_answer",
                task=text,
                success=bool(entry.get("success")),
                answer=str(entry.get("answer") or ""),
                steps=int(entry.get("steps") or 0),
                elapsed_s=entry.get("elapsed_s"),
                error=entry.get("error"),
                need_user=bool(entry.get("need_user")),
                model=entry.get("model") or self._plan_model,
            )
            if self._cleanup_each_turn:
                await self._cleanup_owned()
        finally:
            self._executing = False
            self._task_done_at = self._last_task_done_at = time.monotonic()
            self._task = None
            self._mark_queued_event_done(seq, entry)
            if not self._stopping and not entry.get("cancelled"):
                if self._queue_enabled:
                    # Default: a failed/successful task both hand over to the
                    # next queued task (FIFO), then resume/finish.
                    self._after_task_queue_mode()
                else:
                    reached_cap = self._max_turns > 0 and len(self._turns) >= self._max_turns
                    if reached_cap:
                        # Stop immediately: never start another task beyond --max-turns.
                        self._drop_remaining_queue("max_turns")
                        self._complete("max_turns", 0)
                    else:
                        try:
                            self._source.resume()
                        except Exception:  # noqa: BLE001
                            pass
                        self._listen_gate.set()
                        self._say(f"[正在听] 任务结束，恢复监听（已完成 {len(self._turns)} 轮）。")
                        self._emit_ui("voice_state", running=True, state="listening", language=VOICE_UI_LANGUAGE, message="正在听，请说话…")

    def _after_task_queue_mode(self) -> None:
        """Default queue mode: start the next queued task (FIFO) or resume/finish."""
        reached_cap = self._max_turns > 0 and len(self._turns) >= self._max_turns
        if reached_cap:
            # Cap reached: drop anything still queued and complete immediately.
            self._drop_remaining_queue("max_turns")
            self._complete("max_turns", 0)
            return
        if self._queued:
            event = self._queued.pop(0)
            event["turn"] = self._task_seq + 1
            event["executed"] = True
            self._transcripts.append(event["text"])
            self._say(f"[排队执行] 执行下一个任务（第 {event['order']} 条排队）：{event['text']}")
            self._begin_task(event["text"])
            return
        # No queued work: we were listening the whole time; the watcher completes
        # on EOF/stop/max-turns.
        self._say(f"[正在听] 任务结束，恢复监听（已完成 {len(self._turns)} 轮）。")

    def _mark_queued_event_done(self, seq: int, entry: dict[str, Any]) -> None:
        """Attach outcome info to a queued-task event whose task just ended."""
        for event in self._queued_events:
            if event.get("turn") == seq:
                event["success"] = bool(entry.get("success"))
                event["cancelled"] = bool(entry.get("cancelled"))
                event["steps"] = _to_int(entry.get("steps"))
                event["elapsed_s"] = _to_float(entry.get("elapsed_s"))
                if entry.get("error"):
                    event["error"] = str(entry.get("error"))[:300]
                break

    def _drop_remaining_queue(self, reason: str) -> None:
        """Forfeit queued tasks that will never run (max-turns / stop / close)."""
        pending, self._queued = self._queued, []
        if not pending:
            return
        for event in pending:
            event["dropped"] = True
            event["drop_reason"] = reason
            event["executed"] = False
            self._queue_dropped.append(event["text"])
        texts = "；".join(str(e["text"]) for e in pending)
        if reason == "max_turns":
            self._say(f"[队列丢弃] 已达到 --max-turns={self._max_turns}，未执行 {len(pending)} 条排队任务：{texts}")
        else:
            self._say(f"[停止] 已放弃 {len(pending)} 条排队任务（{reason}）：{texts}")

    async def _cleanup_owned(self) -> None:
        """Close windows/browser owned by this ToolBox after each task (best effort)."""
        box = self._toolbox
        if box is None or not hasattr(box, "cleanup"):
            return
        try:
            res = await asyncio.to_thread(box.cleanup)
        except Exception as exc:  # noqa: BLE001
            self._say(f"[清理] 自动清理失败：{type(exc).__name__}: {exc}")
            return
        if not isinstance(res, dict):
            return
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        closed = data.get("closed") if isinstance(data.get("closed"), list) else []
        if not res.get("ok", True):
            self._say(f"[清理] 清理未通过：{res.get('summary') or res.get('error') or res}")
        elif closed:
            self._say(f"[清理] {res.get('summary') or ('已关闭本任务拥有的窗口 ' + str(len(closed)) + ' 个')}")

    # ------------------------------------------------------------ background
    async def _audio_pump(self) -> None:
        try:
            async for chunk in self._source.chunks():
                if self._stopping:
                    break
                await self._listen_gate.wait()
                if self._stopping:
                    break
                if not chunk:
                    continue
                await self._client.send_audio(chunk)
                self._audio_chunks_sent += 1
                self._audio_bytes_sent += len(chunk)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if not self._stopping:
                self._fatal_error = f"音频流中断：{type(exc).__name__}: {exc}"
                self._done.set()
        finally:
            if not self._stopping and not self._input_done:
                self._input_done = True
                self._input_done_at = time.monotonic()

    async def _receive_loop(self) -> None:
        try:
            while not self._stopping:
                raw = await self._client.recv()
                if self._stopping:
                    break
                self._handle_event(raw)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if not self._stopping and not self._completed:
                self._fatal_error = f"实时连接中断：{type(exc).__name__}: {exc}"
                self._done.set()

    async def _watch_completion(self) -> None:
        try:
            while not self._stopping:
                verdict = self._evaluate_completion()
                if verdict is not None:
                    self._complete(*verdict)
                    return
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            raise

    def _evaluate_completion(self) -> tuple[str, int] | None:
        if self._completed or self._stopping:
            return None
        now = time.monotonic()
        max_turns = self._max_turns

        if self._transcribe_only:
            if max_turns > 0 and self._final_count >= max_turns:
                return ("max_turns", 0)
            if not self._input_done:
                return None
            if self._final_count == 0:
                if now - self._input_done_at >= self._no_speech_grace_s:
                    return ("no_speech", 2)
                return None
            last = max(self._input_done_at, self._last_final_at or 0.0)
            if now - last >= self._settle_s:
                return ("eof", 0)
            return None

        # ---- normal mode (one task at a time, with optional FIFO queue)
        if self._executing or self._task is not None or self._queued:
            # Still working or queued follow-ups remain: never exit early.
            return None
        if max_turns > 0 and len(self._turns) >= max_turns:
            return ("max_turns", 0)
        if not self._input_done:
            return None
        if self._turns:
            last = max(self._input_done_at, self._last_task_done_at or 0.0, self._last_final_at or 0.0)
            if now - last >= self._settle_s:
                return ("eof", 0)
            return None
        if self._final_count == 0:
            if now - self._input_done_at >= self._no_speech_grace_s:
                return ("no_speech", 2)
            return None
        last = max(self._input_done_at, self._last_final_at or 0.0)
        if now - last >= max(self._settle_s, 1.0):
            return ("eof", 0)
        return None

    def _complete(self, reason: str, code: int) -> None:
        if self._completed:
            return
        self._completed = True
        self._completion_reason = reason
        self._exit_code = int(code)
        self._done.set()

    # ------------------------------------------------------------- lifecycle
    async def run(self) -> dict[str, Any]:
        """Connect, stream audio and process transcripts until done/stopped.

        Returns a summary dict; on Ctrl+C (task cancellation) the cleanup still
        runs in ``finally`` and ``CancelledError`` propagates to the caller.
        """
        self._loop = asyncio.get_running_loop()
        self._started_at = time.monotonic()
        self._emit_ui("voice_state", running=True, state="connecting", language=VOICE_UI_LANGUAGE, message="正在连接语音前厅…")
        try:
            await self._client.connect()
            await self._source.start()
        except BaseException as exc:
            if not isinstance(exc, asyncio.CancelledError):
                self._fatal_error = f"语音前厅启动失败：{type(exc).__name__}: {exc}"
                self._emit_ui("voice_state", running=True, state="error", language=VOICE_UI_LANGUAGE, message=self._fatal_error)
            await self._shutdown()
            raise
        self._connected = True
        self._say(self._welcome_line())
        self._emit_ui("voice_state", running=True, state="listening", language=VOICE_UI_LANGUAGE, message="正在听，请说话…")
        self._pump_task = asyncio.create_task(self._audio_pump(), name="luozi-voice-audio")
        self._receiver_task = asyncio.create_task(self._receive_loop(), name="luozi-voice-receive")
        self._watcher_task = asyncio.create_task(self._watch_completion(), name="luozi-voice-watch")
        try:
            await self._done.wait()
        finally:
            await self._shutdown()
        return self.summary()

    async def _shutdown(self) -> None:
        """Idempotent graceful shutdown: stop capture, cancel loops, close WS."""
        if self._shut_down:
            return
        self._shut_down = True
        self._stopping = True
        self._listen_gate.set()
        try:
            self._source.resume()
        except Exception:  # noqa: BLE001
            pass
        try:
            await self._source.stop()
        except Exception:  # noqa: BLE001
            pass
        bg = [t for t in (self._pump_task, self._receiver_task, self._watcher_task) if t is not None]
        for t in bg:
            if not t.done():
                t.cancel()
        if bg:
            await asyncio.gather(*bg, return_exceptions=True)
        self._pump_task = self._receiver_task = self._watcher_task = None
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:  # noqa: BLE001 - includes CancelledError
                pass
        # Stopped / fatal / closed: never execute or keep pending queued tasks.
        if self._queued:
            self._drop_remaining_queue("stopped")
        try:
            await self._client.close()
        except Exception:  # noqa: BLE001
            pass
        summary = self.summary()
        self._emit_ui(
            "voice_state",
            running=False,
            state="exited",
            language=VOICE_UI_LANGUAGE,
            reason=summary.get("reason"),
            exit_code=summary.get("exit_code"),
            message="语音前厅已停止",
        )
        self._emit_ui("voice_exit", running=False, code=summary.get("exit_code"), reason=summary.get("reason"))

    # --------------------------------------------------------------- summary
    def summary(self) -> dict[str, Any]:
        turns = [dict(t) for t in self._turns]
        if self._transcribe_only:
            success = self._final_count > 0 and self._fatal_error is None
        else:
            success = bool(turns) and all(bool(t.get("success")) for t in turns) and self._fatal_error is None
        reason = self._completion_reason
        exit_code = self._exit_code
        if reason is None:
            if self._fatal_error:
                reason = "error"
                exit_code = 1
            elif self._stop_requested:
                reason = "stopped"
                exit_code = 0
            else:
                reason = "unknown"
        if self._fatal_error and not self._completed:
            exit_code = 1
        elapsed = round((time.monotonic() - self._started_at), 2) if self._started_at else 0.0
        return {
            "mode": "transcribe-only" if self._transcribe_only else self._mode,
            "success": bool(success),
            "turns": turns,
            "transcripts": list(self._transcripts),
            # transcribe-only has no task pipeline, so no queue either.
            "queue_enabled": bool(self._queue_enabled) and not self._transcribe_only,
            "queued_tasks": [dict(e) for e in self._queued_events],
            "queue_dropped": list(self._queue_dropped),
            "ignored_while_executing": list(self._ignored),
            "acks": list(self._acks),
            "tool_call_attempts": len(self._tool_call_attempts),
            "reason": reason,
            "exit_code": int(exit_code),
            "fatal_error": self._fatal_error,
            "elapsed_s": elapsed,
            "first_final_s": round(self._first_final_at - self._started_at, 2) if self._first_final_at else None,
            "audio_chunks_sent": self._audio_chunks_sent,
            "audio_seconds_sent": round(self._audio_bytes_sent / 2.0 / MIC_RATE, 2),
            "model": self._plan_model or None,
            "realtime_model": self._realtime_model or None,
            "transcription_model": self._transcript_model or None,
            "source": getattr(self._source, "name", "audio"),
        }


# ===========================================================================
# CLI
# ===========================================================================


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m luozi_v2.voice",
        description="Luozi v2 实时语音前厅：Qwen Realtime 只负责听写，任务交给 v2 Orchestrator（一次执行一个任务；执行中继续监听，把下一任务按 FIFO 排队，当前完成后自动执行；默认不自动关闭应用；Ctrl+C 停止）。",
    )
    p.add_argument("--model", default=None, help="Orchestrator planner 模型（默认取 LUOZI_V2_MODEL / qwen3.8-max；推荐 qwen3.8-flash 更快）")
    p.add_argument("--max-steps", type=int, default=8, help="Orchestrator 单任务最多工具步数（默认 8）")
    p.add_argument("--max-turns", type=int, default=0, help="最多执行几个任务后退出（0=不限；执行中排队也受此上限约束；音频文件模式默认回放完自动退出）")
    p.add_argument("--audio-file", default=None, help="回放 16k（或任意采样率 16-bit PCM）WAV 作为音频流，测试/无麦克风；转写→任务→答案后退出")
    p.add_argument("--text", default=None, help="调试：跳过语音，直接把文本注入同一 Orchestrator 流程（非语音）")
    p.add_argument("--transcribe-only", action="store_true", help="只连接实时前厅并打印转写，不调用 Orchestrator、不操作桌面")
    p.add_argument("--trace-dir", default="", help="Orchestrator/ToolBox trace 目录（默认 <luozi-v2>/eval/out/traces）")
    p.add_argument("--ui-events", default="", help="可选：把语音状态/转写/答案以 JSONL 追加到该文件（供桌面小窗显示；不改变终端输出）")
    p.add_argument("--json", action="store_true", help="结束时在 stdout 额外打印一行 JSON 摘要")
    p.add_argument("--cleanup", action="store_true", help="显式开启自动清理：每任务结束及退出时调用 ToolBox.cleanup() 关闭本实例拥有的应用/浏览器，并向 ToolBox 传 auto_cleanup=True（默认不清理，应用保持打开）")
    p.add_argument("--keep-open", action="store_true", help="兼容旧参数：现在默认即保留应用/不自动清理；仅 --cleanup 时才清理（--cleanup 优先）")
    p.add_argument("--no-queue", action="store_true", help="旧行为：任务执行中暂停监听并忽略新语音（默认执行中继续监听，把下一任务按 FIFO 排队，当前完成后自动执行）")
    p.add_argument("--input-device", default="", help="sounddevice 输入设备名或索引（默认系统默认麦克风）")
    p.add_argument("--block-ms", type=int, default=100, help="音频块时长毫秒（默认 100）")
    p.add_argument("--file-speed", type=float, default=1.0, help="WAV 回放倍速（默认 1.0=实时；0=尽可能快，仅调试）")
    p.add_argument("--tail-silence-ms", type=int, default=1200, help="WAV 末尾追加静音毫秒，帮助 server VAD 收句（默认 1200）")
    p.add_argument("--settle-s", type=float, default=1.2, help="文件回放结束后等待收尾的静默秒数（默认 1.2）")
    p.add_argument("--no-speech-grace-s", type=float, default=10.0, help="文件回放结束后等待转写的最长秒数，超时视为没有语音（默认 10）")
    p.add_argument("--realtime-model", default=REALTIME_MODEL, help=f"实时前厅模型（默认 {REALTIME_MODEL}）")
    p.add_argument("--transcription-model", default=TRANSCRIPTION_MODEL, help=f"输入音频转写模型（默认 {TRANSCRIPTION_MODEL}）")
    p.add_argument("--base-url", default=DEFAULT_BASE, help=f"Qwen Realtime WebSocket base（默认 {DEFAULT_BASE}）")
    p.add_argument("--vad-type", default=None, help=f"VAD 类型：{DEFAULT_VAD_TYPE}（默认，整句收句）/ semantic_vad / semantic_vad_ec（env LUOZI_VOICE_VAD_TYPE）")
    p.add_argument("--vad-silence-ms", type=int, default=None, help=f"VAD 静音收句毫秒（默认 {DEFAULT_VAD_SILENCE_MS}；env LUOZI_VOICE_VAD_SILENCE_MS）")
    p.add_argument("--vad-threshold", type=float, default=None, help="VAD 阈值 0..1（默认 0.2；env LUOZI_VOICE_VAD_THRESHOLD）")
    p.add_argument("--partials", action=argparse.BooleanOptionalAction, default=None, help="显示实时部分转写（默认仅终端 TTY 显示）")
    p.add_argument("--debug", action="store_true", help="出错时打印完整 traceback")
    return p


def _make_orchestrator(
    args: argparse.Namespace,
    *,
    trace_dir: str,
    console: Console,
    factory: Callable[..., Any] | None = None,
    ui_sink: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[Any, Any, str]:
    """Build (orchestrator, toolbox, model) using the existing v2 stack (or an injected factory)."""
    from .llm import model_name

    model = model_name(args.model)
    def on_step(entry: Any) -> None:
        _emit_step(console, entry)
        if ui_sink is not None and isinstance(entry, dict) and entry.get("kind") == "tool":
            _emit_ui_event(
                ui_sink,
                {
                    "type": "voice_step",
                    "turn": entry.get("turn"),
                    "tool": entry.get("tool"),
                    "summary": str(entry.get("summary") or "")[:600],
                    "ok": bool(entry.get("ok")),
                    "verified": bool(entry.get("verified")),
                    "elapsed_s": entry.get("elapsed_s"),
                },
            )

    if factory is not None:
        made = factory(trace_dir=trace_dir, console=console, args=args, on_step=on_step)
        if isinstance(made, tuple):
            orch = made[0]
            toolbox = made[1] if len(made) > 1 else None
        else:
            orch = made
            toolbox = getattr(made, "toolbox", None) or getattr(made, "box", None)
        return orch, toolbox, str(getattr(orch, "model", None) or model)

    from .llm import LLMClient, load_api_key
    from .orchestrator import Orchestrator
    from .planner import Planner
    from .tools import ToolBox

    key = load_api_key()
    if not key:
        raise RuntimeError("未配置 DASHSCOPE_API_KEY（环境变量/Windows 用户环境变量/凭据管理器均未找到）")
    client = LLMClient(api_key=key, model=model, timeout=90.0)
    planner = Planner(client=client, model=model)
    cleanup_opt_in = bool(getattr(args, "cleanup", False))
    # ToolBox gained an ``auto_cleanup`` flag (default False: keep apps open on
    # exit).  Pass it only when the installed ToolBox accepts it so voice.py
    # keeps working with an older tools.py during parallel development.
    toolbox_kwargs: dict[str, Any] = {"trace_dir": trace_dir}
    try:
        import inspect

        params = inspect.signature(ToolBox.__init__).parameters
        accepts_kwargs = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        if "auto_cleanup" in params or accepts_kwargs:
            toolbox_kwargs["auto_cleanup"] = cleanup_opt_in
    except (TypeError, ValueError):
        toolbox_kwargs["auto_cleanup"] = cleanup_opt_in
    try:
        toolbox = ToolBox(**toolbox_kwargs)
    except TypeError:
        # Very old ToolBox without auto_cleanup: retry without it.
        toolbox_kwargs.pop("auto_cleanup", None)
        toolbox = ToolBox(**toolbox_kwargs)
    orch = Orchestrator(toolbox, planner, model=model, max_steps=args.max_steps, trace_dir=trace_dir, on_step=on_step)
    return orch, toolbox, model


def _print_summary(args: argparse.Namespace, console: Console, summary: dict[str, Any]) -> None:
    if getattr(args, "json", False):
        console.line(json.dumps(summary, ensure_ascii=False, default=str))


async def _run_text_mode(args: argparse.Namespace, console: Console, factory: Callable[..., Any] | None, trace_dir: str) -> dict[str, Any]:
    """--text: debug-only direct text injection into the same Orchestrator flow."""
    started = time.monotonic()
    text = str(args.text or "").strip()
    console.line(f"[调试] 文本注入（不经过语音/实时前厅，仅用于验证 Orchestrator 集成）：{text}")
    orchestrator, toolbox, model = _make_orchestrator(args, trace_dir=trace_dir, console=console, factory=factory)
    entry: dict[str, Any] = {
        "turn": 1,
        "transcript": text,
        "success": False,
        "answer": "",
        "steps": 0,
        "elapsed_s": 0.0,
        "trace": None,
        "error": None,
        "need_user": False,
        "model": model,
        "cancelled": False,
        "source": "text",
    }
    t0 = time.monotonic()
    console.line(f"[正在执行] {text}")
    try:
        try:
            result = await call_orchestrator_async(orchestrator, text, prior_turns=[])
        except Exception as exc:  # noqa: BLE001
            entry["error"] = f"{type(exc).__name__}: {exc}"
            entry["elapsed_s"] = round(time.monotonic() - t0, 2)
        else:
            norm = normalize_orchestrator_result(result)
            entry.update(norm)
            entry["elapsed_s"] = norm["elapsed_s"] or round(time.monotonic() - t0, 2)
            if not entry.get("model"):
                entry["model"] = model
        for line in result_lines(entry):
            console.line(line)
    finally:
        if toolbox is not None and bool(getattr(args, "cleanup", False)):
            try:
                res = await asyncio.to_thread(toolbox.cleanup)
                if isinstance(res, dict):
                    data = res.get("data") if isinstance(res.get("data"), dict) else {}
                    closed = data.get("closed") if isinstance(data.get("closed"), list) else []
                    if not res.get("ok", True):
                        console.line(f"[清理] 清理未通过：{res.get('summary') or res.get('error') or res}")
                    elif closed:
                        console.line(f"[清理] {res.get('summary') or '已关闭本任务拥有的窗口'}")
            except Exception as exc:  # noqa: BLE001
                console.line(f"[清理] 自动清理失败：{type(exc).__name__}: {exc}")
    return {
        "mode": "text",
        "success": bool(entry["success"]),
        "turns": [entry],
        "transcripts": [text],
        "queue_enabled": False,
        "queued_tasks": [],
        "queue_dropped": [],
        "ignored_while_executing": [],
        "acks": [],
        "tool_call_attempts": 0,
        "reason": "text",
        "exit_code": 0,
        "fatal_error": None,
        "elapsed_s": round(time.monotonic() - started, 2),
        "first_final_s": None,
        "audio_chunks_sent": 0,
        "audio_seconds_sent": 0.0,
        "model": model,
        "realtime_model": None,
        "transcription_model": None,
        "source": "text",
    }


async def _run_voice_mode(
    args: argparse.Namespace,
    console: Console,
    factory: Callable[..., Any] | None,
    client_factory: Callable[..., Any] | None,
    trace_dir: str,
    ui_sink: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    from .llm import load_api_key, model_name

    orchestrator: Any = None
    toolbox: Any = None
    model = model_name(args.model)
    try:
        # Key is needed for the realtime WS (and for the real orchestrator).
        key = ""
        if client_factory is None:
            key = load_api_key()
            if not key:
                raise RuntimeError("未配置 DASHSCOPE_API_KEY（环境变量/Windows 用户环境变量/凭据管理器均未找到）")
        elif factory is None:
            key = load_api_key()
            if not key:
                raise RuntimeError("未配置 DASHSCOPE_API_KEY（环境变量/Windows 用户环境变量/凭据管理器均未找到）")

        if not args.transcribe_only:
            orchestrator, toolbox, model = _make_orchestrator(args, trace_dir=trace_dir, console=console, factory=factory, ui_sink=ui_sink)

        if client_factory is not None:
            client = client_factory(
                api_key=key or "test-key",
                model=args.realtime_model,
                base_url=args.base_url,
                instructions=VOICE_INSTRUCTIONS,
                transcription_model=args.transcription_model,
                vad_type=args.vad_type,
                vad_silence_ms=args.vad_silence_ms,
                vad_threshold=args.vad_threshold,
            )
        else:
            client = VoiceRealtimeClient(
                key,
                model=args.realtime_model,
                base_url=args.base_url,
                instructions=VOICE_INSTRUCTIONS,
                transcription_model=args.transcription_model,
                vad_type=args.vad_type,
                vad_silence_ms=args.vad_silence_ms,
                vad_threshold=args.vad_threshold,
            )

        if args.audio_file:
            source: Any = WavFileSource(
                args.audio_file,
                block_ms=args.block_ms,
                speed=args.file_speed,
                tail_silence_ms=args.tail_silence_ms,
            )
            mode = "audio-file"
        else:
            source = MicrophoneSource(device=args.input_device or None, block_ms=args.block_ms)
            mode = "voice"

        show_partials = args.partials if args.partials is not None else bool(getattr(console, "tty", False) and console.show_partials)
        desk = VoiceFrontDesk(
            client=client,
            source=source,
            orchestrator=orchestrator,
            console=console,
            transcribe_only=bool(args.transcribe_only),
            max_turns=args.max_turns,
            settle_s=args.settle_s,
            no_speech_grace_s=args.no_speech_grace_s,
            queue_tasks=not bool(getattr(args, "no_queue", False)),
            cleanup_each_turn=bool(args.cleanup),
            toolbox=toolbox,
            show_partials=bool(show_partials),
            event_sink=ui_sink,
            mode=mode,
            plan_model=model if not args.transcribe_only else "",
            realtime_model=args.realtime_model,
            transcript_model=args.transcription_model,
        )
        try:
            summary = await desk.run()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            if args.debug:
                traceback.print_exc()
            summary = desk.summary()
            if not summary.get("fatal_error"):
                summary["fatal_error"] = f"{type(exc).__name__}: {exc}"
                summary["reason"] = "error"
            summary["exit_code"] = 1
    finally:
        if toolbox is not None and bool(getattr(args, "cleanup", False)):
            try:
                await asyncio.to_thread(toolbox.cleanup)
            except Exception:  # noqa: BLE001
                pass

    # Closing lines (after the summary has been computed).
    reason = summary.get("reason")
    if summary.get("fatal_error"):
        console.line(f"[错误] {summary['fatal_error']}")
    if reason == "no_speech":
        console.line("[提示] 没有识别到任何语音指令；未执行任务。")
    elif args.transcribe_only:
        n = len(summary.get("transcripts") or [])
        console.line(f"[完成] 仅转写模式：共转写 {n} 条指令；未调用 Orchestrator，未操作桌面。")
    elif summary.get("turns"):
        console.line(f"[完成] 已处理 {len(summary['turns'])} 个任务（reason={reason}）；本次语音前厅结束。")
    elif reason == "eof":
        console.line("[完成] 音频回放结束，未产生任务。")
    return summary


def main(
    argv: list[str] | None = None,
    *,
    orchestrator_factory: Callable[..., Any] | None = None,
    client_factory: Callable[..., Any] | None = None,
    out: Callable[[str], None] | None = None,
) -> int:
    """CLI entry point.  Returns the process exit code (see module docstring)."""

    parser = build_parser()
    args = parser.parse_args(argv)
    write = out or (lambda s: print(s, flush=True))
    tty = bool(out is None and getattr(sys.stdout, "isatty", lambda: False)())
    console = Console(write=write, tty=tty, show_partials=tty)
    trace_dir = str(args.trace_dir or _DEFAULT_TRACE_DIR)
    ui_sink = make_ui_event_sink(args.ui_events) if getattr(args, "ui_events", "") else None

    if args.text is not None:
        if not str(args.text).strip():
            console.line("[错误] --text 不能为空；若要使用语音请输入 --audio-file <wav> 或不带 --text 启动麦克风。")
            return 2
        if args.audio_file or args.transcribe_only:
            console.line("[错误] --text 不能与 --audio-file / --transcribe-only 同时使用（--text 是调试用的纯文本注入）。")
            return 2
    if args.audio_file and not Path(args.audio_file).is_file():
        console.line(f"[错误] 找不到音频文件：{args.audio_file}")
        return 1
    if args.max_turns < 0:
        console.line("[错误] --max-turns 必须 >= 0")
        return 2

    try:
        if args.text is not None:
            summary = asyncio.run(_run_text_mode(args, console, orchestrator_factory, trace_dir))
        else:
            summary = asyncio.run(_run_voice_mode(args, console, orchestrator_factory, client_factory, trace_dir, ui_sink=ui_sink))
    except KeyboardInterrupt:
        console.line("[停止] 收到 Ctrl+C：已停止采集/关闭实时连接，语音前厅退出。")
        return 130
    except Exception as exc:  # noqa: BLE001 - never dump a traceback unless --debug
        if args.debug:
            traceback.print_exc()
        console.line(f"[错误] {type(exc).__name__}: {exc}")
        return 1

    _print_summary(args, console, summary)
    return int(summary.get("exit_code") or 0)


if __name__ == "__main__":
    raise SystemExit(main())
