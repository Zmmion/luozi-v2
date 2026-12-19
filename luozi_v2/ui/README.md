# 落子 Luozi v2 — 桌面小窗 UI（v2.1）

深色玻璃拟态悬浮小窗（全尺寸 440×700 / 实机 outer 约 425×663；**v2.1 新增：可缩小为 440×360 的语音小窗**，并显示语音输入语言与实时转写/答案），原生 HTML/CSS/JS，
**零外部依赖、零 CDN、零网络请求**。内联 SVG 图标 + 本地 `favicon.svg`，无框架、无 npm、无构建步骤。

> 运行文件只有 4 个：`index.html`、`app.css`、`app.js`、`favicon.svg`。
> `preview/`（截图）是审阅资料；自检脚本与日志在 `_work/ui_dev/`（**不在** `ui/` 运行目录内）。当前版本 **0.2.1**。

## 文件

| 文件 | 说明 |
| --- | --- |
| `index.html` | 结构 + 内联 SVG 图标 sprite；标题栏（缩小/展开 pill）、Hero/orb、语音条、任务流、队列、composer、chips、状态栏、设置面板、**紧凑语音面板**、启动页、Mock 覆盖层、Toast |
| `app.css` | 全部视觉：深色渐变/极光背景 + 颗粒、玻璃卡片、Luozi orb（呼吸/旋转/轨道点）、步骤时间线、答案卡、队列托盘、设置表单、启动/错误页、Toast、自定义滚动条、`prefers-reduced-motion`、425×663 与窄屏/矮屏适配；**v2.1**：紧凑语音小窗（440×360）、全尺寸语音条、波形/呼吸/光环动效 |
| `app.js` | 无依赖逻辑：pywebview 桥接/等待/重试（`bridgeReady` 以 `api.bootstrap` 为函数为准 + NO_API 继续等待）、内置 Mock 后端（含语音脚本流程）、事件状态机（任务 + `voice_*`）、增量渲染、设置表单校验与保存、语音、`set_compact`、窗口控制、Toast/无障碍提示、`window.__luozi` 调试钩子 |
| `favicon.svg` | 本地图标（浏览器标签页用；窗口 frameless，无标题栏图标依赖） |
| `preview/` | 最终截图（`01`–`19` 为全尺寸/设置/启动页；`20`–`37` 为 v2.1 紧凑语音小窗 / 全尺寸语音条 / 425×663 实机尺寸） |
| `_work/ui_dev/ui_smoke.py` | v2.0 全量交互自检 + 截图脚本（Playwright + headless Edge，file://，无桌面操作） |
| `_work/ui_dev/bridge_smoke.py` | 真实模式契约自检：本地 HTTP 服务 + 注入 fake `window.pywebview.api`（与 `luozi_v2/app.py` 同契约），含延迟注入、失败重试、离线恢复、**真实 compact + voice_* 事件**、**API 早到/方法晚注入（NO_API 竞态）** |
| `_work/ui_dev/compact_voice_smoke.py` | v2.1 自检 + 截图脚本：紧凑模式全流程（空态/partial/final/排队/答案/长答案/失败/需补充/出错/停止）、缩小/展开、视口自适应、全尺寸语音条、减弱动效 |
| `_work/ui_dev/*_last.txt` | 最近一次自检完整输出 |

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

截图由 `_work/ui_dev/ui_smoke.py` / `_work/ui_dev/bridge_smoke.py` / `_work/ui_dev/compact_voice_smoke.py` 用 headless Edge（Playwright）生成；**没有启动真实 app、没有操作桌面窗口**（脚本只用 `file://` 与 `127.0.0.1`）。演示内容均为 Mock 数据，非真实任务结果。

## 自检

```powershell
# 仓库根：D:\APP\deepseek\许愿池\luozi-v2
& 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe' -X utf8 _work\ui_dev\ui_smoke.py
& 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe' -X utf8 _work\ui_dev\bridge_smoke.py
& 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe' -X utf8 _work\ui_dev\compact_voice_smoke.py
```

最近结果（最终 0.2.1 运行文件版本，见下；日志在 `_work/ui_dev/*_last.txt`）：

