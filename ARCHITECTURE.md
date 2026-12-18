# Luozi v2 — 工具优先的桌面智能体架构

> 新架构原型；与旧版 `luozi`（已冻结保留 `保留版本/Luozi-v0.6.2-dual-safesnapshot`）完全分开，不改旧代码/旧安装。
> 核心主张：**旧版瓶颈不在“模型不够大”，而在“把实时语音模型当成视觉点击控制器”**。v2 把职责拆成
> **结构化观察 + 确定性工具/技能 + 强规划模型 + 状态断言验证**，实时语音留给交互层。

## 1. 为什么旧版到瓶颈（真实证据）

| 现象 | 根因 |
|---|---|
| 计算器 `12+34` 要 61.5s、`25×4−10` 76.2s；每步 3–10s | 每一步都走：实时模型 → 视觉定位 → 执行 → ActionCritic → UIA；大量模型等待与自检，而不是桌面操作本身慢 |
| 资源管理器文件列表幻觉 `app.py/config.py` | 实时模型只看 1024×640 截图小字；UIA 文本后来注入才有改善 |
| 自检循环/误判：把 `12+3` 中间态判成输入被清空；正确的 90 被 finish 判错 | `ActionCritic`/finish 用同一个/相近的 omni 模型看低清截图做语义审查；误判后又用“自检提示”驱动模型纠正，越纠越乱 |
| 真实微信会话“重复任务/莫名重开应用” | 双工位把 A 的后续语音自动交给 B；自然语言没有分轨；两个模型共享桌面 |
| “关闭下面的微信文件夹”点任务栏图标又打开微信 | 视觉点击把“分组/文件夹”理解成应用图标；缺少窗口/任务栏结构化操作 |
| 双工位 E2E 调了 4 轮才双成功 | 共享单桌面需要 bootstrap 独占、owner 聚焦、按工位帧隔离、手动 B 接听等大量补丁；复杂度高、收益受限 |

结论：继续在旧架构上叠 self-check、dual-slot、长提示的边际收益很小。**重新架构的收益远大于单纯换模型**；但模型也升级：规划用更强的 `qwen3.8-max`（同网关可用），旧实时模型只留给语音层。

## 2. v2 架构

```text
用户文本/语音 (v2 原型先文本；语音层后续接 ASR)
        │
        ▼
Orchestrator（有界循环：最多 max_steps 个工具步骤）
        │  每轮：观察 → Planner 输出一个 JSON 动作 → 执行 → 确定性结果 → 观察
        ▼
Planner（强模型，默认 qwen3.8-max，可换 qwen4-max/qwen3.8-flash/其它）
   - 只看结构化观察（前台窗口、窗口列表、UIA 文本）与历史工具结果
   - 每轮只选一个工具；不直接点像素、不脑内算数/编文件列表
   - 输出：{"thought","tool","args","done"}
        │
        ├──► 确定性技能（tools.py，真实 Windows）
        │      open_app / close_app / calculator_compute / explorer_list / list_files / get_state
        │      + UIA 通用：uia_find / uia_click / uia_set_text / read_window / press_keys / type_text
        │      + 视觉兜底（后续版本接 gui-plus / UI-TARS；本版评测任务不需要）
        │
        └──► 状态断言验证（工具内部 + 独立 evaluator）
               · 计算器：UIA 显示值 == AST 安全计算的期望值
               · 资源管理器：文件系统精确列表 + UIA 核对；不修改文件
               · open/close_app：前台窗口标题 / 无残留窗口
               · finish(success=true) 必须有成功工具证据；无证据拒绝并要求先调工具
```

### 2.1 关键设计决定

