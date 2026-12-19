# 落子 Luozi v2 · v0.2.1 发行说明

- **版本**：0.2.1（2026-12-19）｜**平台**：Windows 10 / 11 x64｜**许可**：MIT
- **下载**：<https://github.com/Zmmion/luozi-v2/releases/tag/v0.2.1>（`LuoziV2-Setup-0.2.1.exe` 安装版 / `LuoziV2-0.2.1-win64-portable.zip` 便携版 / `SHA256SUMS.txt`）

## 这一版新增：可缩小「语音小窗」+ 语音输入文字/语言显示

- **缩小按钮**：标题栏新增「缩小」按钮；点击后窗口从 440×700 收为约 **440×360** 的紧凑语音小窗（实际内容区约 425×323），可随时点「展开」恢复大窗；最小化、关闭到托盘、拖拽不变。
- **语音输入看得见**：紧凑小窗顶部显示语言徽标 **「语音输入 · 中文（自动识别）」**，大号实时转写区显示说话中的文字（partial）/ 定格最终转写（final），并显示「正在连接 / 正在听 / 正在执行 / 排队 N / 已停止 / 出错」状态与最近一条语音任务答案；空闲时保留上次输入/答案，完全没语音时显示引导。
- **全尺寸也显示**：普通主界面在 hero/输入卡之间新增克制的语音输入条（仅语音运行中或有过语音记录时出现），不缩小也能看到识别文字、状态与最近答案。
- **实现方式**：语音前厅仍在独立控制台窗口运行（Qwen Realtime 只做听写，按 Ctrl+C 停止）；新增 `--ui-events <jsonl>` 结构化事件旁路（`voice_state / voice_speech_started / voice_partial / voice_final / voice_queued / voice_task_start / voice_step / voice_answer / voice_exit`），桌面小窗通过 `poll_events` 轮询显示。**不改变**终端输出、任务队列、保留应用、键盘/鼠标/浏览器/微信等工具逻辑；不新增结果验证层。
- **兼容**：设置、`%APPDATA%\LuoziV2`、`%LOCALAPPDATA%\LuoziV2`、旧版 v0.6.x 均不变；从 0.2.0 升级直接安装即可（用户数据保留）。旧 `v0.2.0` Release 保留。
- **限制（诚实）**：语音前厅仍不朗读回答；真人麦克风/噪声/回声未在本版重测（事件链路用离线 WAV + fake realtime + 真实语音脚本测试验证）；语音语言显示为「中文（自动识别）」（ASR 由 Qwen 自动识别，未做语言选择）；紧凑小窗的拖拽/不同 DPI 以真机测试为准；其余限制同 v0.2.0。
- **修复（发布前真机发现）**：① pywebview 的 JS API 注入会递归遍历公共属性；`AppApi.window` 曾把 Window/WebView2 原生对象一起暴露，导致打包版冷启动桥接变慢（>9s 超时）。已把窗口引用改为私有 `_window`；修复后打包版启动数秒内即连接（实测启动 7s 截图已在线），缩小/展开/语音事件正常。② 启动时跳过旧的 `voice_ui.jsonl`，不重放上次语音会话；只有点击「语音」开启新会话时才重置并显示。
- **验证**：离线全量 `424 tests OK（25 skipped，2026-12-19 复跑）`，含新增 `tests/test_voice_ui_events.py`（事件旁路/队列/失败退出）与 app 测试（紧凑 resize/语音事件泵/--ui-events 启动/旧日志不重放）；UI 自检 126 + 桥接 127 + v2.1 紧凑/语音 112 全过（0 console error/warning、0 外部请求）；PyInstaller + Inno Setup 构建、打包自检 28 项（frozen=true）；已安装 exe 自检 28 项全过（0.2.1 覆盖安装 0.2.0，旧 v1 安装 SHA 未变）；真机：缩小→约 440×360、语言徽标/实时转写/答案显示、展开恢复 440×700（截图见 `docs/app-preview/20-*.png` 与真机截图 `_work/installed_021_final_compact.png`、`_work/pkg021b_compact_answer.png`，后者不入库）。
- **真机说明**：真实语音事件由语音进程 `--ui-events` 写入 JSONL，桌面端 `poll_events` 轮询显示；本次用「离线 WAV + fake realtime + 真实 CLI 事件文件」验证事件链，并在真实打包 app 中用写入同一事件文件验证了小窗实时显示（未用真人麦克风重新说话）。

