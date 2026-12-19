"""Luozi v2 desktop app (pywebview mini window + settings + task queue).

Run from source:
    python -m luozi_v2.app

Build entry (PyInstaller):
    LuoziV2.exe [--self-check --check-out report.json] [--voice ...]

Design:
* frameless, always-on-top 440x700 mini window (WebView2) with a modern
  dark-glass UI in ``luozi_v2/ui/``;
* Python JS API (``window.pywebview.api``) for tasks, polling events,
  settings, API test, voice launcher, window controls;
* one persistent worker thread executes tasks sequentially; new tasks while
  one is running are queued FIFO (same idea as the voice front desk);
* default keeps apps open after tasks (setting ``keep_apps_open``); set it
  false to cleanup owned windows after each task;
* settings in ``%APPDATA%\\LuoziV2\\settings.json``; API key in Windows
  Credential Manager via keyring (service ``Luozi``), never in settings/logs;
* runtime dirs: data under ``%APPDATA%\\LuoziV2``, logs/browser profile/traces
  under ``%LOCALAPPDATA%\\LuoziV2`` (override with LUOZI_V2_DATA_DIR /
  LUOZI_V2_LOCAL_DIR for tests).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

APP_NAME = "落子 Luozi v2"
APP_TITLE = "落子 Luozi v2"
WINDOW_WIDTH = 440
WINDOW_HEIGHT = 700
# Compact "voice mini window" size (logical px; the WebView2 client area is a
# little smaller after window chrome, same as the full 440x700 window).
COMPACT_WIDTH = 440
COMPACT_HEIGHT = 360
VOICE_UI_LANGUAGE = "中文（自动识别）"
VOICE_EVENT_FILENAME = "voice_ui.jsonl"
DEFAULT_MODEL = "qwen3.8-flash"
ALLOWED_MODELS = ["qwen3.8-flash", "qwen3.8-max", "qwen4-max"]
DEFAULT_BASE_URL = "https://maas.qianwenaiapi.com/compatible-mode/v1"


def app_root() -> Path:
    """Project root (source) or bundled resource root (frozen)."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base and Path(base).is_dir():
            return Path(base)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def app_version() -> str:
    for candidate in (app_root() / "VERSION", Path(__file__).resolve().parent.parent / "VERSION"):
        try:
            if candidate.is_file():
                value = candidate.read_text(encoding="utf-8").strip()
                if value:
                    return value
        except Exception:
            pass
    return "0.2.0"


def data_dir() -> Path:
    raw = os.environ.get("LUOZI_V2_DATA_DIR", "").strip()
    if raw:
        return Path(raw)
    base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(base) / "LuoziV2"


def local_dir() -> Path:
    raw = os.environ.get("LUOZI_V2_LOCAL_DIR", "").strip()
    if raw:
        return Path(raw)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "LuoziV2"


def logs_dir() -> Path:
    return local_dir() / "logs"


def traces_dir() -> Path:
    return local_dir() / "traces"


def sandbox_dir() -> Path:
    return data_dir() / "sandbox"


def browser_profile_dir() -> Path:
    return local_dir() / "browser_profile"


def settings_path() -> Path:
    return data_dir() / "settings.json"


def ensure_runtime_dirs() -> None:
    for p in (data_dir(), local_dir(), logs_dir(), traces_dir(), sandbox_dir(), browser_profile_dir()):
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass


def _apply_runtime_env() -> None:
    """Make v2 tools use app-writable dirs (not the install dir)."""
    ensure_runtime_dirs()
    os.environ["LUOZI_V2_SANDBOX"] = str(sandbox_dir())
    os.environ["LUOZI_V2_BROWSER_PROFILE"] = str(browser_profile_dir())


def log(message: str) -> None:
    try:
        logs_dir().mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(logs_dir() / "app.log", "a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {message}\n")
    except Exception:
        pass


def _ensure_std_streams() -> None:
    """In a --windowed PyInstaller GUI process sys.stdout/stderr can be None.

    The build's runtime hook normally attaches a console for --voice /
    --self-check; this is an additional safety net so print()/voice never
    crash with 'NoneType has no attribute write'.
    """
    try:
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        if sys.stdin is None:
            sys.stdin = open(os.devnull, "r", encoding="utf-8")
    except Exception:
        pass


# ===========================================================================
# Settings
# ===========================================================================


class KeyringBackend:
    """Thin keyring wrapper; service 'Luozi' matches llm.load_api_key()."""

    SERVICE = "Luozi"
    ACCOUNT = "DASHSCOPE_API_KEY"

    def get(self) -> str:
        try:
            import keyring

            return str(keyring.get_password(self.SERVICE, self.ACCOUNT) or "").strip()
        except Exception:
            return ""

    def set(self, value: str) -> None:
        import keyring

        keyring.set_password(self.SERVICE, self.ACCOUNT, value)

    def delete(self) -> None:
        try:
            import keyring

            keyring.delete_password(self.SERVICE, self.ACCOUNT)
        except Exception:
            pass


