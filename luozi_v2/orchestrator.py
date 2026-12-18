"""Luozi v2 orchestrator: plan -> deterministic tool -> observe -> verify -> finish.

Compared with v1:
* one strong planner model, called once per structured step (not a realtime
  voice model clicking pixels);
* tools do the real desktop work with Windows APIs / UIA / filesystem and
  return deterministic `ok`/`verified` evidence;
* no LLM ActionCritic/Monitor loops: failures are fed back as tool results to
  the planner; finish requires evidence; bounded steps.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from .llm import LLMError, LLMClient, model_name
from .planner import Planner, PlannerError, format_observation

ACTION_TASK_RE = re.compile(
    r"打开|关闭|计算|列出|进入|告诉|查询|读取|看看|显示|当前|前台|窗口|文件|计算器|资源管理器|目录|文件夹|微信|启动|聚焦|点击|输入|找|"
    r"创建|写入|追加|重命名|删除|填写|勾选|保存|提交|搜索|浏览器|网页|页面|应用|算一下|检查|访问"
)


class Orchestrator:
    def __init__(
        self,
        toolbox: Any,
        planner: Planner | None = None,
        *,
        model: str | None = None,
        max_steps: int = 8,
        trace_dir: str | Path | None = None,
        require_evidence: bool = True,
        on_step: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.toolbox = toolbox
        self.model = model_name(model)
        self.planner = planner or Planner(LLMClient(model=self.model))
        self.max_steps = max(1, int(max_steps))
        self.trace_dir = Path(trace_dir) if trace_dir else None
        self.require_evidence = bool(require_evidence)
        self.on_step = on_step

    # -------------------------------------------------------------- helpers
    @staticmethod
    def _needs_evidence(task: str) -> bool:
        return bool(ACTION_TASK_RE.search(str(task or "")))

    def _observe(self, max_chars: int = 2400) -> dict[str, Any]:
        try:
            obs = self.toolbox.observe(max_chars=max_chars)
            return obs if isinstance(obs, dict) else {"uia": str(obs or "")}
        except Exception as exc:  # noqa: BLE001
            return {"foreground": {"title": "", "hwnd": ""}, "windows": [], "uia": "", "observe_error": f"{type(exc).__name__}: {exc}"}

    def _write_trace(self, payload: dict[str, Any]) -> str | None:
        if self.trace_dir is None:
            return None
        try:
            self.trace_dir.mkdir(parents=True, exist_ok=True)
            ts = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            slug = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "-", str(payload.get("task") or "task"))[:28].strip("-") or "task"
            path = self.trace_dir / f"trace-{ts}-{slug}.json"
            n = 1
            while path.exists():
                path = self.trace_dir / f"trace-{ts}-{slug}-{n}.json"
                n += 1
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            return str(path)
        except Exception:
            return None

    def _emit_step(self, entry: dict[str, Any]) -> None:
        if self.on_step is not None:
            try:
                self.on_step(entry)
            except Exception:
                pass

    # ----------------------------------------------------------------- run
    def run(self, task: str, *, prior_turns: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        task = str(task or "").strip()
        prior_turns = prior_turns or []
        started = time.monotonic()
        history: list[dict[str, Any]] = []
        trace_steps: list[dict[str, Any]] = []
        tool_count = 0
        turn_count = 0
        evidence: list[str] = []
        finish_rejections = 0
        parse_errors = 0
        final_success = False
        final_answer = ""
        error: str | None = None
        need_user = False

        if not task:
            return {"success": False, "answer": "", "steps": 0, "elapsed_s": 0.0, "trace": None, "error": "任务为空"}

        initial_obs = self._observe()
        def _latest_obs() -> dict[str, Any]:
            for item in reversed(history):
                ob = item.get("observation")
                if isinstance(ob, dict):
                    return ob
            return initial_obs

        for turn in range(1, self.max_steps + 1):
            turn_count = turn
            turn_started = time.monotonic()
            try:
                decision = self.planner.next_action(task, _latest_obs(), history, prior_turns=prior_turns)
            except (PlannerError, LLMError) as exc:
                parse_errors += 1
                error = f"规划输出无效：{exc}"
                history.append({"kind": "planner_error", "content": "", "error": str(exc)[:400], "observation": _latest_obs()})
                trace_steps.append({"turn": turn, "kind": "planner_error", "error": str(exc)[:500], "elapsed_s": round(time.monotonic() - turn_started, 2)})
                self._emit_step({"turn": turn, "kind": "planner_error", "error": str(exc)[:200]})
                if parse_errors >= 2:
                    break
                continue
            except Exception as exc:  # noqa: BLE001
                error = f"规划调用失败：{type(exc).__name__}: {exc}"
                trace_steps.append({"turn": turn, "kind": "error", "error": error[:500], "elapsed_s": round(time.monotonic() - turn_started, 2)})
                break

            tool = decision["tool"]
            args = decision["args"]
            thought = decision.get("thought") or ""
            raw_content = json.dumps(decision.get("raw") or {"tool": tool, "args": args, "thought": thought}, ensure_ascii=False)

            if tool == "finish":
                answer = str(args.get("answer") or "").strip()
                success = bool(args.get("success", True))
                if success and not answer:
                    history.append({"kind": "finish_rejected", "content": raw_content, "error": "finish(success=true) 缺少 answer，请给出完整最终回答。", "observation": _latest_obs()})
                    finish_rejections += 1
                    trace_steps.append({"turn": turn, "kind": "finish_rejected", "thought": thought, "error": "missing answer", "elapsed_s": round(time.monotonic() - turn_started, 2)})
                    self._emit_step({"turn": turn, "kind": "finish_rejected", "error": "missing answer"})
                    if finish_rejections >= 2:
                        break
                    continue
                if success and self.require_evidence and self._needs_evidence(task) and not evidence:
                    history.append(
                        {
                            "kind": "finish_rejected",
                            "content": raw_content,
                            "error": "尚未调用任何成功工具，不能用 finish(success=true) 声称完成；请先使用合适的工具获取真实验证。",
                            "observation": _latest_obs(),
                        }
                    )
                    finish_rejections += 1
                    trace_steps.append({"turn": turn, "kind": "finish_rejected", "thought": thought, "error": "no tool evidence", "elapsed_s": round(time.monotonic() - turn_started, 2)})
                    self._emit_step({"turn": turn, "kind": "finish_rejected", "error": "no tool evidence"})
                    if finish_rejections >= 2:
                        break
                    continue
                final_success = success
                final_answer = answer or ("任务未完成。" if not success else "")
                error = None if success else None
                trace_steps.append({
                    "turn": turn, "kind": "finish", "thought": thought, "success": success, "answer": final_answer,
                    "planner_latency_ms": getattr(self.planner, "last_latency_ms", 0), "elapsed_s": round(time.monotonic() - turn_started, 2),
                })
                self._emit_step({"turn": turn, "kind": "finish", "success": success, "answer": final_answer[:120]})
                break

            if tool == "ask_user":
                question = str(args.get("question") or "需要你补充信息后才能继续。").strip()
                final_success = False
                final_answer = question
                need_user = True
                trace_steps.append({"turn": turn, "kind": "ask_user", "thought": thought, "question": question, "elapsed_s": round(time.monotonic() - turn_started, 2)})
                self._emit_step({"turn": turn, "kind": "ask_user", "question": question[:160]})
                break

            # ---- execute one deterministic tool
            tool_count += 1
            try:
                result = self.toolbox.execute(tool, args)
                if not isinstance(result, dict):
                    result = {"ok": False, "verified": False, "summary": str(result), "data": {}, "error": "tool returned non-dict"}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "verified": False, "summary": "", "data": {}, "error": f"{type(exc).__name__}: {exc}"}
            ok = bool(result.get("ok"))
            verified = bool(result.get("verified"))
            if ok and tool not in {"get_state", "list_windows"}:
                evidence.append(tool)
            elif ok and tool in {"get_state", "list_windows"}:
                evidence.append(tool)
            obs = self._observe()
            history.append({"kind": "tool", "thought": thought, "tool": tool, "args": args, "result": result, "observation": obs})
            step_entry = {
                "turn": turn, "kind": "tool", "thought": thought, "tool": tool, "args": args,
                "result": result, "verified": verified, "elapsed_s": round(time.monotonic() - turn_started, 2),
                "planner_latency_ms": getattr(self.planner, "last_latency_ms", 0),
                "observation_excerpt": format_observation(obs, max_uia=1000),
            }
            trace_steps.append(step_entry)
            self._emit_step({"turn": turn, "kind": "tool", "tool": tool, "ok": ok, "verified": verified, "summary": str(result.get("summary") or "")[:140], "elapsed_s": step_entry["elapsed_s"]})
            if self.on_step is not None:
                pass
        else:
            # loop exhausted without finish/ask_user
            error = f"达到最大步骤数（{self.max_steps}）仍未完成任务"

        if not final_success and not final_answer and error and tool_count >= 0 and not need_user:
            # Honest fallback summary via the planner (no further tool calls).
            try:
                fallback = self.planner.as_final_answer(task, _latest_obs(), history, prior_turns=prior_turns)
                if fallback:
                    final_answer = fallback
            except Exception:
                pass
            if not final_answer:
                final_answer = "任务未能完成：" + (error or "未得到最终结果")

        elapsed = round(time.monotonic() - started, 2)
        trace_payload = {
            "v2": True,
            "task": task,
            "model": self.model,
            "planner_model": getattr(self.planner, "last_model", self.model),
            "started": _dt.datetime.now().isoformat(timespec="seconds"),
            "elapsed_s": elapsed,
            "success": final_success,
            "answer": final_answer,
            "error": error,
            "need_user": need_user,
            "steps": tool_count,
            "turns": turn_count,
            "trace": trace_steps,
            "history_evidence": list(evidence),
            "prior_turns": prior_turns,
        }
        trace_path = self._write_trace(trace_payload)
        return {
            "success": final_success,
            "answer": final_answer,
            "steps": tool_count,
            "turns": turn_count,
            "elapsed_s": elapsed,
            "trace": trace_path,
            "error": error,
            "model": self.model,
            "need_user": need_user,
        }

    # ------------------------------------------------------ multi-turn session
    def run_conversation(self, turns: list[str], *, max_turns: int = 8) -> dict[str, Any]:
        """Run multiple user turns sequentially in one process/session.

        Tool state (open calculator/Explorer/browser/files) persists; the
        planner receives a compact summary of prior turns so follow-ups like
        "再算一次" / "关闭它" work without repeating the original instruction.
        Each turn still has its own bounded plan/tool loop and finish evidence.
        """
        turns = [str(t or "").strip() for t in (turns or []) if str(t or "").strip()]
        started = time.monotonic()
        prior: list[dict[str, Any]] = []
        turn_results: list[dict[str, Any]] = []
        all_ok = bool(turns)
        error: str | None = None
        for i, turn in enumerate(turns[:max_turns], 1):
            res = self.run(turn, prior_turns=list(prior))
            tools: list[str] = []
            # Collect tool names from the per-turn trace written by run().
            try:
                if res.get("trace"):
                    td = json.loads(Path(res["trace"]).read_text(encoding="utf-8"))
                    tools = [str(s.get("tool")) for s in td.get("trace", []) if s.get("kind") == "tool"]
            except Exception:
                pass
            tr = {
                "turn": i,
                "task": turn,
                "success": bool(res.get("success")),
                "answer": str(res.get("answer") or ""),
                "steps": int(res.get("steps") or 0),
                "elapsed_s": float(res.get("elapsed_s") or 0.0),
                "error": res.get("error"),
                "need_user": bool(res.get("need_user")),
                "trace": res.get("trace"),
                "tools": tools,
            }
            turn_results.append(tr)
            prior.append({"task": turn, "answer": tr["answer"], "success": tr["success"], "tools": tools})
            if not tr["success"]:
                all_ok = False
                error = res.get("error") or ("第 %d 轮未完成" % i)
                break
        elapsed = round(time.monotonic() - started, 2)
        answer = "\n".join(f"（第{t['turn']}轮）{t['answer']}" for t in turn_results if t.get("answer"))
        session_trace = None
        if self.trace_dir is not None:
            payload = {
                "v2": True, "kind": "conversation", "turns_input": turns, "model": self.model,
                "elapsed_s": elapsed, "success": all_ok, "error": error, "turn_results": turn_results,
                "started": _dt.datetime.now().isoformat(timespec="seconds"),
            }
            try:
                td = Path(self.trace_dir); td.mkdir(parents=True, exist_ok=True)
                ts = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
                p = td / f"session-{ts}.json"
                n = 1
                while p.exists():
                    p = td / f"session-{ts}-{n}.json"; n += 1
                p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                session_trace = str(p)
            except Exception:
                session_trace = None
        return {
            "success": all_ok,
            "answer": answer,
            "steps": int(sum(t.get("steps", 0) for t in turn_results)),
            "turns": len(turn_results),
            "turn_results": turn_results,
            "elapsed_s": elapsed,
            "trace": session_trace or (turn_results[-1].get("trace") if turn_results else None),
            "error": error,
            "model": self.model,
            "need_user": any(t.get("need_user") for t in turn_results),
        }
