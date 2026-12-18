# GitHub 发布准备 · Luozi v2 v0.2.0

> 状态（2026-12-19）：**仅准备、未执行**。本仓库尚未 push、未创建 GitHub 仓库/Release、未上传任何资产。
> 本文与 `tools/publish_github.ps1` 供维护者在确认凭据后执行；不要把 token 写进仓库、文档、聊天或命令行历史。

## 一、当前事实（截至 2026-12-19）

- **v2 本地仓库**：`D:\APP\deepseek\许愿池\luozi-v2`，分支 `master`，`git remote -v` 为空（无 remote）。
  仓库配置中也没有 `user.name` / `user.email`（提交前请设置或使用 `git -c user.name=... -c user.email=...`）。
- **旧仓库**：`https://github.com/Zmmion/luozi.git` 仍指向旧版 0.6.x；本机现有凭据无效
  （`Invalid username or token`）。**不要尝试用旧凭据 push，也不要把旧仓库当作 v2 的发布目标**；旧仓库/旧版保持冻结、未改动。
- **本机 git**：`git` 不在 PATH；工作区有便携版 Git：
  `..\_work\portable-git-new\cmd\git.exe`（`git version 2.56.1.windows.2`）。
  `tools\publish_github.ps1` 会自动查找它，也可用 `-GitExe` 或 `$env:GIT_EXE` 指定。
- **本机未安装 `gh` CLI**；发布脚本使用 `git` + GitHub REST API（PowerShell `Invoke-RestMethod`），
  不需要 `gh`；如后续安装了 `gh`，也可用第五节的手动方案。
- **发布物料**：`tools\package_release.ps1` 生成 `dist_release\`：
  `LuoziV2-Setup-0.2.0.exe`、`LuoziV2-0.2.0-win64-portable.zip`、`SHA256SUMS.txt`、
  `RELEASE_NOTES.md`、`DOWNLOAD.md`、`README.txt`、`LICENSE`。
  `dist_app/`、`dist_installer/`、`dist_release/` 已加入 `.gitignore`，**不提交进仓库**（作为 Release 资产上传）。
- **新仓库坐标**：未定。脚本默认 `Zmmion/luozi-v2`，实际以 `-RepoUrl https://github.com/<owner>/<repo>` 为准。
  旧仓库 `Zmmion/luozi` 不建议复用（避免与旧 0.6.x 代码/历史混在一起，也避免旧凭据/旧 tag 干扰）。

## 二、发布前检查清单（维护者）

1. **代码与测试**：`git status` 检查；完成测试/自检；确认 `RELEASE_NOTES.md` 中的验证记录与实际一致。
2. **版本一致**：`VERSION` = `0.2.0`；`RELEASE_NOTES.md` / `DOWNLOAD.md` / `README.txt` 的版本、日期一致；
   检查 `tools\luozi_v2.iss` 的 AppId 是 v2 新 GUID（`{97E79310-74BE-400A-90BF-672747E269FA}`），未复用旧 AppId。
