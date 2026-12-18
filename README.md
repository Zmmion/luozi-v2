# Luozi v2（工具优先架构原型）

这是对 `luozi` 旧架构的重建实验：不再让实时语音模型直接看截图点坐标，而是
**强规划模型 + 确定性 Windows 工具 + 状态断言验证 + 独立评测**。
旧版保持冻结在 `D:\APP\deepseek\许愿池\保留版本\Luozi-v0.6.2-dual-safesnapshot`，本目录不改旧代码/旧安装。

## 当前结果（27 任务，独立验收；2026-12-18 扩展版）

| Planner | 通过 | 平均耗时 | 平均步数 | 误开应用 | 文件改动 | 超时 | 基线违规 |
|---|---:|---:|---:|---:|---:|---:|---:|
| **qwen3.8-flash** | **27/27** | **10.64s** | 2.19 | 0 | 0 | 0 | 0 |
| **qwen3.8-max** | **27/27** | 19.19s | 2.00 | 0 | 0 | 0 | 0 |

任务覆盖：计算器（7）、资源管理器/文件（5）、文件沙盒创建/追加/改名/软删除/CSV（5）、真实 Edge + Playwright DOM 浏览器（5：搜索/表单/Cookie 弹窗/读通知后关闭/点进详情）、多轮会话（2：计算器三轮、资源管理器三轮）、歧义与缺失应用（2）、当前前台（1），共 **27** 个。**0 误开应用 / 0 文件改动 / 0 超时 / 0 基线违规**。
详细分析：[EVALUATION.md](EVALUATION.md)；最终报告：`eval/results/full27-flash-v2.md`、`eval/results/full27-max-v2.md`。

## 快速开始

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2
$py = 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe'

# 单任务（真实桌面；计算器/资源管理器/本地评测页/文件沙盒）
& $py -m luozi_v2.cli --task "打开计算器，计算 25 × 4，再减去 10，告诉我最终结果。" --model qwen3.8-flash --json

# 多轮会话（--turns-file 是 JSON 字符串数组）
& $py -m luozi_v2.cli --turns-file '.\turns.json' --model qwen3.8-flash --json

# 全量评测（27 任务；独立验收；当前 flash 更快同样全过）
& $py eval\run_eval.py --models qwen3.8-flash --tasks all --timeout 150 --json-out eval\out\report.json
```

CLI 最后一行总是 JSON：`{"success","answer","steps","turns","elapsed_s","trace","error","model","need_user"}`（多轮另含 `turn_results`）；进度在 stderr。
trace 写到 `eval/out/traces/`（或 `--trace-dir`），包含每轮 Planner 决策、工具参数/结果与耗时。`eval/results/traces/` 归档了全量评测轨迹。

## 架构一句话

```text
任务 → Orchestrator → Planner(qwen3.8-flash/max，每轮选一个结构化工具)
     → ToolBox:
         计算器 UIA / 资源管理器文件+UIA / 文件沙盒写入追加改名软删除 / CSV 读取
         真实 Edge + Playwright DOM（browser_open/read/fill/select/click/close）
         窗口 API / UIA 控件 / 只读文件系统
     → 确定性 ok/verified + 结构化观察 → 下一轮或 finish
```

- 没有实时视频流、没有坐标点击、没有 LLM ActionCritic/自检循环、没有双工位抢麦。
- 文件写/改/删仅限 `_sandbox`（软删除到 `.trash`）；浏览器只控制本次启动的 Edge；不碰用户 Notepad/微信。
- 多轮：`run_conversation` 在同一进程/工具状态上顺序执行，Planner 带【之前轮次】摘要。
- 歧义：`ask_user` 不猜；缺失应用：允许失败尝试但必须诚实说明、不能误开/假称打开。
- **未加入实时语音**：按 lead 建议，语音是交互层、不是当前准确率瓶颈，等真实应用覆盖更广后再加。

详见 [ARCHITECTURE.md](ARCHITECTURE.md)、[EVALUATION.md](EVALUATION.md)、`eval/README.md`。

## 第一阶段（13 任务，历史）

13 个结构化任务上：flash 13/13（9.39s avg）、max 13/13（19.00s avg）；旧版同/类似任务实测 61.5s / 76.2s / 51.9s。历史报告为 `eval/results/full-flash.md`、`eval/results/full-max.md`；已被 27 任务扩展取代，保留可追溯。

## 边界（务必如实看待）

27 个任务仍是安全、结构化的桌面任务：计算器、资源管理器、只读 `.py` 列表、文件沙盒、本地 Edge 评测页、多轮延续、歧义/缺失应用。**不等于微信、公网网站、办公软件、自绘应用等开放 UI 已解决**；尚未接入视觉兜底（`gui-plus`/UI-TARS/外部 CUA）、语音、完整应用 UI/安装器；每个模型只跑 1 次/任务，无统计显著性；旧版对比来自不同批次。继续推进的方向：扩开放应用评测与技能、视觉兜底、语音前厅、产品化。
