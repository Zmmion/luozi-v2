# 落子 Luozi v2

> **搜索关键词 / Search terms**：落子 Luozi v2 · luozi-v2 · Zmmion/luozi-v2 · Windows 桌面助手 · Computer Use 替代/对比 · 工具优先 Agent · tool-first desktop assistant

> **一句话，交给落子。** 一个本地 Windows 桌面助手：**工具优先 + 视觉兜底**，而不是让模型盯着截图一步步点坐标。

> **技术栈（避免“纯 Python”误会）**：它**不是“纯 Python 脚本”**。核心逻辑（Planner / Orchestrator / 31 个工具 / 语音前厅 / 设置 / 打包入口）是 Python（约 2.8 万行、31 个 `.py`）；桌面界面是**原生 HTML + CSS + JavaScript**（约 7 千行，由系统 **WebView2** 渲染，不是 Electron，也没有 npm 前端构建）；另外用了 pywebview、Playwright（自带 Node 驱动）、UIA COM、Pillow 等。发行版是用 **PyInstaller** 打的 Windows exe（自带 Python 运行时）并用 **Inno Setup** 封装安装器——普通用户**不需要安装 Python、Node、pip 或使用命令行**，下载双击即用。AI 是调用**你自己的 Qwen API Key** 的云端模型，本地不跑大模型；不是纯规则脚本，也不是纯视觉 Computer Use。

Luozi v2 是一个开源（MIT）的 Windows 桌面 AI 助手原型。它用规划模型（qwen3.8-flash / qwen3.8-max 等）选择**确定性工具**——计算器、资源管理器、文件沙盒、Edge 浏览器 DOM、微信窗口/聊天、通用应用启动——来真实操作电脑；只有 UIA/DOM 看不到的自绘界面才用视觉定位兜底。

当前发行版：**v0.2.1**（桌面应用版；440×700 无边框置顶小窗 + **可缩小语音小窗** + 设置 + 任务队列 + 安装器/便携版）。

<p align="center">
  <img src="docs/app-preview/01-idle.png" width="360" alt="Luozi v2 小窗空闲状态">
  <img src="docs/app-preview/02-running-queue.png" width="360" alt="Luozi v2 执行中与排队">
</p>

<p align="center">
  <img src="docs/app-preview/21-compact-listening.png" width="360" alt="缩小后的语音小窗：中文（自动识别）+ 实时转写">
  <img src="docs/app-preview/23-compact-answer.png" width="360" alt="缩小后的语音小窗：识别文字 + 语音任务答案">
</p>

更多界面截图在 [`docs/app-preview/`](docs/app-preview/)。

---

## 下载与安装

**GitHub Releases：** <https://github.com/Zmmion/luozi-v2/releases/tag/v0.2.1>

