# 落子 Luozi v2 — 桌面小窗 UI

深色玻璃拟态悬浮小窗（约 440×700，实机 outer 约 425×663 已适配），原生 HTML/CSS/JS，
**零外部依赖、零 CDN、零网络请求**。内联 SVG 图标 + 本地 `favicon.svg`，无框架、无 npm、无构建步骤。

> 运行文件只有 4 个：`index.html`、`app.css`、`app.js`、`favicon.svg`。
> `preview/`（截图）与 `_dev/`（自检脚本/日志）是审阅与开发资料；打包时可排除以减小体积。

## 文件

| 文件 | 说明 |
| --- | --- |
| `index.html` | 结构 + 内联 SVG 图标 sprite；标题栏、Hero/orb、任务流、队列、composer、chips、状态栏、设置面板、启动页、Mock 覆盖层、Toast |
| `app.css` | 全部视觉：深色渐变/极光背景 + 颗粒、玻璃卡片、Luozi orb（呼吸/旋转/轨道点）、步骤时间线、答案卡、队列托盘、设置表单、启动/错误页、Toast、自定义滚动条、`prefers-reduced-motion`、425×663 与窄屏/矮屏适配 |
| `app.js` | 无依赖逻辑：pywebview 桥接/等待/重试、内置 Mock 后端、事件状态机、增量渲染、设置表单校验与保存、语音、窗口控制、Toast/无障碍提示、`window.__luozi` 调试钩子 |
| `favicon.svg` | 本地图标（浏览器标签页用；窗口 frameless，无标题栏图标依赖） |
| `preview/` | 最终截图（`01`–`19`，440×700@2x 与 425×663@2x） |
| `_dev/ui_smoke.py` | Mock 预览全量交互自检 + 截图脚本（Playwright + headless Edge，file://，无桌面操作） |
| `_dev/bridge_smoke.py` | 真实模式契约自检：本地 HTTP 服务 + 注入 fake `window.pywebview.api`（与 `luozi_v2/app.py` 同契约），验证桥接/延迟注入/失败重试/离线恢复 |
| `_dev/*_last.txt` | 最近一次自检完整输出 |

## 运行模式

UI 通过 `window.pywebview.api` 调用 `luozi_v2/app.py::AppApi`；**没有 pywebview 时自动进入内置 Mock 演示**。

| 场景 | 行为 |
| --- | --- |
| 真实应用（`python -m luozi_v2.app` / `LuoziV2.exe`，`http_server=True` 经 `http://127.0.0.1:<port>/` 提供页面） | 等待 `window.pywebview.api` 就绪最多 **约 9 秒**（`?real=1` 为 11 秒）；期间启动页显示“正在连接本地服务…”并在 2.6 秒后切换为“正在等待本地服务就绪，首次启动可能稍慢…”。桥接就绪后 `bootstrap` 失败会自动重试 1 次；仍失败才进入错误页。**不会**静默回退到 mock（HTTP/HTTPS 或 `?real=1` 时）。 |
| 直接双击 `index.html`（`file://`） | 等待 380ms 探测桥接，无桥接则进入 **Mock 预览** 并自动演示（约 0.5s 后开始第一条任务、2.2s 时自动排队第二条）。 |
| 错误页 | 显示可读原因 + “重试连接”（重新完整等待/重试）+ “以演示模式预览”（强制 Mock）。 |
| `?mock=1` | 强制 Mock（即使在 pywebview 内），启动快。 |
| `?real=1` | 强制真实模式；无桥接时 file:// 等 3s、http 等 11s 后进入错误页。 |
| `?auto=0` | 关闭 Mock 自动演示（仍有完整交互） |
| `?speed=2` | Mock 演示速度倍数（0.25–8，默认 1） |

**Mock 只做本地内存模拟，不会启动程序、点击桌面、访问网络或调用真实模型。** 演示任务按文案匹配脚本：

- `打开计算器，计算 12 + 34` → 4 步 + 答案 `12 + 34 = 46`
- `打开电赛小组的聊天框` → 3 步 + 答案
- `打开夸克` → 2 步；`搜索冒险王` → 3 步
- `帮我算一下。`（无数字）→ `need_user` 需要补充
- 含 `长文/写一段/详细说明…` → 长答案（测试折叠/展开，397 字）
- 含 `失败测试/演示失败/不存在/打不开` → 失败态（失败步骤 + error + 说明）
- 其它 → 通用 2 步演示；`关闭计算器` → 关闭演示
- `?mock=1` 下页脚有“演示”徽标，任务卡底部有“演示模拟”标签，明确与真实执行区分。

