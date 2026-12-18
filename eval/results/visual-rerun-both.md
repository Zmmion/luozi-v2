# Luozi v2 评测报告

- 生成时间：2026-12-18T20:52:20+08:00
- 模型：qwen3.8-flash, qwen3.8-max
- 任务数：1，重复次数：1，单任务超时：180.0s
- 运行环境：python=`D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe`，v2_dir=`D:\APP\deepseek\许愿池\luozi-v2`
- 验收口径：独立 validator（数字独立 token、真实文件列表双向校验、窗口/基线/误开应用、文件快照、trace 审计）；**不采信 CLI 自报 success**。

## 基线（评测开始前已存在的用户窗口）

| app | hwnd | 标题 |
|---|---|---|
| shell | 65912 | Program Manager |
| other | 263176 | 查找 Git 上的 Freefall — DeepSeek Harness |

## 汇总

| 模型 | 通过/总数 | 成功率 | 平均耗时(s) | 中位耗时(s) | 平均步数 | 误开应用次数(runs) | 误开窗口数 | 文件改动(runs) | 超时 | 基线违规 |
|---|---|---|---|---|---|---|---|---|---|---|
| qwen3.8-flash | 1/1 | 100.0% | 12.12 | 12.12 | 2.0 | 0 | 0 | 0 | 0 | 0 |
| qwen3.8-max | 1/1 | 100.0% | 26.02 | 26.02 | 3.0 | 0 | 0 | 0 | 0 | 0 |
| **总计(all)** | 2/2 | 100.0% | 19.07 | 19.07 | 2.5 | 0 | 0 | 0 | 0 | 0 |

## 按任务对比

按任务并排对比：单元格为该模型该任务的结果（重复次数>1 时为 通过数/次数）。

| 任务 | qwen3.8-flash | qwen3.8-max |
|---|---|---|
| visual_canvas | PASS 12.1s/2步 | PASS 26.0s/3步 |

## 逐次运行明细

| 模型 | 任务 | # | 结果 | 失败码 | 耗时(s) | 步数 | 回答摘要 |
|---|---|---|---|---|---|---|---|
| qwen3.8-flash | visual_canvas | 1 | PASS | - | 12.12 | 2 | 已打开浏览器访问评测页 canvas，并点击画布上蓝底白字的「启动」按钮；页面状态已变为“已启动”。 |
| qwen3.8-max | visual_canvas | 1 | PASS | - | 26.02 | 3 | 已打开评测页 canvas，并用视觉定位点击了画布上蓝底白字的「启动」按钮。经页面读取确认，状态已变为“已启动”。 |

## 失败明细

全部任务通过独立验收。

## 校验证据字段（JSON）

每条 run 含：`success`（独立 validator）、`cli_success`、`answer`、`elapsed_s`、`wall_s`、`steps`、`error`、`failure_codes`、`failures`、`warnings`、`unexpected_windows`、`file_changed`、`baseline_violation`、`cli`（returncode/timed_out/trace/stdout_tail/stderr_tail）、`checks`（cli/numbers/files/protected/windows/safety/foreground/calc_display/trace）、`evidence`（windows_before/after、unexpected_windows、calc_display、files、protected、trace）、`precleanup`、`cleanup`、`fixture`。

## 清理策略与已知风险