def default_settings() -> dict[str, Any]:
    return {
        "model": DEFAULT_MODEL,
        "base_url": "",
        "keep_apps_open": True,
        "max_steps": 8,
    }


class SettingsStore:
    def __init__(self, path: Path | None = None, keyring_backend: Any = None) -> None:
        self.path = Path(path) if path is not None else settings_path()
        self.keyring = keyring_backend if keyring_backend is not None else KeyringBackend()
        self._lock = threading.RLock()
        self._settings = self._load_file()

    def _load_file(self) -> dict[str, Any]:
        out = default_settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                for key in out:
                    if key in raw:
                        out[key] = raw[key]
        except Exception:
            pass
        return self._sanitize(out, strict=False)

    def _sanitize(self, raw: dict[str, Any], *, strict: bool = True) -> dict[str, Any]:
        out = default_settings()
        model = str(raw.get("model") or out["model"]).strip()
        if model not in ALLOWED_MODELS and strict:
            raise ValueError(f"不支持的模型：{model}（可选：{', '.join(ALLOWED_MODELS)}）")
        out["model"] = model if model else DEFAULT_MODEL
        base = str(raw.get("base_url") or "").strip().rstrip("/")
        if base and not (base.startswith("http://") or base.startswith("https://")):
            if strict:
                raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
            base = ""
        out["base_url"] = base
        out["keep_apps_open"] = bool(raw.get("keep_apps_open", True))
        try:
            steps = int(raw.get("max_steps", 8))
        except (TypeError, ValueError):
            steps = 8
        if not (4 <= steps <= 12):
            if strict:
                raise ValueError("最大工具步数必须在 4–12 之间")
            steps = 8
        out["max_steps"] = steps
        return out

    def get(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._settings)

    def has_api_key(self) -> bool:
        if os.environ.get("DASHSCOPE_API_KEY", "").strip():
            return True
        return bool(self.keyring.get())

    def api_key(self) -> str:
        return (os.environ.get("DASHSCOPE_API_KEY") or "").strip() or self.keyring.get()

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("设置必须是 JSON 对象")
        with self._lock:
            merged = dict(self._settings)
            for key in ("model", "base_url", "keep_apps_open", "max_steps"):
                if key in payload:
                    merged[key] = payload[key]
            cleaned = self._sanitize(merged, strict=True)
            new_key = payload.get("api_key")
            clear = bool(payload.get("clear_api_key", False))
            if clear:
                os.environ.pop("DASHSCOPE_API_KEY", None)
                try:
                    self.keyring.delete()
                except Exception:
                    pass
            elif isinstance(new_key, str) and new_key.strip():
                key = new_key.strip()
                if len(key) < 8 or " " in key:
                    raise ValueError("API Key 格式看起来不正确")
                try:
                    self.keyring.set(key)
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(f"无法保存 API Key 到 Windows 凭据管理器：{exc}") from exc
                os.environ["DASHSCOPE_API_KEY"] = key
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
            self._settings = cleaned
            return dict(cleaned)


# ===========================================================================
# Events + task queue
# ===========================================================================