## API 契约（已与当前 `luozi_v2/app.py::AppApi` 对齐）

所有调用经 `apiCall(name, ...args)`：真实模式 `await window.pywebview.api[name](...args)`（兼容同步值/Promise/thenable），Mock 走 `Mock.invoke`。接口缺失或异常都会转为可读 Toast/错误页，不会产生未捕获异常。

| 方法 | 入参 | 期望返回（已按 `app.py` 实现，兼容缺省字段） | UI 用法 |
| --- | --- | --- | --- |
| `bootstrap()` | — | `{ok, version, app_name, settings{model,base_url,keep_apps_open,max_steps}, has_api_key, allowed_models, status{running,current_task,queue_len,queue,history_len}, history[≤5], paths{data,logs,traces,sandbox}, frozen}` | 启动：设置、Key 状态、数据路径、版本、模型列表、历史兜底与状态 |
| `poll_events(after:int)` | 游标（上次返回的 `next`/事件最大 `id`） | `{ok, events:[{id, ts, type, ...}], next, status}` | 每 ~300ms 轮询；离线时 1200ms 退避；连续 3 次失败显示断连条与“连接中断”，恢复后自动隐藏并 Toast |
| `run_task(task:str)` | 去空白任务文本 | `{ok, queued, position, message}` | 提交；`ok:false` 保留输入并 Toast；`queued:true` 立即显示队列条目 + “已排队，当前完成后自动执行” |
| `save_settings(payload)` | `{model, base_url, keep_apps_open, max_steps, api_key?, clear_api_key?}` | `{ok, settings, has_api_key}` 或 `{ok:false, error, settings, has_api_key}` | 保存后采用后端规范化后的 `settings/has_api_key`；失败显示内联警告 + Toast 并保留表单 |
| `test_api()` | — | `{ok, message, latency_ms}` | 按**已保存**配置测试（表单脏时结果下方提示）；显示成功/失败、message 与延迟 |
| `voice_start()` | — | `{ok, already_running?, message?}` | 主界面：成功后内联提示条；设置内：内联状态 + Toast；失败 Toast |
| `minimize()` | — | `{ok}` / `{ok:false,error}` | 标题栏“—” |
| `hide_window()` | — | `{ok}` / `{ok:false,error}` | 标题栏“×”关闭到托盘（**不调用 `window.close`**、不退出任务） |
| `open_data_dir()` | — | `{ok, path}` / `{ok:false,error}` | 设置-关于“打开数据目录” |
| `quit_app()` | — | `{ok}` / `{ok:false,error}` | 设置-关于“退出落子”（两步确认：先变为“再次点击确认退出”，3.6s 内再次点击才调用） |
| `clear_history()` | — | `{ok}` | “清空历史”：先调后端再清 UI 已完成卡片（运行中任务保留）；后端无此方法时仅清 UI |
| `get_status()` | — | `{ok, status}` | 已支持（当前 UI 主要用 poll 响应里的 `status`，未调用也可） |

### 事件 → 界面

| 事件 | 处理 |
| --- | --- |
| `user(task)` | 仅提交日志；卡片由 UI 乐观创建（`queued:false`）/`start` 时创建，避免与 `queued` 重复 |
| `queued(task, position)` | 加入待执行队列（按 position 插入，去重），队列托盘显示“已排队，当前完成后自动执行” |
| `start(task)` | 复用/创建当前任务卡（“执行中”，顶部扫光 + 计时器）；从队列移除 |
| `step(task, turn, tool, summary, ok, verified, elapsed_s)` | 追加时间线步骤：工具中文名 + 原始 `tool` 代码、摘要（最多 2 行）、耗时、`成功/失败` + `已验证/未验证` 小标；`ask_user` 显示“等待补充” |
| `answer(task, success, answer, steps, elapsed_s, error, need_user, trace, model, ts)` | 完成态：`done` 青绿 / `fail` 玫红（error 框 + 说明）/ `ask` 琥珀（“需要补充”+ 提示重新提交）；答案卡支持多行、段落、`**粗体**`、`` `代码` ``、标题、有序/无序列表；过长自动折叠“展开全文 · N 字”；步骤默认收起可展开；可复制原始答案 |
| `cleanup(summary)` | 附加到最近完成卡：“已清理本任务打开的应用”脚注（`keep_apps_open=false` 时后端会发） |
| `error(message)` | 有活动任务 → 该卡转 `fail` 并显示错误；否则 Toast |
| `status(...)` | 可选兼容：同步 `running/current_task/queue` |

