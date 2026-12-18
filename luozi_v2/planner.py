"""Planner prompt + protocol for Luozi v2.

The planner is a strong chat/VLM model that chooses ONE structured tool per
turn. It never clicks pixels itself; deterministic tools execute and return
verified state. This is the main architectural difference from v1, where a
low-latency realtime voice model directly drove screenshot clicks.
"""

from __future__ import annotations

import json
from typing import Any

from .llm import DEFAULT_MODEL, LLMClient, LLMError


class PlannerError(RuntimeError):
    pass


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_state",
        "args": {},
        "desc": "只读查看当前前台窗口、所有可见窗口标题和前台窗口 UIA 文本；不改变桌面。",
    },
    {
        "name": "list_windows",
        "args": {},
        "desc": "只读列出当前可见窗口。",
    },
    {
        "name": "open_app",
        "args": {"app": "计算器|文件资源管理器|微信（或常见别名/可执行名）"},
        "desc": "确定性启动/聚焦应用并验证前台窗口；返回窗口标题与 hwnd。",
    },
    {
        "name": "close_app",
        "args": {"app": "计算器|文件资源管理器|微信", "owned_only": "可选 bool", "force": "可选 bool"},
        "desc": "确定性关闭应用的窗口并验证关闭。资源管理器默认只关闭本次任务打开的窗口；计算器/微信默认关闭该应用窗口。不要用它关闭记事本/DSH 等用户应用。",
    },
    {
        "name": "calculator_compute",
        "args": {"expression": "25*4-10", "keep_open": "可选 bool，默认 true"},
        "desc": "在真实 Windows 计算器中输入表达式并读取 UIA 显示结果，内部校验显示值==期望值；支持多次连续调用（会自动清空上一次）。表达式只用数字、+ - * / ( ) 和小数点。",
    },
    {
        "name": "explorer_list",
        "args": {"path": "绝对路径", "extension": "可选，如 .py；null 表示所有文件", "open": "可选 bool，默认 true"},
        "desc": "打开文件资源管理器到指定目录（open=true）并用文件系统精确列出文件，同时按 UIA 核对；返回 files 列表。不修改文件。",
    },
    {
        "name": "list_files",
        "args": {"path": "绝对路径", "extension": "可选，如 .py；null 表示所有文件"},
        "desc": "只读列出目录文件，不打开任何窗口。任务明确说“不打开窗口/不要打开应用”时用它。",
    },
    {
        "name": "read_window",
        "args": {"target": "可选 null=前台，或窗口标题关键字"},
        "desc": "读取窗口 UIA 文本（只读）。",
    },
    {
        "name": "uia_find",
        "args": {"name": "控件名(子串)", "control_type": "可选 Button/Edit/ListItem 等", "window": "可选标题", "exact": "可选 bool"},
        "desc": "在 UIA 树中查找控件，返回匹配项；用于非计算器/资源管理器的普通应用。",
    },
    {
        "name": "uia_click",
        "args": {"name": "控件名(子串)", "control_type": "可选", "window": "可选", "exact": "可选"},
        "desc": "点击/调用匹配的 UIA 控件（优先于坐标点击）。",
    },
    {
        "name": "uia_set_text",
        "args": {"name": "控件名", "text": "文本", "control_type": "可选 Edit", "window": "可选"},
        "desc": "给 UIA 输入控件设置文本（若控件不支持 ValuePattern 会报错，可改用 click+type_text）。",
    },
    {
        "name": "press_keys",
        "args": {"keys": "enter|escape|ctrl+l|alt+tab 等"},
        "desc": "向当前前台窗口发送按键；通用兜底，优先用上面的确定性工具。",
    },
    {
        "name": "type_text",
        "args": {"text": "要输入的文本"},
        "desc": "向当前前台输入文本；通用兜底。",
    },
]

SPECIAL_TOOLS: list[dict[str, Any]] = [
    {
        "name": "finish",
        "args": {"success": True, "answer": "给用户的最终中文回答，必须包含所有请求结果"},
        "desc": "只有在工具已验证完成或无需操作时调用；success=true 时 answer 必须完整准确，不能编造。",
    },
    {
        "name": "ask_user",
        "args": {"question": "需要用户补充的问题"},
        "desc": "信息不足或无法安全继续时向用户提问并结束本轮。",
    },
]


