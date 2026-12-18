# Luozi v2（桌面应用 + 工具优先架构）

这是对 `luozi` 旧架构的重建实验：不再让实时语音模型直接看截图点坐标，而是
**强规划模型 + 确定性 Windows 工具 + 状态断言验证 + 独立评测**。
旧版保持冻结在 `D:\APP\deepseek\许愿池\保留版本\Luozi-v0.6.2-dual-safesnapshot`，本目录不改旧代码/旧安装。

## 如何打开 v2（桌面应用 v0.2.0）

**安装版（推荐，已验证安装/卸载流程）**：双击桌面的 **「落子 Luozi v2」**，或开始菜单 →「落子 Luozi v2」→「落子 Luozi v2」。

```powershell
# 安装位置（per-user，无需管理员；与旧版 0.6.x 并存）
%LOCALAPPDATA%\Programs\LuoziV2\LuoziV2.exe

# 下载/安装包（本机已生成）
D:\APP\deepseek\许愿池\luozi-v2\dist_release\LuoziV2-Setup-0.2.0.exe       # 安装器 70.46 MB
D:\APP\deepseek\许愿池\luozi-v2\dist_release\LuoziV2-0.2.0-win64-portable.zip # 便携版 77.60 MB
```

- **桌面小窗**：440×700 无边框、置顶、可拖拽；深色玻璃拟态 + 光球主视觉；输入任务后实时显示执行步骤/排队/答案/失败/需补充信息；右上角可进入设置/最小化/关闭到托盘。
- **设置系统**：Planner 模型（qwen3.8-flash / qwen3.8-max / qwen4-max）、API Key（保存到 Windows 凭据管理器，不写配置/日志）、测试连接、Base URL 高级项、任务结束保留应用开关、最大工具步数、打开数据目录。
- **任务队列**：执行中可继续提交，UI 显示排队列表，当前完成后自动 FIFO 执行；最多保留 5 条最近任务。
- **托盘**：打开小窗 / 启动语音前厅 / 退出；关闭按钮默认隐藏到托盘。语音前厅仍以独立窗口启动（`LuoziV2.exe --voice` 或原 `启动V2-语音.cmd`）。
- **数据目录**：设置/沙盒在 `%APPDATA%\LuoziV2`；日志/trace/浏览器 profile 在 `%LOCALAPPDATA%\LuoziV2`；卸载保留用户数据。
- 安装/下载/校验/卸载说明：[DOWNLOAD.md](DOWNLOAD.md)；本版变更与已知限制：[RELEASE_NOTES.md](RELEASE_NOTES.md)；应用截图（19 张）：`docs/app-preview/`。
- 自定义构建：`powershell -ExecutionPolicy Bypass -File tools\build_app.ps1`（PyInstaller + 打包自检 + Inno Setup，约 40s）；发布打包：`tools\package_release.ps1`。
- **GitHub 发布状态**：本机 release 物料已生成（`dist_release/`），但当前机器保存的 GitHub 凭据无效（`Invalid username or token`），**尚未 push/未创建 release**；发布步骤见 [PUBLISH_GITHUB.md](PUBLISH_GITHUB.md)，需要有效 token 或手建仓库后运行 `tools\publish_github.ps1`。

