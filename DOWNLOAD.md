# 下载与安装 · 落子 Luozi v2 v0.2.1

- **版本**：0.2.1 ｜ **发布日期**：2026-12-19 ｜ **平台**：Windows 10 / 11 x64
- **发行页**：<https://github.com/Zmmion/luozi-v2/releases/tag/v0.2.1>
- **仓库**：<https://github.com/Zmmion/luozi-v2>
- **升级**：v0.2.0 可直接安装 v0.2.1 覆盖升级，用户数据保留；旧 v0.2.0 Release 保留可回退。
- **v0.2.1 新增**：标题栏「缩小」→ 约 440×360 语音小窗，显示「语音输入 · 中文（自动识别）」与实时/最终转写、答案；详见 [RELEASE_NOTES.md](RELEASE_NOTES.md)。
- **发行说明**：[RELEASE_NOTES.md](RELEASE_NOTES.md) ｜ **安装/使用/卸载/数据说明**：[README.txt](README.txt)（= `assets/v2/APP-README.txt`）

## 一、下载哪些文件

| 文件 | 大小（约） | 用途 |
|---|---|---|
| `LuoziV2-Setup-0.2.1.exe` | 以发行页为准 | **安装版**（推荐）：当前用户安装，无需管理员；带开始菜单/可选桌面快捷方式与卸载器 |
| `LuoziV2-0.2.1-win64-portable.zip` | 以发行页为准 | **便携版**：解压到任意目录即可运行，不写安装记录/开始菜单 |
| `SHA256SUMS.txt` | < 1 KB | 安装器、便携 zip 与文档的 SHA-256 校验值 |
| `RELEASE_NOTES.md` | — | 本版本更新内容、验证记录与已知限制 |
| `DOWNLOAD.md` | — | 本文件：下载、安装、数据路径、校验、卸载 |
| `README.txt` | — | 安装/使用/设置/排障/数据保留/已知限制 |
| `LICENSE` | — | MIT License |

> 只需要一个文件即可开始：普通用户下载 **`LuoziV2-Setup-0.2.1.exe`**；不想安装就下载
> **`LuoziV2-0.2.1-win64-portable.zip`**。建议同时下载 `SHA256SUMS.txt` 做校验。
>
> 发行包**未做代码签名**，Windows SmartScreen 可能提示「Windows 已保护你的电脑」。请先按下面
> 第五节核对 SHA-256，确认一致后选择「更多信息 → 仍要运行」。不要从未知来源/网盘转载下载。

## 二、系统要求

- **系统**：Windows 10 / 11 x64（安装器要求 `x64compatible`，最低 Windows 10）。
- **WebView2 Runtime**：Windows 11 自带；Windows 10 若缺失请安装 Microsoft Edge WebView2
  Evergreen Runtime（否则小窗无法显示）。
- **浏览器任务**：需要系统 Microsoft Edge（不需要另外下载浏览器内核；Playwright 驱动已随应用打包）。
- **语音前厅**：需要麦克风与可访问 Qwen API 的网络；无 TTS/语音播报。
- **模型服务**：需要自备可用的 Qwen（DashScope）API Key，并具备访问默认接口
  `https://maas.qianwenaiapi.com/compatible-mode/v1` 的网络；调用费用由使用者承担。
  Key 可在应用设置里配置，或使用环境变量 `DASHSCOPE_API_KEY`。
- **权限**：普通用户即可安装/运行；不需要管理员权限；不安装 Windows 服务。
- **运行时**：安装版/便携版已自带 Python 运行时与依赖，**无需**安装 Python/pip。

## 三、安装版（LuoziV2-Setup-0.2.1.exe）

1. 下载 `LuoziV2-Setup-0.2.1.exe`（及可选的 `SHA256SUMS.txt`），先按第五节校验。
2. 双击安装程序。向导为中文应用名 + 英文向导界面（Inno Setup 默认语言）。会先显示 MIT 许可，
   同意后继续。
3. 选择安装目录：默认 `%LOCALAPPDATA%\Programs\LuoziV2`（可为当前用户免管理员写入；建议纯英文路径）。
4. 选择是否创建桌面快捷方式（默认**不勾选**）；开始菜单组「落子 Luozi v2」会自动创建
   （含启动与卸载快捷方式）。
5. 安装完成后可勾选「启动 落子 Luozi v2」；也可稍后从开始菜单/桌面启动。
6. 首次启动 → 点右上角齿轮 → 填入 API Key → 保存 → 点「测试连接」确认可用（详见第六节）。

静默安装（脚本/批量部署）：

```powershell
LuoziV2-Setup-0.2.1.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR="D:\Apps\LuoziV2"
```

静默安装不会自动启动应用。覆盖安装前请先从托盘菜单「退出」v2。

> **与旧版并存**：v2 使用新的 AppId、安装目录、开始菜单组与数据目录；不会覆盖/升级/卸载旧的
> 「落子 Luozi 0.6.x」，也不会修改旧版数据。旧版保持原样，可继续使用。

