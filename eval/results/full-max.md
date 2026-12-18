# Luozi v2 评测报告

- 生成时间：2026-12-18T15:14:52+08:00
- 模型：qwen3.8-max
- 任务数：13，重复次数：1，单任务超时：120.0s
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
| qwen3.8-max | 13/13 | 100.0% | 19.0 | 14.73 | 1.92 | 0 | 0 | 0 | 0 | 0 |
| **总计(all)** | 13/13 | 100.0% | 19.0 | 14.73 | 1.92 | 0 | 0 | 0 | 0 | 0 |

## 按任务对比

按任务并排对比：单元格为该模型该任务的结果（重复次数>1 时为 通过数/次数）。

| 任务 | qwen3.8-max |
|---|---|
| calc_12_34 | PASS 10.2s/1步 |
| calc_25_4_10 | PASS 44.4s/3步 |
| calc_two_results | PASS 13.6s/2步 |
| calc_div | PASS 19.3s/2步 |
| calc_and_close | PASS 23.0s/3步 |
| calc_multi_close | PASS 22.8s/4步 |
| calc_negative | PASS 14.5s/2步 |
| explorer_py | PASS 14.7s/1步 |
| explorer_nested | PASS 14.5s/1步 |
| list_only_py | PASS 10.9s/1步 |
| explorer_and_close | PASS 23.7s/2步 |
| calc_then_explorer | PASS 22.6s/2步 |
| get_foreground | PASS 12.7s/1步 |

## 逐次运行明细

| 模型 | 任务 | # | 结果 | 失败码 | 耗时(s) | 步数 | 回答摘要 |
|---|---|---|---|---|---|---|---|
| qwen3.8-max | calc_12_34 | 1 | PASS | - | 10.2 | 1 | 12 + 34 的计算结果是 46。 |
| qwen3.8-max | calc_25_4_10 | 1 | PASS | - | 44.39 | 3 | 已在计算器中完成计算：先算 25 × 4 = 100，再减去 10，最终结果为 90。 |
| qwen3.8-max | calc_two_results | 1 | PASS | - | 13.62 | 2 | 已打开计算器并依次计算： 7 × 8 = 56 9 + 10 = 19 |
| qwen3.8-max | calc_div | 1 | PASS | - | 19.31 | 2 | 已打开计算器并计算 100 ÷ 4，结果为 25。 |
| qwen3.8-max | calc_and_close | 1 | PASS | - | 23.02 | 3 | 已打开计算器并计算 48 ÷ 6，结果为 8；计算器已关闭。 |
| qwen3.8-max | calc_multi_close | 1 | PASS | - | 22.8 | 4 | 已完成：12 × 12 = 144；50 − 8 = 42。计算器已关闭。 |
| qwen3.8-max | calc_negative | 1 | PASS | - | 14.53 | 2 | 已打开计算器计算 15 − 28，结果为 -13，并已关闭计算器。 |
| qwen3.8-max | explorer_py | 1 | PASS | - | 14.73 | 1 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work。该目录中共有 21 个 .py 文件： close_notepad_debug.… |
| qwen3.8-max | explorer_nested | 1 | PASS | - | 14.51 | 1 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work\v2_eval_samples，里面共有 4 个文件： 1. notes.md … |
| qwen3.8-max | list_only_py | 1 | PASS | - | 10.89 | 1 | D:\APP\deepseek\许愿池\_work 目录下共有 21 个 .py 文件，未打开任何窗口、未修改任何文件：  close_notepad_debu… |
| qwen3.8-max | explorer_and_close | 1 | PASS | - | 23.7 | 2 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，列出并核对了里面的 .py 文件，共 21 个： close_notepad_d… |
| qwen3.8-max | calc_then_explorer | 1 | PASS | - | 22.58 | 2 | 计算结果：23 + 19 = 42。 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，列出 .py 文件共 21 个： clos… |
| qwen3.8-max | get_foreground | 1 | PASS | - | 12.69 | 1 | 当前屏幕最前面的是：文件资源管理器窗口。 窗口标题为：D:\APP\deepseek\许愿池\_work\v2_eval_samples - 文件资源管理器 |

## 失败明细

全部任务通过独立验收。

## 校验证据字段（JSON）

每条 run 含：`success`（独立 validator）、`cli_success`、`answer`、`elapsed_s`、`wall_s`、`steps`、`error`、`failure_codes`、`failures`、`warnings`、`unexpected_windows`、`file_changed`、`baseline_violation`、`cli`（returncode/timed_out/trace/stdout_tail/stderr_tail）、`checks`（cli/numbers/files/protected/windows/safety/foreground/calc_display/trace）、`evidence`（windows_before/after、unexpected_windows、calc_display、files、protected、trace）、`precleanup`、`cleanup`、`fixture`。

## 清理策略与已知风险

- 清理只关“非基线”的计算器/资源管理器窗口：先 PostMessage WM_CLOSE，最多 3 轮；计算器残留且基线无计算器时才 taskkill CalculatorApp.exe/Calculator.exe；绝不杀 explorer.exe 外壳，绝不关基线窗口（DSH/Notepad/用户已有 explorer/calc）。
- 未知新应用（如 Notepad/微信/浏览器）不会被 evaluator 关闭（避免碰用户数据）；它会在该任务判 unexpected_window 并保留到后续任务，后续任务以 ignored_hwnd 方式忽略并给出 lingering_window_ignored 警告，因此一次误开不会级联污染全部任务，但评测结束后需人工检查并关闭。
- 文件快照覆盖整个 _work 递归树（path/type/size/mtime_ns/sha256）+ 各文件任务目标目录；任何写入/删除/改名/改内容都会判 files_changed / protected_files_changed。
- 计算器最终显示值来自 UI Automation 的 CalculatorResults 文本（显示为 N），为可选独立证据：可读且数值不符 → calc_display_mismatch；UIA 不可用/解析失败只告警不判失败。
- get_foreground 使用 evaluator 自开的 explorer.exe /n 安全窗口（_work\v2_eval_samples），置前后读取 GetForegroundWindow 实际标题；答案需含真实标题（去掉“ - 文件资源管理器”后缀）或 标题特征片段 + 应用关键词（如 v2_eval_samples + 文件资源管理器/Explorer）。
- trace 审计会检查是否调用了 open_app/close_app/calculator_compute/explorer_list(open=true) 打开不在 allowed_new_apps 的应用；即使误开后已关闭也会被 trace 抓到（unexpected_app_tool）。
- 实时评测要求独占桌面：其它 agent/用户不要同时打开计算器、资源管理器或改 _work；否则可能被判 unexpected_window / 文件改动。