- `ui_smoke.py`：**126 passed, 0 failed**（v2.0 全量回归）——空闲/空提交/回车、chips、Ctrl+Enter、执行/排队/历史/步骤展开收起/复制/清空+刷新标记/草稿恢复、长短答案折叠、失败/补充、自动演示、减弱动效、语音（旧提示条/失败 toast）、最小化/托盘 mock 覆盖层、设置全流程（模型/Key/开关/步数/Base URL/测试成功与失败/保存/校验/恢复默认/清除 Key/语音/数据目录/退出）、425×663 布局。
- `bridge_smoke.py`：**127 passed, 0 failed**（真实模式契约，fake pywebview over HTTP）——T1–T7（真实模式不演示、run_task/排队/步骤/设置/语音/清空/离线重连、延迟 2.4s 注入、bootstrap 失败重试、错误页→重试/演示、无桥接约 9.2s 超时、`?mock=1` 快速启动）＋ **T8**：`bootstrap.compact=true`、`voice_start` 含 `running/language`、`voice_partial/final/task_start/step`（**step 无 task**）`/answer` → 紧凑答案卡、`set_compact(false/true)` 往返 + 全尺寸语音条；**T9**：`window.pywebview.api` 先存在但 `bootstrap` 等方法晚 1.8s 注入 → 仍 real 启动成功、不出现假的“接口未就绪”错误页。
- `compact_voice_smoke.py`：**112 passed, 0 failed**（v2.1）——440×360 自动紧凑、空态引导/语言徽标、语音启动→partial→final→执行中+排队→两条答案、上一句、状态胶囊、复制、最小化 mock 覆盖层、长答案折叠/展开滚动/收起、失败/需补充/语音出错/语音停止、缩小/展开 pill 与 `set_compact` mock、视口 440×700↔440×360 自动切换、`?compact=1`、425×340、全尺寸语音条（隐藏/partial/最近答复/停止/不破版）、425×663 全尺寸+语音条、减弱动效。
- 三套脚本均监听 `pageerror` / `console.error|warning`：**0 控制台错误/警告**；`ui_smoke` 检查到 **0 外部请求**（全部 `file:`）；`compact_voice_smoke` 同样 0 外部请求。所有脚本只用 headless Edge + `file://` / `127.0.0.1`，不启动真实 app、不操作桌面。
- 说明：真实 WebView2 窗口渲染/拖拽/托盘由 lead 真机验证；v2.1 已由 lead 真机联调确认：缩小 → CSS 440×360、紧凑面板显示语言徽标与 partial/答案卡、展开恢复 440×700。

## v2.1 增量：缩小为语音小窗 + 语音输入文字 / 语言显示

### 1) 缩小 / 展开

- 标题栏新增醒目的「缩小」pill（`#btnCompact`，`title`/`aria-label` = **缩小为语音小窗**，图标 `#i-shrink`），点击 → `api.set_compact(true)` → 后端 `window.resize(440, 360)`；紧凑标题栏显示「展开」pill（`#btnExpand`，`title`/`aria-label` = **展开完整窗口**）→ `api.set_compact(false)` → `window.resize(440, 700)`。紧凑下仍保留最小化（—）、关闭到托盘（×）与 `.pywebview-drag-region` 拖拽区（标题栏高 42px）；「缩小」/设置齿轮在紧凑下隐藏；全尺寸下「展开」隐藏。
- 实测尺寸：**紧凑 440×360 CSS**（真实 `resize(440,360)` 后；初始外窗约 425×~340 也走紧凑布局并自适应），**全尺寸 440×700 CSS**（初始外窗约 425×663）。`?compact=1` 可在 440×700 预览紧凑布局；视口高 ≤430 且宽 ≤520 时自动进入紧凑，恢复到较大视口时自动展开（mock 手动点击的紧凑不因视口未变而误展开）；`bootstrap.compact=true` 优先。
- `set_compact` 失败/超时 → Toast（“缩小失败：…”/“展开失败：…”），保持原布局；请求中 `compactPending` 防重复点击。Mock 的 `set_compact` 同样返回 `{ok, compact, width, height}` 并记录 `compact`；在普通浏览器预览里 `window.resizeTo` 通常被忽略，可用 DevTools 设备模式设 440×360 视口或运行 `compact_voice_smoke.py` 查看（真实 app 由后端 resize）。
- 紧凑时自动关闭设置面板并隐藏普通主页（Hero/输入框/chips/任务流/底栏/设置）；展开回到主界面并把焦点还给输入框。

