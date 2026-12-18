"""Low-level Windows helpers for Luozi v2's deterministic tools.

This module is self-contained (stdlib + the optional ``uiautomation`` package)
and intentionally has no project-local imports.  It is split in three layers:

* ctypes Win32 wrappers: window enumeration / inspection / focus / close,
  process enumeration / termination and SendInput based keyboard input;
* UI Automation: a single dedicated daemon worker thread owns every UIA/COM
  call.  Callers submit a job and wait with a timeout, so a hung UIA provider
  costs at most ``timeout`` seconds instead of blocking the ToolBox;
* small high level helpers used by :mod:`luozi_v2.tools` (read window text,
  find/click/set text, read the Windows Calculator, verify Explorer contents).

Only Windows is supported; on other platforms the Win32 functions raise
:class:`WinHelpError` and UIA calls raise :class:`UiaUnavailableError`.
"""

from __future__ import annotations

import ctypes
import os
import queue
import subprocess
import threading
import time
from typing import Any, Callable, Iterable, Sequence

IS_WINDOWS = os.name == "nt"

# ---------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------


class WinHelpError(RuntimeError):
    """Base error for the Win32/UIA helper layer."""


class UiaError(WinHelpError):
    """A UI Automation operation failed (provider error, bad control, ...)."""


class UiaUnavailableError(UiaError):
    """UIA is not available (non-Windows / uiautomation not importable)."""


class UiaTimeoutError(UiaError):
    """A UIA job did not finish before the caller's deadline."""


class UiaBusyError(UiaError):
    """The previous UIA job is still running; refuse to pile up more work."""


# ---------------------------------------------------------------------------
# ctypes Win32 layer
# ---------------------------------------------------------------------------

if IS_WINDOWS:  # pragma: no branch - the tools are Windows-only by design
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumWindows.restype = wintypes.BOOL
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowRect.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.AttachThreadInput.restype = wintypes.BOOL
    _user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user32.PostMessageW.restype = wintypes.BOOL
    _user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    _user32.MapVirtualKeyW.restype = wintypes.UINT
    _user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
    _user32.VkKeyScanW.restype = ctypes.c_short
    _user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    _user32.keybd_event.restype = None

    _GET_WINDOW_LONG = getattr(_user32, "GetWindowLongPtrW", None) or _user32.GetWindowLongW
    _GET_WINDOW_LONG.argtypes = [wintypes.HWND, ctypes.c_int]
    _GET_WINDOW_LONG.restype = ctypes.c_ssize_t

    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _kernel32.TerminateProcess.restype = wintypes.BOOL
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel32.Process32FirstW.restype = wintypes.BOOL
    _kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel32.Process32NextW.restype = wintypes.BOOL

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    _user32.SendInput.restype = wintypes.UINT

else:  # pragma: no cover - Windows-only project
    wintypes = None  # type: ignore[assignment]
    _user32 = None
    _kernel32 = None
    _PROCESSENTRY32W = None  # type: ignore[assignment]

WM_CLOSE = 0x0010
SW_SHOW = 5
SW_RESTORE = 9
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x0080
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


def _require_windows() -> None:
    if not IS_WINDOWS or _user32 is None or _kernel32 is None:
        raise WinHelpError("窗口/UIA 相关功能仅支持 Windows 系统")


# ---------------------------------------------------------------------------
# Window access
# ---------------------------------------------------------------------------


def enum_top_windows() -> list[int]:
    """Return all top-level window handles in Z order (unfiltered)."""

    _require_windows()
    collected: list[int] = []

    def _on_window(hwnd: Any, _lparam: Any) -> bool:
        try:
            value = int(hwnd or 0)
        except Exception:
            return True
        if value:
            collected.append(value)
        return True

    callback = _WNDENUMPROC(_on_window)
    try:
        _user32.EnumWindows(callback, 0)
    finally:
        del callback
    return collected


def _as_int_handle(hwnd: Any) -> int:
    try:
        return int(hwnd or 0)
    except Exception:
        return 0


def foreground_hwnd() -> int:
    _require_windows()
    try:
        return _as_int_handle(_user32.GetForegroundWindow())
    except Exception:
        return 0


def is_window(hwnd: int) -> bool:
    if not IS_WINDOWS or _user32 is None:
        return False
    try:
        return bool(_user32.IsWindow(int(hwnd)))
    except Exception:
        return False


def is_window_visible(hwnd: int) -> bool:
    if not IS_WINDOWS or _user32 is None:
        return False
    try:
        return bool(_user32.IsWindowVisible(int(hwnd)))
    except Exception:
        return False


def is_iconic(hwnd: int) -> bool:
    if not IS_WINDOWS or _user32 is None:
        return False
    try:
        return bool(_user32.IsIconic(int(hwnd)))
    except Exception:
        return False


def window_title(hwnd: int) -> str:
    if not IS_WINDOWS or _user32 is None:
        return ""
    try:
        handle = int(hwnd)
        length = int(_user32.GetWindowTextLengthW(handle))
        if length <= 0:
            return ""
        length = min(length, 4096)
        buffer = ctypes.create_unicode_buffer(length + 1)
        copied = int(_user32.GetWindowTextW(handle, buffer, length + 1))
        return buffer.value[:copied] if copied > 0 else buffer.value
    except Exception:
        return ""


def window_class(hwnd: int) -> str:
    if not IS_WINDOWS or _user32 is None:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(256)
        copied = int(_user32.GetClassNameW(int(hwnd), buffer, 256))
        return buffer.value[:copied] if copied > 0 else buffer.value
    except Exception:
        return ""


def window_pid(hwnd: int) -> int:
    if not IS_WINDOWS or _user32 is None:
        return 0
    try:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def window_bounds(hwnd: int) -> dict:
    if not IS_WINDOWS or _user32 is None:
        return {"x": 0, "y": 0, "width": 0, "height": 0}
    try:
        rect = wintypes.RECT()
        if not _user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            return {"x": 0, "y": 0, "width": 0, "height": 0}
        return {
            "x": int(rect.left),
            "y": int(rect.top),
            "width": int(rect.right - rect.left),
            "height": int(rect.bottom - rect.top),
        }
    except Exception:
        return {"x": 0, "y": 0, "width": 0, "height": 0}


def is_tool_window(hwnd: int) -> bool:
    if not IS_WINDOWS or _user32 is None:
        return False
    try:
        exstyle = int(_GET_WINDOW_LONG(int(hwnd), GWL_EXSTYLE))
        return bool(exstyle & WS_EX_TOOLWINDOW)
    except Exception:
        return False


