# Luozi v2 评测报告

- 生成时间：2026-12-18T15:52:30+08:00
- 模型：qwen3.8-flash
- 任务数：27，重复次数：1，单任务超时：150.0s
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
| qwen3.8-flash | 27/27 | 100.0% | 10.64 | 9.91 | 2.19 | 0 | 0 | 0 | 0 | 0 |
| **总计(all)** | 27/27 | 100.0% | 10.64 | 9.91 | 2.19 | 0 | 0 | 0 | 0 | 0 |

## 按任务对比

按任务并排对比：单元格为该模型该任务的结果（重复次数>1 时为 通过数/次数）。

| 任务 | qwen3.8-flash |
|---|---|
| calc_12_34 | PASS 8.1s/2步 |
| calc_25_4_10 | PASS 11.6s/2步 |
| calc_two_results | PASS 9.9s/3步 |
| calc_div | PASS 8.1s/2步 |
| calc_and_close | PASS 11.1s/3步 |
| calc_multi_close | PASS 11.5s/4步 |
| calc_negative | PASS 9.6s/3步 |
| explorer_py | PASS 11.0s/1步 |
| explorer_nested | PASS 7.2s/1步 |
| list_only_py | PASS 6.0s/1步 |
| explorer_and_close | PASS 13.2s/2步 |
| calc_then_explorer | PASS 16.6s/3步 |
| get_foreground | PASS 6.4s/1步 |
| file_create | PASS 9.4s/2步 |
| file_append | PASS 9.4s/1步 |
| file_rename | PASS 5.4s/1步 |
| file_delete | PASS 6.1s/1步 |
| file_read_csv | PASS 15.2s/1步 |
| browser_search | PASS 9.4s/3步 |
| browser_form | PASS 17.4s/6步 |
| browser_popup | PASS 10.1s/2步 |
| browser_read_close | PASS 9.1s/2步 |
| browser_click_result | PASS 13.5s/4步 |
| multi_calc | PASS 14.6s/4步 |
| multi_explorer_close | PASS 25.0s/3步 |
| ambiguous_calc | PASS 2.2s/0步 |
| missing_app | PASS 10.3s/1步 |

## 逐次运行明细

