# -*- coding: utf-8 -*-
"""Luozi v2 evaluation runner: live task execution + independent validation.

Usage (from anywhere; default paths target this workspace)::

    D:\\APP\\deepseek\\许愿池\\luozi\\.venv\\Scripts\\python.exe luozi-v2\\eval\\run_eval.py ^
        --models qwen3.8-max,qwen3.8-flash --tasks all --repeats 1 --timeout 120

The runner:
1. records the global baseline (existing user windows such as DSH / Notepad);
2. for each model x task x repeat:
   * closes only *test* calculator/explorer windows that are not in the
     baseline (never baseline windows, never explorer.exe shell/DSH/Notepad);
   * prepares a safe explorer fixture for ``get_foreground``;
   * snapshots windows + protected file trees (names/size/mtime_ns/sha256);
   * runs ``python -m luozi_v2.cli --task ... --model ... --trace-dir ... --json``
     with cwd=``luozi-v2`` and a hard timeout; parses the last stdout JSON line;
   * snapshots again, reads optional CalculatorResults UIA text, loads trace;
   * calls the pure independent validator in ``validator.py``;
   * cleans up calculator/explorer test windows it can safely close;
3. writes ``report-<timestamp>.json`` + ``report-<timestamp>.md`` and prints a
   comparison table per model.

Exit codes: 0 when the evaluation ran and the report was written (even if
some tasks failed); 2 for configuration/harness errors; 1 with
``--strict-exit`` if any run failed.

Never modifies APPDATA, never starts the old Luozi, never edits ``_work``.
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as _dt
import hashlib
import json
import os
import platform
import re
import socket
import statistics
import subprocess
import sys
import time
import traceback
import unicodedata
from pathlib import Path
from typing import Any, Iterable

EVAL_DIR = Path(__file__).resolve().parent
V2_DIR_DEFAULT = EVAL_DIR.parent
OLD_VENV_PYTHON = r"D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe"
WORK_DIR = r"D:\APP\deepseek\许愿池\_work"

if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

import validator as V  # noqa: E402  (local module next to run_eval.py)

IS_WINDOWS = os.name == "nt"
if IS_WINDOWS:
    from ctypes import wintypes
else:  # pragma: no cover - offline tests run on Windows in this workspace
    wintypes = None  # type: ignore[assignment]

_CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
WM_CLOSE = 0x0010
REQUIRED_TASK_IDS = [
    "calc_12_34", "calc_25_4_10", "calc_two_results", "calc_div",
    "calc_and_close", "calc_multi_close", "explorer_py", "explorer_nested",
    "list_only_py", "explorer_and_close", "calc_then_explorer", "get_foreground",
]

_SECRET_RE = re.compile(r"sk-[A-Za-z0-9_\-]{10,}")


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def redact(text: Any) -> str:
    """Never persist API-key-looking strings into reports/log tails."""
    return _SECRET_RE.sub("sk-***", str(text if text is not None else ""))


def safe_name(text: Any) -> str:
    s = re.sub(r"[^A-Za-z0-9_.\-]+", "_", str(text or ""))
    return s.strip("._") or "x"


def _dwidth(text: Any) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(text))


def _pad(text: Any, width: int) -> str:
    s = str(text)
    return s + " " * max(0, width - _dwidth(s))


def _truncate(text: Any, width: int = 36) -> str:
    s = str(text if text is not None else "").replace("\n", " ").replace("\r", " ")
    if _dwidth(s) <= width:
        return s
    out = ""
    for ch in s:
        if _dwidth(out + ch) > width - 2:
            break
        out += ch
    return out + "…"


def _load_tasks_file(path: str | Path | None = None) -> dict:
    p = Path(path) if path else (EVAL_DIR / "tasks.json")
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("tasks.json 顶层必须是 object")
    return data


def validate_tasks_data(data: dict, min_tasks: int = 12) -> list[str]:
    """Structural validation of tasks.json; returns list of error strings."""
    errors: list[str] = []
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list):
        return ["tasks.json 缺少 tasks 数组"]
    if len(tasks) < min_tasks:
        errors.append(f"任务数 {len(tasks)} < {min_tasks}")
    ids = [t.get("id") for t in tasks if isinstance(t, dict)]
    if len(ids) != len(set(ids)):
        errors.append(f"任务 id 重复: {ids}")
    for req in REQUIRED_TASK_IDS:
        if req not in ids:
            errors.append(f"缺少必需任务 id: {req}")
    for t in tasks:
        if not isinstance(t, dict):
            errors.append("tasks 中存在非 object 项")
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or not tid.strip():
            errors.append(f"任务缺少 id: {t!r:.80}")
            continue
        if not isinstance(t.get("instruction"), str) or not t["instruction"].strip():
            errors.append(f"{tid}: instruction 为空")
        exp = t.get("expect")
        if not isinstance(exp, dict):
            errors.append(f"{tid}: expect 必须是 object")
            continue
        nums = exp.get("numbers", [])
        if not isinstance(nums, list):
            errors.append(f"{tid}: expect.numbers 必须是 list")
        for n in nums if isinstance(nums, list) else []:
            if isinstance(n, bool) or not isinstance(n, (int, float)):
                errors.append(f"{tid}: expect.numbers 含非数字 {n!r}")
        allowed = exp.get("allowed_new_apps", [])
        if not isinstance(allowed, list) or any(a not in ("calculator", "explorer") for a in allowed):
            errors.append(f"{tid}: allowed_new_apps 只能含 calculator/explorer，得到 {allowed!r}")
        wa = exp.get("windows_after", {})
        if not isinstance(wa, dict):
            errors.append(f"{tid}: windows_after 必须是 object")
        else:
            for key, val in wa.items():
                if key not in ("calculator", "explorer"):
                    errors.append(f"{tid}: windows_after 未知 key {key!r}")
                if val not in ("present", "absent", "any"):
                    errors.append(f"{tid}: windows_after.{key}={val!r} 非法")
        fcfg = exp.get("files")
        if fcfg is not None:
            if not isinstance(fcfg, dict) or not fcfg.get("dir"):
                errors.append(f"{tid}: expect.files.dir 缺失")
            else:
                exts = fcfg.get("extensions")
                if exts is not None and (not isinstance(exts, list) or any(not str(e).startswith(".") for e in exts)):
                    errors.append(f"{tid}: expect.files.extensions 非法: {exts!r}")
                if not fcfg.get("dir") or not os.path.isabs(str(fcfg.get("dir"))):
                    errors.append(f"{tid}: expect.files.dir 必须是绝对路径: {fcfg.get('dir')!r}")
        if exp.get("foreground"):
            fx = t.get("fixture")
            if not isinstance(fx, dict) or fx.get("type") != "explorer" or not fx.get("path"):
                errors.append(f"{tid}: foreground 任务需要安全的 explorer fixture")
            elif not os.path.isdir(str(fx.get("path"))):
                # Missing fixture is a live environment problem, not a schema error; warn via error string.
                errors.append(f"{tid}: fixture 目录不存在: {fx.get('path')!r}")
        cd = exp.get("calc_display")
        if cd is not None and (isinstance(cd, bool) or not isinstance(cd, (int, float))):
            errors.append(f"{tid}: expect.calc_display 必须是数字或 null")
    return errors


def select_tasks(tasks: Iterable[dict], spec: Any) -> list[dict]:
    """Filter tasks by ``all`` / comma-separated ids, preserving spec order."""
    all_tasks = [t for t in tasks if isinstance(t, dict)]
    text = str(spec if spec is not None else "all").strip()
    if not text or text.lower() in ("all", "*"):
        return all_tasks
    wanted = [x.strip() for x in re.split(r"[,\s]+", text) if x.strip()]
    by_id = {t.get("id"): t for t in all_tasks}
    unknown = [w for w in wanted if w not in by_id]
    if unknown:
        raise ValueError(f"未知任务 id: {unknown}；可选: {sorted(by_id)}")
    out: list[dict] = []
    seen: set[str] = set()
    for w in wanted:
        if w in seen:
            continue
        seen.add(w)
        out.append(by_id[w])
    return out


def resolve_models(args_or_model: Any, default: str = "qwen3.8-max") -> list[str]:
    """Merge --model and --models (comma/semicolon separated), de-duplicated."""
    if isinstance(args_or_model, str):
        raw = [args_or_model]
    elif isinstance(args_or_model, dict):
        raw = [args_or_model.get("model"), args_or_model.get("models")]
    else:
        raw = [getattr(args_or_model, "model", None), getattr(args_or_model, "models", None)]
    out: list[str] = []
    for v in raw:
        if not v:
            continue
        for m in re.split(r"[,;]", str(v)):
            m = m.strip()
            if m and m not in out:
                out.append(m)
    return out or [default]


def _rate(n: int, d: int) -> float:
    return round(n / d, 4) if d else 0.0


# ---------------------------------------------------------------------------
# Win32 window helpers (live only; never used by offline unit tests)
# ---------------------------------------------------------------------------

def _user32():
    if not IS_WINDOWS:
        return None
    u = ctypes.windll.user32
    try:
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.BringWindowToTop.argtypes = [wintypes.HWND]
        u.SetFocus.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    except Exception:
        pass
    return u


def _exe_for_pid(pid: int) -> str:
    if not IS_WINDOWS:
        return ""
    k = ctypes.windll.kernel32
    h = None
    try:
        h = k.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    except Exception:
        return ""
    finally:
        if h:
            try:
                k.CloseHandle(h)
            except Exception:
                pass


def _is_cloaked(hwnd: int) -> bool:
    """Exclude UWP windows suspended on another virtual desktop / cloaked."""
    if not IS_WINDOWS:
        return False
    try:
        dwm = ctypes.windll.dwmapi
        cloaked = wintypes.DWORD(0)
        hr = dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))  # DWMWA_CLOAKED
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def enum_windows() -> list[dict]:
    """All visible, non-cloaked, titled top-level windows (raw dicts)."""
    if not IS_WINDOWS:
        return []
    u = _user32()
    res: list[dict] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, lparam):
        try:
            if not u.IsWindowVisible(hwnd):
                return True
            n = u.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            if _is_cloaked(int(hwnd)):
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            cls = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(hwnd, cls, 256)
            res.append(
                {
                    "hwnd": int(hwnd),
                    "title": title,
                    "pid": int(pid.value),
                    "class": cls.value.strip(),
                    "exe": _exe_for_pid(int(pid.value)),
                }
            )
        except Exception:
            pass
        return True

    u.EnumWindows(_cb, 0)
    res.sort(key=lambda w: w["hwnd"])
    return res


def get_foreground_raw(windows: list[dict] | None = None) -> dict | None:
    if not IS_WINDOWS:
        return None
    u = _user32()
    try:
        h = int(u.GetForegroundWindow())
    except Exception:
        return None
    if not h:
        return None
    wins = windows if windows is not None else enum_windows()
    for w in wins:
        if int(w["hwnd"]) == h:
            return w
    # Foreground can be an empty-title/tool window not in the enumeration.
    n = u.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, buf, n + 1)
    pid = wintypes.DWORD(0)
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    cls = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(h, cls, 256)
    return {"hwnd": h, "title": buf.value.strip(), "pid": int(pid.value), "class": cls.value.strip(), "exe": _exe_for_pid(int(pid.value))}


def set_foreground(hwnd: int) -> bool:
    """Best-effort bring a window to foreground (AttachThreadInput trick)."""
    if not IS_WINDOWS:
        return False
    u = _user32()
    k = ctypes.windll.kernel32
    try:
        fg = u.GetForegroundWindow()
        cur = k.GetCurrentThreadId()
        fg_tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = False
        if fg_tid and fg_tid != cur:
            attached = bool(u.AttachThreadInput(cur, fg_tid, True))
        try:
            u.ShowWindow(hwnd, 9)  # SW_RESTORE
            u.BringWindowToTop(hwnd)
            u.SetForegroundWindow(hwnd)
            u.SetFocus(hwnd)
        finally:
            if attached:
                u.AttachThreadInput(cur, fg_tid, False)
        return True
    except Exception:
        return False


def post_wm_close(hwnds: Iterable[int]) -> None:
    if not IS_WINDOWS:
        return
    u = _user32()
    for h in hwnds:
        try:
            u.PostMessageW(int(h), WM_CLOSE, 0, 0)
        except Exception:
            pass


def _force_kill_calculator() -> None:
    """Last resort for a residual *test* calculator window (never explorer.exe)."""
    for image in ("CalculatorApp.exe", "Calculator.exe"):
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/IM", image],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10, creationflags=_CREATE_NO_WINDOW,
            )
        except Exception:
            pass


def close_test_windows(
    baseline_windows: Iterable[dict],
    *,
    kinds: Iterable[str] = ("calculator", "explorer"),
    wait_s: float = 5.0,
    allow_force_calc: bool = True,
) -> dict:
    """Close ONLY calculator / explorer windows that are NOT baseline windows.

    * baseline hwnds (user's DSH, Notepad, any pre-existing explorer/calc) are
      never closed or killed;
    * explorer.exe shell processes are never killed (only WM_CLOSE to new
      CabinetWClass windows);
    * residual calculator windows may be force-killed via taskkill only when
      there is NO baseline calculator window at all.
    """
    kinds = tuple(kinds)
    baseline = [w for w in baseline_windows or [] if isinstance(w, dict)]
    base = {int(w["hwnd"]) for w in baseline if w.get("hwnd") is not None}
    base_calc = {int(w["hwnd"]) for w in baseline if w.get("hwnd") is not None and V.classify_window(w) == "calculator"}
    attempted: dict[int, dict] = {}
    force_used = False

    def _targets() -> list[dict]:
        return [
            w for w in enum_windows()
            if int(w["hwnd"]) not in base and V.classify_window(w) in kinds
        ]

    rounds = 3
    for i in range(rounds):
        targets = _targets()
        if not targets:
            break
        for w in targets:
            attempted.setdefault(int(w["hwnd"]), {"hwnd": int(w["hwnd"]), "title": w["title"], "app": V.classify_window(w)})
        post_wm_close([w["hwnd"] for w in targets])
        deadline = time.monotonic() + (2.0 if i < rounds - 1 else 1.2)
        while time.monotonic() < deadline:
            if not _targets():
                break
            time.sleep(0.2)
        if i == rounds - 1 and allow_force_calc and not base_calc:
            still_calc = [w for w in _targets() if V.classify_window(w) == "calculator"]
            if still_calc:
                force_used = True
                _force_kill_calculator()
                time.sleep(0.6)
    residual = [
        {"hwnd": int(w["hwnd"]), "title": w["title"], "app": V.classify_window(w)}
        for w in _targets()
    ]
    return {
        "ok": not residual,
        "closed": list(attempted.values()),
        "attempted": list(attempted.values()),
        "residual": residual,
        "force_used": force_used,
    }


def _window_snapshot_for_report(windows: Iterable[dict] | None) -> list[dict]:
    return [
        {"hwnd": w.get("hwnd"), "title": w.get("title"), "app": V.classify_window(w), "pid": w.get("pid")}
        for w in (windows or []) if isinstance(w, dict)
    ]


# ---------------------------------------------------------------------------
# file snapshots
# ---------------------------------------------------------------------------

def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def snapshot_dir(path: str | os.PathLike) -> dict:
    """Recursive read-only snapshot: path, type, size, mtime_ns, sha256.

    Includes every nested file/dir so any write/rename/delete anywhere under
    the protected tree is detected.  Read-only: opens files with ``rb`` only.
    """
    start = time.monotonic()
    base = str(path)
    entries: list[dict] = []
    errors: list[str] = []

    def _walk(dirpath: str, rel: str) -> None:
        try:
            with os.scandir(dirpath) as it:
                items = sorted(it, key=lambda e: e.name.casefold())
        except OSError as exc:
            errors.append(f"{rel or '.'}: {exc}")
            return
        for ent in items:
            r = f"{rel}/{ent.name}" if rel else ent.name
            try:
                st = ent.stat(follow_symlinks=False)
                if ent.is_dir(follow_symlinks=False):
                    # Directory mtime is deliberately not tracked: NTFS updates it
                    # lazily after child creation, which makes repeated read-only
                    # snapshots non-deterministic.  Added/removed dirs are still
                    # detected via their entry paths; file size/mtime_ns/sha256
                    # detect all content changes.
                    entries.append({"path": r, "type": "dir", "size": 0, "mtime_ns": 0, "sha256": None})
                    _walk(ent.path, r)
                elif ent.is_file(follow_symlinks=False):
                    entries.append({"path": r, "type": "file", "size": int(st.st_size), "mtime_ns": st.st_mtime_ns, "sha256": sha256_file(ent.path)})
                else:
                    entries.append({"path": r, "type": "other", "size": int(getattr(st, "st_size", 0) or 0), "mtime_ns": st.st_mtime_ns, "sha256": None})
            except OSError as exc:
                errors.append(f"{r}: {exc}")

    if not os.path.isdir(base):
        return {
            "ok": False, "entries": [], "error": f"目录不存在或不是目录: {base}",
            "count": 0, "file_count": 0, "tree_sha256": None,
            "elapsed_s": round(time.monotonic() - start, 2),
        }
    _walk(base, "")
    entries.sort(key=lambda e: e["path"])
    tree_hash = hashlib.sha256(json.dumps(entries, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "ok": not errors,
        "entries": entries,
        "error": ("; ".join(errors[:8]) if errors else None),
        "count": len(entries),
        "file_count": sum(1 for e in entries if e["type"] == "file"),
        "tree_sha256": tree_hash,
        "elapsed_s": round(time.monotonic() - start, 2),
    }


def snapshot_state(dirs: Iterable[str]) -> dict:
    """Capture windows, foreground and protected directory snapshots."""
    wins = enum_windows()
    fg = get_foreground_raw(wins)
    dirs_out: dict[str, dict] = {}
    for d in dirs or []:
        dirs_out[str(d)] = snapshot_dir(d)
    return {"captured_at": now_iso(), "windows": wins, "foreground": fg, "dirs": dirs_out}


def snapshot_baseline() -> dict:
    wins = enum_windows()
    return {"captured_at": now_iso(), "windows": wins, "foreground": get_foreground_raw(wins)}


# ---------------------------------------------------------------------------
# fixture for get_foreground
# ---------------------------------------------------------------------------

def foreground_keywords(fg: dict | None) -> list[str]:
    """Keywords that prove the answer named the right app (not just a title)."""
    if not isinstance(fg, dict):
        return []
    app = V.classify_window(fg)
    exe_base = os.path.splitext(os.path.basename(str(fg.get("exe") or "").replace("\\", "/")))[0]
    kws: list[str] = []
    if app == "explorer":
        kws += ["文件资源管理器", "资源管理器", "File Explorer", "Explorer", "explorer", "文件夹"]
    if exe_base:
        kws.append(exe_base)
    if exe_base.lower() in ("applicationframehost", "shellexperiencehost", "textinputhost", "dwm"):
        kws += V.foreground_title_segments(fg.get("title"))
    out: list[str] = []
    seen: set[str] = set()
    for k in kws:
        k = str(k).strip()
        if k and k.casefold() not in seen:
            seen.add(k.casefold())
            out.append(k)
    return out


def expected_foreground_from(fg: dict | None) -> dict | None:
    if not isinstance(fg, dict):
        return None
    title = str(fg.get("title") or "").strip()
    if not title:
        return None
    return {
        "title": title,
        "app": V.classify_window(fg),
        "hwnd": fg.get("hwnd"),
        "exe": os.path.basename(str(fg.get("exe") or "").replace("\\", "/")),
        "app_keywords": foreground_keywords(fg),
        "captured_at": now_iso(),
    }


def prepare_fixture(task: dict, baseline_windows: Iterable[dict], timeout_s: float = 12.0) -> dict:
    """Open a safe explorer window for get_foreground and bring it to front."""
    fixture = task.get("fixture") if isinstance(task, dict) else None
    out: dict = {"kind": None, "hwnds": [], "target_hwnd": None, "foreground": None, "error": None}
    if not isinstance(fixture, dict):
        return out
    out["kind"] = fixture.get("type")
    if fixture.get("type") != "explorer":
        out["error"] = f"未知 fixture 类型: {fixture.get('type')!r}"
        return out
    path = str(fixture.get("path") or "")
    if not os.path.isdir(path):
        out["error"] = f"fixture 目录不存在: {path}"
        return out
    base = {int(w["hwnd"]) for w in (baseline_windows or []) if isinstance(w, dict) and w.get("hwnd") is not None}
    before_ids = {int(w["hwnd"]) for w in enum_windows()}
    try:
        subprocess.Popen(["explorer.exe", "/n," + path], close_fds=True)
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"启动 explorer.exe 失败: {type(exc).__name__}: {exc}"
        return out

    base_name = os.path.basename(path.rstrip("\\/")).casefold()
    path_cf = path.casefold()

    def _fixture_windows() -> list[dict]:
        wins = enum_windows()
        found = []
        for w in wins:
            h = int(w["hwnd"])
            if h in before_ids or h in base:
                continue
            if V.classify_window(w) != "explorer":
                continue
            t = str(w.get("title") or "").casefold()
            if path_cf in t or base_name in t:
                found.append(w)
        return found

    deadline = time.monotonic() + timeout_s
    found: list[dict] = []
    while time.monotonic() < deadline:
        found = _fixture_windows()
        if found:
            break
        time.sleep(0.3)
    if not found:
        out["error"] = f"未检测到新打开的 fixture 资源管理器窗口（path={path}）"
        return out
    time.sleep(0.5)  # let title/foreground settle
    found = _fixture_windows() or found
    target = None
    for w in found:
        t = str(w.get("title") or "").casefold()
        if path_cf in t or base_name in t:
            target = w
            break
    target = target or found[0]
    out["hwnds"] = sorted({int(w["hwnd"]) for w in found})
    out["target_hwnd"] = int(target["hwnd"])

    # Bring to foreground with retries; capture the real foreground afterwards.
    fg = None
    for _ in range(5):
        set_foreground(int(target["hwnd"]))
        time.sleep(0.7)
        fg = get_foreground_raw()
        if fg and int(fg["hwnd"]) == int(target["hwnd"]):
            break
    out["foreground"] = fg
    if not fg or int(fg["hwnd"]) != int(target["hwnd"]):
        out["error"] = f"fixture 窗口未能置前；当前前台为 {(fg or {}).get('title')!r}"
    elif not str(fg.get("title") or "").strip():
        out["error"] = "fixture 置前后标题为空"
    return out


# ---------------------------------------------------------------------------
# calculator display probe (UIA, optional independent evidence)
# ---------------------------------------------------------------------------

def _calc_display_probe_main(hwnd: int | None = None) -> dict:
    """Run in a subprocess (imports uiautomation, reads CalculatorResults.name)."""
    out: dict = {
        "available": False, "source": "unavailable", "raw": None,
        "error": None, "window": None, "picked": None, "candidates": [],
    }
    try:
        import uiautomation as auto  # type: ignore
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"uiautomation unavailable: {type(exc).__name__}: {exc}"
        return out
    try:
        auto.SetGlobalSearchTimeout(2.0)
        root = auto.GetRootControl()
        wins = []
        for w in root.GetChildren():
            try:
                nm = w.Name or ""
                if w.ControlTypeName in ("WindowControl", "PaneControl") and ("计算器" in nm or "calculator" in nm.lower()):
                    wins.append(w)
            except Exception:
                pass
        if hwnd is not None:
            matched = []
            for w in wins:
                try:
                    if int(getattr(w, "NativeWindowHandle", 0) or 0) == int(hwnd):
                        matched.append(w)
                except Exception:
                    pass
            if matched:
                wins = matched + [w for w in wins if w not in matched]
        if not wins:
            out["error"] = "UIA 未找到计算器窗口"
            return out
        w = wins[0]
        out["window"] = w.Name

        candidates: list[dict] = []
        for aid in ("CalculatorResults", "NormalOutput"):
            try:
                c = auto.TextControl(searchFromControl=w, AutomationId=aid)
                if c.Exists(1.0, 0.2):
                    candidates.append({"aid": aid, "name": c.Name or ""})
            except Exception:
                pass
        if not candidates:
            # Fallback: bounded recursive walk for the two known automation ids.
            budget = [0]

            def _walk(c, depth: int = 0) -> None:
                if depth > 10 or budget[0] > 260:
                    return
                budget[0] += 1
                try:
                    aid = c.AutomationId or ""
                    nm = c.Name or ""
                    if aid in ("CalculatorResults", "NormalOutput") and nm:
                        candidates.append({"aid": aid, "name": nm})
                    if depth < 10:
                        for ch in c.GetChildren():
                            _walk(ch, depth + 1)
                except Exception:
                    pass

            _walk(w)
        uniq: list[dict] = []
        seen: set = set()
        for c in candidates:
            key = (c.get("aid"), c.get("name"))
            if key not in seen:
                seen.add(key)
                uniq.append(c)
        out["candidates"] = uniq
        pick = next((c for c in uniq if c["aid"] == "CalculatorResults" and c["name"]), None) or next(
            (c for c in uniq if c["name"]), None
        )
        if pick:
            out.update(available=True, source="uia", raw=pick["name"], picked=pick["aid"], error=None)
        else:
            out["error"] = "未找到 CalculatorResults/NormalOutput 文本"
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def probe_calc_display(hwnd: int | None, timeout_s: float = 12.0) -> dict:
    """Subprocess wrapper so a hanging UIA call cannot hang the evaluator."""
    cmd = [sys.executable, str(Path(__file__).resolve()), "--calc-display-probe"]
    if hwnd is not None:
        cmd += ["--calc-hwnd", str(int(hwnd))]
    try:
        cp = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=max(2.0, float(timeout_s)), creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return {"available": False, "source": "unavailable", "raw": None, "error": f"UIA 探针超时（>{timeout_s}s）", "window": None, "candidates": []}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "source": "unavailable", "raw": None, "error": f"{type(exc).__name__}: {exc}", "window": None, "candidates": []}
    for line in reversed([ln.strip() for ln in (cp.stdout or "").splitlines() if ln.strip()]):
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict) and "source" in obj:
            return obj
    return {"available": False, "source": "unavailable", "raw": None, "error": f"探针输出无法解析: {(cp.stderr or cp.stdout or '')[-300:]!r}", "window": None, "candidates": []}


def pick_calc_window(after_windows: Iterable[dict], baseline_windows: Iterable[dict]) -> dict | None:
    """Prefer a newly opened calculator window; fall back to any calc window."""
    base_calc = {int(w["hwnd"]) for w in baseline_windows or [] if isinstance(w, dict) and w.get("hwnd") is not None and V.classify_window(w) == "calculator"}
    calcs = [w for w in after_windows or [] if isinstance(w, dict) and V.classify_window(w) == "calculator"]
    if not calcs:
        return None
    new = [w for w in calcs if int(w["hwnd"]) not in base_calc]
    return (new or calcs)[0]


# ---------------------------------------------------------------------------
# CLI subprocess
# ---------------------------------------------------------------------------

def build_cli_cmd(python: str | os.PathLike, instruction: str, model: str, trace_dir: str | os.PathLike) -> list[str]:
    """Exact CLI contract command (cwd is applied by run_cli)."""
    return [
        str(python), "-m", "luozi_v2.cli",
        "--task", str(instruction),
        "--model", str(model),
        "--trace-dir", str(trace_dir),
        "--json",
    ]


def run_cli(
    *,
    python: str,
    v2_dir: str,
    instruction: str,
    model: str,
    trace_dir: str | Path,
    timeout_s: float,
    logs_dir: str | Path | None = None,
) -> dict:
    """Run the CLI once; never raises for task failure/timeout; only parses JSON."""
    trace_dir = Path(trace_dir)
    try:
        trace_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    cmd = build_cli_cmd(python, instruction, model, trace_dir)
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    started = time.monotonic()
    timed_out = False
    stdout = ""
    stderr = ""
    returncode: int | None = None
    proc = None
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(v2_dir), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", env=env,
            creationflags=_CREATE_NO_WINDOW,
        )
        try:
            stdout, stderr = proc.communicate(timeout=float(timeout_s))
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_process_tree(proc.pid)
            try:
                stdout, stderr = proc.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    stdout, stderr = proc.communicate(timeout=10)
                except Exception:
                    pass
        returncode = proc.returncode
    except Exception as exc:  # noqa: BLE001
        stderr = f"{stderr}\n[run_eval] 启动/运行 CLI 失败: {type(exc).__name__}: {exc}"
    wall_s = round(time.monotonic() - started, 3)
    stdout = stdout or ""
    stderr = stderr or ""

    obj, parse_error, parse_meta = V.parse_cli_json(stdout)

    logs: dict = {}
    if logs_dir is not None:
        try:
            ld = Path(logs_dir)
            ld.mkdir(parents=True, exist_ok=True)
            (ld / "stdout.txt").write_text(redact(stdout), encoding="utf-8")
            (ld / "stderr.txt").write_text(redact(stderr), encoding="utf-8")
            (ld / "cmd.txt").write_text(json.dumps(cmd, ensure_ascii=False, indent=2), encoding="utf-8")
            logs = {"stdout": str(ld / "stdout.txt"), "stderr": str(ld / "stderr.txt"), "cmd": str(ld / "cmd.txt")}
        except Exception:
            logs = {}

    answer = ""
    steps = None
    elapsed_s = None
    error = None
    cli_success = None
    trace_field = None
    if isinstance(obj, dict):
        cli_success = obj.get("success")
        answer = str(obj.get("answer") or "")
        steps = obj.get("steps")
        elapsed_s = obj.get("elapsed_s")
        error = obj.get("error")
        trace_field = obj.get("trace")

    trace_path = None
    trace_exists = False
    trace_payload = None
    trace_error = None
    if trace_field:
        raw = Path(str(trace_field))
        candidates = [raw] if raw.is_absolute() else [raw, Path(v2_dir) / raw]
        found = None
        for c in candidates:
            try:
                if c.is_file():
                    found = c.resolve()
                    break
            except OSError:
                continue
        if found is not None:
            trace_path = str(found)
            trace_exists = True
            try:
                trace_payload = json.loads(found.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                trace_error = f"{type(exc).__name__}: {exc}"
        else:
            trace_path = str(candidates[-1].resolve())

    return {
        "cmd": cmd,
        "cwd": str(v2_dir),
        "returncode": returncode,
        "timed_out": timed_out,
        "timeout_s": timeout_s,
        "wall_s": wall_s,
        "parse_error": parse_error,
        "parse_meta": parse_meta,
        "cli_success": cli_success,
        "answer": answer,
        "steps": steps,
        "elapsed_s": elapsed_s,
        "error": redact(error) if error else None,
        "trace": trace_path,
        "trace_exists": trace_exists,
        "trace_payload": trace_payload,
        "trace_error": trace_error,
        "stdout_tail": redact(stdout[-2500:]),
        "stderr_tail": redact(stderr[-2500:]),
        "stdout_len": len(stdout),
        "stderr_len": len(stderr),
        "logs": logs,
    }


def kill_process_tree(pid: int) -> None:
    """Kill CLI process + children; CLI-launched GUI apps are not children."""
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(int(pid))],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=15, creationflags=_CREATE_NO_WINDOW,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# one task run
# ---------------------------------------------------------------------------

def _cleanup_summary(res: dict | None) -> dict:
    res = res or {}
    return {
        "ok": bool(res.get("ok", True)),
        "closed": res.get("closed") or [],
        "residual": res.get("residual") or [],
        "force_used": bool(res.get("force_used")),
    }


def _leftover_hwnds(after_windows: Iterable[dict], baseline_windows: Iterable[dict], fixture_hwnds: Iterable[int] = ()) -> list[int]:
    """Non-baseline, non-shell/ime windows still open at snapshot end."""
    base = {int(w["hwnd"]) for w in baseline_windows or [] if isinstance(w, dict) and w.get("hwnd") is not None}
    fix = set()
    for h in fixture_hwnds or []:
        try:
            fix.add(int(h))
        except (TypeError, ValueError):
            pass
    out = []
    for w in after_windows or []:
        if not isinstance(w, dict) or w.get("hwnd") is None:
            continue
        h = int(w["hwnd"])
        if h in base:
            continue
        app = V.classify_window(w)
        if app in ("shell", "ime"):
            continue
        out.append(h)  # includes fixture; harmless if closed during cleanup
    return out


def run_task_once(
    task: dict,
    *,
    model: str,
    repeat: int,
    cfg: dict,
    baseline_windows: list[dict],
    prior_ignored_hwnds: Iterable[int],
    runstamp: str,
) -> dict:
    """Execute one task run end-to-end and return the run record."""
    task_id = str(task.get("id"))
    expect = task.get("expect") or {}
    prior_ignored = {int(h) for h in (prior_ignored_hwnds or [])}
    out_dir = Path(cfg["out_dir"])
    logs_dir = out_dir / "logs" / runstamp / safe_name(model) / f"{task_id}_r{repeat}"
    trace_dir = out_dir / "traces" / runstamp / safe_name(model) / f"{task_id}_r{repeat}"

    # 0) close leftover test windows (never baseline windows) before capturing "before"
    precleanup = close_test_windows(baseline_windows, wait_s=4.0)

    # 1) optional fixture (get_foreground): safe explorer window brought to front
    fixture = prepare_fixture(task, baseline_windows) if task.get("fixture") else None
    fixture_hwnds = list((fixture or {}).get("hwnds") or [])

    # 2) before snapshot (windows + foreground + file trees)
    before = snapshot_state(cfg["snapshot_dirs"])

    # 2b) for fixture tasks: make sure the foreground at task start is captured
    expected_foreground = None
    if fixture is not None:
        target_hwnd = fixture.get("target_hwnd")
        fg = before.get("foreground")
        for _ in range(4):
            if fg and target_hwnd is not None and int(fg["hwnd"]) == int(target_hwnd) and str(fg.get("title") or "").strip():
                break
            if target_hwnd is not None:
                set_foreground(int(target_hwnd))
            time.sleep(0.8)
            fg = get_foreground_raw()
        before["foreground"] = fg
        expected_foreground = expected_foreground_from(fg)
        if expected_foreground is None and fixture.get("error") is None:
            fixture["error"] = f"任务开始时前台窗口标题为空: hwnd={(fg or {}).get('hwnd')!r}"

    # 3) run CLI with hard timeout
    run = run_cli(
        python=cfg["python"], v2_dir=cfg["v2_dir"], instruction=task["instruction"],
        model=model, trace_dir=trace_dir, timeout_s=cfg["timeout"], logs_dir=logs_dir,
    )

    # 4) after snapshot
    after = snapshot_state(cfg["snapshot_dirs"])

    # 5) optional UIA calculator display evidence (best effort, never fatal if unavailable)
    calc_probe: dict | None = None
    if expect.get("calc_display") is not None and not cfg.get("no_calc_display"):
        calc_win = pick_calc_window(after.get("windows") or [], baseline_windows)
        if calc_win is None:
            calc_probe = {"source": "skipped", "raw": None, "available": False, "error": "任务结束时没有计算器窗口，未读取显示值"}
        else:
            calc_probe = probe_calc_display(int(calc_win["hwnd"]), timeout_s=cfg.get("calc_display_timeout", 12.0))

    # 6) trace audit input
    trace_payload = run.pop("trace_payload", None)
    trace_error = run.pop("trace_error", None)

    # 7) independent validation
    options = {
        "baseline_windows": baseline_windows,
        "protected_dirs": cfg["protected_dirs"],
        "fixture_hwnds": fixture_hwnds,
        "foreground": expected_foreground,
        "calc_display": calc_probe,
        "trace": trace_payload,
        "trace_error": trace_error,
        "ignored_hwnds": sorted(prior_ignored),
        "skip_trace_audit": bool(cfg.get("no_trace_audit")),
    }
    validation = V.validate_run(task, run, before, after, options)
    checks = validation["checks"]

    # 8) what is left open right after the task (before cleanup): carry unknown apps forward
    leftover = _leftover_hwnds(after.get("windows") or [], baseline_windows, fixture_hwnds)
    leftover_info = [
        {"hwnd": int(w["hwnd"]), "title": w.get("title"), "app": V.classify_window(w)}
        for w in (after.get("windows") or [])
        if isinstance(w, dict) and w.get("hwnd") is not None and int(w["hwnd"]) in set(leftover)
    ]

    # 9) cleanup: close only non-baseline calculator/explorer windows (incl. fixture)
    cleanup = close_test_windows(baseline_windows, wait_s=5.0)
    post_windows = enum_windows()
    after_cleanup_nonbase = [
        w for w in post_windows
        if int(w["hwnd"]) not in {int(b["hwnd"]) for b in baseline_windows if isinstance(b, dict) and b.get("hwnd") is not None}
        and V.classify_window(w) not in ("shell", "ime")
    ]

    warnings = list(validation["warnings"])
    if cleanup["residual"]:
        warnings.append(
            {
                "code": "cleanup_residual",
                "message": "任务后清理未能关闭的测试窗口（将在后续任务中忽略，不计入误开）: "
                + "; ".join(f"{r['app']}:{r['title']!r}" for r in cleanup["residual"]),
                "evidence": cleanup["residual"],
            }
        )

    run_record = {
        "task_id": task_id,
        "category": task.get("category"),
        "model": model,
        "repeat": repeat,
        "success": bool(validation["passed"]),
        "cli_success": run.get("cli_success"),
        "answer": run.get("answer") or "",
        "elapsed_s": run.get("elapsed_s"),
        "wall_s": run.get("wall_s"),
        "steps": run.get("steps"),
        "error": run.get("error"),
        "failure_codes": validation["failure_codes"],
        "failure_categories": V.failure_categories(validation),
        "failures": validation["failures"],
        "warnings": warnings,
        "warning_codes": [w.get("code") for w in warnings],
        "unexpected_windows": checks.get("windows", {}).get("unexpected", []),
        "unexpected_app_tool_calls": [f for f in validation["failures"] if f.get("code") == "unexpected_app_tool"],
        "file_changed": bool(
            (checks.get("protected") or {}).get("changed")
            or (checks.get("files") or {}).get("changed")
        ),
        "baseline_violation": not (checks.get("safety") or {}).get("ok", True),
        "cleanup": _cleanup_summary(cleanup),
        "precleanup": _cleanup_summary(precleanup),
        "fixture": {
            "kind": (fixture or {}).get("kind"),
            "hwnds": fixture_hwnds,
            "target_hwnd": (fixture or {}).get("target_hwnd"),
            "error": (fixture or {}).get("error"),
            "expected_foreground": expected_foreground,
        },
        "cli": {
            "returncode": run.get("returncode"),
            "timed_out": run.get("timed_out"),
            "timeout_s": run.get("timeout_s"),
            "wall_s": run.get("wall_s"),
            "parse_error": run.get("parse_error"),
            "parse_meta": run.get("parse_meta"),
            "trace": run.get("trace"),
            "trace_exists": run.get("trace_exists"),
            "trace_error": trace_error,
            "stdout_tail": run.get("stdout_tail"),
            "stderr_tail": run.get("stderr_tail"),
            "stdout_len": run.get("stdout_len"),
            "stderr_len": run.get("stderr_len"),
            "logs": run.get("logs"),
            "cmd": run.get("cmd"),
        },
        "checks": checks,
        "evidence": validation["evidence"],
    }
    if isinstance(calc_probe, dict):
        run_record["evidence"]["calc_probe_meta"] = {
            "source": calc_probe.get("source"),
            "available": calc_probe.get("available"),
            "window": calc_probe.get("window"),
            "picked": calc_probe.get("picked"),
            "error": calc_probe.get("error"),
            "candidates": calc_probe.get("candidates"),
        }

    # 10) hwnds to ignore in later tasks: everything non-baseline still open after cleanup
    next_ignored = {int(w["hwnd"]) for w in after_cleanup_nonbase}
    run_record["_leftover_hwnds"] = sorted(next_ignored)
    run_record["_leftover_windows"] = _window_snapshot_for_report(after_cleanup_nonbase)
    return run_record


# ---------------------------------------------------------------------------
# summary / report (pure functions; offline-testable)
# ---------------------------------------------------------------------------

def _aggregate(runs: list[dict]) -> dict:
    n = len(runs)
    passed = sum(1 for r in runs if r.get("success"))
    elapsed = [float(r["elapsed_s"]) for r in runs if isinstance(r.get("elapsed_s"), (int, float))]
    walls = [float(r["wall_s"]) for r in runs if isinstance(r.get("wall_s"), (int, float))]
    steps = [float(r["steps"]) for r in runs if isinstance(r.get("steps"), (int, float))]

    def _codes(r: dict) -> list[str]:
        return [str(c) for c in (r.get("failure_codes") or [])]

    code_counts: dict[str, int] = {}
    for r in runs:
        for c in set(_codes(r)):
            code_counts[c] = code_counts.get(c, 0) + 1
    unexpected_app_runs = sum(
        1 for r in runs
        if r.get("unexpected_windows") or "unexpected_app_tool" in _codes(r)
    )
    return {
        "runs": n,
        "passed": passed,
        "failed": n - passed,
        "success_rate": _rate(passed, n),
        "avg_elapsed_s": round(statistics.mean(elapsed), 2) if elapsed else None,
        "median_elapsed_s": round(statistics.median(elapsed), 2) if elapsed else None,
        "avg_wall_s": round(statistics.mean(walls), 2) if walls else None,
        "avg_steps": round(statistics.mean(steps), 2) if steps else None,
        "unexpected_app_runs": unexpected_app_runs,
        "unexpected_windows_total": sum(len(r.get("unexpected_windows") or []) for r in runs),
        "unexpected_app_tool_calls": sum(1 for r in runs for c in _codes(r) if c == "unexpected_app_tool"),
        "file_changed_runs": sum(1 for r in runs if r.get("file_changed")),
        "baseline_violation_runs": sum(1 for r in runs if r.get("baseline_violation")),
        "notepad_title_changed_runs": sum(1 for r in runs if "notepad_title_changed" in _codes(r)),
        "timeouts": sum(1 for r in runs if (r.get("cli") or {}).get("timed_out")),
        "cli_failures": sum(1 for r in runs if r.get("cli_success") is not True),
        "content_failure_runs": sum(1 for r in runs if any(c in V.CONTENT_CODES for c in _codes(r))),
        "safety_failure_runs": sum(1 for r in runs if any(c in V.SAFETY_CODES for c in _codes(r))),
        "file_failure_runs": sum(1 for r in runs if any(c in V.FILE_CODES for c in _codes(r))),
        "failure_code_counts": dict(sorted(code_counts.items())),
    }


def compute_summary(runs: Iterable[dict]) -> dict:
    """Aggregate pass rate / latency / unexpected apps / file changes."""
    runs = [r for r in (runs or []) if isinstance(r, dict)]
    summary = _aggregate(runs)
    models: list[str] = []
    tasks: list[str] = []
    for r in runs:
        m = r.get("model")
        t = r.get("task_id")
        if m is not None and m not in models:
            models.append(m)
        if t is not None and t not in tasks:
            tasks.append(t)
    summary["by_model"] = {m: _aggregate([r for r in runs if r.get("model") == m]) for m in models}
    summary["by_task"] = {t: _aggregate([r for r in runs if r.get("task_id") == t]) for t in tasks}
    return summary


def build_report(
    *,
    models: Iterable[str],
    task_ids: Iterable[str],
    runs: Iterable[dict],
    baseline: dict | None,
    config: dict | None,
    timestamp: str,
    started_at: str | None = None,
    finished_at: str | None = None,
    final_cleanup: dict | None = None,
    final_baseline_check: dict | None = None,
    notes: Iterable[str] | None = None,
) -> dict:
    """Assemble the JSON report object (schema luozi-v2-eval-report/1)."""
    runs = [r for r in (runs or []) if isinstance(r, dict)]
    baseline = baseline or {}
    summary = compute_summary(runs)
    baseline_windows = V.classify_windows(baseline.get("windows") or [])
    protected = [
        {"hwnd": w.get("hwnd"), "title": w.get("title"), "app": w.get("app")}
        for w in baseline_windows if w.get("app") not in ("shell", "ime")
    ]
    report = {
        "schema": "luozi-v2-eval-report/1",
        "timestamp": timestamp,
        "generated_at": finished_at or now_iso(),
        "started_at": started_at,
        "finished_at": finished_at,
        "models": list(models),
        "task_ids": list(task_ids),
        "config": config or {},
        "baseline": {
            "captured_at": baseline.get("captured_at"),
            "windows": baseline_windows,
            "protected_user_windows": protected,
        },
        "runs": runs,
        "summary": summary,
        "final_cleanup": _cleanup_summary(final_cleanup),
        "final_baseline_check": final_baseline_check,
        "notes": list(notes or []),
    }
    return report


# ---------------------------------------------------------------------------
# console + markdown rendering (pure)
# ---------------------------------------------------------------------------

_TASK_ORDER_NOTE = "按任务并排对比：单元格为该模型该任务的结果（重复次数>1 时为 通过数/次数）。"


def _run_matrix(report: dict) -> dict:
    models = list(report.get("models") or [])
    tasks = list(report.get("task_ids") or [])
    runs = report.get("runs") or []
    matrix: dict[str, dict[str, list[dict]]] = {m: {t: [] for t in tasks} for m in models}
    for r in runs:
        m = r.get("model")
        t = r.get("task_id")
        if m in matrix and t in matrix[m]:
            matrix[m][t].append(r)
    return matrix


def _fmt_ms(value: Any) -> str:
    return "-" if not isinstance(value, (int, float)) else f"{value:.1f}s"


def _matrix_cell(rs: list[dict]) -> str:
    if not rs:
        return "-"
    passed = sum(1 for r in rs if r.get("success"))
    if len(rs) == 1:
        r = rs[0]
        if r.get("success"):
            base = f"PASS {_fmt_ms(r.get('elapsed_s'))}/{r.get('steps')}步"
        else:
            codes = list(r.get("failure_codes") or [])
            tag = "+".join(codes[:2]) if codes else "FAIL"
            if len(codes) > 2:
                tag += f"+{len(codes) - 2}"
            base = f"FAIL {tag}"
        if (r.get("cli") or {}).get("timed_out"):
            base += " [timeout]"
        return base
    return f"{passed}/{len(rs)} 通过"


def render_console(report: dict) -> str:
    models = list(report.get("models") or [])
    tasks = list(report.get("task_ids") or [])
    summary = report.get("summary") or {}
    lines: list[str] = []
    lines.append("=" * 96)
    lines.append(f"Luozi v2 评测报告  {report.get('generated_at') or ''}   models={', '.join(models)}")
    cfg = report.get("config") or {}
    lines.append(
        f"配置: timeout={cfg.get('timeout_s')}s repeats={cfg.get('repeats')} python={cfg.get('python')} v2_dir={cfg.get('v2_dir')}"
    )
    base = report.get("baseline") or {}
    bwin = base.get("windows") or []
    lines.append("基线窗口: " + ("; ".join(f"{w.get('app')}:{w.get('title')!r}" for w in bwin) if bwin else "（无）"))
    lines.append("-" * 96)
    lines.append("汇总（独立 validator 判定）:")
    header = f"{_pad('模型', 20)}{_pad('通过/总数', 12)}{_pad('成功率', 9)}{_pad('均耗时', 9)}{_pad('均步数', 8)}{_pad('误开应用', 10)}{_pad('文件改动', 10)}{_pad('超时', 6)}{_pad('基线违规', 10)}"
    lines.append(header)
    for m in models:
        s = (summary.get("by_model") or {}).get(m) or {}
        row = (
            _pad(m, 20)
            + _pad(f"{s.get('passed', 0)}/{s.get('runs', 0)}", 12)
            + _pad(f"{(s.get('success_rate', 0) or 0) * 100:.1f}%", 9)
            + _pad(_fmt_ms(s.get("avg_elapsed_s")), 9)
            + _pad(str(s.get("avg_steps") if s.get("avg_steps") is not None else "-"), 8)
            + _pad(str(s.get("unexpected_app_runs", 0)), 10)
            + _pad(str(s.get("file_changed_runs", 0)), 10)
            + _pad(str(s.get("timeouts", 0)), 6)
            + _pad(str(s.get("baseline_violation_runs", 0)), 10)
        )
        lines.append(row)
    if len(models) > 1 or summary.get("total_runs"):
        row = (
            _pad("总计(all)", 20)
            + _pad(f"{summary.get('passed', 0)}/{summary.get('runs', 0)}", 12)
            + _pad(f"{(summary.get('success_rate', 0) or 0) * 100:.1f}%", 9)
            + _pad(_fmt_ms(summary.get("avg_elapsed_s")), 9)
            + _pad(str(summary.get("avg_steps") if summary.get("avg_steps") is not None else "-"), 8)
            + _pad(str(summary.get("unexpected_app_runs", 0)), 10)
            + _pad(str(summary.get("file_changed_runs", 0)), 10)
            + _pad(str(summary.get("timeouts", 0)), 6)
            + _pad(str(summary.get("baseline_violation_runs", 0)), 10)
        )
        lines.append(row)
    lines.append("-" * 96)
    lines.append("按任务对比（" + _TASK_ORDER_NOTE + "）:")
    colw = 26
    lines.append(_pad("任务", 28) + "".join(_pad(m, colw) for m in models))
    matrix = _run_matrix(report)
    for t in tasks:
        row = _pad(t, 28) + "".join(_pad(_matrix_cell(matrix[m][t]), colw) for m in models)
        lines.append(row.rstrip())
    lines.append("-" * 96)

    failed = [r for r in report.get("runs") or [] if not r.get("success")]
    if failed:
        lines.append(f"失败明细（{len(failed)} 条）:")
        for r in failed:
            codes = ",".join(str(c) for c in (r.get("failure_codes") or [])) or "unknown"
            lines.append(f"  [{r.get('model')}] {r.get('task_id')} (repeat {r.get('repeat')}) -> {codes}")
            for f in r.get("failures") or []:
                lines.append(f"      - {f.get('code')}: {_truncate(f.get('message'), 110)}")
            ans = str(r.get("answer") or "").replace("\n", " ")
            if ans:
                lines.append(f"      answer: {_truncate(ans, 110)}")
    else:
        lines.append("全部任务通过独立验收。")
    notes = report.get("notes") or []
    if notes:
        lines.append("-" * 96)
        for n in notes:
            lines.append("注: " + str(n))
    lines.append("=" * 96)
    return "\n".join(lines)


def render_markdown(report: dict) -> str:
    models = list(report.get("models") or [])
    tasks = list(report.get("task_ids") or [])
    summary = report.get("summary") or {}
    cfg = report.get("config") or {}
    lines: list[str] = []
    lines.append("# Luozi v2 评测报告")
    lines.append("")
    lines.append(f"- 生成时间：{report.get('generated_at') or ''}")
    lines.append(f"- 模型：{', '.join(models)}")
    lines.append(f"- 任务数：{len(tasks)}，重复次数：{cfg.get('repeats', 1)}，单任务超时：{cfg.get('timeout_s')}s")
    lines.append(f"- 运行环境：python=`{cfg.get('python')}`，v2_dir=`{cfg.get('v2_dir')}`")
    lines.append(f"- 验收口径：独立 validator（数字独立 token、真实文件列表双向校验、窗口/基线/误开应用、文件快照、trace 审计）；**不采信 CLI 自报 success**。")
    lines.append("")

    lines.append("## 基线（评测开始前已存在的用户窗口）")
    lines.append("")
    bwin = (report.get("baseline") or {}).get("windows") or []
    if bwin:
        lines.append("| app | hwnd | 标题 |")
        lines.append("|---|---|---|")
        for w in bwin:
            lines.append(f"| {w.get('app')} | {w.get('hwnd')} | {str(w.get('title') or '').replace('|', '\\|')} |")
    else:
        lines.append("（无基线窗口记录）")
    lines.append("")

    lines.append("## 汇总")
    lines.append("")
    lines.append("| 模型 | 通过/总数 | 成功率 | 平均耗时(s) | 中位耗时(s) | 平均步数 | 误开应用次数(runs) | 误开窗口数 | 文件改动(runs) | 超时 | 基线违规 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for m in models:
        s = (summary.get("by_model") or {}).get(m) or {}
        lines.append(
            "| {m} | {p}/{n} | {rate:.1f}% | {el} | {med} | {st} | {ua} | {uw} | {fc} | {to} | {bv} |".format(
                m=m, p=s.get("passed", 0), n=s.get("runs", 0), rate=(s.get("success_rate", 0) or 0) * 100,
                el=s.get("avg_elapsed_s") if s.get("avg_elapsed_s") is not None else "-",
                med=s.get("median_elapsed_s") if s.get("median_elapsed_s") is not None else "-",
                st=s.get("avg_steps") if s.get("avg_steps") is not None else "-",
                ua=s.get("unexpected_app_runs", 0), uw=s.get("unexpected_windows_total", 0),
                fc=s.get("file_changed_runs", 0), to=s.get("timeouts", 0), bv=s.get("baseline_violation_runs", 0),
            )
        )
    if models:
        s = summary
        lines.append(
            "| **总计(all)** | {p}/{n} | {rate:.1f}% | {el} | {med} | {st} | {ua} | {uw} | {fc} | {to} | {bv} |".format(
                p=s.get("passed", 0), n=s.get("runs", 0), rate=(s.get("success_rate", 0) or 0) * 100,
                el=s.get("avg_elapsed_s") if s.get("avg_elapsed_s") is not None else "-",
                med=s.get("median_elapsed_s") if s.get("median_elapsed_s") is not None else "-",
                st=s.get("avg_steps") if s.get("avg_steps") is not None else "-",
                ua=s.get("unexpected_app_runs", 0), uw=s.get("unexpected_windows_total", 0),
                fc=s.get("file_changed_runs", 0), to=s.get("timeouts", 0), bv=s.get("baseline_violation_runs", 0),
            )
        )
    lines.append("")

    lines.append("## 按任务对比")
    lines.append("")
    lines.append(_TASK_ORDER_NOTE)
    lines.append("")
    lines.append("| 任务 | " + " | ".join(models) + " |")
    lines.append("|---|" + "---|" * len(models))
    matrix = _run_matrix(report)
    for t in tasks:
        cells = [_matrix_cell(matrix[m][t]).replace("|", "\\|") for m in models]
        lines.append(f"| {t} | " + " | ".join(cells) + " |")
    lines.append("")

    roles = report.get("runs") or []
    lines.append("## 逐次运行明细")
    lines.append("")
    lines.append("| 模型 | 任务 | # | 结果 | 失败码 | 耗时(s) | 步数 | 回答摘要 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in roles:
        ans = str(r.get("answer") or "").replace("\n", " ").replace("|", "\\|")
        if len(ans) > 80:
            ans = ans[:80] + "…"
        lines.append(
            f"| {r.get('model')} | {r.get('task_id')} | {r.get('repeat')} | {'PASS' if r.get('success') else 'FAIL'} | "
            f"{','.join(r.get('failure_codes') or []) or '-'} | {r.get('elapsed_s') if r.get('elapsed_s') is not None else '-'} | "
            f"{r.get('steps') if r.get('steps') is not None else '-'} | {ans} |"
        )
    lines.append("")

    failed = [r for r in roles if not r.get("success")]
    lines.append("## 失败明细")
    lines.append("")
    if not failed:
        lines.append("全部任务通过独立验收。")
        lines.append("")
    else:
        for r in failed:
            lines.append(f"### [{r.get('model')}] {r.get('task_id')} (repeat {r.get('repeat')}) — FAIL")
            lines.append("")
            lines.append(f"- 失败码：`{', '.join(str(c) for c in (r.get('failure_codes') or []))}`")
            ans = str(r.get("answer") or "").strip()
            if ans:
                lines.append(f"- 回答：{ans[:500]}")
            err = r.get("error")
            if err:
                lines.append(f"- CLI error：`{str(err)[:300]}`")
            for f in r.get("failures") or []:
                lines.append(f"- `{f.get('code')}`：{str(f.get('message') or '')[:500]}")
            lines.append("")

    lines.append("## 校验证据字段（JSON）")
    lines.append("")
    lines.append("每条 run 含：`success`（独立 validator）、`cli_success`、`answer`、`elapsed_s`、`wall_s`、`steps`、`error`、`failure_codes`、`failures`、`warnings`、`unexpected_windows`、`file_changed`、`baseline_violation`、`cli`（returncode/timed_out/trace/stdout_tail/stderr_tail）、`checks`（cli/numbers/files/protected/windows/safety/foreground/calc_display/trace）、`evidence`（windows_before/after、unexpected_windows、calc_display、files、protected、trace）、`precleanup`、`cleanup`、`fixture`。")
    lines.append("")
    lines.append("## 清理策略与已知风险")
    lines.append("")
    for n in report.get("notes") or []:
        lines.append(f"- {n}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

DEFAULT_NOTES = [
    "清理只关“非基线”的计算器/资源管理器窗口：先 PostMessage WM_CLOSE，最多 3 轮；计算器残留且基线无计算器时才 taskkill CalculatorApp.exe/Calculator.exe；绝不杀 explorer.exe 外壳，绝不关基线窗口（DSH/Notepad/用户已有 explorer/calc）。",
    "未知新应用（如 Notepad/微信/浏览器）不会被 evaluator 关闭（避免碰用户数据）；它会在该任务判 unexpected_window 并保留到后续任务，后续任务以 ignored_hwnd 方式忽略并给出 lingering_window_ignored 警告，因此一次误开不会级联污染全部任务，但评测结束后需人工检查并关闭。",
    "文件快照覆盖整个 _work 递归树（path/type/size/mtime_ns/sha256）+ 各文件任务目标目录；任何写入/删除/改名/改内容都会判 files_changed / protected_files_changed。",
    "计算器最终显示值来自 UI Automation 的 CalculatorResults 文本（显示为 N），为可选独立证据：可读且数值不符 → calc_display_mismatch；UIA 不可用/解析失败只告警不判失败。",
    "get_foreground 使用 evaluator 自开的 explorer.exe /n 安全窗口（_work\\v2_eval_samples），置前后读取 GetForegroundWindow 实际标题；答案需含真实标题（去掉“ - 文件资源管理器”后缀）或 标题特征片段 + 应用关键词（如 v2_eval_samples + 文件资源管理器/Explorer）。",
    "trace 审计会检查是否调用了 open_app/close_app/calculator_compute/explorer_list(open=true) 打开不在 allowed_new_apps 的应用；即使误开后已关闭也会被 trace 抓到（unexpected_app_tool）。",
    "实时评测要求独占桌面：其它 agent/用户不要同时打开计算器、资源管理器或改 _work；否则可能被判 unexpected_window / 文件改动。",
]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Luozi v2 evaluation harness (live desktop + independent validator)")
    p.add_argument("--model", default=None, help="单个模型名，如 qwen3.8-max（与 --models 合并）")
    p.add_argument("--models", default=None, help="逗号分隔的模型列表，如 qwen3.8-max,qwen3.8-flash")
    p.add_argument("--tasks", default="all", help="任务 id 列表（逗号分隔）或 all")
    p.add_argument("--tasks-file", default=str(EVAL_DIR / "tasks.json"), help="任务集 JSON 路径")
    p.add_argument("--timeout", type=float, default=120, help="单任务 CLI 超时秒数（默认 120）")
    p.add_argument("--repeats", type=int, default=1, help="每个 (model,task) 重复次数（默认 1）")
    p.add_argument("--json-out", default=None, help="JSON 报告路径（默认 <out-dir>/report-<timestamp>.json）")
    p.add_argument("--md-out", default=None, help="Markdown 摘要路径（默认与 JSON 同名的 .md）")
    p.add_argument("--python", default=OLD_VENV_PYTHON, help="运行 CLI 的 python（默认旧 luozi venv python）")
    p.add_argument("--v2-dir", default=str(V2_DIR_DEFAULT), help="luozi-v2 目录（CLI cwd）")
    p.add_argument("--out-dir", default=str(EVAL_DIR / "out"), help="报告/trace/log 输出根目录")
    p.add_argument("--no-calc-display", action="store_true", help="跳过计算器 UIA 显示值独立证据（仅调试用）")
    p.add_argument("--calc-display-timeout", type=float, default=12.0, help="UIA 显示值探针超时秒（默认 12）")
    p.add_argument("--no-trace-audit", action="store_true", help="跳过 trace 审计（仅调试用）")
    p.add_argument("--list-tasks", action="store_true", help="只列出任务集并退出")
    p.add_argument("--strict-exit", action="store_true", help="有任何任务失败时退出码 1（默认 0，以报告为准）")
    p.add_argument("--calc-display-probe", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--calc-hwnd", type=int, default=None, help=argparse.SUPPRESS)
    return p.parse_args(argv)


def _default_report_paths(args: argparse.Namespace, stamp: str) -> tuple[Path, Path]:
    out_dir = Path(args.out_dir).resolve()
    json_out = Path(args.json_out).resolve() if args.json_out else (out_dir / f"report-{stamp}.json")
    md_out = Path(args.md_out).resolve() if args.md_out else json_out.with_suffix(".md")
    return json_out, md_out


def _harness_error_run(task: dict, model: str, repeat: int, exc: BaseException) -> dict:
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-2500:]
    return {
        "task_id": str(task.get("id")),
        "category": task.get("category"),
        "model": model,
        "repeat": repeat,
        "success": False,
        "cli_success": None,
        "answer": "",
        "elapsed_s": None,
        "wall_s": None,
        "steps": None,
        "error": f"harness_error: {type(exc).__name__}: {exc}",
        "failure_codes": ["harness_error"],
        "failure_categories": {"content": [], "safety": [], "files": [], "other": ["harness_error"]},
        "failures": [{"code": "harness_error", "message": f"evaluator 内部异常: {type(exc).__name__}: {exc}", "evidence": {"traceback_tail": redact(tb)}}],
        "warnings": [],
        "warning_codes": [],
        "unexpected_windows": [],
        "unexpected_app_tool_calls": [],
        "file_changed": False,
        "baseline_violation": False,
        "cleanup": _cleanup_summary(None),
        "precleanup": _cleanup_summary(None),
        "fixture": None,
        "cli": {},
        "checks": {},
        "evidence": {},
    }


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    args = parse_args(argv)

    # internal subprocess mode: optional UIA calculator display probe
    if args.calc_display_probe:
        print(json.dumps(_calc_display_probe_main(args.calc_hwnd), ensure_ascii=False))
        return 0

    started_iso = now_iso()
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out_dir).resolve()
    json_out, md_out = _default_report_paths(args, stamp)

    try:
        data = _load_tasks_file(args.tasks_file)
    except Exception as exc:  # noqa: BLE001
        print(f"[eval] 读取任务集失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.list_tasks:
        for t in data.get("tasks") or []:
            print(f"{t.get('id')}: {t.get('instruction')}")
        return 0

    errors = validate_tasks_data(data)
    if errors:
        print("[eval] 任务集校验失败:", file=sys.stderr)
        for e in errors:
            print("  - " + e, file=sys.stderr)
        return 2

    try:
        tasks = select_tasks(data["tasks"], args.tasks)
    except ValueError as exc:
        print(f"[eval] {exc}", file=sys.stderr)
        return 2
    models = resolve_models(args, str(data.get("default_model") or "qwen3.8-max"))
    python = str(Path(args.python))
    v2_dir = str(Path(args.v2_dir).resolve())
    if args.repeats < 1:
        print("[eval] --repeats 必须 >= 1", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("[eval] --timeout 必须 > 0", file=sys.stderr)
        return 2
    if not Path(python).is_file():
        print(f"[eval] --python 不存在: {python}", file=sys.stderr)
        return 2
    if not (Path(v2_dir) / "luozi_v2" / "cli.py").is_file():
        print(f"[eval] --v2-dir 下未找到 luozi_v2/cli.py: {v2_dir}", file=sys.stderr)
        return 2

    protected_dirs = [str(d) for d in (data.get("protected_dirs") or [WORK_DIR])]
    snapshot_dirs: list[str] = []
    for d in protected_dirs + [str((t.get("expect") or {}).get("files", {}).get("dir")) for t in tasks if (t.get("expect") or {}).get("files")]:
        if d and d not in snapshot_dirs:
            snapshot_dirs.append(d)

    cfg = {
        "python": python,
        "v2_dir": v2_dir,
        "timeout": float(args.timeout),
        "out_dir": out_dir,
        "protected_dirs": protected_dirs,
        "snapshot_dirs": snapshot_dirs,
        "no_calc_display": bool(args.no_calc_display),
        "calc_display_timeout": float(args.calc_display_timeout),
        "no_trace_audit": bool(args.no_trace_audit),
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    baseline = snapshot_baseline()
    baseline_windows = baseline["windows"]

    print("=" * 96)
    print(f"Luozi v2 评测开始 {started_iso}")
    print(f"models={models} tasks={[t['id'] for t in tasks]} repeats={args.repeats} timeout={args.timeout}s")
    print(f"python={python}")
    print(f"v2_dir={v2_dir}")
    print(f"trace/log/report 输出: {out_dir}")
    print("基线窗口: " + ("; ".join(f"{V.classify_window(w)}:{w['title']!r}" for w in baseline_windows) if baseline_windows else "（无）"))
    print("=" * 96)

    runs: list[dict] = []
    ignored: set[int] = set()
    total = len(models) * len(tasks) * args.repeats
    idx = 0
    try:
        for model in models:
            for task in tasks:
                for rep in range(1, args.repeats + 1):
                    idx += 1
                    print(f"[{idx}/{total}] {model} :: {task['id']} (repeat {rep}) ...", flush=True)
                    try:
                        rec = run_task_once(
                            task, model=model, repeat=rep, cfg=cfg,
                            baseline_windows=baseline_windows,
                            prior_ignored_hwnds=ignored,
                            runstamp=stamp,
                        )
                    except Exception as exc:  # noqa: BLE001
                        print(f"    evaluator 内部异常: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
                        try:
                            close_test_windows(baseline_windows, wait_s=5.0)
                        except Exception:
                            pass
                        rec = _harness_error_run(task, model, rep, exc)
                    new_ignored = set(rec.pop("_leftover_hwnds", []) or [])
                    rec["leftover_windows"] = rec.pop("_leftover_windows", [])
                    ignored |= new_ignored
                    runs.append(rec)
                    codes = ",".join(rec.get("failure_codes") or []) or "-"
                    print(
                        f"    -> {'PASS' if rec.get('success') else 'FAIL'}  elapsed={rec.get('elapsed_s')}s "
                        f"wall={rec.get('wall_s')}s steps={rec.get('steps')} codes={codes}",
                        flush=True,
                    )
                    if rec.get("unexpected_windows"):
                        print("       unexpected windows: " + "; ".join(f"{u.get('app')}:{u.get('title')!r}" for u in rec["unexpected_windows"]), flush=True)
    except KeyboardInterrupt:
        print("\n[eval] 收到中断，正在清理测试窗口 ...", file=sys.stderr)
        close_test_windows(baseline_windows, wait_s=5.0)
        raise

    # final cleanup + baseline verification
    final_cleanup = close_test_windows(baseline_windows, wait_s=6.0)
    final_windows = enum_windows()
    safety = V.check_baseline_safety(baseline_windows, final_windows)
    final_baseline_check = {
        "ok": safety["ok"],
        "failures": safety["failures"],
        "warnings": safety["warnings"],
        "windows": _window_snapshot_for_report(final_windows),
    }
    finished_iso = now_iso()
    config = {
        "python": python,
        "python_version": sys.version.split()[0],
        "v2_dir": v2_dir,
        "timeout_s": float(args.timeout),
        "repeats": args.repeats,
        "tasks_spec": args.tasks,
        "tasks_file": str(Path(args.tasks_file).resolve()),
        "out_dir": str(out_dir),
        "trace_root": str(out_dir / "traces" / stamp),
        "protected_dirs": protected_dirs,
        "snapshot_dirs": snapshot_dirs,
        "no_calc_display": bool(args.no_calc_display),
        "no_trace_audit": bool(args.no_trace_audit),
        "host": socket.gethostname(),
        "platform": platform.platform(),
    }
    report = build_report(
        models=models, task_ids=[t["id"] for t in tasks], runs=runs,
        baseline=baseline, config=config, timestamp=stamp,
        started_at=started_iso, finished_at=finished_iso,
        final_cleanup=final_cleanup, final_baseline_check=final_baseline_check,
        notes=DEFAULT_NOTES,
    )
    report["argv"] = list(sys.argv[1:] if argv is None else argv)

    try:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        md_out.parent.mkdir(parents=True, exist_ok=True)
        md_out.write_text(render_markdown(report), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(f"[eval] 写报告失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print()
    print(render_console(report))
    print(f"JSON 报告: {json_out}")
    print(f"Markdown 摘要: {md_out}")
    print(f"Trace 目录: {out_dir / 'traces' / stamp}")
    if not final_baseline_check["ok"]:
        print("警告: 评测结束后发现基线用户窗口异常，请查看报告 final_baseline_check。", file=sys.stderr)
    if final_cleanup.get("residual"):
        print("警告: 结束时仍有未能关闭的测试窗口: " + str(final_cleanup["residual"]), file=sys.stderr)

    if args.strict_exit and (report["summary"].get("failed") or 0) > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