class EventBus:
    def __init__(self, max_events: int = 1500) -> None:
        self._lock = threading.RLock()
        self._events: list[dict[str, Any]] = []
        self._next_id = 1
        self._max = int(max_events)

    def emit(self, etype: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            event = {"id": self._next_id, "ts": time.time(), "type": str(etype)}
            event.update(fields)
            self._next_id += 1
            self._events.append(event)
            if len(self._events) > self._max:
                self._events = self._events[-self._max :]
            return event

    def after(self, after: int = 0) -> list[dict[str, Any]]:
        try:
            n = int(after)
        except (TypeError, ValueError):
            n = 0
        with self._lock:
            return [dict(e) for e in self._events if int(e["id"]) > n]


class TaskRunner:
    """Sequential task worker: submit -> (queue) -> start -> step* -> answer."""

    def __init__(
        self,
        store: SettingsStore,
        *,
        trace_dir: str | Path | None = None,
        bus: EventBus | None = None,
        orchestrator_factory: Callable[[dict[str, Any], str], Any] | None = None,
    ) -> None:
        self.store = store
        self.bus = bus or EventBus()
        self.trace_dir = str(trace_dir or traces_dir())
        self._factory = orchestrator_factory
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._queue: list[str] = []
        self._current: str | None = None
        self._history: list[dict[str, Any]] = []
        self._worker: threading.Thread | None = None
        self._started = False
        self._stopping = False

    # ---- lifecycle
    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._stopping = False
            self._worker = threading.Thread(target=self._loop, name="luozi-v2-task-worker", daemon=True)
            self._worker.start()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            self._cond.notify_all()

    # ---- API
    def submit(self, task: str) -> dict[str, Any]:
        text = str(task or "").strip()
        if not text:
            return {"ok": False, "queued": False, "position": 0, "message": "请输入任务内容"}
        self.start()
        with self._lock:
            # Treat pending-but-not-yet-picked tasks as busy too: there is a
            # small window between submit() and the worker setting _current.
            pending_before = len(self._queue)
            self._queue.append(text)
            busy = self._current is not None or pending_before > 0
            position = (pending_before + (1 if self._current is not None else 0)) if busy else 0
            self.bus.emit("user", task=text)
            if busy:
                self.bus.emit("queued", task=text, position=position)
                message = f"已排队，当前任务完成后自动执行（前面还有 {position} 个）"
            else:
                message = "已收到，开始执行"
            self._cond.notify_all()
        return {"ok": True, "queued": bool(busy), "position": int(position), "message": message}

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self._current is not None,
                "current_task": self._current,
                "queue_len": len(self._queue),
                "queue": list(self._queue),
                "history_len": len(self._history),
            }

    def history(self, limit: int = 5) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(h) for h in self._history[-max(1, int(limit)) :]]

    def clear_history(self) -> None:
        with self._lock:
            self._history.clear()

    # ---- worker
    def _loop(self) -> None:
        while True:
            with self._lock:
                while not self._queue and not self._stopping:
                    self._cond.wait(timeout=0.5)
                if self._stopping:
                    return
                task = self._queue.pop(0)
                self._current = task
                self.bus.emit("start", task=task)
            try:
                self._execute(task)
            except Exception as exc:  # noqa: BLE001
                log(f"task worker error: {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
                self.bus.emit("answer", task=task, success=False, answer="", steps=0, elapsed_s=0.0, error=f"{type(exc).__name__}: {exc}", trace=None)
            finally:
                with self._lock:
                    self._current = None
                    self._cond.notify_all()

    def _make_orchestrator(self, settings: dict[str, Any], task: str, on_step: Callable[[dict[str, Any]], None]) -> Any:
        if self._factory is not None:
            return self._factory(settings, on_step)
        from .llm import LLMClient, load_api_key
        from .orchestrator import Orchestrator
        from .planner import Planner
        from .tools import ToolBox

        key = self.store.api_key() or load_api_key()
        if not key:
            raise RuntimeError("未配置 API Key，请点击右上角设置填写")
        model = settings["model"]
        client = LLMClient(api_key=key, model=model, base=settings.get("base_url") or None, timeout=90.0)
        planner = Planner(client=client, model=model)
        # keep_apps_open=False -> auto_cleanup only at exit; explicit cleanup after task below.
        toolbox = ToolBox(trace_dir=self.trace_dir)
        return Orchestrator(
            toolbox, planner, model=model, max_steps=int(settings.get("max_steps", 8)),
            trace_dir=self.trace_dir, on_step=on_step,
        )

    def _execute(self, task: str) -> None:
        started = time.monotonic()
        settings = self.store.get()
        step_cb = lambda entry: self._on_step(task, entry)  # noqa: E731
        toolbox_holder: dict[str, Any] = {}
        try:
            orchestrator = self._make_orchestrator(settings, task, step_cb)
            toolbox_holder["toolbox"] = getattr(orchestrator, "toolbox", None) or getattr(orchestrator, "_toolbox", None)
            result = orchestrator.run(task)
            elapsed = round(float(result.get("elapsed_s") or (time.monotonic() - started)), 2)
            entry = {
                "task": task,
                "success": bool(result.get("success")),
                "answer": str(result.get("answer") or ""),
                "steps": int(result.get("steps") or 0),
                "elapsed_s": elapsed,
                "error": result.get("error"),
                "need_user": bool(result.get("need_user")),
                "trace": result.get("trace"),
                "model": result.get("model") or settings["model"],
                "ts": time.time(),
            }
        except Exception as exc:  # noqa: BLE001
            log(f"task failed: {task!r}: {type(exc).__name__}: {exc}")
            entry = {
                "task": task,
                "success": False,
                "answer": "",
                "steps": 0,
                "elapsed_s": round(time.monotonic() - started, 2),
                "error": f"{type(exc).__name__}: {exc}",
                "need_user": False,
                "trace": None,
                "model": settings["model"],
                "ts": time.time(),
            }
        with self._lock:
            self._history.append(dict(entry))
        self.bus.emit("answer", **entry)
        if not settings.get("keep_apps_open", True):
            box = toolbox_holder.get("toolbox")
            if box is not None:
                try:
                    res = box.cleanup()
                    self.bus.emit("cleanup", summary=str((res or {}).get("summary") or "已清理本任务打开的应用"))
                except Exception as exc:  # noqa: BLE001
                    self.bus.emit("cleanup", summary=f"清理失败：{exc}")

    def _on_step(self, task: str, entry: dict[str, Any]) -> None:
        kind = str(entry.get("kind") or "")
        if kind == "tool":
            self.bus.emit(
                "step", task=task, turn=entry.get("turn"), tool=entry.get("tool"),
                summary=str(entry.get("summary") or "")[:800], ok=bool(entry.get("ok")),
                verified=bool(entry.get("verified")), elapsed_s=entry.get("elapsed_s"),
            )
        elif kind in ("planner_error", "llm_error"):
            self.bus.emit("step", task=task, turn=entry.get("turn"), tool=kind, summary=str(entry.get("error") or kind)[:500], ok=False, verified=False, elapsed_s=None)
        elif kind == "ask_user":
            self.bus.emit("step", task=task, turn=entry.get("turn"), tool="ask_user", summary=str(entry.get("question") or "")[:500], ok=True, verified=False, elapsed_s=None)
        elif kind == "finish_rejected":
            self.bus.emit("step", task=task, turn=entry.get("turn"), tool="finish", summary=str(entry.get("reason") or "finish 被证据门控拒绝")[:400], ok=False, verified=False, elapsed_s=None)


# ===========================================================================
# JS API
# ===========================================================================


class AppApi:
    def __init__(
        self,
        store: SettingsStore,
        runner: TaskRunner,
        *,
        window: Any = None,
        voice_event_path: str | Path | None = None,
    ) -> None:
        self.store = store
        self.runner = runner
        # Keep this private: pywebview's js_api introspection walks every public
        # attribute (and would recurse into Window.native / WebView2 COM objects,
        # throwing cross-thread errors and delaying API injection).
        self._window = window
        self._voice_proc: subprocess.Popen[Any] | None = None
        self._voice_event_path = Path(voice_event_path) if voice_event_path is not None else local_dir() / VOICE_EVENT_FILENAME
        self._voice_offset = 0
        self._voice_state = "idle"
        self._voice_exit_emitted = False
        self._voice_lock = threading.RLock()
        self._compact = False
        self._quitting = False
        # Do not replay a previous run's voice session at startup: skip any
        # existing log; voice_start() resets/truncates it for a new session.
        try:
            if self._voice_event_path.is_file():
                self._voice_offset = self._voice_event_path.stat().st_size
        except Exception:
            pass

    # ---- bootstrap / events
    def bootstrap(self, *_args: Any) -> dict[str, Any]:
        self._pump_voice_events()
        s = self.store.get()
        voice_running = self._voice_running()
        return {
            "ok": True,
            "version": app_version(),
            "app_name": APP_NAME,
            "settings": s,
            "has_api_key": self.store.has_api_key(),
            "allowed_models": list(ALLOWED_MODELS),
            "status": self.runner.status(),
            "history": self.runner.history(5),
            "paths": {"data": str(data_dir()), "logs": str(logs_dir()), "traces": str(traces_dir()), "sandbox": str(sandbox_dir())},
            "frozen": bool(getattr(sys, "frozen", False)),
            "compact": bool(self._compact),
            "voice": {
                "running": voice_running,
                "state": self._voice_state if voice_running else "idle",
                "language": VOICE_UI_LANGUAGE,
            },
        }

    def poll_events(self, after: int = 0) -> dict[str, Any]:
        self._pump_voice_events()
        events = self.runner.bus.after(int(after or 0))
        nxt = events[-1]["id"] if events else int(after or 0)
        return {"ok": True, "events": events, "next": nxt, "status": self.runner.status()}

    def run_task(self, task: str) -> dict[str, Any]:
        return self.runner.submit(task)

    def clear_history(self) -> dict[str, Any]:
        self.runner.clear_history()
        return {"ok": True}

    def get_status(self) -> dict[str, Any]:
        return {"ok": True, "status": self.runner.status()}

    # ---- settings
    def save_settings(self, payload: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
        try:
            data = dict(payload or {})
            data.update({k: v for k, v in kwargs.items() if v is not None})
            saved = self.store.save(data)
            return {"ok": True, "settings": saved, "has_api_key": self.store.has_api_key()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "settings": self.store.get(), "has_api_key": self.store.has_api_key()}

    def test_api(self) -> dict[str, Any]:
        import requests

        key = self.store.api_key()
        if not key:
            return {"ok": False, "message": "尚未配置 API Key", "latency_ms": None}
        s = self.store.get()
        base = (s.get("base_url") or os.environ.get("LUOZI_V2_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        t0 = time.perf_counter()
        try:
            resp = requests.get(base + "/models", headers={"Authorization": "Bearer " + key}, timeout=20)
            latency = round((time.perf_counter() - t0) * 1000, 1)
            if resp.status_code == 200:
                return {"ok": True, "message": f"连接成功（HTTP 200，{latency} ms）", "latency_ms": latency}
            return {"ok": False, "message": f"接口返回 HTTP {resp.status_code}：{resp.text[:140]}", "latency_ms": latency}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"连接失败：{type(exc).__name__}: {exc}", "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}

    # ---- voice launcher + realtime voice events for the mini window
    def _voice_running(self) -> bool:
        return self._voice_proc is not None and self._voice_proc.poll() is None

    def _reset_voice_ui_log(self) -> None:
        try:
            self._voice_event_path.parent.mkdir(parents=True, exist_ok=True)
            self._voice_event_path.write_text("", encoding="utf-8")
        except Exception:
            pass
        self._voice_offset = 0
        self._voice_exit_emitted = False

    def _pump_voice_events(self) -> None:
        """Tail the voice process JSONL event file into the app event bus.

        The voice front desk still runs in its own console process, but emits
        structured voice_state / voice_partial / voice_final / voice_task_start
        / voice_step / voice_queued / voice_answer / voice_exit lines via
        ``--ui-events``.  The desktop window turns those into the visible voice
        transcript (full window voice strip and compact mini window).
        """
        with self._voice_lock:
            path = self._voice_event_path
            try:
                if path.is_file():
                    size = path.stat().st_size
                    if size < self._voice_offset:
                        self._voice_offset = 0
                    if size > self._voice_offset:
                        with open(path, "rb") as fh:
                            fh.seek(self._voice_offset)
                            data = fh.read()
                        last_nl = data.rfind(b"\n")
                        if last_nl >= 0:
                            chunk = data[: last_nl + 1]
                            self._voice_offset += last_nl + 1
                            for raw in chunk.splitlines():
                                raw = raw.strip()
                                if not raw:
                                    continue
                                try:
                                    ev = json.loads(raw.decode("utf-8", "replace"))
                                except Exception:
                                    continue
                                if not isinstance(ev, dict):
                                    continue
                                etype = str(ev.pop("type", "") or "")
                                if not etype.startswith("voice_"):
                                    continue
                                ev.pop("ts", None)
                                state = str(ev.get("state") or "")
                                if etype == "voice_state" and state:
                                    self._voice_state = state
                                if etype == "voice_exit":
                                    self._voice_exit_emitted = True
                                    self._voice_state = "exited"
                                self.runner.bus.emit(etype, **ev)
            except Exception as exc:  # noqa: BLE001
                log(f"voice event pump failed: {type(exc).__name__}: {exc}")
            proc = self._voice_proc
            if proc is not None and proc.poll() is not None:
                code = proc.returncode
                self._voice_proc = None
                self._voice_state = "exited"
                if not self._voice_exit_emitted:
                    self._voice_exit_emitted = True
                    self.runner.bus.emit("voice_exit", running=False, code=code)
                    self.runner.bus.emit(
                        "voice_state", running=False, state="exited", language=VOICE_UI_LANGUAGE,
                        message="语音前厅已停止", exit_code=code,
                    )

    def voice_start(self, *_args: Any) -> dict[str, Any]:
        try:
            with self._voice_lock:
                if self._voice_running():
                    return {
                        "ok": True, "already_running": True, "running": True, "language": VOICE_UI_LANGUAGE,
                        "message": "语音前厅已在运行（独立窗口）",
                    }
                s = self.store.get()
                env = os.environ.copy()
                env["PYTHONIOENCODING"] = "utf-8"
                env["PYTHONUTF8"] = "1"
                env["LUOZI_V2_BASE_URL"] = s.get("base_url") or os.environ.get("LUOZI_V2_BASE_URL", "")
                env["LUOZI_V2_SANDBOX"] = str(sandbox_dir())
                env["LUOZI_V2_BROWSER_PROFILE"] = str(browser_profile_dir())
                root = app_root()
                self._reset_voice_ui_log()
                ui_args = ["--ui-events", str(self._voice_event_path)]
                if getattr(sys, "frozen", False):
                    cmd = [sys.executable, "--voice", "--model", s["model"], "--trace-dir", str(traces_dir()), *ui_args]
                    cwd = str(Path(sys.executable).resolve().parent)
                else:
                    cmd = [sys.executable, "-m", "luozi_v2.voice", "--model", s["model"], "--trace-dir", str(traces_dir()), *ui_args]
                    cwd = str(root)
                flags = 0
                if os.name == "nt":
                    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
                self._voice_proc = subprocess.Popen(cmd, cwd=cwd, env=env, creationflags=flags)
                self._voice_state = "connecting"
            self.runner.bus.emit(
                "voice_state", running=True, state="connecting", language=VOICE_UI_LANGUAGE,
                message="正在启动语音前厅…",
            )
            return {
                "ok": True, "already_running": False, "running": True, "language": VOICE_UI_LANGUAGE,
                "message": "语音前厅已启动（独立窗口）；按 Ctrl+C 停止",
            }
        except Exception as exc:  # noqa: BLE001
            self._voice_state = "idle"
            msg = f"启动语音前厅失败：{type(exc).__name__}: {exc}"
            self.runner.bus.emit("voice_state", running=False, state="error", language=VOICE_UI_LANGUAGE, message=msg)
            return {"ok": False, "running": False, "language": VOICE_UI_LANGUAGE, "message": msg}

    # ---- compact mini window (voice-first)
    def set_compact(self, compact: bool = True, *_args: Any) -> dict[str, Any]:
        if isinstance(compact, str):
            flag = compact.strip().lower() in ("1", "true", "yes", "on")
        else:
            flag = bool(compact)
        width, height = (COMPACT_WIDTH, COMPACT_HEIGHT) if flag else (WINDOW_WIDTH, WINDOW_HEIGHT)
        try:
            if self._window is not None:
                self._window.resize(int(width), int(height))
            self._compact = flag
            return {"ok": True, "compact": flag, "width": int(width), "height": int(height)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc), "compact": bool(self._compact)}

    # ---- window controls
    def minimize(self, *_args: Any) -> dict[str, Any]:
        try:
            if self._window is not None:
                self._window.minimize()
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def hide_window(self, *_args: Any) -> dict[str, Any]:
        try:
            if self._window is not None:
                self._window.hide()
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def show_window(self, *_args: Any) -> dict[str, Any]:
        try:
            if self._window is not None:
                self._window.show()
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def open_data_dir(self, *_args: Any) -> dict[str, Any]:
        try:
            os.startfile(str(data_dir()))  # type: ignore[attr-defined]
            return {"ok": True, "path": str(data_dir())}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def quit_app(self, *_args: Any) -> dict[str, Any]:
        try:
            self._quitting = True
            self.runner.stop()
            if self._voice_proc is not None and self._voice_proc.poll() is None:
                # Do not kill a voice task; only the window is closing.  User can Ctrl+C it.
                pass
            if self._window is not None:
                self._window.destroy()
            return {"ok": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}


# ===========================================================================
# Tray + GUI
# ===========================================================================


def _tray_image() -> Any:
    from PIL import Image, ImageDraw

    for candidate in (app_root() / "assets" / "v2" / "luozi-v2.png", Path(__file__).resolve().parent.parent / "assets" / "v2" / "luozi-v2.png"):
        try:
            if candidate.is_file():
                return Image.open(candidate).convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:
            pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, 60, 60), fill=(86, 96, 240, 255))
    d.ellipse((18, 16, 46, 44), fill=(86, 232, 220, 255))
    return img


def _start_tray(api: AppApi, on_show: Callable[[], None], on_quit: Callable[[], None]) -> Any:
    try:
        import pystray

        def _show(icon: Any, item: Any) -> None:
            try:
                api.show_window()
                if api._window is not None:
                    api._window.restore()
            except Exception:
                pass

        def _voice(icon: Any, item: Any) -> None:
            try:
                api.voice_start()
            except Exception:
                pass

        def _quit(icon: Any, item: Any) -> None:
            try:
                icon.stop()
            except Exception:
                pass
            on_quit()

        menu = pystray.Menu(
            pystray.MenuItem("打开落子小窗", _show, default=True),
            pystray.MenuItem("启动语音前厅", _voice),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", _quit),
        )
        icon = pystray.Icon("LuoziV2", _tray_image(), APP_NAME, menu)
        threading.Thread(target=icon.run, name="luozi-v2-tray", daemon=True).start()
        return icon
    except Exception as exc:  # noqa: BLE001
        log(f"tray unavailable: {type(exc).__name__}: {exc}")
        return None


def _acquire_single_instance() -> Any:
    """Return a mutex handle if we're the first instance, else None."""
    if os.name != "nt":
        return object()
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, "Local\\LuoziV2.SingleInstance")
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return None
        return handle
    except Exception:
        return object()