### 2) 紧凑语音面板（`#viewCompact`）

- 顶部：发光语音 orb（状态变色：听=靛紫、执行=琥珀、错=玫红、待机=靛蓝）+ **语言徽标 `语音输入 · 中文（自动识别）`**（`#cLangPill` / `#cLangBadge`，来自 `bootstrap.voice.language` / `voice_start.language` / `voice_state.language`，默认“中文（自动识别）”）+ 状态胶囊（`语音待命` / `正在连接…` / `正在听…` / `正在执行…` / `正在执行 · 排队 N` / `正在听 · 排队 N` / `语音出错` / `语音已停止` / `连接中断 · 重试中`）。
- 大号实时转写区（17px）：`partial` 实时追加（换行/滚动 + 闪烁光标 + 波形）；`final` 定格并显示「已识别 / 已排队 / 执行中 / 未执行」小标；新一句说话时（partial 或 speech_started）下方显示「上一句 · 最近一次 final」；无转写时显示“正在听，请说话…”；完全无语音记录时显示居中空态：发光 orb + **「点击语音，说话即可」** + “识别语言文字会实时出现在这里 · 支持中文自动识别”。
- 最近一条语音任务卡（`section.cv-ans`）：执行中 → 扫光边 + 执行中 badge + 语音任务 + 步数 + 任务文本 + 最新 step；完成 → 已完成「…」+ 步数·耗时 + 复制按钮（复制原始 Markdown 文本，1.7s 完成态）+ 富文本答案（粗体/代码/标题/列表）；失败 → 未能完成（玫红）+ error 行 + 说明；`need_user` → 需要补充（琥珀）+ 追问 + “补充信息后，重新提交任务即可继续”；长答案默认折叠（“展开全文 · N 字”，76px + 渐隐遮罩），展开后完整显示并在紧凑面板内滚动，可“收起”。
- 待执行队列行（`待执行 N · task…`，琥珀）；`voice_state=error` 时显示错误提示条（`语音前厅出错：…`，可点「启动语音」重试），错误期间不被后续 partial/speech 事件盖掉；`voice_exit` 或 `running=false` 后清空 partial/队列并显示“语音已停止”，**保留**最后转写、答案卡与错误提示移除。
- 底部固定操作：主按钮 `#cBtnVoice`（未运行“启动语音”/运行中“语音运行中”+ 青绿脉冲点 + 波形图标；点击已运行会调 `voice_start` 并得到 `already_running` 提示；loading 态）；中间一行提示（“直接说话即可 · 按 Ctrl+C 停止语音窗口”/“正在执行语音任务，继续说话会自动排队”/“语音已停止 · 点「启动语音」再次开启”）；右侧 `#cBtnExpand` “展开”。
- 440×360 下：标题栏 42 + 顶行 30 + 操作 37 固定，中间内容区约 224px 可滚动；长转写 transcript 自身 `max-height` 内滚动；整页无横向溢出（`documentElement.scrollWidth <= innerWidth`、`scrollHeight <= innerHeight`）。无记录/无答案时 transcript 垂直居中；有答案卡时自上而下排布。
- 空态/听写态用大 orb 呼吸/光环/波形动效；`prefers-reduced-motion` 下全部静止。

### 3) 全尺寸语音条（`#voiceStrip`，hero 下方）

- 仅当 `voice.running` 或已有语音记录（partial/final/tasks/queued）或 error 信息时显示；空闲时完全隐藏，不影响原布局。显示时 `#app[data-voice="on"]`，空状态卡自动收紧（隐藏说明段）以让出空间。
- 内容：状态 orb（颜色同紧凑）→ 两行主区：①「语音输入 · 中文（自动识别）」+ 状态（正在连接/正在听/正在执行/语音已停止/语音出错）+「排队 N」chip；② 实时文本（partial 波形+光标 / final 勾选 / 占位或启动提示）；③ 最近一条语音任务预览（正在执行：最新 step；已完成：“最近答复 …”；失败：“未能完成 …”；需补充：“想确认 …”）。右侧「语音小窗」按钮（`#btnVoiceCompact`）→ `set_compact(true)` 直接缩小。
- 停止后语音条仍在（“语音已停止”+ 最后 final/最近答复），直到有新的语音或（重新）启动；`voice_exit` 时 Toast“语音前厅已停止”；语音失败 Toast；全尺寸下语音答案完成时 Toast“语音任务完成 · …”（紧凑下成功不弹 Toast，避免盖住答案卡；失败/需补充仍 Toast）。
- 全尺寸启动语音仍保留原底部内联提示条“语音前厅已启动（独立窗口），按 Ctrl+C 停止”（9s 自动收起/可关）；紧凑下用状态胶囊/转写区/提示行表达，不弹提示条。