def build_system_prompt() -> str:
    tool_lines = []
    for spec in TOOL_SPECS + SPECIAL_TOOLS:
        tool_lines.append(
            f"- {spec['name']}({json.dumps(spec['args'], ensure_ascii=False)}): {spec['desc']}"
        )
    return (
        "你是落子 Luozi v2 的任务规划器。你只负责决定“下一步调用哪个结构化工具”，"
        "由确定性工具层真实操作 Windows，并把结果返回给你。你绝不自己猜测屏幕坐标、"
        "不直接点击像素、不凭想象回答文件/计算结果。\n\n"
        "可用工具（每次只能选一个；args 必须是 JSON 对象）：\n" + "\n".join(tool_lines) + "\n\n"
        "工作规则：\n"
        "1. 必须用工具获取事实：计算题用 calculator_compute（不要在脑子里算，也不要只靠计算器结果编造表达式）；"
        "任务要求“打开资源管理器并进入目录/列出文件”用 explorer_list；明确“不打开任何窗口/不打开应用”时用 list_files；"
        "打开应用用 open_app；关闭计算器/资源管理器/微信用 close_app；问当前前台用 get_state/read_window。\n"
        "2. 全角 × ÷ − 等要转成 ASCII 的 * / -；多步计算分多次调用 calculator_compute（每次一个表达式），"
        "每次的结果都以工具返回的 verified/display 为准。\n"
        "3. 一个工具结果返回后，你会看到最新观察。若 ok=false 或 verified=false，先阅读 error 再修正/换工具；"
        "不要原样重复失败步骤，不要虚报成功。\n"
        "4. 只有确认任务完成才调用 finish，且 success=true 的 answer 必须包含用户要求的全部结果；"
        "文件列表必须逐字使用工具返回的 files 里的真实文件名，按行列出，不要添加不存在的文件，不要省略文件。\n"
        "5. 如果任务不需要操作（纯问答/闲聊）可直接 finish；如果信息不足或无法安全继续，调用 ask_user。\n"
        "6. 不要操作用户的记事本草稿或其它无关应用；只执行任务需要的动作。"
        "做“关闭资源管理器”时默认只关闭本任务打开的窗口（close_app owned_only=true）。\n"
        "7. 不要输出解释性正文。你的整条回复必须是一个合法 JSON 对象，格式：\n"
        '{"thought":"一句简短中文思考（不展示给用户）","tool":"工具名","args":{...},"done":false}\n'
        "调用 finish 时："
        '{"thought":"...","tool":"finish","args":{"success":true,"answer":"最终中文回答"},"done":true}\n'
        "调用 ask_user 时："
        '{"thought":"...","tool":"ask_user","args":{"question":"..."},"done":true}\n'
        "注意：JSON 字符串内换行用 \\n 转义；不要 markdown 代码块。"
    )


def _short_windows(windows: Any, limit: int = 18) -> list[str]:
    out: list[str] = []
    if not isinstance(windows, list):
        return out
    for w in windows:
        if not isinstance(w, dict):
            continue
        title = str(w.get("title") or "").strip()
        if not title:
            continue
        out.append(title[:90])
        if len(out) >= limit:
            break
    return out


def format_observation(obs: Any, *, max_uia: int = 2400) -> str:
    """Turn ToolBox.observe() output into a compact text block for the planner."""
    if not isinstance(obs, dict):
        return "（无观察）"
    fg = obs.get("foreground") if isinstance(obs.get("foreground"), dict) else {}
    title = str(fg.get("title") or obs.get("foregroundTitle") or obs.get("foreground_title") or "").strip()
    hwnd = fg.get("hwnd") or fg.get("handle") or obs.get("foregroundHwnd") or ""
    wins = _short_windows(obs.get("windows"))
    uia = obs.get("uia")
    if uia is None:
        uia = obs.get("foreground_text") or obs.get("foregroundText") or obs.get("text") or ""
    uia = str(uia or "").strip()
    if len(uia) > max_uia:
        uia = uia[:max_uia] + "…（截断）"
    lines = [f"前台窗口：{title or '（未知）'}" + (f" (hwnd={hwnd})" if hwnd != "" else "")]
    if wins:
        lines.append("可见窗口：" + "；".join(wins))
    if uia:
        lines.append("前台窗口 UIA 文本：\n" + uia)
    else:
        lines.append("前台窗口 UIA 文本：（为空/不可用）")
    return "\n".join(lines)


def _summarize_result(result: Any, max_chars: int = 3200) -> str:
    if not isinstance(result, dict):
        return str(result)[:max_chars]
    safe = {
        "ok": result.get("ok"),
        "verified": result.get("verified"),
        "summary": result.get("summary"),
        "error": result.get("error"),
        "data": result.get("data"),
    }
    try:
        text = json.dumps(safe, ensure_ascii=False)
    except Exception:
        text = str(safe)
    if len(text) > max_chars:
        text = text[:max_chars] + "…（截断）"
    return text


