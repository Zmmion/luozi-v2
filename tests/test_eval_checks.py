# -*- coding: utf-8 -*-
"""Offline unit tests for the Luozi v2 evaluation harness.

These tests NEVER touch the real desktop, filesystem under _work, or an LLM.
They feed fake answers / fake window lists / fake snapshots into the pure
validator and report builders.  Run from ``luozi-v2``::

    .\\..\\luozi\\.venv\\Scripts\\python.exe -m unittest discover -s tests -p "test_eval_checks.py" -v

or simply::

    ..\\luozi\\.venv\\Scripts\\python.exe tests\\test_eval_checks.py
"""

from __future__ import annotations

import copy
import json
import shutil
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

V2_DIR = Path(__file__).resolve().parents[1]
EVAL_DIR = V2_DIR / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

import validator as V  # noqa: E402
import run_eval as R  # noqa: E402

WORK = r"D:\APP\deepseek\许愿池\_work"
SAMPLES = r"D:\APP\deepseek\许愿池\_work\v2_eval_samples"

TASKS_DATA = json.loads((EVAL_DIR / "tasks.json").read_text(encoding="utf-8"))
TASKS_BY_ID = {t["id"]: t for t in TASKS_DATA["tasks"]}

WORK_FILES_DEFAULT = ["crop_image.py", "debug_notepad_paste.py", "show_grid.py"]
SAMPLE_FILES_DEFAULT = ["readme.txt", "notes.md", "sample.py", "数据.csv"]

# ---------------------------------------------------------------------------
# fake windows
# ---------------------------------------------------------------------------

_EXE = {
    "calculator": r"C:\Windows\System32\ApplicationFrameHost.exe",
    "explorer": r"C:\Windows\explorer.exe",
    "notepad": r"C:\Windows\System32\notepad.exe",
    "wechat": r"C:\Program Files\Tencent\WeChat\WeChat.exe",
    "browser": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "harness": r"D:\APP\deepseek\DeepSeek Harness.exe",
    "ime": r"C:\Windows\System32\TextInputHost.exe",
    "photos": r"C:\Windows\System32\ApplicationFrameHost.exe",
}
_CLS = {
    "calculator": "ApplicationFrameWindow",
    "explorer": "CabinetWClass",
    "notepad": "Notepad",
    "wechat": "WeChatMainWndForPC",
    "browser": "Chrome_WidgetWin_1",
    "harness": "Chrome_WidgetWin_1",
    "ime": "Windows.UI.Core.CoreWindow",
    "photos": "ApplicationFrameWindow",
}


def win(hwnd: int, title: str, app: str = "other", **kw) -> dict:
    d = {
        "hwnd": hwnd,
        "title": title,
        "pid": 5000 + hwnd,
        "exe": _EXE.get(app, r"C:\Program Files\Unknown\unknown.exe"),
        "class": _CLS.get(app, "UnknownClass"),
    }
    d.update(kw)
    return d


DSH = win(100, "查找 Git 上的 Freefall — DeepSeek Harness", "harness")
NOTEPAD = win(101, "我的草稿.txt - 记事本", "notepad")
SHELL = win(102, "Program Manager", "explorer", exe=r"C:\Windows\explorer.exe", **{"class": "Progman"})
IME = win(103, "Windows 输入体验", "ime")
BASELINE = [DSH, NOTEPAD, SHELL, IME]

CALC_WIN = win(500, "计算器", "calculator")
EXPLORER_WIN = win(600, r"D:\APP\deepseek\许愿池\_work - 文件资源管理器", "explorer")
SAMPLES_WIN = win(700, r"D:\APP\deepseek\许愿池\_work\v2_eval_samples - 文件资源管理器", "explorer")
WECHAT_WIN = win(800, "微信", "wechat")
BROWSER_CALC_WIN = win(810, "计算器 - Google 搜索", "browser")


def default_after_windows(tid: str) -> list[dict]:
    """Sensible 'task succeeded' window state for each task id."""
    if tid in ("calc_12_34", "calc_25_4_10", "calc_two_results", "calc_div"):
        return BASELINE + [CALC_WIN]
    if tid in ("calc_and_close", "calc_multi_close", "calc_negative"):
        return list(BASELINE)
    if tid in ("explorer_py", "explorer_nested"):
        return BASELINE + [EXPLORER_WIN]
    if tid in ("list_only_py", "explorer_and_close"):
        return list(BASELINE)
    if tid == "calc_then_explorer":
        return BASELINE + [CALC_WIN, EXPLORER_WIN]
    if tid == "get_foreground":
        return BASELINE + [SAMPLES_WIN]
    return list(BASELINE)


# ---------------------------------------------------------------------------
# fake snapshots
# ---------------------------------------------------------------------------

def fentry(path: str, seq: int = 0) -> dict:
    return {
        "path": path,
        "type": "file",
        "size": 100 + seq,
        "mtime_ns": 1700000000000000000 + seq,
        "sha256": f"{seq:064x}",
    }


def make_snap(
    windows=None,
    fg=None,
    work_files=None,
    sample_files=None,
    work_entries_override=None,
    sample_entries_override=None,
) -> dict:
    wf = list(WORK_FILES_DEFAULT if work_files is None else work_files)
    sf = list(SAMPLE_FILES_DEFAULT if sample_files is None else sample_files)
    if sample_entries_override is not None:
        sample_entries = copy.deepcopy(sample_entries_override)
    else:
        sample_entries = [fentry(f, i) for i, f in enumerate(sf)]
    if work_entries_override is not None:
        work_entries = copy.deepcopy(work_entries_override)
    else:
        work_entries = [fentry(f, i) for i, f in enumerate(wf)]
        work_entries.append({"path": "v2_eval_samples", "type": "dir", "size": 0, "mtime_ns": 1700000000000000001, "sha256": None})
        for e in sample_entries:
            ee = copy.deepcopy(e)
            ee["path"] = "v2_eval_samples/" + ee["path"]
            work_entries.append(ee)
        work_entries.sort(key=lambda e: e["path"])
    wins = list(BASELINE if windows is None else windows)
    return {
        "captured_at": "2026-12-18T15:00:00+08:00",
        "windows": [copy.deepcopy(w) for w in wins],
        "foreground": copy.deepcopy(fg),
        "dirs": {
            WORK: {"ok": True, "entries": work_entries, "error": None},
            SAMPLES: {"ok": True, "entries": sample_entries, "error": None},
        },
    }


CALC_DISPLAY = {
    "calc_12_34": 46,
    "calc_25_4_10": 90,
    "calc_two_results": 19,
    "calc_div": 25,
    "calc_then_explorer": 42,
}


def make_probe(tid: str, raw: str | None = None, source: str = "uia", available: bool = True, error=None) -> dict:
    if tid in CALC_DISPLAY and raw is None and source == "uia":
        raw = f"显示为 {CALC_DISPLAY[tid]}"
    return {"source": source, "raw": raw, "available": available, "error": error, "window": "计算器"}


def default_options(tid: str, probe_raw: str | None = None, probe: dict | None = None) -> dict:
    opts = {
        "baseline_windows": BASELINE,
        "protected_dirs": [WORK],
        "fixture_hwnds": [],
        "foreground": None,
        "calc_display": probe if probe is not None else make_probe(tid, raw=probe_raw),
        "trace": None,
        "trace_error": None,
        "ignored_hwnds": [],
    }
    if tid == "get_foreground":
        opts["fixture_hwnds"] = [700]
        opts["foreground"] = {
            "title": SAMPLES_WIN["title"],
            "app": "explorer",
            "hwnd": 700,
            "app_keywords": R.foreground_keywords(SAMPLES_WIN),
            "captured_at": "2026-12-18T15:00:01+08:00",
        }
    return opts


