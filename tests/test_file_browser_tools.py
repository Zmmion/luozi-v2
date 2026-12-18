"""Tests for Luozi v2 sandbox file tools and Playwright/Edge browser DOM tools.

Fast offline tests (no UI, no Edge, well under 10s)::

    D:\\APP\\deepseek\\许愿池\\luozi\\.venv\\Scripts\\python.exe -m unittest tests.test_file_browser_tools -v

Real Edge browser tests are opt-in (they open a real Microsoft Edge window and
close it at the end)::

    $env:LUOZI_V2_REAL_UI = "1"
    python -m unittest tests.test_file_browser_tools.BrowserRealTests -v
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from luozi_v2 import browser_tools as BT  # noqa: E402
from luozi_v2 import tools as T  # noqa: E402
from luozi_v2 import _winhelp as W  # noqa: E402
from luozi_v2.browser_tools import (  # noqa: E402
    BrowserArgError,
    BrowserTools,
    resolve_fixture,
    selector_candidates,
    selector_from_args,
    validate_url,
)
from luozi_v2.tools import ToolBox  # noqa: E402

REAL_UI = os.environ.get("LUOZI_V2_REAL_UI") == "1"
UNIFORM_KEYS = {"ok", "verified", "summary", "data", "error"}
FIXTURE_DIR = (ROOT / "eval" / "web").resolve()
EXPECTED_TOOLS = {
    "get_state",
    "list_windows",
    "open_app",
    "close_app",
    "calculator_compute",
    "explorer_list",
    "list_files",
    "read_text",
    "write_text",
    "append_text",
    "rename_path",
    "delete_path",
    "browser_open",
    "browser_read",
    "browser_fill",
    "browser_select",
    "browser_click",
    "browser_close",
    "browser_new_window",
    "browser_maximize",
    "browser_pages",
    "visual_click",
    "wechat_enter",
    "wechat_open_chat",
    "desktop_click",
    "read_window",
    "press_keys",
    "type_text",
    "uia_find",
    "uia_click",
    "uia_set_text",
}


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


# ---------------------------------------------------------------------------
# sandbox file tools (temporary directories only; no UI)
# ---------------------------------------------------------------------------


class SandboxFileToolsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="luozi_v2_sandbox_")
        self.base = Path(self._tmp.name).resolve()
        self.sandbox = self.base / "sandbox 沙盒"
        self.sandbox.mkdir()
        self.outside = self.base / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("TOP SECRET", encoding="utf-8")
        self.tb = ToolBox(sandbox_root=str(self.sandbox))

    def tearDown(self):
        self._tmp.cleanup()

    def p(self, *parts: str) -> str:
        return str(self.sandbox.joinpath(*parts))

    # -- root resolution -----------------------------------------------------

    def test_default_sandbox_and_env_override(self):
        default_box = ToolBox()
        self.assertEqual(default_box._sandbox_root, (ROOT / "_sandbox").resolve())
        old = os.environ.get(T.SANDBOX_ENV)
        try:
            os.environ[T.SANDBOX_ENV] = str(self.sandbox)
            env_box = ToolBox()
            self.assertEqual(env_box._sandbox_root, self.sandbox)
            # explicit constructor argument wins over the env var
            explicit = ToolBox(sandbox_root=str(self.outside))
            self.assertEqual(explicit._sandbox_root, self.outside)
        finally:
            if old is None:
                os.environ.pop(T.SANDBOX_ENV, None)
            else:
                os.environ[T.SANDBOX_ENV] = old

    # -- write / read --------------------------------------------------------

    def test_write_new_file_and_read_back(self):
        target = self.p("notes", "hello.txt")
        text = "你好 Luozi\n第二行 with ASCII\n"
        r = assert_uniform(self, self.tb.execute("write_text", {"path": target, "text": text}))
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        self.assertTrue(r["data"]["verified_content"])
        self.assertTrue(r["data"]["created"])
        self.assertFalse(r["data"]["overwrote"])
        self.assertEqual(r["data"]["bytes"], len(text.encode("utf-8")))
        self.assertEqual(r["data"]["path"], os.path.normpath(target))
        self.assertEqual(Path(target).read_bytes(), text.encode("utf-8"))
        # parent directories were created automatically; no BOM / CRLF translation
        self.assertTrue(Path(target).parent.is_dir())
        self.assertNotIn(b"\r\n", Path(target).read_bytes())

        rr = assert_uniform(self, self.tb.execute("read_text", {"path": target}))
        self.assertTrue(rr["ok"] and rr["verified"], rr)
        self.assertEqual(rr["data"]["text"], text)
        self.assertEqual(rr["data"]["chars"], len(text))
        self.assertEqual(rr["data"]["total_chars"], len(text))
        self.assertFalse(rr["data"]["truncated"])
        self.assertEqual(rr["data"]["path"], os.path.normpath(target))
        self.assertFalse(rr["data"]["lossy"])

    def test_read_text_truncation_and_errors(self):
        target = self.p("long.txt")
        content = "0123456789" * 12
        self.assertTrue(self.tb.execute("write_text", {"path": target, "text": content})["ok"])
        r = assert_uniform(self, self.tb.execute("read_text", {"path": target, "max_chars": 10}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertEqual(r["data"]["text"], "0123456789")
        self.assertEqual(r["data"]["chars"], 10)
        self.assertEqual(r["data"]["total_chars"], len(content))
        self.assertTrue(r["data"]["truncated"])

        missing = assert_uniform(self, self.tb.execute("read_text", {"path": self.p("nope.txt")}))
        self.assertFalse(missing["ok"])
        self.assertIn("不存在", missing["error"])
        self.assertFalse(missing["verified"])

        (self.sandbox / "adir").mkdir()
        as_dir = assert_uniform(self, self.tb.execute("read_text", {"path": self.p("adir")}))
        self.assertFalse(as_dir["ok"])
        self.assertIn("目录", as_dir["error"])

        for bad in ({"path": target, "max_chars": 0}, {"path": target, "max_chars": "x"}, {"path": target, "max_chars": True}):
            with self.subTest(bad=bad):
                rr = assert_uniform(self, self.tb.execute("read_text", bad))
                self.assertFalse(rr["ok"])

    # -- overwrite guard -----------------------------------------------------

    def test_overwrite_guard_and_explicit_overwrite(self):
        target = self.p("existing.txt")
        first = assert_uniform(self, self.tb.execute("write_text", {"path": target, "text": "first"}))
        self.assertTrue(first["ok"] and first["verified"], first)

        # existing file + no explicit overwrite=true -> refused, content untouched
        refused = assert_uniform(self, self.tb.execute("write_text", {"path": target, "text": "second"}))
        self.assertFalse(refused["ok"])
        self.assertFalse(refused["verified"])
        self.assertIn("overwrite", refused["error"])
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "first")

        refused2 = assert_uniform(
            self, self.tb.execute("write_text", {"path": target, "text": "second", "overwrite": False})
        )
        self.assertFalse(refused2["ok"])
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "first")

        # invalid overwrite value is rejected before touching the file
        bad_bool = assert_uniform(
            self, self.tb.execute("write_text", {"path": target, "text": "second", "overwrite": "maybe"})
        )
        self.assertFalse(bad_bool["ok"])
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "first")

        # explicit overwrite=true replaces content and verifies by read-back
        replaced = assert_uniform(
            self, self.tb.execute("write_text", {"path": target, "text": "second, longer", "overwrite": True})
        )
        self.assertTrue(replaced["ok"] and replaced["verified"], replaced)
        self.assertTrue(replaced["data"]["verified_content"])
        self.assertTrue(replaced["data"]["overwrote"])
        self.assertFalse(replaced["data"]["created"])
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "second, longer")

        # string "true" is coerced like the other boolean args
        replaced2 = assert_uniform(
            self, self.tb.execute("write_text", {"path": target, "text": "third", "overwrite": "true"})
        )
        self.assertTrue(replaced2["ok"], replaced2)
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "third")

    def test_write_empty_file_and_invalid_args(self):
        target = self.p("empty.txt")
        r = assert_uniform(self, self.tb.execute("write_text", {"path": target, "text": ""}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertEqual(r["data"]["bytes"], 0)
        self.assertEqual(Path(target).read_bytes(), b"")
        rr = assert_uniform(self, self.tb.execute("read_text", {"path": target}))
        self.assertTrue(rr["ok"])
        self.assertEqual(rr["data"]["text"], "")
        self.assertEqual(rr["data"]["chars"], 0)

        for bad in (
            {"path": self.p("x.txt")},
            {"path": self.p("x.txt"), "text": 123},
            {"path": self.p("x.txt"), "text": None},
            {"path": self.p("x.txt"), "text": "x" * (T.MAX_SANDBOX_TEXT_CHARS + 1)},
            {"text": "x"},
            {"path": 123, "text": "x"},
        ):
            with self.subTest(bad=str(bad)[:80]):
                rr = assert_uniform(self, self.tb.execute("write_text", bad))
                self.assertFalse(rr["ok"])
        self.assertFalse((self.sandbox / "x.txt").exists())

        # writing onto a directory is refused
        (self.sandbox / "adir").mkdir()
        rdir = assert_uniform(self, self.tb.execute("write_text", {"path": self.p("adir"), "text": "x", "overwrite": True}))
        self.assertFalse(rdir["ok"])
        self.assertIn("目录", rdir["error"])

    # -- append --------------------------------------------------------------

    def test_append_text_newline_handling(self):
        target = self.p("journal.md")
        self.assertTrue(self.tb.execute("write_text", {"path": target, "text": "# 日志\n- 第一条\n"})["ok"])
        a1 = assert_uniform(self, self.tb.execute("append_text", {"path": target, "text": "第二条"}))
        self.assertTrue(a1["ok"] and a1["verified"], a1)
        expected = "# 日志\n- 第一条\n第二条\n"
        self.assertEqual(Path(target).read_text(encoding="utf-8"), expected)
        self.assertEqual(a1["data"]["text"], expected)
        self.assertEqual(a1["data"]["appended"], "第二条\n")
        self.assertTrue(a1["data"]["normalized_newline"])
        self.assertTrue(a1["data"]["verified_content"])
        self.assertEqual(a1["data"]["bytes"], len(expected.encode("utf-8")))
        self.assertEqual(a1["data"]["path"], os.path.normpath(target))

        # already ends with newline and appended text ends with newline -> no change
        a2 = assert_uniform(self, self.tb.execute("append_text", {"path": target, "text": "第三条\n"}))
        self.assertTrue(a2["ok"] and a2["verified"], a2)
        self.assertFalse(a2["data"]["normalized_newline"])
        self.assertEqual(a2["data"]["appended"], "第三条\n")
        expected2 = expected + "第三条\n"
        self.assertEqual(Path(target).read_text(encoding="utf-8"), expected2)

        # existing content without trailing newline gets one inserted before the addition
        bare = self.p("bare.txt")
        self.assertTrue(self.tb.execute("write_text", {"path": bare, "text": "no-newline"})["ok"])
        a3 = assert_uniform(self, self.tb.execute("append_text", {"path": bare, "text": "next"}))
        self.assertTrue(a3["ok"], a3)
        self.assertEqual(Path(bare).read_text(encoding="utf-8"), "no-newline\nnext\n")
        self.assertEqual(a3["data"]["appended"], "\nnext\n")
        self.assertTrue(a3["data"]["normalized_newline"])

        # append creates a missing file (and parent directories) when needed
        fresh = self.p("sub", "new-log.txt")
        a4 = assert_uniform(self, self.tb.execute("append_text", {"path": fresh, "text": "第一行"}))
        self.assertTrue(a4["ok"] and a4["verified"], a4)
        self.assertTrue(a4["data"]["created"])
        self.assertEqual(Path(fresh).read_text(encoding="utf-8"), "第一行\n")

        # empty append is a harmless no-op on an existing file
        before = Path(target).read_text(encoding="utf-8")
        a5 = assert_uniform(self, self.tb.execute("append_text", {"path": target, "text": ""}))
        self.assertTrue(a5["ok"], a5)
        self.assertEqual(Path(target).read_text(encoding="utf-8"), before)

        # missing text / non-string text are rejected
        for bad in ({"path": target}, {"path": target, "text": 5}, {"path": target, "text": "x" * (T.MAX_SANDBOX_TEXT_CHARS + 1)}):
            rr = assert_uniform(self, self.tb.execute("append_text", bad))
            self.assertFalse(rr["ok"])

    # -- rename --------------------------------------------------------------

    def test_rename_file_preserves_content(self):
        src = self.p("old.txt")
        dst = self.p("archive", "2026", "renamed.txt")
        content = "保留内容\nline2\n"
        self.assertTrue(self.tb.execute("write_text", {"path": src, "text": content})["ok"])
        r = assert_uniform(self, self.tb.execute("rename_path", {"src": src, "dst": dst}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertTrue(r["data"]["verified_content"])
        self.assertTrue(r["data"]["src_removed"])
        self.assertTrue(r["data"]["dst_exists"])
        self.assertFalse(r["data"]["is_dir"])
        self.assertFalse(Path(src).exists())
        self.assertTrue(Path(dst).is_file())
        self.assertEqual(Path(dst).read_text(encoding="utf-8"), content)
        self.assertEqual(r["data"]["src"], os.path.normpath(src))
        self.assertEqual(r["data"]["dst"], os.path.normpath(dst))

    def test_rename_directory_preserves_tree(self):
        folder = self.sandbox / "old_dir"
        (folder / "nested").mkdir(parents=True)
        (folder / "a.txt").write_text("alpha", encoding="utf-8")
        (folder / "nested" / "b.txt").write_text("beta", encoding="utf-8")
        new_folder = self.sandbox / "new_dir"
        r = assert_uniform(self, self.tb.execute("rename_path", {"src": str(folder), "dst": str(new_folder)}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertTrue(r["data"]["is_dir"])
        self.assertTrue(r["data"]["verified_content"])
        self.assertFalse(folder.exists())
        self.assertEqual((new_folder / "a.txt").read_text(encoding="utf-8"), "alpha")
        self.assertEqual((new_folder / "nested" / "b.txt").read_text(encoding="utf-8"), "beta")

    def test_rename_errors(self):
        src = self.p("src.txt")
        self.assertTrue(self.tb.execute("write_text", {"path": src, "text": "keep me"})["ok"])
        # missing source
        r = assert_uniform(self, self.tb.execute("rename_path", {"src": self.p("missing.txt"), "dst": self.p("x.txt")}))
        self.assertFalse(r["ok"])
        self.assertIn("不存在", r["error"])
        # existing destination: refused, neither side modified
        dst = self.p("dst.txt")
        self.assertTrue(self.tb.execute("write_text", {"path": dst, "text": "do not overwrite"})["ok"])
        r2 = assert_uniform(self, self.tb.execute("rename_path", {"src": src, "dst": dst}))
        self.assertFalse(r2["ok"])
        self.assertIn("已存在", r2["error"])
        self.assertEqual(Path(src).read_text(encoding="utf-8"), "keep me")
        self.assertEqual(Path(dst).read_text(encoding="utf-8"), "do not overwrite")
        # same src/dst
        r3 = assert_uniform(self, self.tb.execute("rename_path", {"src": src, "dst": src}))
        self.assertFalse(r3["ok"])
        # missing args
        for bad in ({}, {"src": src}, {"dst": dst}):
            rr = assert_uniform(self, self.tb.execute("rename_path", bad))
            self.assertFalse(rr["ok"])

    # -- soft delete ---------------------------------------------------------

    def test_delete_soft_moves_to_trash(self):
        target = self.p("temp.txt")
        content = "临时文件，可删除。\n第二行\n"
        self.assertTrue(self.tb.execute("write_text", {"path": target, "text": content})["ok"])
        r = assert_uniform(self, self.tb.execute("delete_path", {"path": target}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertTrue(r["data"]["deleted"])
        self.assertTrue(r["data"]["verified_content"])
        self.assertEqual(r["data"]["path"], os.path.normpath(target))
        trash_path = Path(r["data"]["trash_path"])
        trash_dir = self.sandbox / ".trash"
        self.assertEqual(trash_path.parent.resolve(), trash_dir.resolve())
        self.assertRegex(trash_path.name, r"^temp\.txt\.\d{8}-\d{6}(-\d+)?$")
        self.assertFalse(Path(target).exists())
        self.assertTrue(trash_path.is_file())
        self.assertEqual(trash_path.read_text(encoding="utf-8"), content)

        # deleting a missing path fails cleanly
        missing = assert_uniform(self, self.tb.execute("delete_path", {"path": target}))
        self.assertFalse(missing["ok"])
        self.assertIn("不存在", missing["error"])
        self.assertFalse(missing["data"].get("deleted"))

        # same filename deleted again gets a distinct trash entry; old backup survives
        self.assertTrue(self.tb.execute("write_text", {"path": target, "text": "second life"})["ok"])
        r2 = assert_uniform(self, self.tb.execute("delete_path", {"path": target}))
        self.assertTrue(r2["ok"], r2)
        trash2 = Path(r2["data"]["trash_path"])
        self.assertNotEqual(trash_path, trash2)
        self.assertTrue(trash_path.is_file())
        self.assertEqual(trash2.read_text(encoding="utf-8"), "second life")
        self.assertEqual(trash_path.read_text(encoding="utf-8"), content)

        # the .trash directory itself cannot be deleted
        rdir = assert_uniform(self, self.tb.execute("delete_path", {"path": str(trash_dir)}))
        self.assertFalse(rdir["ok"])
        self.assertTrue(trash_dir.is_dir())

    def test_delete_directory_soft(self):
        folder = self.sandbox / "olddir"
        folder.mkdir()
        (folder / "a.txt").write_text("alpha", encoding="utf-8")
        r = assert_uniform(self, self.tb.execute("delete_path", {"path": str(folder)}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertTrue(r["data"]["is_dir"])
        self.assertFalse(folder.exists())
        trash_path = Path(r["data"]["trash_path"])
        self.assertTrue(trash_path.is_dir())
        self.assertEqual((trash_path / "a.txt").read_text(encoding="utf-8"), "alpha")

    # -- sandbox confinement ------------------------------------------------

    def test_outside_and_traversal_rejected(self):
        secret = self.outside / "secret.txt"
        sandbox_file = self.p("keep.txt")
        self.assertTrue(self.tb.execute("write_text", {"path": sandbox_file, "text": "safe"})["ok"])
        outside_new = self.outside / "evil.txt"
        attempts = [
            ("read_text", {"path": str(secret)}),
            ("read_text", {"path": os.path.join(sandbox_file, "..", "..", "outside", "secret.txt")}),
            ("write_text", {"path": str(outside_new), "text": "evil"}),
            ("write_text", {"path": str(secret), "text": "hacked", "overwrite": True}),
            ("write_text", {"path": self.p("..", "outside", "evil2.txt"), "text": "evil"}),
            ("write_text", {"path": str(self.sandbox / "sub" / ".." / "inside.txt"), "text": "x"}),
            ("write_text", {"path": str(self.base / "sandbox 沙盒_evil" / "x.txt"), "text": "x"}),
            ("write_text", {"path": "relative.txt", "text": "x"}),
            ("write_text", {"path": str(self.sandbox), "text": "x", "overwrite": True}),
            ("append_text", {"path": str(secret), "text": "x"}),
            ("append_text", {"path": str(outside_new), "text": "x"}),
            ("append_text", {"path": "relative.txt", "text": "x"}),
            ("rename_path", {"src": sandbox_file, "dst": str(self.outside / "moved.txt")}),
            ("rename_path", {"src": str(secret), "dst": self.p("stolen.txt")}),
            ("rename_path", {"src": sandbox_file, "dst": self.p("..", "outside", "moved2.txt")}),
            ("rename_path", {"src": "relative.txt", "dst": self.p("rel.txt")}),
            ("delete_path", {"path": str(secret)}),
            ("delete_path", {"path": str(self.outside)}),
            ("delete_path", {"path": self.p("..", "outside", "secret.txt")}),
            ("delete_path", {"path": str(self.sandbox)}),
            ("delete_path", {"path": "relative.txt"}),
            ("read_text", {"path": str(self.sandbox)}),
            ("read_text", {"path": "relative.txt"}),
        ]
        for tool, args in attempts:
            with self.subTest(tool=tool, args=str(args)[:110]):
                r = assert_uniform(self, self.tb.execute(tool, args))
                self.assertFalse(r["ok"], f"{tool} {args} must be rejected")
                self.assertFalse(r["verified"])
                self.assertTrue(r["error"])
        self.assertEqual(secret.read_text(encoding="utf-8"), "TOP SECRET")
        self.assertFalse(outside_new.exists())
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["secret.txt"])
        self.assertEqual(Path(sandbox_file).read_text(encoding="utf-8"), "safe")
        self.assertFalse((self.sandbox / "inside.txt").exists())
        self.assertFalse((self.sandbox / "stolen.txt").exists())
        self.assertFalse((self.sandbox / "moved.txt").exists())
        self.assertFalse((self.sandbox / ".trash").exists())

        # existing list_files is intentionally NOT sandboxed: it can still read any directory
        lf = assert_uniform(self, self.tb.execute("list_files", {"path": str(self.outside)}))
        self.assertTrue(lf["ok"] and lf["verified"], lf)
        self.assertEqual(lf["data"]["files"], ["secret.txt"])

    def test_symlink_escape_rejected(self):
        link_dir = self.sandbox / "linkdir"
        link_file = self.sandbox / "linkfile.txt"
        try:
            os.symlink(str(self.outside), str(link_dir), target_is_directory=True)
            os.symlink(str(self.outside / "secret.txt"), str(link_file))
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlink creation not permitted here: {exc}")
        outside_new = self.outside / "evil_via_link.txt"
        # a regular in-sandbox file used as rename source
        keep = assert_uniform(self, self.tb.execute("write_text", {"path": self.p("keep.txt"), "text": "ok"}))
        self.assertTrue(keep["ok"], keep)
        attempts = [
            ("read_text", {"path": str(link_dir / "secret.txt")}),
            ("read_text", {"path": str(link_file)}),
            ("write_text", {"path": str(link_dir / "evil_via_link.txt"), "text": "evil"}),
            ("write_text", {"path": str(link_file), "text": "hacked", "overwrite": True}),
            ("append_text", {"path": str(link_file), "text": "x"}),
            ("append_text", {"path": str(link_dir / "evil_via_link.txt"), "text": "x"}),
            ("delete_path", {"path": str(link_dir / "secret.txt")}),
            ("delete_path", {"path": str(link_file)}),
            ("rename_path", {"src": str(link_dir / "secret.txt"), "dst": self.p("stolen.txt")}),
            ("rename_path", {"src": self.p("keep.txt"), "dst": str(link_dir / "moved.txt")}),
        ]
        for tool, args in attempts:
            with self.subTest(tool=tool, args=str(args)[:110]):
                r = assert_uniform(self, self.tb.execute(tool, args))
                self.assertFalse(r["ok"], f"{tool} via symlink must be rejected")
        self.assertEqual((self.outside / "secret.txt").read_text(encoding="utf-8"), "TOP SECRET")
        self.assertFalse(outside_new.exists())
        self.assertTrue((self.sandbox / "keep.txt").is_file())
        self.assertFalse((self.sandbox / "stolen.txt").exists())
        self.assertFalse((self.outside / "moved.txt").exists())

    # -- trace sanitising ----------------------------------------------------

    def test_trace_logs_sandbox_ops_without_leaking_secret_values(self):
        trace_dir = self.base / "traces"
        tb = ToolBox(sandbox_root=str(self.sandbox), trace_dir=str(trace_dir))
        secret = "sk-abcdefghijklmnop123456"
        target = self.p("traced.txt")
        r = tb.execute("write_text", {"path": target, "text": "key=" + secret})
        self.assertTrue(r["ok"], r)
        tb.execute("read_text", {"path": target})
        trace_file = trace_dir / "tools_trace.jsonl"
        self.assertTrue(trace_file.is_file())
        raw = trace_file.read_text(encoding="utf-8")
        self.assertNotIn(secret, raw)
        lines = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual([line["tool"] for line in lines], ["write_text", "read_text"])
        self.assertTrue(all(line["ok"] and line["verified"] for line in lines))
        self.assertTrue(all(isinstance(line["elapsed_ms"], int) for line in lines))
        # the sandbox file itself of course still holds the literal text
        self.assertIn(secret, Path(target).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# offline browser helper / contract tests (no Edge launched)
# ---------------------------------------------------------------------------


class BrowserOfflineTests(unittest.TestCase):
    def test_tool_names_registered(self):
        self.assertEqual(set(T.TOOL_NAMES), EXPECTED_TOOLS)
        self.assertEqual(len(T.TOOL_NAMES), 31)
        self.assertEqual(set(T._TOOL_HANDLERS), set(T.TOOL_NAMES))
        for name in BT.TOOL_NAMES:
            self.assertIn(name, T.TOOL_NAMES)
            self.assertIn(name, T._TOOL_HANDLERS)
        self.assertEqual(
            set(BT.TOOL_NAMES),
            {
                "browser_open",
                "browser_read",
                "browser_fill",
                "browser_select",
                "browser_click",
                "browser_close",
                "browser_new_window",
                "browser_maximize",
                "browser_pages",
            },
        )

    def test_browser_defaults(self):
        bt = BrowserTools()
        self.assertEqual(bt.fixtures_root, FIXTURE_DIR)
        self.assertEqual(bt.profile_dir, (ROOT / "_work" / "browser_profile").resolve())
        self.assertEqual(bt.edge_path, BT.DEFAULT_EDGE_PATH)
        self.assertTrue(Path(bt.edge_path).is_file(), "Microsoft Edge should be installed at the expected path")
        self.assertFalse(bt.is_live())
        self.assertIsNone(bt.observe())
        self.assertFalse(bt.has_activity())

    def test_headless_env_flag(self):
        old = os.environ.get("LUOZI_V2_BROWSER_HEADLESS")
        try:
            os.environ.pop("LUOZI_V2_BROWSER_HEADLESS", None)
            self.assertFalse(BrowserTools().headless)
            for token, expected in (("1", True), ("true", True), ("0", False), ("", False)):
                os.environ["LUOZI_V2_BROWSER_HEADLESS"] = token
                self.assertEqual(BrowserTools().headless, expected, token)
        finally:
            if old is None:
                os.environ.pop("LUOZI_V2_BROWSER_HEADLESS", None)
            else:
                os.environ["LUOZI_V2_BROWSER_HEADLESS"] = old

    def test_selector_helpers(self):
        self.assertEqual(selector_candidates("name"), ["#name", "name"])
        self.assertEqual(selector_candidates("city"), ["#city", "city"])
        self.assertEqual(selector_candidates("#name"), ["#name"])
        self.assertEqual(selector_candidates("input[name='x']"), ["input[name='x']"])
        self.assertEqual(selector_candidates("#a > button"), ["#a > button"])
        with self.assertRaises(BrowserArgError):
            selector_candidates("")
        with self.assertRaises(BrowserArgError):
            selector_candidates("   ")

        self.assertEqual(selector_from_args({"selector": "#name"}), "#name")
        self.assertEqual(selector_from_args({"id": "email"}), "email")
        self.assertEqual(selector_from_args({"selector": " #search ", "id": "ignored"}), "#search")
        for bad in ({}, {"selector": ""}, {"selector": "   "}, {"selector": 5}, {"id": 5}, {"selector": "a\nb"}):
            with self.subTest(bad=bad):
                with self.assertRaises(BrowserArgError):
                    selector_from_args(bad)

    def test_resolve_fixture(self):
        for name in ("index", "profile", "modal", "notice", "product"):
            with self.subTest(name=name):
                path = resolve_fixture(name)
                self.assertTrue(path.is_file())
                self.assertEqual(path.parent, FIXTURE_DIR)
                self.assertEqual(path.name, name + ".html")
                self.assertEqual(resolve_fixture(name + ".html"), path)
        for bad in ("nope", "../index", "index/../../index", "index\\..\\x", "", "   ", 5, None, "index.html.bak"):
            with self.subTest(bad=bad):
                with self.assertRaises(BrowserArgError):
                    resolve_fixture(bad)  # type: ignore[arg-type]

    def test_validate_url(self):
        self.assertEqual(validate_url("https://example.com/"), "https://example.com/")
        self.assertEqual(validate_url(" http://example.com/a?b=1 "), "http://example.com/a?b=1")
        for bad in ("javascript:alert(1)", "file:///C:/Windows/win.ini", "ftp://example.com", "example.com", "https://", "", 5, None, "https://a\nb"):
            with self.subTest(bad=bad):
                with self.assertRaises(BrowserArgError):
                    validate_url(bad)  # type: ignore[arg-type]

    def test_browser_tools_without_session(self):
        before = _msedge_pids()
        bt = BrowserTools()
        self.assertIsNone(bt.observe())
        closed = assert_uniform(self, bt.close())
        self.assertTrue(closed["ok"] and closed["verified"])
        self.assertFalse(closed["data"]["closed"])
        for tool, args in (
            ("browser_read", {}),
            ("browser_fill", {"selector": "#name", "value": "张三"}),
            ("browser_select", {"selector": "#city", "value": "上海"}),
            ("browser_click", {"selector": "#save"}),
            ("browser_new_window", {}),
            ("browser_new_window", {"fixture": "index"}),
            ("browser_maximize", {}),
            ("browser_pages", {}),
        ):
            with self.subTest(tool=tool):
                r = assert_uniform(self, bt.execute(tool, args))
                self.assertFalse(r["ok"])
                self.assertFalse(r["verified"])
                self.assertIn("browser_open", r["error"])
        # argument validation happens before launching Edge
        for tool, args in (
            ("browser_open", {}),
            ("browser_open", {"fixture": "index", "url": "https://example.com"}),
            ("browser_open", {"fixture": "nope"}),
            ("browser_open", {"fixture": "../index"}),
            ("browser_open", {"url": "javascript:alert(1)"}),
            ("browser_open", {"url": "file:///C:/Windows/win.ini"}),
            ("browser_fill", {"selector": "#name"}),
            ("browser_fill", {"selector": "#name", "value": 5}),
            ("browser_select", {"selector": "#city"}),
            ("browser_select", {"selector": "#city", "value": 5}),
            ("browser_click", {}),
            ("browser_click", {"selector": ""}),
            ("browser_new_window", {"fixture": "index", "url": "https://example.com"}),
            ("browser_new_window", {"fixture": "nope"}),
            ("browser_new_window", {"fixture": "../index"}),
            ("browser_new_window", {"url": "javascript:alert(1)"}),
            ("browser_new_window", {"url": "file:///C:/Windows/win.ini"}),
            ("browser_nope", {}),
        ):
            with self.subTest(tool=tool, args=args):
                r = assert_uniform(self, bt.execute(tool, args))
                self.assertFalse(r["ok"])
                self.assertFalse(r["verified"])
        r = assert_uniform(self, bt.execute("browser_read", "not a dict"))  # type: ignore[arg-type]
        self.assertFalse(r["ok"])
        self.assertFalse(bt.is_live())
        self.assertEqual(_msedge_pids(), before, "offline browser argument errors must not launch Edge")

    def test_toolbox_browser_offline_contract(self):
        before = _msedge_pids()
        with tempfile.TemporaryDirectory(prefix="luozi_v2_br_") as tmp:
            tb = ToolBox(sandbox_root=tmp)
            for tool, args in (
                ("browser_read", {}),
                ("browser_fill", {"selector": "#name", "value": "x"}),
                ("browser_select", {"selector": "#city", "value": "上海"}),
                ("browser_click", {"selector": "#save"}),
                ("browser_new_window", {}),
                ("browser_maximize", {}),
                ("browser_pages", {}),
            ):
                with self.subTest(tool=tool):
                    r = assert_uniform(self, tb.execute(tool, args))
                    self.assertFalse(r["ok"])
                    self.assertFalse(r["verified"])
                    self.assertIn("browser_open", r["error"])
            c = assert_uniform(self, tb.execute("browser_close", {}))
            self.assertTrue(c["ok"] and c["verified"], c)
            self.assertFalse(c["data"]["closed"])
            for tool, args in (
                ("browser_open", {}),
                ("browser_open", {"fixture": "index", "url": "https://example.com"}),
                ("browser_open", {"fixture": "nope"}),
                ("browser_open", {"url": "javascript:alert(1)"}),
                ("browser_fill", {"selector": "#name"}),
                ("browser_new_window", {"fixture": "index", "url": "https://example.com"}),
                ("browser_new_window", {"url": "javascript:alert(1)"}),
                ("browser_new_window", {"fixture": "../index"}),
            ):
                with self.subTest(tool=tool, args=args):
                    r = assert_uniform(self, tb.execute(tool, args))
                    self.assertFalse(r["ok"])
            # observe() must not contain a browser field while no browser is active
            obs = tb.observe(max_chars=500)
            self.assertNotIn("browser", obs)
            gs = assert_uniform(self, tb.execute("get_state"))
            self.assertTrue(gs["ok"], gs)
            self.assertNotIn("browser", gs["data"])
            # cleanup without any browser/owned windows stays an ok no-op
            cl = assert_uniform(self, tb.cleanup())
            self.assertTrue(cl["ok"] and cl["verified"], cl)
            self.assertEqual(cl["data"]["closed"], [])
            self.assertEqual(cl["data"]["remaining"], [])
            self.assertNotIn("browser", cl["data"])
        self.assertEqual(_msedge_pids(), before, "offline ToolBox browser errors must not launch Edge")


# ---------------------------------------------------------------------------
# real Edge browser tests (opt-in; open a real Edge window and close it)
# ---------------------------------------------------------------------------


@unittest.skipUnless(REAL_UI, "real browser test: set LUOZI_V2_REAL_UI=1 to run with real Edge")
class BrowserRealTests(unittest.TestCase):
    """Real Microsoft Edge + Playwright DOM flows against eval/web fixtures."""

    def setUp(self):
        self._baseline_edge = _msedge_pids()
        self.tb = ToolBox()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        tb = getattr(self, "tb", None)
        if tb is None:
            return
        try:
            browser = tb._browser
            if browser.has_activity():
                tb.cleanup()
            # Last-resort: only terminate Edge PIDs recorded as spawned by this session.
            for pid in browser.active_edge_pids():
                W.terminate_process(pid)
            time.sleep(0.15)
        except Exception:
            pass

    def _call(self, name: str, args: dict | None = None) -> tuple[dict, float]:
        started = time.perf_counter()
        result = self.tb.execute(name, args if args is not None else {})
        return result, time.perf_counter() - started

    def _assert_no_new_edge(self, context: str = ""):
        deadline = time.monotonic() + 2.0
        remaining = _msedge_pids() - self._baseline_edge
        while remaining and time.monotonic() < deadline:
            time.sleep(0.1)
            remaining = _msedge_pids() - self._baseline_edge
        self.assertEqual(remaining, set(), f"Edge process(es) left behind {context}: {remaining}")

    def test_01_index_search_flow(self):
        started = time.perf_counter()
        r = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "index"}))
        self.assertLess(time.perf_counter() - started, 10.0, "browser_open should be <10s")
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["verified"], r)
        self.assertEqual(r["data"]["title"], "Luozi v2 评测商城")
        self.assertEqual(r["data"]["fixture"], "index.html")
        self.assertTrue(r["data"]["url"].startswith("file:///"), r["data"]["url"])
        self.assertTrue(r["data"]["url"].endswith("index.html"), r["data"]["url"])
        self.assertIn("Luozi v2 评测商城", r["data"]["text"])
        self.assertNotIn("function doSearch", r["data"]["text"])  # script text not included
        self.assertLessEqual(len(r["data"]["text"]), 1800)
        inputs = {item["id"]: item for item in r["data"]["inputs"]}
        self.assertIn("search", inputs)
        self.assertEqual(inputs["search"]["selector"], "#search")
        self.assertEqual(inputs["search"]["placeholder"], "搜索商品")
        self.assertEqual(inputs["search"]["value"], "")
        buttons = {item["id"]: item for item in r["data"]["buttons"]}
        self.assertIn("searchBtn", buttons)
        self.assertEqual(buttons["searchBtn"]["text"], "搜索")
        self.assertEqual(buttons["searchBtn"]["selector"], "#searchBtn")
        links = {item["id"]: item for item in r["data"]["links"]}
        for link_id in ("profileLink", "modalLink", "noticeLink"):
            self.assertIn(link_id, links)
            self.assertEqual(links[link_id]["selector"], "#" + link_id)
            self.assertTrue(links[link_id]["href"])
        self.assertTrue(_msedge_pids() - self._baseline_edge, "Edge processes should be running after browser_open")

        # observe() and get_state include the active browser page (compact text)
        obs = self.tb.observe(max_chars=800)
        self.assertIn("browser", obs)
        self.assertEqual(obs["browser"]["title"], "Luozi v2 评测商城")
        self.assertIn("Luozi v2 评测商城", obs["browser"]["text"])
        self.assertLessEqual(len(obs["browser"]["text"]), 1200)
        self.assertIn("search", {i["id"] for i in obs["browser"]["inputs"]})
        gs = assert_uniform(self, self.tb.execute("get_state"))
        self.assertTrue(gs["ok"], gs)
        self.assertIn("browser", gs["data"])
        self.assertEqual(gs["data"]["browser"]["title"], "Luozi v2 评测商城")

        # browser_read returns the full structured page info (text ~1800 max)
        rd = assert_uniform(self, self.tb.execute("browser_read", {}))
        self.assertTrue(rd["ok"] and rd["verified"], rd)
        self.assertEqual(rd["data"]["title"], "Luozi v2 评测商城")
        self.assertLessEqual(len(rd["data"]["text"]), 1800)
        self.assertIn("searchBtn", {b["id"] for b in rd["data"]["buttons"]})

        # fill via "#search" (and the bare id shorthand) then click search
        started = time.perf_counter()
        f = assert_uniform(self, self.tb.execute("browser_fill", {"selector": "#search", "value": "Luozi"}))
        self.assertLess(time.perf_counter() - started, 10.0, "browser_fill should be <10s")
        self.assertTrue(f["ok"] and f["verified"], f)
        self.assertEqual(f["data"]["selector"], "#search")
        self.assertEqual(f["data"]["readback"], "Luozi")
        search_after = {i["id"]: i for i in f["data"]["inputs"]}["search"]
        self.assertEqual(search_after["value"], "Luozi")

        f2 = assert_uniform(self, self.tb.execute("browser_fill", {"id": "search", "value": "Luozi"}))
        self.assertTrue(f2["ok"] and f2["verified"], f2)
        self.assertEqual(f2["data"]["readback"], "Luozi")

        started = time.perf_counter()
        c = assert_uniform(self, self.tb.execute("browser_click", {"selector": "#searchBtn"}))
        self.assertLess(time.perf_counter() - started, 10.0, "browser_click should be <10s")
        self.assertTrue(c["ok"] and c["verified"], c)
        self.assertTrue(c["data"]["dispatched"])
        self.assertEqual(c["data"]["clicked"]["selector"], "#searchBtn")
        self.assertIn("Luozi v2 工具优先架构", c["data"]["text"])
        self.assertNotIn("未找到相关商品", c["data"]["text"])

        # observe reflects the DOM update; no extra tool call needed
        obs2 = self.tb.observe(max_chars=600)
        self.assertIn("Luozi v2 工具优先架构", obs2["browser"]["text"])
        rd2 = assert_uniform(self, self.tb.execute("browser_read", {}))
        self.assertIn("Luozi v2 工具优先架构", rd2["data"]["text"])

    def test_02_index_keyboard_search_and_link_navigation(self):
        r = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "index"}))
        self.assertTrue(r["ok"] and r["verified"], r)
        f = assert_uniform(self, self.tb.execute("browser_fill", {"selector": "#search", "value": "键盘"}))
        self.assertTrue(f["ok"] and f["verified"], f)
        c = assert_uniform(self, self.tb.execute("browser_click", {"selector": "#searchBtn"}))
        self.assertTrue(c["ok"] and c["verified"], c)
        self.assertIn("机械键盘", c["data"]["text"])
        links = {item["id"]: item for item in c["data"]["links"]}
        self.assertIn("keyboardLink", links)
        self.assertEqual(links["keyboardLink"]["text"], "机械键盘")
        self.assertEqual(links["keyboardLink"]["href"], "product.html")
        self.assertEqual(links["keyboardLink"]["selector"], "#keyboardLink")

        started = time.perf_counter()
        nav = assert_uniform(self, self.tb.execute("browser_click", {"selector": "#keyboardLink"}))
        self.assertLess(time.perf_counter() - started, 10.0, "link navigation click should be <10s")
        self.assertTrue(nav["ok"] and nav["verified"], nav)
        self.assertEqual(nav["data"]["title"], "机械键盘 - 评测商城")
        self.assertTrue(nav["data"]["url"].endswith("product.html"), nav["data"]["url"])
        self.assertIn("¥199", nav["data"]["text"])
        self.assertIn("现货", nav["data"]["text"])
        self.assertIn("87 键机械键盘", nav["data"]["text"])
        self.assertEqual(nav["data"]["inputs"], [])
        obs = self.tb.observe(max_chars=500)
        self.assertEqual(obs["browser"]["title"], "机械键盘 - 评测商城")

    def test_03_profile_form_flow(self):
        r = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "profile"}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertEqual(r["data"]["title"], "个人资料 - 评测商城")
        self.assertEqual({i["id"] for i in r["data"]["inputs"]}, {"name", "email"})
        selects = {s["id"]: s for s in r["data"]["selects"]}
        self.assertIn("city", selects)
        self.assertIn("上海", selects["city"]["options"])
        self.assertIn("北京", selects["city"]["options"])
        checkboxes = {c["id"]: c for c in r["data"]["checkboxes"]}
        self.assertIn("agree", checkboxes)
        self.assertFalse(checkboxes["agree"]["checked"])
        self.assertIn("同意接收评测通知", checkboxes["agree"]["text"])
        self.assertIn("save", {b["id"] for b in r["data"]["buttons"]})

        step = time.perf_counter()
        f1 = assert_uniform(self, self.tb.execute("browser_fill", {"selector": "#name", "value": "张三"}))
        self.assertLess(time.perf_counter() - step, 10.0)
        self.assertTrue(f1["ok"] and f1["verified"], f1)
        self.assertEqual(f1["data"]["readback"], "张三")

        f2 = assert_uniform(self, self.tb.execute("browser_fill", {"selector": "#email", "value": "zhang@example.com"}))
        self.assertTrue(f2["ok"] and f2["verified"], f2)
        self.assertEqual(f2["data"]["readback"], "zhang@example.com")

        s = assert_uniform(self, self.tb.execute("browser_select", {"selector": "#city", "value": "上海"}))
        self.assertTrue(s["ok"] and s["verified"], s)
        self.assertEqual(s["data"]["readback"], "上海")
        self.assertEqual(s["data"]["selected_label"], "上海")
        city_after = {x["id"]: x for x in s["data"]["selects"]}["city"]
        self.assertEqual(city_after["value"], "上海")

        # checkbox: browser_click toggles it; planner confirms via page_info.checkboxes
        a = assert_uniform(self, self.tb.execute("browser_click", {"selector": "#agree"}))
        self.assertTrue(a["ok"] and a["verified"], a)
        agree_after = {x["id"]: x for x in a["data"]["checkboxes"]}["agree"]
        self.assertTrue(agree_after["checked"], agree_after)

        started = time.perf_counter()
        sv = assert_uniform(self, self.tb.execute("browser_click", {"selector": "#save"}))
        self.assertLess(time.perf_counter() - started, 10.0, "browser_click #save should be <10s")
        self.assertTrue(sv["ok"] and sv["verified"], sv)
        text = sv["data"]["text"]
        self.assertIn("保存成功：张三 / zhang@example.com / 上海；同意通知：是", text)
        self.assertNotIn("请填写姓名", text)
        values = {i["id"]: i["value"] for i in sv["data"]["inputs"]}
        self.assertEqual(values.get("name"), "张三")
        self.assertEqual(values.get("email"), "zhang@example.com")
        # browser_read reflects the same saved state
        rd = assert_uniform(self, self.tb.execute("browser_read", {}))
        self.assertIn("保存成功：张三 / zhang@example.com / 上海；同意通知：是", rd["data"]["text"])
        self.assertTrue({c["id"]: c for c in rd["data"]["checkboxes"]}["agree"]["checked"])

    def test_04_modal_cookie_accept_flow(self):
        r = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "modal"}))
        self.assertTrue(r["ok"] and r["verified"], r)
        self.assertEqual(r["data"]["title"], "公告 - 评测商城")
        self.assertIn("Cookie 提示", r["data"]["text"])
        self.assertIn("请先接受 Cookie", r["data"]["text"])
        self.assertNotIn("本周维护时间", r["data"]["text"], "hidden notice must not be visible before accepting")
        self.assertIn("accept", {b["id"] for b in r["data"]["buttons"]})

        a = assert_uniform(self, self.tb.execute("browser_click", {"selector": "#accept"}))
        self.assertTrue(a["ok"] and a["verified"], a)
        self.assertIn("本周维护时间", a["data"]["text"])
        self.assertIn("周六 02:00-04:00", a["data"]["text"])
        self.assertNotIn("请先接受 Cookie", a["data"]["text"])
        obs = self.tb.observe(max_chars=800)
        self.assertIn("本周维护时间", obs["browser"]["text"])

    def test_05_notice_product_close_reopen_cleanup(self):
        n = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "notice.html"}))
        self.assertTrue(n["ok"] and n["verified"], n)
        self.assertEqual(n["data"]["title"], "维护通知 - 评测商城")
        self.assertIn("系统将于本周六凌晨 2 点进行例行维护", n["data"]["text"])
        self.assertIn("预计 30 分钟", n["data"]["text"])

        p = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "product"}))
        self.assertTrue(p["ok"] and p["verified"], p)
        self.assertEqual(p["data"]["title"], "机械键盘 - 评测商城")
        self.assertTrue(p["data"]["url"].endswith("product.html"))
        self.assertIn("¥199", p["data"]["text"])
        self.assertIn("87 键机械键盘", p["data"]["text"])

        owned_pids = set(self.tb._browser.active_edge_pids())
        self.assertTrue(owned_pids)
        started = time.perf_counter()
        c = assert_uniform(self, self.tb.execute("browser_close", {}))
        self.assertLess(time.perf_counter() - started, 10.0, "browser_close should be <10s")
        self.assertTrue(c["ok"] and c["verified"], c)
        self.assertTrue(c["data"]["closed"])
        self.assertFalse(c["data"]["active"])
        self.assertEqual(c["data"]["remaining_edge_pids"], [])
        self._assert_no_new_edge("after browser_close")
        for window in W.list_windows():
            if window.get("pid") in owned_pids:
                self.fail(f"Edge window still listed after browser_close: {window}")
        self.assertNotIn("browser", self.tb.observe(max_chars=500))
        gs = assert_uniform(self, self.tb.execute("get_state"))
        self.assertNotIn("browser", gs["data"])
        # closing again is an idempotent success
        c2 = assert_uniform(self, self.tb.execute("browser_close", {}))
        self.assertTrue(c2["ok"] and c2["verified"], c2)
        self.assertFalse(c2["data"]["closed"])

        # reopen after close (fresh session) and let cleanup() close it
        again = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "index"}))
        self.assertTrue(again["ok"] and again["verified"], again)
        self.assertIn("browser", self.tb.observe(max_chars=500))
        cleaned = assert_uniform(self, self.tb.cleanup())
        self.assertTrue(cleaned["ok"], cleaned)
        self.assertTrue(cleaned["verified"], cleaned)
        self.assertTrue(cleaned["data"]["browser"]["ok"], cleaned)
        self.assertEqual(cleaned["data"]["browser"]["remaining_edge_pids"], [])
        self._assert_no_new_edge("after cleanup")
        self.assertNotIn("browser", self.tb.observe(max_chars=500))

    def test_06_cleanup_closes_browser_started_by_toolbox(self):
        r = assert_uniform(self, self.tb.execute("browser_open", {"fixture": "index"}))
        self.assertTrue(r["ok"] and r["verified"], r)
        f = assert_uniform(self, self.tb.execute("browser_fill", {"selector": "#search", "value": "鼠标"}))
        self.assertTrue(f["ok"] and f["verified"], f)
        c = assert_uniform(self, self.tb.execute("browser_click", {"selector": "#searchBtn"}))
        self.assertTrue(c["ok"] and c["verified"], c)
        self.assertIn("无线鼠标", c["data"]["text"])
        self.assertTrue(_msedge_pids() - self._baseline_edge)
        cleaned = assert_uniform(self, self.tb.cleanup())
        self.assertTrue(cleaned["ok"] and cleaned["verified"], cleaned)
        self.assertIn("browser", cleaned["data"])
        self.assertTrue(cleaned["data"]["browser"]["closed"])
        self.assertEqual(cleaned["data"]["browser"]["remaining_edge_pids"], [])
        self._assert_no_new_edge("after cleanup")
        self.assertNotIn("browser", self.tb.observe(max_chars=500))

    def test_07_headless_env_real(self):
        old = os.environ.get("LUOZI_V2_BROWSER_HEADLESS")
        os.environ["LUOZI_V2_BROWSER_HEADLESS"] = "1"
        tb = None
        try:
            tb = ToolBox()
            self.assertTrue(tb._browser.headless)
            r = assert_uniform(self, tb.execute("browser_open", {"fixture": "index"}))
            self.assertTrue(r["ok"] and r["verified"], r)
            self.assertEqual(r["data"]["title"], "Luozi v2 评测商城")
            f = assert_uniform(self, tb.execute("browser_fill", {"selector": "#search", "value": "Luozi"}))
            self.assertTrue(f["ok"] and f["verified"], f)
            c = assert_uniform(self, tb.execute("browser_click", {"selector": "#searchBtn"}))
            self.assertTrue(c["ok"] and c["verified"], c)
            self.assertIn("Luozi v2 工具优先架构", c["data"]["text"])
            cl = assert_uniform(self, tb.execute("browser_close", {}))
            self.assertTrue(cl["ok"] and cl["verified"], cl)
            self._assert_no_new_edge("after headless browser_close")
        finally:
            if tb is not None:
                try:
                    if tb._browser.has_activity():
                        tb.cleanup()
                    for pid in tb._browser.active_edge_pids():
                        W.terminate_process(pid)
                except Exception:
                    pass
            if old is None:
                os.environ.pop("LUOZI_V2_BROWSER_HEADLESS", None)
            else:
                os.environ["LUOZI_V2_BROWSER_HEADLESS"] = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