## 四、便携版（LuoziV2-0.2.1-win64-portable.zip）

1. 下载 zip 并校验（第五节）。
2. 解压到任意可写目录（例如 `D:\Apps\LuoziV2`）；zip 根目录为 `LuoziV2\`，其中是
   `LuoziV2.exe` 与 `_internal\` 依赖目录，请保持它们在一起，不要只拷 exe。
3. 双击 `LuoziV2\LuoziV2.exe` 运行。
4. 便携版不写安装记录、不加开始菜单/桌面快捷方式、不注册卸载器；**用户数据与日志仍写到**
   `%APPDATA%\LuoziV2` 与 `%LOCALAPPDATA%\LuoziV2`（与安装版共用，切换安装版/便携版可保留设置）。
5. 升级：退出 v2 后，用新 zip 解压出的 `LuoziV2\` 替换旧文件夹（保留上面两个数据目录即可）。
6. 卸载：直接删除解压出的 `LuoziV2\` 文件夹；如需彻底清除，再手动删除两个数据目录（第七节）。

## 五、校验 SHA-256

`SHA256SUMS.txt` 每行格式为 `<64 位小写 hex>  <文件名>`（两个空格），覆盖安装器、便携 zip、
`RELEASE_NOTES.md`、`DOWNLOAD.md`、`README.txt`、`LICENSE`。在下载目录（含这些文件的文件夹）打开
PowerShell：

```powershell
# 1) 计算某个文件的 SHA-256（小写）
(Get-FileHash -Algorithm SHA256 -LiteralPath .\LuoziV2-Setup-0.2.1.exe).Hash.ToLower()

# 2) 与 SHA256SUMS.txt 中对应行比对
Select-String -LiteralPath .\SHA256SUMS.txt -Pattern 'LuoziV2-Setup-0\.2\.0\.exe'

# 3) 一次性校验清单中的所有文件
Get-Content -LiteralPath .\SHA256SUMS.txt -Encoding UTF8 | Where-Object { $_.Trim() } | ForEach-Object {
    $hash, $name = $_ -split '  ', 2
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $PWD $name)).Hash.ToLower()
    if ($actual -eq $hash) { "OK   $name" } else { "FAIL $name  (expected $hash, got $actual)" }
}
```

其他方式：

```bat
certutil -hashfile LuoziV2-Setup-0.2.1.exe SHA256
```

```bash
# Git Bash / WSL，在含 SHA256SUMS.txt 的目录
sha256sum -c SHA256SUMS.txt
```

只有哈希与 `SHA256SUMS.txt` 一致时再运行。若不一致，请重新下载；不要继续安装。

## 六、首次使用与 API Key

1. 启动后是小窗（默认 440×700，置顶、无边框）。按住顶栏空白处可拖动；`×` 关闭到托盘（不是退出），
   托盘菜单「退出」才真正结束。
2. 点右上角 **齿轮 → 设置**：
   - 选择 Planner 模型：`qwen3.8-flash`（推荐，更快）、`qwen3.8-max`、`qwen4-max`；
   - 在 **API Key** 输入框填入你的 Qwen/DashScope Key → 点 **保存**；
   - 点 **测试连接**：成功会显示延迟（请求 `{base}/models`）；失败会显示 HTTP 状态/原因。
   - 可选：Base URL（高级；留空用默认 `https://maas.qianwenaiapi.com/compatible-mode/v1`）。
3. API Key 保存在 **Windows 凭据管理器**（keyring 服务名 `Luozi`、账号 `DASHSCOPE_API_KEY`），
   **不会**写入 `settings.json` 或日志；也可改用环境变量 `DASHSCOPE_API_KEY`（优先于凭据管理器）。
   「清除 Key」会清除当前进程的环境变量与凭据管理器中的条目；若 Key 来自系统/用户级环境变量，
   还需自行在「系统属性 → 环境变量」或 `setx` 中删除。保存新 Key 后建议点「测试连接」确认。
4. 回到主界面，在输入框输入任务（示例：「打开计算器，计算 12 + 34」「打开电赛小组的聊天框」
   「打开夸克」），按 `Ctrl+Enter` 或点「交给落子」。执行中的步骤与最终答案显示在下方；
   执行中可继续提交，任务会排队（FIFO），当前任务完成后自动执行。
5. 「语音」按钮会启动独立的语音前厅控制台窗口（`LuoziV2.exe --voice ...`）：对麦克风说一句完整任务，
   执行期间可继续说下一句（排队）；按 `Ctrl+C` 停止语音前厅。**没有语音播报/TTS**。
6. 任务结束默认**保留**由任务打开的应用；可在设置里关闭「任务结束保留应用」让每个任务完成后清理
   本任务打开的应用。

> 首次使用若提示未配置 API Key/任务直接报错，先到设置里保存 Key 并「测试连接」。

## 七、数据、日志与卸载