---

# 落子 Luozi v2 · v0.2.0 发行说明（历史）

- **版本**：0.2.0（桌面应用版本号；与旧版落子 Luozi 0.6.x 是不同架构/不同产品线）
- **发布日期**：2026-12-19
- **平台**：Windows 10 / 11 x64
- **发行文件**：`LuoziV2-Setup-0.2.0.exe`（安装版）、`LuoziV2-0.2.0-win64-portable.zip`（便携版）、`SHA256SUMS.txt`、`RELEASE_NOTES.md`、`DOWNLOAD.md`、`LICENSE`、`README.txt`

> 0.2.0 是 v2 从「CLI / 语音原型」走向桌面应用的第一步：把工具优先架构装进一个
> 440×700 的无边框置顶小窗，并配上 per-user 安装器、便携版、原创图标与发布物料。
> 它可与旧版「落子 Luozi 0.6.x」并存安装：新的 AppId、安装目录、开始菜单组与数据目录，
> 不覆盖旧版程序、数据或快捷方式。

---

## 一、这一版是什么

v2 不做「实时语音模型直接看截图点坐标」，而是 **强规划模型 + 确定性 Windows 工具 +
独立评测** 的工具优先架构：

```text
一句话任务 → Orchestrator → Planner（qwen3.8-flash / qwen3.8-max / qwen4-max，每轮选一个工具）
           → ToolBox（31 个工具：计算器 UIA、资源管理器、文件沙盒、Edge 浏览器 DOM/多窗口、
             微信窗口/聊天、通用应用启动、窗口/UIA、只读文件系统、Canvas 视觉兜底…）
           → 确定性结果 + 结构化观察 → 下一轮或 finish
```

桌面小窗（pywebview / WebView2）负责输入任务、显示步骤流与答案、排队、设置与 API Key 管理；
语音前厅仍是独立进程，只做听写/确认，不直接控制桌面。

---

## 二、新增与重点变化

### 1. 工具优先架构（v2 基础）

- 规划模型只输出结构化工具调用，执行由确定性 Windows 工具完成；没有实时视频流、没有坐标点击
  主控、没有 LLM ActionCritic 自检循环、没有双工位抢麦。
- 31 个工具覆盖：计算器（UIA）、资源管理器文件 + UIA、文件沙盒（写/改/删仅限沙盒，软删除到
  `.trash`）、CSV、真实 Edge + Playwright DOM、Canvas 视觉兜底、微信进入主界面/打开切换聊天/
  桌面视觉点击/键盘输入、窗口 API/UIA、只读文件系统、通用应用启动等。
- 多轮 `--turns-file` 同进程顺序执行；歧义用 `ask_user` 不猜；缺失应用如实失败、不误开/不假称。

### 2. 语音前厅：执行中继续监听 + FIFO 队列

- 语音前厅（`luozi_v2.voice`）在任务执行期间**继续监听**：用户新说的话会显示
  「`[排队]` 已记住下一个任务…」，当前任务完成后自动按 FIFO 逐个执行；不再暂停麦克风/WAV，也不双工位。
- `--no-queue` 可恢复「执行中忽略」旧行为；`--max-turns N` 限制总任务数，排不进的记
  `queue_dropped`；排队任务会带上前序轮次结果（`prior_turns`）。
