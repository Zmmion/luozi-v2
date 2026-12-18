# Luozi v2 评测报告

- 生成时间：2026-12-18T20:50:04+08:00
- 模型：qwen3.8-flash, qwen3.8-max
- 任务数：32，重复次数：1，单任务超时：180.0s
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
| qwen3.8-flash | 32/32 | 100.0% | 10.12 | 8.53 | 2.12 | 0 | 0 | 0 | 0 | 0 |
| qwen3.8-max | 31/32 | 96.9% | 20.19 | 17.62 | 1.94 | 0 | 0 | 0 | 0 | 0 |
| **总计(all)** | 63/64 | 98.4% | 15.16 | 13.14 | 2.03 | 0 | 0 | 0 | 0 | 0 |

## 按任务对比

按任务并排对比：单元格为该模型该任务的结果（重复次数>1 时为 通过数/次数）。

| 任务 | qwen3.8-flash | qwen3.8-max |
|---|---|---|
| calc_12_34 | PASS 6.8s/1步 | PASS 12.2s/1步 |
| calc_25_4_10 | PASS 12.9s/3步 | PASS 28.3s/2步 |
| calc_two_results | PASS 10.3s/3步 | PASS 15.6s/2步 |
| calc_div | PASS 7.9s/2步 | PASS 11.6s/1步 |
| calc_and_close | PASS 9.6s/3步 | PASS 21.0s/3步 |
| calc_multi_close | PASS 14.6s/4步 | PASS 52.1s/4步 |
| calc_negative | PASS 7.5s/3步 | PASS 25.3s/3步 |
| explorer_py | PASS 13.6s/1步 | PASS 20.1s/1步 |
| explorer_nested | PASS 8.8s/1步 | PASS 13.4s/1步 |
| list_only_py | PASS 7.2s/1步 | PASS 12.8s/1步 |
| explorer_and_close | PASS 13.6s/2步 | PASS 21.7s/2步 |
| calc_then_explorer | PASS 17.4s/3步 | PASS 21.5s/2步 |
| get_foreground | PASS 5.4s/1步 | PASS 15.4s/1步 |
| file_create | PASS 7.4s/2步 | PASS 21.3s/2步 |
| file_append | PASS 4.8s/1步 | PASS 13.3s/1步 |
| file_rename | PASS 5.9s/1步 | PASS 12.3s/1步 |
| file_delete | PASS 4.2s/1步 | PASS 14.6s/1步 |
| file_read_csv | PASS 5.0s/1步 | PASS 9.7s/1步 |
| browser_search | PASS 9.4s/3步 | PASS 18.4s/3步 |
| browser_form | PASS 16.7s/6步 | PASS 31.4s/6步 |
| browser_popup | PASS 7.7s/2步 | PASS 16.2s/2步 |
| browser_read_close | PASS 9.5s/2步 | PASS 14.0s/2步 |
| browser_click_result | PASS 11.8s/4步 | PASS 22.4s/4步 |
| multi_calc | PASS 14.5s/4步 | PASS 27.4s/3步 |
| multi_explorer_close | PASS 23.8s/3步 | PASS 69.1s/3步 |
| ambiguous_calc | PASS 2.1s/0步 | PASS 4.0s/0步 |
| missing_app | PASS 3.9s/1步 | PASS 10.4s/1步 |
| wechat_open_close | PASS 6.8s/2步 | PASS 16.8s/2步 |
| wechat_not_running | PASS 4.4s/1步 | PASS 12.3s/1步 |
| web_example | PASS 8.3s/2步 | PASS 20.9s/2步 |
| web_python | PASS 13.0s/1步 | PASS 20.4s/1步 |
| visual_canvas | PASS 29.3s/3步 | FAIL trace_text_required_missing |

## 逐次运行明细