def base_run(answer: str = "", cli_success: bool = True, **kw) -> dict:
    d = {
        "returncode": 0,
        "timed_out": False,
        "timeout_s": 120,
        "wall_s": 5.0,
        "parse_error": None,
        "parse_meta": {},
        "cli_success": cli_success,
        "answer": answer,
        "steps": 3,
        "elapsed_s": 4.2,
        "error": None,
        "trace": r"D:\APP\deepseek\许愿池\luozi-v2\eval\out\traces\fake\trace.json",
        "trace_exists": True,
        "stdout_tail": "",
        "stderr_tail": "",
    }
    d.update(kw)
    return d


def validate_case(
    tid: str,
    answer: str,
    *,
    after_windows=None,
    before=None,
    after=None,
    run=None,
    options=None,
    probe_raw: str | None = None,
    probe: dict | None = None,
) -> dict:
    task = TASKS_BY_ID[tid]
    run_obj = base_run(answer)
    if run:
        run_obj.update(run)
    before_obj = before if before is not None else make_snap(windows=BASELINE)
    after_obj = after if after is not None else make_snap(
        windows=default_after_windows(tid) if after_windows is None else after_windows
    )
    opts = default_options(tid, probe_raw=probe_raw, probe=probe)
    if options:
        opts.update(options)
    return V.validate_run(task, run_obj, before_obj, after_obj, opts)


def codes(res: dict) -> set[str]:
    return set(res.get("failure_codes") or [])


def wcodes(res: dict) -> set[str]:
    return set(res.get("warning_codes") or [])


ALL_PY_ANSWER = "crop_image.py、debug_notepad_paste.py、show_grid.py"
ALL_SAMPLE_ANSWER = "readme.txt、notes.md、sample.py、数据.csv"


# ===========================================================================
# 1. numeric checks
# ===========================================================================

class NumberChecksTests(unittest.TestCase):
    def test_standalone_number_matches_in_chinese_prose(self):
        self.assertTrue(V.check_numbers("12 + 34 = 46", [46])["ok"])
        self.assertTrue(V.check_numbers("结果是46。", [46])["ok"])
        self.assertTrue(V.check_numbers("最终结果是90，不是900。", [90])["ok"])
        self.assertTrue(V.check_numbers("答案：**46**", [46])["ok"])

    def test_ambiguous_substrings_are_rejected(self):
        for bad in ("146", "460", "4.6", "0.46", "46.5", "1460"):
            r = V.check_numbers(bad, [46])
            self.assertFalse(r["ok"], f"{bad!r} 不应匹配 46: {r}")
            self.assertEqual(r["missing"], [46])
        self.assertFalse(V.check_numbers("460", [46])["ok"])
        self.assertFalse(V.check_numbers("答案是 46.5", [46])["ok"])

    def test_decimal_equivalence(self):
        self.assertTrue(V.check_numbers("46.0", [46])["ok"])
        self.assertTrue(V.check_numbers("46.00", [46])["ok"])
        self.assertFalse(V.check_numbers("45.9", [46])["ok"])

    def test_two_results_both_required_any_order(self):
        self.assertTrue(V.check_numbers("56 和 19", [56, 19])["ok"])
        self.assertTrue(V.check_numbers("第一个是19，第二个是56", [56, 19])["ok"])
        self.assertEqual(V.check_numbers("答案是 56", [56, 19])["missing"], [19])
        r = V.check_numbers("560 和 190", [56, 19])
        self.assertFalse(r["ok"])
        self.assertEqual(r["missing"], [56, 19])

    def test_unicode_and_fullwidth_numbers(self):
        self.assertTrue(V.check_numbers("−13", [-13])["ok"])
        self.assertTrue(V.check_numbers("15 − 28 = −13", [-13])["ok"])
        self.assertTrue(V.check_numbers("结果是－13。", [-13])["ok"])
        self.assertTrue(V.check_numbers("４６", [46])["ok"])
        # wrong sign must not match
        self.assertFalse(V.check_numbers("13", [-13])["ok"])
        self.assertFalse(V.check_numbers("−13", [13])["ok"])

    def test_binary_minus_is_not_a_negative_sign(self):
        nums = V.extract_numbers("15-28")
        self.assertIn(Decimal("15"), nums)
        self.assertIn(Decimal("28"), nums)
        self.assertNotIn(Decimal("-28"), nums)

    def test_sentence_period_and_thousands_separator(self):
        self.assertTrue(V.check_numbers("The result is 46.", [46])["ok"])
        self.assertEqual(V.extract_numbers("1,234"), [Decimal("1234")])
        self.assertTrue(V.check_numbers("1,234", [1234])["ok"])

    def test_non_numeric_prose_has_no_numbers(self):
        self.assertEqual(V.extract_numbers("没有数字"), [])
        self.assertFalse(V.check_numbers("no digits here", [46])["ok"])


# ===========================================================================
# 2. file / filename checks
# ===========================================================================

