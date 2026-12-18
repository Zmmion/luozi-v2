# Luozi v2 实时语音前厅（第一版）

> 原则：**语音只负责“听/转写/提交”，绝不直接控制鼠标/键盘/工具**。实时模型不再像旧版那样看截图点坐标；它只把用户说完整的一句话转成文本，交给现有 v2 `Orchestrator`（Planner + 确定性工具 + 状态断言）执行。
> 代码：`luozi_v2/voice.py`、`luozi_v2/voice_realtime.py`、`tests/test_voice.py`（44 个离线测试）。
> 未改旧 `luozi/`、旧安装/保留包；未做 TTS 语音播报（第一版文本输出）。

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
```

常用参数：`--max-turns N`、`--max-steps N`、`--trace-dir DIR`、`--input-device`、`--vad-type server_vad --vad-silence-ms 800`、`--keep-open`（默认每任务结束自动清理 owned 窗口；退出仍清理）。
退出码：0 流程完成（看 `success`/turns）；1 连接/配置/无效 WAV；2 未识别到语音；130 Ctrl+C。

## 工作方式

```text
麦克风/--audio-file (16k PCM)
  → Qwen Realtime 前厅（tools=[] / tool_choice=none；只做听写与“好的，我来处理”确认）
  → 转写 final 文本
  → 单任务状态机：executing=True；source.pause()（执行期间到达的后续 final 只记录、不排队、不执行）
  → Orchestrator（qwen3.8-flash/max + ToolBox 确定性工具）运行在守护线程
  → 打印结果；cleanup 本任务窗口；source.resume() 恢复监听
```

- **实时模型没有工具、不能执行任何函数**：会话 `tools=[]`、`tool_choice="none"`、`modalities=["text"]`；只解析 `input_audio_transcription.completed` 作为用户指令；assistant 文本只作确认，function_call 事件只记录不执行（`tool_call_attempts=0`）。
- **单任务、不抢话、不双工位**：一个任务执行中不接第二个 final；没有旧版 A/B 自动抢麦/自动把后续语音派给另一个模型。
- **不阻塞事件循环**：Orchestrator 在 daemon 线程跑；执行中接收器仍处理 WS 事件；Ctrl+C/stop 时停止采集/关闭 WS，不等待阻塞中的 planner/tool；每任务 `ToolBox.cleanup()` + 退出 finally/atexit 兜底。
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

## 诚实边界

- **真人麦克风未测试**：只验证了设备打开、PCM 块流动、暂停/恢复/停止；环境里没有真人说话，真实说话/噪声/远场/回声（外放 TTS 回灌麦克风）未验证；需系统麦克风权限。默认输入设备可用 MME，可 `--input-device` 指定。
- **TTS/语音播报未做**：只文本输出；前厅的“好的，我来处理。”只是确认，不作为答案、不参与执行。
- **延迟**：收句默认 0.8s hangover + ASR final ≈ 语音结束后约 1.0–1.2s（`first_final_s` 含连接/起播）；`--audio-file` 全链路 19.97s（转写 6.36s + 执行 10.38s + 清理/收尾）。
- **多句 WAV**：一句停顿 >800ms 会被切成多条 final；执行期间的回放会暂停，后续 final 在恢复后继续（多轮真实 `--max-turns 2` 未跑；fake 单测覆盖）。真实“任务执行中按 Ctrl+C”仅由离线 `stop()` 单测覆盖。
- **只做了语音前厅**：不包含唤醒词、声纹、语音打断执行中任务、TTS 播报、回声消除；这些是下一阶段。实时模型只做转写，不参与规划/操作，所以语音不会绕过 v2 的证据门控/工具边界。
