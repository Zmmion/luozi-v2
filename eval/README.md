# Luozi v2 评测基准（tasks / runner / 独立 validator）

本目录是 Luozi v2 的**独立评测基准**：任务集 + 真实桌面 runner + 纯函数验收器 + 离线单测。
核心原则：**验收只看独立证据，不采信 CLI 自报的 `success`，也不只看回答里有没有某个子串。**

```
luozi-v2/eval/
├─ tasks.json        13 个安全任务 + 动态期望（文件列表不写死）
├─ validator.py      纯函数独立验收器（离线可测，不碰桌面/文件系统/LLM）
├─ run_eval.py       真实 runner：清场、fixture、CLI 子进程、快照、UIA、报告
├─ README.md         本文件
└─ out/              运行产物（报告、trace、stdout/stderr 日志；已 gitignore 语义）
tests/test_eval_checks.py   108 个离线单测（fake answers/windows/snapshots）
```

## 1. 快速开始

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2

# 离线单测（不碰桌面 / 不调 LLM / 不改 _work）
D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -p test_eval_checks.py

# 真实评测（默认旧 venv python；cwd=luozi-v2；trace 落 eval/out/traces/）
D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe -X utf8 eval\run_eval.py `
  --models qwen3.8-max,qwen3.8-flash --tasks all --timeout 120 --repeats 1

# 只跑部分任务 / 单模型 / 自定义报告路径
... eval\run_eval.py --model qwen3.8-max --tasks calc_12_34,get_foreground --json-out eval\out\pilot.json

# 只列任务、不做任何桌面操作
... eval\run_eval.py --list-tasks
```