3. **构建产物**（由 lead 独占执行，避免与其它写操作并发）：
   ```powershell
   cd D:\APP\deepseek\许愿池\luozi-v2
   powershell -NoProfile -ExecutionPolicy Bypass -File tools\build_app.ps1
   powershell -NoProfile -ExecutionPolicy Bypass -File tools\package_release.ps1
   ```
   - `build_app.ps1` 要求打包自检 exit 0 + `report.ok=true` + `report.frozen=true`；失败会中止；
     结果与 SHA-256 在 `dist_app\BUILD-INFO.txt`。
   - 确认 `dist_release\` 内文件齐全，`SHA256SUMS.txt` 覆盖安装器/zip/文档。
   - 如需实机安装/卸载验证，在干净用户环境测试 `LuoziV2-Setup-0.2.0.exe` 后再发布（安装/卸载前先从托盘退出 v2）。
4. **提交所有发布相关源码/文档到 `master`**（`dist_*` 与 `_work` 不提交）：
   `VERSION`、`LICENSE`、`luozi_v2_app.py`、`luozi_v2/app.py`、`luozi_v2/ui/*`、`tools/*`、
   `assets/v2/*`、`RELEASE_NOTES.md`、`DOWNLOAD.md`、`PUBLISH_GITHUB.md`、测试与 README/文档更新。
   ```powershell
   $git = '..\_work\portable-git-new\cmd\git.exe'
   & $git status --short
   & $git -c user.name="Luozi Dev" -c user.email="luozi-dev@users.noreply.github.com" add -A
   & $git -c user.name="Luozi Dev" -c user.email="luozi-dev@users.noreply.github.com" commit -m "release(v2): desktop app 0.2.0 - mini window, settings, queue, voice, installer & release materials"
   & $git log --oneline -3
   ```
   确认 `HEAD:VERSION` 为 `0.2.0`，`git status --porcelain` 为空（`publish_github.ps1` 默认拒绝脏工作区）。
5. **凭据**：准备有效 GitHub token（见第三节），只放在当前进程环境变量 `GITHUB_TOKEN`，不要写入任何文件。
6. **DryRun**：先跑 `-DryRun`（无网络、无 git 改动、不需要 token）核对 repo/tag/HEAD/资产/哈希与 blockers。
7. **正式发布**：按第四节执行；脚本会打印 login / RepoSlug / HEAD / tag / 资产与 release URL，**不会打印 token**。
8. **发布后验证**：见第六节。

> 构建/打包/提交/发布之间请串行；`build_app.ps1` 会重写 `dist_app`、`dist_installer`，`package_release.ps1` 会重写 `dist_release`。

## 三、凭据（token）说明

- **提供方式**（二选一，推荐第一种）：
  - 环境变量：`$env:GITHUB_TOKEN = "<PAT>"`（仅当前 PowerShell 会话；关闭即消失）。
  - 参数 `-Token "<PAT>"`（会留在 shell 历史/进程列表，不推荐）。
- 脚本**不落盘、不打印 token**：不写入 git remote URL、不写入临时文件、不输出到控制台/日志；
  git HTTPS 认证使用一个临时 `GIT_ASKPASS` `.cmd`（只含 `%GITHUB_TOKEN%` 引用，不含明文），
  push 时以 `-c credential.helper=` 禁用系统凭据助手，避免误用旧仓库的失效凭据；
  临时文件在 `finally` 中删除。
- **不要**：把 token 写进 `PUBLISH_GITHUB.md`、脚本、`.env`/`.git/config`、issue、截图、聊天消息；
  不要复用旧仓库的失效凭据去反复尝试；不要在共享终端里回显 `$env:GITHUB_TOKEN`。
- **权限**（以 GitHub 当前页面为准，名称可能变化）：
  - **Classic PAT**：需要创建新仓库时勾 `repo`（`public_repo` 只够推已有公开仓库，不能新建仓库）；
    只推已有仓库时 `public_repo` + 对目标的写权限即可。`workflow` 不需要。
  - **Fine-grained PAT**：Repository access 选 `All repositories`（新建仓库前无法只选它）；
    Repository permissions 至少：`Contents: Read and write`（push/tag/release/assets 上传）与
    `Administration: Read and write`（创建仓库）。若先在 GitHub 网页手动建好仓库并传入 `-SkipRepoCreate`，
    一般只需 `Contents: Read and write` + 对该仓库的访问。
  - 若创建仓库返回 403/404（token 权限不足或属于组织且无建库权限）：先在网页手动创建目标仓库，再
    `-SkipRepoCreate`；若 `Owner` 与 token 登录用户不同，脚本会尝试 `POST /orgs/{owner}/repos`。
- **旧仓库凭据无效**：不要用 `git push https://github.com/Zmmion/luozi.git` 或修改旧 remote；
  新仓库用独立的 remote 名 `github`（不叫 `origin`，避免与旧习惯混淆）。
- 如公司/组织对 token 有额外策略（SSO、IP 限制、过期时间），按组织要求处理。

## 四、脚本用法（`tools\publish_github.ps1`）

```powershell
cd D:\APP\deepseek\许愿池\luozi-v2

# 0) 先看计划：无网络调用、无 git 修改、不需要 token
powershell -NoProfile -ExecutionPolicy Bypass -File tools\publish_github.ps1 `
    -RepoUrl https://github.com/<owner>/<repo> -DryRun

# 1) 真实发布：token 只在当前进程环境变量里
$env:GITHUB_TOKEN = "<fine-grained-or-classic-PAT>"
powershell -NoProfile -ExecutionPolicy Bypass -File tools\publish_github.ps1 `
    -RepoUrl https://github.com/<owner>/<repo>

# 可选：发布为 draft / prerelease；或私有仓库；或已手动建好仓库
powershell -NoProfile -ExecutionPolicy Bypass -File tools\publish_github.ps1 `
    -RepoUrl https://github.com/<owner>/<repo> -Draft -Prerelease
powershell -NoProfile -ExecutionPolicy Bypass -File tools\publish_github.ps1 `
    -RepoUrl https://github.com/<owner>/<repo> -Private -SkipRepoCreate

Remove-Item Env:\GITHUB_TOKEN   # 完成后清理当前会话环境变量
```

> 参数里带中文/特殊字符不要用；`-RepoUrl` 必须是干净的 `https://github.com/<owner>/<repo>`（可带 `.git`）。
> 仓库地址含 `user:token@` 会被拒绝。`RepoUrl` 省略时默认 `Zmmion/luozi-v2`，**请显式传你确认的仓库**。

### 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `-RepoUrl` | （由 Owner/Repo 构造） | 目标仓库，如 `https://github.com/<owner>/<repo>`；脚本从中解析 Owner/Repo 并生成干净的 `.git` remote |
| `-Owner` / `-Repo` | `Zmmion` / `luozi-v2` | 未传 `-RepoUrl` 时使用；一般直接传 `-RepoUrl` |
| `-Token` | 空 → `$env:GITHUB_TOKEN` | PAT；不落盘、不打印；推荐用环境变量 |
| `-Version` | `VERSION`（0.2.0） | 发布版本；也决定资产文件名 |
| `-Tag` | `v<version>`（`v0.2.0`） | git tag / Release tag |
| `-Branch` | `master` | 必须与当前分支一致才 push |
| `-ReleaseDir` | `dist_release` | 发布物料目录（安装器、zip、SHA256SUMS、RELEASE_NOTES） |
| `-GitExe` | 自动查找 | git.exe 路径（找不到 PATH 时用便携版） |
| `-Private` | 公开 | 新建仓库为私有 |
| `-SkipRepoCreate` | 关 | 不调用建库 API，直接使用已有仓库（需 `GET /repos/...` 可见） |
| `-SkipPush` | 关 | 不配置 remote/不建 tag/不 push（仅调试；通常不要与 Release 同用） |
| `-SkipRelease` | 关 | 只推 git，不创建 Release/不传资产 |
| `-AllowDirty` | 关 | 允许脏工作区 push（**不推荐**；正常发布要求工作区干净） |
| `-Draft` / `-Prerelease` | 关 | 新建 Release 时作为草稿/预发布 |
| `-ForceRemote` | 关 | 已有 `github` remote 指向别的 URL 时强制改为目标 URL |
| `-DryRun` | 关 | 只打印计划；无网络、无 git 变更、不需要 token |

### 脚本实际步骤

1. 校验 `dist_release` 的 7 个资产存在、`SHA256SUMS.txt` 中全部发布文件（安装器、zip、notes、DOWNLOAD.md、README.txt、LICENSE）
   的哈希与磁盘一致、`RELEASE_NOTES.md` 非空。
2. 读本地 git：当前分支必须 `master`；`HEAD:VERSION` 必须等于发布版本；工作区必须干净（或 `-AllowDirty`）；
   已存在的 tag 必须指向 HEAD；已有 `github` remote 必须与目标一致（或 `-ForceRemote`）。
3. `GET /user`：校验 token，只打印 `login`。
4. `GET /repos/{owner}/{repo}`：已存在则复用；否则 `POST /user/repos`（Owner 即登录用户）或
   `POST /orgs/{owner}/repos`（组织）；422 已存在时重新 GET 复核后继续。
5. `git remote add github https://github.com/<owner>/<repo>.git`（或 set-url）；如无 tag 则创建 annotated tag
   `v0.2.0`（缺 `user.name/email` 时用 `-c` 临时身份，不改全局配置）；push `master` 与 tag
   （临时 `GIT_ASKPASS`，无 token URL；非 force push）。
6. `GET /repos/{owner}/{repo}/releases/tags/{tag}`：已存在则 PATCH name/body（不改 draft 状态）；
   否则 `POST /repos/.../releases`（tag、目标 commit、标题 `Luozi v2 0.2.0`、body=RELEASE_NOTES.md、draft/prerelease）。
7. 上传 7 个资产到 `uploads.github.com`：`LuoziV2-Setup-0.2.0.exe`、`LuoziV2-0.2.0-win64-portable.zip`、
   `SHA256SUMS.txt`、`RELEASE_NOTES.md`、`DOWNLOAD.md`、`README.txt`、`LICENSE`。同名旧资产先 DELETE 再上传
   （可安全重跑）；上传后校验远端 size 与本地一致。
8. 打印 release URL 与摘要。

### 失败恢复

- **脚本可重跑**：repo 已存在→复用；tag 已存在→要求指向 HEAD；release 已存在→更新 name/body 并替换同名资产；
  已上传成功的资产在重跑时会被同名替换。
- **tag 已存在但不在 HEAD**：`git tag -d v0.2.0` 后重打（若尚未 push）；已 push 的 tag 不要随意移动，改版本号重新发布更安全。
- **push 被拒（non-fast-forward）**：脚本不 force push；先 `git fetch github` / 合并或 rebase，或改新 tag/版本后再发。
- **上传中断**：重跑同一命令即可（同名替换）。
- **仓库刚创建但 push 失败**：修正后重跑；`github` remote 已存在且一致时会复用。
- **token 失效/权限不足（401/403）**：更新 token；不要反复重试导致账号限流。创建仓库 404/403 时用
  `-SkipRepoCreate`（先网页建库）。

## 五、手动发布（不用脚本的等价流程）

适合不想把 token 交给脚本、或已安装 `gh` 的情况：

```powershell
$git = '..\_work\portable-git-new\cmd\git.exe'
# 1) 在 GitHub 网页手动创建仓库（例如 <owner>/luozi-v2），不要初始化 README（避免非空远端）
# 2) 添加 remote（干净 URL；凭据由 Git Credential Manager/浏览器登录处理，不要写进 URL）
& $git remote add github https://github.com/<owner>/luozi-v2.git
& $git push github master
& $git tag -a v0.2.0 -m "Luozi v2 0.2.0"
& $git push github v0.2.0
# 3) 创建 Release 并上传资产（若已安装 gh）：
gh release create v0.2.0 dist_release/LuoziV2-Setup-0.2.0.exe dist_release/LuoziV2-0.2.0-win64-portable.zip dist_release/SHA256SUMS.txt dist_release/RELEASE_NOTES.md dist_release/DOWNLOAD.md dist_release/README.txt dist_release/LICENSE --title "Luozi v2 0.2.0" --notes-file RELEASE_NOTES.md
# 或者：GitHub 网页 → Releases → Draft a new release → 选 tag v0.2.0 → 上传上述 7 个文件 + 粘贴 RELEASE_NOTES.md 正文
```

> 旧仓库 `Zmmion/luozi` 的凭据已失效，不要用旧 remote/旧 URL push v2。

## 六、发布后验证

1. `git ls-remote github`：应列出 `refs/heads/master` 与 `refs/tags/v0.2.0`；确认 tag 指向发布 commit。
2. 打开 `https://github.com/<owner>/<repo>/releases/tag/v0.2.0`：确认标题/正文（中文正常）、7 个资产名与大小；
   确认不是误发到旧仓库。
3. 下载 `SHA256SUMS.txt` 与 `LuoziV2-Setup-0.2.0.exe`、便携 zip，按 `DOWNLOAD.md` 第五节核对哈希与本地
   `dist_release\SHA256SUMS.txt` 一致；`RELEASE_NOTES.md` 附件与仓库内一致。
4. 解压便携 zip：根目录为 `LuoziV2\`，含 `LuoziV2.exe`、`_internal\VERSION`（0.2.0）、`_internal\assets\v2\`；
   在干净用户/虚拟机做安装、启动、卸载冒烟（确认数据保留、旧版未受影响）。
5. 如为 `-Draft`：确认无误后在 GitHub 页面 Publish release；如为 `-Prerelease`：按需标记。
6. 发布后清理当前会话 `$env:GITHUB_TOKEN`；不要在后续消息/文档里回显 token。
7. 若需回滚：优先把 Release 改回 draft 或删除该 Release（资产一并删除）；已推送的 tag/commit 非必要不删除；
   脚本不提供 force push/删除仓库操作。旧仓库与旧版本不受影响。

## 七、安全红线（回顾）

- 不执行 push / 不调用 GitHub API 写入，直到维护者明确提供有效凭据并确认目标仓库。
- 不输出、不落盘、不提交 token；不把 token 拼进 remote URL；不在日志/错误信息中回显。
- 不尝试用旧仓库的失效凭据 push；不修改旧仓库 `luozi`、不改旧版、不动保留下来的旧版本目录。
- 不把 `dist_app/`、`dist_installer/`、`dist_release/`、`_work/` 提交进仓库（`.gitignore` 已覆盖）。
- 不 force push、不改写历史、不删除仓库/Release；发布前先 `-DryRun` 并人工核对打印的仓库/HEAD/资产。
- 本会话（2026-12-19 打包子任务）仅完成脚本与文档准备，**未执行任何真实 GitHub 操作**；`-DryRun` 已在本地验证
  （无网络、无 git 变更，见交付记录）。