其它实现细节：

- `poll_events` 的 `status.queue` 作为队列权威快照（轮询请求早于本地提交时跳过，避免覆盖乐观队列）；`awaiting` 卡片会从队列快照去重。
- 状态机支持**刷新/重开后的恢复**：启动时从 `after=0` 回放事件（最多 1500 条）重建当前任务、步骤、队列与历史，再合并 `bootstrap.history` 中未被事件覆盖的条目（防止事件被裁剪）。
- 历史保留 **最近 5 条已完成任务**（加上运行中/排队），超出从最旧移除；“清空历史”写 `localStorage` 清空标记（`id ≤ mark 且 ts ≤ clearTs` 的旧事件回放时跳过），因此同一后端进程内刷新不会“复活”已清空的历史；新事件（更高 id 或更晚 ts）不受影响。
- 草稿存 `localStorage`（`luozi.v2.ui.draft`，≤2000 字），**API Key 从不写入 localStorage/日志/页面文本**；保存成功后输入框清空；页面文本中不出现 Key。
- 真实模式**不会**自动演示；只有 `?mock=1`/无桥接回退的 Mock 才自动运行演示任务。

## 界面与交互

- **标题栏 46px**：品牌 `落子` + `v2` 徽标 + 在线/执行中/排队中/离线小点；右侧 齿轮（设置）、—（最小化）、×（关闭到托盘，任务不中断）。`pywebview-drag-region` 只包住左侧品牌+空白拖拽区（`.titlebar__drag`，`flex:1`，高 46px），按钮区在拖拽区之外。
- **Hero**：Luozi orb（“落”字渐变球 + 旋转 conic 环 + 轨道青绿光点 + 星芒 + 呼吸光晕）+ “说一句，落子来做。” + 状态胶囊（`空闲 · 随时待命` / `执行中 · N 步 · 排队 M` / `排队 N · 即将开始` / `连接中断 · 正在重试`）。执行中/排队时 Hero 自动收紧（orb 64→46、副标题收起），把空间让给步骤流。
- **任务流**：空状态引导卡（“把第一件小事，交给落子。” + 三步流程 + 隐私/保留应用说明）；有任务时最近 5 条历史卡 + 运行中卡；新增步骤有入场动画；运行中显示跳动的“落子正在思考下一步…”与实时计时；答案到达时自动展开答案、收起步骤并平滑滚到底部；用户上翻阅读历史时，新步骤不强行拉回（接近底部才跟随）。
- **队列**：执行中继续提交自动排队；托盘固定显示在 composer 上方（数量、提示、条目列表，最多滚动 62px）；排队时主按钮仍为“交给落子”，输入区提示切换为“执行中 · 新任务会加入队列，当前完成后自动执行”，提交后 Toast“已排队，当前完成后自动执行”。
- **输入**：多行自适应（43→86px）、`Ctrl+Enter` 提交（`⌘+Enter` 亦支持）、普通 `Enter` 换行、空输入提交按钮禁用（`Ctrl+Enter` 空提交会轻抖 + Toast 提示）、2000 字上限与计数、示例 chips 点击填入（不直接执行，便于修改）、草稿自动保存。
- **设置（同窗口滑入，非新窗口）**：标题“设置 / 偏好与连接” + “返回主界面” + 关闭 ×；右侧滑入覆盖主界面（主界面 `inert` + `aria-hidden`，背景缩放虚化）；`Esc` 关闭；Tab 焦点圈闭在设置内；打开时焦点置于滚动区域、关闭回到齿轮图标。
  - 模型与接口：Planner 模型（`qwen3.8-flash · 推荐/更快`、`qwen3.8-max · 更强推理`、`qwen4-max · 旗舰`；按 `bootstrap.allowed_models` 渲染并保留当前值）；API Key（密码框，已配置时 placeholder 为 `已配置（留空不修改）`；已配置徽标；显示/隐藏眼睛；清除 Key ↔ 撤销清除；未配置时清除按钮禁用）；测试连接（loading → 成功/失败 + message + 延迟 ms，脏表单有提示）；高级设置（Base URL，可折叠，留空用默认；客户端校验 `http(s)://`）。
  - 行为：`任务结束保留应用` 开关（默认开，`role=switch`，`aria-checked`；关时描述与底栏文案同步为“自动清理应用”）；`最大工具步数` 4–12（range + −/+ 按钮 + 当前值胶囊 + 进度渐变）；保存成功后底栏模型/保留应用提示即时更新。
  - 语音：说明“语音前厅由独立进程运行；点击主界面语音按钮启动”、模型 chip、`启动语音前厅` 按钮（成功/失败内联状态）。
  - 数据/关于：数据路径（截断 + title 全路径）、`打开数据目录`、本机原型/Key 不明文声明、两步确认的 `退出落子`、版本 `bootstrap.version`。
  - 底部：`恢复默认`（只填默认值不保存，需点保存生效）+ 未保存提示 + `保存设置`（loading；成功 Toast“已保存”；失败内联 alert + Toast，不丢失表单）。