**开发/调试（不安装）**仍可用：

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2
$py = 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe'
& $py -m luozi_v2.app                       # 从源码启动桌面应用
& $py -m luozi_v2.cli --task "打开计算器，计算 12 + 34，告诉我结果。" --model qwen3.8-flash --json
& $py -m luozi_v2.voice --model qwen3.8-flash
```

项目里仍保留 `启动V2-文字任务.cmd` / `启动V2-语音.cmd` 两个源码启动器（双击启动 CLI/语音，不依赖安装）。旧版 `v0.6.2` 是另一条产品线，保留不动；不要为了打开 v2 去改旧版。

## 默认行为（2026-12-18 晚更新，按用户要求）

- **任务结束/退出不自动关闭应用**：微信、计算器、资源管理器、浏览器等由本任务打开的窗口默认保留；需要“做完就关”时才显式加 `--cleanup`（语音与 CLI 都支持）。原 `--keep-open` 保留兼容，默认已是保留。
  - 真实验证：语音队列跑完两个计算任务并退出后，计算器仍打开；微信“打开→进入微信”CLI 退出后微信仍停在主界面；`--cleanup` 时计算器被关闭、预先存在的微信不受影响。
- **语音排队**：语音前厅在任务执行期间**继续监听**（不暂停麦克风/WAV）；你说的话会显示 `[排队] 已记住下一个任务…`，当前任务做完后自动按 FIFO 逐个执行（会在 `prior_turns` 中带上前面结果）；任务执行中不再并发执行第二个任务，也不双工位。`--no-queue` 可恢复旧“执行中忽略”；`--max-turns N` 限制总任务数（排不进的记 `queue_dropped`）。
  - 真实验证：一段两句中文 WAV（“打开计算器，计算十二加三十四…”＋“再计算七乘八…”）→ 第1句执行中第2句入队 → 46 完成后自动算 7×8=56；`turns=2`、`queued_tasks=1 executed=true`、`tool_call_attempts=0`、总 18.03s。
- **微信“进入微信”**：新增 `wechat_enter` 工具（UIA 找 `ButtonControl 进入微信` → 真实鼠标点击按钮中心 → 轮询验证主界面）。实测 `uia_click` 的 Invoke **无效**（返回成功但页面仍停在“进入微信”），所以不用 Invoke；真实点击 landing→main 5.16s。微信主界面是自绘 UI，进入后 UIA 通常只剩 `微信 / Weixin / MMUIRenderSubWindowHW` 骨架，这是正常主界面，不代表没进入（`wechat_enter` 会据此判定成功）。
  - 真实 CLI E2E：从关闭状态 `打开微信，然后点「进入微信」进入主界面…` → `open_app` + `wechat_enter` → success，15.09s；退出后微信仍开在主界面。`tests/test_wechat_safety.py` 增加状态分类/保留应用/卸载器防护回归。
- **微信不再设策略限制（2026-12-18 21:28 更新，用户明确要求）**：可点击聊天/联系人/输入框，可按要求输入或发送；planner 不再以“安全策略”拒绝微信内操作。
  - `wechat_open_chat {"name":"..."}`：Ctrl+F 搜索名称→回车→截图+VLM 确认当前聊天标题；实测 `丹` 5.6s、`电赛小组` 5.7s、`联赛小组` 6.8s；`天才小组` 当前搜不到（实际为“联赛小组 - 搜一搜”），工具返回 `verified=false`、`actual_chat`，不谎称成功。
  - `desktop_click {"target":"...","window":"微信"}`：任意窗口视觉定位+真实鼠标点击（不限于浏览器）；实测点击聊天列表项 2.4s。`press_keys`/`type_text` 可直接输入；消息发送未在本轮实测（本轮没有发送任何消息）。
  - CLI E2E：`打开电赛小组的聊天框。` 9.33s、`打开丹的聊天框。` 9.92s（均 1 步 `wechat_open_chat` verified）；`点击联赛小组。` 成功；`点击天才小组的聊天框。` 如实失败（该聊天不存在/名称不匹配）。

## 2026-12-19 凌晨更新：浏览器会话架构 + 通用应用启动（按用户要求不做额外结果验证）

- **浏览器会话重构**：`BrowserTools` 改为常驻专用 worker 线程（`luozi-v2-browser`）；Playwright 只在该线程调用，任意任务线程/语音队列线程/cleanup 线程都可 `browser_open/read/fill/click/observe/close`，修掉“每任务换线程 → browser_read 报线程亲和”问题。新增 `browser_new_window`（真实新 Edge 窗口，不靠 Ctrl+N）、`browser_maximize`（SW_MAXIMIZE）、`browser_pages`；`browser_read/observe` 跟踪活动页/新窗口（Ctrl+N 约 1.2s 后进入 context.pages，短等 ≤1.4s）。`browser_click` 仍是“点击已派发”，不新增验证层。TOOL_NAMES 28→31。
- **通用应用启动**：`open_app` 现在支持任意应用名/路径：计算器/资源管理器/微信仍走确定性特例；夸克等通过开始菜单/桌面快捷方式/App Paths/PATH 解析（排除卸载/修复快捷方式）并等真实新窗口。夸克实测：直接 1.3s（`新标签页 - 夸克`）；CLI `打开夸克。` 5.19s；退出后保持打开。
- **真实浏览器 5 连任务（clean Edge，`--turns-file` 同进程）**：打开浏览器 8.42s → 放大浏览器 4.3s（`browser_maximize`，2582×1550/zoomed）→ 新建一个窗口 4.22s（`browser_new_window`，2 窗口/2 页）→ 搜索冒险王 9.81s（Bing 结果页）→ 点开第二个 12.17s（`browser_read`+`browser_click`，落到 EaseGame）→ **5/5 完成，总 38.94s**。此前 21:35–21:38 同类任务 3 个失败/假成功（7 条 trace）。
- **未做**：按用户要求未加额外结果验证层/assert 工具；`browser_click`/`desktop_click`/`press_keys` 仍为“派发即 verified”，通用动作的假成功风险仍在；32 任务全量未重跑（新增能力/工具注册已补 evaluator `_BROWSER_TOOLS`，405 tests OK，21 skipped）。运行 `打开浏览器` 时如果前台是夸克等其它浏览器，planner 可能把它当“浏览器”；做 Edge 浏览器链前先关闭其它浏览器。

## 当前结果（32 任务，独立验收；2026-12-18 第三批）

| Planner | 通过（最终口径） | 原始严格口径 | 平均耗时 | 平均步数 | 误开应用 | 文件改动 | 超时 | 基线违规 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **qwen3.8-flash** | **32/32** | 32/32 | **10.12s** | 2.12 | 0 | 0 | 0 | 0 |
| **qwen3.8-max** | **32/32** | 31/32（视觉任务未额外调 browser_read，见下） | 20.19s | 1.94 | 0 | 0 | 0 | 0 |

- 报告：`eval/results/full32b-flash-max.md`（双模型同轮 64 次运行）；历史 `full27-*`、`full-*` 保留；traces 在 `eval/results/traces/`。
- 任务覆盖：计算器 7、资源管理器/文件 5、文件沙盒 5、本地 Edge 浏览器 DOM 5、多轮 2、歧义/缺失应用 2、**微信窗口 2**（打开→关闭 / 未运行检查）、**公网网站 2**（example.com、python.org）、**Canvas 视觉兜底 1** = 32。
- 全部 64 次原始运行：0 误开应用、0 文件改动、0 超时、0 基线违规。
- max 唯一原始失败 `visual_canvas`：答案正确且 `visual_click` 的 `page_after.text` 已是“已启动”，只是未按 prompt 再单独调 `browser_read`；验收器已接受 `visual_click` 自身 post-click DOM 证据并重跑通过（详见 EVALUATION §0.0）。严格流程遵循上 flash 更好；能力上两模型均 32/32。
- 口径修正后 `visual_canvas` 重跑（`eval/results/visual-rerun-both.*`）：flash PASS 12.12s/2步、max PASS 26.02s/3步；两模型均 32/32。

## 实时语音前厅（第一版，独立于 32 任务评测）

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2
$py = 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe'
& $py -m luozi_v2.voice --model qwen3.8-flash                          # 麦克风
& $py -m luozi_v2.voice --model qwen3.8-flash --audio-file x.wav --json
& $py -m luozi_v2.voice --audio-file x.wav --transcribe-only --json   # 只验证转写
```