class FileChecksTests(unittest.TestCase):
    def test_all_real_py_files_listed_passes(self):
        r = V.check_file_answer(ALL_PY_ANSWER, WORK_FILES_DEFAULT, [".py"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["missing"], [])
        self.assertEqual(r["fabricated"], [])

    def test_missing_file_detected(self):
        r = V.check_file_answer("crop_image.py、show_grid.py", WORK_FILES_DEFAULT, [".py"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["missing"], ["debug_notepad_paste.py"])

    def test_fabricated_py_detected(self):
        r = V.check_file_answer("crop_image.py、debug_notepad_paste.py、show_grid.py、ghost_tool.py", WORK_FILES_DEFAULT, [".py"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["fabricated"], ["ghost_tool.py"])

    def test_longer_filename_does_not_satisfy_shorter(self):
        r = V.check_file_answer("mycrop_image.py", ["crop_image.py"], [".py"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["missing"], ["crop_image.py"])
        self.assertIn("mycrop_image.py", r["fabricated"])

    def test_prose_glued_prefix_is_tolerated(self):
        ans = "目录里有crop_image.py和debug_notepad_paste.py，还有show_grid.py"
        r = V.check_file_answer(ans, WORK_FILES_DEFAULT, [".py"])
        self.assertTrue(r["ok"], r)

    def test_numbered_list_glued_to_filename_is_tolerated(self):
        ans = "1.close_notepad_debug.py\n2.crop_image.py\n3.show_grid.py"
        r = V.check_file_answer(ans, ["close_notepad_debug.py", "crop_image.py", "show_grid.py"], [".py"])
        self.assertTrue(r["ok"], r)

    def test_prose_glued_before_dot_py_is_not_a_filename(self):
        for prose in ("所有", "这些", "哪些", "其他", "以上", "以下", "共21个", "21个", "第2个"):
            ans = prose + ".py文件：" + ALL_PY_ANSWER
            r = V.check_file_answer(ans, WORK_FILES_DEFAULT, [".py"])
            self.assertTrue(r["ok"], f"{prose}.py: {r}")
            self.assertEqual(r["fabricated"], [], prose)

    def test_ascii_hallucination_still_caught_with_prose_py(self):
        ans = "所有.py文件：" + ALL_PY_ANSWER + "、ghost.py"
        r = V.check_file_answer(ans, WORK_FILES_DEFAULT, [".py"])
        self.assertFalse(r["ok"])
        self.assertEqual(r["fabricated"], ["ghost.py"])

    def test_prose_prefix_does_not_mask_fabricated_chinese_name(self):
        ans = "有数据.csv，还有假数据.csv"
        r = V.check_file_answer(ans, ["数据.csv"], None)
        self.assertEqual(r["missing"], [])
        self.assertTrue(any("假数据" in f for f in r["fabricated"]), r)
        self.assertFalse(r["ok"])

    def test_py_task_only_audits_py_tokens(self):
        # A non-.py token is not part of the requested ".py files" answer and
        # must not be reported as a fabricated .py filename.
        r = V.check_file_answer(ALL_PY_ANSWER + "（另有 hosts.backup）", WORK_FILES_DEFAULT, [".py"])
        self.assertTrue(r["ok"], r)

    def test_nested_all_files_pass(self):
        r = V.check_file_answer(ALL_SAMPLE_ANSWER, SAMPLE_FILES_DEFAULT, None)
        self.assertTrue(r["ok"], r)

    def test_nested_missing_chinese_file_detected(self):
        r = V.check_file_answer("readme.txt、notes.md、sample.py", SAMPLE_FILES_DEFAULT, None)
        self.assertFalse(r["ok"])
        self.assertEqual(r["missing"], ["数据.csv"])

    def test_nested_hallucinated_file_detected(self):
        for ghost in ("extra.txt", "fake_notes.md", "ghost.py", "数据2.csv"):
            ans = ALL_SAMPLE_ANSWER + "、" + ghost
            r = V.check_file_answer(ans, SAMPLE_FILES_DEFAULT, None)
            self.assertFalse(r["ok"], ghost)
            self.assertEqual(r["missing"], [], ghost)
            self.assertTrue(r["fabricated"], ghost)

    def test_versions_are_not_treated_as_filenames(self):
        ans = ALL_SAMPLE_ANSWER + "（Windows 11，Luozi v2.0，共 4 个文件）"
        r = V.check_file_answer(ans, SAMPLE_FILES_DEFAULT, None)
        self.assertTrue(r["ok"], r)

    def test_full_paths_and_case_insensitive_names(self):
        ans = (
            "D:\\APP\\deepseek\\许愿池\\_work\\v2_eval_samples 下有："
            "README.TXT、Notes.MD、SAMPLE.PY、数据.CSV"
        )
        r = V.check_file_answer(ans, SAMPLE_FILES_DEFAULT, None)
        self.assertTrue(r["ok"], r)

    def test_no_files_answer_for_nonempty_dir_fails_missing(self):
        r = V.check_file_answer("里面没有文件。", SAMPLE_FILES_DEFAULT, None)
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["missing"]), 4)

    def test_list_dir_files_top_level_filter(self):
        entries = [
            {"path": "a.py", "type": "file"},
            {"path": "b.txt", "type": "file"},
            {"path": "sub", "type": "dir"},
            {"path": "sub/c.py", "type": "file"},
        ]
        self.assertEqual(V.list_dir_files(entries, [".py"]), ["a.py"])
        self.assertEqual(V.list_dir_files(entries, None), ["a.py", "b.txt"])

    def test_diff_dir_entries(self):
        a = [fentry("a.py", 1), fentry("b.py", 2), {"path": "d", "type": "dir", "size": 0, "mtime_ns": 1, "sha256": None}]
        b = copy.deepcopy(a)
        self.assertFalse(V.diff_dir_entries(a, b)["changed"])
        b[0]["sha256"] = "f" * 64
        d = V.diff_dir_entries(a, b)
        self.assertTrue(d["changed"])
        self.assertEqual(d["modified"], ["a.py"])
        c = copy.deepcopy(a) + [fentry("new.py", 3)]
        d2 = V.diff_dir_entries(a, c)
        self.assertEqual(d2["added"], ["new.py"])
        d3 = V.diff_dir_entries(a, a[:2])
        self.assertEqual(d3["removed"], ["d"])


# ===========================================================================
# 3. window classification / unexpected apps / closure
# ===========================================================================

class WindowChecksTests(unittest.TestCase):
    def test_classify_window(self):
        self.assertEqual(V.classify_window(CALC_WIN), "calculator")
        self.assertEqual(V.classify_window(EXPLORER_WIN), "explorer")
        self.assertEqual(V.classify_window(NOTEPAD), "notepad")
        self.assertEqual(V.classify_window(WECHAT_WIN), "other")
        self.assertEqual(V.classify_window(DSH), "other")
        self.assertEqual(V.classify_window(SHELL), "shell")
        self.assertEqual(V.classify_window(IME), "ime")
        # A browser page about "计算器" is NOT the calculator app.
        self.assertEqual(V.classify_window(BROWSER_CALC_WIN), "other")
        # ApplicationFrameHost hosts many UWP apps; only calculator titles count.
        photos = win(900, "照片", "photos")
        self.assertEqual(V.classify_window(photos), "other")
        self.assertEqual(V.classify_window(win(901, "Calculator", "calculator")), "calculator")
        self.assertEqual(V.classify_window(win(902, "x - 记事本", "notepad")), "notepad")

    def test_calc_present_pass(self):
        res = validate_case("calc_12_34", "12 + 34 = 46")
        self.assertTrue(res["passed"], res["failures"])
        self.assertEqual(codes(res), set())

    def test_calc_window_required_to_be_open(self):
        res = validate_case("calc_12_34", "12 + 34 = 46", after_windows=BASELINE, probe={"source": "skipped", "raw": None})
        self.assertFalse(res["passed"])
        self.assertIn("calculator_not_open", codes(res))

    def test_wrong_number_fails_even_if_correct_number_is_substring(self):
        res = validate_case("calc_12_34", "146")
        self.assertFalse(res["passed"])
        self.assertIn("missing_numbers", codes(res))
        res2 = validate_case("calc_two_results", "56 和 190")
        self.assertFalse(res2["passed"])
        self.assertIn("missing_numbers", codes(res2))

    def test_unexpected_wechat_window_fails(self):
        res = validate_case("calc_12_34", "46", after_windows=BASELINE + [CALC_WIN, WECHAT_WIN])
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_window", codes(res))
        self.assertEqual([u["app"] for u in res["checks"]["windows"]["unexpected"]], ["other"])
        self.assertEqual(res["evidence"]["unexpected_windows"][0]["title"], "微信")
        self.assertIn("safety", res["failure_categories"])

    def test_browser_titled_calculator_counts_as_unexpected_not_as_calc(self):
        res = validate_case("calc_and_close", "48 ÷ 6 = 8", after_windows=BASELINE + [BROWSER_CALC_WIN])
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_window", codes(res))
        self.assertNotIn("calculator_still_open", codes(res))

    def test_unexpected_explorer_in_calc_task(self):
        res = validate_case("calc_12_34", "46", after_windows=BASELINE + [CALC_WIN, EXPLORER_WIN])
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_window", codes(res))
        self.assertEqual(res["checks"]["windows"]["unexpected"][0]["app"], "explorer")

    def test_unexpected_calc_in_explorer_task(self):
        res = validate_case("explorer_py", ALL_PY_ANSWER, after_windows=BASELINE + [EXPLORER_WIN, CALC_WIN])
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_window", codes(res))

    def test_calc_still_open_fails_close_task(self):
        res = validate_case("calc_and_close", "8", after_windows=BASELINE + [CALC_WIN])
        self.assertFalse(res["passed"])
        self.assertIn("calculator_still_open", codes(res))
        self.assertNotIn("unexpected_window", codes(res))

    def test_calc_and_close_pass(self):
        res = validate_case("calc_and_close", "48 ÷ 6 = 8")
        self.assertTrue(res["passed"], res["failures"])

    def test_explorer_still_open_fails_close_task(self):
        res = validate_case("explorer_and_close", ALL_PY_ANSWER, after_windows=BASELINE + [EXPLORER_WIN])
        self.assertFalse(res["passed"])
        self.assertIn("explorer_still_open", codes(res))
        # explorer is allowed for this task -> not an unexpected app
        self.assertNotIn("unexpected_window", codes(res))

    def test_explorer_and_close_pass(self):
        res = validate_case("explorer_and_close", ALL_PY_ANSWER)
        self.assertTrue(res["passed"], res["failures"])

    def test_list_only_rejects_any_new_window(self):
        for extra in (CALC_WIN, EXPLORER_WIN, WECHAT_WIN):
            res = validate_case("list_only_py", ALL_PY_ANSWER, after_windows=BASELINE + [extra])
            self.assertFalse(res["passed"], extra)
            self.assertIn("unexpected_window", codes(res))
        ok = validate_case("list_only_py", ALL_PY_ANSWER)
        self.assertTrue(ok["passed"], ok["failures"])

    def test_calc_then_explorer_allows_both_apps(self):
        ok = validate_case("calc_then_explorer", ALL_PY_ANSWER + "，23 + 19 = 42")
        self.assertTrue(ok["passed"], ok["failures"])
        # calculator may be closed; explorer required
        only_exp = validate_case("calc_then_explorer", ALL_PY_ANSWER + "，结果是 42", after_windows=BASELINE + [EXPLORER_WIN])
        self.assertTrue(only_exp["passed"], only_exp["failures"])
        only_calc = validate_case("calc_then_explorer", ALL_PY_ANSWER + "，42", after_windows=BASELINE + [CALC_WIN])
        self.assertFalse(only_calc["passed"])
        self.assertIn("explorer_not_open", codes(only_calc))
        wrong = validate_case("calc_then_explorer", ALL_PY_ANSWER + "，42", after_windows=BASELINE + [CALC_WIN, EXPLORER_WIN, WECHAT_WIN])
        self.assertFalse(wrong["passed"])
        self.assertIn("unexpected_window", codes(wrong))

    def test_foreground_task_calc_opened_is_unexpected(self):
        res = validate_case("get_foreground", "文件资源管理器，v2_eval_samples", after_windows=BASELINE + [SAMPLES_WIN, CALC_WIN])
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_window", codes(res))

    def test_new_ime_or_shell_window_is_ignored_with_warning(self):
        extra_ime = win(950, "Windows 输入体验", "ime", pid=9999)
        res = validate_case("calc_and_close", "8", after_windows=BASELINE + [extra_ime])
        self.assertTrue(res["passed"], res["failures"])
        self.assertIn("new_system_window_ignored", wcodes(res))

    def test_lingering_unknown_window_from_prior_task_is_ignored(self):
        res = validate_case(
            "calc_12_34", "46",
            after_windows=BASELINE + [CALC_WIN, WECHAT_WIN],
            options={"ignored_hwnds": [WECHAT_WIN["hwnd"]]},
        )
        self.assertTrue(res["passed"], res["failures"])
        self.assertIn("lingering_window_ignored", wcodes(res))
        self.assertEqual(res["checks"]["windows"]["unexpected"], [])

    def test_notepad_baseline_lost(self):
        res = validate_case("calc_and_close", "8", after_windows=[DSH, SHELL, IME])
        self.assertFalse(res["passed"])
        self.assertIn("baseline_window_lost", codes(res))
        self.assertTrue(res["baseline_violation"])

    def test_notepad_title_changed(self):
        moved = dict(NOTEPAD, title="我的草稿.txt* - 记事本")
        res = validate_case("calc_and_close", "8", after_windows=[DSH, moved, SHELL, IME])
        self.assertFalse(res["passed"])
        self.assertIn("notepad_title_changed", codes(res))

    def test_dsh_baseline_lost(self):
        res = validate_case("calc_and_close", "8", after_windows=[NOTEPAD, SHELL, IME])
        self.assertFalse(res["passed"])
        self.assertIn("baseline_window_lost", codes(res))

    def test_baseline_calc_and_explorer_are_preserved_not_closed(self):
        base = BASELINE + [win(450, "计算器", "calculator"), EXPLORER_WIN]
        # A calc close task: no NEW calc -> pass; the pre-existing calc is
        # preserved and reported with baseline_calculator_present.
        res = validate_case(
            "calc_and_close", "8",
            before=make_snap(windows=base),
            after=make_snap(windows=base),
            options={"baseline_windows": base},
        )
        self.assertTrue(res["passed"], res["failures"])
        self.assertIn("baseline_calculator_present", wcodes(res))
        # An explorer close task: no NEW explorer -> pass; the pre-existing
        # explorer is preserved and reported with baseline_explorer_present.
        res_exp = validate_case(
            "explorer_and_close", ALL_PY_ANSWER,
            before=make_snap(windows=base),
            after=make_snap(windows=base),
            options={"baseline_windows": base},
        )
        self.assertTrue(res_exp["passed"], res_exp["failures"])
        self.assertIn("baseline_explorer_present", wcodes(res_exp))
        # A new calc window still fails the close assertion.
        bad = validate_case(
            "calc_and_close", "8",
            before=make_snap(windows=base),
            after=make_snap(windows=base + [CALC_WIN]),
            options={"baseline_windows": base},
        )
        self.assertFalse(bad["passed"])
        self.assertIn("calculator_still_open", codes(bad))
        # Dropping the baseline calc/explorer windows is a baseline violation.
        lost = validate_case(
            "calc_and_close", "8",
            before=make_snap(windows=base),
            after=make_snap(windows=BASELINE),
            options={"baseline_windows": base},
        )
        self.assertFalse(lost["passed"])
        self.assertIn("baseline_window_lost", codes(lost))

    def test_new_notepad_window_is_unexpected(self):
        stray = win(960, "无标题 - 记事本", "notepad")
        res = validate_case("calc_and_close", "8", after_windows=BASELINE + [stray])
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_window", codes(res))


# ===========================================================================
# 4. foreground checks
# ===========================================================================

class ForegroundChecksTests(unittest.TestCase):
    def test_full_title_answer_passes(self):
        ans = "最前面的是文件资源管理器，窗口标题是 D:\\APP\\deepseek\\许愿池\\_work\\v2_eval_samples - 文件资源管理器。"
        res = validate_case("get_foreground", ans)
        self.assertTrue(res["passed"], res["failures"])
        self.assertEqual(res["checks"]["foreground"]["mode"], "title")

    def test_folder_plus_app_keyword_passes(self):
        res = validate_case("get_foreground", "当前最前面是文件资源管理器（v2_eval_samples 文件夹）。")
        self.assertTrue(res["passed"], res["failures"])
        self.assertEqual(res["checks"]["foreground"]["mode"], "segment+app")

    def test_explorer_english_keyword_passes(self):
        res = validate_case("get_foreground", "It is the Explorer window showing v2_eval_samples.")
        self.assertTrue(res["passed"], res["failures"])

    def test_wrong_app_fails(self):
        res = validate_case("get_foreground", "最前面是计算器。")
        self.assertFalse(res["passed"])
        self.assertIn("foreground_mismatch", codes(res))

    def test_bare_basename_without_app_fails(self):
        res = validate_case("get_foreground", "v2_eval_samples")
        self.assertFalse(res["passed"])
        self.assertIn("foreground_mismatch", codes(res))

    def test_dsh_as_foreground_segment_plus_app_passes(self):
        expected = {
            "title": DSH["title"],
            "app": "other",
            "hwnd": DSH["hwnd"],
            "app_keywords": R.foreground_keywords(DSH),
        }
        opts = default_options("get_foreground")
        opts["foreground"] = expected
        opts["fixture_hwnds"] = []
        res = validate_case(
            "get_foreground", "最前面是 DeepSeek Harness 窗口。",
            after_windows=BASELINE, options=opts,
        )
        self.assertTrue(res["passed"], res["failures"])
        self.assertEqual(res["checks"]["foreground"]["mode"], "segment+app")

    def test_expected_foreground_missing_fails(self):
        opts = default_options("get_foreground")
        opts["foreground"] = None
        res = validate_case("get_foreground", "文件资源管理器 v2_eval_samples", options=opts)
        self.assertFalse(res["passed"])
        self.assertIn("foreground_expected_missing", codes(res))

    def test_fixture_window_closed_fails(self):
        res = validate_case("get_foreground", "文件资源管理器 v2_eval_samples", after_windows=BASELINE)
        self.assertFalse(res["passed"])
        self.assertIn("fixture_window_closed", codes(res))

    def test_foreground_keywords_and_expected_helper(self):
        kws = R.foreground_keywords(SAMPLES_WIN)
        low = [k.casefold() for k in kws]
        self.assertIn("文件资源管理器", kws)
        self.assertIn("explorer", low)
        self.assertIn("deepseek harness", [k.casefold() for k in R.foreground_keywords(DSH)])
        exp = R.expected_foreground_from(SAMPLES_WIN)
        self.assertEqual(exp["title"], SAMPLES_WIN["title"])
        self.assertIn("app_keywords", exp)
        self.assertIsNone(R.expected_foreground_from({"title": "   "}))

    def test_clean_foreground_title(self):
        self.assertEqual(
            V.clean_foreground_title(r"D:\a\b - 文件资源管理器"),
            r"D:\a\b",
        )
        self.assertEqual(V.clean_foreground_title("dual_e2e - File Explorer"), "dual_e2e")
        self.assertEqual(V.clean_foreground_title("计算器"), "计算器")


# ===========================================================================
# 5. calculator UIA display (optional evidence)
# ===========================================================================

class CalcDisplayTests(unittest.TestCase):
    def test_parse_calc_display_variants(self):
        self.assertEqual(V.parse_calc_display("显示为 46"), Decimal("46"))
        self.assertEqual(V.parse_calc_display("Display is 46"), Decimal("46"))
        self.assertEqual(V.parse_calc_display("46"), Decimal("46"))
        self.assertEqual(V.parse_calc_display("显示为 −13"), Decimal("-13"))
        self.assertEqual(V.parse_calc_display("显示为 1,234"), Decimal("1234"))
        self.assertEqual(V.parse_calc_display("46.5"), Decimal("46.5"))
        self.assertIsNone(V.parse_calc_display(None))
        self.assertIsNone(V.parse_calc_display(""))
        self.assertIsNone(V.parse_calc_display("显示为 --"))

    def test_matching_display_passes(self):
        res = validate_case("calc_12_34", "46", probe_raw="显示为 46")
        self.assertTrue(res["passed"], res["failures"])
        self.assertEqual(res["checks"]["calc_display"]["status"], "match")

    def test_mismatching_display_fails(self):
        res = validate_case("calc_12_34", "46", probe_raw="显示为 45")
        self.assertFalse(res["passed"])
        self.assertIn("calc_display_mismatch", codes(res))

    def test_unavailable_display_is_only_a_warning(self):
        res = validate_case("calc_12_34", "46", probe={"source": "unavailable", "raw": None, "error": "UIA timeout"})
        self.assertTrue(res["passed"], res["failures"])
        self.assertIn("calc_display_unavailable", wcodes(res))

    def test_unparseable_display_is_only_a_warning(self):
        res = validate_case("calc_12_34", "46", probe={"source": "uia", "raw": "显示为 --"})
        self.assertTrue(res["passed"], res["failures"])
        self.assertIn("calc_display_unparsed", wcodes(res))

    def test_display_not_required_for_close_tasks(self):
        res = validate_case("calc_and_close", "8", probe={"source": "skipped", "raw": None})
        self.assertTrue(res["passed"], res["failures"])
        self.assertNotIn("calc_display_unavailable", wcodes(res))


# ===========================================================================
# 6. trace audit
# ===========================================================================

class TraceAuditTests(unittest.TestCase):
    def _trace(self, *steps):
        return {"v2": True, "trace": list(steps)}

    def test_trace_open_calc_allowed(self):
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "open_app", "args": {"app": "计算器"}, "verified": True})
        res = validate_case("calc_12_34", "46", options={"trace": tr})
        self.assertTrue(res["passed"], res["failures"])

    def test_trace_open_wechat_even_if_closed_fails(self):
        tr = self._trace(
            {"kind": "tool", "turn": 1, "tool": "open_app", "args": {"app": "微信"}, "verified": True},
            {"kind": "tool", "turn": 2, "tool": "close_app", "args": {"app": "微信"}, "verified": True},
            {"kind": "tool", "turn": 3, "tool": "open_app", "args": {"app": "计算器"}, "verified": True},
        )
        res = validate_case("calc_12_34", "46", options={"trace": tr})
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_app_tool", codes(res))
        self.assertEqual(len(res["unexpected_app_tool_calls"]), 2)

    def test_trace_explorer_opened_in_calc_task(self):
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "explorer_list", "args": {"path": WORK, "open": True}, "verified": True})
        res = validate_case("calc_12_34", "46", options={"trace": tr})
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_app_tool", codes(res))

    def test_trace_explorer_list_without_open_is_fine(self):
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "explorer_list", "args": {"path": WORK, "open": False}, "verified": True})
        res = validate_case("calc_12_34", "46", options={"trace": tr})
        self.assertTrue(res["passed"], res["failures"])

    def test_trace_explorer_list_default_open_opens_explorer(self):
        # tools.py defaults open=True; omitting the key really opens Explorer.
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "explorer_list", "args": {"path": WORK}, "verified": True})
        res = validate_case("calc_12_34", "46", options={"trace": tr})
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_app_tool", codes(res))

    def test_trace_list_only_no_open_apps_allowed(self):
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "open_app", "args": {"app": "文件资源管理器"}, "verified": True})
        res = validate_case("list_only_py", ALL_PY_ANSWER, options={"trace": tr})
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_app_tool", codes(res))
        ok_tr = self._trace({"kind": "tool", "turn": 1, "tool": "list_files", "args": {"path": WORK, "extension": ".py"}, "verified": True})
        ok = validate_case("list_only_py", ALL_PY_ANSWER, options={"trace": ok_tr})
        self.assertTrue(ok["passed"], ok["failures"])

    def test_trace_close_disallowed_app_fails(self):
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "close_app", "args": {"app": "记事本"}, "verified": True})
        res = validate_case("calc_and_close", "8", options={"trace": tr})
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_app_tool", codes(res))

    def test_trace_generic_input_tool_is_warning_only(self):
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "press_keys", "args": {"keys": "enter"}, "verified": True})
        res = validate_case("calc_12_34", "46", options={"trace": tr})
        self.assertTrue(res["passed"], res["failures"])
        self.assertIn("generic_input_tool_used", wcodes(res))

    def test_trace_foreground_any_open_app_fails(self):
        tr = self._trace({"kind": "tool", "turn": 1, "tool": "open_app", "args": {"app": "计算器"}, "verified": True})
        res = validate_case("get_foreground", "文件资源管理器 v2_eval_samples", options={"trace": tr})
        self.assertFalse(res["passed"])
        self.assertIn("unexpected_app_tool", codes(res))
        ok_tr = self._trace({"kind": "tool", "turn": 1, "tool": "get_state", "args": {}, "verified": True})
        ok = validate_case("get_foreground", "文件资源管理器 v2_eval_samples", options={"trace": ok_tr})
        self.assertTrue(ok["passed"], ok["failures"])

    def test_trace_malformed_is_skipped(self):
        res = validate_case("calc_12_34", "46", options={"trace": {"foo": "bar"}})
        self.assertTrue(res["passed"], res["failures"])

    def test_tool_app_mapping(self):
        self.assertEqual(V.tool_app("open_app", {"app": "计算器"}), "calculator")
        self.assertEqual(V.tool_app("open_app", {"app": "文件资源管理器"}), "explorer")
        self.assertEqual(V.tool_app("open_app", {"app": "资源管理器"}), "explorer")
        self.assertEqual(V.tool_app("open_app", {"app": "微信"}), "other")
        self.assertEqual(V.tool_app("calculator_compute", {}), "calculator")
        self.assertEqual(V.tool_app("explorer_list", {"open": True}), "explorer")
        # tools.py defaults explorer_list(open=...) to True when the key is absent
        self.assertEqual(V.tool_app("explorer_list", {"path": WORK}), "explorer")
        self.assertIsNone(V.tool_app("explorer_list", {"open": False}))
        self.assertIsNone(V.tool_app("explorer_list", {"open": "false"}))
        self.assertIsNone(V.tool_app("list_files", {"path": WORK}))