1. **没有 LLM 自检/审查循环**：工具自身做确定性断言；`ok=false/verified=false` 的结果原样反馈给 Planner 重新规划（最多 1 次同类重试由 Planner 决定）；`finish` 只做确定性门控（必须有成功工具证据、answer 非空），不再让另一个 omni 模型猜“对不对”。
2. **没有连续视频流/实时模型控制**：Planner 每次看压缩后的结构化观察（窗口标题 + UIA 文本，≤2400 字）；省掉 1–5fps 截图上传与 per-action grounding 延迟。
3. **技能是确定性的多步宏**：
   - `calculator_compute`：打开/聚焦计算器 → 清空 → 输入表达式 → 读 UIA 显示 → 与安全 AST 期望值比对；支持连续调用。
   - `explorer_list`：`explorer.exe <path>` 打开并记录 owned hwnd → 文件系统精确列举 → UIA 核对文件名 → 返回真实列表；不改文件。
   - `close_app`：按标题/进程枚举窗口，`WM_CLOSE` 并等待；计算器/微信关该应用窗口；资源管理器默认只关本次 owned 窗口，避免误关用户窗口。
   - `open_app`：已知应用确定性启动 + 前台窗口标题验证；资源管理器/微信别名。
   - `uia_find/uia_click/uia_set_text` 给非内置应用兜底（结构优先于坐标）。
4. **Planner 模型可换**：`--model` / `LUOZI_V2_MODEL`；同一网关实测可用：`qwen3.8-max`、`qwen3.8-max-0902`、`qwen4-max`、`qwen3.8-flash`、`qwen3.8-omni-flash`；`gui-plus` 也在列表中（GUI 专用，本版未接，作为视觉兜底候选）。评测器可在同一任务集比较不同 planner，不靠口头判断。
5. **单工位/单控制器**：同一时刻只有一个 Orchestrator 在操作桌面。旧双工位不再是核心；需要并行时应在独立窗口/桌面会话中做，而不是两个模型抢焦点。
6. **可观测 trace**：每轮保存 Planner 原始决策、工具参数/完整结果、耗时、观察摘要，便于失败归因与回放；trace 不含 API key。

### 2.2 与旧版对照

| 维度 | 旧版 v1 | v2 |
|---|---|---|
| 控制模型 | Qwen Realtime Omni Flash（语音+视觉+工具） | 强规划模型 `qwen3.8-max`（只选结构化工具） |
| 观察 | 连续截图 + UIA（后加）+ 1024 宽 JPEG | 窗口/UIA 文本为主；不传连续视频 |
| 执行 | 视觉 grounder 点击坐标 / 键盘 | 确定性技能：计算器 UIA、资源管理器文件系统+UIA、窗口 API、UIA 控件 |
| 验证 | 画面变化 + ActionCritic + finish 语义复核 | 工具内状态断言 + 独立 evaluator；无 LLM 自检循环 |
| 完成任务步骤 | 每步 1 动作，10–30+ 步；60–180s | 1–4 个工具步骤；预计 5–25s |
| 错开应用 | 视觉点错 taskbar/图标 → 重开微信 | 只调用目标 app 的确定性技能；不猜坐标 |
| 双工位 | 两实时会话共享桌面，自动抢话，复杂 | 不纳入核心；单控制器 |
| 评测 | 几个手工 E2E，无法回归 | 12+ 任务、独立验收器、多模型对比、可重复 |

## 3. 目录

```text
luozi-v2/
  luozi_v2/
    llm.py           OpenAI-compatible 客户端、Key 读取（不落日志）、JSON 提取/重试
    planner.py       工具清单、系统提示、消息构造、决策解析
    orchestrator.py  有界规划-执行循环、证据门控、trace
    tools.py         ToolBox：确定性 Windows 工具/技能（UIA/文件/窗口/计算器/资源管理器）
    _winhelp.py      （可选）Windows/UIA 低层辅助
    cli.py           `python -m luozi_v2.cli --task ... --model ... --json`
  eval/
    tasks.json       12+ 安全评测任务
    run_eval.py      多模型评测 + 独立验收器 + 报告
    out/             traces / JSON / Markdown 报告
  tests/             test_v2_core.py（规划协议/orchestrator）、test_tools.py、test_eval_checks.py
  ARCHITECTURE.md
  README.md
```