def _focus_existing_window() -> None:
    try:
        from . import _winhelp as W

        win = W.find_window(APP_TITLE)
        if win is not None:
            W.focus_window(int(win["hwnd"]), 2.0)
    except Exception:
        pass


def run_gui(*, no_tray: bool = False, debug: bool = False) -> int:
    import webview

    _apply_runtime_env()
    log(f"starting GUI version={app_version()} frozen={getattr(sys, 'frozen', False)}")
    store = SettingsStore()
    runner = TaskRunner(store, trace_dir=traces_dir())
    ui_dir = app_root() / "luozi_v2" / "ui"
    if not (ui_dir / "index.html").is_file():
        ui_dir = Path(__file__).resolve().parent / "ui"
    index = ui_dir / "index.html"
    if not index.is_file():
        raise RuntimeError(f"找不到界面文件：{index}")

    api = AppApi(store, runner)
    window = webview.create_window(
        APP_TITLE,
        # Local file path (not a file:// URI): with webview.start(http_server=True)
        # pywebview serves the UI folder and injects the js_api endpoint.  A
        # plain file:// page has js_api_endpoint=None in pywebview 6, which
        # made window.pywebview.api unavailable ("当前后端未提供接口").
        url=str(index.resolve()),
        js_api=api,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        frameless=True,
        easy_drag=False,
        draggable=True,
        on_top=True,
        resizable=False,
        background_color="#070B1A",
        text_select=False,
    )
    api._window = window

    def _on_closing() -> bool:
        if api._quitting:
            return True
        try:
            window.hide()
        except Exception:
            return True
        return False

    try:
        window.events.closing += _on_closing
    except Exception:
        pass

    tray_holder: dict[str, Any] = {"icon": None}

    def _quit_from_tray() -> None:
        try:
            api._quitting = True
            window.destroy()
        except Exception:
            pass
        runner.stop()

    def _show_from_tray() -> None:
        try:
            window.show()
            window.restore()
        except Exception:
            pass

    if not no_tray:
        tray_holder["icon"] = _start_tray(api, _show_from_tray, _quit_from_tray)
    try:
        webview.start(debug=bool(debug), http_server=True)
    finally:
        runner.stop()
        icon = tray_holder.get("icon")
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass
        log("GUI exited")
    return 0


