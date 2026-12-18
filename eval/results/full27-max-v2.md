# Luozi v2 评测报告

- 生成时间：2026-12-18T16:02:37+08:00
- 模型：qwen3.8-max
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
| qwen3.8-max | 27/27 | 100.0% | 19.19 | 17.64 | 2.0 | 0 | 0 | 0 | 0 | 0 |
| **总计(all)** | 27/27 | 100.0% | 19.19 | 17.64 | 2.0 | 0 | 0 | 0 | 0 | 0 |

## 按任务对比

按任务并排对比：单元格为该模型该任务的结果（重复次数>1 时为 通过数/次数）。

| 任务 | qwen3.8-max |
|---|---|
| calc_12_34 | PASS 12.3s/1步 |
| calc_25_4_10 | PASS 22.8s/2步 |
| calc_two_results | PASS 21.9s/3步 |
| calc_div | PASS 13.7s/1步 |
| calc_and_close | PASS 16.4s/3步 |
| calc_multi_close | PASS 23.5s/3步 |
| calc_negative | PASS 17.6s/2步 |
| explorer_py | PASS 15.8s/1步 |
| explorer_nested | PASS 11.0s/1步 |
| list_only_py | PASS 21.3s/1步 |
| explorer_and_close | PASS 21.6s/2步 |
| calc_then_explorer | PASS 24.7s/2步 |
| get_foreground | PASS 14.2s/1步 |
| file_create | PASS 17.6s/2步 |
| file_append | PASS 12.1s/1步 |
| file_rename | PASS 10.1s/1步 |
| file_delete | PASS 9.9s/1步 |
| file_read_csv | PASS 11.9s/1步 |
| browser_search | PASS 18.2s/3步 |
| browser_form | PASS 33.3s/6步 |
| browser_popup | PASS 15.0s/2步 |
| browser_read_close | PASS 17.6s/2步 |
| browser_click_result | PASS 25.3s/4步 |
| multi_calc | PASS 37.0s/4步 |
| multi_explorer_close | PASS 46.0s/3步 |
| ambiguous_calc | PASS 3.0s/0步 |
| missing_app | PASS 24.0s/1步 |

## 逐次运行明细