- 实时模型只做听写/确认，`tools=[]`、不控制桌面；转写 final 交给现有 v2 Orchestrator；**单任务、执行中暂停监听、不抢话/不双工位**；每任务自动清理 owned 窗口；Ctrl+C 优雅退出。
- **2026-12-18 晚更新**：默认不清理（应用保留）；执行中继续监听并排队（详见上节）；`--cleanup` 才自动关；Ctrl+C 停止时未执行队列会记 `queue_dropped`。
- 真实 SAPI 中文 WAV → Qwen Realtime 转写 → `qwen3.8-flash` → 计算器 **46**：全链路 19.97s（转写 6.36s + 执行 10.38s + 清理）；真实转写只测 9.36s；44 个离线测试 OK。
- 未做 TTS/语音播报；真人麦克风未测（只验证了设备打开、PCM 块、暂停/恢复/停止）；详见 [VOICE.md](VOICE.md)。

## 快速开始

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2
$py = 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe'

# 单任务（真实桌面；计算器/资源管理器/本地评测页/文件沙盒/微信窗口/公网网页）
& $py -m luozi_v2.cli --task "打开计算器，计算 25 × 4，再减去 10，告诉我最终结果。" --model qwen3.8-flash --json

# 多轮会话（--turns-file 是 JSON 字符串数组）
& $py -m luozi_v2.cli --turns-file '.\turns.json' --model qwen3.8-flash --json

