"""Browser DOM tools for Luozi v2: real Microsoft Edge driven by Playwright.

The planner sees structured DOM state (title / url / visible text / inputs /
selects / checkboxes / buttons / links with stable selectors) instead of
screenshots, and acts on elements through selectors.  No coordinates and no
screenshots are involved.

This module is self-contained (only needs ``playwright`` and Microsoft Edge);
:class:`luozi_v2.tools.ToolBox` delegates its ``browser_*`` tools here.

Design
------
* One :class:`BrowserTools` instance (owned by a ToolBox) lazily starts the
  Playwright sync API and one persistent Edge context on the first
  ``browser_open``; every call reuses that context until ``browser_close`` /
  ``cleanup`` (or process exit via ToolBox's atexit hook).
* ``launch_persistent_context(user_data_dir=<v2>/_work/browser_profile,
  executable_path=<Edge>, headless=False, no_viewport=True)``; setting
  ``LUOZI_V2_BROWSER_HEADLESS=1`` forces headless mode (tests/CI).
* Local fixture pages live in ``luozi-v2/eval/web/`` and are addressed as
  ``file://`` URIs built with ``Path(...).resolve().as_uri()`` (the project
  path contains Chinese characters).
* Playwright's sync API is thread-affine: a live session may only be used
  from the thread that started it.  ``browser_open`` records the Edge PID
  tree it spawned (compared against a pre-launch snapshot) so closing can
  verify no Edge process started by us remains, without touching a
  pre-existing user Edge process.
"""

from __future__ import annotations

import os
import re
import threading
import time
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
TOOL_NAMES: tuple[str, ...] = (
    "browser_open",
    "browser_read",
    "browser_fill",
    "browser_select",
    "browser_click",
    "browser_close",
)


class BrowserArgError(ValueError):
    """Invalid browser-tool argument (reported as ok=False, never raised to caller)."""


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
# BrowserTools
# ---------------------------------------------------------------------------