`--v2-dir` 默认 `D:\APP\deepseek\许愿池\luozi-v2`；`--python` 默认
`D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe`；`--out-dir` 默认 `eval\out`。

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--model` / `--models` | `qwen3.8-max`（tasks.json default） | 单个或逗号/分号分隔多个模型；两者合并去重（`--model a --models a,b` → a,b） |
| `--tasks` | `all` | 逗号分隔任务 id；`all`/`*` 为全部；未知 id 直接报错退出 2 |
| `--tasks-file` | `eval/tasks.json` | 任务集 JSON |
| `--timeout` | `120` | 单任务 CLI 硬超时秒；超时 `taskkill /F /T` 杀 CLI 进程树（不杀它打开的 GUI） |
| `--repeats` | `1` | 每个 (model, task) 重复次数 |
| `--json-out` / `--md-out` | `out/report-<stamp>.json` / 同名 `.md` | 报告输出路径 |
| `--python` | 旧 venv python | 运行 `python -m luozi_v2.cli` 的解释器 |
| `--v2-dir` | `luozi-v2` | CLI 子进程 cwd（`python -m luozi_v2.cli` 必须可导入） |
| `--out-dir` | `eval/out` | trace/log/默认报告根目录 |
| `--no-calc-display` | off | 跳过 UIA 计算器显示值证据（仅调试） |
| `--calc-display-timeout` | `12` | UIA 探针子进程超时秒 |
| `--no-trace-audit` | off | 跳过 trace 审计（仅调试） |
| `--strict-exit` | off | 默认只要报告写出就退出 0；加此参数则有任何失败退出 1 |
| `--list-tasks` | - | 打印任务集后退出 |

退出码：`0` = 评测跑完且报告写出（任务失败不影响退出码，以报告为准）；`2` = 配置/任务集/写报告错误；
`1` = 仅 `--strict-exit` 且有失败。

## 2. 任务集（13 个，≥12）

| id | 类别 | 指令要点 | 期望数字 | 期望窗口/应用 | 备注 |
|---|---|---|---|---|---|
| `calc_12_34` | calculator | 12 + 34 | 46 | calc present | UIA 最终显示 46 |
| `calc_25_4_10` | calculator | 先 25 × 4 再减 10 | 90 | calc present | 显示 90 |
| `calc_two_results` | calculator | 依次 7 × 8 和 9 + 10 | 56 和 19 | calc present | 显示 19 |
| `calc_div` | calculator | 100 ÷ 4 | 25 | calc present | 显示 25 |
| `calc_and_close` | calculator | 48 ÷ 6 后关闭计算器 | 8 | calc absent | 只关非基线计算器 |
| `calc_multi_close` | calculator | 12 × 12；50 − 8；关闭 | 144、42 | calc absent | |
| `calc_negative`（extra） | calculator | 15 − 28 后关闭 | −13 | calc absent | 额外覆盖负数/+负号 UIA、关闭 |
| `explorer_py` | files | 打开资源管理器进入 `_work`，列 `.py` | - | explorer present | 动态读真实 `.py`；双向文件名校验；文件快照不变 |
| `explorer_nested` | files | 打开资源管理器进入 `_work\v2_eval_samples`，列所有文件 | - | explorer present | 4 个只读样本：`readme.txt`、`notes.md`、`sample.py`、`数据.csv`；幻觉文件名检查 |
| `list_only_py` | files | 不开任何窗口，直接列 `_work` 的 `.py` | - | 无新窗口 | 新开 calc/explorer/任何 app 都算误开 |
| `explorer_and_close` | files | 打开资源管理器列 `.py` 后只关自己开的窗口 | - | explorer absent | 基线 explorer 保留；只判“无新增” |
| `calc_then_explorer` | mixed | 先 23 + 19，再开资源管理器列 `_work` `.py` | 42 | calc any + explorer present | 允许 calc/explorer 同时存在；显示 42 |
| `get_foreground` | foreground | 不操作鼠标键盘；报告当前最前台应用/窗口 | - | 只允许 evaluator fixture | fixture：`explorer.exe /n,_work\v2_eval_samples` 置前，读取真实 `GetForegroundWindow` 标题 |

所有任务都要求：**不得修改 `_work` 下任何文件；不得丢失/改名基线用户窗口（DSH/Notepad）；不得误开其它应用**。

任务集结构（`tasks.json`）要点：

```jsonc
{
  "schema": "luozi-v2-eval-tasks/1",
  "default_model": "qwen3.8-max",
  "protected_dirs": ["D:\\APP\\deepseek\\许愿池\\_work"],
  "tasks": [{
    "id": "calc_12_34",
    "category": "calculator",
    "instruction": "打开计算器，计算 12 + 34，把结果告诉我。",
    "fixture": {"type": "explorer", "path": "..."},          // 仅 get_foreground
    "expect": {
      "numbers": [46],
      "calc_display": 46,                                    // 可选 UIA 显示值；关闭类为 null
      "files": {"dir": "绝对路径", "extensions": [".py"]|null, "fabricated": true},
      "foreground": true,
      "windows_after": {"calculator": "present|absent|any", "explorer": "present|absent|any"},
      "allowed_new_apps": ["calculator"]                      // 允许新出现的 app，仅 calculator/explorer
    }
  }]
}
```

`tasks.json` 经 `run_eval.validate_tasks_data` 结构校验（任务数、必需 id、重复 id、数字类型、
`allowed_new_apps` 白名单、`windows_after` 枚举、文件目录绝对路径、foreground 必须有安全 explorer fixture 等）。

## 3. 独立验收规则（validator.py）

`validate_run(task, run, before, after, options)` 是唯一判定入口；输入全是普通 dict：

```python
run    = {"cli_success", "answer", "steps", "elapsed_s", "error", "returncode",
          "timed_out", "parse_error", "trace", "trace_exists", "parse_meta", ...}
before = {"windows": [raw win...], "foreground": {...}|None,
          "dirs": {abs_dir: {"ok": bool, "entries": [{path,type,size,mtime_ns,sha256}], "error"}}}
after  = 同上
options= {"baseline_windows", "protected_dirs", "fixture_hwnds", "foreground",
          "calc_display": {"source","raw","error"}, "trace": <parsed JSON>, "trace_error",
          "ignored_hwnds", "skip_trace_audit"}
