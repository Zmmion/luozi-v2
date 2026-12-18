"""Browser DOM tools for Luozi v2: real Microsoft Edge driven by Playwright.

The planner sees structured DOM state (title / url / visible text / inputs /
selects / checkboxes / buttons / links with stable selectors) instead of
screenshots, and acts on elements through selectors.  No coordinates and no
screenshots are involved.

This module is self-contained (only needs ``playwright`` and Microsoft Edge);
:class:`luozi_v2.tools.ToolBox` delegates its ``browser_*`` tools here.

Threading architecture (v2.1)
-----------------------------
Playwright's **sync** API is thread-affine: a session may only be used from
the thread that started it.  The voice front-end runs every task on a fresh
daemon thread, so a session opened by task 1 could not be read by task 2.

``BrowserTools`` therefore owns one **persistent daemon worker thread**
(``luozi-v2-browser``, started lazily on first use).  All Playwright calls
happen on that worker; every public method is a thread-safe façade that
forwards a job to the worker and waits for it:

* ``execute(name, args)`` – runs a ``browser_*`` tool on the worker;
* ``observe(max_text=...)`` – compact page info for ``ToolBox.observe()``;
* ``close()`` / ``cleanup`` helpers – close the context + Playwright and
  verify no Edge process spawned by this session remains;
* ``is_live()`` / ``has_residual()`` / ``has_activity()`` /
  ``active_edge_pids()`` – lightweight thread-safe state queries (no
  Playwright call; usable from any thread, including ``visual_click`` and
  ``ToolBox`` cleanup/atexit).

Any thread may therefore call ``browser_open`` / ``browser_read`` /
``browser_fill`` / ``browser_select`` / ``browser_click`` /
``browser_new_window`` / ``browser_maximize`` / ``browser_pages`` /
``browser_close`` / ``observe`` / ``close`` – including new task threads,
asyncio event-loop threads (via ``asyncio.to_thread``), and ``cleanup``
threads.  Jobs are serialized by the worker queue; per-call timeouts return a
readable error instead of hanging.  After ``browser_close`` the worker stays
alive and a later ``browser_open`` (from any thread) reuses it.  The worker
is a daemon; normal process exit closes the browser (ToolBox's atexit hook,
plus a module-level atexit safety net) and stops the worker.

Session / window tracking (v2.1)
--------------------------------
* One persistent Edge context per BrowserTools, launched with
  ``launch_persistent_context(user_data_dir=<v2>/_work/browser_profile,
  executable_path=<Edge>, headless=False, no_viewport=True)``;
  ``LUOZI_V2_BROWSER_HEADLESS=1`` forces headless mode.
* Pages are tracked in creation order (``context.pages`` union).  The
  **active page** is chosen as:
    1. the page matching the foreground Edge window's active-tab title
       (Edge window titles look like ``"<tab title> [和另外 N 个页面] -
       <profile> - Microsoft Edge"``; untitled ``about:blank`` pages match by
       URL).  This makes ``Ctrl+N`` (new window), ``Ctrl+L`` navigation and
       new tabs follow the window the user is actually looking at;
    2. otherwise the last active page (still open);
    3. otherwise the newest page.
  ``browser_read`` / ``observe`` / ``browser_fill`` / ``browser_select`` /
  ``browser_click`` all operate on the active page, so pages opened by the
  user (``Ctrl+N`` → ``新建标签页``, ``Ctrl+L`` → Bing search, ...) are read
  automatically.  A newly created window may take ~1.2 s to appear in
  ``context.pages``; read/observe wait up to ~1.4 s when the foreground Edge
  title does not match any known page yet.
* ``browser_open`` navigates the active page (creating one only if the
  session has none).  Restored tabs/windows from the persistent profile are
  closed at launch, keeping exactly one page, so window counts are
  deterministic.
* ``browser_new_window {"url"?: ..., "fixture"?: ...}`` creates a **real new
  Edge window** via ``window.open('about:blank', '_blank', 'popup=yes,...')``
  from the active page (``context.new_page()`` only adds a tab in headed
  Edge and is not used), waits for it in ``context.pages``, focuses the new
  window, optionally navigates it (http/https URL or fixture name / fixture
  parameter) and makes it the active page.
* ``browser_pages {}`` lists pages (index/title/url/active) + count and the
  number of owned Edge windows.
* ``browser_maximize {}`` maximizes the Edge window of the active page with
  Win32 ``ShowWindow(SW_MAXIMIZE)`` and returns bounds / zoomed / screen.

Existing ``browser_open/read/fill/select/click/close`` semantics and
fixtures are unchanged.  The Edge PID tree spawned by this session is
tracked (compared against a pre-launch snapshot) so close can verify no Edge
process started by us remains without touching a pre-existing user Edge.
"""

from __future__ import annotations

import atexit
import ctypes
import os
import queue
import re
import threading
import time
import weakref
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from . import _winhelp as W

V2_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FIXTURES_ROOT = V2_ROOT / "eval" / "web"
DEFAULT_PROFILE_DIR = V2_ROOT / "_work" / "browser_profile"
DEFAULT_EDGE_PATH = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
KNOWN_FIXTURES = ("index", "profile", "modal", "notice", "product", "canvas")
BROWSER_TEXT_LIMIT = 1800
OBSERVE_BROWSER_TEXT_LIMIT = 1200
NEW_WINDOW_DEFAULT_WIDTH = 1200
NEW_WINDOW_DEFAULT_HEIGHT = 900
# How long read/observe wait for a pending new window to appear in context.pages
# when the foreground Edge title does not match any known page yet.
PAGE_SYNC_WAIT_SECONDS = 1.4
TOOL_NAMES: tuple[str, ...] = (
    "browser_open",
    "browser_read",
    "browser_fill",
    "browser_select",
    "browser_click",
    "browser_close",
    "browser_new_window",
    "browser_maximize",
    "browser_pages",
)
TOOL_METHODS: dict[str, str] = {
    "browser_open": "_op_open",
    "browser_read": "_op_read",
    "browser_fill": "_op_fill",
    "browser_select": "_op_select",
    "browser_click": "_op_click",
    "browser_close": "_op_close",
    "browser_new_window": "_op_new_window",
    "browser_maximize": "_op_maximize",
    "browser_pages": "_op_pages",
}
# Per-tool caller-side timeout (seconds) for the worker job.
TOOL_TIMEOUTS: dict[str, float] = {
    "browser_open": 30.0,
    "browser_read": 15.0,
    "browser_fill": 15.0,
    "browser_select": 15.0,
    "browser_click": 15.0,
    "browser_close": 20.0,
    "browser_new_window": 25.0,
    "browser_maximize": 10.0,
    "browser_pages": 10.0,
}
OBSERVE_TIMEOUT = 10.0
CLOSE_TIMEOUT = 20.0
WORKER_THREAD_NAME = "luozi-v2-browser"


class BrowserArgError(ValueError):
    """Invalid browser-tool argument (reported as ok=False, never raised to caller)."""


class BrowserTimeoutError(RuntimeError):
    """A job did not finish on the browser worker thread before the deadline."""


def _short_err(exc: BaseException, limit: int = 400) -> str:
    text = " ".join(str(exc or "").split())
    if not text:
        text = type(exc).__name__
    return text if len(text) <= limit else text[:limit] + "…"


def _mk_result(ok: bool, verified: bool, summary: str, data: dict | None = None, error: str | None = None) -> dict:
    ok = bool(ok)
    if not ok:
        verified = False
        if not error:
            error = str(summary or "浏览器工具执行失败")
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
        "error": error if not ok else None,
    }


def _empty_page_info(text_limit: int = BROWSER_TEXT_LIMIT) -> dict:
    return {
        "title": "",
        "url": "",
        "text": "",
        "text_truncated": False,
        "inputs": [],
        "selects": [],
        "checkboxes": [],
        "buttons": [],
        "links": [],
    }


# ---------------------------------------------------------------------------
# selector / fixture / url helpers (pure; unit-tested offline)
# ---------------------------------------------------------------------------