- **Mock 模拟**：最小化/关闭到托盘/退出不会真的关页面，而是显示覆盖层说明（“已最小化（演示）”“落子已收起到托盘”“已退出落子（演示）”，点“回到落子/重新打开落子”返回或重载），用于预览所有窗口控制路径；真实模式下这些覆盖层不会出现。
- **Toast**：顶部居中，最多 3 条，成功/失败/警告/队列/语音图标 + 可关闭；错误 5s、普通 3s 左右；移动/淡出动画。
- **可访问性**：语义按钮/`aria-label`/`title`、`role=switch`、`role=dialog` + `aria-modal`、`aria-live` 状态/错误/Toast/隐藏 `sr-live`、可见 `:focus-visible` 环、`prefers-reduced-motion` 关闭所有动画（orb/扫光/骨架/跳动点/过渡）。
- **响应式**：440×700 设计基准；实测 425×663 无横向溢出、dock 贴底（`statusbar` bottom=663）、空状态/运行/设置均可滚动且完整；≤400px 收紧间距；≤640px 矮屏收紧 Hero/隐藏副标题；≤560px 隐藏 chips/flow。所有滚动区域自定义细滚动条。

## 截图（`preview/`）

440×700 @2x（880×1400）：

| 文件 | 内容 |
| --- | --- |
| `01-idle.png` | 空闲主界面：orb + 空状态引导 + chips + composer（空输入按钮禁用）+ 底栏（演示徽标） |
| `02-running-queue.png` | 执行中：3 步时间线（工具/摘要/耗时/成功/已验证）+ 思考动画 + 排队托盘（“已排队，当前完成后自动执行”）+ 状态胶囊 `执行中 · 3 步 · 排队 1` |
| `03-answer-next-task.png` | 第一条任务完成（答案卡 + 折叠步骤）→ 第二条自动开始（历史条 1/5） |
| `04-history.png` | 两条完成的历史（2/5、清空历史、答案、步骤按钮、演示标签） |
| `05-answer.png` | 单条计算任务完成：答案卡富文本（`12 + 34 = 46` 加粗） |
| `06-long-answer.png` / `07-long-answer-expanded.png` | 长答案折叠（“展开全文 · 397 字”，渐隐遮罩）/ 展开全文（标题、列表、加粗） |
| `08-failure.png` | 失败态：未能完成（玫红/琥珀）+ 失败步骤 + error 框 + 说明 |
| `09-need-user.png` | `need_user`：需要补充（琥珀）+ 追问答案 + “补充信息后，重新提交任务即可继续” |
| `10-settings-model.png` | 设置-模型与接口（干净、首屏） |
| `11-settings-connection.png` | 设置编辑中：模型改为 max、Key 待更新（掩码）、步数 9、关保留应用、Base URL、测试连接成功 + 脏表单提示、未保存红点提示 |
| `12-settings-behavior.png` | 设置-行为（开关、步数滑杆与 −/＋、语音前厅卡） |
| `13-settings-about.png` | 设置-关于/数据目录/退出（底部） |
| `14-settings-test-fail.png` | 测试连接失败态（含延迟 3020ms） |
| `15-mock-quit-cover.png` | Mock 退出覆盖层（演示说明） |
| `16-realsize-idle-425x663.png` | 425×663 实机窗口尺寸-空闲 |
| `17-realsize-running-425x663.png` | 425×663 实机窗口尺寸-执行中 + 排队 |
| `18-realsize-settings-425x663.png` | 425×663 实机窗口尺寸-设置 |
| `19-boot-error.png` | 启动失败页（可读原因 + 重试连接 + 以演示模式预览） |

截图由 `_dev/ui_smoke.py` / `_dev/bridge_smoke.py` 用 headless Edge（Playwright）生成；**没有启动真实 app、没有操作桌面窗口**（脚本只用 `file://` 与 `127.0.0.1`）。演示内容均为 Mock 数据，非真实任务结果。

## 自检

```powershell
# 仓库根：D:\APP\deepseek\许愿池\luozi-v2
& 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe' -X utf8 luozi_v2\ui\_dev\ui_smoke.py
& 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe' -X utf8 luozi_v2\ui\_dev\bridge_smoke.py
```