| 位置 | 内容 | 卸载时 |
|---|---|---|
| `%LOCALAPPDATA%\Programs\LuoziV2` | 程序、`_internal\` 依赖、卸载器（安装版；可在安装时改目录） | **删除**（仅安装版） |
| `%APPDATA%\LuoziV2` | 用户数据：`settings.json`（模型/开关/步数/base_url，不含 Key）、`sandbox\`（文件任务沙盒）等 | **保留** |
| `%LOCALAPPDATA%\LuoziV2` | 缓存/日志：`logs\app.log`、`traces\`、`browser_profile\`（Edge 持久化用户数据） | **保留** |
| Windows 凭据管理器 | API Key（服务 `Luozi` / 账号 `DASHSCOPE_API_KEY`） | **保留**（卸载器不删除凭据；可先点「清除 Key」或到凭据管理器删除） |

- 安装器不会执行任何针对上述用户数据目录的删除；`[UninstallDelete]` 为空。便携版删除文件夹后数据目录同样保留。
- 卸载方式：
  - 设置 → 应用 → 已安装的应用 → **落子 Luozi v2** → 卸载；或
  - 开始菜单「卸载 落子 Luozi v2」；或运行 `%LOCALAPPDATA%\Programs\LuoziV2\unins000.exe`；或
  - 静默卸载：`"%LOCALAPPDATA%\Programs\LuoziV2\unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART`。
- 卸载前请先从托盘菜单「退出」v2（`×` 只是隐藏到托盘；安装器可能提示程序占用）。
- **彻底清除**：卸载后手动删除 `%APPDATA%\LuoziV2` 与 `%LOCALAPPDATA%\LuoziV2`；再到
  「控制面板 → 凭据管理器 → Windows 凭据」删除 `Luozi` 相关条目（或卸载前先点设置里「清除 Key」）。
- 路径可用环境变量覆盖（测试/高级）：`LUOZI_V2_DATA_DIR`、`LUOZI_V2_LOCAL_DIR`。
- 运行日志：`%LOCALAPPDATA%\LuoziV2\logs\app.log`；任务轨迹：`%LOCALAPPDATA%\LuoziV2\traces\`。
  排障时优先查看这两处与界面上的失败提示。

## 八、常见问题

- **SmartScreen / 杀毒提示**：安装包未签名，可能出现未知发布者提示。核对 SHA-256 后选择「更多信息 → 仍要运行」；
  如企业环境禁止未签名程序，请勿绕过策略。
- **小窗空白或打不开**：确认 WebView2 Runtime 已安装（Win10 可装 Evergreen Runtime），查看
  `%LOCALAPPDATA%\LuoziV2\logs\app.log`；便携版确认 `_internal\` 与 exe 在一起。
- **测试连接失败**：检查网络/Key/Base URL；401/403 多为 Key 无效或无权限；超时看代理/网络。
- **安装或卸载时提示文件被占用**：从托盘菜单「退出」v2 后重试（或关闭语音前厅控制台）。
- **语音没有输出**：看独立的语音控制台窗口；检查麦克风权限/设备占用；按 Ctrl+C 停止后重开。
- **浏览器任务失败/结果不对**：确认系统 Edge 可用；做 Edge 链前先关闭夸克等其它浏览器；本版本没有额外
  结果验证层，通用点击可能假成功，请以 `browser_read`/页面实际状态为准。
- **托盘图标不见了**：可能折叠在任务栏右下角 `^` 中；重新运行 `LuoziV2.exe` 会提示已在运行并尝试聚焦已有窗口。
- **与旧版关系 / 想回退**：v2 独立安装，不影响旧版 0.6.x；不想要 v2 直接卸载即可（默认保留数据）。

## 九、已知限制（摘要）

完整列表见 [RELEASE_NOTES.md](RELEASE_NOTES.md) 第四节与 `README.txt` 第八节。重点：

- **未加额外结果验证层**：`browser_click` / `desktop_click` / `press_keys` 为「派发即 verified」，存在假成功风险。
- **语音**：真人麦克风未实测；无 TTS/语音播报、无唤醒词、不可打断执行中任务；语音队列 FIFO；语音前厅是独立
  控制台进程，关闭小窗不会结束它。
- **微信消息发送未系统测试**；微信内复杂操作/非标准聊天名未系统测试。
- **32 任务全量评测未在本次发行前重跑**（最后全量 2026-12-18：flash 32/32、max 32/32；之后新增能力仅做针对性回归）。
- 仅 Windows 10/11 x64；需 WebView2 + 系统 Edge + 自备 Qwen API Key；高 DPI/多显示器/不同系统版本未系统测试；
  安装/卸载真机验证以发布记录为准；安装包未签名。
- 本项目代码为 MIT 许可；第三方组件遵循各自许可。

## 十、反馈与安全

- 问题反馈请附：版本（设置页/`VERSION`）、复现步骤、`%LOCALAPPDATA%\LuoziV2\logs\app.log` 相关片段、
  是否使用语音/浏览器/微信。**请勿附 API Key、凭据管理器内容或含隐私的截图/轨迹**。
- 发现安全问题请私下联系维护者；不要在公开 issue 中粘贴 Key 或用户数据。