### 4) 新增 / 变更的 JS API 与事件（已与 `luozi_v2/app.py` / `voice.py` 对齐）

| 接口/事件 | UI 使用 |
| --- | --- |
| `set_compact(flag)` → `{ok, compact, width, height}` | 「缩小/展开」及语音条「语音小窗」；`ok:false`/异常 → Toast，不切换；失败保留原布局；`S.compact`/`#app[data-compact]` 切换 UI；窗口 resize 由后端做 |
| `bootstrap.compact`、`bootstrap.voice {running, state, language}` | 初始紧凑判定（`compact:true` 优先于视口检测）；语音初始运行状态/语言（另兼容顶层 `voice_running` / `voice_state` / `voice_language`）；事件回放会覆盖为更新状态 |
| `voice_start()` → `{ok, already_running, running, language, message}` | 设置 `voice.language`、`running`；首次点击乐观显示“正在连接…”；`already_running` 时保持现有记录/状态并提示“已在运行”；失败 Toast/内联提示（不改运行态） |
| `voice_state {running, state, language, message?, task?, queued?}` | `connecting / listening / executing / idle / error / exited`；更新状态胶囊/orb/品牌点；`error` → Toast + 错误条（保持到 exit/恢复）；`exited`/`running:false` → 已停止；非 listening/executing 清 partial；不改契约 |
| `voice_speech_started {}` | 清 partial、标记正在说话；转写区回“正在听，请说话…”；显示上一句；不覆盖 `executing`/`error` 状态 |
| `voice_partial {text}` | 实时转写（大号、滚动、光标、波形），语音条/紧凑同步；首次事件可把 connecting 提升为 listening |
| `voice_final {text, executing?, queued?, position?, ignored?}` | 定格 final、清 partial、记录 `finals`（保留 8 条）；`queued` → 入队并标“已排队”；`executing` → “执行中”；`ignored` → “未执行”；最近一句成为“上一句” |
| `voice_queued {text, position}` | 入队（按 position 排序去重，最多 5 条）；紧凑待执行行 / 状态“排队 N” |
| `voice_task_start {task}` | 移出队列、创建/置运行中语音卡、状态 executing；同步 final 标记 |
| `voice_step {task?, turn?, tool, summary, ok, verified, elapsed_s…}` | 归到当前 running 语音卡（**真实 payload 没有 `task`，按 running 卡归属**）；紧凑执行中卡显示最新 step + 步数；用于“可选步骤显示” |
| `voice_answer {task, success, answer, steps, elapsed_s, error?, need_user?, model?}` | 完成/失败/需补充语音卡；`steps/elapsed` 生成元信息；`error` 显示红框；`need_user` 显示补充提示；记录 `lastAnswer`；若仍有排队保持“正在执行 · 排队 N”，否则回到“正在听” |
| `voice_exit {code?, running:false}` | 运行结束：停波形/清 partial/清队列/清当前任务；转“语音已停止”；保留 final/答案；Toast“语音前厅已停止” |
| 事件回放 / 清空历史 | `voice_*` 不参与“清空历史”（`isClearedEvent` 只过滤普通任务事件），刷新后从事件回放重建语音显示；`clear_history` 只清普通任务历史 |
| 桥接时机（lead 真机问题修复） | `bridgeReady()` = `window.pywebview && api && typeof api.bootstrap === 'function'`；`api` 存在但方法尚未注入时继续等桥接（不误判 ready）；real boot 遇 `NO_API` 继续 `waitForBridge` + 重试至约 9s，仍失败才错误页并提示“接口尚未就绪…请点击「重试连接」”；其他 bootstrap 失败仍最多自动重试 1 次 |