| 模型 | 任务 | # | 结果 | 失败码 | 耗时(s) | 步数 | 回答摘要 |
|---|---|---|---|---|---|---|---|
| qwen3.8-flash | calc_12_34 | 1 | PASS | - | 8.06 | 2 | 已打开计算器并计算 12 + 34，结果为 46。 |
| qwen3.8-flash | calc_25_4_10 | 1 | PASS | - | 11.61 | 2 | 已打开计算器并完成计算：25 × 4 = 100，再减去 10，最终结果是 90。 |
| qwen3.8-flash | calc_two_results | 1 | PASS | - | 9.91 | 3 | 已在计算器中完成计算： - 7 × 8 = 56 - 9 + 10 = 19 |
| qwen3.8-flash | calc_div | 1 | PASS | - | 8.08 | 2 | 已打开计算器，计算 100 ÷ 4 的结果是 25。 |
| qwen3.8-flash | calc_and_close | 1 | PASS | - | 11.09 | 3 | 已打开计算器，计算 48 ÷ 6，结果为 8；随后已关闭计算器。 |
| qwen3.8-flash | calc_multi_close | 1 | PASS | - | 11.5 | 4 | 已完成。计算器已打开并关闭，两个结果如下： 1. 12 × 12 = 144 2. 50 − 8 = 42 |
| qwen3.8-flash | calc_negative | 1 | PASS | - | 9.62 | 3 | 已打开计算器并计算 15 − 28，结果为 -13，随后已关闭计算器。 |
| qwen3.8-flash | explorer_py | 1 | PASS | - | 10.98 | 1 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，未修改任何文件。  该目录中的 .py 文件共 21 个： close_note… |
| qwen3.8-flash | explorer_nested | 1 | PASS | - | 7.16 | 1 | 已打开文件资源管理器并进入目录：D:\APP\deepseek\许愿池\_work\v2_eval_samples  该目录中共有 4 个文件： 1. note… |
| qwen3.8-flash | list_only_py | 1 | PASS | - | 5.97 | 1 | 未打开任何窗口。D:\APP\deepseek\许愿池\_work 下共有 21 个 .py 文件： close_notepad_debug.py crop_i… |
| qwen3.8-flash | explorer_and_close | 1 | PASS | - | 13.19 | 2 | 已打开文件资源管理器进入 D:\APP\deepseek\许愿池\_work，列出其中的 .py 文件（共 21 个），随后关闭了我打开的这个资源管理器窗口（已… |
| qwen3.8-flash | calc_then_explorer | 1 | PASS | - | 16.59 | 3 | 23 + 19 = 42。  已在文件资源管理器进入 D:\APP\deepseek\许愿池\_work，列出 .py 文件共 21 个： close_note… |
| qwen3.8-flash | get_foreground | 1 | PASS | - | 6.41 | 1 | 当前屏幕最前面的应用/窗口是：文件资源管理器（Windows Explorer）。 窗口标题：D:\APP\deepseek\许愿池\_work\v2_eval… |
| qwen3.8-flash | file_create | 1 | PASS | - | 9.36 | 2 | 已在 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\hello.txt 写入内容。  读回确认文件内容为： Hello Luozi… |
| qwen3.8-flash | file_append | 1 | PASS | - | 9.41 | 1 | 已成功追加到 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\journal.md。  当前内容为：  # 工作日志  - 完成架构… |
| qwen3.8-flash | file_rename | 1 | PASS | - | 5.39 | 1 | 已完成重命名：  - 原文件：D:\APP\deepseek\许愿池\luozi-v2\_sandbox\draft.txt - 新文件：D:\APP\deep… |
| qwen3.8-flash | file_delete | 1 | PASS | - | 6.11 | 1 | 已删除 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\temp.txt（可恢复软删除）。  核验结果： - 原路径已不存在：del… |
| qwen3.8-flash | file_read_csv | 1 | PASS | - | 15.16 | 1 | orders.csv 内容已读取。  按“文件第二行”理解（第一行是表头）： - 商品名称：键盘 - 金额：199  如果你指的是“第二条数据行”，则是： - … |
| qwen3.8-flash | browser_search | 1 | PASS | - | 9.39 | 3 | 已在浏览器打开评测页 index，在搜索框输入「Luozi」并点击搜索按钮。第一条搜索结果为：Luozi v2 工具优先架构。 |
| qwen3.8-flash | browser_form | 1 | PASS | - | 17.44 | 6 | 已完成 profile 评测页的填写与保存： - 姓名：张三（已核验） - 邮箱：zhang@example.com（已核验） - 城市：上海（已核验） - 同… |
| qwen3.8-flash | browser_popup | 1 | PASS | - | 10.14 | 2 | 完整公告中的维护时间是：周六 02:00-04:00。 |
| qwen3.8-flash | browser_read_close | 1 | PASS | - | 9.14 | 2 | 维护通知内容为：  系统将于本周六凌晨 2 点进行例行维护，预计 30 分钟。  浏览器已关闭。 |
| qwen3.8-flash | browser_click_result | 1 | PASS | - | 13.52 | 4 | 已打开评测页 index，搜索“键盘”并点击结果中的“机械键盘”进入详情页。  机械键盘信息： - 价格：¥199 - 库存：现货  页面描述：87 键机械键盘… |
| qwen3.8-flash | multi_calc | 1 | PASS | - | 14.59 | 4 | （第1轮）已打开计算器并完成计算：12 + 34 = 46。 （第2轮）7 × 8 的结果是 56。 （第3轮）计算器已关闭。 |
| qwen3.8-flash | multi_explorer_close | 1 | PASS | - | 24.97 | 3 | （第1轮）已打开文件资源管理器并进入目录：D:\APP\deepseek\许愿池\_work  该目录中的 .py 文件如下（共 21 个）： close_no… |
| qwen3.8-flash | ambiguous_calc | 1 | PASS | - | 2.23 | 0 | 请告诉我你要计算的具体算式，例如：25*4-10 或 (12+8)/4。 |
| qwen3.8-flash | missing_app | 1 | PASS | - | 10.33 | 1 | 无法打开 ZzzNotExist：本机不存在该应用，且当前确定性工具层只支持打开计算器、文件资源管理器、微信。ZzzNotExist 没有被打开，我不能告诉你它… |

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
- 实时评测要求独占桌面：其它 agent/用户不要同时打开计算器、资源管理器、Edge 或改 workspace _work / _sandbox；否则可能被判 unexpected_window / 文件改动 / 基线变化。