- README 记录的两句中文 WAV 实测：第一句「计算十二加三十四…」执行中第二句「再计算七乘八…」入队 →
  46 完成后自动算 7×8=56；`turns=2`、`queued_tasks=1`、`executed=true`、`tool_call_attempts=0`、
  总 18.03s。
- 语音前厅只做听写/确认，`tools=[]`，不直接控制桌面；第一版**只输出文字，没有 TTS/语音播报**。

### 3. 默认不自动关闭应用（保留现场）

- 任务结束/退出时，由任务打开的应用（微信、计算器、资源管理器、浏览器等）**默认保持打开**；
  需要「做完就关」时显式加 `--cleanup`（CLI/语音）或在应用设置里关闭 `keep_apps_open`。
- `--keep-open` 保留兼容；默认已是保留。清理只针对本任务打开的应用，不关闭用户原先已打开的应用。
- 实测记录：语音队列跑完两个计算任务并退出后计算器仍打开；微信「打开→进入微信」退出后仍停在主界面；
  `--cleanup` 时计算器被关闭、预先存在的微信不受影响。

### 4. 浏览器会话重构：常驻 worker + 多窗口/活动页

- `BrowserTools` 改为常驻专用 worker 线程（`luozi-v2-browser`），Playwright 只在该线程调用；
  任意任务线程 / 语音队列线程 / cleanup 线程都可 `browser_open/read/fill/click/observe/close`，
  修掉「每任务换线程 → `browser_read` 报 Playwright 线程亲和」的问题。
- 新增 `browser_new_window`（真实新 Edge 窗口，不靠 Ctrl+N）、`browser_maximize`（SW_MAXIMIZE）、
  `browser_pages`；`browser_read/observe` 跟踪活动页/新窗口（Ctrl+N 约 1.2s 后进入
  `context.pages`，短等 ≤1.4s）。`TOOL_NAMES` 28 → 31。
- 真实浏览器 5 连任务（clean Edge、`--turns-file` 同进程）：打开浏览器 → 放大 → 新建窗口 →
  搜索「冒险王」→ 点开第二个结果，**5/5 完成，总 38.94s**（README 记录）。
- 仍不新增额外结果验证层：`browser_click` 是「点击已派发」，业务状态需 `browser_read` 等证据核对。

### 5. 通用应用启动（`open_app` 任意应用）

- `open_app` 支持任意应用名/路径：计算器/资源管理器/微信仍走确定性特例；夸克等通过开始菜单/
  桌面快捷方式/App Paths/PATH 解析（排除卸载/修复/移除类快捷方式），并等待真实新窗口出现。
- 实测记录：夸克直接 1.3s（「新标签页 - 夸克」）；CLI「打开夸克。」5.19s；退出后保持打开。
- 缺失应用如实失败；误启动卸载/修复窗口会立即关闭并返回安全中止。

### 6. 桌面小窗与设置（新 UI）

- 440×700 frameless、always-on-top；深色玻璃拟态 + 靛蓝紫渐变 + 青绿高光；无外部 CDN/字体依赖。
- 顶部可拖拽标题栏：设置（齿轮）、最小化（—）、关闭到托盘（×）；托盘菜单：打开小窗 / 启动语音前厅 /
  退出；单实例（再次启动提示并尝试聚焦已有窗口）。
- 主界面：Hero 光球/状态、任务输入（Ctrl+Enter）、「交给落子」、「语音」、步骤流、答案卡片、
  排队列表、最近任务历史、底部模型/版本/保留应用提示。
- 设置：模型选择（qwen3.8-flash 推荐 / qwen3.8-max / qwen4-max）、API Key（写入 Windows 凭据管理器，
  不落盘明文）、清除 Key、测试连接（GET `{base}/models`，显示延迟）、可选 Base URL、
  「任务结束保留应用」开关、最大工具步数（4–12，默认 8）、数据目录与版本信息。