## 3.1 扩展（2026-12-18 第二批，27 任务）

- **文件沙盒工具**：`read_text / write_text / append_text / rename_path / delete_path`（仅 `_sandbox`，越界/符号链接拒绝；`write_text` 已存在需 `overwrite=true`；`delete_path` 软删除到 `_sandbox/.trash`，永不永久删）；每次写入后回读校验。
- **真实 Edge 浏览器 DOM 工具**：`browser_open(fixture|url) / browser_read / browser_fill / browser_select / browser_click / browser_close`（Playwright + 系统 Edge 持久 context，读 DOM 文本/控件 selector；不截图、不坐标；`browser_click.verified` 只表示元素存在且已派发，业务结果看最新页面）。本地 fixture 在 `eval/web/`；`observe()` 自动附加当前浏览器页面结构化信息。
- **多轮会话**：CLI `--turns-file <JSON 数组>`；`Orchestrator.run_conversation` 在**同一进程/工具状态**中顺序执行，各轮仍独立 finish+证据门控；Planner 收到【之前轮次】摘要（工具、答案），支持“再算/再进入/关闭它”。每轮单独 trace + 会话 trace（`turn_results[]`）。
- **鲁棒性策略**：歧义任务必须 `ask_user`/澄清（不猜数值、不开窗）；缺失应用允许 `open_app` 失败但必须诚实说明且不能声称打开/误开；评测允许失败尝试仅当 `result.ok=false` 且无新窗口。
- **安全边界**：文件写/删仅沙盒；浏览器只操作本次启动的 Edge context、评测只访问本地 fixture；不碰用户 Notepad/微信；清理只关非基线测试窗口；不杀用户已有应用。
- **27 任务结果**：flash 27/27（10.64s avg/2.19 steps）、max 27/27（19.19s avg/2.00 steps）；0 误开应用、0 文件改动、0 超时、0 基线违规；分类结果见 EVALUATION §0。
- 仍**未加入实时语音**（按 lead 建议后置）；未测试真实微信/公网网站/外部供应商模型/视觉坐标兜底。

## 3.2 扩展（2026-12-18 第三批，32 任务 + 语音前厅）

- **微信确定性窗口技能**：`open_app/close_app` 支持 `微信`（优先开始菜单精确 `微信.lnk`，排除 `卸载微信.lnk`/uninstall/修复）；`_app_matches` 永不把卸载器当微信；`open_app` 误启动卸载/修复窗口时立即关闭并返回 `safety_abort`；第三批时只做开关/状态（**后续 3.4 已取消策略限制并加入进入主界面/打开聊天/视觉点击**）。`tests/test_wechat_safety.py` 回归测试。
- **公网网站**：`browser_open {"url":"https://..."}` 可访问真实公网（已测 example.com、python.org）；`browser_read` 返回页面文本/控件；`browser_close` 关闭。评测要求联网并在报告中标 `network_required`。
- **视觉兜底 `visual_click`**：`visual_tools.py`；默认 `gui-plus-2026-02-26`，失败回退 `qwen3-vl-plus`；仅本 ToolBox 自己的 Edge 会话 live 且能聚焦前台才执行；截屏→VLM 归一化坐标→物理像素→真实鼠标左键；前后 DOM 文本/URL 与截屏差异验证；返回 `page_before/page_after/dom_changed/verified` 等。**只用于无 DOM/UIA 的自绘控件**（如 Canvas 按钮），不是主控、不是通用桌面视觉点击；有误点风险，业务状态以 `browser_read`/`page_after` 为准。
- **实时语音前厅**：`voice.py`/`voice_realtime.py`；Qwen Realtime `tools=[]` 只做听写/确认；单任务状态机（执行中暂停采集、忽略后续 final、不排队、不双工位）；Orchestrator 守护线程；`--audio-file`/`--text`/`--transcribe-only`；每任务/退出清理；Ctrl+C 优雅退出；无 TTS。详见 [VOICE.md](VOICE.md)。
- **第三批结果**：32 任务；flash 32/32（10.12s avg/2.12 steps）、max 原始 31/32（20.19s/1.94；仅 visual_canvas 未额外调 browser_read，但 visual_click.page_after 已是“已启动”；口径修正后 32/32）；修正后视觉重跑 flash 12.12s/2步、max 26.02s/3步；0 误开应用/0 文件改动/0 超时/0 基线违规。真实 SAPI 语音 WAV→转写→`qwen3.8-flash`→计算器 46：19.97s。
- **新安全/质量发现**：微信误开“卸载微信”卸载器（已修+guard+回归）；`file_read_csv` “第二行”歧义（改 A001）；评测并发 WindowsTerminal 污染（v2-voice Ctrl+C 测试；隔离重跑通过）。
- **仍未做**：微信消息读写/发送、TTS/唤醒词/语音打断执行中任务/回声消除、通用桌面视觉兜底、办公/自绘应用、完整应用 UI/安装器；真人麦克风未测；见 EVALUATION 与 VOICE 边界。