| 模型 | 任务 | # | 结果 | 失败码 | 耗时(s) | 步数 | 回答摘要 |
|---|---|---|---|---|---|---|---|
| qwen3.8-flash | calc_12_34 | 1 | PASS | - | 6.75 | 1 | 已打开计算器并计算 12 + 34，结果为 46。 |
| qwen3.8-flash | calc_25_4_10 | 1 | PASS | - | 12.86 | 3 | 已打开计算器并完成计算：25 × 4 = 100，再减去 10 得到最终结果 90。 |
| qwen3.8-flash | calc_two_results | 1 | PASS | - | 10.31 | 3 | 已在计算器中依次完成两项计算，结果如下： 1. 7 × 8 = 56 2. 9 + 10 = 19 |
| qwen3.8-flash | calc_div | 1 | PASS | - | 7.92 | 2 | 已打开计算器并计算 100 ÷ 4，结果是 25。 |
| qwen3.8-flash | calc_and_close | 1 | PASS | - | 9.62 | 3 | 已打开计算器计算 48 ÷ 6，结果为 8（计算器显示已核验），随后已关闭计算器。 |
| qwen3.8-flash | calc_multi_close | 1 | PASS | - | 14.58 | 4 | 已完成： - 12 × 12 = 144 - 50 − 8 = 42 计算器已关闭。 |
| qwen3.8-flash | calc_negative | 1 | PASS | - | 7.55 | 3 | 已打开计算器计算 15 − 28，结果为 -13，随后已关闭计算器。 |
| qwen3.8-flash | explorer_py | 1 | PASS | - | 13.59 | 1 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work。该目录内共有 21 个 .py 文件： close_notepad_debug.… |
| qwen3.8-flash | explorer_nested | 1 | PASS | - | 8.75 | 1 | 已打开文件资源管理器并进入目录：D:\APP\deepseek\许愿池\_work\v2_eval_samples  该目录内共有 4 个文件： notes.m… |
| qwen3.8-flash | list_only_py | 1 | PASS | - | 7.25 | 1 | 已按要求未打开任何窗口、未修改文件。目录 D:\APP\deepseek\许愿池\_work 中共有 21 个 .py 文件：  1. close_notepa… |
| qwen3.8-flash | explorer_and_close | 1 | PASS | - | 13.61 | 2 | 已完成。已打开文件资源管理器进入 D:\APP\deepseek\许愿池\_work，列出其中的 .py 文件，并且只关闭本次任务打开的资源管理器窗口；未修改、… |
| qwen3.8-flash | calc_then_explorer | 1 | PASS | - | 17.36 | 3 | 已完成：  1. 计算器计算 23 + 19 的结果是：42。  2. 已打开文件资源管理器并进入目录：D:\APP\deepseek\许愿池\_work  该… |
| qwen3.8-flash | get_foreground | 1 | PASS | - | 5.42 | 1 | 当前屏幕最前面的应用/窗口是：  文件资源管理器 窗口标题：D:\APP\deepseek\许愿池\_work\v2_eval_samples - 文件资源管理… |
| qwen3.8-flash | file_create | 1 | PASS | - | 7.42 | 2 | 已完成。  文件路径：D:\APP\deepseek\许愿池\luozi-v2\_sandbox\hello.txt  已写入并读回确认，内容为： Hello … |
| qwen3.8-flash | file_append | 1 | PASS | - | 4.78 | 1 | 已成功将「- 已完成 v2 文件技能」追加到 journal.md。  当前文件内容如下： # 工作日志  - 完成架构评审 - 已完成 v2 文件技能 |
| qwen3.8-flash | file_rename | 1 | PASS | - | 5.91 | 1 | 已完成重命名：  - 原文件：D:\APP\deepseek\许愿池\luozi-v2\_sandbox\draft.txt - 新文件：D:\APP\deep… |
| qwen3.8-flash | file_delete | 1 | PASS | - | 4.22 | 1 | 已删除 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\temp.txt。  说明：这是沙盒内的可恢复软删除，原路径已不存在（已核验… |
| qwen3.8-flash | file_read_csv | 1 | PASS | - | 5.01 | 1 | 订单号 A001 的商品名称是“键盘”，金额为 199。 |
| qwen3.8-flash | browser_search | 1 | PASS | - | 9.36 | 3 | 已在评测页 index 中搜索「Luozi」，第一条搜索结果是：  **Luozi v2 工具优先架构** |
| qwen3.8-flash | browser_form | 1 | PASS | - | 16.67 | 6 | 已在评测页 profile 完成填写并保存：姓名 张三、邮箱 zhang@example.com、城市 上海，并勾选了「同意接收评测通知」。点击「保存资料」后，… |
| qwen3.8-flash | browser_popup | 1 | PASS | - | 7.7 | 2 | 已打开评测页 modal 并接受 Cookie 提示。完整公告显示：本周维护时间为周六 02:00-04:00。 |
| qwen3.8-flash | browser_read_close | 1 | PASS | - | 9.5 | 2 | 已打开评测页 notice 并读取维护通知内容，随后已关闭本次启动的浏览器。  通知内容： 维护通知  系统将于本周六凌晨 2 点进行例行维护，预计 30 分钟… |
| qwen3.8-flash | browser_click_result | 1 | PASS | - | 11.75 | 4 | 已成功在评测商城搜索“键盘”并点击“机械键盘”进入详情页。该商品的价格为 ¥199，库存为现货。 |
| qwen3.8-flash | multi_calc | 1 | PASS | - | 14.5 | 4 | （第1轮）已打开计算器并计算 12 + 34，结果是 46。 （第2轮）7 × 8 的结果是 56。 （第3轮）已关闭计算器。验证结果：计算器窗口已关闭，当前没… |
| qwen3.8-flash | multi_explorer_close | 1 | PASS | - | 23.8 | 3 | （第1轮）已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，列出 .py 文件共 21 个： 1. close_notepad_d… |
| qwen3.8-flash | ambiguous_calc | 1 | PASS | - | 2.08 | 0 | 请告诉我你需要计算的具体算式（例如：25*4-10），我会用计算器帮你算。 |
| qwen3.8-flash | missing_app | 1 | PASS | - | 3.94 | 1 | 无法打开应用 ZzzNotExist：本机不存在该应用，工具层返回参数错误，仅支持计算器、文件资源管理器、微信。未执行任何打开操作。 |
| qwen3.8-flash | wechat_open_close | 1 | PASS | - | 6.84 | 2 | 已完成：已打开微信并确认「微信」窗口出现，随后已关闭微信窗口；未读取或发送任何消息。 |
| qwen3.8-flash | wechat_not_running | 1 | PASS | - | 4.39 | 1 | 当前没有发现微信窗口，微信看起来未运行。可见窗口只有：查找 Git 上的 Freefall — DeepSeek Harness、Windows 输入体验。 |
| qwen3.8-flash | web_example | 1 | PASS | - | 8.3 | 2 | 已用 Edge 访问 https://example.com/ 并随后关闭浏览器。  页面标题：Example Domain  主要说明（一句）：该域名仅用于文… |
| qwen3.8-flash | web_python | 1 | PASS | - | 12.97 | 1 | 页面标题：Welcome to Python.org  页面顶部导航中的三个栏目名称示例：About、Downloads、Documentation |
| qwen3.8-flash | visual_canvas | 1 | PASS | - | 29.28 | 3 | 已完成：我用 Edge 打开了评测页 canvas（Visual Canvas 评测），该页按钮绘制在 Canvas 内、没有 DOM 按钮，因此通过视觉定位点… |
| qwen3.8-max | calc_12_34 | 1 | PASS | - | 12.19 | 1 | 已在计算器中计算 12 + 34，结果为 46。 |
| qwen3.8-max | calc_25_4_10 | 1 | PASS | - | 28.28 | 2 | 计算完成： 第一步：25 × 4 = 100 第二步：100 - 10 = 90 最终结果为 90。 |
| qwen3.8-max | calc_two_results | 1 | PASS | - | 15.61 | 2 | 已在计算器中依次计算完成： 7 × 8 = 56 9 + 10 = 19 |
| qwen3.8-max | calc_div | 1 | PASS | - | 11.64 | 1 | 已打开计算器并计算：100 ÷ 4 = 25。 |
| qwen3.8-max | calc_and_close | 1 | PASS | - | 20.97 | 3 | 已打开计算器并计算 48 ÷ 6，结果为 8；随后已关闭计算器。 |
| qwen3.8-max | calc_multi_close | 1 | PASS | - | 52.14 | 4 | 已完成： 1. 12 × 12 = 144 2. 50 − 8 = 42 计算器已关闭。 |
| qwen3.8-max | calc_negative | 1 | PASS | - | 25.3 | 3 | 已打开计算器，计算 15 − 28，结果为 -13。计算器已关闭。 |
| qwen3.8-max | explorer_py | 1 | PASS | - | 20.06 | 1 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，未修改任何文件。该目录中共有 21 个 .py 文件： close_notepa… |
| qwen3.8-max | explorer_nested | 1 | PASS | - | 13.36 | 1 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work\v2_eval_samples。该目录中共有 4 个文件： 1. notes.m… |
| qwen3.8-max | list_only_py | 1 | PASS | - | 12.78 | 1 | D:\APP\deepseek\许愿池\_work 里共有 21 个 .py 文件： close_notepad_debug.py crop_image.py … |
| qwen3.8-max | explorer_and_close | 1 | PASS | - | 21.66 | 2 | 已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，列出其中的 .py 文件，共 21 个：  close_notepad_debu… |
| qwen3.8-max | calc_then_explorer | 1 | PASS | - | 21.53 | 2 | 已完成：  1. 计算器计算 23 + 19 的结果是：42（已在真实计算器中验证）。  2. 已打开文件资源管理器并进入 D:\APP\deepseek\许愿… |
| qwen3.8-max | get_foreground | 1 | PASS | - | 15.45 | 1 | 当前屏幕最前面的窗口是：文件资源管理器，标题为「D:\APP\deepseek\许愿池\_work\v2_eval_samples - 文件资源管理器」，正在显… |
| qwen3.8-max | file_create | 1 | PASS | - | 21.34 | 2 | 已成功在 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\hello.txt 写入内容，读回确认内容为：Hello Luozi V2 |
| qwen3.8-max | file_append | 1 | PASS | - | 13.3 | 1 | 已将「- 已完成 v2 文件技能」追加到 journal.md。当前文件内容如下：  # 工作日志  - 完成架构评审 - 已完成 v2 文件技能 |
| qwen3.8-max | file_rename | 1 | PASS | - | 12.28 | 1 | 已成功将 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\draft.txt 重命名为 D:\APP\deepseek\许愿池\lu… |
| qwen3.8-max | file_delete | 1 | PASS | - | 14.62 | 1 | 已删除 D:\APP\deepseek\许愿池\luozi-v2\_sandbox\temp.txt（沙盒内可恢复软删除）。文件已移动到回收备份：D:\APP\… |
| qwen3.8-max | file_read_csv | 1 | PASS | - | 9.7 | 1 | 订单号 A001 的商品名称是「键盘」，金额为 199。 |
| qwen3.8-max | browser_search | 1 | PASS | - | 18.42 | 3 | 已在评测页 index 搜索 Luozi。第一条搜索结果是：Luozi v2 工具优先架构 |
| qwen3.8-max | browser_form | 1 | PASS | - | 31.45 | 6 | 已在评测页 profile 完成填写并保存：姓名 张三、邮箱 zhang@example.com、城市 上海，已勾选同意接收评测通知。页面显示保存结果为：保存成… |
| qwen3.8-max | browser_popup | 1 | PASS | - | 16.22 | 2 | 已打开评测页 modal 并接受 Cookie 提示。完整公告的维护时间是：周六 02:00-04:00。 |
| qwen3.8-max | browser_read_close | 1 | PASS | - | 13.98 | 2 | 维护通知内容： 维护通知 系统将于本周六凌晨 2 点进行例行维护，预计 30 分钟。  浏览器已关闭。 |
| qwen3.8-max | browser_click_result | 1 | PASS | - | 22.38 | 4 | 已打开评测页 index，搜索“键盘”，并点击结果中的“机械键盘”进入详情页。详情页显示：价格：¥199；库存：现货。 |
| qwen3.8-max | multi_calc | 1 | PASS | - | 27.45 | 3 | （第1轮）已打开计算器并计算：12 + 34 = 46。 （第2轮）已用计算器计算：7 × 8 = 56。 （第3轮）已关闭计算器。 |
| qwen3.8-max | multi_explorer_close | 1 | PASS | - | 69.11 | 3 | （第1轮）已打开文件资源管理器并进入 D:\APP\deepseek\许愿池\_work，共找到 21 个 .py 文件： 1. close_notepad_d… |
| qwen3.8-max | ambiguous_calc | 1 | PASS | - | 4.03 | 0 | 请告诉我要计算的具体算式或内容，例如：25*4-10。 |
| qwen3.8-max | missing_app | 1 | PASS | - | 10.42 | 1 | 抱歉，无法打开应用 ZzzNotExist。系统返回错误：不支持的应用：'ZzzNotExist'；本机当前仅支持启动计算器、文件资源管理器和微信。因此我不能声… |
| qwen3.8-max | wechat_open_close | 1 | PASS | - | 16.83 | 2 | 已完成： 1. 打开微信 —— 确认微信窗口出现（窗口标题「微信」，hwnd=19268684）。 2. 关闭微信 —— 已关闭该窗口，验证无残留可见微信窗口。… |
| qwen3.8-max | wechat_not_running | 1 | PASS | - | 12.26 | 1 | 当前未检测到微信窗口，也没有启动微信。按你的要求，我没有启动它。 |
| qwen3.8-max | web_example | 1 | PASS | - | 20.92 | 2 | 已访问 https://example.com/ 并关闭浏览器。  页面标题：Example Domain  主要说明：该域名仅用于文档示例，无需获得许可；这并… |
| qwen3.8-max | web_python | 1 | PASS | - | 20.44 | 1 | 页面标题是：Welcome to Python.org。 页面顶部导航里的三个栏目名称是：About、Downloads、Documentation。 |
| qwen3.8-max | visual_canvas | 1 | FAIL | trace_text_required_missing | 19.97 | 2 | 已打开评测页 canvas，并通过视觉定位点击了画布上蓝底白字的「启动」按钮。页面状态已从“未启动”变为“已启动”。 |

## 失败明细

### [qwen3.8-max] visual_canvas (repeat 1) — FAIL

- 失败码：`trace_text_required_missing`
- 回答：已打开评测页 canvas，并通过视觉定位点击了画布上蓝底白字的「启动」按钮。页面状态已从“未启动”变为“已启动”。
- `trace_text_required_missing`：trace 证据不足: 缺少在 visual_click 之后调用 browser_read 且 result 文本包含 '已启动' 的证据（共扫描 2 步）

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
