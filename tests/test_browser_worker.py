"""Tests for the v2.1 browser-session architecture: persistent worker thread,
cross-thread access, active-page/multi-window tracking, ``browser_new_window``,
``browser_maximize`` and ``browser_pages``.

Offline worker/helper tests (fast; no Edge / no Playwright launch)::

    D:\\APP\\deepseek\\许愿池\\luozi\\.venv\\Scripts\\python.exe -m unittest tests.test_browser_worker -v

Real Edge regression tests are opt-in (they open real Edge windows, send
Ctrl+N / Ctrl+L through ``ToolBox.press_keys``, perform a real maximize and
self-check no msedge.exe is left behind)::

    $env:LUOZI_V2_REAL_UI = "1"
    python -m unittest tests.test_browser_worker -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from luozi_v2 import _winhelp as W  # noqa: E402
from luozi_v2 import browser_tools as BT  # noqa: E402
from luozi_v2 import tools as T  # noqa: E402
from luozi_v2.browser_tools import (  # noqa: E402
    BrowserTimeoutError,
    BrowserTools,
)
from luozi_v2.tools import ToolBox  # noqa: E402

REAL_UI = os.environ.get("LUOZI_V2_REAL_UI") == "1"
UNIFORM_KEYS = {"ok", "verified", "summary", "data", "error"}
ZERO_WIDTH = "\u200b"


def assert_uniform(testcase: unittest.TestCase, result: object) -> dict:
    testcase.assertIsInstance(result, dict, f"result must be dict, got {type(result)!r}")
    testcase.assertTrue(UNIFORM_KEYS <= set(result), f"missing keys: {UNIFORM_KEYS - set(result)}")
    testcase.assertIsInstance(result["ok"], bool)
    testcase.assertIsInstance(result["verified"], bool)
    testcase.assertIsInstance(result["summary"], str)
    testcase.assertTrue(result["summary"].strip(), "summary must be non-empty")
    testcase.assertIsInstance(result["data"], dict)
    testcase.assertTrue(result["error"] is None or isinstance(result["error"], str))
    if result["ok"]:
        testcase.assertIsNone(result["error"], "ok=True must have error=None")
    else:
        testcase.assertFalse(result["verified"], "ok=False must have verified=False")
        testcase.assertTrue(result["error"], "ok=False must carry an error message")
    json.dumps(result, ensure_ascii=False)
    return result


def _msedge_pids() -> set[int]:
    return {
        int(proc["pid"])
        for proc in W.list_processes()
        if str(proc.get("name") or "").casefold() == "msedge.exe"
    }


def _owned_edge_windows(toolbox: ToolBox) -> list[dict]:
    pids = set(toolbox._browser.active_edge_pids())
    return [w for w in W.list_windows() if int(w.get("pid") or 0) in pids]


def _in_new_thread(fn, name: str = "voice-task-sim", timeout: float = 40.0):
    """Run ``fn`` in a brand-new thread (simulates a voice task worker thread)."""

    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["result"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=run, name=name, daemon=True)
    thread.start()
    thread.join(timeout)
    return thread, box


def _cleanup_box(box: ToolBox | None) -> None:
    if box is None:
        return
    try:
        browser = getattr(box, "_browser", None)
        if browser is not None:
            if browser.has_activity():
                box.cleanup()
            for pid in browser.active_edge_pids():
                W.terminate_process(pid)
        time.sleep(0.15)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# offline worker mechanics + pure active-page helpers
# ---------------------------------------------------------------------------


class WorkerOfflineTests(unittest.TestCase):
    def test_worker_is_lazy_daemon_and_forwards_from_any_thread(self):
        bt = BrowserTools()
        self.addCleanup(lambda: bt.stop_worker(2.0))
        # lazy: nothing started just by constructing / reading state / idle close
        self.assertFalse(bt.worker_alive())
        self.assertIsNone(bt.worker_ident)
        self.assertFalse(bt.is_live())
        self.assertIsNone(bt.observe())
        idle_close = assert_uniform(self, bt.close())
        self.assertTrue(idle_close["ok"] and idle_close["verified"])
        self.assertFalse(idle_close["data"]["closed"])
        self.assertFalse(bt.worker_alive(), "idle close must not start the worker")

        # first tool call starts the persistent daemon worker
        first = assert_uniform(self, bt.execute("browser_read", {}))
        self.assertFalse(first["ok"])
        self.assertIn("browser_open", first["error"])
        self.assertTrue(bt.worker_alive())
        worker_ident = bt.worker_ident
        self.assertIsNotNone(worker_ident)
        self.assertNotEqual(worker_ident, threading.get_ident())
        thread = bt._worker_thread
        self.assertIsNotNone(thread)
        self.assertTrue(thread.daemon)
        self.assertEqual(thread.name, "luozi-v2-browser")

        # every call – from the main thread or brand-new task threads – is
        # forwarded to the same worker (no Playwright thread-affinity error).
        for tool, args in (
            ("browser_pages", {}),
            ("browser_maximize", {}),
            ("browser_read", {}),
            ("browser_new_window", {}),
        ):
            caller_names: list[str] = []

            def call() -> tuple[dict, int, int]:
                caller_names.append(threading.current_thread().name)
                return bt.execute(tool, args), threading.get_ident(), int(bt.worker_ident or 0)

            task_thread, box = _in_new_thread(call, name="voice-task-" + tool)
            self.assertFalse(task_thread.is_alive())
            self.assertNotIn("error", box, box.get("error"))
            result, caller_ident, ident_seen = box["result"]
            result = assert_uniform(self, result)
            self.assertFalse(result["ok"])
            self.assertIn("browser_open", result["error"])
            self.assertNotIn("线程", result["error"])
            self.assertNotEqual(caller_ident, worker_ident)
            self.assertNotEqual(caller_ident, threading.get_ident())
            self.assertEqual(ident_seen, worker_ident)
            self.assertEqual(bt.worker_ident, worker_ident)
            self.assertTrue(bt.worker_alive())

        # close from yet another thread is forwarded to the same worker
        task_thread, box = _in_new_thread(lambda: (bt.close(), threading.get_ident(), bt.worker_ident), name="cleanup-thread")
        self.assertFalse(task_thread.is_alive())
        self.assertNotIn("error", box, box.get("error"))
        closed, caller_ident, ident_seen = box["result"]
        closed = assert_uniform(self, closed)
        self.assertTrue(closed["ok"] and closed["verified"])
        self.assertFalse(closed["data"]["closed"])
        self.assertNotEqual(caller_ident, worker_ident)
        self.assertEqual(ident_seen, worker_ident)

        self.assertTrue(bt.stop_worker(2.0))
        self.assertFalse(bt.worker_alive())
        self.assertIsNone(bt.worker_ident)

    def test_worker_timeout_is_readable_and_worker_recovers(self):
        bt = BrowserTools()
        self.addCleanup(lambda: bt.stop_worker(2.0))
        with self.assertRaises(BrowserTimeoutError):
            bt._submit(lambda: (time.sleep(0.5), "late")[1], 0.08)
        self.assertTrue(bt.worker_alive())
        # job after the stalled one still runs on the same worker once it frees up
        self.assertEqual(bt._submit(lambda value: value * 2, 3.0, 21), 42)
        result = assert_uniform(self, bt.execute("browser_read", {}))
        self.assertFalse(result["ok"])
        self.assertIn("browser_open", result["error"])
        self.assertTrue(bt.stop_worker(2.0))
        self.assertFalse(bt.worker_alive())

    def test_title_hint_parsing_and_active_page_matching(self):
        clean = BrowserTools._clean_window_title
        cases = [
            (f"个人资料 - 评测商城 和另外 2 个页面 - 个人 - Microsoft{ZERO_WIDTH} Edge", "个人资料 - 评测商城"),
            (f"新建标签页 - 个人 - Microsoft{ZERO_WIDTH} Edge", "新建标签页"),
            (f"about:blank 和另外 2 个页面 - 个人 - Microsoft{ZERO_WIDTH} Edge", "about:blank"),
            (f"Visual Canvas 评测 - 个人 - Microsoft{ZERO_WIDTH} Edge", "Visual Canvas 评测"),
            (f"冒险王 - 搜索 - 个人 - Microsoft{ZERO_WIDTH} Edge", "冒险王 - 搜索"),
            (f"Luozi v2 评测商城 - Microsoft{ZERO_WIDTH} Edge", "Luozi v2 评测商城"),
            ("Luozi v2 评测商城 - Microsoft Edge", "Luozi v2 评测商城"),
            ("", ""),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(clean(raw), expected)

        class FakePage:
            def __init__(self, title: str, url: str) -> None:
                self._title = title
                self.url = url

            def title(self) -> str:
                return self._title

            def is_closed(self) -> bool:
                return False

        bt = BrowserTools()
        index = FakePage("Luozi v2 评测商城", "file:///D:/x/index.html")
        profile = FakePage("个人资料 - 评测商城", "file:///D:/x/profile.html")
        ntp = FakePage("新建标签页", "https://ntp.msn.cn/edge/ntp")
        blank = FakePage("", "about:blank")
        pages = [index, profile, ntp, blank]

        raw_profile = f"个人资料 - 评测商城 和另外 3 个页面 - 个人 - Microsoft{ZERO_WIDTH} Edge"
        self.assertIs(bt._match_page_for_hint(clean(raw_profile), pages, raw_profile), profile)
        self.assertIs(bt._match_page_for_hint("新建标签页", pages), ntp)
        self.assertIs(bt._match_page_for_hint("about:blank", pages), blank)
        self.assertIsNone(bt._match_page_for_hint("不存在的标题", pages))
        self.assertIsNone(bt._match_page_for_hint("", pages))

        # two about:blank pages: prefer the last active one, else the newest
        blank2 = FakePage("", "about:blank")
        pages2 = [blank, index, blank2]
        bt._active_page = blank
        self.assertIs(bt._match_page_for_hint("about:blank", pages2), blank)
        bt._active_page = None
        self.assertIs(bt._match_page_for_hint("about:blank", pages2), blank2)

        # raw-title fallback still finds the page when the profile name has '-'
        raw_odd = f"个人资料 - 评测商城 - 我的-配置 - Microsoft{ZERO_WIDTH} Edge"
        self.assertIs(bt._match_page_for_hint(clean(raw_odd), pages, raw_odd), profile)

    def test_new_tool_names_registered_and_offline_contract(self):
        before = _msedge_pids()
        for name in ("browser_new_window", "browser_maximize", "browser_pages"):
            self.assertIn(name, T.TOOL_NAMES)
            self.assertEqual(T._TOOL_HANDLERS[name], "_tool_" + name)
            self.assertIn(name, BT.TOOL_NAMES)
        self.assertEqual(set(BT.TOOL_METHODS), set(BT.TOOL_NAMES))
        self.assertEqual(len(T.TOOL_NAMES), 31)
        with tempfile.TemporaryDirectory(prefix="luozi_v2_worker_") as tmp:
            tb = ToolBox(sandbox_root=tmp)
            for name, args in (
                ("browser_new_window", {}),
                ("browser_new_window", {"fixture": "index"}),
                ("browser_maximize", {}),
                ("browser_pages", {}),
            ):
                with self.subTest(tool=name, args=args):
                    r = assert_uniform(self, tb.execute(name, args))
                    self.assertFalse(r["ok"])
                    self.assertIn("browser_open", r["error"])
            # argument validation happens before any Edge launch
            for name, args in (
                ("browser_new_window", {"fixture": "index", "url": "https://example.com"}),
                ("browser_new_window", {"fixture": "nope"}),
                ("browser_new_window", {"fixture": "../index"}),
                ("browser_new_window", {"url": "javascript:alert(1)"}),
                ("browser_new_window", {"url": "file:///C:/Windows/win.ini"}),
            ):
                with self.subTest(tool=name, args=args):
                    r = assert_uniform(self, tb.execute(name, args))
                    self.assertFalse(r["ok"])
                    self.assertFalse(r["verified"])
            self.assertNotIn("browser", tb.observe(max_chars=300))
            gs = assert_uniform(self, tb.execute("get_state"))
            self.assertNotIn("browser", gs["data"])
            cleanup = assert_uniform(self, tb.cleanup())
            self.assertTrue(cleanup["ok"] and cleanup["verified"], cleanup)
        self.assertEqual(_msedge_pids(), before, "offline new-tool checks must not launch Edge")


# ---------------------------------------------------------------------------
# real Edge regression: cross-thread, multi-window, maximize, Ctrl+N / Ctrl+L
# ---------------------------------------------------------------------------


@unittest.skipUnless(REAL_UI, "real worker test: set LUOZI_V2_REAL_UI=1 to run real Edge")
class BrowserWorkerRealTests(unittest.TestCase):
    def setUp(self):
        self._baseline_edge = _msedge_pids()
        self.main_ident = threading.get_ident()
        self.tb = ToolBox()
        self.addCleanup(lambda: _cleanup_box(self.tb))

    def _assert_no_new_edge(self, context: str = ""):
        deadline = time.monotonic() + 3.0
        remaining = _msedge_pids() - self._baseline_edge
        while remaining and time.monotonic() < deadline:
            time.sleep(0.1)
            remaining = _msedge_pids() - self._baseline_edge
        self.assertEqual(remaining, set(), f"Edge process(es) left behind {context}: {remaining}")

    def _focus_owned_edge(self) -> int:
        windows = _owned_edge_windows(self.tb)
        self.assertTrue(windows, "an owned Edge window should exist")
        hwnd = int(windows[0]["hwnd"])
        if int(W.foreground_hwnd() or 0) != hwnd:
            self.assertTrue(W.focus_window(hwnd, 2.5), f"could not focus our Edge window {hwnd}")
        time.sleep(0.3)
        return hwnd

    # -- 1) cross-thread open / read / click / close / cleanup -------------

    def test_01_cross_thread_task_threads_real(self):
        tb = self.tb
        worker_before = tb._browser.worker_ident
        self.assertIsNone(worker_before, "worker should be lazy before first browser call")

        # Thread A: browser_open (new task thread, like voice.py call_orchestrator_async)
        t0 = time.perf_counter()
        ta, box = _in_new_thread(
            lambda: (
                tb.execute("browser_open", {"fixture": "index"}),
                threading.get_ident(),
                tb._browser.worker_ident,
            ),
            name="voice-task-A-open",
        )
        dt_open = time.perf_counter() - t0
        self.assertFalse(ta.is_alive())
        self.assertNotIn("error", box, box.get("error"))
        open_r, caller_a, worker_a = box["result"]
        open_r = assert_uniform(self, open_r)
        self.assertTrue(open_r["ok"], open_r)
        self.assertTrue(open_r["verified"], open_r)
        self.assertEqual(open_r["data"]["title"], "Luozi v2 评测商城")
        self.assertLess(dt_open, 10.0)
        self.assertNotEqual(caller_a, self.main_ident)
        self.assertNotEqual(worker_a, caller_a)
        self.assertNotEqual(worker_a, self.main_ident)
        self.assertEqual(tb._browser.worker_ident, worker_a)
        self.assertTrue(tb._browser.worker_alive())
        worker_ident = worker_a

        # Thread B: a *different* new task thread reads the page opened by A,
        # fills + clicks (this used to fail with "浏览器会话只能在启动它的线程中操作").
        t0 = time.perf_counter()

        def thread_b_work():
            ident = threading.get_ident()
            read1 = tb.execute("browser_read", {})
            fill = tb.execute("browser_fill", {"selector": "#search", "value": "Luozi"})
            click = tb.execute("browser_click", {"selector": "#searchBtn"})
            read2 = tb.execute("browser_read", {})
            return ident, read1, fill, click, read2, tb._browser.worker_ident

        tb_thread, box_b = _in_new_thread(thread_b_work, name="voice-task-B-read")
        dt_b = time.perf_counter() - t0
        self.assertFalse(tb_thread.is_alive())
        self.assertNotIn("error", box_b, box_b.get("error"))
        caller_b, read1, fill, click, read2, worker_b = box_b["result"]
        read1 = assert_uniform(self, read1)
        fill = assert_uniform(self, fill)
        click = assert_uniform(self, click)
        read2 = assert_uniform(self, read2)
        self.assertNotEqual(caller_b, caller_a)
        self.assertNotEqual(caller_b, worker_ident)
        self.assertEqual(worker_b, worker_ident)
        self.assertTrue(read1["ok"] and read1["verified"], read1)
        self.assertEqual(read1["data"]["title"], "Luozi v2 评测商城")
        self.assertIn("Luozi v2 评测商城", read1["data"]["text"])
        self.assertTrue(fill["ok"] and fill["verified"], fill)
        self.assertEqual(fill["data"]["readback"], "Luozi")
        self.assertTrue(click["ok"] and click["verified"], click)
        self.assertIn("Luozi v2 工具优先架构", click["data"]["text"])
        self.assertIn("Luozi v2 工具优先架构", read2["data"]["text"])
        for result in (read1, fill, click, read2):
            self.assertNotIn("线程亲和", result["summary"])
            self.assertNotIn("只能在启动它的线程", json.dumps(result, ensure_ascii=False))
        self.assertLess(dt_b, 10.0)

        # observe() from the main thread while the session belongs to the worker
        obs = tb.observe(max_chars=800)
        self.assertIn("browser", obs)
        self.assertEqual(obs["browser"]["title"], "Luozi v2 评测商城")
        self.assertIn("Luozi v2 工具优先架构", obs["browser"]["text"])
        self.assertEqual(tb._browser.worker_ident, worker_ident)
        print(
            f"\n[worker-real] cross-thread open: {dt_open:.2f}s (caller={caller_a}, worker={worker_a}); "
            f"read/fill/click/read in new thread: {dt_b:.2f}s (caller={caller_b}, same worker={worker_ident})"
        )

        # Thread C: close + cleanup from yet another new thread; no Edge left.
        t0 = time.perf_counter()

        def thread_c_work():
            ident = threading.get_ident()
            closed = tb.execute("browser_close", {})
            cleaned = tb.cleanup()
            return ident, closed, cleaned, tb._browser.worker_ident

        tc, box_c = _in_new_thread(thread_c_work, name="cleanup-thread-C")
        dt_c = time.perf_counter() - t0
        self.assertFalse(tc.is_alive())
        self.assertNotIn("error", box_c, box_c.get("error"))
        caller_c, closed, cleaned, worker_c = box_c["result"]
        closed = assert_uniform(self, closed)
        cleaned = assert_uniform(self, cleaned)
        self.assertTrue(closed["ok"] and closed["verified"], closed)
        self.assertEqual(closed["data"]["remaining_edge_pids"], [])
        self.assertTrue(cleaned["ok"] and cleaned["verified"], cleaned)
        self.assertEqual(cleaned["data"]["remaining"], [])
        self.assertNotEqual(caller_c, worker_ident)
        self.assertEqual(worker_c, worker_ident)
        self.assertFalse(tb._browser.is_live())
        self.assertNotIn("browser", tb.observe(max_chars=400))
        self._assert_no_new_edge("after cross-thread browser_close + cleanup")
        self.assertEqual(_owned_edge_windows(tb), [])
        self.assertLess(dt_c, 10.0)
        print(f"[worker-real] close+cleanup from thread C: {dt_c:.2f}s; msedge left: {sorted(_msedge_pids() - self._baseline_edge)}")

        # Reopen after close from a *new* thread (worker reused across sessions),
        # read from another new thread, then cleanup from a third thread.
        td, box_d = _in_new_thread(lambda: tb.execute("browser_open", {"fixture": "notice"}), name="voice-task-D-reopen")
        self.assertFalse(td.is_alive())
        self.assertNotIn("error", box_d, box_d.get("error"))
        again = assert_uniform(self, box_d["result"])
        self.assertTrue(again["ok"] and again["verified"], again)
        self.assertEqual(again["data"]["title"], "维护通知 - 评测商城")
        te, box_e = _in_new_thread(lambda: tb.execute("browser_read", {}), name="voice-task-E-read")
        self.assertFalse(te.is_alive())
        self.assertNotIn("error", box_e, box_e.get("error"))
        again_read = assert_uniform(self, box_e["result"])
        self.assertTrue(again_read["ok"] and again_read["verified"], again_read)
        self.assertIn("维护通知", again_read["data"]["text"])
        tf, box_f = _in_new_thread(lambda: tb.cleanup(), name="cleanup-thread-F")
        self.assertFalse(tf.is_alive())
        self.assertNotIn("error", box_f, box_f.get("error"))
        again_clean = assert_uniform(self, box_f["result"])
        self.assertTrue(again_clean["ok"] and again_clean["verified"], again_clean)
        self.assertEqual(tb._browser.worker_ident, worker_ident, "worker stays the same across close/reopen")
        self._assert_no_new_edge("after reopen + cleanup")
        print("[worker-real] reopen in new thread, read in another, cleanup in third: OK; no msedge left")

    # -- 2) new real window + active page + maximize --------------------------

    def test_02_new_window_active_page_and_maximize_real(self):
        tb = self.tb
        opened = assert_uniform(self, tb.execute("browser_open", {"fixture": "index"}))
        self.assertTrue(opened["ok"] and opened["verified"], opened)
        windows_before = _owned_edge_windows(tb)
        self.assertEqual(len(windows_before), 1, f"expected a normalised single Edge window, got {windows_before}")
        first = assert_uniform(self, tb.execute("browser_pages", {}))
        self.assertTrue(first["ok"] and first["verified"], first)
        self.assertEqual(first["data"]["count"], 1)
        self.assertEqual(first["data"]["active_index"], 0)
        self.assertEqual(first["data"]["window_count"], 1)
        self.assertEqual(first["data"]["pages"][0]["title"], "Luozi v2 评测商城")
        self.assertTrue(first["data"]["pages"][0]["active"])

        # --- browser_new_window (fixture=profile) creates a REAL new Edge window
        t0 = time.perf_counter()
        nw = tb.execute("browser_new_window", {"fixture": "profile"})
        dt_nw = time.perf_counter() - t0
        nw = assert_uniform(self, nw)
        self.assertTrue(nw["ok"], nw)
        self.assertTrue(nw["verified"], nw)
        self.assertLess(dt_nw, 10.0)
        d = nw["data"]
        self.assertTrue(d["new_window"])
        self.assertEqual(d["title"], "个人资料 - 评测商城")
        self.assertTrue(d["url"].endswith("profile.html"), d["url"])
        self.assertEqual(d["page_count"], 2)
        self.assertEqual(d["window_count"], 2)
        self.assertEqual(d["active_index"], 1)
        self.assertEqual(len(d["pages"]), 2)
        self.assertTrue(d["pages"][1]["active"])
        self.assertIsNotNone(d["window"])
        new_hwnd = int(d["window"]["hwnd"])
        self.assertGreater(new_hwnd, 0)
        windows_after = _owned_edge_windows(tb)
        self.assertEqual(len(windows_after), 2, f"window count should grow by 1, got {windows_after}")
        self.assertIn(new_hwnd, {int(w["hwnd"]) for w in windows_after})
        print(f"\n[worker-real] browser_new_window: {dt_nw:.2f}s -> title={d['title']!r}, hwnd={new_hwnd}, pages={d['page_count']}, windows={d['window_count']}")

        # browser_read / browser_pages now follow the NEW window (active page)
        rd = assert_uniform(self, tb.execute("browser_read", {}))
        self.assertTrue(rd["ok"] and rd["verified"], rd)
        self.assertEqual(rd["data"]["title"], "个人资料 - 评测商城")
        self.assertTrue(rd["data"]["url"].endswith("profile.html"))
        self.assertIn("个人资料", rd["data"]["text"])
        self.assertEqual(rd["data"]["page_count"], 2)
        self.assertEqual(rd["data"]["active_index"], 1)
        self.assertEqual({i["id"] for i in rd["data"]["inputs"]}, {"name", "email"})
        pages_now = assert_uniform(self, tb.execute("browser_pages", {}))
        self.assertTrue(pages_now["ok"] and pages_now["verified"], pages_now)
        self.assertEqual(pages_now["data"]["count"], 2)
        self.assertEqual(pages_now["data"]["window_count"], 2)
        self.assertEqual(pages_now["data"]["active_index"], 1)
        titles = [p["title"] for p in pages_now["data"]["pages"]]
        self.assertIn("Luozi v2 评测商城", titles)
        self.assertIn("个人资料 - 评测商城", titles)
        self.assertTrue(pages_now["data"]["pages"][1]["active"])
        # fill works on the new active page (#name exists only in profile.html)
        f = assert_uniform(self, tb.execute("browser_fill", {"selector": "#name", "value": "新窗口用户"}))
        self.assertTrue(f["ok"] and f["verified"], f)
        self.assertEqual(f["data"]["readback"], "新窗口用户")

        # --- browser_maximize on the active (new) Edge window
        before_bounds = W.window_info(new_hwnd).get("bounds") or {}
        zoomed_before = BrowserTools._is_zoomed(new_hwnd)
        if zoomed_before:
            # make the "bounds grow" observation meaningful: restore first
            W.show_window(new_hwnd, 9)  # SW_RESTORE
            time.sleep(0.5)
            W.focus_window(new_hwnd, 2.0)
            time.sleep(0.2)
            before_bounds = W.window_info(new_hwnd).get("bounds") or {}
        restored_normal = not BrowserTools._is_zoomed(new_hwnd)
        t0 = time.perf_counter()
        m = tb.execute("browser_maximize", {})
        dt_m = time.perf_counter() - t0
        m = assert_uniform(self, m)
        self.assertTrue(m["ok"], m)
        self.assertLess(dt_m, 10.0)
        md = m["data"]
        self.assertEqual(md["window"]["hwnd"], new_hwnd, f"maximize should target the active page's window, got {md['window']}")
        self.assertGreater(md["screen"]["width"], 0)
        self.assertGreater(md["screen"]["height"], 0)
        after_bounds = md["bounds"]
        self.assertTrue(m["verified"], m)
        self.assertTrue(md["maximized"])
        self.assertTrue(md["zoomed"] or (
            after_bounds["width"] >= md["screen"]["width"] - 30 and after_bounds["height"] >= md["screen"]["height"] - 30
        ), m)
        if restored_normal and before_bounds.get("width"):
            self.assertGreaterEqual(after_bounds["width"], before_bounds["width"])
            self.assertGreaterEqual(after_bounds["height"], before_bounds["height"])
            self.assertGreater(after_bounds["width"] * after_bounds["height"], before_bounds["width"] * before_bounds["height"])
        print(
            f"[worker-real] browser_maximize: {dt_m:.2f}s -> hwnd={md['window']['hwnd']}, zoomed={md['zoomed']}, "
            f"bounds {before_bounds.get('width')}x{before_bounds.get('height')} -> {after_bounds['width']}x{after_bounds['height']} "
            f"(screen {md['screen']['width']}x{md['screen']['height']})"
        )
        # both windows still alive; the page is still readable after maximize
        self.assertEqual(len(_owned_edge_windows(tb)), 2)
        rd2 = assert_uniform(self, tb.execute("browser_read", {}))
        self.assertTrue(rd2["ok"], rd2)
        self.assertEqual(rd2["data"]["title"], "个人资料 - 评测商城")

        # --- close: zero Edge residue
        t0 = time.perf_counter()
        closed = assert_uniform(self, tb.execute("browser_close", {}))
        dt_close = time.perf_counter() - t0
        self.assertTrue(closed["ok"] and closed["verified"], closed)
        self.assertEqual(closed["data"]["remaining_edge_pids"], [])
        self.assertLess(dt_close, 10.0)
        self._assert_no_new_edge("after multi-window browser_close")
        self.assertEqual(_owned_edge_windows(tb), [])
        self.assertNotIn("browser", tb.observe(max_chars=400))
        print(f"[worker-real] multi-window browser_close: {dt_close:.2f}s; no msedge left")

    # -- 3) Ctrl+N (user-created new window) is tracked & readable -----------

    def test_03_ctrl_n_window_tracked_real(self):
        tb = self.tb
        opened = assert_uniform(self, tb.execute("browser_open", {"fixture": "index"}))
        self.assertTrue(opened["ok"] and opened["verified"], opened)
        self._focus_owned_edge()
        self.assertEqual(len(_owned_edge_windows(tb)), 1)

        t0 = time.perf_counter()
        keys = assert_uniform(self, tb.execute("press_keys", {"keys": "ctrl+n"}))
        self.assertTrue(keys["ok"], keys)
        # Ctrl+N is real keyboard input; the new window takes ~1.2s to show up
        # in context.pages.  browser_read/observe absorb that delay when the
        # foreground Edge title does not match any known page yet.
        new_read = None
        deadline = time.monotonic() + 8.0
        attempts = 0
        while time.monotonic() < deadline:
            attempts += 1
            windows = _owned_edge_windows(tb)
            if len(windows) >= 2:
                rd = tb.execute("browser_read", {})
                if rd.get("ok") and rd["data"].get("title") != "Luozi v2 评测商城":
                    new_read = rd
                    break
            time.sleep(0.25)
        dt_ctrl_n = time.perf_counter() - t0
        self.assertIsNotNone(new_read, "Ctrl+N new window/page was not tracked/readable within 8s")
        new_read = assert_uniform(self, new_read)
        self.assertTrue(new_read["ok"] and new_read["verified"], new_read)
        d = new_read["data"]
        self.assertNotEqual(d["title"], "Luozi v2 评测商城")
        self.assertFalse(str(d["url"]).endswith("index.html"))
        self.assertGreaterEqual(d["page_count"], 2)
        self.assertGreaterEqual(len(_owned_edge_windows(tb)), 2)
        pages_info = assert_uniform(self, tb.execute("browser_pages", {}))
        self.assertTrue(pages_info["ok"], pages_info)
        self.assertGreaterEqual(pages_info["data"]["count"], 2)
        self.assertGreaterEqual(pages_info["data"]["window_count"], 2)
        self.assertTrue(any(p["title"] == "Luozi v2 评测商城" for p in pages_info["data"]["pages"]))
        active = pages_info["data"]["pages"][pages_info["data"]["active_index"]]
        self.assertTrue(active["active"])
        self.assertEqual(active["title"], d["title"])
        print(
            f"\n[worker-real] Ctrl+N tracked: {dt_ctrl_n:.2f}s (polls={attempts}) -> title={d['title']!r}, url={d['url']!r}, "
            f"pages={d['page_count']}, windows={len(_owned_edge_windows(tb))}"
        )
        # old page is still there; read the new active page again to confirm stability
        rd2 = assert_uniform(self, tb.execute("browser_read", {}))
        self.assertTrue(rd2["ok"], rd2)
        self.assertNotEqual(rd2["data"]["title"], "Luozi v2 评测商城")

        closed = assert_uniform(self, tb.execute("browser_close", {}))
        self.assertTrue(closed["ok"] and closed["verified"], closed)
        self.assertEqual(closed["data"]["remaining_edge_pids"], [])
        self._assert_no_new_edge("after Ctrl+N test")

    # -- 4) Ctrl+L → Bing search (optional; skipped if the network is unavailable)

    def test_04_ctrl_l_bing_optional_real(self):
        tb = self.tb
        opened = assert_uniform(self, tb.execute("browser_open", {"fixture": "index"}))
        self.assertTrue(opened["ok"] and opened["verified"], opened)
        self._focus_owned_edge()
        t0 = time.perf_counter()
        W.send_key_combo("ctrl+l")
        time.sleep(0.35)
        W.send_text("https://cn.bing.com/search?q=冒险王")
        time.sleep(0.25)
        W.send_key_combo("enter")
        got = None
        deadline = time.monotonic() + 16.0
        last: dict | None = None
        while time.monotonic() < deadline:
            rd = tb.execute("browser_read", {})
            if rd.get("ok"):
                last = rd
                d = rd.get("data") or {}
                title = str(d.get("title") or "")
                url = str(d.get("url") or "")
                if "冒险王" in title and "bing" in url.lower():
                    got = rd
                    break
            time.sleep(0.5)
        dt = time.perf_counter() - t0
        closed = assert_uniform(self, tb.execute("browser_close", {}))
        self.assertTrue(closed["ok"] and closed["verified"], closed)
        self._assert_no_new_edge("after Ctrl+L Bing test")
        if got is None:
            last_info = ""
            if last is not None:
                last_info = f"last title={last['data'].get('title')!r}, url={last['data'].get('url')!r}"
            self.skipTest(f"Bing search did not load within 16s in this environment ({last_info}); optional network check skipped")
        d = got["data"]
        self.assertIn("bing", str(d["url"]).lower())
        self.assertIn("冒险王", str(d["title"]))
        self.assertTrue(d.get("links") or "冒险王" in str(d.get("text")), "Bing result page should expose links or result text")
        print(
            f"\n[worker-real] Ctrl+L -> Bing loaded in {dt:.2f}s: title={d['title']!r}, url={str(d['url'])[:90]!r}, "
            f"links={len(d.get('links') or [])}, text_len={len(str(d.get('text') or ''))}"
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