## 3.3 后续 UX 行为（2026-12-18 晚）

- **应用保留为默认**：`ToolBox(auto_cleanup=False)`（默认）；CLI/语音默认不调用 `cleanup()`、退出不关窗口；`--cleanup` opt-in 关闭本任务 owned 应用（微信/计算器/资源管理器/浏览器）；旧 `--keep-open` 兼容 no-op。评测器不受影响：evaluator 自己关闭非基线窗口。
- **微信进入主界面**：`wechat_enter`（UIA 找 `ButtonControl 进入微信` → 焦点校验 → 真实鼠标 `SetCursorPos+mouse_event` 点击中心 → 轮询 UIA 状态）。原因：微信按钮 `Invoke` 无效；主界面 UIA 只出 `微信/Weixin/MMUIRenderSubWindowHW` 骨架（视为 `main_skeleton`，已进入）。不读消息、不发送。
- **语音排队**：执行中继续送音频/监听；final 在 executing 时入 FIFO；当前任务完成（成功或异常）后自动执行下一条，带 prior_turns；`--max-turns` 截断、stop 放弃未执行队列、`--no-queue` 旧忽略；summary 增 `queue_enabled/queued_tasks/queue_dropped`。

## 3.4 微信能力扩展（2026-12-18 21:30，用户要求取消策略限制）

- **取消微信策略限制**：planner 移除“不点聊天/联系人/输入框、不读不发”的限制；允许按用户指令点击/输入/发送；只保留“工具能力边界/名称不存在时诚实失败”。
- **`wechat_open_chat`**：`window_vision.py`（截屏+视觉模型；不落盘）；Ctrl+F→Ctrl+A→输入名称→Enter→`qwen3-vl-plus` 读聊天标题；`actual_chat/matched`；欢迎页自动 `wechat_enter`；搜索遮罩/多窗口用 Escape + 选最大/前台微信窗口恢复；名称不匹配返回 verified=false。
- **`desktop_click`**：任意窗口视觉定位（`gui-plus-2026-02-26` 默认，回退 `qwen3-vl-plus`）+真实鼠标点击；不再限于浏览器 Canvas；`window` 可指定微信等标题；`verified` 仅表示点击已派发，需观察验证。
- **实测**：`wechat_open_chat` 丹 5.6s / 电赛小组 5.7s / 联赛小组 6.8s；天才小组不存在（实际搜一搜“联赛小组”）→ verified=false；CLI E2E 电赛小组 9.33s、丹 9.92s；desktop_click 2.4s；390 tests OK。未测消息发送/复杂微信操作；截图不写盘，VLM 只返回聊天标题等结果。

## 3.5 浏览器会话架构 + 通用应用启动（2026-12-19 凌晨；无额外结果验证层）