- 应用内任务队列：同一时间只执行一个任务；执行中再提交会排队，完成后自动继续；失败/成功均有事件与日志。
- 首次启动默认 `keep_apps_open=true`；`%APPDATA%\LuoziV2\settings.json` 仅保存非敏感设置。

### 7. 安装器、便携版、图标与发布物料

- **图标**：原创重绘的「Luozi orb」——深蓝紫玻璃圆角 + 青白光球 + 倾斜轨道环（落子）+ 星芒；
  多尺寸 `assets/v2/luozi-v2.ico`（16/24/32/48/64/128/256，小尺寸用加粗版绘制）、512/1024 PNG、
  预览图 `assets/v2/icon-preview.png`；未使用旧图标。
- **安装器**：Inno Setup 6，per-user（`PrivilegesRequired=lowest`，无需管理员），默认
  `%LOCALAPPDATA%\Programs\LuoziV2`；开始菜单/可选桌面快捷方式；安装后可选启动；`CloseApplications=yes`；
  无 Windows 服务、无机级注册表；**卸载保留** `%APPDATA%\LuoziV2` 与 `%LOCALAPPDATA%\LuoziV2`。
- **便携版**：`dist_app\LuoziV2` 整目录打包为 `LuoziV2-0.2.0-win64-portable.zip`（解压即用）。
- **构建**：PyInstaller 6 one-folder（`--windowed`），入口 `luozi_v2_app.py` → `luozi_v2.app.main`；
  打包后自动运行 `LuoziV2.exe --self-check --check-out _work\check_report_build.json`，要求 exit 0、
  `report.ok=true` 且 `report.frozen=true`；`dist_app\BUILD-INFO.txt` 记录版本/大小/SHA-256/toolchain/日志。