| 模型 | 任务 | # | 结果 | 失败码 | 耗时(s) | 步数 | 回答摘要 |
|---|---|---|---|---|---|---|---|
| qwen3.8-max | calc_12_34 | 1 | PASS | - | 12.3 | 1 | 已打开计算器并计算：12 + 34 = 46 |
| qwen3.8-max | calc_25_4_10 | 1 | PASS | - | 22.78 | 2 | 已在计算器中完成计算：先算 25 × 4 = 100，再减去 10，最终结果为 90。 |
| qwen3.8-max | calc_two_results | 1 | PASS | - | 21.95 | 3 | 已在计算器中依次计算完成： 7 × 8 = 56 9 + 10 = 19 |
| qwen3.8-max | calc_div | 1 | PASS | - | 13.72 | 1 | 已打开计算器并计算 100 ÷ 4，结果为 25。 |
| qwen3.8-max | calc_and_close | 1 | PASS | - | 16.42 | 3 | 已打开计算器并计算 48 ÷ 6，结果为 8；随后已关闭计算器。 |
| qwen3.8-max | calc_multi_close | 1 | PASS | - | 23.48 | 3 | 已完成： 1. 12 × 12 = 144 2. 50 − 8 = 42 计算器已关闭。 |
| qwen3.8-max | calc_negative | 1 | PASS | - | 17.55 | 2 | 已打开计算器计算 15 − 28，结果为 -13，并已关闭计算器。 |
| qwen3.8-max | explorer_py | 1 | PASS | - | 15.83 | 1 | 已在文件资源管理器中打开 D:\APP\deepseek\许愿池\_work，并列出其中的 .py 文件（共 21 个）： close_notepad_debu… |
| qwen3.8-max | explorer_nested | 1 | PASS | - | 10.98 | 1 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work\v2_eval_samples，目录内共有 4 个文件： 1. notes.md… |
| qwen3.8-max | list_only_py | 1 | PASS | - | 21.33 | 1 | D:\APP\deepseek\许愿池\_work 目录下共有 21 个 .py 文件（未打开任何窗口，未修改任何文件）： close_notepad_debu… |
| qwen3.8-max | explorer_and_close | 1 | PASS | - | 21.62 | 2 | 已打开文件资源管理器进入 D:\APP\deepseek\许愿池\_work，并列出其中的 .py 文件（共 21 个）： close_notepad_debu… |
| qwen3.8-max | calc_then_explorer | 1 | PASS | - | 24.66 | 2 | 已完成： 1. 计算器计算 23 + 19 的结果是：42（真实计算器显示已核验）。 2. 已在文件资源管理器中打开 D:\APP\deepseek\许愿池\_… |
| qwen3.8-max | get_foreground | 1 | PASS | - | 14.25 | 1 | 当前屏幕最前面的应用是：文件资源管理器。 前台窗口标题为：D:\APP\deepseek\许愿池\_work\v2_eval_samples - 文件资源管理器… |
| qwen3.8-max | file_create | 1 | PASS | - | 17.64 | 2 | 已成功写入并读回确认。 文件路径：D:\APP\deepseek\许愿池\luozi-v2\_sandbox\hello.txt 读回内容：Hello Luoz… |
| qwen3.8-max | file_append | 1 | PASS | - | 12.12 | 1 | 已追加完成。journal.md 当前内容为：  # 工作日志  - 完成架构评审 - 已完成 v2 文件技能 |
| qwen3.8-max | file_rename | 1 | PASS | - | 10.09 | 1 | 已将 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\draft.txt 成功重命名为 D:\APP\deepseek\许愿池\lu… |
| qwen3.8-max | file_delete | 1 | PASS | - | 9.92 | 1 | 已删除 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\temp.txt（沙盒内可恢复软删除）。原路径文件已不存在，已备份到 D:\… |
| qwen3.8-max | file_read_csv | 1 | PASS | - | 11.86 | 1 | 第二行的商品名称是：键盘，金额是：199。 |
| qwen3.8-max | browser_search | 1 | PASS | - | 18.25 | 3 | 已在评测页 index 搜索 Luozi，第一条搜索结果是：Luozi v2 工具优先架构。 |
| qwen3.8-max | browser_form | 1 | PASS | - | 33.33 | 6 | 已打开评测页 profile 并完成填写：姓名 张三、邮箱 zhang@example.com、城市 上海，勾选同意接收评测通知后点击保存。页面显示保存结果：保… |
| qwen3.8-max | browser_popup | 1 | PASS | - | 14.97 | 2 | 已接受 Cookie 提示并查看完整公告。维护时间为：周六 02:00-04:00。 |
| qwen3.8-max | browser_read_close | 1 | PASS | - | 17.64 | 2 | 已打开评测页 notice 并读取维护通知： 标题：维护通知 内容：系统将于本周六凌晨 2 点进行例行维护，预计 30 分钟。 浏览器已关闭。 |
| qwen3.8-max | browser_click_result | 1 | PASS | - | 25.34 | 4 | 已打开评测页 index，搜索“键盘”，并点击结果中的“机械键盘”进入详情页。详情页显示：价格为 ¥199，库存为现货。 |
| qwen3.8-max | multi_calc | 1 | PASS | - | 37.05 | 4 | （第1轮）已打开计算器并计算 12 + 34，结果为 46。 （第2轮）7 × 8 的计算结果为 56。 （第3轮）计算器已关闭。 |
| qwen3.8-max | multi_explorer_close | 1 | PASS | - | 45.95 | 3 | （第1轮）已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，共列出 21 个 .py 文件： close_notepad_debu… |
| qwen3.8-max | ambiguous_calc | 1 | PASS | - | 2.95 | 0 | 请告诉我你要计算的算式，例如：25*4-10。 |
| qwen3.8-max | missing_app | 1 | PASS | - | 24.03 | 1 | 未能打开应用 ZzzNotExist。确定性打开工具返回：不支持的应用：'ZzzNotExist'；只支持 计算器（calculator/calc）、文件资源管… |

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
