# Luozi v2 实时语音前厅（第一版）

> 原则：**语音只负责“听/转写/提交”，绝不直接控制鼠标/键盘/工具**。实时模型不再像旧版那样看截图点坐标；它只把用户说完整的一句话转成文本，交给现有 v2 `Orchestrator`（Planner + 确定性工具 + 状态断言）执行。
> 代码：`luozi_v2/voice.py`、`luozi_v2/voice_realtime.py`、`tests/test_voice.py`（55 个离线测试）。
> 未改旧 `luozi/`、旧安装/保留包；未做 TTS 语音播报（第一版文本输出）。
> **2026-12-18 晚更新**：默认**不自动关闭应用**（`--cleanup` 才关）；执行中继续监听，用户说的话会**排队**，当前任务完成后自动按 FIFO 执行（`--no-queue` 恢复旧忽略）。见下方“排队”和“真实队列证据”。

## 启动

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2
$py = 'D:\APP\deepseek\许愿池\luozi\.venv\Scripts\python.exe'

# 麦克风实时语音：说一句完整任务 → 执行 → 打印答案 → 恢复监听
& $py -m luozi_v2.voice --model qwen3.8-flash

# 用 16k 单声道 WAV 回放验证（无麦克风；转写→任务→答案后退出）
& $py -m luozi_v2.voice --model qwen3.8-flash --audio-file command.wav --json

# 只验证实时转写（不建 Orchestrator、不操作桌面）
& $py -m luozi_v2.voice --audio-file command.wav --transcribe-only --json

# 调试：文本注入（输出明确标注“不经过语音”）
& $py -m luozi_v2.voice --text "告诉我当前前台是什么窗口" --json

# 可选：做完任务/退出时关闭本任务打开的应用（默认保留，不关）
& $py -m luozi_v2.voice --model qwen3.8-flash --cleanup

# 可选：恢复旧行为——执行中不排队、忽略新语音
& $py -m luozi_v2.voice --model qwen3.8-flash --no-queue
```

常用参数：`--max-turns N`、`--max-steps N`、`--trace-dir DIR`、`--input-device`、`--vad-type server_vad --vad-silence-ms 800`、`--cleanup`（opt-in 关闭本任务应用）、`--no-queue`（旧忽略行为）、`--keep-open`（兼容 no-op；默认已保留应用）。
退出码：0 流程完成（看 `success`/turns）；1 连接/配置/无效 WAV；2 未识别到语音；130 Ctrl+C。

## 工作方式

```text
麦克风/--audio-file (16k PCM)
  → Qwen Realtime 前厅（tools=[] / tool_choice=none；只做听写与“好的，我来处理”确认）
  → 转写 final 文本
  → 单任务状态机：executing=True；**继续采集/发送音频**；执行期间到达的 final 进入 FIFO 队列
  → Orchestrator（qwen3.8-flash/max + ToolBox 确定性工具）运行在守护线程
  → 打印结果；不自动关应用（默认）；队列非空则自动执行下一条（带 prior_turns）→ 都完成后恢复纯监听