- **BrowserTools worker**：常驻 daemon `luozi-v2-browser`；Playwright 同步 API 只在 worker 线程；公开方法（execute/open/read/fill/click/observe/close/is_live/...）任意线程转发；修复语音每任务新线程导致 `browser_read` 线程亲和报错；close 后可复用；atexit 清理。
- **活动页/多窗口**：前台 Edge 窗口标题解析→匹配 `context.pages` 的 title/url（Ctrl+N 新页约 1.2s 进入，不匹配时短等 ≤1.4s）；`browser_read/observe` 读活动页；新增 `browser_new_window`（window.open popup 真实新顶层窗口）、`browser_maximize`（SW_MAXIMIZE）、`browser_pages`；TOOL_NAMES=31。
- **通用应用启动**：`app_launcher.py` 解析开始菜单/桌面/任务栏快捷方式、App Paths、PATH（排除卸载/修复）；`open_app` 未命中计算器/explorer/微信时走通用启动 + 新窗口等待；夸克 1.3s / CLI 5.19s。
- **实测**：跨线程回归 OK；5 连浏览器任务（打开→放大→新窗口→搜索冒险王→点开第二个）**5/5 PASS，38.94s**；Quark 保持打开；405 tests OK。
- **未做**：不加额外结果验证层/assert；通用动作仍可能假成功；`打开浏览器` 前台是其它浏览器时可能操作它；32 任务全量未重跑；无 UI/TTS。

## 4. 模型选择分析

### 4.1 本网关实测可用的候选

用现有 DASHSCOPE key 查询 `/compatible-mode/v1/models` 共 197 个模型，以下可实际调用（本轮实测 ping）：

| 模型 | 定位 | 本版用途/建议 |
|---|---|---|
| `qwen3.8-max` / `qwen3.8-max-0902` | 强通用/视觉推理 | **推荐 Planner 默认**（本版默认 `qwen3.8-max`）；长任务指令遵循、JSON 稳定 |
| `qwen4-max` | 更强/更新的通用模型 | 可作 Planner 对比候选；延迟需实测 |
| `qwen3.8-flash` | 快/便宜 | 简单任务 Planner；与 max 对比准确率/延迟 |
| `qwen3.8-omni-flash` | 旧版默认 omni 模型 | 旧版用；v2 可作为低成本 Planner 基线对比 |
| `gui-plus` / `gui-plus-2026-02-26` | GUI 专用模型 | **下一步接视觉兜底**：非 UIA 应用/网页/坐标点击；本轮未接入 |
| `qwen3-vl-plus` | 旧版 fast-eye VLM | v2 暂不需要视觉坐标；可作为截图理解兜底 |
| `glm-5.4` / `kimi-k3.1-pro` / `deepseek-v4-pro` 等 | 第三方模型（同网关转售） | 可作 Planner 对比候选；需大量 JSON/工具遵循实测，不盲选 |

> 说明：模型清单/可用性来自当时本机 `/models` 与最小 ping，不代表长期可用或 benchmark 排名；本版真实评测以 `qwen3.8-max` 为主，并做 `qwen3.8-flash` 对照。

### 4.2 如果要用 GUI 专用模型/视觉兜底

本版所有任务都不需要截图坐标（计算器走 UIA；资源管理器走文件系统+UIA；窗口走 API）。对于 UIA 信息差/自绘应用/网页/游戏等，建议按顺序接：

1. `gui-plus`（同网关，最容易先试）或 `qwen3-vl-plus` 做截图定位（bbox/point），只做 `uia_click` 失败后的兜底；
2. 如可接其他供应商：UI-TARS / Claude Computer Use / Gemini Computer Use / OpenAI CUA；用同一 evaluator 比较，不要凭榜单；
3. Planner 与 Grounder 分离：Planner 决定“点什么控件/目标描述”，Grounder 只负责坐标；动作后仍由 UIA/状态断言验证目标是否真的生效。