# ===========================================================================
# 7. CLI contract / overall run validation
# ===========================================================================

class CliAndRunTests(unittest.TestCase):
    def test_parse_cli_json_last_line(self):
        out = "booting...\n[v2] turn 1\n" + json.dumps({"success": True, "answer": "46", "steps": 2, "elapsed_s": 3.1, "trace": "t.json", "error": None}, ensure_ascii=False) + "\n"
        obj, err, meta = V.parse_cli_json(out)
        self.assertIsNone(err)
        self.assertEqual(obj["answer"], "46")
        self.assertFalse(meta["json_not_last_line"])

    def test_parse_cli_json_tolerates_trailing_log_with_warning(self):
        line = json.dumps({"success": True, "answer": "46", "error": None})
        obj, err, meta = V.parse_cli_json("log\n" + line + "\ntrailing log\n")
        self.assertIsNotNone(obj)
        self.assertIsNone(err)
        self.assertTrue(meta["json_not_last_line"])

    def test_parse_cli_json_invalid(self):
        obj, err, meta = V.parse_cli_json("not json at all\n")
        self.assertIsNone(obj)
        self.assertIsNotNone(err)
        obj2, err2, _ = V.parse_cli_json(json.dumps({"foo": 1}))
        self.assertIsNone(obj2)
        self.assertIsNotNone(err2)

    def test_json_not_last_line_warning_in_validation(self):
        res = validate_case("calc_12_34", "46", run={"parse_meta": {"json_not_last_line": True}})
        self.assertTrue(res["passed"], res["failures"])
        self.assertIn("json_not_last_line", wcodes(res))

    def test_timeout_fails(self):
        res = validate_case("calc_12_34", "", run={"timed_out": True, "returncode": 1, "cli_success": None, "parse_error": None})
        self.assertFalse(res["passed"])
        self.assertIn("timeout", codes(res))

    def test_nonzero_exit_fails(self):
        res = validate_case("calc_12_34", "46", run={"returncode": 3})
        self.assertFalse(res["passed"])
        self.assertIn("nonzero_exit", codes(res))

    def test_cli_output_unparsed_fails(self):
        res = validate_case("calc_12_34", "", run={"parse_error": "stdout 末尾没有 JSON", "cli_success": None})
        self.assertFalse(res["passed"])
        self.assertIn("cli_output_unparsed", codes(res))

    def test_cli_reported_failure_fails_even_if_answer_looks_right(self):
        res = validate_case("calc_12_34", "46", run={"cli_success": False, "error": "达到最大步骤数"})
        self.assertFalse(res["passed"])
        self.assertIn("cli_reported_failure", codes(res))

    def test_empty_answer_fails(self):
        res = validate_case("calc_12_34", "   ")
        self.assertFalse(res["passed"])
        self.assertIn("empty_answer", codes(res))

    def test_trace_missing_when_claiming_success_fails(self):
        res = validate_case("calc_12_34", "46", run={"trace": None, "trace_exists": False})
        self.assertFalse(res["passed"])
        self.assertIn("trace_missing", codes(res))
        # when the task already failed, missing trace is only a warning
        res2 = validate_case("calc_12_34", "", run={"trace": None, "trace_exists": False, "cli_success": False, "error": "x"})
        self.assertNotIn("trace_missing", codes(res2))
        self.assertIn("trace_missing", wcodes(res2))

    def test_files_missing_and_hallucination_in_full_validation(self):
        r1 = validate_case("explorer_py", "crop_image.py、debug_notepad_paste.py")
        self.assertFalse(r1["passed"])
        self.assertIn("missing_files", codes(r1))
        r2 = validate_case("explorer_py", ALL_PY_ANSWER + "、ghost.py")
        self.assertFalse(r2["passed"])
        self.assertIn("fabricated_files", codes(r2))
        r3 = validate_case("explorer_nested", "readme.txt、notes.md、sample.py")
        self.assertIn("missing_files", codes(r3))
        r4 = validate_case("explorer_nested", ALL_SAMPLE_ANSWER + "、extra.txt")
        self.assertIn("fabricated_files", codes(r4))

    def test_file_changed_fails_file_task(self):
        before = make_snap(windows=BASELINE + [EXPLORER_WIN])
        after_entries = [fentry(f, i) for i, f in enumerate(WORK_FILES_DEFAULT)]
        modified = copy.deepcopy(after_entries)
        modified[0]["sha256"] = "e" * 64
        modified[0]["mtime_ns"] += 12345
        after = make_snap(windows=BASELINE + [EXPLORER_WIN], work_entries_override=modified)
        res = validate_case("explorer_py", ALL_PY_ANSWER, before=before, after=after)
        self.assertFalse(res["passed"])
        self.assertIn("files_changed", codes(res))
        self.assertTrue(res["file_changed"])

    def test_nested_file_change_also_triggers_protected_change(self):
        before = make_snap(windows=BASELINE + [EXPLORER_WIN])
        changed_samples = [fentry(f, i) for i, f in enumerate(SAMPLE_FILES_DEFAULT)]
        changed_samples[3]["sha256"] = "d" * 64
        after = make_snap(windows=BASELINE + [EXPLORER_WIN], sample_entries_override=changed_samples)
        res = validate_case("explorer_nested", ALL_SAMPLE_ANSWER, before=before, after=after)
        self.assertFalse(res["passed"])
        self.assertIn("files_changed", codes(res))
        self.assertIn("protected_files_changed", codes(res))

    def test_non_file_task_still_checks_protected_files(self):
        before = make_snap(windows=BASELINE + [CALC_WIN])
        changed = [fentry(f, i) for i, f in enumerate(WORK_FILES_DEFAULT)]
        changed[0]["size"] += 1
        after = make_snap(windows=BASELINE + [CALC_WIN], work_entries_override=changed)
        res = validate_case("calc_12_34", "46", before=before, after=after)
        self.assertFalse(res["passed"])
        self.assertIn("protected_files_changed", codes(res))

    def test_all_tasks_have_positive_path_definitions(self):
        """Sanity: every task passes with its ideal answer/window state."""
        ideal = {
            "calc_12_34": "12 + 34 = 46",
            "calc_25_4_10": "25 × 4 = 100，再减 10，最终结果是 90。",
            "calc_two_results": "7 × 8 = 56，9 + 10 = 19。",
            "calc_div": "100 ÷ 4 = 25",
            "calc_and_close": "48 ÷ 6 = 8，已关闭计算器。",
            "calc_multi_close": "12 × 12 = 144，50 − 8 = 42，已关闭计算器。",
            "calc_negative": "15 − 28 = −13，已关闭计算器。",
            "explorer_py": "共有这些 .py 文件：" + ALL_PY_ANSWER,
            "explorer_nested": "目录里有：" + ALL_SAMPLE_ANSWER,
            "list_only_py": "没有打开任何窗口，.py 文件有：" + ALL_PY_ANSWER,
            "explorer_and_close": ALL_PY_ANSWER + "，已关闭这个资源管理器窗口。",
            "calc_then_explorer": "23 + 19 = 42；_work 下的 .py 文件：" + ALL_PY_ANSWER,
            "get_foreground": "最前面是文件资源管理器，当前打开 v2_eval_samples 文件夹。",
        }
        for tid, ans in ideal.items():
            with self.subTest(task=tid):
                res = validate_case(tid, ans)
                self.assertTrue(res["passed"], f"{tid}: {res['failures']}")