def window_info(hwnd: int, foreground: int | None = None) -> dict:
    """Build the public window record for ``hwnd`` (no visibility filter)."""

    handle = int(hwnd)
    fg = foreground_hwnd() if foreground is None else int(foreground)
    return {
        "hwnd": handle,
        "title": window_title(handle),
        "pid": window_pid(handle),
        "class_name": window_class(handle),
        "bounds": window_bounds(handle),
        "is_foreground": handle == fg and handle != 0,
    }


def _listed_window_record(hwnd: int, fg: int) -> dict | None:
    """Visible, titled, non-toolwindow record used by list_windows()."""

    handle = int(hwnd)
    if handle <= 0 or not is_window_visible(handle):
        return None
    if is_tool_window(handle):
        return None
    title = window_title(handle).strip()
    if not title:
        return None
    return {
        "hwnd": handle,
        "title": title,
        "pid": window_pid(handle),
        "class_name": window_class(handle),
        "bounds": window_bounds(handle),
        "is_foreground": handle == fg,
    }


def list_windows(limit: int = 100) -> list[dict]:
    """Visible top-level windows with non-empty titles, foreground first.

    Same filters as the old Luozi ``system_tools.list_windows``: hidden
    windows, untitled windows and ``WS_EX_TOOLWINDOW`` windows (e.g. the
    shell's "Program Manager" desktop) are excluded.  Minimized windows stay
    listed because Win32 still reports them visible.
    """

    _require_windows()
    fg = foreground_hwnd()
    ordered: list[int] = []
    if fg:
        ordered.append(fg)
    ordered.extend(enum_top_windows())
    seen: set[int] = set()
    windows: list[dict] = []
    for raw in ordered:
        handle = int(raw or 0)
        if handle <= 0 or handle in seen:
            continue
        seen.add(handle)
        record = _listed_window_record(handle, fg)
        if record is None:
            continue
        windows.append(record)
        if limit and len(windows) >= int(limit):
            break
    return windows


def foreground_window() -> dict:
    """Record for the actual foreground window (never filtered)."""

    _require_windows()
    hwnd = foreground_hwnd()
    if hwnd <= 0:
        return {
            "hwnd": 0,
            "title": "",
            "pid": 0,
            "class_name": "",
            "bounds": {"x": 0, "y": 0, "width": 0, "height": 0},
            "is_foreground": False,
        }
    return window_info(hwnd, foreground=hwnd)


def find_window(target: Any) -> dict | None:
    """Resolve ``target`` (None=foreground, int hwnd or title string)."""

    _require_windows()
    if target is None:
        info = foreground_window()
        return info if info.get("hwnd") else None
    if isinstance(target, bool):
        return None
    if isinstance(target, int):
        if target <= 0 or not is_window(target) or not is_window_visible(target):
            return None
        return window_info(target)
    if not isinstance(target, str) or not target.strip():
        return None
    query = target.strip()
    windows = list_windows(limit=0)
    for window in windows:
        if window.get("title") == query:
            return window
    folded = query.casefold()
    for window in windows:
        if str(window.get("title", "")).casefold() == folded:
            return window
    for window in windows:
        if folded in str(window.get("title", "")).casefold():
            return window
    return None


def show_window(hwnd: int, cmd: int) -> bool:
    if not IS_WINDOWS or _user32 is None:
        return False
    try:
        return bool(_user32.ShowWindow(int(hwnd), int(cmd)))
    except Exception:
        return False


def _force_foreground(hwnd: int) -> bool:
    """Best-effort foreground switch that works around the foreground lock."""

    if not IS_WINDOWS or _user32 is None or _kernel32 is None:
        return False
    try:
        target = int(hwnd)
        current_tid = int(_kernel32.GetCurrentThreadId())
        fg = int(_user32.GetForegroundWindow() or 0)
        fg_tid = int(_user32.GetWindowThreadProcessId(fg, None)) if fg else 0
        target_tid = int(_user32.GetWindowThreadProcessId(target, None))
        attached: list[int] = []
        for tid in (fg_tid, target_tid):
            if not tid or tid == current_tid or tid in attached:
                continue
            try:
                if _user32.AttachThreadInput(current_tid, tid, True):
                    attached.append(tid)
            except Exception:
                pass
        try:
            try:
                _user32.BringWindowToTop(target)
            except Exception:
                pass
            ok = bool(_user32.SetForegroundWindow(target))
        finally:
            for tid in attached:
                try:
                    _user32.AttachThreadInput(current_tid, tid, False)
                except Exception:
                    pass
        return ok
    except Exception:
        return False


def wait_foreground(hwnd: int, timeout: float = 2.0) -> bool:
    """Poll until ``hwnd`` is the foreground window or ``timeout`` expires."""

    if not IS_WINDOWS or _user32 is None:
        return False
    handle = int(hwnd)
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if foreground_hwnd() == handle:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.08)


def focus_window(hwnd: int, timeout: float = 2.5) -> bool:
    """Bring an existing window to the foreground; returns the real result."""

    if not IS_WINDOWS or _user32 is None:
        return False
    handle = int(hwnd)
    if handle <= 0 or not is_window(handle):
        return False
    if foreground_hwnd() == handle:
        return True
    try:
        if is_iconic(handle):
            show_window(handle, SW_RESTORE)
        else:
            show_window(handle, SW_SHOW)
        _user32.BringWindowToTop(handle)
        _user32.SetForegroundWindow(handle)
    except Exception:
        pass
    if wait_foreground(handle, min(max(0.2, float(timeout) * 0.6), 1.5)):
        return True
    _force_foreground(handle)
    return wait_foreground(handle, max(0.3, float(timeout) * 0.5))


def post_close(hwnd: int) -> bool:
    """Post WM_CLOSE to a window (never blocks on a hung app)."""

    if not IS_WINDOWS or _user32 is None:
        return False
    try:
        return bool(_user32.PostMessageW(int(hwnd), WM_CLOSE, 0, 0))
    except Exception:
        return False


def _proc_name_from_pid(pid: int) -> str:
    if not IS_WINDOWS or _kernel32 is None or not pid:
        return ""
    handle = None
    try:
        handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return os.path.basename(buffer.value)
        return ""
    except Exception:
        return ""
    finally:
        if handle:
            try:
                _kernel32.CloseHandle(handle)
            except Exception:
                pass


def process_name(pid: int) -> str:
    """Executable basename for ``pid`` ('' when it cannot be opened)."""

    return _proc_name_from_pid(int(pid or 0))