_BARE_ID_RE = re.compile(r"^[A-Za-z_\u4e00-\u9fff][A-Za-z0-9_\-]*$")


def selector_from_args(args: dict) -> str:
    """Validate ``selector`` (or the ``id`` shorthand) and return the raw string."""

    raw = args.get("selector")
    id_arg = args.get("id")
    if raw is None and id_arg is not None:
        raw = id_arg
    if raw is None:
        raise BrowserArgError("缺少必填参数 selector（如 #name；也可传 id 参数或裸 id）")
    if not isinstance(raw, str) or not raw.strip():
        raise BrowserArgError("selector 必须是非空字符串，如 #name / #search / #save")
    sel = raw.strip()
    if len(sel) > 300:
        raise BrowserArgError("selector 过长（最多 300 字符）")
    if any(ch in sel for ch in ("\x00", "\n", "\r")):
        raise BrowserArgError("selector 含非法控制字符")
    return sel


def selector_candidates(selector: str) -> list[str]:
    """Candidate CSS selectors for a user-supplied selector.

    A bare identifier such as ``name`` (the "accept id too" convenience) is
    tried as ``#name`` first and then as a raw CSS selector; everything else
    (``#id``, ``input[name="x"]``, ...) is used verbatim.
    """

    raw = (selector or "").strip()
    if not raw:
        raise BrowserArgError("selector 不能为空")
    if _BARE_ID_RE.match(raw):
        return ["#" + raw, raw]
    return [raw]


def resolve_fixture(name: Any, fixtures_root: Any = None) -> Path:
    """Resolve a fixture name (``index`` / ``index.html``) to a file under eval/web."""

    if not isinstance(name, str) or not name.strip():
        raise BrowserArgError("fixture 必须是非空字符串，如 index / profile / modal / notice / product / canvas")
    raw = name.strip()
    stem = raw[:-5] if raw.casefold().endswith(".html") else raw
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", stem):
        raise BrowserArgError(
            f"无效的 fixture 名称：{name!r}；只能是 {', '.join(KNOWN_FIXTURES)} 之一（或带 .html）"
        )
    base = Path(fixtures_root or DEFAULT_FIXTURES_ROOT).resolve()
    path = (base / f"{stem}.html").resolve()
    try:
        in_root = os.path.commonpath([os.path.normcase(str(path)), os.path.normcase(str(base))]) == os.path.normcase(str(base))
    except ValueError:
        in_root = False
    if not in_root:
        raise BrowserArgError(f"fixture 路径越界：{name!r}")
    if not path.is_file():
        raise BrowserArgError(
            f"fixture 文件不存在：{name!r}（期望 {path}）；可用：{', '.join(KNOWN_FIXTURES)}"
        )
    return path


def validate_url(url: Any) -> str:
    """Only http/https URLs are allowed for ``browser_open(url=...)``."""

    if not isinstance(url, str) or not url.strip():
        raise BrowserArgError("url 必须是非空字符串，如 https://example.com/")
    text = url.strip()
    if len(text) > 2048:
        raise BrowserArgError("url 过长（最多 2048 字符）")
    if any(ch in text for ch in ("\x00", "\n", "\r")):
        raise BrowserArgError("url 含非法控制字符")
    parsed = urlparse(text)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise BrowserArgError("url 只支持 http:// 或 https:// 的外部网址；本地评测页请用 fixture 参数（index/profile/modal/notice/product/canvas）")
    return text


def _same_file_url(actual_url: str, expected_path: Path) -> bool:
    """True when ``actual_url`` is a file:// URL for ``expected_path``."""

    try:
        parsed = urlparse(str(actual_url or ""))
        if parsed.scheme.lower() != "file":
            return False
        actual = unquote(parsed.path).replace("/", "\\").lstrip("\\")
        want = str(expected_path)
        return os.path.normcase(os.path.normpath(actual)) == os.path.normcase(os.path.normpath(want))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# DOM extraction script (runs inside the page)
# ---------------------------------------------------------------------------

_COLLECT_JS = r"""
() => {
  const norm = (s) => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const escAttr = (v) => String(v).replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  const unique = (sel) => { try { return document.querySelectorAll(sel).length === 1; } catch (e) { return false; } };
  const cssEscape = (v) => (window.CSS && CSS.escape) ? CSS.escape(v) : String(v).replace(/[^A-Za-z0-9_\u4e00-\u9fff-]/g, '\\$&');
  const cssPath = (el) => {
    const parts = [];
    let node = el;
    for (let i = 0; node && node.nodeType === 1 && node !== document.body && parts.length < 6; i++) {
      let part = node.tagName.toLowerCase();
      if (node.id) { parts.unshift('#' + cssEscape(node.id)); break; }
      const parent = node.parentElement;
      if (parent) {
        const sibs = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
        part += ':nth-of-type(' + (sibs.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      node = parent;
    }
    return parts.join(' > ');
  };
  const selFor = (el, tag) => {
    const id = el.id || '';
    if (id) { const s = '#' + id; if (unique(s)) return s; }
    const name = el.getAttribute('name') || '';
    if (name) { const s = tag + '[name="' + escAttr(name) + '"]'; if (unique(s)) return s; }
    const ph = el.getAttribute('placeholder') || '';
    if (ph) { const s = tag + '[placeholder="' + escAttr(ph) + '"]'; if (unique(s)) return s; }
    const aria = el.getAttribute('aria-label') || '';
    if (aria) { const s = tag + '[aria-label="' + escAttr(aria) + '"]'; if (unique(s)) return s; }
    return cssPath(el);
  };
  const inputs = Array.from(document.querySelectorAll('input')).filter((el) => {
    const t = (el.type || 'text').toLowerCase();
    return !['checkbox', 'radio', 'hidden', 'submit', 'button', 'reset', 'file', 'image'].includes(t);
  }).map((el) => ({
    id: el.id || '', name: el.getAttribute('name') || '', type: (el.type || 'text').toLowerCase(),
    placeholder: el.getAttribute('placeholder') || '', value: el.value || '', selector: selFor(el, 'input')
  }));
  const selects = Array.from(document.querySelectorAll('select')).map((el) => ({
    id: el.id || '', name: el.getAttribute('name') || '', value: el.value || '',
    options: Array.from(el.options).map((o) => o.value || norm(o.textContent)), selector: selFor(el, 'select')
  }));
  const checkboxes = Array.from(document.querySelectorAll('input[type="checkbox"]')).map((el) => {
    let label = '';
    const p = el.closest('label');
    if (p) label = norm(p.textContent);
    if (!label) label = el.getAttribute('aria-label') || '';
    if (!label) label = el.getAttribute('name') || '';
    return {
      id: el.id || '', name: el.getAttribute('name') || '', checked: !!el.checked, text: label,
      selector: selFor(el, 'input')
    };
  });
  const buttons = Array.from(document.querySelectorAll('button, input[type="submit"], input[type="button"], input[type="reset"]')).map((el) => ({
    id: el.id || '', text: norm(el.textContent || el.value || el.getAttribute('aria-label') || ''),
    selector: selFor(el, el.tagName.toLowerCase())
  }));
  const links = Array.from(document.querySelectorAll('a[href]')).map((el) => ({
    id: el.id || '', text: norm(el.textContent || el.getAttribute('aria-label') || ''),
    href: el.getAttribute('href') || '', selector: selFor(el, 'a')
  }));
  return { inputs, selects, checkboxes, buttons, links };
}
"""


# ---------------------------------------------------------------------------
# worker plumbing
# ---------------------------------------------------------------------------


class _BrowserJob:
    __slots__ = ("fn", "args", "kwargs", "done", "result", "error")

    def __init__(self, fn: Any, args: tuple, kwargs: dict) -> None:
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.done = threading.Event()
        self.result: Any = None
        self.error: BaseException | None = None