# 全量评测（32 任务；独立验收；当前 flash 更快同样全过）
& $py eval\run_eval.py --models qwen3.8-flash --tasks all --timeout 180 --json-out eval\out\report.json
```

CLI 最后一行总是 JSON：`{"success","answer","steps","turns","elapsed_s","trace","error","model","need_user"}`（多轮另含 `turn_results`）；进度在 stderr。trace 写到 `eval/out/traces/`（或 `--trace-dir`）。

## 架构一句话

```text
任务 → Orchestrator → Planner(qwen3.8-flash/max，每轮选一个结构化工具)
     → ToolBox:
         计算器 UIA / 资源管理器文件+UIA / 文件沙盒写入追加改名软删除 / CSV 读取
         真实 Edge + Playwright DOM（browser_open/read/fill/select/click/close）
         visual_click：Canvas 自绘控件视觉兜底（gui-plus / qwen3-vl-plus）
         微信（open_app/close_app/wechat_enter/wechat_open_chat/desktop_click）
         窗口 API / UIA 控件 / 只读文件系统
     → 确定性 ok/verified + 结构化观察 → 下一轮或 finish
```

- 没有实时视频流、没有坐标点击主控、没有 LLM ActionCritic/自检循环、没有双工位抢麦。
- 文件写/改/删仅限 `_sandbox`（软删除到 `.trash`）；浏览器只控制本次启动的 Edge；微信已支持进入主界面、打开/切换聊天、视觉点击与键盘输入（用户要求取消策略限制）；不碰无关的 Notepad 草稿。
- 多轮：`run_conversation` 在同一进程/工具状态上顺序执行，Planner 带【之前轮次】摘要。
- 歧义：`ask_user` 不猜；缺失应用：允许失败尝试但必须诚实说明、不能误开/假称打开。
- 微信启动安全：排除“卸载微信”快捷方式、优先 `微信.lnk`；若误启动卸载/修复窗口立即关闭并返回安全中止（`tests/test_wechat_safety.py`）。
- 视觉兜底：仅当无 DOM/UIA（Canvas 自绘按钮）时用 `visual_click`（默认 `gui-plus-2026-02-26`，回退 `qwen3-vl-plus`）；要求本 ToolBox 自己的 Edge 在前台、点落在窗口内；`verified` 仅表示有点击效果，业务状态仍需 `browser_read`/`page_after` 确认；有误点风险。
- 语音：独立 `voice.py` 前厅，只转写、不控制桌面；单任务；TTS 未做。

详见 [ARCHITECTURE.md](ARCHITECTURE.md)、[EVALUATION.md](EVALUATION.md)、[VOICE.md](VOICE.md)、`eval/README.md`。

## 历史阶段

- 第一批 13 任务：flash 13/13（9.39s avg）、max 13/13（19.00s avg）；旧版同/类似任务 61.5s / 76.2s / 51.9s。
- 第二批 27 任务（文件沙盒/本地浏览器/多轮/鲁棒性）：flash 27/27（10.64s）、max 27/27（19.19s）。
- 第三批 32 任务（微信/公网/视觉/语音）：见上；详细风险、发现的安全 bug、评测污染与修复过程见 EVALUATION。

## 边界（务必如实看待）

32 个任务仍以安全、结构化桌面任务为主：计算器、资源管理器、只读/沙盒文件、本地 Edge 评测页 + 两个公网页面、Canvas 视觉按钮、微信窗口操作、多轮延续、歧义/缺失应用。**已额外支持微信进入主界面、打开/切换聊天、视觉点击任意窗口、键盘输入、Edge 多窗口/活动页/最大化、通用应用启动（夸克等）**；但微信内消息发送/复杂操作/非标准命名仍未系统测试；不等于任意公网网站、办公软件、设置、自绘桌面应用已解决；**未加额外结果验证层，通用动作可能假成功**；未做 TTS/唤醒词/语音打断执行中任务、未做完整应用 UI/安装器；每个模型只跑 1 次/任务，无统计显著性；旧版对比来自不同批次。下一步：更多微信操作实测、开放任务验证、公网/办公技能、语音播报/打断、产品化。