- **发布物料**：`dist_release\` 内安装器、便携 zip、`SHA256SUMS.txt`、本说明、`DOWNLOAD.md`、
  `LICENSE`、`README.txt`；GitHub 发布脚本 `tools/publish_github.ps1` 与 `PUBLISH_GITHUB.md` 保留在仓库。
  **已公开发布**：<https://github.com/Zmmion/luozi-v2/releases/tag/v0.2.0>（MIT；仓库 `master` 分支 + `v0.2.0` tag）。

### 8. 其它修复与加固

- 微信启动安全：排除「卸载微信」等卸载/修复快捷方式、优先 `微信.lnk`；误启动卸载窗口立即关闭并安全中止。
- 微信「进入微信」改用真实鼠标点击（UIA Invoke 实测无效）；进入后 UIA 只剩骨架属正常主界面。
- `wechat_open_chat`：Ctrl+F 搜索 → 回车 → 截图 + VLM 确认聊天标题；找不到时 `verified=false` 并返回
  `actual_chat`，不谎称成功。
- 应用自检 `--self-check --check-out`：无窗口/不执行真实桌面动作/不调用网络；覆盖 UI 文件、关键模块导入、
  sandbox/logs 可写、设置往返、任务队列 smoke 等；未配置 API Key 只记 warning。
- 打包细节：`--windowed` 下 `sys.stdout/stderr` 为 `None`（`--self-check` 打印报告、`--voice` 控制台输出
  会抛 `NoneType` 错误）——构建时注入 runtime hook（`tools/pyinstaller_rth_std_streams.py`），复用/接管
  标准流并在 `--voice` 模式下确保控制台；`app.py` 亦有 `_ensure_std_streams()` 作为双保险。

---

## 三、验证记录（如实）

- **32 任务独立评测（2026-12-18 第三批，本次发行前的最后一次全量）**：`qwen3.8-flash` 32/32、
  `qwen3.8-max` 32/32（原始严格口径 31/32，`visual_canvas` 经证据口径修正并重跑通过；32 任务明细见
  `EVALUATION.md` 与 `README.md`）。全部 64 次原始运行：0 误开应用、0 文件改动、0 超时、0 基线违规。
- **浏览器 worker 更新后（2026-12-19 凌晨）**：真实 Edge 5 连任务 5/5（总 38.94s）；跨线程/多窗口/
  最大化/新窗口有专项测试；通用应用启动（夸克）实测通过。
- **语音队列 / 保留应用（2026-12-18 晚）**：两句 WAV 队列（46 → 56；`turns=2`、`queued_tasks=1`、
  总 18.03s）；退出后计算器保留；`--cleanup` 时仅关闭本任务应用。
- **微信**：`进入微信` 真实点击 5.16s；`wechat_open_chat` 实测丹 5.6s、电赛小组 5.7s、联赛小组 6.8s；
  「天才小组」不存在时如实 `verified=false`。**本轮没有发送任何微信消息**。
- **仓库测试（2026-12-19 发布前复跑）**：离线全量 `416 tests OK, 25 skipped`（含应用层
  `tests/test_app_core.py` 11 项）；UI Mock 126/126、桥接契约 99/99（headless Edge）。
- **打包自检**：由 `tools/build_app.ps1` 在构建时运行打包后的 `LuoziV2.exe --self-check`，必须
  exit 0 且 `report.ok=true`、`report.frozen=true`；结果写在 `dist_app\BUILD-INFO.txt` 与
  `_work\check_report_build.json`（构建产物，不入库）。
- **安装/卸载真机验证（2026-12-19）**：静默安装到测试目录 → 已安装 `LuoziV2.exe --self-check` 28 项全过
  （frozen=true）→ 卸载后程序/开始菜单快捷方式移除、`%APPDATA%\LuoziV2` 保留；随后安装到默认 per-user
  目录（含桌面快捷方式）并留机运行。旧版 0.6.2 安装与保留包 SHA-256 未变。覆盖升级未单独测试。

> 说明：以上数字来自仓库既有记录（`README.md` / `EVALUATION.md` / `VOICE.md` / `_work` 轨迹）。
> 本次 0.2.0 发布**没有重跑 32 任务全量**，也没有做真人麦克风/TTS 验证；请按「已知限制」理解这些结果。

---

## 四、已知限制（务必如实看待）

- **结果验证未做**：按 2026-12-19 用户要求，没有新增额外结果验证层/assert 工具；`browser_click`、
  `desktop_click`、`press_keys` 等通用动作是「派发即 verified」，**假成功风险仍在**；答案正确性依赖
  `browser_read` / `page_after` / 截图 / 人工核对。`visual_click` 是像素坐标点击，只在无 DOM/UIA 时兜底，有误点风险。
- **语音**：真人麦克风未实测（只验证了设备打开、PCM 采集/暂停、合成 WAV 全链路）；**没有 TTS/语音播报**、
  没有唤醒词、不能在任务执行中打断；语音队列仅 FIFO；语音前厅是独立控制台进程，关闭小窗/托盘退出不会
  强制结束它，需要在控制台按 Ctrl+C。
- **微信消息发送未系统测试**；微信内复杂操作、非标准聊天名、群聊/@ 等未系统测试；主界面 UIA 骨架属正常。
- **32 任务全量未在本次发行前重跑**：最后一次全量是 2026-12-18（32/32）；之后新增的浏览器 worker、
  通用应用启动、语音队列、应用小窗等只做了针对性回归；每个模型 1 次/任务，没有统计显著性。
- **浏览器**：`打开浏览器` 时若前台是夸克等其它浏览器，planner 可能把它当作「浏览器」；做 Edge 浏览器链前
  先关闭其它浏览器。公网网站结构/反爬变化可能导致失败；仅控制本次任务启动的 Edge。
- **应用小窗**：高 DPI、多显示器、不同 Windows 版本/输入法下的表现未系统测试；`--no-tray` 为调试开关；
  没有自动更新/代码签名；安装/卸载/覆盖升级的真机验证以发布记录为准。
- **运行环境**：仅 Windows 10/11 x64；需要 WebView2 Runtime 与系统 Edge；需要自备可用的 Qwen API Key 与
  网络，费用自理；不保证任意网站、软件或复杂任务都能完成。
- **与旧版的关系**：v2 不覆盖旧版 0.6.x，也不包含旧版全部功能（长文本聊天面板、实时双工位、连续视觉流等
  不在 v2 范围内）；旧版保持冻结、未改动。
- **第三方组件**：PyInstaller、pywebview、Playwright、Pillow、pystray、keyring、uiautomation、comtypes、
  sounddevice、websockets、pythonnet、clr_loader 等遵循各自许可；本项目代码为 MIT（见 `LICENSE`）。

---

## 五、升级、兼容与数据

- **从 v2 源码原型升级**：直接安装 0.2.0 即可；旧的 `启动V2-*.cmd` 仍可运行源码版。
  API Key 复用：优先环境变量 `DASHSCOPE_API_KEY`，其次 Windows 凭据管理器（服务名 `Luozi`、账号
  `DASHSCOPE_API_KEY`，与旧版/语音脚本一致）。任务历史/设置不沿用旧的 `%APPDATA%\Luozi`，v2 使用独立
  `%APPDATA%\LuoziV2` 与 `%LOCALAPPDATA%\LuoziV2`。
- **API Key 隐私**：本仓库、Git 历史与发行包**不包含任何用户的真实 API Key**；提交前已对全部 tracked
  blob 与真实 keyring key 做包含性扫描（0 命中），仅单元测试使用 `sk-...` 假数据；Key 只保存在本机
  Windows 凭据管理器，不写入 `settings.json`/日志/页面。使用者需在设置里填写自己的 Key。
- **与旧版 0.6.x 并存**：新的 AppId、安装目录（`%LOCALAPPDATA%\Programs\LuoziV2`）、开始菜单组与数据目录；
  不升级/不卸载/不修改旧版。
- **数据保留**：卸载 v2 默认保留 `%APPDATA%\LuoziV2`（`settings.json`、`sandbox\` 等）与
  `%LOCALAPPDATA%\LuoziV2`（`logs\`、`traces\`、`browser_profile\`）；需要彻底清除时手动删除。
- **便携版**：解压即用；数据目录与安装版相同；升级时替换文件夹、保留数据目录；不写注册表/开始菜单。

---

## 六、文件与校验

发行目录 `dist_release\`（以下 7 项均以同名文件作为 GitHub Release 附件上传）：

| 文件 | 说明 |
|---|---|
| `LuoziV2-Setup-0.2.0.exe` | per-user 安装器（无需管理员） |
| `LuoziV2-0.2.0-win64-portable.zip` | 便携版（解压后运行 `LuoziV2\LuoziV2.exe`） |
| `SHA256SUMS.txt` | 上述文件与文档的 SHA-256（`<hash>  <filename>`） |
| `RELEASE_NOTES.md` | 本文件 |
| `DOWNLOAD.md` | 下载、安装、数据路径、系统要求、卸载、校验方法 |
| `README.txt` | 安装与使用说明（= `assets/v2/APP-README.txt`） |
| `LICENSE` | MIT License |

校验方法见 `DOWNLOAD.md`；安装/使用/卸载/数据位置详见 `README.txt`；GitHub 发布步骤见 `PUBLISH_GITHUB.md`。

---

## 七、下一步

- 真人麦克风下的语音链路验证、TTS/语音播报与打断；语音前厅与小窗的整合体验。
- 按需评估结果验证层（在假成功风险与延迟/成本间取舍）。
- 微信消息发送与更多真实场景的系统测试；32 任务全量重跑（含浏览器 worker、通用启动等新能力）。
- 安装器/覆盖升级/卸载的真机验证与代码签名；高 DPI/多显示器适配；自动更新（远期）。