def list_processes() -> list[dict]:
    """All processes via a Toolhelp snapshot: [{pid, ppid, name}]."""

    _require_windows()
    assert _kernel32 is not None and _PROCESSENTRY32W is not None
    snapshot = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or int(snapshot) == _INVALID_HANDLE_VALUE:
        return []
    out: list[dict] = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            out.append(
                {
                    "pid": int(entry.th32ProcessID),
                    "ppid": int(entry.th32ParentProcessID),
                    "name": str(entry.szExeFile),
                }
            )
            ok = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        try:
            _kernel32.CloseHandle(snapshot)
        except Exception:
            pass
    return out


def terminate_process(pid: int) -> bool:
    """Terminate one process; never terminates the current process."""

    if not IS_WINDOWS or _kernel32 is None:
        return False
    pid = int(pid or 0)
    if pid <= 0 or pid == os.getpid():
        return False
    handle = None
    try:
        handle = _kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
        if not handle:
            return False
        return bool(_kernel32.TerminateProcess(handle, 1))
    except Exception:
        return False
    finally:
        if handle:
            try:
                _kernel32.CloseHandle(handle)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Keyboard input (SendInput for literal Unicode text, keybd_event for keys)
# ---------------------------------------------------------------------------

_VK_ALIASES: dict[str, int] = {
    "CTRL": 0x11,
    "CONTROL": 0x11,
    "LCTRL": 0xA2,
    "RCTRL": 0xA3,
    "SHIFT": 0x10,
    "LSHIFT": 0xA0,
    "RSHIFT": 0xA1,
    "ALT": 0x12,
    "MENU": 0x12,
    "LALT": 0xA4,
    "RALT": 0xA5,
    "WIN": 0x5B,
    "LWIN": 0x5B,
    "RWIN": 0x5C,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "TAB": 0x09,
    "SPACE": 0x20,
    "BACK": 0x08,
    "BACKSPACE": 0x08,
    "DEL": 0x2E,
    "DELETE": 0x2E,
    "INS": 0x2D,
    "INSERT": 0x2D,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PGUP": 0x21,
    "PRIOR": 0x21,
    "PAGEDOWN": 0x22,
    "PGDN": 0x22,
    "NEXT": 0x22,
    "UP": 0x26,
    "ARROWUP": 0x26,
    "DOWN": 0x28,
    "ARROWDOWN": 0x28,
    "LEFT": 0x25,
    "ARROWLEFT": 0x25,
    "RIGHT": 0x27,
    "ARROWRIGHT": 0x27,
    "PRINTSCREEN": 0x2C,
    "PRTSC": 0x2C,
    "SNAPSHOT": 0x2C,
    "PAUSE": 0x13,
    "BREAK": 0x13,
    "CAPSLOCK": 0x14,
    "CAPITAL": 0x14,
    "NUMLOCK": 0x90,
    "SCROLLLOCK": 0x91,
    "APPS": 0x5D,
    "CONTEXTMENU": 0x5D,
    "MULTIPLY": 0x6A,
    "ADD": 0x6B,
    "SUBTRACT": 0x6D,
    "DECIMAL": 0x6E,
    "DIVIDE": 0x6F,
    "PLUS": 0xBB,
    "MINUS": 0xBD,
    "COMMA": 0xBC,
    "PERIOD": 0xBE,
}
for _i in range(1, 25):
    _VK_ALIASES[f"F{_i}"] = 0x6F + _i
for _i in range(0, 10):
    _VK_ALIASES[f"NUMPAD{_i}"] = 0x60 + _i
del _i

_MODIFIER_NAMES = {
    "CTRL",
    "CONTROL",
    "LCTRL",
    "RCTRL",
    "SHIFT",
    "LSHIFT",
    "RSHIFT",
    "ALT",
    "MENU",
    "LALT",
    "RALT",
    "WIN",
    "LWIN",
    "RWIN",
}
# Keys that need KEYEVENTF_EXTENDEDKEY in keybd_event.
_EXTENDED_VKS = {
    0x21,
    0x22,
    0x23,
    0x24,
    0x25,
    0x26,
    0x27,
    0x28,
    0x2C,
    0x2D,
    0x2E,
    0x5B,
    0x5C,
    0x5D,
    0x6F,
    0x90,
    0xA3,
    0xA5,
    0xA6,
    0xA7,
    0xA8,
    0xA9,
    0xAA,
    0xAB,
    0xAC,
    0xAD,
    0xAE,
    0xAF,
    0xB0,
    0xB1,
    0xB2,
    0xB3,
}


def _vk_token(token: str) -> tuple[int, bool]:
    """Resolve one key token to (virtual-key code, needs_shift)."""

    if not IS_WINDOWS or _user32 is None:
        raise WinHelpError("键盘输入仅支持 Windows 系统")
    raw = str(token or "").strip()
    if not raw:
        raise WinHelpError("按键名不能为空")
    key = raw.upper().replace("_", "").replace("-", "").replace(" ", "")
    if key == "PLUS" and raw == "+":
        return 0xBB, True
    if key in _VK_ALIASES:
        return _VK_ALIASES[key], False
    if len(raw) == 1:
        ch = raw
        if "A" <= ch.upper() <= "Z" or "0" <= ch <= "9":
            return ord(ch.upper()), False
        try:
            res = int(_user32.VkKeyScanW(wintypes.WCHAR(ch)))
        except Exception:
            res = -1
        if res != -1 and (res & 0xFF) not in (0, 0xFF):
            return int(res & 0xFF), bool((res >> 8) & 0x01)
    raise WinHelpError(f"不支持的按键：{raw!r}")


def parse_key_combo(keys: str) -> tuple[list[int], int, bool]:
    """Parse ``"ctrl+shift+esc"`` style combos into (modifier vks, main vk, need_shift)."""

    if not isinstance(keys, str) or not keys.strip():
        raise WinHelpError("keys 必须是非空字符串，如 escape / enter / ctrl+l / alt+tab")
    raw = keys.strip()
    # A trailing literal '+' means the plus key, e.g. "ctrl++".
    plus_as_key = raw.endswith("++")
    body = raw[:-2] if plus_as_key else raw
    parts = [p.strip() for p in body.split("+") if p.strip()]
    if plus_as_key:
        parts.append("+")
    if not parts:
        raise WinHelpError(f"无法解析按键：{keys!r}")
    modifiers: list[int] = []
    for token in parts[:-1]:
        norm = token.upper().replace("_", "").replace("-", "").replace(" ", "")
        if norm not in _MODIFIER_NAMES:
            raise WinHelpError(f"组合键中的 {token!r} 不是修饰键（只支持 ctrl/shift/alt/win + 一个主键）")
        modifiers.append(_vk_token(token)[0])
    main_token = parts[-1]
    norm_main = main_token.upper().replace("_", "").replace("-", "").replace(" ", "")
    if norm_main in _MODIFIER_NAMES:
        raise WinHelpError(f"组合键缺少主键：{keys!r}")
    main_vk, need_shift = _vk_token(main_token)
    return modifiers, main_vk, need_shift