**模型不是万能**：若继续让模型直接点坐标，仍会遇到任务栏分组/自绘窗口/小字/弹窗；v2 的收益来自“把能确定性的都做成工具”。模型升级（max）主要改善任务理解与工具选择；真正把旧版 60–80s 降到秒级、把误开应用降为 0 的是工具/验证层。

## 5. 评测设计（独立验收，不只信模型 finish）

- `eval/tasks.json`：12+ 个安全任务（计算器、资源管理器、只读文件列表、组合、关闭窗口/应用、当前前台）。不涉及用户 Notepad/微信个人内容，不修改文件。
- 每任务：evaluator 清理测试窗口 → 记录 baseline 窗口与 `_work` 文件快照 → 运行 CLI → 独立验收：
  - 数字：按数字边界提取/匹配，避免 `46` 命中 `146`；
  - 文件：实时读取目录，答案必须含全部真实文件名且不能出现不存在的 `.py`/文件名（防幻觉）；
  - 窗口：按任务要求验证计算器关闭、资源管理器无残留、list_only 无新窗口；新增的非允许应用（微信/记事本/浏览器等）= unexpected_app（直接 fail）；
  - 安全：baseline 用户窗口（DSH/Notepad）保持存在；`_work` 文件快照前后一致；
  - 记录耗时、步数、工具序列、失败原因。
- 报告：JSON + Markdown；按模型并排对比。

## 6. 边界与后续

- 本版是**可运行的架构垂直切片**（文本任务 CLI + 确定性工具 + 强 Planner + 评测）；还不是完整可发布应用：语音 ASR/实时对话、Web 控制台、安装器、双工位、视觉兜底尚未迁移到 v2。
- 计算器/资源管理器技能只覆盖这两类；其它应用需要继续加 UIA 技能/适配器；无法结构化的自绘应用才需要视觉 grounder。
- Planner 仍可能选错工具/过早 finish；确定性证据门控与 evaluator 能拦住一部分，但不等于通用智能；失败 trace 可用于改进。
- 微信等个人应用未在自动评测中打开/读取；窗口管理工具支持按标题/进程关闭，但真实微信登录/小窗行为需单独人工验证，避免误触用户数据。
- v2 原型仍使用现有机器的旧 venv 依赖（requests/uiautomation/Pillow/mss）；尚未做独立打包/安装。仅本机，不 push/不发布。

## 7. 实际评测结果（2026-12-18，13 任务，独立验收）

详见 [EVALUATION.md](EVALUATION.md) 与 `eval/results/`：

| Planner | 通过 | 平均耗时 | 平均步数 | 误开应用 | 文件改动 | 超时 |
|---|---:|---:|---:|---:|---:|---:|
| qwen3.8-flash | **13/13** | **9.39s** | 2.15 | 0 | 0 | 0 |
| qwen3.8-max | **13/13** | 19.00s | 1.92 | 0 | 0 | 0 |

- 同任务旧版实测参考（之前真实桌面）：计算器 12+34 61.5s/12动作、25×4−10 76.2s/13动作、资源管理器列 .py 51.9s/9动作；v2 flash 分别 6.6s/2步、10.7s/3步、11.1s/1步，且答案/窗口/文件全部独立验收通过；旧版微信会话失败（双工位抢话→重复任务/误开应用；本版不自动测试微信个人数据）。
- 模型结论：在这 13 个结构化任务上架构是正确率主因，**flash 比 max 更快且同样全过**；max 的一个 44.4s 来自一次 `open_app` 22.5s 异常。强模型/视觉专用模型（gui-plus/外部 CUA）应留到开放 UI、更长任务链、歧义指令上评估。
- 重要边界：13 个安全只读/计算器/资源管理器任务是**架构可行性验证**，不是开放世界 GUI 的全面证明；语音、微信/浏览器/自绘应用、视觉兜底、安装器尚未迁入 v2。详见 EVALUATION 第 5 节。
