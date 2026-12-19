# 落子 Luozi v2

> **一句话，交给落子。** 一个本地 Windows 桌面助手：**工具优先 + 视觉兜底**，而不是让模型盯着截图一步步点坐标。

Luozi v2 是一个开源（MIT）的 Windows 桌面 AI 助手原型。它用规划模型（qwen3.8-flash / qwen3.8-max 等）选择**确定性工具**——计算器、资源管理器、文件沙盒、Edge 浏览器 DOM、微信窗口/聊天、通用应用启动——来真实操作电脑；只有 UIA/DOM 看不到的自绘界面才用视觉定位兜底。

当前发行版：**v0.2.0**（桌面应用版；全新 440×700 无边框置顶小窗 + 设置 + 任务队列 + 安装器/便携版）。

<p align="center">
  <img src="docs/app-preview/01-idle.png" width="360" alt="Luozi v2 小窗空闲状态">
  <img src="docs/app-preview/02-running-queue.png" width="360" alt="Luozi v2 执行中与排队">
</p>

更多界面截图在 [`docs/app-preview/`](docs/app-preview/)。

---

## 下载与安装

**GitHub Releases：** <https://github.com/Zmmion/luozi-v2/releases/tag/v0.2.0>

| 文件 | 说明 |
|---|---|
| **[LuoziV2-Setup-0.2.0.exe](https://github.com/Zmmion/luozi-v2/releases/download/v0.2.0/LuoziV2-Setup-0.2.0.exe)** | **推荐 · 安装版**（约 70 MB）：per-user 安装，无需管理员；开始菜单 + 可选桌面快捷方式 + 卸载器 |
| **[LuoziV2-0.2.0-win64-portable.zip](https://github.com/Zmmion/luozi-v2/releases/download/v0.2.0/LuoziV2-0.2.0-win64-portable.zip)** | **便携版**（约 78 MB）：解压即用，不写安装记录 |
| [SHA256SUMS.txt](https://github.com/Zmmion/luozi-v2/releases/download/v0.2.0/SHA256SUMS.txt) | 安装器、便携包与文档的 SHA-256 校验值 |
| [DOWNLOAD.md](DOWNLOAD.md) · [RELEASE_NOTES.md](RELEASE_NOTES.md) · [README.txt](assets/v2/APP-README.txt) | 下载/安装/校验/卸载说明 · 版本变更与已知限制 · 应用内使用说明 |

**系统要求**：Windows 10 / 11 x64；已安装 Microsoft Edge WebView2 Runtime（Win11 自带）；需要网络访问模型 API。

**安装后的位置**：`%LOCALAPPDATA%\Programs\LuoziV2\LuoziV2.exe`（开始菜单/桌面「落子 Luozi v2」）。  
**用户数据**：设置/沙盒在 `%APPDATA%\LuoziV2`；日志/trace/浏览器 profile 在 `%LOCALAPPDATA%\LuoziV2`；卸载保留用户数据。  
**说明**：安装包未做代码签名，Windows SmartScreen 可能提示「已保护你的电脑」；如确认从本仓库 Release 下载，可按「更多信息 → 仍要运行」。安装器与本机旧版「落子 Luozi 0.6.x」并存，不覆盖旧版程序/数据。

### 首次使用

1. 打开应用 → 右上角 **设置** → 填写自己的 `DASHSCOPE_API_KEY`（保存到 Windows 凭据管理器，不写入配置/日志）→ **测试连接** → 保存。
2. 回到主界面输入任务，例如：
   - `打开计算器，计算 12 + 34，告诉我结果。`
   - `打开夸克。`
   - `搜索冒险王。`
   - `打开电赛小组的聊天框。`（示例，换成你的聊天名）
3. 执行中可继续提交，新任务会排队，当前完成后自动按顺序执行；任务结束默认**不自动关闭**打开的应用；可在设置里关闭该行为。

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

---

## 功能现状（v0.2.0）

**桌面应用**
- 440×700 无边框、置顶、可拖拽小窗；深色玻璃拟态 + 光球主视觉；步骤时间线 / 排队 / 答案卡 / 失败 / 需补充信息。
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
- 离线测试 416 个（25 个 opt-in 真实 UI 测试）；UI Mock 126/126、桥接契约 99/99；打包自检 28 项（frozen=true）。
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