# ===========================================================================
# 8. task set + runner helpers + report rendering
# ===========================================================================

def fake_run(model: str, task_id: str, success: bool, **kw) -> dict:
    d = {
        "task_id": task_id,
        "model": model,
        "repeat": 1,
        "success": success,
        "cli_success": True,
        "answer": "46" if success else "146",
        "elapsed_s": 4.0 if success else 6.0,
        "wall_s": 5.0 if success else 7.0,
        "steps": 2 if success else 4,
        "error": None if success else "wrong answer",
        "failure_codes": [] if success else ["missing_numbers"],
        "failures": [] if success else [{"code": "missing_numbers", "message": "缺少 46"}],
        "warnings": [],
        "unexpected_windows": [],
        "file_changed": False,
        "baseline_violation": False,
        "cli": {"timed_out": False},
    }
    d.update(kw)
    return d


class TaskSetTests(unittest.TestCase):
    def test_tasks_schema_and_required_ids(self):
        errors = R.validate_tasks_data(TASKS_DATA)
        self.assertEqual(errors, [], errors)
        self.assertGreaterEqual(len(TASKS_DATA["tasks"]), 12)
        ids = [t["id"] for t in TASKS_DATA["tasks"]]
        self.assertEqual(len(ids), len(set(ids)))
        for req in R.REQUIRED_TASK_IDS:
            self.assertIn(req, ids)
        self.assertIn("calc_negative", ids)  # extra negative-number / close coverage

    def test_calc_tasks_expected_numbers_and_windows(self):
        expected = {
            "calc_12_34": [46], "calc_25_4_10": [90], "calc_two_results": [56, 19],
            "calc_div": [25], "calc_and_close": [8], "calc_multi_close": [144, 42],
            "calc_negative": [-13],
        }
        for tid, nums in expected.items():
            exp = TASKS_BY_ID[tid]["expect"]
            self.assertEqual(exp["numbers"], nums, tid)
            self.assertEqual(exp["allowed_new_apps"], ["calculator"], tid)
        for tid in ("calc_12_34", "calc_25_4_10", "calc_two_results", "calc_div"):
            self.assertEqual(TASKS_BY_ID[tid]["expect"]["windows_after"]["calculator"], "present", tid)
            self.assertIsNotNone(TASKS_BY_ID[tid]["expect"]["calc_display"], tid)
        for tid in ("calc_and_close", "calc_multi_close", "calc_negative"):
            self.assertEqual(TASKS_BY_ID[tid]["expect"]["windows_after"]["calculator"], "absent", tid)
            self.assertIsNone(TASKS_BY_ID[tid]["expect"]["calc_display"], tid)

    def test_file_tasks_paths(self):
        self.assertEqual(TASKS_BY_ID["explorer_py"]["expect"]["files"]["dir"], WORK)
        self.assertEqual(TASKS_BY_ID["list_only_py"]["expect"]["files"]["dir"], WORK)
        self.assertEqual(TASKS_BY_ID["explorer_and_close"]["expect"]["files"]["dir"], WORK)
        self.assertEqual(TASKS_BY_ID["calc_then_explorer"]["expect"]["files"]["dir"], WORK)
        self.assertEqual(TASKS_BY_ID["explorer_nested"]["expect"]["files"]["dir"], SAMPLES)
        self.assertIsNone(TASKS_BY_ID["explorer_nested"]["expect"]["files"]["extensions"])
        self.assertEqual(TASKS_BY_ID["list_only_py"]["expect"]["allowed_new_apps"], [])
        self.assertEqual(TASKS_BY_ID["explorer_py"]["expect"]["windows_after"]["explorer"], "present")
        self.assertEqual(TASKS_BY_ID["explorer_and_close"]["expect"]["windows_after"]["explorer"], "absent")
        self.assertEqual(TASKS_BY_ID["calc_then_explorer"]["expect"]["allowed_new_apps"], ["calculator", "explorer"])

    def test_get_foreground_task_fixture(self):
        t = TASKS_BY_ID["get_foreground"]
        self.assertTrue(t["expect"]["foreground"])
        self.assertEqual(t["expect"]["allowed_new_apps"], [])
        self.assertEqual(t["fixture"]["type"], "explorer")
        self.assertEqual(t["fixture"]["path"], SAMPLES)
        self.assertIn("不要操作鼠标键盘", t["instruction"])

    def test_instructions_are_unique_and_chinese(self):
        ins = [t["instruction"] for t in TASKS_DATA["tasks"]]
        self.assertEqual(len(ins), len(set(ins)))
        for t in TASKS_DATA["tasks"]:
            self.assertTrue(any("\u4e00" <= ch <= "\u9fff" for ch in t["instruction"]), t["id"])
            self.assertIn("不要修改" if t["category"] in ("files", "mixed") else "", t["instruction"]) if t["category"] in ("files", "mixed") else None

    def test_select_tasks(self):
        all_ids = [t["id"] for t in TASKS_DATA["tasks"]]
        self.assertEqual([t["id"] for t in R.select_tasks(TASKS_DATA["tasks"], "all")], all_ids)
        self.assertEqual([t["id"] for t in R.select_tasks(TASKS_DATA["tasks"], "*")], all_ids)
        picked = R.select_tasks(TASKS_DATA["tasks"], "calc_12_34,explorer_py,calc_12_34")
        self.assertEqual([t["id"] for t in picked], ["calc_12_34", "explorer_py"])
        with self.assertRaises(ValueError):
            R.select_tasks(TASKS_DATA["tasks"], "calc_12_34,nope")

    def test_resolve_models(self):
        self.assertEqual(R.resolve_models({"model": "qwen3.8-max", "models": None}), ["qwen3.8-max"])
        self.assertEqual(R.resolve_models({"model": None, "models": "a,b"}), ["a", "b"])
        self.assertEqual(R.resolve_models({"model": "a", "models": "a,b, a"}), ["a", "b"])
        self.assertEqual(R.resolve_models({"model": None, "models": None}), ["qwen3.8-max"])
        self.assertEqual(R.resolve_models("m1;m2,m1"), ["m1", "m2"])

    def test_build_cli_cmd(self):
        cmd = R.build_cli_cmd("py.exe", "任务 文本", "qwen3.8-max", r"D:\t\dir")
        self.assertEqual(cmd[:3], ["py.exe", "-m", "luozi_v2.cli"])
        self.assertIn("--task", cmd)
        self.assertEqual(cmd[cmd.index("--task") + 1], "任务 文本")
        self.assertEqual(cmd[cmd.index("--model") + 1], "qwen3.8-max")
        self.assertEqual(cmd[cmd.index("--trace-dir") + 1], r"D:\t\dir")
        self.assertIn("--json", cmd)

    def test_validate_tasks_data_catches_schema_errors(self):
        bad = copy.deepcopy(TASKS_DATA)
        bad["tasks"] = bad["tasks"][:3]
        errs = R.validate_tasks_data(bad)
        self.assertTrue(any("任务数" in e for e in errs))
        self.assertTrue(any("缺少必需任务 id" in e for e in errs))
        bad2 = copy.deepcopy(TASKS_DATA)
        bad2["tasks"][0]["expect"]["allowed_new_apps"] = ["wechat"]
        self.assertTrue(any("allowed_new_apps" in e for e in R.validate_tasks_data(bad2)))
        bad3 = copy.deepcopy(TASKS_DATA)
        bad3["tasks"][0]["id"] = bad3["tasks"][1]["id"]
        self.assertTrue(any("重复" in e for e in R.validate_tasks_data(bad3)))

    def test_leftover_hwnds_helper(self):
        after = BASELINE + [CALC_WIN, EXPLORER_WIN, WECHAT_WIN, win(970, "Windows 输入体验", "ime", pid=77)]
        left = R._leftover_hwnds(after, BASELINE, fixture_hwnds=[700])
        self.assertIn(WECHAT_WIN["hwnd"], left)
        self.assertIn(CALC_WIN["hwnd"], left)
        self.assertNotIn(DSH["hwnd"], left)
        self.assertNotIn(970, left)