class BrowserTools:
    """Lazy Playwright/Edge session with six ``browser_*`` tool operations."""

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
        self._lock = threading.RLock()
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._thread_id: int | None = None
        self._baseline_edge_pids: set[int] = set()
        self._owned_edge_pids: set[int] = set()
        self._owned_initialized = False

    # -- state helpers -------------------------------------------------------

    def is_live(self) -> bool:
        """True when a Playwright context is currently open (session active)."""

        return self._context is not None

    def has_residual(self) -> bool:
        """True when Edge processes started by this session are still alive."""

        with self._lock:
            self._refresh_owned_edge_pids()
            return bool(self._owned_edge_pids)

    def has_activity(self) -> bool:
        return self.is_live() or self.has_residual()

    def active_edge_pids(self) -> list[int]:
        with self._lock:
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
        """

        edge = self._edge_pid_map()
        new = {pid for pid in edge if pid not in self._baseline_edge_pids}
        if not self._owned_initialized and self.is_live():
            self._owned_edge_pids |= new
            self._owned_initialized = True
        # add descendants of owned pids (helps when child processes appear late)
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

    def _check_thread(self) -> None:
        if self._thread_id is not None and self._thread_id != threading.get_ident():
            raise BrowserArgError(
                "浏览器会话只能在启动它的线程中操作（Playwright 同步 API 线程亲和）；请在同一线程使用 ToolBox，或先 browser_close"
            )

    # -- launch / page helpers ----------------------------------------------

    def _ensure_started(self) -> None:
        if self._context is not None:
            self._check_thread()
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
        self._baseline_edge_pids = set(self._edge_pid_map())
        self._owned_edge_pids = set()
        self._owned_initialized = False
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
        self._page = None
        self._thread_id = threading.get_ident()
        try:
            context.set_default_timeout(8000)
            context.set_default_navigation_timeout(15000)
        except Exception:
            pass
        # Capture the Edge process tree spawned by Playwright (it may take a
        # few hundred ms for all helper processes to appear).
        for delay in (0.0, 0.15, 0.25):
            if delay:
                time.sleep(delay)
            self._refresh_owned_edge_pids()

    def _current_page(self, *, create: bool = True) -> Any:
        """Return the active page (reusing the latest open tab)."""

        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return self._page
            except Exception:
                pass
            self._page = None
        pages: list[Any] = []
        try:
            pages = [p for p in self._context.pages if not p.is_closed()]
        except Exception:
            pages = []
        if pages:
            self._page = pages[-1]
            return self._page
        if create and self._context is not None:
            self._page = self._context.new_page()
            return self._page
        return None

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

    def _read_page_info(self, page: Any, text_limit: int = BROWSER_TEXT_LIMIT) -> dict:
        """Read the structured DOM state of the current page."""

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
            return {
                "title": title,
                "url": url,
                "text": "",
                "text_truncated": False,
                "inputs": [],
                "selects": [],
                "checkboxes": [],
                "buttons": [],
                "links": [],
            }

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

    # -- page info for observation ------------------------------------------

    def observe(self, *, max_text: int = OBSERVE_BROWSER_TEXT_LIMIT) -> dict | None:
        """Compact page info for ToolBox.observe(); ``None`` when no browser is open."""

        with self._lock:
            if not self.is_live():
                return None
            empty = {
                "title": "",
                "url": "",
                "text": "",
                "inputs": [],
                "selects": [],
                "checkboxes": [],
                "buttons": [],
                "links": [],
            }
            try:
                if self._thread_id is not None and self._thread_id != threading.get_ident():
                    return {**empty, "error": "浏览器会话只能在启动它的线程中观察"}
                page = self._current_page(create=False)
                if page is None:
                    return {**empty, "error": "浏览器页面已关闭"}
                return self._read_page_info(page, max(100, int(max_text)))
            except Exception as exc:
                return {**empty, "error": f"{type(exc).__name__}: {_short_err(exc)}"}

    # -- operations ----------------------------------------------------------

    def _op_open(self, args: dict) -> dict:
        fixture = args.get("fixture")
        url = args.get("url")
        has_fixture = fixture is not None and not (isinstance(fixture, str) and not fixture.strip())
        has_url = url is not None and not (isinstance(url, str) and not url.strip())
        if has_fixture and has_url:
            raise BrowserArgError("fixture 与 url 只能二选一（fixture 打开本地评测页，url 打开外部 http/https 网址）")
        if not has_fixture and not has_url:
            raise BrowserArgError("必须提供 fixture（index/profile/modal/notice/product）或 url（http/https）之一")
        fixture_name: str | None = None
        fixture_path: Path | None = None
        if has_fixture:
            fixture_path = resolve_fixture(fixture, self.fixtures_root)
            fixture_name = fixture_path.name
            target_url = fixture_path.as_uri()
        else:
            target_url = validate_url(url)
        # Argument validation is complete; only now may we launch Edge.
        with self._lock:
            try:
                self._ensure_started()
            except BrowserArgError:
                raise
            except Exception as exc:
                message = _short_err(exc)
                return _mk_result(False, False, f"无法启动浏览器：{message}", {"fixture": fixture_name, "url": target_url}, message)
            page = self._current_page()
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
            info = self._read_page_info(page, BROWSER_TEXT_LIMIT)
            actual = str(info.get("url") or "")
            title = str(info.get("title") or "").strip()
            if fixture_path is not None:
                url_ok = _same_file_url(actual, fixture_path)
            else:
                url_ok = actual.lower().startswith(("http://", "https://"))
            loaded = bool(actual) and bool(title) and url_ok
            data = {**info, "fixture": fixture_name, "target_url": target_url, "opened": True}
            if loaded:
                summary = (
                    f"已用 Edge 打开页面「{title}」（{actual}）；"
                    f"{len(info['inputs'])} 个输入框、{len(info['selects'])} 个下拉框、"
                    f"{len(info['buttons'])} 个按钮、{len(info['links'])} 个链接"
                )
                return _mk_result(True, True, summary, data)
            message = f"页面已打开但未通过加载校验：title={title!r}，url={actual!r}，期望 {target_url}"
            return _mk_result(False, False, message, data, message)

    def _op_read(self, args: dict) -> dict:
        with self._lock:
            if not self.is_live():
                return self._not_live_result()
            self._check_thread()
            page = self._current_page()
            if page is None:
                message = "浏览器没有可用页面"
                return _mk_result(False, False, message, {}, message)
            try:
                info = self._read_page_info(page, BROWSER_TEXT_LIMIT)
            except Exception as exc:
                message = f"读取浏览器页面失败：{_short_err(exc)}"
                return _mk_result(False, False, message, {}, message)
            summary = (
                f"已读取浏览器页面「{info['title']}」（{info['url']}）："
                f"{len(info['inputs'])} 个输入框、{len(info['selects'])} 个下拉框、"
                f"{len(info['checkboxes'])} 个复选框、{len(info['buttons'])} 个按钮、{len(info['links'])} 个链接"
            )
            return _mk_result(True, True, summary, info)

    def _op_fill(self, args: dict) -> dict:
        selector = selector_from_args(args)
        if "value" not in args or args.get("value") is None:
            raise BrowserArgError("缺少必填参数 value（要填写的文本）")
        value = args.get("value")
        if not isinstance(value, str):
            raise BrowserArgError("value 必须是字符串")
        if len(value) > 4000:
            raise BrowserArgError("value 过长（最多 4000 字符）")
        with self._lock:
            if not self.is_live():
                return self._not_live_result()
            self._check_thread()
            page = self._current_page()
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
        with self._lock:
            if not self.is_live():
                return self._not_live_result()
            self._check_thread()
            page = self._current_page()
            if page is None:
                message = "浏览器没有可用页面"
                return _mk_result(False, False, message, {}, message)
            used, locator, _count = self._locate(page, selector)
            if locator is None:
                return self._selector_error(page, used, "选择")
            selected_by = "value"
            try:
                locator.select_option(value=value, timeout=6000)
            except Exception as first:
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
        with self._lock:
            if not self.is_live():
                return self._not_live_result()
            self._check_thread()
            page = self._current_page()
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
            # latest DOM.  The verified flag only asserts "element existed and
            # the click was dispatched"; business results are reported by the
            # fresh page_info for the planner to judge.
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

    def _op_close(self, args: dict) -> dict:
        with self._lock:
            had_context = self.is_live()
            self._refresh_owned_edge_pids()
            had_pids = bool(self._owned_edge_pids)
            if not had_context and not had_pids:
                data = {"closed": False, "active": False, "remaining_edge_pids": [], "terminated": [], "errors": []}
                return _mk_result(True, True, "浏览器未在运行（无需关闭；没有本实例的 Edge 残留）", data)
            errors: list[str] = []
            same_thread = self._thread_id is None or self._thread_id == threading.get_ident()
            if self._context is not None and same_thread:
                try:
                    self._context.close()
                except Exception as exc:
                    errors.append(f"context.close：{_short_err(exc)}")
            elif self._context is not None and not same_thread:
                errors.append("跨线程无法调用 Playwright 关闭，改为直接终止本实例启动的 Edge 进程")
            self._context = None
            self._page = None
            if self._pw is not None and same_thread:
                try:
                    self._pw.stop()
                except Exception as exc:
                    errors.append(f"playwright.stop：{_short_err(exc)}")
            self._pw = None
            self._thread_id = None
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

    # -- public entry points -------------------------------------------------

    def close(self) -> dict:
        """Close the browser session (safe to call repeatedly / when inactive)."""

        try:
            with self._lock:
                return self._op_close({})
        except Exception as exc:  # noqa: BLE001
            message = f"关闭浏览器失败：{type(exc).__name__}: {_short_err(exc)}"
            return _mk_result(False, False, message, {"active": self.is_live()}, message)

    def execute(self, name: str, args: dict | None = None) -> dict:
        """Execute one ``browser_*`` tool; always returns the unified result dict."""

        handlers = {
            "browser_open": self._op_open,
            "browser_read": self._op_read,
            "browser_fill": self._op_fill,
            "browser_select": self._op_select,
            "browser_click": self._op_click,
            "browser_close": self._op_close,
        }
        tool = name if isinstance(name, str) else str(name)
        try:
            if not isinstance(name, str) or name not in handlers:
                message = f"未知浏览器工具：{name!r}；可用：{', '.join(TOOL_NAMES)}"
                return _mk_result(False, False, message, {"tool": tool}, message)
            if args is not None and not isinstance(args, dict):
                message = f"参数必须是 JSON 对象（dict），收到：{type(args).__name__}"
                return _mk_result(False, False, message, {"tool": tool}, message)
            with self._lock:
                return handlers[name](dict(args or {}))
        except BrowserArgError as exc:
            message = f"参数错误：{exc}"
            return _mk_result(False, False, message, {"tool": tool}, str(exc))
        except Exception as exc:  # noqa: BLE001 - browser tools never raise to the planner
            message = f"浏览器工具执行失败：{type(exc).__name__}: {_short_err(exc)}"
            return _mk_result(False, False, message, {"tool": tool}, f"{type(exc).__name__}: {_short_err(exc)}")


__all__ = [
    "BrowserTools",
    "BrowserArgError",
    "TOOL_NAMES",
    "BROWSER_TEXT_LIMIT",
    "OBSERVE_BROWSER_TEXT_LIMIT",
    "DEFAULT_EDGE_PATH",
    "DEFAULT_PROFILE_DIR",
    "DEFAULT_FIXTURES_ROOT",
    "KNOWN_FIXTURES",
    "selector_from_args",
    "selector_candidates",
    "resolve_fixture",
    "validate_url",
]