最近结果（最终运行文件版本，见下）：

- `ui_smoke.py`：**126 passed, 0 failed**（`_dev/ui_smoke_last.txt`）——空闲/空提交/回车、chips、Ctrl+Enter、执行/排队/历史/步骤展开收起/复制/清空+刷新标记/草稿恢复、长短答案折叠、失败/补充、自动演示、减弱动效、语音、最小化/托盘 mock 覆盖层、设置全流程（模型/Key/开关/步数/Base URL/测试成功与失败/保存/校验/恢复默认/清除 Key/语音/数据目录/退出）、425×663 布局。
- `bridge_smoke.py`：**99 passed, 0 failed**（`_dev/bridge_smoke_last.txt`）——真实模式经 HTTP 提供页面 + fake `window.pywebview.api`：真实模式不发演示、Ctrl+Enter→run_task→步骤→答案、排队、步骤展开、设置读取/测试/保存/清除 Key/语音/数据目录/退出、清空历史、离线断连→重连、**延迟 2.4s 注入桥接仍能启动**、bootstrap 失败自动重试 1 次、连续失败→错误页→重试成功、错误页→演示预览、**HTTP 下无桥接等待约 9.1s 后显示超时错误（不静默 mock）**、`?mock=1` 快速启动。
- 两套脚本均监听 `pageerror` / `console.error|warning`：**0 控制台错误/警告**；`ui_smoke` 检查到 **0 外部请求**（全部 `file:`）。
- 说明：真实 pywebview 窗口渲染（WebView2 字体/DPI/圆角/拖拽/托盘）无法由无桌面自检覆盖，需 lead 真机确认；本 UI 已按 `app.py` 的 `http_server=True` 启动方式将等待时间改为 9s 并对 425×663 做了布局实测。

## 已知限制 / 说明

- 后端没有“取消任务 / 删除单个排队项 / 暂停”API，UI 也未提供；清空历史只影响已完成记录，不中断运行中任务与队列。
- `test_api()` 按后端契约只使用**已保存**的模型/Key/Base URL；表单有未保存修改时结果下方会明确提示“本次测试使用的是已保存的配置”。
- 语音前厅是独立进程，后端不回传其运行状态；UI 只根据 `voice_start()` 返回显示“已启动/已在运行”的一次性提示（内联提示条 9s 后自动收起，可手动关闭），无法感知用户之后在语音窗口按 Ctrl+C 停止。
- 历史上限为 5 条（后端 `history()` 也是 5）；`trace` 路径保存在卡片状态中但未在界面展示（避免暴露本机路径细节；如需可在后续加“查看轨迹”）。
- 进度条为不确定扫光（后端不提供总步数/百分比）；计时基于收到 `start`/`step` 的本地时间，`answer.elapsed_s` 为后端权威耗时。
- 真实模式只做了 fake bridge 契约自检；真实 WebView2 的 `window.pywebview.api` 注入时延、`pywebview-drag-region` 拖拽行为与托盘显隐需真机验证（启动等待已放宽到 9s + 自动重试 1 次 + 手动重试 + 演示回退）。
- 若用 PyInstaller `--add-data luozi_v2/ui;luozi_v2/ui` 打包整个目录：`preview/`（约 10MB）与 `_dev/` 会一并带入；建议构建时排除这两个子目录（或只在发布仓库保留），不影响运行。
- Mock 脚本仅用于演示状态；切换后端后真实任务结果以 `poll_events` 为准。

## 最终冻结版本（运行文件）

| 文件 | 大小 | mtime | sha256 |
| --- | --- | --- | --- |
| `index.html` | 33,420 B | 2026-12-19 02:10:25 | `b92136ec681e6a0c2bf0ba4a0697b04e7474eb788ebb8e27703f0203c7a22542` |
| `app.css` | 89,328 B | 2026-12-19 02:10:25 | `a141f8d2db0479ad7cae0c659d994dda6f286f802d7a88fd5513a52784c25f02` |
| `app.js` | 119,670 B | 2026-12-19 02:15:56 | `91a5c0d204a43dbd386315f9dfdbbabea5ec86aaeb4c27a684641764e2936362` |
| `favicon.svg` | 1,445 B | 2026-12-19 02:08:13 | `5f73adcf80b4c4033ca023a2654f553c0c844cbc7b44eaa207f39475980810a4` |

冻结后不再修改这 4 个运行文件；仅可补充 `preview/`、`_dev/` 与本文档。