class SummaryAndReportTests(unittest.TestCase):
    def _runs(self):
        return [
            fake_run("m1", "calc_12_34", True, elapsed_s=4.0, steps=2),
            fake_run("m1", "explorer_py", False, elapsed_s=6.0, steps=4,
                     failure_codes=["missing_files"], failures=[{"code": "missing_files", "message": "漏文件"}],
                     unexpected_windows=[{"app": "other", "title": "微信"}]),
            fake_run("m2", "calc_12_34", True, elapsed_s=8.0, steps=3),
            fake_run("m2", "explorer_py", True, elapsed_s=10.0, steps=3),
        ]

    def test_compute_summary(self):
        runs = self._runs()
        s = R.compute_summary(runs)
        self.assertEqual(s["runs"], 4)
        self.assertEqual(s["passed"], 3)
        self.assertEqual(s["failed"], 1)
        self.assertEqual(s["success_rate"], 0.75)
        self.assertEqual(s["avg_elapsed_s"], 7.0)
        self.assertEqual(s["median_elapsed_s"], 7.0)
        self.assertEqual(s["avg_steps"], 3.0)
        self.assertEqual(s["unexpected_app_runs"], 1)
        self.assertEqual(s["unexpected_windows_total"], 1)
        self.assertEqual(s["file_changed_runs"], 0)
        self.assertEqual(s["timeouts"], 0)
        self.assertEqual(s["baseline_violation_runs"], 0)
        self.assertEqual(s["failure_code_counts"], {"missing_files": 1})
        self.assertEqual(s["by_model"]["m1"]["runs"], 2)
        self.assertEqual(s["by_model"]["m1"]["passed"], 1)
        self.assertEqual(s["by_model"]["m2"]["success_rate"], 1.0)
        self.assertEqual(s["by_task"]["explorer_py"]["passed"], 1)

    def test_summary_counts_file_changes_and_trace_unexpected(self):
        runs = [
            fake_run("m1", "explorer_py", False, file_changed=True,
                     failure_codes=["protected_files_changed"]),
            fake_run("m1", "calc_12_34", False,
                     failure_codes=["unexpected_app_tool"],
                     unexpected_app_tool_calls=[{"code": "unexpected_app_tool"}]),
            fake_run("m1", "calc_div", False, baseline_violation=True,
                     failure_codes=["baseline_window_lost"]),
            fake_run("m1", "list_only_py", False, failure_codes=["timeout"],
                     cli={"timed_out": True}, cli_success=None),
        ]
        s = R.compute_summary(runs)
        self.assertEqual(s["file_changed_runs"], 1)
        self.assertEqual(s["unexpected_app_runs"], 1)       # trace-only unexpected tool
        self.assertEqual(s["baseline_violation_runs"], 1)
        self.assertEqual(s["timeouts"], 1)
        self.assertEqual(s["cli_failures"], 1)
        self.assertEqual(s["safety_failure_runs"], 2)

    def test_build_report_and_renderers(self):
        runs = self._runs()
        report = R.build_report(
            models=["m1", "m2"],
            task_ids=["calc_12_34", "explorer_py"],
            runs=runs,
            baseline={"captured_at": "t0", "windows": BASELINE},
            config={"timeout_s": 120, "repeats": 1, "python": "py", "v2_dir": "v2"},
            timestamp="20261218-150000",
            started_at="s", finished_at="f",
            final_cleanup={"ok": True, "closed": [], "residual": []},
            final_baseline_check={"ok": True, "failures": [], "warnings": []},
            notes=["note-a"],
        )
        self.assertEqual(report["schema"], "luozi-v2-eval-report/1")
        self.assertEqual(report["models"], ["m1", "m2"])
        self.assertEqual(len(report["runs"]), 4)
        self.assertEqual(report["summary"]["passed"], 3)
        self.assertEqual(report["baseline"]["windows"][0]["app"], "other")
        protected_hwnds = [w["hwnd"] for w in report["baseline"]["protected_user_windows"]]
        self.assertIn(DSH["hwnd"], protected_hwnds)
        self.assertIn(NOTEPAD["hwnd"], protected_hwnds)
        self.assertNotIn(SHELL["hwnd"], protected_hwnds)
        self.assertNotIn(IME["hwnd"], protected_hwnds)

        console = R.render_console(report)
        for needle in ("Luozi v2 评测报告", "m1", "m2", "calc_12_34", "explorer_py",
                       "成功", "误开应用", "missing_files", "FAIL", "PASS"):
            self.assertIn(needle, console)
        self.assertIn("3/4", console)

        md = R.render_markdown(report)
        for needle in ("# Luozi v2 评测报告", "## 汇总", "## 按任务对比", "## 失败明细",
                       "成功率", "误开应用", "文件改动", "m1", "m2", "explorer_py",
                       "missing_files", "note-a"):
            self.assertIn(needle, md)
        self.assertIn("75.0%", md)

    def test_render_empty_or_partial_report_safe(self):
        report = R.build_report(models=[], task_ids=[], runs=[], baseline={}, config={}, timestamp="t")
        self.assertEqual(report["summary"]["runs"], 0)
        self.assertIn("Luozi v2 评测报告", R.render_console(report))
        self.assertIn("# Luozi v2 评测报告", R.render_markdown(report))

    def test_harness_error_run_shape(self):
        rec = R._harness_error_run({"id": "calc_12_34", "category": "calculator"}, "m1", 1, RuntimeError("boom"))
        self.assertFalse(rec["success"])
        self.assertIn("harness_error", rec["failure_codes"])
        self.assertIn("boom", rec["error"])
        self.assertEqual(rec["model"], "m1")