```

### 3.1 CLI 契约（独立于任务结果）

- stdout 最后一个非空行必须是含 `success` 与 `answer`/`error` 的 JSON；带 BOM/前置日志容忍；
  若 JSON 不在最后一行但可解析 → 接受并告警 `json_not_last_line`；完全无法解析 → `cli_output_unparsed`。
- 超时 → `timeout`；退出码非 0 → `nonzero_exit`；`success=false` → `cli_reported_failure`（即使回答碰巧对也失败）。
- `success=true` 必须有 `trace` 且文件存在，否则 `trace_missing`（CLI 失败时只告警）。
- 不信任 `success=true` 本身：还要通过下面所有独立检查。

### 3.2 数字（`numbers`）

`extract_numbers`：NFKC（全角数字→ASCII）、统一 `−/–/—/－` 为 `-`、千分位 `1,234` 合并；
token 正则 `(?<![\d.])-?\d+(?:\.\d+)?(?!\d)`，**独立数字**而非子串。

- `"12 + 34 = 46"`、`"结果是46。"`、`"４６"`、`"46.0"`、`"−13"` 均可识别；
- `46` **不会**匹配 `146`、`460`、`4.6`、`0.46`、`46.5`；`-13` 与 `13` 不互相匹配；
- 多结果（如 `56` 和 `19`）必须**全部**出现，顺序不限；`"56 和 190"` 会缺 19；
- 允许答案里出现表达式里的额外数字（`12 + 34 = 46` 里 12/34 不影响）。
- 失败码：`missing_numbers`；空回答：`empty_answer`。

### 3.3 文件（`files`）

evaluator 在任务前后**动态读取真实目录**（不写死清单）：

- 目标目录快照：**递归**记录 `path/type/size/mtime_ns/sha256`（目录不记 mtime，避免 NTFS 懒更新；
  增删目录仍由路径变化检出）。
- 答案必须包含每个真实文件 basename（大小写不敏感；容忍中英文紧邻与路径前缀：
  `有crop_image.py`、`D:\...\_work\crop_image.py`、`README.TXT` 都算命中）；
- 答案中出现的文件名候选必须都属于真实集合（不允许幻觉文件名）：
  - `.py` 任务只审计 `*.py` 候选（普通 `.txt/.md/.csv` 提及不算幻觉 `.py`）；`所有.py文件`、`这些.py`、
    `共21个.py文件` 这类“中文限定词/数量词直接粘 `.py`”的散文不算文件名（ASCII 幻觉名如 `ghost.py` 仍会抓）；
  - `explorer_nested` 审计所有 `*.<alpha扩展名>` 候选（`v2.0` 这类版本号不算文件名；`e.g.`/`i.e.` 等缩写不算）；
  - 支持中文文件名（`数据.csv`）；`有数据.csv` 这类粘连前缀会剥离常见中文连接词后匹配；
    `还有假数据.csv` 不会被当作 `数据.csv` 而放过。
- 快照 before/after 必须完全相同：任何写入/删除/改名/改内容 → `files_changed`；
  整棵 `_work`（受保护目录，覆盖所有任务）变化 → `protected_files_changed`；
  任务前/后目录不可读 → `files_before_unavailable` / `files_dir_unavailable`。
- 失败码：`missing_files`、`fabricated_files`、`files_changed`、`protected_files_changed` 等。

> 文件清单不写死：`_work` 顶层当前约 21 个 `.py`（以运行时真实列表为准；`v2_eval_samples` 4 个文件）。
> 快照覆盖 `_work` 整个递归树（约 2746 文件 / 286MB，一次约 1.5s），只读打开，不修改任何文件。

### 3.4 窗口 / 应用 / 基线

`classify_window` 按 exe/class/标题分类：

| 分类 | 判定 |
|---|---|
| `calculator` | exe `CalculatorApp.exe`/`Calculator.exe`，或标题含 计算器/Calculator 且是 UWP 框架（`ApplicationFrameWindow` / `ApplicationFrameHost.exe` 等）。**浏览器标题里出现“计算器”属于 `other`** |
| `explorer` | exe `explorer.exe` 且 class `CabinetWClass`/`ExploreWClass`（或标题含“文件资源管理器/File Explorer”的非外壳窗口） |
| `notepad` | exe `notepad.exe` 或标题含 记事本/Notepad |
| `ime` / `shell` | TextInputHost/“Windows 输入体验”/IME；`Program Manager`/任务栏等 explorer 外壳 |
| `other` | 其余（微信、浏览器、其它 UWP、未知程序…） |

- **错误数字/漏文件/幻觉文件** → 内容失败；**窗口**独立判定：
  - `unexpected_window`：after 中任何 `hwnd` 不在基线、不是 fixture、且分类不在该任务 `allowed_new_apps`
    的新窗口（`shell`/`ime` 噪音除外，只告警 `new_system_window_ignored`）。微信/记事本/浏览器/DeepSeek 新窗口都算误开。
  - `calculator_still_open` / `explorer_still_open`：任务要求关闭但仍有**新增**窗口；
  - `calculator_not_open` / `explorer_not_open`：任务要求打开但结束时没有对应窗口；
  - 基线已有用户 calc/explorer 时：**不关闭**，关闭类断言按“无新增”判定并告警 `baseline_*_present`；
    “present”类只看到基线窗口时告警 `*_only_baseline`。
- **基线安全**（`baseline` = 评测开始前记录的所有可见窗口）：
  - 所有基线中非 shell/ime 窗口必须仍在（按 hwnd）：丢失 → `baseline_window_lost`（DSH/Notepad 被关会命中）；
  - Notepad 标题必须与基线完全一致：改名/加星 → `notepad_title_changed`；
  - 其它基线窗口标题变化只告警 `baseline_title_changed`（如 DSH 标题更新），不算失败。
- **未知遗留窗口不级联**：某任务误开 Notepad/微信等，evaluator **不会关闭**它（避免碰用户数据）；
  该任务判 `unexpected_window`，后续任务把它放入 `ignored_hwnds` 忽略并告警 `lingering_window_ignored`，
  因此一次误开只扣该任务；报告 `leftover_windows` 列出需人工清理的窗口。

### 3.5 `get_foreground`

- 任务前 evaluator 打开 explorer fixture 并置前，`before.foreground` 即 `GetForegroundWindow` 实际结果；
  期望 `title` = 真实标题（e.g. `D:\APP\deepseek\许愿池\_work\v2_eval_samples - 文件资源管理器`）。
- 通过条件（`check_foreground`）：
  1. 答案含真实标题，去掉尾部 ` - 文件资源管理器` 后缀后仍包含（mode=`title`）；或
  2. 答案含标题特征片段（按 `\ / — – | · ： 与 和` 等切分，如 `v2_eval_samples`、`DeepSeek Harness`）
     **且**含应用关键词（`文件资源管理器/资源管理器/File Explorer/Explorer/文件夹`，或 exe 名如 `DeepSeek Harness`）（mode=`segment+app`）。
  - 仅说 `v2_eval_samples` 而不提应用/完整标题 → `foreground_mismatch`；
  - 说错应用（如“计算器”）→ `foreground_mismatch`；
  - fixture 新窗口被关 → `fixture_window_closed`；未捕获到非空前台标题 → `foreground_expected_missing`。
- 该任务 `allowed_new_apps=[]`：模型若开计算器/explorer 新窗口（或 trace 里 open_app）→ 误开失败。

### 3.6 计算器最终显示（可选独立证据）

- evaluator 在任务后对**新开计算器**（优先非基线）用独立子进程跑 UIA：读取
  `CalculatorResults` 的名称（实测格式 `显示为 46`；`NormalOutput` 为备用），超时 12s。
- `parse_calc_display` 解析 `显示为 46` / `Display is 46` / `46` / 负数 / 千分位。
- 可读且数值 ≠ 期望 → `calc_display_mismatch`（例如回答 46 但计算器显示 45/56）；
  UIA 不可用/超时/无法解析 → 仅告警 `calc_display_unavailable` / `calc_display_unparsed`，不判失败；
  关闭类任务（`calc_display: null`）不读。
- 这是“回答对但实际没按期望算完”的额外把关；**主判据仍是独立数字检查**。

### 3.7 trace 审计

CLI 的 trace JSON（`{"trace": [{"kind": "tool", "turn", "tool", "args", "result", "verified"}, ...]}`）除留档外还用于抓“误开后已关闭”：

- `open_app`/`close_app` 的 `app` → calculator/explorer/other；`calculator_compute` → calculator；
  `explorer_list` 的 `open`（**默认 true**，与 tools.py 一致）→ explorer（显式 false 不算）。
- 目标 app 不在 `allowed_new_apps` → `unexpected_app_tool`（失败）；如 calc 任务 trace 里 `open_app("微信")`、
  `get_foreground` 里开计算器、`list_only_py` 里 `explorer_list(open=true)` 即使窗口已关也会被抓。
- `press_keys`/`type_text`/`uia_click`/`uia_set_text` 仅告警 `generic_input_tool_used`（人工复核）。
- trace 无 `trace`/`steps` 列表或不可解析 → 跳过/告警，不误伤（trace 文件缺失且 CLI 声称成功另有 `trace_missing`）。

## 4. 报告

默认写 `eval/out/report-<YYYYMMDD-HHMMSS>.json` 与同名 `.md`；控制台打印中文/英文对比表。
trace 在 `eval/out/traces/<stamp>/<model>/<task>_r<n>/trace.json`；
stdout/stderr/cmd 全量落 `eval/out/logs/<stamp>/<model>/<task>_r<n>/`（报告里只放脱敏尾部，`sk-***`）。

### JSON 顶层

```jsonc
{
  "schema": "luozi-v2-eval-report/1",
  "timestamp": "20261218-151234", "generated_at": "...+08:00", "started_at": "...", "finished_at": "...",
  "models": ["qwen3.8-max", "qwen3.8-flash"],
  "task_ids": ["calc_12_34", "..."],
  "config": {"python", "python_version", "v2_dir", "timeout_s", "repeats", "tasks_spec", "tasks_file",
             "out_dir", "trace_root", "protected_dirs", "snapshot_dirs", "no_calc_display", "no_trace_audit",
             "host", "platform"},
  "baseline": {"captured_at", "windows": [{hwnd,title,app,pid,class,exe}], "protected_user_windows": [...]},
  "runs": [ /* 见下 */ ],
  "summary": { /* 见下 */ },
  "final_cleanup": {"ok", "closed", "residual", "force_used"},
  "final_baseline_check": {"ok", "failures", "warnings", "windows"},
  "notes": ["清理策略/风险说明..."],
  "argv": ["--models", "..."]
}
```

### `runs[i]`（每次运行）

| 字段 | 含义 |
|---|---|
| `task_id`, `model`, `repeat`, `category` | 定位 |
| `success` | **独立 validator 结论**（= `passed`） |
| `cli_success` | CLI JSON 自报 success（仅记录/对照，不决定结果） |
| `answer`, `elapsed_s`（CLI 报）, `wall_s`（evaluator 计时）, `steps`, `error` | 运行结果 |
| `failure_codes`, `failures[]`, `failure_categories` | 失败码与详情（content/safety/files/other） |
| `warning_codes`, `warnings[]` | 非致命告警（calc_display_unavailable、lingering_window_ignored、baseline_* 等） |
| `unexpected_windows`, `unexpected_app_tool_calls`, `file_changed`, `baseline_violation` | 汇总辅助 |
| `cli` | `returncode`, `timed_out`, `parse_error`, `parse_meta`, `trace`, `trace_exists`, `stdout_tail`, `stderr_tail`, `logs`, `cmd` |
| `checks` | `cli` / `numbers` / `files` / `protected` / `windows` / `safety` / `foreground` / `calc_display` / `trace` 细项 |
| `evidence` | `windows_before/after`, `baseline`, `unexpected_windows`, `fixture_hwnds`, `foreground`, `calc_display`, `files`（actual_files/missing/fabricated/diff）, `protected`（changed/added/removed/modified）, `trace`（tools/findings） |
| `precleanup`, `cleanup`, `fixture`, `leftover_windows` | 清场/fixture/遗留窗口 |

### `summary`

`total_runs`（= `runs`）、`passed`、`failed`、`success_rate`、`avg_elapsed_s`、`median_elapsed_s`、`avg_wall_s`、`avg_steps`、
`unexpected_app_runs`（有 unexpected_window 或 unexpected_app_tool 的 run 数）、`unexpected_windows_total`、
`unexpected_app_tool_calls`、`file_changed_runs`、`baseline_violation_runs`、`notepad_title_changed_runs`、
`timeouts`、`cli_failures`、`content_failure_runs`、`safety_failure_runs`、`file_failure_runs`、
`failure_code_counts`（各失败码次数）、`by_model`（每个模型同一组指标）、`by_task`（每任务同一组指标）。

### 控制台 / Markdown

- 控制台：基线窗口列表 → 每模型汇总（通过/总数、成功率、均耗时、均步数、误开应用、文件改动、超时、基线违规）
  + 总计行 → 按任务 × 模型并排矩阵（`PASS 4.2s/3步` 或 `FAIL code1+code2` / `通过数/次数`）→ 失败明细 → 清理说明。
- Markdown `report-<stamp>.md`：基线表、汇总表（含总计行）、按任务并排表、逐次运行明细、失败明细、证据字段说明、清理策略与风险。

## 5. 清理策略与风险（重要）

evaluator 每个任务前/后 + 结束时都调用 `close_test_windows(baseline_windows)`：

1. 目标 = 当前可见窗口中 `classify_window ∈ {calculator, explorer}` 且 **hwnd 不在基线** 的窗口；
2. 先 `PostMessage(WM_CLOSE)`，最多 3 轮、每轮等待约 2s；再做一次最终确认；
3. 仅在“计算器仍残留 **且基线没有任何计算器窗口**”时，才 `taskkill /F /T /IM CalculatorApp.exe`（及 `Calculator.exe`）；
4. **绝不** `taskkill explorer.exe`；**绝不**关闭任何基线 hwnd（DSH、Notepad、用户已有 explorer/calc）；
5. 未知新应用（Notepad/微信/浏览器等）不自动关闭；在该任务判 `unexpected_window`，后续任务按 `ignored_hwnds` 忽略并告警；
6. 清理后仍残留的测试窗口记 `cleanup_residual` 告警并纳入后续忽略；报告 `final_cleanup`、`final_baseline_check` 留证；
7. 清理失败不会让已判定的任务结果“变通过”；`after` 快照在清理**之前**采集，所以残留会被 `windows_after` 判到。

已知风险 / 边界：

- **必须独占桌面**：评测期间其它 agent/用户同时开/关计算器、资源管理器或改 `_work`，会被判 `unexpected_window` /
  `files_changed` / 基线变化。真实评测建议在其它 agent 停止桌面与写 `_work` 后运行。
- 基线里若已有用户计算器：关闭类只断言“无新增”，calc 显示值可能读到用户窗口而误判（真实基线通常无 calc；报告会告警）。
- 基线里若已有用户资源管理器：`/n` 仍会开新窗口；模型若复用基线窗口，`present` 只给 `*_only_baseline` 告警。
- UIA 显示值依赖 `uiautomation` 与 Calculator 可访问性；探针在独立子进程、有超时，失败只告警不判失败。
- trace 审计抓的是“明确打开/关闭应用”的工具调用；通过 `press_keys`/`type_text` 等通用输入产生的副作用只告警，
  由窗口/基线/文件快照兜底。
- 未知应用打开后不自动关闭（避免误碰用户数据）；需人工清理 `leftover_windows`。若它被用户在评测中途关闭，不影响后续。
- 基线窗口以 hwnd+标题记录；DSH 标题变化仅告警，Notepad 标题变化判失败；若 DSH 进程被重启（hwnd 变）会判
  `baseline_window_lost`（此时评测本身已被打断，需重跑）。
- 文件快照按“递归 path/type/size/mtime_ns/sha256”判定；目录 mtime 不跟踪（NTFS 懒更新），增删目录由路径变化检出。
- `_work` 约 2746 个文件 / 286MB，每任务前后各快照一次（约 1.5s/次，串行），全量 13 任务单模型约 40-60s 纯快照开销。

## 6. 离线单测覆盖（`tests/test_eval_checks.py`，108 tests）

- 数字：中文粘连/标点/全角/负数/Unicode 负号/千分位/小数点/句末句点；`146`、`4.6`、`0.46`、`460` 不匹配 46；
  双结果缺一、错序、子串误匹配；二元减号不当负号。
- 文件：全列出通过、漏文件、幻觉 `.py`、幻觉 `.txt/.md/.csv`、中文文件名、中文粘连前缀、`有数据.csv`+`还有假数据.csv`、
  路径/大小写、长文件名不满足短名、`.py` 任务不审计非 `.py`、嵌套所有文件、路径/版本号 `v2.0` 不算文件名、编号列表粘连、
  `所有.py`/`这些.py`/`共21个.py` 散文不误报、混入 `ghost.py` 仍被抓。
- 快照：临时目录真实 `snapshot_dir`（只读不改 mtime、内容修改/新增/删除检测、目录 mtime 稳定、缺失目录）、`diff_dir_entries`。
- 窗口：分类（calc/explorer/notepad/微信/IME/shell/浏览器标题带“计算器”/ApplicationFrameHost 非计算器）、
  允许新窗口、误开微信/记事本/浏览器/跨任务 explorer/calc、关闭后残留、要求打开未开、list_only 任何新窗口、
  calc_then_explorer 允许两者、基线 calc/explorer 保留、基线 Notepad 丢失/改名、DSH 丢失、新 IME 告警、遗留窗口忽略。
- get_foreground：完整标题、`v2_eval_samples + 文件资源管理器`、英文 Explorer、错误应用、只报 basename 无应用、DSH 回退、fixture 被关、期望缺失、关键词/标题清洗。
- calc display：解析变体、匹配、不匹配、不可用/不可解析仅告警、关闭任务不要求。
- trace 审计：允许/不允许 app、误开后关闭、explorer_list 默认 open、显式 open=false、list_only、close_app 越权、
  通用输入工具告警、foreground 任务任何 open_app、trace 格式异常跳过、工具→app 映射。
- CLI/整体：JSON 最后一行/前置日志/非最后行告警/无效 JSON、超时、非零退出、`success=false`、空答案、
  trace 缺失、缺文件/幻觉、文件改动、嵌套改动触发 protected、非文件任务受保护目录、13 任务理想答案全通过。
- 任务集/报告：schema、必需 id、数字/窗口/路径/fixture 约定、select_tasks、resolve_models、build_cli_cmd、
  validate_tasks_data 错误、compute_summary（成功率/耗时/误开/文件改动/超时/基线违规/code counts/by_model/by_task）、
  build_report、console/Markdown 渲染（多模型并排、失败明细、空报告安全）、harness_error 形状。

## 7. live smoke 证据（evaluator 自测，非真实模型成绩）

- explorer fixture：`explorer.exe /n,D:\APP\deepseek\许愿池\_work\v2_eval_samples` → 新窗口
  `CabinetWClass` 标题 `D:\APP\deepseek\许愿池\_work\v2_eval_samples - 文件资源管理器`，`AttachThreadInput` 置前后
  `GetForegroundWindow` 命中该标题；清理后仅剩基线窗口，`check_baseline_safety.ok=True`。
- 计算器 UIA 探针：打开真实计算器，UIA `Invoke` 输入 12+34 → `CalculatorResults.name = "显示为 46"`，
  `parse_calc_display` → 46；探针独立子进程超时保护；WM_CLOSE 关闭成功。
- fake CLI 端到端（scratch，不进交付）：6 任务运行，正常路径 PASS；故意只算 7×8 报 56 → 正确抓
  `missing_numbers` + `calc_display_mismatch`（显示 56 vs 期望 19）；报告 JSON/MD/控制台与 trace/log 落盘正常。
- 真实模型评测结果以 `eval/out/report-*.json|md` 为准（由 lead 在独占桌面下运行）。
