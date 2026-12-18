# Luozi v2（工具优先架构原型）

这是对 `luozi` 旧架构的重建实验：不再让实时语音模型直接看截图点坐标，而是
**强规划模型 + 确定性 Windows 工具 + 状态断言验证 + 独立评测**。
旧版保持冻结在 `D:\APP\deepseek\许愿池\保留版本\Luozi-v0.6.2-dual-safesnapshot`，本目录不改旧代码/旧安装。

## 快速开始

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2
$py = 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe'

# 单任务（真实桌面；会打开计算器/资源管理器）
& $py -m luozi_v2.cli --task "打开计算器，计算 25 × 4，再减去 10，告诉我最终结果。" --model qwen3.8-max --json

# 评测（12+ 任务；独立验收）
& $py eval\run_eval.py --models qwen3.8-max,qwen3.8-flash --json-out eval\out\report.json
```

CLI 最后一行总是 JSON：`{"success","answer","steps","turns","elapsed_s","trace","error","model","need_user"}`；进度在 stderr。
trace 写到 `eval/out/traces/`，包含每轮 Planner 决策、工具参数/结果与耗时。

## 架构一句话

```text
任务 → Orchestrator → Planner(qwen3.8-max，每轮选一个结构化工具)
     → ToolBox: 计算器 UIA / 资源管理器文件+UIA / 窗口 API / UIA 控件 / 文件系统
     → 确定性 ok/verified + 观察 → 下一轮或 finish
```

没有实时视频流、没有坐标点击、没有 LLM ActionCritic/自检循环、没有双工位抢麦。

详见 [ARCHITECTURE.md](ARCHITECTURE.md) 与 [EVALUATION.md](EVALUATION.md)；真实评测报告在 `eval/results/full-max.md`、`full-flash.md`。

## 本机真实评测（2026-12-18，13 个结构化任务，独立验收）

| Planner | 通过 | 平均耗时 | 平均步数 | 误开应用 | 文件改动 |
|---|---:|---:|---:|---:|---:|
| qwen3.8-flash | **13/13** | **9.39s** | 2.15 | 0 | 0 |
| qwen3.8-max | **13/13** | 19.00s | 1.92 | 0 | 0 |

旧版同/类似任务实测：计算器 12+34 61.5s、25×4−10 76.2s、资源管理器列 .py 51.9s；v2 flash 分别 6.6s、10.7s、11.1s，且独立验证答案、计算器显示值、真实文件列表（全量、无幻觉）、窗口/文件未改动、无误开应用。注意：这是 13 个安全结构化任务的架构验证，不等于微信/浏览器/自绘应用的开放 UI 已解决；详见 EVALUATION。