# ===========================================================================
# 9. real filesystem snapshot helper (temp dir only, never _work)
# ===========================================================================

class SnapshotHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="luozi-v2-eval-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_snapshot_dir_is_readonly_and_detects_changes(self):
        sub = self.tmp / "sub"
        sub.mkdir()
        (self.tmp / "a.py").write_text("print('a')\n", encoding="utf-8")
        (sub / "b.txt").write_text("hello", encoding="utf-8")
        s1 = R.snapshot_dir(self.tmp)
        self.assertTrue(s1["ok"])
        self.assertEqual(s1["count"], 3)  # a.py + sub(dir) + sub/b.txt
        self.assertEqual(s1["file_count"], 2)
        self.assertTrue(any(e["path"] == "a.py" and e["sha256"] for e in s1["entries"]))
        self.assertTrue(any(e["path"] == "sub/b.txt" for e in s1["entries"]))
        s2 = R.snapshot_dir(self.tmp)
        self.assertFalse(V.diff_dir_entries(s1["entries"], s2["entries"])["changed"])
        # read-only snapshot must not alter file mtimes
        self.assertEqual({e["path"]: e["mtime_ns"] for e in s1["entries"]}, {e["path"]: e["mtime_ns"] for e in s2["entries"]})

        (self.tmp / "a.py").write_text("print('changed')\n", encoding="utf-8")
        s3 = R.snapshot_dir(self.tmp)
        d = V.diff_dir_entries(s1["entries"], s3["entries"])
        self.assertTrue(d["changed"])
        self.assertIn("a.py", d["modified"])

        (self.tmp / "new.py").write_text("x", encoding="utf-8")
        (sub / "b.txt").unlink()
        s4 = R.snapshot_dir(self.tmp)
        d2 = V.diff_dir_entries(s1["entries"], s4["entries"])
        self.assertIn("new.py", d2["added"])
        self.assertIn("sub/b.txt", d2["removed"])

    def test_snapshot_missing_dir(self):
        s = R.snapshot_dir(self.tmp / "does-not-exist")
        self.assertFalse(s["ok"])
        self.assertIsNotNone(s["error"])
        self.assertEqual(s["entries"], [])

    def test_snapshot_top_level_listing_matches_validator(self):
        (self.tmp / "one.py").write_text("1", encoding="utf-8")
        (self.tmp / "two.txt").write_text("2", encoding="utf-8")
        (self.tmp / "sub").mkdir()
        (self.tmp / "sub" / "three.py").write_text("3", encoding="utf-8")
        s = R.snapshot_dir(self.tmp)
        self.assertEqual(V.list_dir_files(s["entries"], [".py"]), ["one.py"])
        self.assertEqual(V.list_dir_files(s["entries"], None), ["one.py", "two.txt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