| 文件 | 说明 |
|---|---|
| **[LuoziV2-Setup-0.2.1.exe](https://github.com/Zmmion/luozi-v2/releases/download/v0.2.1/LuoziV2-Setup-0.2.1.exe)** | **推荐 · 安装版**（约 70 MB）：per-user 安装，无需管理员；开始菜单 + 可选桌面快捷方式 + 卸载器 |
| **[LuoziV2-0.2.1-win64-portable.zip](https://github.com/Zmmion/luozi-v2/releases/download/v0.2.1/LuoziV2-0.2.1-win64-portable.zip)** | **便携版**（约 78 MB）：解压即用，不写安装记录 |
| [SHA256SUMS.txt](https://github.com/Zmmion/luozi-v2/releases/download/v0.2.1/SHA256SUMS.txt) | 安装器、便携包与文档的 SHA-256 校验值 |
| [DOWNLOAD.md](DOWNLOAD.md) · [RELEASE_NOTES.md](RELEASE_NOTES.md) · [README.txt](assets/v2/APP-README.txt) | 下载/安装/校验/卸载说明 · 版本变更与已知限制 · 应用内使用说明 |

**系统要求**：Windows 10 / 11 x64；已安装 Microsoft Edge WebView2 Runtime（Win11 自带）；需要网络访问模型 API。

**安装后的位置**：`%LOCALAPPDATA%\Programs\LuoziV2\LuoziV2.exe`（开始菜单/桌面「落子 Luozi v2」）。  
**用户数据**：设置/沙盒在 `%APPDATA%\LuoziV2`；日志/trace/浏览器 profile 在 `%LOCALAPPDATA%\LuoziV2`；卸载保留用户数据。  
**说明**：安装包未做代码签名，Windows SmartScreen 可能提示「已保护你的电脑」；如确认从本仓库 Release 下载，可按「更多信息 → 仍要运行」。安装器与本机旧版「落子 Luozi 0.6.x」并存，不覆盖旧版程序/数据。

## 使用方法

### 1. 安装并启动

1. 从上面的 Release 下载 **`LuoziV2-Setup-0.2.1.exe`**，双击运行。安装是当前用户级（`%LOCALAPPDATA%\Programs\LuoziV2`），不需要管理员权限，也不会覆盖旧版落子。
2. 如果 SmartScreen 拦一下：点「更多信息」→「仍要运行」（安装包未做代码签名）。
3. 安装完成后，从桌面的 **「落子 Luozi v2」** 或开始菜单启动；关闭主界面默认只是收起到右下角托盘，不会退出。
4. 不想安装：下载 `LuoziV2-0.2.1-win64-portable.zip`，解压到任意目录，运行里面的 `LuoziV2.exe`。

### 2. 第一次使用：配置你自己的 API Key

1. 点小窗右上角的 **齿轮（设置）**。
2. 在「模型与接口」选择 Planner 模型（推荐先 `qwen3.8-flash`，快；复杂任务可用 `qwen3.8-max`）。
3. 在 **API Key** 输入你自己的 `DASHSCOPE_API_KEY`（从阿里云百炼/模型服务控制台获取），点 **保存设置**。  
   Key 只写入你本机的 **Windows 凭据管理器**（服务 `Luozi`），不会写进 `settings.json`、日志、页面或本仓库；保存成功后输入框会清空，只显示「已配置」。
4. 点 **测试连接** 确认能连通；显示成功与延迟后返回主界面。
5. 需要自定义模型网关时，展开 **高级设置 → Base URL**（默认是 `https://maas.qianwenaiapi.com/compatible-mode/v1`）。

> **本仓库不包含任何人的 API Key。** 源码里的 `sk-...` 只出现在单元测试中作为假数据（用于测试脱敏/拦截逻辑），不是真实密钥。你的 Key 只留在你的电脑上；用完可在设置里点「清除 Key」。模型调用会把任务文本/必要的界面观察发送给你配置的模型服务商，请自行评估隐私。

> **为什么有的电脑“下载就能用”，有的却要填 Key？**  
> v2 会按 `DASHSCOPE_API_KEY` 环境变量（当前进程 → Windows 用户环境变量）→ Windows 凭据管理器（服务 `Luozi` / 账号 `DASHSCOPE_API_KEY`）的顺序找 Key。  
> 如果这台电脑/这个 Windows 用户以前装过旧版 Luozi 或设置过 `DASHSCOPE_API_KEY`，v2 会**自动复用已有 Key**，看起来就是“下载即用”；**安装包、便携 zip、源码仓库本身都不含任何 Key**（发布前已对全部文件与 Git 历史扫描验证）。  
> 在**全新电脑/另一个 Windows 用户**下没有这份凭据：应用能打开，但「测试连接」会提示尚未配置、任务会失败并提示“未配置 API Key，请点击右上角设置填写”。此时请在设置里填自己的 Key（保存到凭据管理器）。  
> 注意：Windows **用户环境变量** 优先级高于应用内保存的凭据；若你之前设置过 `DASHSCOPE_API_KEY` 用户环境变量，在设置里改 Key/清除 Key 后重启仍会读到旧的用户环境变量。要让应用内 Key 生效，请先自行删除该用户环境变量（旧版 v1 可能也依赖它，删除前请确认）。

### 3. 用一句话下任务

回到主界面，在输入框写一句任务，按 **Ctrl+Enter** 或点 **「交给落子」**。主界面下方的示例 chip 可以一键填入/运行。常用示例：

| 想做什么 | 可以这样说 |
|---|---|
| 计算 | `打开计算器，计算 12 + 34，告诉我结果。` |
| 打开应用 | `打开夸克。` / `打开微信。` |
| 浏览器 | `打开浏览器，搜索冒险王。` / `搜索冒险王` |
| 文件沙盒 | `在沙盒里创建一个 todo.txt，写入三条待办。` / `读一下 todo.txt。` |
| 微信 | `打开电赛小组的聊天框。`（换成你的聊天名；只打开，不自动发消息） |
| 屏幕/窗口 | `告诉我当前屏幕最前面是什么应用。` |

执行时卡片会实时显示每一步：用了哪个工具、结果摘要、耗时、`成功`/`已验证` 标记；完成后显示最终答复、总步数和耗时。没有对应工具、界面变化或模型判断失误时会显示失败/需补充信息，不会假装成功——但通用动作（浏览器点击、桌面视觉点击、按键/输入）仍可能假成功，详见「已知限制」。

### 4. 排队、历史与停止

- 任务执行中仍可输入新任务并提交：会显示「已排队」，当前任务完成后自动按 FIFO 依次执行；点排队条可以查看队列。
- 主界面会保留最近 5 条任务；「清空历史」只清界面上的最近记录（不删除日志/trace）。
- 当前版本没有取消执行中任务/移除排队项的按钮；需要中止时关闭应用进程（托盘 → 退出），已打开的应用默认保留。
- 任务结束默认**不自动关闭**它打开的计算器/浏览器/微信等；如果希望任务完成后清理本次打开的应用，在设置 → 行为里关闭「任务结束保留应用」再保存。

### 5. 设置项说明

| 设置 | 说明 |
|---|---|
| Planner 模型 | `qwen3.8-flash`（推荐/更快）、`qwen3.8-max`、`qwen4-max`（需你的账号可用） |
| API Key / 测试连接 | 保存到 Windows 凭据管理器；测试连接使用**已保存**的配置，修改后请先保存再测 |
| Base URL（高级） | 自定义 OpenAI 兼容网关；留空用默认 |
| 任务结束保留应用 | 默认开（设置 `keep_apps_open=true`） |
| 最大工具步数 | 4–12，默认 8；越大越能处理复杂任务，也越慢/成本越高 |
| 打开数据目录 | 打开 `%APPDATA%\LuoziV2`（设置、沙盒等） |
| 恢复默认 | 仅恢复表单默认值，仍需点「保存设置」才生效 |

### 6. 托盘、关闭与退出

- 右上角 **×** / 最小化按钮：隐藏到托盘（应用继续运行，不会中断任务）。
- 托盘菜单：**打开落子小窗** / **启动语音前厅** / **退出**。要真正退出请用托盘 → 退出。
- 只允许单实例；重复启动会提示「已经在运行」。

### 6.1 缩小为语音小窗（v0.2.1）

- 标题栏的**缩小按钮**（向下收起的图标，悬停提示「缩小为语音小窗」）会把窗口收成约 440×360 的紧凑面板；紧凑标题栏的「展开」恢复 440×700。
- 紧凑面板顶部显示 **「语音输入 · 中文（自动识别）」**，实时显示说话中的转写（边听边出字）、最终转写、语音状态（正在听/正在执行/排队 N/已停止/出错）与最近语音答案；空闲时保留上一次输入/答案。
- 未启动语音时，紧凑面板有「语音」按钮/引导；点一下仍会打开独立的语音控制台窗口（按 Ctrl+C 停止）。**语音前厅继续在独立窗口运行**，小窗只是同步显示转写与答案。
- 全尺寸主界面在有语音运行/记录时也会显示「语音输入 · 中文」条。

### 7. 语音前厅（独立窗口）

1. 点小窗左下角 **语音**（或托盘 →「启动语音前厅」；紧凑小窗里也有语音按钮），会打开一个独立的控制台窗口。
2. 对着麦克风说一句任务，松口后由 Qwen Realtime 听写交给 Planner 执行；执行期间仍可继续说下一句，会自动排队，当前任务完成后执行。
3. 在语音窗口按 **Ctrl+C** 停止；它默认也不自动关闭应用。
4. 说话时，小窗（全尺寸语音条或缩小后的紧凑小窗）会同步显示语言「中文（自动识别）」与识别文字/最近答案；按标题栏「缩小」可在语音过程中只保留这个小语音面板。
5. 目前只做语音输入，**不朗读回答**；真人麦克风/噪声环境未系统测试，细节与限制见 [VOICE.md](VOICE.md)。

### 8. 数据、卸载与排障

- 用户数据：`%APPDATA%\LuoziV2`（`settings.json`、`sandbox/`）；日志/trace/浏览器 profile：`%LOCALAPPDATA%\LuoziV2`。
- 卸载：Windows 设置 → 应用 →「落子 Luozi v2」→ 卸载，或开始菜单里的卸载快捷方式；程序文件和快捷方式会删除，**用户数据保留**；彻底删除请手动删上面两个目录。
- **测试连接失败**：先确认已点保存设置；检查 Key 是否有效、Base URL/网络是否可达；查看 `%LOCALAPPDATA%\LuoziV2\logs\app.log`。
- **启动后显示「没能连接到本地服务」**：稍等几秒（首次 WebView2 初始化可能较慢）；点「重试连接」；仍失败请把 `app.log` 提供给维护者。
- **浏览器任务异常**：确认系统 Edge 可用且未被策略禁用；应用使用独立 profile（`%LOCALAPPDATA%\LuoziV2\browser_profile`），不会动你日常 Edge 的书签/登录。
- **结果看起来不对**：当前没有额外结果验证层，通用点击/按键可能报成功但实际未生效；先看步骤摘要，谨慎让助手执行发送消息、删除、支付等不可逆操作。

---

## 与 Computer Use 的区别

**Computer Use**（Claude Computer Use、OpenAI CUA、Gemini Computer Use、UI-TARS 等）是「看屏幕 → 输出鼠标/键盘动作 → 再截图」的**通用视觉操作**路线；**Luozi v2 是「工具优先」的本地桌面助手**，只在需要时用视觉兜底。两者有重叠，但不是同一种东西。

| 维度 | Computer Use（通用视觉操作） | Luozi v2 |
|---|---|---|
| 主要动作 | 像素坐标点击、鼠标、键盘 | 高层工具：`open_app`、`calculator_compute`、`explorer_list`、`wechat_open_chat`、`browser_click`、文件读写等 |
| 观察方式 | 主要靠整屏截图 | 优先结构化结果：窗口、UIA、文件系统、DOM、页面文本；截图只做兜底 |
| 模型角色 | 多模态模型直接做感知 + 决策 + 动作 | 文本 Planner（qwen3.8-flash/max）选工具；`gui-plus/qwen3-vl-plus` 仅用于 `desktop_click`/`visual_click`/聊天标题确认等视觉兜底 |
| 正确率来源 | 模型视觉定位 + 通用推理 | 工具内部封装操作与结果断言（计算器显示值、文件回读、窗口/UIA、DOM 等） |
| 速度 | 每步截图+推理，通常较慢 | 覆盖到的任务通常 1–3 个工具步骤（计算器约 6–10s） |
| 泛化 | 理论上任意界面都能尝试 | 有工具/技能的应用更稳；没覆盖的应用只能退化到视觉点击，弱于专用 CUA |
| 运行位置 | 通常是云端虚拟机/沙箱 | **本机真实 Windows 桌面**：真实文件、微信、Edge、任意已装应用 |
| 交互/产品 | 多为 API 或云端产品 | 本地桌面小窗 + 托盘 + 设置 + 队列 + 安装器；数据/Key 本地保存 |

**v2 里类似 Computer Use 的部分**：`desktop_click`（截图 → `gui-plus` 定位 → 真实鼠标点击）、`visual_click`（Edge Canvas 自绘按钮）、`wechat_open_chat` 的视觉确认。但 v2 **没有**让视觉模型接管整个任务循环；视觉点击只是 Planner 可选的一个工具。

**与旧版的关系**：旧版 Luozi v0.6.x 更接近纯视觉 Computer Use（实时模型看截图点坐标 + ActionCritic 自检），结果慢且易误判；v2 是刻意反过来重构的「工具优先」路线。**v2 没有接入 Anthropic/OpenAI/Google 的 Computer Use API，也没有内置外部 CUA 模型**。若需要更强的任意界面泛化，可以把 CUA 模型作为 v2 的视觉 fallback 工具接入，而不是让它取代 Orchestrator。  
旧版 v1 源码也已开源（v0.6.1-snapshot，MIT）：<https://github.com/Zmmion/luozi>；v1 安装包/源码快照见 [v0.6.1-snapshot Release](https://github.com/Zmmion/luozi/releases/tag/v0.6.1-snapshot)。

---

## 功能现状（v0.2.0）

**桌面应用**
- 440×700 无边框、置顶、可拖拽小窗；深色玻璃拟态 + 光球主视觉；步骤时间线 / 排队 / 答案卡 / 失败 / 需补充信息；**可缩小为约 440×360 的语音小窗**，紧凑显示语言「中文（自动识别）」+ 实时/最终转写 + 最近语音答案。
- 设置：模型选择、API Key（Windows 凭据管理器）、测试连接、Base URL 高级项、保留应用开关、最大工具步数。
- 任务队列：执行中继续提交自动 FIFO；保留最近 5 条；托盘（打开小窗/启动语音前厅/退出）；关闭按钮默认隐藏到托盘。
- 语音前厅：`LuoziV2.exe --voice` 或小窗「语音」按钮启动独立窗口；Qwen Realtime 只做听写，不控制桌面；执行中继续监听，下一句入队，完成后自动执行。

**核心工具（31 个）**
- 计算器 UIA（输入并读显示值）、资源管理器（文件系统 + UIA 核对）、文件沙盒（读/写/追加/重命名/软删除到 `.trash`）。
- 真实 Edge + Playwright DOM：`browser_open/read/fill/select/click/close/new_window/maximize/pages`；常驻 worker 线程，跨语音任务可用；支持活动页/多窗口。
- 微信：`open_app`/`close_app`、`wechat_enter`（真实鼠标点「进入微信」）、`wechat_open_chat`（Ctrl+F 搜索 + 视觉确认聊天标题）、`desktop_click`。
- 通用应用启动：`open_app {"app":"夸克"}` / 任意应用名或 `.exe/.lnk` 路径（开始菜单/桌面快捷方式/App Paths/PATH，排除卸载器）。
- 通用兜底：UIA 查找/点击/设值、`press_keys`、`type_text`、只读窗口文本、Canvas 视觉点击（`visual_click`）。

**评测与测试**
- 32 个结构化真实桌面任务（计算器/资源管理器/文件沙盒/本地网页/微信窗口/公网网页/Canvas 多轮/鲁棒性）；2026-12-18 记录：qwen3.8-flash 32/32、qwen3.8-max 原始 31/32（视觉任务未额外调 browser_read，修正口径后重跑 32/32）；详见 [EVALUATION.md](EVALUATION.md)。
- 离线测试 424 个（25 个 opt-in 真实 UI 测试）；UI 回归 126/126、桥接契约 127/127、紧凑语音 112/112；打包自检 28 项（frozen=true）。
- 最近真实开放任务：打开浏览器→放大→新建窗口→搜索冒险王→点开第二个结果 5/5 完成（38.94s）；「打开夸克」5.19s。

---

## 已知限制（务必阅读）

- **结果验证未做（按作者要求先放一边）**：`browser_click`、`desktop_click`、`press_keys`、`type_text` 仍是「动作已派发即 verified」；通用动作可能**假成功**（例如页面没跳转却回报完成），需要使用者观察或后续加验证层。
- **开放世界能力仍弱**：夸克能打开但复杂应用内操作有限；微信消息发送/复杂操作未系统测试；32 任务未在发行前重跑。
- **语音**：真人麦克风/噪声/回声未测；无 TTS、唤醒词、语音打断执行中任务；语音前厅是独立窗口，非内嵌。
- **UI**：当前为单窗口小窗 + 内嵌设置；无可取消/移除队列项；最近历史 5 条；安装包未签名。
- **模型**：测试主要用 qwen3.8-flash/max；外部 Claude/OpenAI/Gemini/UI-TARS 未接入；不保证其他模型效果。
- 详细已知限制见 [RELEASE_NOTES.md](RELEASE_NOTES.md) 与 [EVALUATION.md](EVALUATION.md)。

---

## 从源码运行 / 开发

```powershell
git clone https://github.com/Zmmion/luozi-v2.git
cd luozi-v2
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
python -m luozi_v2.app          # 桌面应用
python -m luozi_v2.cli --task "打开计算器，计算 12 + 34，告诉我结果。" --model qwen3.8-flash --json
python -m luozi_v2.voice --model qwen3.8-flash
```

- **构建安装器**：`powershell -ExecutionPolicy Bypass -File tools\build_app.ps1`（PyInstaller one-folder + 自检 + Inno Setup）；发布打包：`tools\package_release.ps1`。
- **测试**：`python -m unittest discover -s tests`。
- **说明**：`python -m luozi_v2.app` 是标准启动方式；`启动V2-文字任务.cmd` / `启动V2-语音.cmd` 是不安装时的源码快捷启动器。
- 目录：[`luozi_v2/`](luozi_v2/) 核心；[`luozi_v2/ui/`](luozi_v2/ui/) 前端（原生 HTML/CSS/JS，无 CDN）；[`eval/`](eval/) 评测；[`tests/`](tests/) 测试；[`tools/`](tools/) 打包/发布；[`assets/v2/`](assets/v2/) 图标；[`docs/app-preview/`](docs/app-preview/) 截图。

## 文档

- [EVALUATION.md](EVALUATION.md) — 32 任务真实评测、与旧版对比、模型结论、失败与修复记录、边界
- [ARCHITECTURE.md](ARCHITECTURE.md) — 工具优先架构、浏览器 worker、微信技能、通用应用启动、语音前厅
- [VOICE.md](VOICE.md) — 实时语音前厅（听写 → 队列 → Orchestrator）与限制
- [DOWNLOAD.md](DOWNLOAD.md) · [RELEASE_NOTES.md](RELEASE_NOTES.md) — 下载安装与 v0.2.0 发行说明
- [PUBLISH_GITHUB.md](PUBLISH_GITHUB.md) — 发布/复现构建流程
- [luozi_v2/ui/README.md](luozi_v2/ui/README.md) — UI 交互/API 契约/测试说明

## 安全与隐私

- 应用在本机运行并直接操作用户桌面；默认**不自动关闭**任务打开的应用（可在设置关闭）。
- API Key 保存在 Windows 凭据管理器（服务 `Luozi`），不写入配置、日志或页面；设置/沙盒在 `%APPDATA%\LuoziV2`。
- 微信操作没有策略限制（按用户要求）；请只让助手执行你明确授权的操作；涉及发送消息/不可逆动作前请确认。
- 目前没有额外结果验证层，通用动作的假成功风险由使用者自行判断。

## License

MIT — 见 [LICENSE](LICENSE)。

> 本项目为本地桌面助手原型；与 Anthropic、OpenAI、Google、阿里巴巴等公司的产品无隶属关系。「Computer Use」是业界通用术语，本 README 的对比仅用于说明架构取向。