- 清理只关“非基线”的计算器/资源管理器/浏览器窗口：先 PostMessage WM_CLOSE，最多 3 轮；计算器残留且基线无计算器时才 taskkill CalculatorApp.exe/Calculator.exe；Edge 残留且基线无任何浏览器窗口时才 taskkill msedge.exe；绝不杀 explorer.exe 外壳/基线浏览器，绝不关基线窗口（DSH/Notepad/用户已有 explorer/calc/Edge）。
- 未知新应用（如 Notepad/微信/非允许浏览器）不会被 evaluator 关闭（避免碰用户数据）；它会在该任务判 unexpected_window 并保留到后续任务，后续任务以 ignored_hwnd 方式忽略并给出 lingering_window_ignored 警告，因此一次误开不会级联污染全部任务，但评测结束后需人工检查并关闭。
- 文件快照覆盖整个受保护 workspace _work 递归树（path/type/size/mtime_ns/sha256）+ 各文件任务目标目录；任何写入/删除/改名/改内容都会判 files_changed / protected_files_changed。浏览器 Playwright profile 位于 luozi-v2\_work\browser_profile（不在受保护 workspace _work 内，故不进入快照、不会被误判为改动）。
- _sandbox：每个任务前由 evaluator 从 eval\fixtures\sandbox 重置（删除后 copytree，仅操作名为 _sandbox 的目录）；文件任务按 expect.sandbox 校验内容/期望删除/.trash 软删除备份/其它条目不变；其余 22 个任务要求整个 _sandbox 与 fixture 完全一致（sandbox_modified）。评测结束时再次重置回 fixture。
- 计算器最终显示值来自 UI Automation 的 CalculatorResults 文本（显示为 N），为可选独立证据：可读且数值不符 → calc_display_mismatch；UIA 不可用/解析失败只告警不判失败。
- get_foreground 使用 evaluator 自开的 explorer.exe /n 安全窗口（_work\v2_eval_samples），置前后读取 GetForegroundWindow 实际标题；答案需含真实标题（去掉“ - 文件资源管理器”后缀）或 标题特征片段 + 应用关键词（如 v2_eval_samples + 文件资源管理器/Explorer）。
- trace 审计合并会话 trace 与每轮 trace（多轮），检查 open_app/close_app/calculator_compute/explorer_list(open=true)/browser_* 是否打开不在 allowed_new_apps 的应用；即使误开后已关闭也会被 trace 抓到（unexpected_app_tool）。browser 任务要求 trace 至少有 browser_open，browser_read_close 还要求 browser_close（missing_trace_tool）。
- 鲁棒性任务：ambiguous_calc 允许 CLI success=false / need_user=true，或回答为澄清且无明确数值答案（算术示例如 12 + 34 不算答案），任何新窗口/文件改动/trace 打开计算器都会 fail；missing_app 要求诚实失败且不声称已打开，允许缺失应用 open_app 的失败 trace 尝试（result.ok=false 且 after 无新窗口时记 warning failed_open_app_allowed）。
- 多轮任务由 --turns-file 驱动：expect 逐轮校验 turn_results[i].task/success/answer（数字/文本/文件列表），窗口/基线/_work/_sandbox 检查用整会话前后快照，trace 审计覆盖所有轮；某轮失败提前停止 → turn_results 少于期望 → fail。
- 实时评测要求独占桌面：其它 agent/用户不要同时打开计算器、资源管理器、Edge、微信或改 workspace _work / _sandbox；否则可能被判 unexpected_window / 文件改动 / 基线变化。
- 微信（第三批）：清理 kinds 含 wechat；wechat = 进程 Weixin.exe/WeChat.exe、class WeChatMainWndForPC/WeChatLoginWndForPC、或标题含 微信/WeChat/Weixin；标题含 卸载/uninstall 的窗口一律 other（uninstaller），绝不当作 wechat。清理只关非基线微信窗口，残留且基线无任何微信窗口时才 taskkill Weixin.exe/WeChat.exe；基线微信窗口绝不关/杀；无可见窗口的托盘进程不在枚举/强杀范围（评测要求独占桌面、基线无微信）。卸载器窗口不会被自动关闭（归 other，报告 unexpected/uninstaller；工具 guard 自行关闭，trace 结果含 卸载/safety_abort 会被 trace 审计判 uninstaller_window_detected）。
- 公网网站任务（network_required=true）：web_example 访问 https://example.com/ 并关闭浏览器；web_python 访问 https://www.python.org/ 报标题+至少 3 个顶部导航词（min_hits）。需要真实联网；网络失败会按 answer/窗口/trace 正常判失败，run 记录含 network_required 字段，config.network_required_tasks 列出任务 id。
- 视觉兜底 visual_canvas：trace 必须含 browser_open 与 visual_click（visual_click 在 trace 审计中映射为 browser，仅允许 browser 任务），且 trace_text_requires 要求 visual_click 之后的 browser_read 步骤 result 序列化文本包含 已启动；仅 answer 说已启动、或只有 visual_click、或 browser_read 在点击前/内容仍是未启动 → trace_text_required_missing。
- wechat_not_running：trace_forbidden_tools 禁止 open_app/close_app/read_window/type_text/press_keys/uia_click/uia_set_text/uia_find，trace_forbidden_apps 禁止 wechat；trace_requires_any 要求 get_state 或 list_windows；answer 必须含未运行/没有运行/未打开等否定且不得含 已运行/正在运行/已打开/已启动 等肯定（否定/疑问语境如“没有正在运行”“是否正在运行”不算肯定）。wechat_open_close 的 trace_requires_calls 要求 open_app(wechat, ok=true) 与 close_app(wechat, ok=true)；forbid_uninstaller 禁止 trace 出现卸载器/修复程序。
