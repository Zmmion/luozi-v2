"""CLI entry point for the Luozi v2 prototype.

Usage (from the luozi-v2 directory):
  python -m luozi_v2.cli --task "打开计算器，计算 12+34" --model qwen3.8-max --json

The LAST stdout line is always a JSON object:
  {"success": bool, "answer": str, "steps": int, "elapsed_s": float,
   "trace": path|null, "error": str|null}
Progress (if any) goes to stderr.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Luozi v2 tool-first agent CLI")
    p.add_argument("--task", default="", help="用户任务（中文）")
    p.add_argument("--task-file", default="", help="从 UTF-8 文本文件读取任务")
    p.add_argument("--turns-file", default="", help="多轮会话：JSON 字符串数组（或 {\"turns\":[...]}）；同进程顺序执行")
    p.add_argument("--model", default=None, help="planner 模型，默认 qwen3.8-max（env LUOZI_V2_MODEL）")
    p.add_argument("--max-steps", type=int, default=8, help="最多工具调用步数")
    p.add_argument("--trace-dir", default="", help="trace JSON 输出目录（默认 eval/out/traces）")
    p.add_argument("--json", action="store_true", help="兼容用；最后一行始终输出 JSON")
    p.add_argument("--quiet", action="store_true", help="不打印进度到 stderr")
    p.add_argument("--cleanup", action="store_true", help="任务结束后自动关闭本任务打开的应用/浏览器（默认保留，不自动关闭）")
    p.add_argument("--version", action="store_true", help="显示版本")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.version:
        from . import __version__

        print(__version__)
        return 0
    task = str(args.task or "").strip()
    if not task and args.task_file:
        try:
            task = Path(args.task_file).read_text(encoding="utf-8").strip()
        except Exception as exc:  # noqa: BLE001
            task = ""
            print(f"[v2] 读取任务文件失败: {exc}", file=sys.stderr)
    turns: list[str] = []
    if args.turns_file:
        try:
            raw_turns = json.loads(Path(args.turns_file).read_text(encoding="utf-8-sig"))
            if isinstance(raw_turns, dict):
                raw_turns = raw_turns.get("turns") or []
            if isinstance(raw_turns, list):
                turns = [str(t or "").strip() for t in raw_turns if str(t or "").strip()]
        except Exception as exc:  # noqa: BLE001
            print(f"[v2] 读取多轮任务文件失败: {exc}", file=sys.stderr)
    if not task and not turns:
        print(json.dumps({"success": False, "answer": "", "steps": 0, "elapsed_s": 0.0, "trace": None, "error": "未提供任务（--task 或 --task-file）"}, ensure_ascii=False))
        return 0

    trace_dir = args.trace_dir or str(Path(__file__).resolve().parent.parent / "eval" / "out" / "traces")
    started = __import__("time").monotonic()
    toolbox = None
    try:
        from .llm import LLMClient, load_api_key, model_name
        from .planner import Planner
        from .orchestrator import Orchestrator
        from .tools import ToolBox

        key = load_api_key()
        if not key:
            raise RuntimeError("未配置 DASHSCOPE_API_KEY（环境变量/Windows 用户环境变量/凭据管理器均未找到）")
        model = model_name(args.model)
        client = LLMClient(api_key=key, model=model, timeout=90.0)
        planner = Planner(client=client, model=model)

        def on_step(entry: dict) -> None:
            if args.quiet:
                return
            kind = entry.get("kind")
            if kind == "tool":
                print(f"[v2] turn {entry.get('turn')}: {entry.get('tool')} ok={entry.get('ok')} verified={entry.get('verified')} ({entry.get('elapsed_s')}s) {entry.get('summary')}", file=sys.stderr, flush=True)
            elif kind == "finish":
                print(f"[v2] turn {entry.get('turn')}: finish success={entry.get('success')} {str(entry.get('answer') or '')[:100]}", file=sys.stderr, flush=True)
            elif kind == "ask_user":
                print(f"[v2] turn {entry.get('turn')}: ask_user {str(entry.get('question') or '')[:100]}", file=sys.stderr, flush=True)
            else:
                print(f"[v2] turn {entry.get('turn')}: {kind} {entry.get('error') or entry.get('tool') or ''}", file=sys.stderr, flush=True)

        toolbox = ToolBox(trace_dir=trace_dir, auto_cleanup=bool(args.cleanup))
        orch = Orchestrator(toolbox, planner, model=model, max_steps=args.max_steps, trace_dir=trace_dir, on_step=on_step)
        if turns:
            result = orch.run_conversation(turns)
        else:
            result = orch.run(task)
    except Exception as exc:  # noqa: BLE001
        import traceback

        if not args.quiet:
            traceback.print_exc(file=sys.stderr)
        result = {
            "success": False,
            "answer": "",
            "steps": 0,
            "elapsed_s": round(__import__("time").monotonic() - started, 2),
            "trace": None,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        # Default: KEEP apps open (WeChat/calculator/Explorer/browser) after
        # the task and after this process exits.  Only --cleanup opts into
        # closing windows this process opened; pre-existing user windows are
        # never touched (cleanup closes only owned hwnds).
        if bool(getattr(args, "cleanup", False)) and toolbox is not None:
            try:
                cr = toolbox.cleanup()
                if isinstance(cr, dict) and not cr.get("ok", True):
                    print(f"[v2] cleanup 未完全成功: {cr.get('summary') or cr.get('error')}", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001
                print(f"[v2] cleanup 异常: {type(exc).__name__}: {exc}", file=sys.stderr)
    out = {
        "success": bool(result.get("success")),
        "answer": str(result.get("answer") or ""),
        "steps": int(result.get("steps") or 0),
        "turns": int(result.get("turns") or 0),
        "elapsed_s": float(result.get("elapsed_s") or 0.0),
        "trace": result.get("trace"),
        "error": result.get("error"),
        "model": result.get("model") or model_name(args.model),
        "need_user": bool(result.get("need_user")),
    }
    if turns:
        out["turn_results"] = result.get("turn_results") or []
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
