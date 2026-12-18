"""Offline tests for the Luozi v2 planner protocol and orchestrator."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from luozi_v2.llm import LLMError, extract_json_object
from luozi_v2.orchestrator import Orchestrator
from luozi_v2.planner import PlannerError, build_messages, format_observation, parse_decision


class FakeToolBox:
    def __init__(self, results=None):
        self.calls = []
        self.results = dict(results or {})
        self.closed = False

    def observe(self, *, max_chars=2400):
        return {
            "foreground": {"title": "计算器", "hwnd": 111},
            "windows": [{"title": "计算器"}, {"title": "落子 Luozi"}],
            "uia": "计算器\n表达式为 12 + 34 =\n显示为 46",
        }

    def execute(self, name, args=None):
        self.calls.append((name, dict(args or {})))
        return self.results.get(name, {"ok": True, "verified": True, "summary": f"{name} done", "data": {}, "error": None})


class FakePlanner:
    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.i = 0
        self.last_latency_ms = 1
        self.last_model = "fake"
        self.calls = []

    def next_action(self, task, observation, history, *, prior_turns=None):
        self.calls.append((task, observation, list(history), prior_turns))
        if self.i >= len(self.decisions):
            raise PlannerError("no more fake decisions")
        d = self.decisions[self.i]
        self.i += 1
        if isinstance(d, Exception):
            raise d
        return d

    def as_final_answer(self, task, observation, history, **kw):
        return "未能完成，但已尽力。"


def d(tool, args=None, thought="t"):
    return {"tool": tool, "args": args or {}, "thought": thought, "done": tool in {"finish", "ask_user"}}


class ProtocolTests(unittest.TestCase):
    def test_extract_json_tolerates_fences_and_text(self):
        self.assertEqual(extract_json_object('```json\n{"tool":"finish","args":{}}\n```')["tool"], "finish")
        self.assertEqual(extract_json_object('前文 {"a":1} 后文')["a"], 1)
        with self.assertRaises(LLMError):
            extract_json_object("not json")

    def test_parse_decision_normalizes_aliases_and_validates(self):
        x = parse_decision({"tool": "calc", "args": {"expression": "1+2"}, "thought": "算"})
        self.assertEqual(x["tool"], "calculator_compute")
        self.assertEqual(x["args"], {"expression": "1+2"})
        with self.assertRaises(PlannerError):
            parse_decision({"tool": "nope", "args": {}})
        with self.assertRaises(PlannerError):
            parse_decision({"tool": "finish", "args": []})
        fin = parse_decision({"tool": "finish", "args": {"success": True, "answer": "46"}})
        self.assertTrue(fin["done"])

    def test_format_observation_includes_structured_text(self):
        obs = FakeToolBox().observe()
        text = format_observation(obs)
        self.assertIn("前台窗口：计算器", text)
        self.assertIn("显示为 46", text)
        self.assertIn("可见窗口", text)
        self.assertLessEqual(len(format_observation(obs, max_uia=5)), 500)

    def test_build_messages_has_history_and_tool_evidence(self):
        history = [
            {"kind": "tool", "thought": "算", "tool": "calculator_compute", "args": {"expression": "12+34"},
             "result": {"ok": True, "verified": True, "summary": "显示为 46", "data": {"display": "46"}, "error": None},
             "observation": FakeToolBox().observe()},
        ]
        msgs = build_messages("算 12+34", FakeToolBox().observe(), history)
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(msgs[1]["role"], "user")
        self.assertEqual(msgs[2]["role"], "assistant")
        self.assertIn("calculator_compute", msgs[2]["content"])
        self.assertEqual(msgs[3]["role"], "user")
        self.assertIn("显示为 46", msgs[3]["content"])
        self.assertIn("前台窗口：计算器", msgs[3]["content"])
        self.assertNotIn("sk-", json.dumps(msgs, ensure_ascii=False))


class OrchestratorTests(unittest.TestCase):
    def test_success_requires_tool_evidence_then_finish(self):
        tb = FakeToolBox({"calculator_compute": {"ok": True, "verified": True, "summary": "12+34 显示为 46", "data": {"display": "46", "expected": "46"}, "error": None}})
        pl = FakePlanner([
            d("finish", {"success": True, "answer": "46"}),
            d("calculator_compute", {"expression": "12+34"}),
            d("finish", {"success": True, "answer": "12 + 34 = 46"}),
        ])
        with tempfile.TemporaryDirectory() as td:
            o = Orchestrator(tb, pl, max_steps=6, trace_dir=td)
            r = o.run("打开计算器，计算 12 + 34，把结果告诉我。")
            self.assertTrue(r["success"])
            self.assertEqual(r["answer"], "12 + 34 = 46")
            self.assertEqual(r["steps"], 1)
            self.assertEqual([c[0] for c in tb.calls], ["calculator_compute"])
            self.assertTrue(Path(r["trace"]).exists())
            trace = json.loads(Path(r["trace"]).read_text(encoding="utf-8"))
            self.assertEqual(trace["task"], "打开计算器，计算 12 + 34，把结果告诉我。")
            self.assertTrue(trace["success"])
            self.assertEqual(len(trace["trace"]), 3)  # rejected finish + tool + accepted finish
            self.assertEqual(trace["trace"][1]["tool"], "calculator_compute")
            # the planner must have seen the rejection before calling the tool
            second_call_history = pl.calls[1][2]
            self.assertEqual(second_call_history[-1]["kind"], "finish_rejected")
            # observation survives a rejected finish
            self.assertEqual(second_call_history[-1]["observation"]["foreground"]["title"], "计算器")

    def test_no_evidence_finish_rejected_for_action_task_but_allowed_for_chitchat(self):
        pl = FakePlanner([d("finish", {"success": True, "answer": "你好！"})])
        o = Orchestrator(FakeToolBox(), pl, max_steps=3)
        r = o.run("你好")
        self.assertTrue(r["success"])
        self.assertEqual(r["steps"], 0)

        pl2 = FakePlanner([d("finish", {"success": True, "answer": "90"}), d("finish", {"success": True, "answer": "90"})])
        o2 = Orchestrator(FakeToolBox(), pl2, max_steps=3)
        r2 = o2.run("打开计算器，计算 25*4-10，告诉我结果")
        self.assertFalse(r2["success"])
        self.assertEqual(r2["steps"], 0)

    def test_tool_failure_then_planner_recovers(self):
        tb = FakeToolBox({
            "explorer_list": {"ok": True, "verified": True, "summary": "列出 2 个文件", "data": {"files": ["a.py", "b.py"]}, "error": None},
        })
        pl = FakePlanner([
            d("explorer_list", {"path": "bad", "extension": ".py"}),
            d("explorer_list", {"path": "D:/x", "extension": ".py"}),
            d("finish", {"success": True, "answer": "a.py\nb.py"}),
        ])
        tb.results["explorer_list"] = {"ok": True, "verified": True, "summary": "ok", "data": {"files": ["a.py", "b.py"]}, "error": None}
        o = Orchestrator(tb, pl, max_steps=5)
        r = o.run("打开文件资源管理器，进入 D:/x，告诉我有哪些 .py 文件")
        self.assertTrue(r["success"])
        self.assertEqual(r["steps"], 2)
        self.assertIn("a.py", r["answer"])

    def test_max_steps_returns_honest_failure(self):
        tb = FakeToolBox()
        tb.results["get_state"] = {"ok": True, "verified": True, "summary": "ok", "data": {}, "error": None}
        pl = FakePlanner([d("get_state") for _ in range(5)])
        o = Orchestrator(tb, pl, max_steps=2)
        r = o.run("告诉我当前前台窗口")
        self.assertFalse(r["success"])
        self.assertEqual(r["steps"], 2)
        self.assertTrue(r["error"])
        self.assertIn("未能完成", r["answer"])

    def test_ask_user_returns_question(self):
        pl = FakePlanner([d("ask_user", {"question": "要算哪个表达式？"})])
        o = Orchestrator(FakeToolBox(), pl, max_steps=3)
        r = o.run("帮我算一下")
        self.assertFalse(r["success"])
        self.assertTrue(r["need_user"])
        self.assertEqual(r["answer"], "要算哪个表达式？")

    def test_invalid_decision_is_retried_with_feedback(self):
        pl = FakePlanner([
            PlannerError("未知工具 'bad'"),
            d("get_state"),
            d("finish", {"success": True, "answer": "计算器"}),
        ])
        o = Orchestrator(FakeToolBox(), pl, max_steps=5)
        r = o.run("告诉我当前最前面的应用")
        self.assertTrue(r["success"])
        self.assertEqual(r["steps"], 1)
        self.assertEqual(r["answer"], "计算器")
        self.assertEqual(pl.calls[1][2][-1]["kind"], "planner_error")

    def test_conversation_passes_prior_turns_and_preserves_tool_state(self):
        tb = FakeToolBox({
            "get_state": {"ok": True, "verified": True, "summary": "ok", "data": {}, "error": None},
        })
        # Each turn: tool then finish. The FakePlanner receives prior_turns on later turns.
        pl = FakePlanner([
            d("get_state"), d("finish", {"success": True, "answer": "第一轮结果 46"}),
            d("get_state"), d("finish", {"success": True, "answer": "第二轮结果 56"}),
        ])
        with tempfile.TemporaryDirectory() as td:
            o = Orchestrator(tb, pl, max_steps=4, trace_dir=td)
            r = o.run_conversation(["第一轮：算 12+34", "第二轮：再算 7*8"])
            self.assertTrue(r["success"])
            self.assertEqual(len(r["turn_results"]), 2)
            self.assertIn("46", r["turn_results"][0]["answer"])
            self.assertIn("56", r["turn_results"][1]["answer"])
            self.assertIn("第一轮结果 46", r["answer"])
            # first call of turn 2 must receive prior turn summary
            turn2_call = next(c for c in pl.calls if c[0].startswith("第二轮"))
            self.assertTrue(turn2_call[3])
            self.assertEqual(turn2_call[3][0]["task"], "第一轮：算 12+34")
            self.assertIn("46", turn2_call[3][0]["answer"])
            self.assertTrue(Path(r["trace"]).exists())
            sess = json.loads(Path(r["trace"]).read_text(encoding="utf-8"))
            self.assertEqual(sess["kind"], "conversation")
            self.assertEqual(len(sess["turn_results"]), 2)


if __name__ == "__main__":
    unittest.main()