# Module-level atexit safety net: close any still-active BrowserTools session
# and stop its worker thread on normal interpreter exit.  ToolBox registers its
# own atexit hook at construction time (after this module was imported), so
# ToolBox cleanup runs first (LIFO) and then this handler simply stops the
# idle workers / closes standalone BrowserTools sessions.
_LIVE_BROWSERS: "weakref.WeakSet[BrowserTools]" = weakref.WeakSet()
_LIVE_BROWSERS_LOCK = threading.Lock()


def _shutdown_all_browsers() -> None:
    try:
        boxes = list(_LIVE_BROWSERS)
    except Exception:
        return
    for box in boxes:
        try:
            if box.has_activity():
                box.close()
        except BaseException:  # noqa: BLE001 - never raise during interpreter shutdown
            pass
        try:
            box.stop_worker(2.5)
        except BaseException:  # noqa: BLE001
            pass


atexit.register(_shutdown_all_browsers)


# ---------------------------------------------------------------------------
# BrowserTools
# ---------------------------------------------------------------------------


class BrowserTools:
    """Thread-safe façade over a persistent Playwright worker thread + Edge.

    Public methods may be called from any thread.  Playwright itself is only
    touched on the dedicated ``luozi-v2-browser`` daemon worker (see module
    docstring).
    """

    def __init__(
        self,
        *,
        fixtures_root: Any = None,
        profile_dir: Any = None,
        edge_path: Any = None,
        headless: bool | None = None,
    ) -> None:
        self.fixtures_root = Path(fixtures_root or DEFAULT_FIXTURES_ROOT).resolve()
        profile = profile_dir or os.environ.get("LUOZI_V2_BROWSER_PROFILE") or DEFAULT_PROFILE_DIR
        self.profile_dir = Path(profile).expanduser().resolve()
        self.edge_path = str(edge_path or os.environ.get("LUOZI_V2_EDGE_PATH") or DEFAULT_EDGE_PATH)
        if headless is None:
            headless = str(os.environ.get("LUOZI_V2_BROWSER_HEADLESS") or "").strip().lower() in (
                "1",
                "true",
                "yes",
                "on",
            )
        self.headless = bool(headless)
        # -- shared state (safe to read from any thread; guarded by _state_lock)
        self._state_lock = threading.RLock()
        self._live_flag = False
        self._baseline_edge_pids: set[int] = set()
        self._owned_edge_pids: set[int] = set()
        self._owned_initialized = False
        # -- worker thread + queue (lazy)
        self.worker_thread_name = WORKER_THREAD_NAME
        self._queue: "queue.Queue[_BrowserJob | None]" = queue.Queue()
        self._job_lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None
        self._worker_ident: int | None = None
        # -- Playwright objects: touched ONLY by the worker thread
        self._pw: Any = None
        self._context: Any = None
        self._pages_order: list[Any] = []
        self._active_page: Any = None
        with _LIVE_BROWSERS_LOCK:
            try:
                _LIVE_BROWSERS.add(self)
            except Exception:
                pass

    # =====================================================================
    # worker thread / job forwarding
    # =====================================================================

    @property
    def worker_ident(self) -> int | None:
        """Thread ident of the browser worker while it is running (None before start)."""

        return self._worker_ident

    def worker_alive(self) -> bool:
        thread = self._worker_thread
        return bool(thread is not None and thread.is_alive())

    def _ensure_worker(self) -> threading.Thread:
        with self._job_lock:
            thread = self._worker_thread
            if thread is not None and thread.is_alive():
                return thread
            self._worker_ident = None
            thread = threading.Thread(
                target=self._worker_loop,
                name=self.worker_thread_name,
                daemon=True,
            )
            self._worker_thread = thread
            thread.start()
            return thread

    def _worker_loop(self) -> None:
        self._worker_ident = threading.get_ident()
        try:
            while True:
                job = self._queue.get()
                if job is None:
                    break
                try:
                    job.result = job.fn(*job.args, **job.kwargs)
                except BaseException as exc:  # noqa: BLE001 - forward any failure to the caller
                    job.error = exc
                finally:
                    job.done.set()
        finally:
            self._worker_ident = None

    def _submit(self, fn: Any, timeout: float, *args: Any, **kwargs: Any) -> Any:
        """Queue a callable onto the browser worker and wait for its result."""

        self._ensure_worker()
        job = _BrowserJob(fn, args, kwargs)
        self._queue.put(job)
        wait = max(0.05, float(timeout))
        if not job.done.wait(wait):
            raise BrowserTimeoutError(
                f"浏览器后台线程未在 {wait:g} 秒内完成操作（{getattr(fn, '__name__', 'job')}）"
            )
        if job.error is not None:
            raise job.error
        return job.result

    def stop_worker(self, timeout: float = 2.5) -> bool:
        """Stop the worker thread if it is idle (safe to call repeatedly)."""

        with self._job_lock:
            thread = self._worker_thread
            if thread is None or not thread.is_alive():
                self._worker_thread = None
                return True
            try:
                self._queue.put_nowait(None)
            except Exception:
                pass
        thread.join(max(0.1, float(timeout)))
        if thread.is_alive():
            return False
        with self._job_lock:
            if self._worker_thread is thread:
                self._worker_thread = None
        return True

    # =====================================================================
    # thread-safe state queries (no Playwright call)
    # =====================================================================

    def is_live(self) -> bool:
        """True when a Playwright context is currently open (session active)."""

        with self._state_lock:
            return bool(self._live_flag)

    def has_residual(self) -> bool:
        """True when Edge processes started by this session are still alive."""

        with self._state_lock:
            self._refresh_owned_edge_pids()
            return bool(self._owned_edge_pids)

    def has_activity(self) -> bool:
        return self.is_live() or self.has_residual()

    def active_edge_pids(self) -> list[int]:
        """PIDs of live msedge.exe processes spawned by this session."""

        with self._state_lock:
            self._refresh_owned_edge_pids()
            return sorted(self._owned_edge_pids)

    @staticmethod
    def _edge_pid_map() -> dict[int, int]:
        """pid -> ppid for all current msedge.exe processes."""

        try:
            procs = W.list_processes()
        except Exception:
            return {}
        out: dict[int, int] = {}
        for proc in procs:
            if str(proc.get("name") or "").casefold() == "msedge.exe":
                out[int(proc["pid"])] = int(proc.get("ppid") or 0)
        return out

    def _refresh_owned_edge_pids(self) -> None:
        """Track the msedge.exe process tree started by this session.

        The first snapshot after launch captures every new ``msedge.exe`` PID
        that was not present before launch; later snapshots only add
        descendants of already-owned PIDs, so a user Edge window opened during
        the session is never treated as ours.  Dead PIDs are pruned.
        Thread-safe: callable from the worker or from state-query callers.
        """

        edge = self._edge_pid_map()
        with self._state_lock:
            new = {pid for pid in edge if pid not in self._baseline_edge_pids}
            if not self._owned_initialized and self._live_flag:
                self._owned_edge_pids |= new
                self._owned_initialized = True
            changed = True
            guard = 0
            while changed and guard < 8:
                changed = False
                guard += 1
                for pid in new:
                    if pid not in self._owned_edge_pids and edge.get(pid, 0) in self._owned_edge_pids:
                        self._owned_edge_pids.add(pid)
                        changed = True
            self._owned_edge_pids = {pid for pid in self._owned_edge_pids if pid in edge}

    # =====================================================================
    # Playwright session / page tracking (worker thread only)
    # =====================================================================

    def _ensure_started(self) -> None:
        if self._context is not None:
            return
        if not os.path.isfile(self.edge_path):
            raise RuntimeError(
                f"未找到 Microsoft Edge 可执行文件：{self.edge_path}；请确认已安装 Edge（可用环境变量 LUOZI_V2_EDGE_PATH 指定路径）"
            )
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
        except Exception as exc:  # pragma: no cover - depends on env
            raise RuntimeError(
                f"Playwright 不可用：无法导入 playwright（{type(exc).__name__}: {exc}）；请先 pip install playwright"
            ) from exc
        try:
            self.profile_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            raise RuntimeError(f"无法创建浏览器 profile 目录 {self.profile_dir}：{exc}") from exc
        with self._state_lock:
            self._baseline_edge_pids = set(self._edge_pid_map())
            self._owned_edge_pids = set()
            self._owned_initialized = False
            self._live_flag = False
        try:
            pw = sync_playwright().start()
        except Exception as exc:
            raise RuntimeError(f"Playwright 启动失败：{_short_err(exc)}") from exc
        context = None
        try:
            context = pw.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                executable_path=self.edge_path,
                headless=self.headless,
                no_viewport=True,
            )
        except Exception as exc:
            try:
                pw.stop()
            except Exception:
                pass
            raise RuntimeError(
                f"启动 Edge 浏览器失败（profile={self.profile_dir}，headless={self.headless}）：{_short_err(exc)}"
            ) from exc
        self._pw = pw
        self._context = context
        self._pages_order = []
        self._active_page = None
        with self._state_lock:
            self._live_flag = True
        try:
            context.set_default_timeout(8000)
            context.set_default_navigation_timeout(15000)
        except Exception:
            pass
        # The persistent profile may restore tabs/windows from a previous run.
        # Close them all except one so every session starts with exactly one
        # window/page and window counts are deterministic.
        try:
            restored = [p for p in context.pages if not p.is_closed()]
            keep = restored[-1] if restored else None
            for extra in restored[:-1]:
                try:
                    extra.close()
                except Exception:
                    pass
            if len(restored) > 1:
                time.sleep(0.25)
            self._pages_order = [keep] if keep is not None and not keep.is_closed() else []
            self._active_page = self._pages_order[-1] if self._pages_order else None
        except Exception:
            self._pages_order = []
            self._active_page = None
        # Capture the Edge process tree spawned by Playwright (it may take a
        # few hundred ms for all helper processes to appear).
        for delay in (0.0, 0.15, 0.25):
            if delay:
                time.sleep(delay)
            self._refresh_owned_edge_pids()

    def _sync_pages(self) -> list[Any]:
        """Refresh the creation-ordered page list from ``context.pages`` plus known pages."""

        if self._context is None:
            return []
        try:
            current = [p for p in self._context.pages if not p.is_closed()]
        except Exception:
            current = []
        current_ids = {id(p) for p in current}
        order = [p for p in self._pages_order if id(p) in current_ids]
        known = {id(p) for p in order}
        for page in current:
            if id(page) not in known:
                order.append(page)
                known.add(id(page))
        self._pages_order = order
        return list(order)

    @staticmethod
    def _safe_title_url(page: Any) -> tuple[str, str]:
        title = ""
        url = ""
        try:
            title = str(page.title() or "")
        except Exception:
            pass
        try:
            url = str(page.url or "")
        except Exception:
            pass
        return title, url

    @staticmethod
    def _clean_window_title(title: str) -> str:
        """Extract the active-tab title hint from an Edge window title.

        Examples::

            "个人资料 - 评测商城 和另外 2 个页面 - 个人 - Microsoft​ Edge" -> "个人资料 - 评测商城"
            "新建标签页 - 个人 - Microsoft​ Edge" -> "新建标签页"
            "about:blank 和另外 2 个页面 - 个人 - Microsoft​ Edge" -> "about:blank"
        """

        text = str(title or "").strip()
        text = re.sub(r"\s*和另外\s*\d+\s*个页面.*$", "", text).strip()
        text = re.sub(r"\s*-\s*[^-]*?-\s*Microsoft[\u200b\s]*Edge\s*$", "", text).strip()
        text = re.sub(r"\s*-\s*Microsoft[\u200b\s]*Edge\s*$", "", text).strip()
        return text

    def _owned_edge_windows(self) -> list[dict]:
        """Visible Edge windows belonging to the msedge.exe PIDs owned by this session."""

        try:
            owned = set(self.active_edge_pids())
        except Exception:
            owned = set()
        if not owned:
            return []
        try:
            windows = W.list_windows()
        except Exception:
            return []
        return [w for w in windows if int(w.get("pid") or 0) in owned]

    def _foreground_edge_hint(self) -> tuple[int, str] | None:
        """(hwnd, raw window title) when the foreground window is our Edge; else None."""

        try:
            fg = W.foreground_window()
        except Exception:
            return None
        hwnd = int(fg.get("hwnd") or 0)
        pid = int(fg.get("pid") or 0)
        if hwnd <= 0:
            return None
        try:
            owned = set(self.active_edge_pids())
        except Exception:
            owned = set()
        if pid in owned:
            return hwnd, str(fg.get("title") or "")
        return None

    def _match_page_for_hint(self, hint: str, pages: list[Any], raw_title: str = "") -> Any:
        """Pick the page described by the foreground Edge window's tab title."""

        if not hint and not raw_title:
            return None
        scored: list[tuple[int, Any]] = []
        for page in pages:
            title, url = self._safe_title_url(page)
            score = 0
            if title and hint:
                if title == hint:
                    score = 1000 + len(title)
                elif hint.startswith(title):
                    score = 500 + len(title)
                elif title.startswith(hint):
                    score = 300 + len(hint)
                elif title in hint:
                    score = 100 + len(title)
                elif hint in title:
                    score = 60 + len(hint)
            elif not title and url and hint:
                # Untitled pages (about:blank) show their URL in the window title.
                if url == hint or hint.startswith(url) or url.startswith(hint):
                    score = 200 + len(hint)
            if title and raw_title and title in raw_title:
                score = max(score, 50 + len(title))
            if score > 0:
                scored.append((score, page))
        if not scored:
            return None
        top = max(score for score, _ in scored)
        ties = [page for score, page in scored if score == top]
        if len(ties) == 1:
            return ties[0]
        # Equal titles (e.g. two about:blank windows): keep the last active
        # page when it is one of the candidates, else the newest one.
        if self._active_page is not None and any(self._active_page is page for page in ties):
            return self._active_page
        return ties[-1]

    def _pick_active_page(self, *, create: bool = True, wait_for_hint: float = 0.0) -> Any:
        """Return the active/latest page (see module docstring for selection rules).

        A newly opened window (Ctrl+N) may take ~1.2 s to appear in
        ``context.pages``; when the foreground Edge title does not match any
        known page yet, wait up to ``wait_for_hint`` seconds for it.
        """

        if self._context is None:
            return None
        deadline = time.monotonic() + max(0.0, float(wait_for_hint))
        while True:
            pages = self._sync_pages()
            if not pages:
                if create:
                    try:
                        new_page = self._context.new_page()
                        self._sync_pages()
                        self._active_page = new_page
                        return new_page
                    except Exception:
                        return None
                return None
            fg_info = self._foreground_edge_hint()
            chosen = None
            if fg_info is not None:
                _fg_hwnd, raw_title = fg_info
                hint = self._clean_window_title(raw_title)
                chosen = self._match_page_for_hint(hint, pages, raw_title)
                if chosen is None and time.monotonic() < deadline:
                    time.sleep(0.12)
                    continue
            if chosen is None:
                if self._active_page is not None and any(self._active_page is page for page in pages):
                    chosen = self._active_page
                else:
                    chosen = pages[-1]
            self._active_page = chosen
            return chosen

    def _current_page(self, *, create: bool = True, wait_for_hint: float = 0.0) -> Any:
        """Compatibility wrapper around :meth:`_pick_active_page`."""

        return self._pick_active_page(create=create, wait_for_hint=wait_for_hint)

    @staticmethod
    def _index_of(page: Any, pages: list[Any]) -> int:
        for index, candidate in enumerate(pages):
            if candidate is page:
                return index
        return -1

    def _pages_brief(self, pages: list[Any] | None = None, active: Any = None) -> list[dict]:
        pages = self._sync_pages() if pages is None else pages
        if active is None:
            active = self._active_page
        out: list[dict] = []
        for index, page in enumerate(pages):
            title, url = self._safe_title_url(page)
            out.append(
                {
                    "index": index,
                    "title": title,
                    "url": url,
                    "active": bool(active is not None and page is active),
                }
            )
        return out

    def _find_edge_window(self, *, prefer_page: Any = None) -> dict | None:
        """Find the Edge window of this session (foreground → page title → first)."""

        windows = self._owned_edge_windows()
        if not windows:
            return None
        try:
            fg = W.foreground_window()
        except Exception:
            fg = {}
        fg_hwnd = int(fg.get("hwnd") or 0)
        if fg_hwnd:
            for window in windows:
                if int(window.get("hwnd") or 0) == fg_hwnd:
                    return window
        if prefer_page is not None:
            title, url = self._safe_title_url(prefer_page)
            for window in windows:
                wtitle = str(window.get("title") or "")
                if title and title in wtitle:
                    return window
                if not title and url and url in wtitle:
                    return window
        return windows[0]

    def _read_page_info(self, page: Any, text_limit: int = BROWSER_TEXT_LIMIT) -> dict:
        """Read the structured DOM state of the given page."""

        raw = page.evaluate(_COLLECT_JS) or {}
        text = ""
        try:
            text = page.locator("body").inner_text(timeout=4000)
        except Exception:
            try:
                text = page.evaluate("() => (document.body ? document.body.innerText : '')")
            except Exception:
                text = ""
        text = str(text or "").strip()
        limit = max(100, int(text_limit))
        truncated = len(text) > limit
        if truncated:
            text = text[:limit]
        title, url = self._safe_title_url(page)
        return {
            "title": title,
            "url": url,
            "text": text,
            "text_truncated": bool(truncated),
            "inputs": list(raw.get("inputs") or []),
            "selects": list(raw.get("selects") or []),
            "checkboxes": list(raw.get("checkboxes") or []),
            "buttons": list(raw.get("buttons") or []),
            "links": list(raw.get("links") or []),
        }

    def _best_effort_info(self, page: Any, text_limit: int = BROWSER_TEXT_LIMIT) -> dict:
        try:
            return self._read_page_info(page, text_limit)
        except Exception:
            title, url = self._safe_title_url(page)
            return {**_empty_page_info(text_limit), "title": title, "url": url}

    def _not_live_result(self) -> dict:
        message = "浏览器尚未打开；请先调用 browser_open（fixture 或 url）"
        return _mk_result(False, False, message, {"active": False}, message)

    def _locate(self, page: Any, selector: str) -> tuple[str, Any, int]:
        """Resolve candidate selectors; returns (used_selector, locator|None, total_matches)."""

        candidates = selector_candidates(selector)
        total = 0
        for index, candidate in enumerate(candidates):
            locator = page.locator(candidate)
            try:
                count = int(locator.count())
            except Exception:
                count = 0
            if count > 0:
                return candidate, locator.first, count
            if index == 0:
                total = count
        return candidates[0], None, total

    def _selector_error(self, page: Any, selector: str, action: str) -> dict:
        info = self._best_effort_info(page, BROWSER_TEXT_LIMIT)
        message = f"未找到元素 selector={selector!r}，无法{action}"
        data = {**info, "selector": selector, "found": False}
        return _mk_result(False, False, message, data, message)

    # =====================================================================
    # public façade: tools / observe / close
    # =====================================================================

    def execute(self, name: str, args: dict | None = None) -> dict:
        """Execute one ``browser_*`` tool on the worker; callable from any thread."""

        tool = name if isinstance(name, str) else str(name)
        try:
            if not isinstance(name, str) or name not in TOOL_METHODS:
                message = f"未知浏览器工具：{name!r}；可用：{', '.join(TOOL_NAMES)}"
                return _mk_result(False, False, message, {"tool": tool}, message)
            if args is not None and not isinstance(args, dict):
                message = f"参数必须是 JSON 对象（dict），收到：{type(args).__name__}"
                return _mk_result(False, False, message, {"tool": tool}, message)
            payload = dict(args or {})
            timeout = float(TOOL_TIMEOUTS.get(name, 20.0))
            return self._submit(self._execute_on_worker, timeout, name, payload)
        except BrowserTimeoutError as exc:
            message = f"浏览器工具 {tool} 执行超时：{exc}"
            return _mk_result(False, False, message, {"tool": tool, "timeout": True}, message)
        except Exception as exc:  # noqa: BLE001 - browser tools never raise to the planner
            message = f"浏览器工具执行失败：{type(exc).__name__}: {_short_err(exc)}"
            return _mk_result(False, False, message, {"tool": tool}, f"{type(exc).__name__}: {_short_err(exc)}")

    def _execute_on_worker(self, name: str, args: dict) -> dict:
        """Runs on the worker thread: dispatch to the engine method + unify errors."""

        method_name = TOOL_METHODS.get(name)
        try:
            if method_name is None:
                message = f"未知浏览器工具：{name!r}；可用：{', '.join(TOOL_NAMES)}"
                return _mk_result(False, False, message, {"tool": name}, message)
            handler = getattr(self, method_name)
            return handler(args)
        except BrowserArgError as exc:
            message = f"参数错误：{exc}"
            return _mk_result(False, False, message, {"tool": name}, str(exc))
        except Exception as exc:  # noqa: BLE001
            message = f"浏览器工具执行失败：{type(exc).__name__}: {_short_err(exc)}"
            return _mk_result(False, False, message, {"tool": name}, f"{type(exc).__name__}: {_short_err(exc)}")

    def observe(self, *, max_text: int = OBSERVE_BROWSER_TEXT_LIMIT) -> dict | None:
        """Compact page info for ToolBox.observe(); ``None`` when no browser is open.

        Safe to call from any thread; the actual Playwright read runs on the
        worker thread.  A timeout/error degrades to an info dict with an
        ``error`` key (the observer keeps working).
        """

        if not self.is_live():
            return None
        try:
            return self._submit(self._observe_on_worker, OBSERVE_TIMEOUT, max(100, int(max_text)))
        except Exception as exc:  # noqa: BLE001
            return {
                **_empty_page_info(),
                "error": f"浏览器页面观察失败：{type(exc).__name__}: {_short_err(exc)}",
            }

    def _observe_on_worker(self, max_text: int) -> dict | None:
        if not self.is_live():
            return None
        try:
            page = self._current_page(create=False, wait_for_hint=PAGE_SYNC_WAIT_SECONDS)
            if page is None:
                return {**_empty_page_info(), "error": "浏览器页面已关闭"}
            info = self._read_page_info(page, max(100, int(max_text)))
            pages = self._sync_pages()
            active = self._active_page
            info["page_count"] = len(pages)
            info["active_index"] = self._index_of(active, pages)
            info["pages"] = self._pages_brief(pages, active)
            return info
        except Exception as exc:  # noqa: BLE001
            return {**_empty_page_info(), "error": f"{type(exc).__name__}: {_short_err(exc)}"}

    def close(self) -> dict:
        """Close the browser session (safe to call repeatedly / when inactive / from any thread)."""

        try:
            if not self.worker_alive():
                if not self.is_live() and not self.has_residual():
                    data = {"closed": False, "active": False, "remaining_edge_pids": [], "terminated": [], "errors": []}
                    return _mk_result(True, True, "浏览器未在运行（无需关闭；没有本实例的 Edge 残留）", data)
                return self._fallback_close("浏览器后台线程未运行")
            return self._submit(self._op_close, CLOSE_TIMEOUT, {})
        except Exception as exc:  # noqa: BLE001
            return self._fallback_close(f"{type(exc).__name__}: {_short_err(exc)}")

    def _fallback_close(self, reason: str) -> dict:
        """Best-effort close from the calling thread when the worker cannot do it."""

        errors = [reason]
        try:
            self._refresh_owned_edge_pids()
        except Exception:
            pass
        with self._state_lock:
            remaining = sorted(self._owned_edge_pids)
            self._live_flag = False
        self._context = None
        self._pw = None
        self._pages_order = []
        self._active_page = None
        terminated: list[int] = []
        for pid in remaining:
            if W.terminate_process(pid):
                terminated.append(pid)
        deadline = time.monotonic() + 2.0
        while remaining and time.monotonic() < deadline:
            time.sleep(0.1)
            try:
                self._refresh_owned_edge_pids()
            except Exception:
                break
            with self._state_lock:
                remaining = sorted(self._owned_edge_pids)
        data = {
            "closed": True,
            "active": False,
            "remaining_edge_pids": remaining,
            "terminated": terminated,
            "errors": errors,
        }
        if remaining:
            message = (
                f"关闭浏览器失败，仍有 {len(remaining)} 个本实例启动的 Edge 进程残留"
                f"（pid={', '.join(str(p) for p in remaining)}）：{reason}"
            )
            return _mk_result(False, False, message, data, message)
        message = f"已通过兜底方式终止本实例启动的 Edge 进程并清理会话（{reason}）；无残留"
        return _mk_result(True, True, message, data)

    # =====================================================================
    # tool operations (run on the worker thread)
    # =====================================================================

    def _op_open(self, args: dict) -> dict:
        fixture = args.get("fixture")
        url = args.get("url")
        has_fixture = fixture is not None and not (isinstance(fixture, str) and not fixture.strip())
        has_url = url is not None and not (isinstance(url, str) and not url.strip())
        if has_fixture and has_url:
            raise BrowserArgError("fixture 与 url 只能二选一（fixture 打开本地评测页，url 打开外部 http/https 网址）")
        if not has_fixture and not has_url:
            raise BrowserArgError("必须提供 fixture（index/profile/modal/notice/product/canvas）或 url（http/https）之一")
        fixture_name: str | None = None
        fixture_path: Path | None = None
        if has_fixture:
            fixture_path = resolve_fixture(fixture, self.fixtures_root)
            fixture_name = fixture_path.name
            target_url = fixture_path.as_uri()
        else:
            target_url = validate_url(url)
        # Argument validation is complete; only now may we launch Edge.
        try:
            self._ensure_started()
        except BrowserArgError:
            raise
        except Exception as exc:
            message = _short_err(exc)
            return _mk_result(False, False, f"无法启动浏览器：{message}", {"fixture": fixture_name, "url": target_url}, message)
        page = self._current_page(create=True, wait_for_hint=PAGE_SYNC_WAIT_SECONDS)
        if page is None:
            message = "浏览器已启动但没有可用页面"
            return _mk_result(False, False, message, {"fixture": fixture_name, "url": target_url}, message)
        try:
            page.goto(target_url, wait_until="domcontentloaded", timeout=15000)
        except Exception as exc:
            # The page may still be partially loaded; report what we see.
            info = self._best_effort_info(page)
            message = f"打开页面失败（{target_url}）：{_short_err(exc)}"
            return _mk_result(False, False, message, {**info, "fixture": fixture_name, "target_url": target_url}, message)
        try:
            page.wait_for_load_state("load", timeout=4000)
        except Exception:
            pass
        time.sleep(0.35)
        self._active_page = page
        info = self._read_page_info(page, BROWSER_TEXT_LIMIT)
        pages = self._sync_pages()
        page_count = len(pages)
        active_index = self._index_of(page, pages)
        actual = str(info.get("url") or "")
        title = str(info.get("title") or "").strip()
        if fixture_path is not None:
            url_ok = _same_file_url(actual, fixture_path)
        else:
            url_ok = actual.lower().startswith(("http://", "https://"))
        loaded = bool(actual) and bool(title) and url_ok
        data = {
            **info,
            "fixture": fixture_name,
            "target_url": target_url,
            "opened": True,
            "pages": self._pages_brief(pages, page),
            "page_count": page_count,
            "active_index": active_index,
        }
        if loaded:
            summary = (
                f"已用 Edge 打开页面「{title}」（{actual}）；"
                f"{len(info['inputs'])} 个输入框、{len(info['selects'])} 个下拉框、"
                f"{len(info['buttons'])} 个按钮、{len(info['links'])} 个链接"
                + (f"；当前会话共 {page_count} 个页面" if page_count > 1 else "")
            )
            return _mk_result(True, True, summary, data)
        message = f"页面已打开但未通过加载校验：title={title!r}，url={actual!r}，期望 {target_url}"
        return _mk_result(False, False, message, data, message)

    def _op_read(self, args: dict) -> dict:
        if not self.is_live():
            return self._not_live_result()
        page = self._current_page(create=True, wait_for_hint=PAGE_SYNC_WAIT_SECONDS)
        if page is None:
            message = "浏览器没有可用页面"
            return _mk_result(False, False, message, {}, message)
        try:
            info = self._read_page_info(page, BROWSER_TEXT_LIMIT)
        except Exception as exc:
            message = f"读取浏览器页面失败：{_short_err(exc)}"
            return _mk_result(False, False, message, {}, message)
        pages = self._sync_pages()
        active = self._active_page
        page_count = len(pages)
        active_index = self._index_of(active, pages)
        data = {
            **info,
            "pages": self._pages_brief(pages, active),
            "page_count": page_count,
            "active_index": active_index,
        }
        summary = (
            f"已读取浏览器页面「{info['title']}」（{info['url']}）："
            f"{len(info['inputs'])} 个输入框、{len(info['selects'])} 个下拉框、"
            f"{len(info['checkboxes'])} 个复选框、{len(info['buttons'])} 个按钮、{len(info['links'])} 个链接"
            + (f"；当前会话共 {page_count} 个页面，活动页为第 {active_index + 1} 个" if page_count > 1 else "")
        )
        return _mk_result(True, True, summary, data)

    def _op_fill(self, args: dict) -> dict:
        selector = selector_from_args(args)
        if "value" not in args or args.get("value") is None:
            raise BrowserArgError("缺少必填参数 value（要填写的文本）")
        value = args.get("value")
        if not isinstance(value, str):
            raise BrowserArgError("value 必须是字符串")
        if len(value) > 4000:
            raise BrowserArgError("value 过长（最多 4000 字符）")
        if not self.is_live():
            return self._not_live_result()
        page = self._current_page(create=True, wait_for_hint=1.0)
        if page is None:
            message = "浏览器没有可用页面"
            return _mk_result(False, False, message, {}, message)
        used, locator, _count = self._locate(page, selector)
        if locator is None:
            return self._selector_error(page, used, "填写")
        try:
            locator.fill(value, timeout=6000)
            readback = locator.input_value(timeout=3000)
        except Exception as exc:
            info = self._best_effort_info(page)
            message = f"填写 {used} 失败：{_short_err(exc)}"
            return _mk_result(False, False, message, {**info, "selector": used, "value": value}, message)
        info = self._read_page_info(page, BROWSER_TEXT_LIMIT)
        data = {**info, "selector": used, "value": value, "readback": readback}
        if readback == value:
            preview = value if len(value) <= 40 else value[:40] + "…"
            summary = f"已在 {used} 填入「{preview}」，读回值一致（已核验）"
            return _mk_result(True, True, summary, data)
        message = f"填写后回读不一致：{used} 期望 {value!r}，实际 {readback!r}"
        return _mk_result(False, False, message, data, message)

    def _op_select(self, args: dict) -> dict:
        selector = selector_from_args(args)
        if "value" not in args or args.get("value") is None:
            raise BrowserArgError("缺少必填参数 value（要选择的选项值，如 上海）")
        value = args.get("value")
        if not isinstance(value, str):
            raise BrowserArgError("value 必须是字符串（选项值或选项文本）")
        if len(value) > 200:
            raise BrowserArgError("value 过长（最多 200 字符）")
        if not self.is_live():
            return self._not_live_result()
        page = self._current_page(create=True, wait_for_hint=1.0)
        if page is None:
            message = "浏览器没有可用页面"
            return _mk_result(False, False, message, {}, message)
        used, locator, _count = self._locate(page, selector)
        if locator is None:
            return self._selector_error(page, used, "选择")
        selected_by = "value"
        try:
            locator.select_option(value=value, timeout=6000)
        except Exception:
            selected_by = "label"
            try:
                locator.select_option(label=value, timeout=6000)
            except Exception as second:
                info = self._best_effort_info(page)
                message = f"选择 {used} 的选项 {value!r} 失败：{_short_err(second)}"
                return _mk_result(False, False, message, {**info, "selector": used, "value": value}, message)
        readback = ""
        selected_label = ""
        try:
            readback = locator.input_value(timeout=3000)
        except Exception:
            pass
        try:
            selected_label = str(
                locator.evaluate("el => el.options[el.selectedIndex] ? el.options[el.selectedIndex].textContent.trim() : ''") or ""
            )
        except Exception:
            pass
        info = self._read_page_info(page, BROWSER_TEXT_LIMIT)
        data = {
            **info,
            "selector": used,
            "value": value,
            "readback": readback,
            "selected_label": selected_label,
            "selected_by": selected_by,
        }
        verified = bool(readback == value or (selected_label and selected_label == value))
        if verified:
            summary = f"已在 {used} 选择选项「{value}」（当前值 {readback!r}），回读一致（已核验）"
            return _mk_result(True, True, summary, data)
        message = f"选择后回读不一致：{used} 期望 {value!r}，实际 value={readback!r}，label={selected_label!r}"
        return _mk_result(False, False, message, data, message)

    def _op_click(self, args: dict) -> dict:
        selector = selector_from_args(args)
        if not self.is_live():
            return self._not_live_result()
        page = self._current_page(create=True, wait_for_hint=1.0)
        if page is None:
            message = "浏览器没有可用页面"
            return _mk_result(False, False, message, {}, message)
        used, locator, count = self._locate(page, selector)
        if locator is None:
            return self._selector_error(page, used, "点击")
        clicked_text = ""
        try:
            try:
                clicked_text = str(locator.inner_text(timeout=1500) or "").strip()[:80]
            except Exception:
                clicked_text = ""
            try:
                locator.scroll_into_view_if_needed(timeout=3000)
            except Exception:
                pass
            locator.click(timeout=6000)
        except Exception as exc:
            info = self._best_effort_info(page)
            message = f"点击 {used} 失败：{_short_err(exc)}"
            return _mk_result(False, False, message, {**info, "selector": used, "clicked": {"selector": used}}, message)
        # Give JS handlers / link navigations time to settle, then read the
        # latest DOM.  The verified flag only asserts "element existed and the
        # click was dispatched"; business results are reported by the fresh
        # page_info for the planner to judge.
        try:
            page.wait_for_load_state("domcontentloaded", timeout=4000)
        except Exception:
            pass
        time.sleep(0.35)
        try:
            info = self._read_page_info(page, BROWSER_TEXT_LIMIT)
        except Exception as exc:
            message = f"已点击 {used}，但读取最新页面失败：{_short_err(exc)}"
            return _mk_result(False, False, message, {"selector": used, "clicked": {"selector": used}}, message)
        data = {
            **info,
            "clicked": {"selector": used, "text": clicked_text, "match_count": int(count)},
            "dispatched": True,
        }
        summary = (
            f"已点击 {used}（匹配 {count} 个元素：{clicked_text or '无文本'}）；"
            "元素存在且点击已派发（不宣称业务结果，请以最新页面文本为准）"
        )
        return _mk_result(True, True, summary, data)

    def _op_new_window(self, args: dict) -> dict:
        """Create a real new Edge window (popup window) and make it the active page."""

        fixture = args.get("fixture")
        url = args.get("url")
        has_fixture = fixture is not None and not (isinstance(fixture, str) and not fixture.strip())
        has_url = url is not None and not (isinstance(url, str) and not url.strip())
        if has_fixture and has_url:
            raise BrowserArgError("fixture 与 url 只能二选一（url 可传 http/https 网址或本地 fixture 名）")
        fixture_name: str | None = None
        fixture_path: Path | None = None
        target_url: str | None = None
        if has_fixture:
            fixture_path = resolve_fixture(fixture, self.fixtures_root)
            fixture_name = fixture_path.name
            target_url = fixture_path.as_uri()
        elif has_url:
            raw_url = url.strip() if isinstance(url, str) else url
            known = set(KNOWN_FIXTURES) | {name + ".html" for name in KNOWN_FIXTURES}
            if isinstance(raw_url, str) and raw_url.casefold() in known:
                fixture_path = resolve_fixture(raw_url, self.fixtures_root)
                fixture_name = fixture_path.name
                target_url = fixture_path.as_uri()
            else:
                target_url = validate_url(url)
        if not self.is_live():
            return self._not_live_result()
        base_page = self._current_page(create=True, wait_for_hint=0.8)
        if base_page is None:
            message = "当前没有可用页面，无法新建窗口；请先 browser_open"
            return _mk_result(False, False, message, {}, message)
        before_pages = self._sync_pages()
        before_pids = {id(page) for page in before_pages}
        before_windows = {int(w["hwnd"]) for w in self._owned_edge_windows()}
        new_page = None
        for features in (
            "popup=yes,width=%d,height=%d" % (NEW_WINDOW_DEFAULT_WIDTH, NEW_WINDOW_DEFAULT_HEIGHT),
            "popup,width=%d,height=%d" % (NEW_WINDOW_DEFAULT_WIDTH, NEW_WINDOW_DEFAULT_HEIGHT),
        ):
            try:
                base_page.evaluate("window.open('about:blank', '_blank', '%s')" % features)
            except Exception:
                continue
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                pages = self._sync_pages()
                fresh_pages = [page for page in pages if id(page) not in before_pids]
                if fresh_pages:
                    new_page = fresh_pages[-1]
                    break
                time.sleep(0.1)
            if new_page is not None:
                break
        if new_page is None:
            message = "未能创建新的 Edge 窗口（window.open 没有在浏览器会话中产生新页面）"
            return _mk_result(False, False, message, {"new_window": False}, message)
        # Wait for the new Edge window to show up, then focus it so that
        # foreground-title tracking and the user both look at the new window.
        new_hwnd = 0
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            wins = self._owned_edge_windows()
            fresh_wins = [w for w in wins if int(w["hwnd"]) not in before_windows]
            if fresh_wins:
                try:
                    fg_hwnd = int(W.foreground_hwnd() or 0)
                except Exception:
                    fg_hwnd = 0
                fresh_wins.sort(key=lambda w: 0 if int(w["hwnd"]) == fg_hwnd else 1)
                new_hwnd = int(fresh_wins[0]["hwnd"])
                break
            time.sleep(0.1)
        if new_hwnd:
            try:
                W.focus_window(new_hwnd, 2.0)
            except Exception:
                pass
            time.sleep(0.2)
        if target_url:
            try:
                new_page.goto(target_url, wait_until="domcontentloaded", timeout=15000)
            except Exception as exc:
                info = self._best_effort_info(new_page)
                message = f"新窗口已创建但打开页面失败（{target_url}）：{_short_err(exc)}"
                return _mk_result(False, False, message, {**info, "new_window": True, "fixture": fixture_name}, message)
            try:
                new_page.wait_for_load_state("load", timeout=4000)
            except Exception:
                pass
        time.sleep(0.4)
        self._active_page = new_page
        pages = self._sync_pages()
        page_count = len(pages)
        active_index = self._index_of(new_page, pages)
        info = self._read_page_info(new_page, BROWSER_TEXT_LIMIT)
        windows = self._owned_edge_windows()
        window_brief: dict | None = None
        if new_hwnd:
            try:
                ws_info = W.window_info(new_hwnd)
            except Exception:
                ws_info = {}
            window_brief = {
                "hwnd": new_hwnd,
                "title": str(ws_info.get("title") or ""),
                "bounds": ws_info.get("bounds") or {},
            }
        actual = str(info.get("url") or "")
        title = str(info.get("title") or "").strip()
        if target_url:
            if fixture_path is not None:
                url_ok = _same_file_url(actual, fixture_path)
            else:
                url_ok = actual.lower().startswith(("http://", "https://"))
            loaded = bool(actual) and bool(title) and url_ok
        else:
            loaded = bool(actual)  # about:blank
        data = {
            **info,
            "new_window": True,
            "fixture": fixture_name,
            "target_url": target_url,
            "opened": True,
            "window": window_brief,
            "pages": self._pages_brief(pages, new_page),
            "page_count": page_count,
            "active_index": active_index,
            "window_count": len(windows),
        }
        if loaded:
            where = f"并打开「{title}」" if target_url else "（about:blank）"
            summary = (
                f"已新建真实 Edge 窗口{where}；当前会话共 {page_count} 个页面 / {len(windows)} 个窗口，"
                f"活动页为第 {active_index + 1} 个（新窗口）"
            )
            return _mk_result(True, True, summary, data)
        message = f"新窗口已创建但页面未通过加载校验：title={title!r}，url={actual!r}，期望 {target_url}"
        return _mk_result(False, False, message, data, message)

    def _op_pages(self, args: dict) -> dict:
        if not self.is_live():
            return self._not_live_result()
        page = self._current_page(create=False, wait_for_hint=0.8)
        pages = self._sync_pages()
        active = self._active_page if self._active_page is not None else page
        briefs = self._pages_brief(pages, active)
        active_index = self._index_of(active, pages)
        windows = self._owned_edge_windows()
        data = {
            "pages": briefs,
            "count": len(briefs),
            "active_index": active_index,
            "window_count": len(windows),
        }
        listed = "；".join(
            f"{i + 1}. {item['title'] or item['url'] or '（无标题）'}{'（活动）' if item['active'] else ''}"
            for i, item in enumerate(briefs)
        )
        summary = f"当前 Edge 会话共 {len(briefs)} 个页面 / {len(windows)} 个窗口" + (f"：{listed}" if listed else "")
        return _mk_result(True, True, summary, data)

    def _op_maximize(self, args: dict) -> dict:
        if not self.is_live():
            return self._not_live_result()
        page = self._current_page(create=False, wait_for_hint=0.8)
        window = self._find_edge_window(prefer_page=page)
        if window is None:
            message = "找不到当前浏览器会话对应的 Edge 窗口，无法最大化"
            return _mk_result(False, False, message, {"maximized": False}, message)
        hwnd = int(window.get("hwnd") or 0)
        title_before = str(window.get("title") or "")
        data: dict[str, Any] = {
            "window": {"hwnd": hwnd, "title": title_before},
            "bounds": {},
            "screen": {"width": 0, "height": 0},
            "zoomed": False,
            "maximized": False,
        }
        try:
            W.show_window(hwnd, 3)  # SW_MAXIMIZE
        except Exception as exc:
            message = f"最大化 Edge 窗口失败：{_short_err(exc)}"
            return _mk_result(False, False, message, data, message)
        time.sleep(0.45)
        try:
            bounds = W.window_bounds(hwnd)
        except Exception:
            bounds = {"x": 0, "y": 0, "width": 0, "height": 0}
        zoomed = self._is_zoomed(hwnd)
        screen = self._screen_metrics()
        near_screen = bool(
            screen["width"] > 0
            and screen["height"] > 0
            and bounds["width"] >= screen["width"] - 30
            and bounds["height"] >= screen["height"] - 30
        )
        maximized = bool(zoomed or near_screen)
        try:
            title_after = W.window_title(hwnd) or title_before
        except Exception:
            title_after = title_before
        data.update(
            {
                "window": {"hwnd": hwnd, "title": title_after},
                "bounds": bounds,
                "screen": screen,
                "zoomed": bool(zoomed),
                "maximized": maximized,
            }
        )
        if maximized:
            summary = (
                f"已最大化 Edge 窗口「{title_after}」：bounds {bounds['width']}×{bounds['height']}"
                f"（屏幕 {screen['width']}×{screen['height']}，zoomed={bool(zoomed)}）"
            )
            return _mk_result(True, True, summary, data)
        message = (
            f"已对 Edge 窗口发送最大化指令，但未确认最大化（zoomed={bool(zoomed)}，"
            f"bounds={bounds['width']}×{bounds['height']}，屏幕 {screen['width']}×{screen['height']}）"
        )
        summary = f"已向 Edge 窗口发送最大化指令（bounds {bounds['width']}×{bounds['height']}，尚未确认最大化）"
        return _mk_result(True, False, summary, data, None)

    @staticmethod
    def _is_zoomed(hwnd: int) -> bool:
        try:
            user32 = ctypes.windll.user32
            user32.IsZoomed.argtypes = [ctypes.c_void_p]
            user32.IsZoomed.restype = ctypes.c_int
            return bool(user32.IsZoomed(ctypes.c_void_p(int(hwnd))))
        except Exception:
            return False

    @staticmethod
    def _screen_metrics() -> dict:
        try:
            user32 = ctypes.windll.user32
            return {"width": int(user32.GetSystemMetrics(0)), "height": int(user32.GetSystemMetrics(1))}
        except Exception:
            return {"width": 0, "height": 0}

    def _op_close(self, args: dict) -> dict:
        had_context = self.is_live()
        self._refresh_owned_edge_pids()
        had_pids = bool(self._owned_edge_pids)
        if not had_context and not had_pids:
            data = {"closed": False, "active": False, "remaining_edge_pids": [], "terminated": [], "errors": []}
            return _mk_result(True, True, "浏览器未在运行（无需关闭；没有本实例的 Edge 残留）", data)
        errors: list[str] = []
        if self._context is not None:
            try:
                self._context.close()
            except Exception as exc:
                errors.append(f"context.close：{_short_err(exc)}")
        self._context = None
        self._pages_order = []
        self._active_page = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception as exc:
                errors.append(f"playwright.stop：{_short_err(exc)}")
        self._pw = None
        with self._state_lock:
            self._live_flag = False
        # Wait for graceful exit of every Edge PID we spawned.
        deadline = time.monotonic() + 3.0
        while True:
            self._refresh_owned_edge_pids()
            remaining = sorted(self._owned_edge_pids)
            if not remaining or time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        terminated: list[int] = []
        if remaining:
            for pid in remaining:
                if W.terminate_process(pid):
                    terminated.append(pid)
            deadline = time.monotonic() + 2.0
            while True:
                time.sleep(0.1)
                self._refresh_owned_edge_pids()
                remaining = sorted(self._owned_edge_pids)
                if not remaining or time.monotonic() >= deadline:
                    break
        data = {
            "closed": True,
            "active": False,
            "remaining_edge_pids": remaining,
            "terminated": terminated,
            "errors": errors,
        }
        if remaining:
            message = (
                f"已请求关闭浏览器，但仍有 {len(remaining)} 个本实例启动的 Edge 进程残留"
                f"（pid={', '.join(str(p) for p in remaining)}）"
            )
            if errors:
                message += f"；{'；'.join(errors)}"
            return _mk_result(False, False, message, data, message)
        message = "已关闭本次任务启动的 Edge 浏览器会话"
        if terminated:
            message += f"（强制结束残留进程 pid={', '.join(str(p) for p in terminated)}）"
        message += "；验证无本实例启动的 Edge 进程残留"
        return _mk_result(True, True, message, data)


__all__ = [
    "BrowserTools",
    "BrowserArgError",
    "BrowserTimeoutError",
    "TOOL_NAMES",
    "TOOL_METHODS",
    "TOOL_TIMEOUTS",
    "BROWSER_TEXT_LIMIT",
    "OBSERVE_BROWSER_TEXT_LIMIT",
    "PAGE_SYNC_WAIT_SECONDS",
    "DEFAULT_EDGE_PATH",
    "DEFAULT_PROFILE_DIR",
    "DEFAULT_FIXTURES_ROOT",
    "KNOWN_FIXTURES",
    "selector_from_args",
    "selector_candidates",
    "resolve_fixture",
    "validate_url",
]