def _key_event(vk: int, down: bool) -> None:
    if not IS_WINDOWS or _user32 is None:
        return
    scan = int(_user32.MapVirtualKeyW(int(vk), 0))
    flags = 0 if down else 0x0002
    if int(vk) in _EXTENDED_VKS:
        flags |= 0x0001
    _user32.keybd_event(int(vk), scan, flags, 0)


def send_key_combo(keys: str, settle: float = 0.03) -> None:
    """Send one key or modifier combo to the current foreground window."""

    _require_windows()
    modifiers, main_vk, need_shift = parse_key_combo(keys)
    if need_shift:
        modifiers = [0x10] + modifiers
    pressed: list[int] = []
    try:
        for vk in modifiers:
            _key_event(vk, True)
            pressed.append(vk)
            time.sleep(0.012)
        _key_event(main_vk, True)
        time.sleep(0.035)
        _key_event(main_vk, False)
        time.sleep(0.02)
    finally:
        for vk in reversed(pressed):
            try:
                _key_event(vk, False)
            except Exception:
                pass
            time.sleep(0.012)
    if settle > 0:
        time.sleep(settle)


def _send_unicode_unit(unit: int) -> None:
    if not IS_WINDOWS or _user32 is None:
        raise WinHelpError("文本输入仅支持 Windows 系统")
    down = _INPUT(type=1, ki=_KEYBDINPUT(0, int(unit), 0x0004, 0, 0))
    up = _INPUT(type=1, ki=_KEYBDINPUT(0, int(unit), 0x0004 | 0x0002, 0, 0))
    array = (_INPUT * 2)(down, up)
    sent = int(_user32.SendInput(2, array, ctypes.sizeof(_INPUT)))
    if sent != 2:
        raise WinHelpError("SendInput 未能注入文本（可能被前台窗口或权限阻止）")


def send_text(text: str, interval: float = 0.012) -> None:
    """Type literal text (Unicode) into the current foreground window."""

    _require_windows()
    if not isinstance(text, str):
        raise WinHelpError("text 必须是字符串")
    for ch in text:
        if ch == "\r":
            continue
        if ch == "\n":
            _key_event(0x0D, True)
            time.sleep(0.03)
            _key_event(0x0D, False)
            time.sleep(0.03)
        elif ch == "\t":
            _key_event(0x09, True)
            time.sleep(0.025)
            _key_event(0x09, False)
            time.sleep(0.02)
        else:
            raw = ch.encode("utf-16-le")
            for offset in range(0, len(raw), 2):
                unit = int.from_bytes(raw[offset : offset + 2], "little")
                _send_unicode_unit(unit)
            time.sleep(max(0.0, float(interval)))
    time.sleep(0.03)


# ---------------------------------------------------------------------------
# UI Automation: one dedicated worker thread with timeouts
# ---------------------------------------------------------------------------

_UIA_MAX_CHARS = 60000
_UIA_MAX_ELEMENTS = 3000
_UIA_MAX_DEPTH = 14
_UIA_SEARCH_TIMEOUT = 2.0

_UIA_CACHE: dict[str, Any] = {"module": None, "attempted": False, "error": ""}
_UIA_CACHE_LOCK = threading.Lock()


def _import_uia() -> Any:
    module = _UIA_CACHE.get("module")
    if module is not None:
        return module
    with _UIA_CACHE_LOCK:
        module = _UIA_CACHE.get("module")
        if module is not None:
            return module
        if _UIA_CACHE.get("attempted"):
            raise UiaUnavailableError(str(_UIA_CACHE.get("error") or "UIA 不可用"))
        _UIA_CACHE["attempted"] = True
        try:
            import uiautomation as uia  # type: ignore[import-not-found]
        except Exception as exc:  # pragma: no cover - depends on env
            message = f"UI Automation 不可用：无法导入 uiautomation（{exc}）；请确认 Python 环境已安装 uiautomation>=2.0.29"
            _UIA_CACHE["error"] = message
            raise UiaUnavailableError(message) from exc
        _UIA_CACHE["module"] = uia
        _UIA_CACHE["error"] = ""
        return uia