### 5) Mock 语音流程（点击语音即可演示；无麦克风/无网络）

- 第一次 `voice_start()`：返回 `{ok, already_running:false, running:true, language:'中文（自动识别）', message}`，并开始脚本（约 8.5s @speed=1，`?speed=2` 加速）：
  `voice_state connecting` → `listening` →（第一句）`voice_speech_started` → `voice_partial ×5` → `voice_final(executing)` → `voice_task_start` → `voice_state executing` → `voice_step ×4` →（第二句在任务执行中到达）`voice_speech_started` → `partial ×5` → `voice_final(queued, position:1)` + `voice_queued` → 第一条 `voice_answer` → `voice_task_start`（第二句）→ `voice_step ×3` → 第二条 `voice_answer` → `voice_state listening`；之后保持“正在听”，再次点击返回 `already_running:true`（不重放）。
- 调试钩子（`window.__luozi.mock.debug`，仅自检/演示）：`voiceFailNext()`（下一次 voice_start 失败）、`voiceLongNext()`（第二条答案为长文，用于折叠/滚动）、`voiceFailAnswerNext()`（第一句失败，仅一句）、`voiceAskNext()`（第一句 `need_user`，仅一句）、`voiceExit()`（发 `voice_exit`，运行态 → 已停止）、`voiceError(msg)`（发 `voice_state error` 并冻结后续流程，直到 `voiceExit()`）。
- 自动演示冲突处理：紧凑模式启动/运行时不触发普通 auto demo；点击语音/缩小/展开都会置 `S.userTouched`；`startAutoDemo` 的两次定时都会跳过 compact/voice running/executing 状态；语音流程使用独立 `voice_*` 事件与独立的语音任务卡，不写入普通任务队列/历史。
- `?mock=1&auto=0` 手动最稳；`?mock=1&compact=1` 可直接预览紧凑布局；`?mock=1` 默认 auto demo 仍可用。

### 6) 交互/可访问性补充

- 紧凑面包屑按钮均有 `title`/`aria-label`；`#cBtnVoice` 运行中 `aria-label` 更新；`#cBtnExpand`/`#btnExpand` 同义；语音状态胶囊 `role=status aria-live=polite`；错误条 `role=alert`；紧凑滚动区 `tabindex=-1`；`aria-hidden`/`inert` 在紧凑↔全尺寸切换时同步；新动效均在 `prefers-reduced-motion` 下关闭。
- 键盘：标题栏按钮 Tab 可达；`Esc` 仍只用于关闭设置（紧凑无设置）；`Ctrl+Enter`/普通输入逻辑不变（紧凑隐藏输入，展开后恢复）。

## v2.1 截图（`preview/20`–`37`，详细见 `preview/`）

| 文件 | 内容 |
| --- | --- |
| `20-compact-empty.png` | 440×360 紧凑空态：语言徽标「语音输入 · 中文（自动识别）」+ 状态「语音待命」+ 大 orb 引导「点击语音，说话即可」+ 启动语音/展开 |
| `21-compact-listening.png` | 实时 partial（“打开计算器，”+ 光标/波形）+ 状态「正在听…」+「语音运行中」+ 语言徽标 |
| `22-compact-executing-queued.png` | 第一句执行中（扫光 + 执行中 + 语音任务 + 4 步 + 最新 step）+ 第二句「已排队」+ 待执行 1 行 + 状态「正在执行 · 排队 1」 |
| `23-compact-answer.png` | 第二句答案卡（已完成 · 语音任务 · 3 步 · 2.7s · 复制）+ final「已识别」+ 正在听 |
| `24-compact-via-shrink-440x700.png` | Mock 预览里点「缩小」后、视口尚未被后端 resize 的过渡态（440×700 高、空态）；仅自检留档（已移至 `_work/ui_dev/`） |
| `25-compact-425x340-initial-size.png` | 初始外窗约 425×340 的紧凑空态（视口自适应、无溢出） |
| `26-compact-long-answer.png` | 长答案折叠（“展开全文 · N 字” + 渐隐） |
| `27-compact-long-answer-expanded.png` | 展开全文（紧凑滚动区内完整显示，“收起”） |
| `28-compact-stopped.png` | `voice_exit` 后：「语音已停止」、保留最后转写与答案卡、按钮回「启动语音」 |
| `29-compact-failure.png` | 失败答案卡：未能完成 + error 行 + 说明 |
| `30-compact-need-user.png` | 需要补充（琥珀）+ 追问 + “补充信息后，重新提交任务即可继续” |
| `31-compact-error.png` | 语音出错：状态「语音出错」+ 错误提示条（“麦克风连接中断（演示）…”）；进程仍运行中直到 voice_exit |
| `32-full-voice-strip-listening.png` | 全尺寸 hero 下方语音条：语言徽标 +「正在听…」+ partial（波形/光标）+「语音小窗」按钮 |
| `33-full-voice-strip-answer.png` | 全尺寸语音条：最近 final +「最近答复」预览 + 正在听（完成 Toast 已消失） |
| `34-compact-after-strip-switch.png` | 从语音条点「语音小窗」进入紧凑，保留当前答案/记录 |
| `35-full-voice-strip-stopped.png` | 停止后全尺寸语音条仍在：已停止 + 最后 final/最近答复 |
| `36-realsize-425x663-full-idle.png` | 425×663 全尺寸（含标题栏「缩小」pill） |
| `37-realsize-425x663-full-voice-strip.png` | 425×663 全尺寸 + 语音条：不溢出、不破版 |