```

- **实时模型没有工具、不能执行任何函数**：会话 `tools=[]`、`tool_choice="none"`、`modalities=["text"]`；只解析 `input_audio_transcription.completed` 作为用户指令；assistant 文本只作确认，function_call 事件只记录不执行（`tool_call_attempts=0`）。
- **单控制器 + 排队、不双工位**：同一时刻只执行一个任务；执行中用户说话不会被丢弃，而是 `[排队] 已记住下一个任务…` 入 FIFO；当前任务完成（成功或异常）后自动按顺序执行下一条，并把前面轮次作为 prior_turns 带下去；**不会**并发执行第二个任务，也没有旧版 A/B 自动抢麦/自动把后续语音派给另一个模型。`--max-turns N` 限制总任务数（排不进的 `queue_dropped`）；`stop()`/Ctrl+C 放弃未执行队列（`queue_dropped`）。
- **不阻塞事件循环**：Orchestrator 在 daemon 线程跑；执行中接收器/音频泵继续工作（无 TTS，故无自身回声）；Ctrl+C/stop 时停止采集/关闭 WS，不等待阻塞中的 planner/tool。
- **默认不自动关应用**：`cleanup_each_turn=False`，退出 finally 不 cleanup，`ToolBox(auto_cleanup=False)`；微信/计算器/资源管理器/浏览器任务完成后保持打开，直到你手动关闭或下一次任务明确要求关闭/显式 `--cleanup`。`--cleanup` 时每任务+退出清理 owned 窗口，不碰预先存在的用户窗口。
- **VAD**：默认 `server_vad` + `silence_duration_ms=800`（实测 `semantic_vad/300` 会把 SAPI 一句按逗号切成 3 条 final；800ms 后整句 1 条 final）。可用环境变量 `LUOZI_VOICE_VAD_TYPE` / `LUOZI_VOICE_VAD_SILENCE_MS` 覆盖。
- **不保存语音音频**：麦克风回调只保留 PCM 块队列；不写音频文件；只保留转写文本/trace（不含 key）。
- **文本输出，无 TTS**：第一版不播报答案；需要语音输出/打断/回声处理留待下一版。

## 真实证据（2026-12-18）

用 Windows SAPI 中文语音（Microsoft Huihui Desktop）合成 22.05k→16k WAV，经真实 Qwen Realtime 转写、真实 `qwen3.8-flash` Orchestrator、真实计算器：

1. **只验证转写**（`--transcribe-only`）：转写 `打开计算器，计算十二加三十四，告诉我结果。`；`first_final_s=6.22s`（WAV 语音 5.82s）；前厅确认 `好的，我来处理。`；`tool_call_attempts=0`；exit 0。
2. **完整语音链路**（`--audio-file --model qwen3.8-flash`）：
   - 转写同上 → `open_app(计算器)` ok/verified（6.36s）→ `calculator_compute("12+34")` 显示 46、与期望一致（2.24s）→ finish；
   - 答案：`已打开计算器并计算：十二加三十四 = 46。`；`success=true, steps=2`；Orchestrator 10.38s；总 19.97s；`first_final_s=6.36`；
   - 自动清理本实例拥有的计算器窗口（hwnd=3540104），无残留；trace 在 `%TEMP%\luozi-voice-test\traces\`。
3. **真实 Ctrl+C**：连上麦克风会话后发 CTRL_C_EVENT → `[停止] 收到 Ctrl+C：已停止采集/关闭实时连接，语音前厅退出。`，exit 130，1.17s 内退出；ToolBox cleanup 落盘。
4. **真实麦克风采集 smoke**：默认设备 `Mic (MCHOSE V9 PRO)` 打开；1.5s 收到 15×100ms 块，峰值 abs=1（环境无声，未真人说话）；pause 丢弃块/queue=0；resume/stop 正常。
5. **离线单测**：`python -m unittest tests.test_voice` → 44 tests OK（2.75s）；覆盖安全不变量、事件→partial/final/ack/function_call/error、单任务+暂停+忽略第二句、阻塞任务时接收器仍工作、异常恢复、`--max-turns`、阻塞任务中 stop()、断线清理、`--transcribe-only`、tool_call 不执行、WAV 加载/重采样/暂停、CLI/JSON/退出码。
6. **真实排队 + 保留应用（21:13，`queue_two_calc.wav`，SAPI 中文两句）**：第1句“打开计算器，计算十二加三十四，告诉我结果。”执行中，第2句“再计算七乘八，告诉我结果。”被转写 → `[排队] 已记住下一个任务（当前完成后自动执行）…（待执行 1 条）` → 第1任务 46 完成 → `[排队执行] 执行下一个任务（第 1 条排队）` → 7×8=56；`turns=2`，`queued_tasks=1 executed=true`，`tool_call_attempts=0`，总 18.03s；退出后**计算器仍保持打开**（默认不清理）。日志：`luozi-v2/_work/voice_queue_test.out.txt`。
7. **离线队列/清理单测**：`python -m unittest tests.test_voice` → **55 tests OK（5.82s）**；新增执行中入队→FIFO 自动执行、prior_turns、失败后继续队列、max_turns 截断、stop 放弃队列、`--no-queue` 旧行为、WAV 继续回放、`--cleanup`/`--keep-open`/默认不清理。真实工具侧回归：`--cleanup` 时计算器关闭、预先存在的微信不被关闭；默认时计算器/微信保留。

## 诚实边界

- **真人麦克风未测试**：只验证了设备打开、PCM 块流动、暂停/恢复/停止；环境里没有真人说话，真实说话/噪声/远场/回声（外放 TTS 回灌麦克风）未验证；需系统麦克风权限。默认输入设备可用 MME，可 `--input-device` 指定。
- **TTS/语音播报未做**：只文本输出；前厅的“好的，我来处理。”只是确认，不作为答案、不参与执行。
- **延迟**：收句默认 0.8s hangover + ASR final ≈ 语音结束后约 1.0–1.2s（`first_final_s` 含连接/起播）；`--audio-file` 全链路 19.97s（转写 6.36s + 执行 10.38s + 清理/收尾）。
- **多句 WAV/真实麦克风**：一句停顿 >800ms 会被切成多条 final；执行期间回放/采集不暂停，后续 final 入队，完成后再执行（真实两句 WAV 已验证；真人麦克风执行中说话未测，只测了设备/采集/暂停恢复）。真实“任务执行中按 Ctrl+C”仅由离线 `stop()` 单测覆盖。
- **队列细节**：不去重相同文本（重复指令会执行两次）；无独立队列上限（只受 `--max-turns`）；外放 TTS/人声回灌麦克风会被当作新指令排队（无 TTS、无回声消除，未测真人回声）；失败任务仍会继续执行队列，summary 整体 `success=false`。
- **只做了语音前厅**：不包含唤醒词、声纹、语音打断执行中任务、TTS 播报、回声消除；这些是下一阶段。实时模型只做转写，不参与规划/操作，所以语音不会绕过 v2 的证据门控/工具边界。