class _UiaJob:
    __slots__ = ("fn", "args", "kwargs", "done", "result", "error")

    def __init__(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> None:
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.done = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None


class _UiaWorker:
    """Daemon thread that owns every UIA/COM call; callers wait with a timeout."""

    def __init__(self) -> None:
        self._queue: "queue.Queue[_UiaJob | None]" = queue.Queue()
        self._lock = threading.Lock()
        self._busy = False
        self._thread = threading.Thread(target=self._run, name="luozi-v2-uia", daemon=True)
        self._thread.start()

    def alive(self) -> bool:
        return self._thread.is_alive()

    def submit(self, fn: Callable[..., Any], timeout: float, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            if self._busy:
                raise UiaBusyError("UIA 工作线程正忙：上一次 UIA 调用尚未返回，请稍后重试")
            self._busy = True
        job = _UiaJob(fn, args, kwargs)
        self._queue.put(job)
        if not job.done.wait(max(0.05, float(timeout))):
            raise UiaTimeoutError(
                f"UIA 调用超时（超过 {float(timeout):g} 秒未返回）；目标窗口可能无响应或界面树过大"
            )
        if job.error is not None:
            raise job.error
        return job.result

    def _release(self) -> None:
        with self._lock:
            self._busy = False

    def close(self, timeout: float = 1.0) -> None:
        try:
            self._queue.put_nowait(None)
        except Exception:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout)

    def _run(self) -> None:
        uia: Any = None
        initialized = False
        fatal: BaseException | None = None
        try:
            try:
                uia = _import_uia()
                init = getattr(uia, "InitializeUIAutomationInCurrentThread", None)
                if callable(init):
                    init()
                    initialized = True
                set_timeout = getattr(uia, "SetGlobalSearchTimeout", None)
                if callable(set_timeout):
                    set_timeout(_UIA_SEARCH_TIMEOUT)
            except BaseException as exc:  # noqa: BLE001 - forward any init failure
                fatal = exc if isinstance(exc, UiaError) else UiaUnavailableError(
                    f"UIA 初始化失败：{type(exc).__name__}: {exc}"
                )
            while True:
                job = self._queue.get()
                if job is None:
                    break
                try:
                    if fatal is not None:
                        raise fatal
                    job.result = job.fn(uia, *job.args, **job.kwargs)
                except BaseException as exc:  # noqa: BLE001 - never let the worker die
                    if isinstance(exc, UiaError):
                        job.error = exc
                    else:
                        job.error = UiaError(f"UIA 操作失败：{type(exc).__name__}: {exc}")
                finally:
                    # Clear busy before waking the caller so an immediate next
                    # call does not race into a spurious "busy".
                    self._release()
                    job.done.set()
        finally:
            self._release()
            if initialized and uia is not None:
                uninit = getattr(uia, "UninitializeUIAutomationInCurrentThread", None)
                if callable(uninit):
                    try:
                        uninit()
                    except Exception:
                        pass


_UIA_WORKER: _UiaWorker | None = None
_UIA_WORKER_LOCK = threading.Lock()


def _get_uia_worker() -> _UiaWorker:
    global _UIA_WORKER
    with _UIA_WORKER_LOCK:
        worker = _UIA_WORKER
        if worker is None or not worker.alive():
            worker = _UiaWorker()
            _UIA_WORKER = worker
        return worker


def stop_uia_worker(timeout: float = 1.0) -> None:
    """Stop the shared UIA worker thread (tests / process shutdown)."""

    global _UIA_WORKER
    with _UIA_WORKER_LOCK:
        worker = _UIA_WORKER
        _UIA_WORKER = None
    if worker is not None:
        worker.close(timeout)


# -- text extraction --------------------------------------------------------


def _normalize_ws(value: Any) -> str:
    try:
        return " ".join(str(value).split())
    except Exception:
        return ""


class _TextCollector:
    """Ordered, de-duplicating text collector bounded by ``max_chars``."""

    def __init__(self, max_chars: int) -> None:
        self.max_chars = max(0, int(max_chars))
        self.blocks: list[str] = []
        self._block_keys: set[str] = set()
        self._seen_lines: set[str] = set()
        self.total = 0

    def is_full(self) -> bool:
        return self.total >= self.max_chars

    def add(self, raw: Any) -> bool:
        if raw is None:
            return False
        try:
            text = str(raw).strip()
        except Exception:
            return False
        if not text:
            return False
        norm = _normalize_ws(text)
        if not norm or norm in self._block_keys:
            return False
        lines = [_normalize_ws(line) for line in text.splitlines()]
        lines = [line for line in lines if line]
        if lines and all(line in self._seen_lines for line in lines):
            return False
        self.blocks.append(text)
        self._block_keys.add(norm)
        self._seen_lines.update(lines)
        self.total += len(text) + (1 if len(self.blocks) > 1 else 0)
        return True

    def text(self) -> str:
        if self.max_chars <= 0:
            return ""
        return "\n".join(self.blocks)[: self.max_chars]


def _get_pattern(ctrl: Any, uia: Any, pattern_name: str) -> Any:
    pattern_id = getattr(getattr(uia, "PatternId", None), pattern_name, None)
    if pattern_id is None:
        return None
    getter = getattr(ctrl, "GetPattern", None)
    if not callable(getter):
        return None
    try:
        return getter(pattern_id)
    except Exception:
        return None


def _pattern_value(ctrl: Any, uia: Any, pattern_name: str) -> str:
    pattern = _get_pattern(ctrl, uia, pattern_name)
    if pattern is None:
        return ""
    try:
        value = pattern.Value
    except Exception:
        return ""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    try:
        return str(value).strip()
    except Exception:
        return ""


def _pattern_text(ctrl: Any, uia: Any, read_limit: int) -> str:
    pattern = _get_pattern(ctrl, uia, "TextPattern")
    if pattern is None:
        return ""
    try:
        document_range = pattern.DocumentRange
        getter = getattr(document_range, "GetText", None)
        if not callable(getter):
            return ""
        raw = getter(int(read_limit))
    except Exception:
        return ""
    if raw is None:
        return ""
    return raw if isinstance(raw, str) else str(raw)


def _consume_control(ctrl: Any, uia: Any, collector: _TextCollector, read_limit: int) -> None:
    """Append a control's Name / Value / Text to the collector."""

    try:
        name = ctrl.Name
    except Exception:
        name = ""
    if name is not None:
        try:
            if str(name).strip():
                collector.add(name)
        except Exception:
            pass
    if collector.is_full():
        return
    value = _pattern_value(ctrl, uia, "ValuePattern")
    if value:
        collector.add(value)
    if collector.is_full():
        return
    text = _pattern_text(ctrl, uia, read_limit)
    if text:
        collector.add(text)
    if collector.is_full():
        return
    if not value:
        legacy = _pattern_value(ctrl, uia, "LegacyIAccessiblePattern")
        if legacy:
            collector.add(legacy)


def _walk_text(uia: Any, root: Any, max_chars: int, *, want_scroll: bool = False) -> tuple[_TextCollector, list[str], Any]:
    """Walk the tree in display order; skip password controls and their subtrees."""

    collector = _TextCollector(max_chars)
    names: list[str] = []
    scroll = None
    read_limit = min(max_chars + 1, _UIA_MAX_CHARS + 1)
    visited = 0
    skip_depth: int | None = None
    try:
        walker = uia.WalkControl(root, includeTop=True, maxDepth=_UIA_MAX_DEPTH)
        for ctrl, depth in walker:
            if collector.is_full() or visited >= _UIA_MAX_ELEMENTS:
                break
            visited += 1
            try:
                depth_int = int(depth)
            except Exception:
                depth_int = 0
            if skip_depth is not None:
                if depth_int > skip_depth:
                    continue
                skip_depth = None
            try:
                is_password = bool(ctrl.IsPassword)
            except Exception:
                # Cannot prove it is not a password field: skip it and its subtree.
                skip_depth = depth_int
                continue
            if is_password:
                skip_depth = depth_int
                continue
            try:
                name = str(ctrl.Name or "").strip()
            except Exception:
                name = ""
            if name:
                names.append(name)
            _consume_control(ctrl, uia, collector, read_limit)
            if want_scroll and scroll is None:
                try:
                    if str(getattr(ctrl, "ControlTypeName", "")) == "ListControl":
                        pattern = ctrl.GetPattern(uia.PatternId.ScrollPattern)
                        if (
                            pattern is not None
                            and pattern.VerticallyScrollable
                            and 0 < float(pattern.VerticalViewSize) < 99.0
                        ):
                            scroll = pattern
                except Exception:
                    pass
    except Exception as exc:
        if not collector.blocks and not names:
            raise UiaError(f"遍历 UIA 控件失败：{type(exc).__name__}: {exc}") from exc
        # Partial text is still useful; stop walking and return what we have.
    return collector, names, scroll


def _uia_root(uia: Any, hwnd: int) -> Any:
    try:
        root = uia.ControlFromHandle(int(hwnd))
    except Exception as exc:
        raise UiaError(f"无法获取窗口的 UIA 根控件（窗口可能已关闭或权限不足）：{type(exc).__name__}: {exc}") from exc
    if root is None:
        raise UiaError("无法获取窗口的 UIA 根控件（窗口可能已关闭、权限不足或被拒绝访问）")
    return root


def _job_read_text(uia: Any, hwnd: int, max_chars: int) -> str:
    root = _uia_root(uia, hwnd)
    collector, _names, _scroll = _walk_text(uia, root, max_chars)
    return collector.text()


def uia_read_text(hwnd: int, max_chars: int = 3000, timeout: float = 6.0) -> str:
    """Read a window's UIA text (Name/Value/Text in display order, truncated)."""

    limit = max(0, min(int(max_chars), _UIA_MAX_CHARS))
    return _get_uia_worker().submit(_job_read_text, timeout, int(hwnd), limit)


# -- control search / find / click / set text --------------------------------


def _norm_control_type(value: Any) -> str:
    text = "".join(str(value or "").split()).casefold()
    if text.endswith("control"):
        text = text[: -len("control")]
    return text


def _norm_match_text(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _rect_of(ctrl: Any) -> dict:
    try:
        rect = ctrl.BoundingRectangle
        left = int(rect.left)
        top = int(rect.top)
        right = int(rect.right)
        bottom = int(rect.bottom)
        if right < left or bottom < top:
            return {"x": 0, "y": 0, "width": 0, "height": 0}
        return {"x": left, "y": top, "width": right - left, "height": bottom - top}
    except Exception:
        return {"x": 0, "y": 0, "width": 0, "height": 0}


def _ctrl_name(ctrl: Any) -> str:
    try:
        return str(ctrl.Name or "")
    except Exception:
        return ""


def _ctrl_type(ctrl: Any) -> str:
    try:
        return str(ctrl.ControlTypeName or "")
    except Exception:
        return ""


def _ctrl_aid(ctrl: Any) -> str:
    try:
        return str(ctrl.AutomationId or "")
    except Exception:
        return ""


def _ctrl_meta(ctrl: Any) -> dict:
    meta: dict[str, Any] = {
        "name": _ctrl_name(ctrl),
        "control_type": _ctrl_type(ctrl),
        "automation_id": _ctrl_aid(ctrl),
        "rect": _rect_of(ctrl),
    }
    try:
        native = int(ctrl.NativeWindowHandle or 0)
    except Exception:
        native = 0
    if native:
        meta["hwnd"] = native
    return meta


def _ctrl_usable(ctrl: Any) -> bool:
    try:
        if not bool(ctrl.IsEnabled):
            return False
    except Exception:
        pass
    try:
        if bool(ctrl.IsOffscreen):
            return False
    except Exception:
        pass
    rect = _rect_of(ctrl)
    return rect["width"] > 0 and rect["height"] > 0


def _matches_control(
    ctrl: Any,
    *,
    name: str | None,
    control_type: str | None,
    exact: bool,
    automation_id: str | None,
) -> bool:
    if automation_id is not None:
        if _ctrl_aid(ctrl) != str(automation_id):
            return False
    if control_type is not None:
        if _norm_control_type(_ctrl_type(ctrl)) != _norm_control_type(control_type):
            return False
    if name is not None:
        want = _norm_match_text(name)
        got = _norm_match_text(_ctrl_name(ctrl))
        if exact:
            if got != want:
                return False
        elif not want or want not in got:
            return False
    return True


def _collect_matching(
    uia: Any,
    root: Any,
    *,
    name: str | None,
    control_type: str | None,
    exact: bool,
    automation_id: str | None,
    limit: int = 40,
) -> list[Any]:
    matches: list[Any] = []
    visited = 0
    skip_depth: int | None = None
    try:
        walker = uia.WalkControl(root, includeTop=False, maxDepth=_UIA_MAX_DEPTH)
        for ctrl, depth in walker:
            if len(matches) >= limit or visited >= _UIA_MAX_ELEMENTS:
                break
            visited += 1
            try:
                depth_int = int(depth)
            except Exception:
                depth_int = 0
            if skip_depth is not None:
                if depth_int > skip_depth:
                    continue
                skip_depth = None
            try:
                is_password = bool(ctrl.IsPassword)
            except Exception:
                skip_depth = depth_int
                continue
            if is_password:
                skip_depth = depth_int
                continue
            try:
                if _matches_control(
                    ctrl,
                    name=name,
                    control_type=control_type,
                    exact=exact,
                    automation_id=automation_id,
                ):
                    matches.append(ctrl)
            except Exception:
                continue
    except Exception as exc:
        raise UiaError(f"遍历 UIA 控件失败：{type(exc).__name__}: {exc}") from exc
    return matches


def _describe_filter(name: str | None, control_type: str | None, automation_id: str | None) -> str:
    parts = []
    if name is not None:
        parts.append(f"name≈{name!r}")
    if control_type is not None:
        parts.append(f"control_type={control_type!r}")
    if automation_id is not None:
        parts.append(f"automation_id={automation_id!r}")
    return "，".join(parts) or "（无过滤条件）"


def _job_find(
    uia: Any,
    hwnd: int,
    name: str | None,
    control_type: str | None,
    exact: bool,
    automation_id: str | None,
    max_results: int,
) -> list[dict]:
    root = _uia_root(uia, hwnd)
    matches = _collect_matching(
        uia,
        root,
        name=name,
        control_type=control_type,
        exact=exact,
        automation_id=automation_id,
        limit=max_results,
    )
    return [_ctrl_meta(ctrl) for ctrl in matches]


def uia_find(
    hwnd: int,
    *,
    name: str | None = None,
    control_type: str | None = None,
    exact: bool = False,
    automation_id: str | None = None,
    max_results: int = 20,
    timeout: float = 8.0,
) -> list[dict]:
    result = _get_uia_worker().submit(
        _job_find,
        timeout,
        int(hwnd),
        name,
        control_type,
        bool(exact),
        automation_id,
        max(1, int(max_results)),
    )
    return list(result or [])


def _job_click(
    uia: Any,
    hwnd: int,
    name: str | None,
    control_type: str | None,
    exact: bool,
    automation_id: str | None,
) -> dict:
    root = _uia_root(uia, hwnd)
    matches = _collect_matching(
        uia,
        root,
        name=name,
        control_type=control_type,
        exact=exact,
        automation_id=automation_id,
        limit=40,
    )
    if not matches:
        raise UiaError(f"未找到匹配的 UIA 控件（{_describe_filter(name, control_type, automation_id)}）")
    pick = next((ctrl for ctrl in matches if _ctrl_usable(ctrl)), None) or matches[0]
    meta = _ctrl_meta(pick)
    method = ""
    invoke = _get_pattern(pick, uia, "InvokePattern")
    if invoke is not None:
        try:
            ok = invoke.Invoke()
            if ok is False:
                raise UiaError("InvokePattern.Invoke 返回 False")
            method = "invoke"
        except UiaError:
            raise
        except Exception:
            method = ""
    if not method:
        rect = meta["rect"]
        if rect["width"] <= 0 or rect["height"] <= 0:
            raise UiaError("控件不支持 Invoke 且没有可点击区域（rect 为空），无法点击")
        try:
            pick.Click(waitTime=0.15)
            method = "click"
        except Exception as exc:
            raise UiaError(f"Invoke/Click 均失败：{type(exc).__name__}: {exc}") from exc
    time.sleep(0.12)
    meta["method"] = method
    return meta


def uia_click(
    hwnd: int,
    *,
    name: str | None = None,
    control_type: str | None = None,
    exact: bool = False,
    automation_id: str | None = None,
    timeout: float = 8.0,
) -> dict:
    result = _get_uia_worker().submit(
        _job_click, timeout, int(hwnd), name, control_type, bool(exact), automation_id
    )
    return dict(result or {})


def _job_set_text(
    uia: Any,
    hwnd: int,
    name: str | None,
    control_type: str | None,
    exact: bool,
    automation_id: str | None,
    text: str,
) -> dict:
    root = _uia_root(uia, hwnd)
    matches = _collect_matching(
        uia,
        root,
        name=name,
        control_type=control_type,
        exact=exact,
        automation_id=automation_id,
        limit=40,
    )
    if not matches:
        raise UiaError(f"未找到匹配的 UIA 控件（{_describe_filter(name, control_type, automation_id)}）")
    pick = None
    pattern = None
    for ctrl in matches:
        candidate = _get_pattern(ctrl, uia, "ValuePattern")
        if candidate is not None and _ctrl_usable(ctrl):
            pick = ctrl
            pattern = candidate
            break
    if pick is None:
        for ctrl in matches:
            candidate = _get_pattern(ctrl, uia, "ValuePattern")
            if candidate is not None:
                pick = ctrl
                pattern = candidate
                break
    if pick is None or pattern is None:
        return {
            "ok": False,
            "error": "匹配到的控件不支持 ValuePattern（请改用 uia_click + type_text）",
            "control": _ctrl_meta(matches[0]),
        }
    meta = _ctrl_meta(pick)
    try:
        read_only = bool(pattern.IsReadOnly)
    except Exception:
        read_only = False
    if read_only:
        return {"ok": False, "error": "控件为只读（ValuePattern.IsReadOnly=True），无法设置文本", "control": meta}
    try:
        set_returned = bool(pattern.SetValue(text))
    except Exception as exc:
        return {
            "ok": False,
            "error": f"ValuePattern.SetValue 调用失败：{type(exc).__name__}: {exc}",
            "control": meta,
        }
    time.sleep(0.12)
    readback: str | None
    try:
        value = pattern.Value
        readback = None if value is None else str(value)
    except Exception:
        readback = None
    verified = bool(readback is not None and readback == text)
    return {
        "ok": True,
        "method": "value_pattern",
        "control": meta,
        "text": text,
        "readback": readback,
        "set_returned": set_returned,
        "verified": verified,
    }


def uia_set_text(
    hwnd: int,
    *,
    name: str | None = None,
    control_type: str | None = None,
    exact: bool = False,
    automation_id: str | None = None,
    text: str,
    timeout: float = 8.0,
) -> dict:
    result = _get_uia_worker().submit(
        _job_set_text, timeout, int(hwnd), name, control_type, bool(exact), automation_id, str(text)
    )
    return dict(result or {})


def uia_close_window(hwnd: int, timeout: float = 2.5) -> dict:
    """Try the UIA WindowPattern.Close() as a gentle close fallback."""

    def _job(uia: Any, handle: int) -> dict:
        root = _uia_root(uia, handle)
        pattern = _get_pattern(root, uia, "WindowPattern")
        if pattern is None:
            return {"ok": False, "error": "窗口不支持 WindowPattern"}
        try:
            pattern.Close()
            return {"ok": True, "method": "window_pattern_close"}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        result = _get_uia_worker().submit(_job, timeout, int(hwnd))
        return dict(result or {})
    except UiaError as exc:
        return {"ok": False, "error": str(exc)}


# -- Windows Calculator helpers ----------------------------------------------


def _job_read_calc(uia: Any, hwnd: int) -> dict:
    root = _uia_root(uia, hwnd)
    out = {"expression": "", "results": "", "output": "", "text_container": ""}
    try:
        walker = uia.WalkControl(root, includeTop=False, maxDepth=_UIA_MAX_DEPTH)
        for ctrl, _depth in walker:
            try:
                aid = str(ctrl.AutomationId or "")
            except Exception:
                continue
            if aid not in ("CalculatorExpression", "CalculatorResults", "NormalOutput", "TextContainer"):
                continue
            name = _ctrl_name(ctrl)
            if aid == "NormalOutput" and not out["output"]:
                out["output"] = name
            elif aid == "CalculatorResults" and not out["results"]:
                out["results"] = name
            elif aid == "CalculatorExpression" and not out["expression"]:
                out["expression"] = name
            elif aid == "TextContainer" and not out["text_container"]:
                out["text_container"] = name
            if out["output"] and out["results"] and out["expression"] and out["text_container"]:
                break
    except Exception as exc:
        raise UiaError(f"读取计算器 UIA 失败：{type(exc).__name__}: {exc}") from exc
    display = out["output"].strip() or out["text_container"].strip()
    if not display:
        results = out["results"]
        for marker in ("显示为", "Display is", "Displayed", "显示"):
            if marker in results:
                display = results.split(marker, 1)[1].strip()
                break
    out["display"] = display
    return out


def uia_read_calc(hwnd: int, timeout: float = 3.0) -> dict:
    result = _get_uia_worker().submit(_job_read_calc, timeout, int(hwnd))
    return dict(result or {})


def _job_invoke_ids(uia: Any, hwnd: int, automation_ids: Sequence[str]) -> list[dict]:
    root = _uia_root(uia, hwnd)
    wanted = set(str(a) for a in automation_ids)
    mapping: dict[str, Any] = {}
    try:
        walker = uia.WalkControl(root, includeTop=False, maxDepth=_UIA_MAX_DEPTH)
        for ctrl, _depth in walker:
            try:
                aid = str(ctrl.AutomationId or "")
            except Exception:
                continue
            if aid in wanted and aid not in mapping:
                mapping[aid] = ctrl
                if len(mapping) >= len(wanted):
                    break
    except Exception as exc:
        raise UiaError(f"遍历计算器按钮失败：{type(exc).__name__}: {exc}") from exc
    results: list[dict] = []
    for aid in automation_ids:
        ctrl = mapping.get(str(aid))
        if ctrl is None:
            results.append({"id": str(aid), "ok": False, "error": "未找到该按钮"})
            continue
        try:
            invoke = _get_pattern(ctrl, uia, "InvokePattern")
            if invoke is not None:
                ok = invoke.Invoke()
                if ok is False:
                    raise UiaError("InvokePattern.Invoke 返回 False")
            else:
                ctrl.Click(waitTime=0.08)
            results.append({"id": str(aid), "ok": True, "name": _ctrl_name(ctrl)})
        except Exception as exc:
            results.append({"id": str(aid), "ok": False, "error": f"{type(exc).__name__}: {exc}"})
        time.sleep(0.09)
    return results


def uia_invoke_ids(hwnd: int, automation_ids: Sequence[str], timeout: float = 15.0) -> list[dict]:
    result = _get_uia_worker().submit(_job_invoke_ids, timeout, int(hwnd), list(automation_ids))
    return list(result or [])


# -- Windows Explorer helpers -------------------------------------------------


def _job_explorer_verify(
    uia: Any,
    hwnd: int,
    must_contain: Sequence[str],
    path_markers: Sequence[str],
    max_chars: int,
) -> dict:
    """Collect Explorer UIA text (scrolling the items list if virtualized).

    File lists in Windows 11 Explorer are virtualized: only the visible rows
    exist in the UIA tree.  If not every expected filename is found on the
    first pass, scroll the items ListControl ("项目视图") through several
    positions, union the collected control names, then scroll back to top.
    """

    root = _uia_root(uia, hwnd)
    expected = [str(n) for n in must_contain]

    def _missing(seen: set[str], text: str) -> list[str]:
        return [n for n in expected if n not in seen and n not in text]

    collector, names, scroll = _walk_text(uia, root, max_chars, want_scroll=True)
    seen: set[str] = set(names)
    texts: list[str] = [collector.text()]
    rounds = 0
    scrolled = False
    if _missing(seen, texts[-1]) and scroll is not None:
        for pct in (100.0, 40.0, 70.0, 20.0, 55.0, 85.0):
            if not _missing(seen, texts[-1]) or rounds >= 6:
                break
            try:
                scroll.SetScrollPercent(-1, pct)
            except Exception:
                break
            time.sleep(0.55)
            try:
                c2, n2, _s2 = _walk_text(uia, root, max_chars)
            except Exception:
                continue
            texts.append(c2.text())
            seen.update(n2)
            rounds += 1
            scrolled = True
        try:
            scroll.SetScrollPercent(-1, 0.0)
            time.sleep(0.12)
        except Exception:
            pass
    all_text = "\n".join(t for t in texts if t)
    missing = _missing(seen, all_text)
    missing_set = set(missing)
    folded = all_text.casefold()
    path_seen = any(str(m).strip().casefold() in folded for m in path_markers if str(m).strip())
    return {
        "missing": missing,
        "matched": [n for n in expected if n not in missing_set],
        "path_seen": path_seen,
        "scrolled": scrolled,
        "rounds": rounds,
        "names_count": len(seen),
    }


def uia_explorer_verify(
    hwnd: int,
    must_contain: Sequence[str],
    path_markers: Sequence[str],
    *,
    max_chars: int = 40000,
    timeout: float = 15.0,
) -> dict:
    limit = max(1000, min(int(max_chars), _UIA_MAX_CHARS))
    result = _get_uia_worker().submit(
        _job_explorer_verify,
        timeout,
        int(hwnd),
        list(must_contain),
        list(path_markers),
        limit,
    )
    return dict(result or {})


# ---------------------------------------------------------------------------
# misc helpers used by tools (launch / process)
# ---------------------------------------------------------------------------


def spawn_detached(argv: Sequence[str], cwd: str | None = None) -> None:
    """Start a GUI process without inheriting stdio handles."""

    _require_windows()
    proc = subprocess.Popen(
        list(argv),
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    # We intentionally launch and leave GUI apps running (their lifetime is
    # managed through window handles / WM_CLOSE, not via this Popen object).
    # Mark the handle as detached so garbage collection does not emit a noisy
    # "subprocess N is still running" ResourceWarning on the console.
    try:
        proc.returncode = 0
    except Exception:
        pass


__all__ = [
    "IS_WINDOWS",
    "WinHelpError",
    "UiaError",
    "UiaUnavailableError",
    "UiaTimeoutError",
    "UiaBusyError",
    "enum_top_windows",
    "foreground_hwnd",
    "foreground_window",
    "is_window",
    "is_window_visible",
    "is_iconic",
    "window_title",
    "window_class",
    "window_pid",
    "window_bounds",
    "window_info",
    "list_windows",
    "find_window",
    "focus_window",
    "wait_foreground",
    "post_close",
    "process_name",
    "list_processes",
    "terminate_process",
    "send_key_combo",
    "send_text",
    "parse_key_combo",
    "uia_read_text",
    "uia_find",
    "uia_click",
    "uia_set_text",
    "uia_close_window",
    "uia_read_calc",
    "uia_invoke_ids",
    "uia_explorer_verify",
    "stop_uia_worker",
    "spawn_detached",
]
