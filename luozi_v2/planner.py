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
        "args": {"app": "应用名（计算器/文件资源管理器/微信/夸克/任意已安装应用）或 .exe/.lnk 路径"},
        "desc": "打开或聚焦任意应用。计算器/资源管理器/微信走确定性专用路径；其它应用（如夸克）通过开始菜单/桌面快捷方式/App Paths/PATH 解析并启动，等待真实新窗口出现（已支持夸克、Edge 等）。",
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
        "name": "read_text",
        "args": {"path": "沙盒内绝对路径", "max_chars": "可选"},
        "desc": "读取沙盒 `D:\\APP\\deepseek\\许愿池\\luozi-v2\\_sandbox` 内的文本/CSV/MD 文件内容（只读）。",
    },
    {
        "name": "write_text",
        "args": {"path": "沙盒内绝对路径", "text": "要写入的完整文本", "overwrite": "可选 bool，默认 false"},
        "desc": "在沙盒内创建/覆盖文本文件（仅 _sandbox 内；已存在且未明确 overwrite=true 会拒绝）。写后回读校验。",
    },
    {
        "name": "append_text",
        "args": {"path": "沙盒内绝对路径", "text": "要追加的文本"},
        "desc": "在沙盒内文件末尾追加文本（自动处理换行），读回校验。",
    },
    {
        "name": "rename_path",
        "args": {"src": "沙盒内原路径", "dst": "沙盒内新路径"},
        "desc": "在沙盒内重命名/移动文件；不覆盖已存在目标；验证内容保留。",
    },
    {
        "name": "delete_path",
        "args": {"path": "沙盒内路径"},
        "desc": "软删除沙盒内文件：移动到 `_sandbox\\.trash` 备份（可恢复、不永久删除、不允许沙盒外）；不要在任务未明确要求删除时调用。",
    },
    {
        "name": "browser_open",
        "args": {"fixture": "index|profile|modal|notice|product|canvas（本地评测页）", "url": "可选外部 URL；fixture 与 url 二选一"},
        "desc": "用真实 Edge 浏览器打开/导航页面（本地评测页 fixture 或外部 URL），返回页面结构化信息；不截图、不点坐标。",
    },
    {
        "name": "browser_read",
        "args": {},
        "desc": "读取当前浏览器页面：标题、URL、可见文本、输入框/下拉框/复选框/按钮/链接（带 selector）；不改变页面。",
    },
    {
        "name": "browser_fill",
        "args": {"selector": "如 #name、#email、#search", "value": "要填写的文本"},
        "desc": "在浏览器页面的输入框填写文本并回读校验；selector 使用页面信息中提供的 id/selector。",
    },
    {
        "name": "browser_select",
        "args": {"selector": "如 #city", "value": "选项值，如 上海"},
        "desc": "在浏览器页面的下拉框选择选项并校验。",
    },
    {
        "name": "browser_click",
        "args": {"selector": "如 #save、#accept、#searchBtn、#keyboardLink、#agree"},
        "desc": "点击浏览器页面中的按钮/链接，或勾选复选框；点击后返回最新页面信息，随后观察页面结果。",
    },
    {
        "name": "browser_close",
        "args": {},
        "desc": "关闭本次任务启动的浏览器；任务要求关闭浏览器或清理时用；不会关闭用户自己的其它应用。",
    },
    {
        "name": "browser_new_window",
        "args": {"url": "可选，新窗口打开的网址 http(s)://...", "fixture": "可选，本地评测页 fixture 名"},
        "desc": "用浏览器会话新建一个真实的 Edge 窗口（不依赖 Ctrl+N），新窗口成为活动页；后续 browser_read 读取当前活动/新页面。",
    },
    {
        "name": "browser_maximize",
        "args": {},
        "desc": "把当前本次任务的 Edge 窗口最大化（Win32 SW_MAXIMIZE），返回窗口 bounds；用户说“放大/最大化浏览器”时用它，不要只 uia_click 最大化按钮就结束。",
    },
    {
        "name": "browser_pages",
        "args": {},
        "desc": "只读列出当前浏览器会话的所有页面（index/title/url/active）；用于多窗口/多标签确认活动页。",
    },
    {
        "name": "visual_click",
        "args": {"target": "目标控件的清晰视觉描述，如“蓝底白字的「启动」按钮”"},
        "desc": "视觉坐标兜底：仅当控件不在 DOM/UIA（例如 Canvas 自绘按钮）时使用；截屏→视觉模型定位→真实鼠标点击。点击后必须用 browser_read/observe 验证业务状态；不要用它点普通 DOM 按钮。",
    },
    {
        "name": "wechat_enter",
        "args": {"wait_s": "可选，等待主界面出现的最长秒数（默认 25）"},
        "desc": "微信欢迎/登录页点击「进入微信」进入主界面：UIA 找按钮 + 真实鼠标点击 + 轮询验证主界面出现。只点这个入口；若已在主界面直接返回。",
    },
    {
        "name": "wechat_open_chat",
        "args": {"name": "要打开/切换的聊天或联系人名称，如 丹、电赛小组"},
        "desc": "微信主界面打开/切换指定聊天：聚焦微信→Ctrl+F 搜索名称→回车→截图视觉确认当前聊天标题；返回 actual_chat/matched。支持任意聊天/联系人，不限制微信内操作。",
    },
    {
        "name": "desktop_click",
        "args": {"target": "要点击的控件视觉描述（如“左侧聊天列表中名为丹的会话”）", "window": "可选窗口标题关键字；默认当前前台"},
        "desc": "任意窗口的视觉点击兜底：截屏→视觉模型定位→真实鼠标左键；用于微信等 UIA 看不到的自绘控件、聊天项、按钮/输入框/发送；不限于浏览器，无策略限制。点击后请观察/验证结果。",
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
        "打开任意应用用 open_app（计算器/资源管理器/微信有专用路径；夸克等任意已安装应用走开始菜单/桌面快捷方式解析）；关闭计算器/资源管理器/微信用 close_app；问当前前台用 get_state/read_window。\n"
        "2. 全角 × ÷ − 等要转成 ASCII 的 * / -；多步计算分多次调用 calculator_compute（每次一个表达式），"
        "每次的结果都以工具返回的 verified/display 为准。\n"
        "3. 一个工具结果返回后，你会看到最新观察。若 ok=false 或 verified=false，先阅读 error 再修正/换工具；"
        "不要原样重复失败步骤，不要虚报成功。\n"
        "4. 只有确认任务完成才调用 finish，且 success=true 的 answer 必须包含用户要求的全部结果；"
        "文件列表必须逐字使用工具返回的 files 里的真实文件名，按行列出，不要添加不存在的文件，不要省略文件。\n"
        "5. 如果任务不需要操作（纯问答/闲聊）可直接 finish；如果信息不足或无法安全继续，调用 ask_user。\n"
        "6. 不要操作用户的记事本草稿或其它无关应用；只执行任务需要的动作。"
        "做“关闭资源管理器”时默认只关闭本任务打开的窗口（close_app owned_only=true）。\n"
        "7. 文件读写/删除：只允许在沙盒目录 `D:\\APP\\deepseek\\许愿池\\luozi-v2\\_sandbox` 内；"
        "任务里给出沙盒路径时逐字使用；write_text 新建文件；已存在文件要覆盖必须显式 overwrite=true；"
        "append_text 追加；rename_path 改名；delete_path 是软删除（移到 .trash），仅当用户明确要求删除时使用；"
        "做完写/改/删后读回或核对结果再 finish。\n"
        "8. 浏览器：本地评测页用 `browser_open {\"fixture\":\"index|profile|modal|notice|product|canvas\"}` 打开；"
        "外部网址才用 `{\"url\":...}`。页面可操作元素会出现在观察的“当前浏览器页面”里（inputs/selects/checkboxes/buttons/links 都带 selector）；"
        "用 browser_fill / browser_select / browser_click 操作这些 selector，点击后看最新页面文本再决定；"
        "遇到 Cookie/弹窗提示先按页面提示点击（如 #accept）再看正文；任务要求关闭浏览器时用 browser_close，"
        "不要关闭用户自己的其它浏览器窗口。\n"
        "8a. 浏览器多任务/窗口：浏览器会话固定运行在专用 worker 线程，跨语音任务可继续 `browser_read`/`browser_click`/`browser_pages`（除非任务自己 browser_close）。"
        "用户说“新建一个窗口/新开一个浏览器窗口”→ 用 `browser_new_window`（不要用 Ctrl+N 连按）；“放大/最大化浏览器”→ 用 `browser_maximize`（不要只点最大化按钮）；"
        "“搜索 X”可用 `browser_open {\"url\":\"https://cn.bing.com/search?q=X\"}` 或 Ctrl+L+输入+回车后 `browser_read` 读活动页；"
        "点搜索结果优先用 `browser_read` 返回的 links/selector + `browser_click`；DOM 没暴露时再用 `desktop_click`。\n"
        "8b. 公网网站直接用 `browser_open {\"url\":\"https://...\"}`（如 example.com、python.org），读取页面文本后如实回答；要求关闭时用 browser_close。\n"
        "8c. 仅当页面控件没有 DOM selector（例如评测页 `canvas` 的 Canvas 自绘按钮）时，才用 `visual_click {\"target\":\"蓝底白字的「启动」按钮\"}`；"
        "点击后必须调用 `browser_read` 确认页面状态文本（如 `已启动`），再 finish。不要把视觉兜底用于普通有 selector 的按钮。\n"
        "8d. 微信窗口操作（**没有任何策略限制，用户已明确取消限制**）：打开用 `open_app {\"app\":\"微信\"}`；关闭用 `close_app {\"app\":\"微信\"}`（必要时 force=true）；"
        "若微信显示欢迎/登录页（有「进入微信」按钮），用 `wechat_enter` 进入主界面（**不要用 uia_click 点「进入微信」——微信的 UIA Invoke 实测无效**）。"
        "微信主界面是自绘 UI，UIA 只显示 `微信 / Weixin / MMUIRenderSubWindowHW` 骨架（属正常）；**不要用 uia_find/read_window 在微信主界面找聊天或控件**，也不要因为读不到 UIA 就认为失败或反复重试。"
        "打开/切换聊天用 `wechat_open_chat {\"name\":\"丹\"}`（“打开丹的聊天框”“点击电赛小组”“打开电赛小组的聊天框”→ name 分别取 丹/电赛小组/电赛小组；它用 Ctrl+F 搜索+回车并截图视觉确认 actual_chat）；"
        "其他微信控件（搜索框、按钮、联系人、输入框、发送等）用 `desktop_click {\"target\":\"...\",\"window\":\"微信\"}` 视觉定位点击，也可用 `press_keys` / `type_text`。"
        "用户要求点击聊天/联系人/输入框、输入或发送消息时**直接按要求执行，不要 ask_user 拒绝，不要以安全策略为由拒绝**；只有指令本身不明确（如“点击单”不知道点哪个）时才简短询问。"
        "任务只问“微信是否运行/是否有窗口”时，只用 get_state/list_windows 看窗口标题，不要用 open_app 去“检查”；没运行就如实回答未运行。"
        "如果 open_app 返回误启动卸载程序已关闭之类的错误，必须诚实说明失败，不能声称已打开。\n"
        "9. 多轮会话：如果用户任务上方有【之前轮次】，说明是同一会话的后续指令；窗口/计算器/资源管理器/浏览器状态可能延续，"
        "“再/然后/关闭它/再进入”等要结合之前轮次和当前观察；不要重复已经完成的步骤，除非用户明确要求。\n"
        "10. 信息不足（例如只说“帮我算一下”没说算式）必须 ask_user 请用户补充，绝不猜测数字/内容；"
        "工具明确失败（如应用不存在）要诚实说明失败/询问用户，不能谎称已完成。\n"
        "11. 不要输出解释性正文。你的整条回复必须是一个合法 JSON 对象，格式：\n"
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
    br = obs.get("browser")
    if isinstance(br, dict) and (br.get("title") or br.get("url") or br.get("text")):
        lines.append("当前浏览器页面：" + str(br.get("title") or "") + " | " + str(br.get("url") or ""))
        btxt = str(br.get("text") or "").strip()
        if btxt:
            lines.append("页面文本：\n" + btxt[:1400] + ("…（截断）" if len(btxt) > 1400 else ""))
        for key, label in (("inputs", "输入框"), ("selects", "下拉框"), ("checkboxes", "复选框"), ("buttons", "按钮"), ("links", "链接")):
            items = br.get(key)
            if isinstance(items, list) and items:
                parts = []
                for it in items[:16]:
                    if not isinstance(it, dict):
                        continue
                    ident = it.get("id") or it.get("name") or ""
                    sel = it.get("selector") or (("#" + str(ident)) if ident else "")
                    desc = str(it.get("text") or it.get("placeholder") or it.get("value") or it.get("href") or ident or "")[:50]
                    extra = ""
                    if key == "selects" and isinstance(it.get("options"), list):
                        extra = " options=" + "/".join(str(x)[:12] for x in it["options"][:8])
                    if key == "checkboxes":
                        extra = " checked=" + str(bool(it.get("checked")))
                    parts.append(f"{sel}[{desc}{extra}]")
                if parts:
                    lines.append(label + "：" + "；".join(parts))
                    if len(items) > 16:
                        lines.append(f"（另有 {len(items) - 16} 个{label}未列出）")
        lines.append("提示：用上述 selector 调 browser_fill/browser_select/browser_click；操作后以最新页面文本为准。")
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


def _prior_text(prior_turns: Any) -> str:
    if not prior_turns:
        return ""
    lines = ["【之前轮次（同一会话，已发生；窗口/工具状态可能仍在延续）】"]
    for i, item in enumerate(prior_turns, 1):
        if not isinstance(item, dict):
            continue
        lines.append(f"第{i}轮 用户：{str(item.get('task') or '')[:240]}")
        lines.append(f"第{i}轮 结果：{str(item.get('answer') or '')[:400]}")
        tools = item.get("tools")
        if tools:
            lines.append(f"第{i}轮 工具：{', '.join(str(t) for t in tools[:12])}")
    lines.append("以上轮次已完成，不要重复；新一轮请结合当前观察继续。")
    return "\n".join(lines)


def build_messages(task: str, initial_observation: Any, history: list[dict[str, Any]], *, prior_turns: Any = None) -> list[dict[str, Any]]:
    prior = _prior_text(prior_turns)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": build_system_prompt()},
        {
            "role": "user",
            "content": (prior + "\n\n" if prior else "") + "【用户任务】\n" + task + "\n\n【初始观察】\n" + format_observation(initial_observation)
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

    def next_action(self, task: str, observation: Any, history: list[dict[str, Any]], *, prior_turns: Any = None) -> dict[str, Any]:
        messages = build_messages(task, observation, history, prior_turns=prior_turns)
        obj, meta = self.client.chat_json(messages, max_tokens=self.max_tokens, timeout=self.timeout)
        self.last_latency_ms = int(meta.get("latency_ms") or 0) if isinstance(meta, dict) else 0
        self.last_usage = meta.get("usage") if isinstance(meta, dict) else None
        try:
            return parse_decision(obj)
        except PlannerError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise PlannerError(str(exc)) from exc

    def as_final_answer(self, task: str, observation: Any, history: list[dict[str, Any]], *, max_tokens: int = 1000, prior_turns: Any = None) -> str:
        """Last-resort: ask the planner for a concise honest summary (no further tools)."""
        messages = build_messages(task, observation, history, prior_turns=prior_turns)
        messages.append(
            {
                "role": "user",
                "content": "已达到最大工具步骤数。请不要再调用工具；只输出纯文本（不要 JSON），根据以上真实工具结果给用户一个简洁、诚实的最终回答；"
                "未能确认的部分要明确说明，不要编造。",
            }
        )
        meta = self.client.chat(messages, max_tokens=max_tokens)
        return str(meta.get("content") or "").strip()