> 说明：`19-boot-error.png` 仍为启动失败页（由 `bridge_smoke.py` 生成）；`01`–`18` 已按 0.2.1 + 新标题栏（缩小 pill）重新生成。`24` 为过渡态，仅 `_work/ui_dev/` 留档。

## 已知限制 / 说明

- 后端没有“取消任务 / 删除单个排队项 / 暂停”API，UI 也未提供；清空历史只影响已完成记录，不中断运行中任务与队列。
- `test_api()` 按后端契约只使用**已保存**的模型/Key/Base URL；表单有未保存修改时结果下方会明确提示“本次测试使用的是已保存的配置”。
- 语音前厅仍以独立控制台窗口运行；v2.1 起后端通过 `voice_*` 事件回传状态/转写/答案，UI 只读展示。**没有停止按钮**：在语音窗口按 Ctrl+C 停止（`voice_exit` 后 UI 显示“语音已停止”并保留最后转写/答案）。
- 历史上限为 5 条（后端 `history()` 也是 5）；`trace` 路径保存在卡片状态中但未在界面展示（避免暴露本机路径细节；如需可在后续加“查看轨迹”）。
- 进度条为不确定扫光（后端不提供总步数/百分比）；计时基于收到 `start`/`step` 的本地时间，`answer.elapsed_s` 为后端权威耗时。
- 真实模式只做了 fake bridge 契约自检；真实 WebView2 的 `window.pywebview.api` 注入时延、`pywebview-drag-region` 拖拽行为与托盘显隐需真机验证（启动等待已放宽到 9s + 自动重试 1 次 + 手动重试 + 演示回退）。
- 若用 PyInstaller `--add-data luozi_v2/ui;luozi_v2/ui` 打包整个目录：`preview/`（约 19MB 截图）会一并带入；建议构建时排除 `preview/`（`_work/ui_dev/` 本就不在 `ui/` 内），不影响运行。
- Mock 脚本仅用于演示状态；切换后端后真实任务结果以 `poll_events` 为准。

## 最终冻结版本（运行文件 · v2.1 / 0.2.1）

| 文件 | 大小 | mtime | sha256 |
| --- | --- | --- | --- |
| `index.html` | 37,378 B | 2026-12-19 12:19:24 | `ed2357f75896b7578ea0526af946e4823070e20a83c898188f398eeedee969c8` |
| `app.css` | 118,947 B | 2026-12-19 12:08:06 | `be1447bef96d7410a5dba890426c5374c6c392238a55c21369ea73abf1559f27` |
| `app.js` | 171,156 B | 2026-12-19 12:19:24 | `c73266ba30c4801ef964cabe015290558d0aab6f56fb2c06a3a73e524791fee5` |
| `favicon.svg` | 1,445 B | 2026-12-19 02:08:13 | `5f73adcf80b4c4033ca023a2654f553c0c844cbc7b44eaa207f39475980810a4` |

冻结后不再修改这 4 个运行文件；`preview/` 截图、`_work/ui_dev/` 脚本/日志与本文档可在冻结后补充。