def build_messages(task: str, initial_observation: Any, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": build_system_prompt()},
        {
            "role": "user",
            "content": "【用户任务】\n" + task + "\n\n【初始观察】\n" + format_observation(initial_observation)
            + "\n\n请输出下一步 JSON。",
        },
    ]
    for item in history:
        if item.get("kind") == "assistant":
            messages.append({"role": "assistant", "content": str(item.get("content") or "")[:2000]})
            continue
        if item.get("kind") == "tool":
            messages.append(
                {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "thought": item.get("thought") or "",
                            "tool": item.get("tool"),
                            "args": item.get("args") or {},
                            "done": False,
                        },
                        ensure_ascii=False,
                    ),
                }
            )
            messages.append(
                {
                    "role": "user",
                    "content": "【上一步工具结果】\n工具：" + str(item.get("tool"))
                    + "\n参数：" + json.dumps(item.get("args") or {}, ensure_ascii=False)[:800]
                    + "\n返回（`ok` 与 `verified` 是确定性的；data.files 等是真实结果）：\n"
                    + _summarize_result(item.get("result"))
                    + "\n\n【最新观察】\n" + format_observation(item.get("observation"))
                    + "\n\n请继续：输出下一步 JSON（完成后调用 finish）。",
                }
            )
            continue
        if item.get("kind") == "planner_error":
            messages.append({"role": "assistant", "content": str(item.get("content") or "")[:800]})
            messages.append({"role": "user", "content": "系统校验：" + str(item.get("error") or "输出无效") + "。请只输出合法 JSON，选择可用工具。"})
            continue
        if item.get("kind") == "finish_rejected":
            messages.append({"role": "assistant", "content": str(item.get("content") or "")[:800]})
            messages.append({"role": "user", "content": "系统校验：" + str(item.get("error") or "尚未有工具证据，不能 finish(success=true)。请先调用合适工具获取真实验证，再 finish。")})
            continue
    return messages


def parse_decision(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise PlannerError("输出必须是 JSON 对象")
    tool = str(obj.get("tool") or "").strip()
    aliases = {
        "finish_task": "finish",
        "done": "finish",
        "final_answer": "finish",
        "calculator": "calculator_compute",
        "calc": "calculator_compute",
        "explorer": "explorer_list",
        "list_dir": "list_files",
        "list_directory": "list_files",
        "open": "open_app",
        "close": "close_app",
    }
    tool = aliases.get(tool.lower(), tool)
    allowed = {spec["name"] for spec in TOOL_SPECS + SPECIAL_TOOLS}
    if tool not in allowed:
        raise PlannerError(f"未知工具 {tool!r}；可用工具：" + ", ".join(sorted(allowed)))
    args = obj.get("args")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise PlannerError("args 必须是 JSON 对象")
    thought = str(obj.get("thought") or "").strip()
    return {
        "thought": thought[:600],
        "tool": tool,
        "args": args,
        "done": bool(obj.get("done", tool in {"finish", "ask_user"})),
        "raw": obj,
    }


class Planner:
    def __init__(self, client: LLMClient | None = None, *, model: str | None = None, max_tokens: int = 1400, timeout: float = 90.0):
        self.client = client or LLMClient(model=model, timeout=timeout)
        self.max_tokens = int(max_tokens)
        self.timeout = float(timeout)
        self.last_latency_ms = 0
        self.last_usage: dict[str, Any] | None = None
        self.last_model = self.client.model if hasattr(self.client, "model") else DEFAULT_MODEL

    def next_action(self, task: str, observation: Any, history: list[dict[str, Any]]) -> dict[str, Any]:
        messages = build_messages(task, observation, history)
        obj, meta = self.client.chat_json(messages, max_tokens=self.max_tokens, timeout=self.timeout)
        self.last_latency_ms = int(meta.get("latency_ms") or 0) if isinstance(meta, dict) else 0
        self.last_usage = meta.get("usage") if isinstance(meta, dict) else None
        try:
            return parse_decision(obj)
        except PlannerError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PlannerError(str(exc)) from exc

    def as_final_answer(self, task: str, observation: Any, history: list[dict[str, Any]], *, max_tokens: int = 1000) -> str:
        """Last-resort: ask the planner for a concise honest summary (no further tools)."""
        messages = build_messages(task, observation, history)
        messages.append(
            {
                "role": "user",
                "content": "已达到最大工具步骤数。请不要再调用工具；只输出纯文本（不要 JSON），根据以上真实工具结果给用户一个简洁、诚实的最终回答；"
                "未能确认的部分要明确说明，不要编造。",
            }
        )
        meta = self.client.chat(messages, max_tokens=max_tokens)
        return str(meta.get("content") or "").strip()