# ===========================================================================
# Self-check (for build / packaged verification)
# ===========================================================================


def self_check(out_path: str | None = None) -> int:
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    def add(name: str, ok: bool, detail: Any = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)[:400]})

    _apply_runtime_env()
    add("version", bool(app_version()), app_version())
    root = app_root()
    ui_dir = root / "luozi_v2" / "ui"
    if not (ui_dir / "index.html").is_file():
        ui_dir = Path(__file__).resolve().parent / "ui"
    for fname in ("index.html", "app.css", "app.js"):
        add(f"ui:{fname}", (ui_dir / fname).is_file(), str(ui_dir / fname))

    for mod in ("webview", "pystray", "keyring", "PIL", "mss", "playwright", "uiautomation", "comtypes", "websockets", "sounddevice"):
        try:
            __import__(mod)
            add(f"import:{mod}", True)
        except Exception as exc:  # noqa: BLE001
            add(f"import:{mod}", False, f"{type(exc).__name__}: {exc}")
    for mod in ("luozi_v2.llm", "luozi_v2.orchestrator", "luozi_v2.planner", "luozi_v2.tools", "luozi_v2.browser_tools", "luozi_v2.voice", "luozi_v2.window_vision", "luozi_v2.app_launcher"):
        try:
            __import__(mod)
            add(f"v2:{mod}", True)
        except Exception as exc:  # noqa: BLE001
            add(f"v2:{mod}", False, f"{type(exc).__name__}: {exc}")

    # runtime dirs + sandbox writability
    try:
        test = sandbox_dir() / f".selfcheck-{os.getpid()}.tmp"
        sandbox_dir().mkdir(parents=True, exist_ok=True)
        test.write_text("ok", encoding="utf-8")
        ok = test.read_text(encoding="utf-8") == "ok"
        test.unlink(missing_ok=True)
        add("sandbox_writable", ok, str(sandbox_dir()))
    except Exception as exc:  # noqa: BLE001
        add("sandbox_writable", False, f"{type(exc).__name__}: {exc}")
    try:
        logs_dir().mkdir(parents=True, exist_ok=True)
        probe = logs_dir() / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        add("logs_writable", True, str(logs_dir()))
    except Exception as exc:  # noqa: BLE001
        add("logs_writable", False, f"{type(exc).__name__}: {exc}")

    # settings store roundtrip (temp path; never touch user's real settings)
    try:
        import tempfile

        class _MemKeyring:
            def __init__(self) -> None:
                self.v = ""
            def get(self) -> str:
                return self.v
            def set(self, value: str) -> None:
                self.v = value
            def delete(self) -> None:
                self.v = ""

        with tempfile.TemporaryDirectory(prefix="luozi_v2_sc_") as td:
            kr = _MemKeyring()
            st = SettingsStore(Path(td) / "settings.json", keyring_backend=kr)
            st.save({"model": "qwen3.8-flash", "keep_apps_open": True, "max_steps": 8})
            again = SettingsStore(Path(td) / "settings.json", keyring_backend=kr).get()
            add("settings_roundtrip", again.get("model") == "qwen3.8-flash" and again.get("keep_apps_open") is True, json.dumps(again, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        add("settings_roundtrip", False, f"{type(exc).__name__}: {exc}")
    try:
        store = SettingsStore()
        add("settings_load", True, f"model={store.get().get('model')} keep_open={store.get().get('keep_apps_open')}")
        add("api_key_present", True, "configured" if store.has_api_key() else "not configured")
        if not store.has_api_key():
            warnings.append("未配置 DASHSCOPE_API_KEY；应用可打开，但任务执行/测试连接前需在设置中填写。")
    except Exception as exc:  # noqa: BLE001
        add("settings_load", False, f"{type(exc).__name__}: {exc}")

    # pipeline smoke without real desktop/network: fake orchestrator + queue events
    try:
        import tempfile

        class _FakeOrch:
            def __init__(self, settings: dict[str, Any], on_step: Callable[[dict[str, Any]], None]) -> None:
                self.on_step = on_step
            def run(self, task: str) -> dict[str, Any]:
                self.on_step({"kind": "tool", "turn": 1, "tool": "fake_tool", "summary": "fake step", "ok": True, "verified": True, "elapsed_s": 0.01})
                return {"success": True, "answer": f"echo:{task}", "steps": 1, "elapsed_s": 0.02, "error": None, "trace": None, "model": "fake"}

        with tempfile.TemporaryDirectory(prefix="luozi_v2_scq_") as td:
            st = SettingsStore(Path(td) / "settings.json", keyring_backend=type("K", (), {"get": lambda self: "", "set": lambda self, v: None, "delete": lambda self: None})())
            bus = EventBus()
            tr = TaskRunner(st, bus=bus, orchestrator_factory=lambda settings, on_step: _FakeOrch(settings, on_step))
            r = tr.submit("selftest task")
            deadline = time.time() + 5
            answer = None
            while time.time() < deadline:
                evs = bus.after(0)
                answer = next((e for e in evs if e.get("type") == "answer"), None)
                if answer:
                    break
                time.sleep(0.05)
            tr.stop()
            add("queue_smoke", bool(r.get("ok") and answer and answer.get("answer") == "echo:selftest task"), json.dumps(answer, ensure_ascii=False)[:300] if answer else "no answer event")
    except Exception as exc:  # noqa: BLE001
        add("queue_smoke", False, f"{type(exc).__name__}: {exc}")

    ok = all(c["ok"] for c in checks)
    report = {
        "ok": bool(ok),
        "app": APP_NAME,
        "version": app_version(),
        "frozen": bool(getattr(sys, "frozen", False)),
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "cwd": os.getcwd(),
        "data_dir": str(data_dir()),
        "local_dir": str(local_dir()),
        "checks": checks,
        "warnings": warnings,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "ok_count": sum(1 for c in checks if c["ok"]),
        "fail_count": sum(1 for c in checks if not c["ok"]),
    }
    if out_path:
        try:
            p = Path(out_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print(f"self-check: cannot write {out_path}: {exc}", file=sys.stderr)
    print(json.dumps(report, ensure_ascii=False))
    return 0 if ok else 1


# ===========================================================================
# CLI entry
# ===========================================================================


def _run_voice_from_app(argv: list[str]) -> int:
    """--voice: delegate to the existing realtime voice front desk CLI."""
    _apply_runtime_env()
    from .voice import main as voice_main

    args = list(argv)
    if "--model" not in args:
        try:
            args = ["--model", SettingsStore().get()["model"]] + args
        except Exception:
            pass
    try:
        return int(voice_main(args))
    except KeyboardInterrupt:
        return 130


def main(argv: list[str] | None = None) -> int:
    _ensure_std_streams()
    raw = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="luozi-v2", description="落子 Luozi v2 桌面应用")
    parser.add_argument("--self-check", action="store_true", help="无窗口自检（构建/打包验证）")
    parser.add_argument("--check-out", default="", help="自检 JSON 报告输出路径")
    parser.add_argument("--no-tray", action="store_true", help="不创建托盘图标（调试）")
    parser.add_argument("--debug", action="store_true", help="打开 WebView 调试")
    parser.add_argument("--version", action="store_true", help="显示版本")
    parser.add_argument("--voice", nargs=argparse.REMAINDER, default=None, help="转交实时语音前厅参数（如 --voice --model qwen3.8-flash）")
    args = parser.parse_args(raw)

    if args.voice is not None:
        return _run_voice_from_app(args.voice)
    if args.version:
        print(app_version())
        return 0
    if args.self_check:
        return self_check(args.check_out or None)

    # GUI: single instance
    mutex = _acquire_single_instance()
    if mutex is None:
        _focus_existing_window()
        try:
            ctypes.windll.user32.MessageBoxW(None, "落子 Luozi v2 已经在运行。", APP_NAME, 0x40)
        except Exception:
            pass
        return 0
    try:
        return run_gui(no_tray=bool(args.no_tray), debug=bool(args.debug))
    except Exception as exc:  # noqa: BLE001
        log(f"fatal: {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        try:
            ctypes.windll.user32.MessageBoxW(None, f"落子 v2 启动失败：{exc}\n\n日志：{logs_dir() / 'app.log'}", APP_NAME, 0x10)
        except Exception:
            print(f"Luozi v2 failed to start: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
