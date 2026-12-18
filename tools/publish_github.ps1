param(
    [string]$RepoUrl = "",
    [string]$Owner = "Zmmion",
    [string]$Repo = "luozi-v2",
    [string]$Token = "",
    [string]$Version = "",
    [string]$Tag = "",
    [string]$Branch = "master",
    [string]$ReleaseDir = "",
    [string]$GitExe = "",
    [string]$Description = "Luozi v2 - tool-first Windows desktop assistant: pywebview mini window, deterministic desktop tools, voice queue, browser worker",
    [switch]$Private,
    [switch]$SkipRepoCreate,
    [switch]$SkipPush,
    [switch]$SkipRelease,
    [switch]$AllowDirty,
    [switch]$Draft,
    [switch]$Prerelease,
    [switch]$ForceRemote,
    [switch]$DryRun
)

# ---------------------------------------------------------------------------
# Luozi v2 GitHub publish helper (prepared, NOT run automatically).
#
#   # 1) preview only: no token, no network, no git mutations
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\publish_github.ps1 `
#       -RepoUrl https://github.com/<owner>/<repo> -DryRun
#
#   # 2) real publish (token via env GITHUB_TOKEN; NEVER written to disk or printed)
#   $env:GITHUB_TOKEN = "<fine-grained PAT>"
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\publish_github.ps1 `
#       -RepoUrl https://github.com/<owner>/<repo>
#
# What a real run does:
#   1. GET  /user                                  (validate token, print only login)
#   2. POST /user/repos | /orgs/{owner}/repos      (create repo unless it exists / -SkipRepoCreate)
#   3. git remote add github <RepoUrl>             (existing 'github' remote must match, or -ForceRemote)
#   4. git tag -a v<version> (if missing; must point at HEAD) and push master + tag
#   5. POST /repos/{owner}/{repo}/releases         (body = RELEASE_NOTES.md; -Draft / -Prerelease)
#   6. upload release assets: installer, portable zip, SHA256SUMS.txt, RELEASE_NOTES.md,
#      DOWNLOAD.md, README.txt, LICENSE
#      (existing assets with the same name are replaced, so a failed upload can be re-run)
#
# Safety:
#   * Token: -Token parameter or env GITHUB_TOKEN; only kept in memory / child env.
#     It is never echoed, logged, written to a file, or embedded in a git URL/remote.
#     Git HTTPS auth uses a temporary GIT_ASKPASS .cmd that reads %GITHUB_TOKEN%
#     from its environment; credential helpers are disabled for that push.
#   * git remote 'github' stores only the clean https://github.com/<owner>/<repo>.git URL.
#   * The script refuses to push unless the working tree is clean (override with
#     -AllowDirty, not recommended), the current branch is $Branch (default master),
#     HEAD:VERSION equals the release version, and the tag points at HEAD.
#   * Tokens with characters outside [A-Za-z0-9_-] are rejected for askpass safety.
#   * No force-push, no history rewrite, no deletion of repositories/releases.
#   * -DryRun prints the plan (repo, tag, commit, assets, hashes) and exits without
#     any network call or git mutation.
#
# The old Luozi repo https://github.com/Zmmion/luozi.git and its stored
# credentials are NOT used here.  Do NOT run this script until the release
# commit exists and a valid token is available.  See PUBLISH_GITHUB.md.
# ASCII-only so it runs on Windows PowerShell 5.1 and pwsh 7.
# ---------------------------------------------------------------------------
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root
$ProgressPreference = "SilentlyContinue"

if (-not $Version) {
    $Version = (Get-Content -Raw -LiteralPath (Join-Path $Root "VERSION") -Encoding UTF8).Trim()
}
if (-not $Version) { throw "VERSION is empty and -Version was not given" }
if ($Version -notmatch '^\d+\.\d+\.\d+([-.][0-9A-Za-z.-]+)?$') { throw "Invalid version '$Version'" }
if (-not $Tag) { $Tag = "v$Version" }
if ($Tag -notmatch '^v?\d+\.\d+\.\d+([-.][0-9A-Za-z.-]+)?$') { throw "Invalid tag '$Tag' (expected v0.2.0)" }
if (-not $ReleaseDir) { $ReleaseDir = Join-Path $Root "dist_release" }
$ReleaseDir = [System.IO.Path]::GetFullPath($ReleaseDir)

# ---- resolve repo coordinates ----------------------------------------------
$CleanRepoUrl = ""
if ($RepoUrl) {
    $raw = $RepoUrl.Trim().TrimEnd("/")
    if ($raw -match '^git@github\.com:(.+)$') { $raw = "https://github.com/" + $Matches[1] }
    if ($raw -match '://[^/]*@') { throw "Refusing a RepoUrl that embeds credentials; pass a clean https://github.com/<owner>/<repo> URL and use GITHUB_TOKEN." }
    if ($raw -notmatch '^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$') {
        throw "Unsupported -RepoUrl '$RepoUrl'. Expected https://github.com/<owner>/<repo> (or .git), e.g. https://github.com/Zmmion/luozi-v2."
    }
    $Owner = $Matches[1]
    $Repo = $Matches[2]
}
if ($Owner -notmatch '^[A-Za-z0-9_.-]+$' -or $Repo -notmatch '^[A-Za-z0-9_.-]+$') {
    throw "Invalid GitHub owner/repo: '$Owner' / '$Repo'"
}
$CleanRepoUrl = "https://github.com/$Owner/$Repo.git"
$RepoSlug = "$Owner/$Repo"

function Get-NormalizedGitUrl {
    param([string]$Url)
    if (-not $Url) { return "" }
    return (($Url.Trim() -replace "/+$", "") -replace "\.git$", "")
}

# ---- locate git -------------------------------------------------------------
if (-not $GitExe) {
    if ($env:GIT_EXE) { $GitExe = $env:GIT_EXE }
    else {
        $cmd = Get-Command git.exe -ErrorAction SilentlyContinue
        if ($cmd) { $GitExe = $cmd.Source }
    }
    if (-not $GitExe) {
        foreach ($cand in @(
            (Join-Path (Split-Path -Parent $Root) "_work\portable-git-new\cmd\git.exe"),
            "C:\Program Files\Git\cmd\git.exe",
            "C:\Program Files\Git\bin\git.exe",
            "C:\Program Files (x86)\Git\cmd\git.exe",
            (Join-Path $env:LOCALAPPDATA "Programs\Git\cmd\git.exe")
        )) {
            if ($cand -and (Test-Path -LiteralPath $cand)) { $GitExe = $cand; break }
        }
    }
}
if (-not $GitExe -or -not (Test-Path -LiteralPath $GitExe)) {
    throw "git.exe not found. Pass -GitExe <path> (on this machine: ..\_work\portable-git-new\cmd\git.exe)."
}
$GitExe = [System.IO.Path]::GetFullPath($GitExe)

function Invoke-LocalGit {
    param([string[]]$GitArgs, [switch]$AllowFail)
    $oldEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $out = @(& $GitExe -C $Root @GitArgs 2>&1 | ForEach-Object { "$_" })
    $code = $LASTEXITCODE
    $ErrorActionPreference = $oldEAP
    if ($code -ne 0 -and -not $AllowFail) {
        throw "git $($GitArgs -join ' ') failed (exit $code): $($out -join ' | ')"
    }
    return [pscustomobject]@{ Code = $code; Lines = $out; Text = (($out -join "`n").Trim()) }
}

# ---- release assets ---------------------------------------------------------
$InstallerName = "LuoziV2-Setup-$Version.exe"
$ZipName = "LuoziV2-$Version-win64-portable.zip"
$SumsName = "SHA256SUMS.txt"
$NotesName = "RELEASE_NOTES.md"
$DownloadName = "DOWNLOAD.md"
$ReadmeName = "README.txt"
$LicenseName = "LICENSE"
$InstallerPath = Join-Path $ReleaseDir $InstallerName
$ZipPath = Join-Path $ReleaseDir $ZipName
$SumsPath = Join-Path $ReleaseDir $SumsName
$NotesPath = Join-Path $ReleaseDir $NotesName
$DownloadPath = Join-Path $ReleaseDir $DownloadName
$ReadmePath = Join-Path $ReleaseDir $ReadmeName
$LicensePath = Join-Path $ReleaseDir $LicenseName
$Assets = @(
    [pscustomobject]@{ Name = $InstallerName; Path = $InstallerPath },
    [pscustomobject]@{ Name = $ZipName; Path = $ZipPath },
    [pscustomobject]@{ Name = $SumsName; Path = $SumsPath },
    [pscustomobject]@{ Name = $NotesName; Path = $NotesPath },
    [pscustomobject]@{ Name = $DownloadName; Path = $DownloadPath },
    [pscustomobject]@{ Name = $ReadmeName; Path = $ReadmePath },
    [pscustomobject]@{ Name = $LicenseName; Path = $LicensePath }
)
$MissingAssets = @($Assets | Where-Object { -not (Test-Path -LiteralPath $_.Path -PathType Leaf) } | ForEach-Object { $_.Path })
if ($MissingAssets.Count -gt 0) {
    throw "Missing release assets in $ReleaseDir : $($MissingAssets -join '; '). Run tools\package_release.ps1 first."
}

function Get-Sha256([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

# verify the binaries against SHA256SUMS.txt before uploading anything
$declared = @{}
foreach ($line in @(Get-Content -LiteralPath $SumsPath -Encoding UTF8)) {
    if ($line -match '^([0-9a-f]{64})  (.+)$') { $declared[$Matches[2]] = $Matches[1] }
}
foreach ($a in $Assets) {
    if ($a.Name -eq $SumsName) { continue }
    if (-not $declared.ContainsKey($a.Name)) { throw "SHA256SUMS.txt has no entry for $($a.Name); regenerate dist_release with tools\package_release.ps1." }
    $actual = Get-Sha256 $a.Path
    if ($actual -ne $declared[$a.Name]) { throw "SHA256 mismatch for $($a.Name) against SHA256SUMS.txt; rerun tools\package_release.ps1." }
}
$NotesText = (Get-Content -Raw -LiteralPath $NotesPath -Encoding UTF8).Trim()
if (-not $NotesText) { throw "RELEASE_NOTES.md is empty" }

# ---- inspect local git state ------------------------------------------------
$gitVersion = (Invoke-LocalGit @("--version")).Text
$inside = (Invoke-LocalGit @("rev-parse", "--is-inside-work-tree") -AllowFail)
if ($inside.Code -ne 0 -or $inside.Text -ne "true") { throw "$Root is not a git working tree (or git failed: $($inside.Text))" }
$currentBranch = (Invoke-LocalGit @("rev-parse", "--abbrev-ref", "HEAD")).Text
$headSha = (Invoke-LocalGit @("rev-parse", "HEAD")).Text
$headShort = (Invoke-LocalGit @("rev-parse", "--short", "HEAD")).Text
$dirtyLines = @((Invoke-LocalGit @("status", "--porcelain")).Lines | Where-Object { $_ -and $_.Trim() -ne "" })
$headVersion = (Invoke-LocalGit @("show", "HEAD:VERSION") -AllowFail)
$headVersionText = if ($headVersion.Code -eq 0) { ($headVersion.Text -replace "^\uFEFF", "").Trim() } else { "" }
$tagInfo = Invoke-LocalGit @("rev-parse", "-q", "--verify", "refs/tags/$Tag") -AllowFail
$tagExists = ($tagInfo.Code -eq 0 -and $tagInfo.Text)
$tagSha = ""
if ($tagExists) {
    $tagSha = (Invoke-LocalGit @("rev-parse", "$Tag^{commit}") -AllowFail).Text
}
$remoteInfo = Invoke-LocalGit @("remote", "get-url", "github") -AllowFail
$remoteExists = ($remoteInfo.Code -eq 0 -and $remoteInfo.Text)
$remoteUrl = if ($remoteExists) { $remoteInfo.Text.Trim() } else { "" }

Write-Host "== Luozi v2 GitHub publish =="
Write-Host "Repo      : $RepoSlug ($CleanRepoUrl)"
Write-Host "Branch    : $Branch"
Write-Host "Tag       : $Tag (exists: $([bool]$tagExists)$(if ($tagExists) { ', commit ' + $tagSha }))"
Write-Host "HEAD      : $headShort (VERSION in HEAD: '$headVersionText')"
Write-Host "Git       : $GitExe ($gitVersion)"
Write-Host "ReleaseDir: $ReleaseDir"
Write-Host "Assets    :"
foreach ($a in $Assets) {
    $item = Get-Item -LiteralPath $a.Path
    Write-Host ("  {0,-46} {1,8:N2} MB  {2}" -f $a.Name, ($item.Length / 1MB), (Get-Sha256 $a.Path))
}

$blockers = @()
if ($currentBranch -ne $Branch) { $blockers += "current branch is '$currentBranch', expected '$Branch'" }
if ($headVersionText -ne $Version) { $blockers += "HEAD:VERSION is '$headVersionText' but release version is '$Version' (commit VERSION first)" }
if ($dirtyLines.Count -gt 0) { $blockers += "working tree is dirty ($($dirtyLines.Count) changed/untracked entries)" }
if ($tagExists -and $tagSha -and ($tagSha -ne $headSha)) { $blockers += "tag $Tag exists at $tagSha but HEAD is $headSha (delete/move the tag or bump VERSION)" }
if ($remoteExists -and ((Get-NormalizedGitUrl $remoteUrl) -ne (Get-NormalizedGitUrl $CleanRepoUrl))) {
    if ($ForceRemote) { Write-Host "  NOTE: remote 'github' is '$remoteUrl'; -ForceRemote will update it to '$CleanRepoUrl'." -ForegroundColor Yellow }
    else { $blockers += "remote 'github' already points to '$remoteUrl' (use -ForceRemote to repoint it)" }
}
if ($blockers.Count -gt 0) {
    if ($DryRun) {
        Write-Host ""
        Write-Host "DryRun blockers (a real run would stop here):" -ForegroundColor Yellow
        foreach ($b in $blockers) { Write-Host "  - $b" -ForegroundColor Yellow }
    } elseif ($AllowDirty -and ($blockers.Count -eq 1) -and ($dirtyLines.Count -gt 0)) {
        Write-Host "  NOTE: -AllowDirty given; pushing uncommitted-tree HEAD anyway." -ForegroundColor Yellow
    } else {
        throw ("Publish preconditions failed:`n  - " + ($blockers -join "`n  - ") + "`nCommit all release files first (see PUBLISH_GITHUB.md).")
    }
}

# ---- token (never printed / persisted) --------------------------------------
$EffectiveToken = if ($Token) { $Token.Trim() } else { ([string]$env:GITHUB_TOKEN).Trim() }
if ($EffectiveToken -and ($EffectiveToken -notmatch '^[A-Za-z0-9_-]+$')) {
    throw "The GitHub token contains unexpected characters; pass a classic/fine-grained PAT (letters, digits, '_' or '-') via env GITHUB_TOKEN."
}
if (-not $DryRun -and -not $EffectiveToken) {
    throw "No token. Set env GITHUB_TOKEN (or pass -Token) with a PAT that can create the repo/push contents and upload release assets. Do not paste tokens into files or chat."
}

# ---- DryRun: print the plan, touch nothing ----------------------------------
if ($DryRun) {
    Write-Host ""
    Write-Host "== DryRun plan (no network calls, no git mutations, no token needed) =="
    Write-Host "  1. GET  https://api.github.com/user  -> validate token, print login only"
    if ($SkipRepoCreate) {
        Write-Host "  2. skip repo creation (-SkipRepoCreate); use existing $RepoSlug"
    } else {
        Write-Host ("  2. ensure repo {0} exists (create as {1}; POST /user/repos or /orgs/{2}/repos if not; description: {3})" -f $RepoSlug, $(if ($Private) { "private" } else { "public" }), $Owner, $Description)
    }
    if ($SkipPush) {
        Write-Host "  3. skip git remote/tag/push (-SkipPush)"
    } else {
        if ($remoteExists) { Write-Host "  3. remote github: $remoteUrl$(if ((Get-NormalizedGitUrl $remoteUrl) -ne (Get-NormalizedGitUrl $CleanRepoUrl)) { ' -> set-url ' + $CleanRepoUrl })" }
        else { Write-Host "  3. git remote add github $CleanRepoUrl" }
        if ($tagExists) { Write-Host "     tag $Tag already exists at $($tagSha.Substring(0, [Math]::Min(12, $tagSha.Length)))" }
        else { Write-Host "     git tag -a $Tag -m 'Luozi v2 $Version' (annotated, at HEAD $headShort)" }
        Write-Host "     git push github refs/heads/${Branch}:refs/heads/${Branch}"
        Write-Host "     git push github refs/tags/$Tag"
        Write-Host "     (HTTPS auth via temporary GIT_ASKPASS reading env GITHUB_TOKEN; credential helpers disabled; token never in remote URL)"
    }
    if ($SkipRelease) {
        Write-Host "  4. skip release creation/assets (-SkipRelease)"
    } else {
        Write-Host ("  4. create release '{0}' (tag {1}, draft={2}, prerelease={3}) with body from RELEASE_NOTES.md; upload:" -f "Luozi v2 $Version", $Tag, [bool]$Draft, [bool]$Prerelease)
        foreach ($a in $Assets) { Write-Host ("       - {0}" -f $a.Name) }
        Write-Host "     (assets with the same name on an existing release are replaced)"
    }
    Write-Host ""
    Write-Host "DryRun OK. Nothing was created, pushed or uploaded."
    return
}

# ---- GitHub REST helpers ----------------------------------------------------
$script:GhApiBase = "https://api.github.com"
$script:GhUploadBase = "https://uploads.github.com"
$script:GhHeaders = @{
    "Authorization"         = "Bearer $EffectiveToken"
    "Accept"                = "application/vnd.github+json"
    "X-GitHub-Api-Version"  = "2022-11-28"
    "User-Agent"            = "LuoziV2-Release"
}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }

function Get-HttpStatus {
    param($Err)
    try {
        if ($Err.Exception.Response -and $Err.Exception.Response.StatusCode) { return [int]$Err.Exception.Response.StatusCode }
    } catch { }
    try {
        if ($Err.Exception.StatusCode) { return [int]$Err.Exception.StatusCode }
    } catch { }
    return 0
}

function Get-ErrorBody {
    param($Err)
    try {
        $resp = $Err.Exception.Response
        if ($resp) {
            $stream = $resp.GetResponseStream()
            if ($stream) {
                $reader = New-Object System.IO.StreamReader($stream)
                $text = $reader.ReadToEnd()
                $reader.Close()
                if ($text) { return $text }
            }
        }
    } catch { }
    try {
        if ($Err.ErrorDetails -and $Err.ErrorDetails.Message) { return [string]$Err.ErrorDetails.Message }
    } catch { }
    return ""
}

function Get-GhErrorMessage {
    param([string]$BodyText)
    if (-not $BodyText) { return "" }
    try {
        $obj = $BodyText | ConvertFrom-Json
        if ($obj.message) {
            $msg = [string]$obj.message
            if ($obj.errors) { $msg += " | " + (($obj.errors | ForEach-Object { if ($_.message) { [string]$_.message } else { [string]$_ } }) -join "; ") }
            return $msg
        }
    } catch { }
    return $BodyText.Substring(0, [Math]::Min(400, $BodyText.Length))
}

function Invoke-GhApi {
    param(
        [string]$Method,
        [string]$Path,
        $Body = $null,
        [switch]$AllowNotFound,
        [int]$TimeoutSec = 120
    )
    $params = @{
        Method      = $Method
        Uri         = ($script:GhApiBase + $Path)
        Headers     = $script:GhHeaders
        TimeoutSec  = $TimeoutSec
        ErrorAction = "Stop"
    }
    if ($null -ne $Body) {
        # PS 5.1 would send a string body as ISO-8859-1; send explicit UTF-8 bytes
        # so Chinese release notes survive.
        $json = $Body | ConvertTo-Json -Depth 10 -Compress
        $params["Body"] = [System.Text.Encoding]::UTF8.GetBytes($json)
        $params["ContentType"] = "application/json; charset=utf-8"
    }
    try {
        return Invoke-RestMethod @params
    } catch {
        $status = Get-HttpStatus $_
        $bodyText = Get-ErrorBody $_
        if ($AllowNotFound -and $status -eq 404) { return $null }
        $msg = Get-GhErrorMessage $bodyText
        throw "GitHub API $Method $Path failed (HTTP $status): $msg"
    }
}

function Send-GhAsset {
    param(
        [string]$Name,
        [string]$Path,
        [string]$UploadUrlTemplate
    )
    $uri = $UploadUrlTemplate + "?name=" + [uri]::EscapeDataString($Name)
    $params = @{
        Method      = "Post"
        Uri         = $uri
        Headers     = $script:GhHeaders
        InFile      = $Path
        ContentType = "application/octet-stream"
        TimeoutSec  = 900
        ErrorAction = "Stop"
    }
    try {
        return Invoke-RestMethod @params
    } catch {
        $status = Get-HttpStatus $_
        $bodyText = Get-ErrorBody $_
        $msg = Get-GhErrorMessage $bodyText
        throw "Uploading asset '$Name' failed (HTTP $status): $msg"
    }
}

# ---- authenticated git push (token only in child env + askpass) -------------
function Invoke-GhGitPush {
    param([string[]]$GitArgs)
    $askpass = Join-Path $env:TEMP ("luozi-git-askpass-" + [guid]::NewGuid().ToString("N") + ".cmd")
    $askpassLines = @(
        '@echo off',
        'setlocal',
        'echo %~1 | findstr /I "Username" >nul',
        'if not errorlevel 1 (',
        '  echo x-access-token',
        ') else (',
        '  echo %GITHUB_TOKEN%',
        ')'
    )
    [System.IO.File]::WriteAllLines($askpass, [string[]]$askpassLines, [System.Text.Encoding]::ASCII)
    $saved = @{
        GIT_ASKPASS        = $env:GIT_ASKPASS
        GIT_TERMINAL_PROMPT = $env:GIT_TERMINAL_PROMPT
        GCM_INTERACTIVE    = $env:GCM_INTERACTIVE
        GIT_ASKPASS_REQUIRE = $env:GIT_ASKPASS_REQUIRE
        GITHUB_TOKEN       = $env:GITHUB_TOKEN
    }
    try {
        $env:GIT_ASKPASS = $askpass
        $env:GIT_TERMINAL_PROMPT = "0"
        $env:GCM_INTERACTIVE = "never"
        $env:GIT_ASKPASS_REQUIRE = "force"
        $env:GITHUB_TOKEN = $EffectiveToken
        $oldEAP = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $out = @(& $GitExe -C $Root -c credential.helper= -c credential.interactive=never @GitArgs 2>&1 | ForEach-Object { "$_" })
        $code = $LASTEXITCODE
        $ErrorActionPreference = $oldEAP
        $out = @($out | ForEach-Object { "$_" -replace [regex]::Escape($EffectiveToken), "***" })
        if ($code -ne 0) {
            throw "git $($GitArgs -join ' ') failed (exit $code):`n$($out -join "`n")"
        }
        if ($out.Count -gt 0) { Write-Host ("  git: " + (($out | Select-Object -Last 3) -join " | ")) }
    } finally {
        foreach ($k in @($saved.Keys)) {
            if ($null -eq $saved[$k]) { Remove-Item "Env:$k" -ErrorAction SilentlyContinue }
            else { Set-Item "Env:$k" $saved[$k] }
        }
        if (Test-Path -LiteralPath $askpass) { Remove-Item -LiteralPath $askpass -Force -ErrorAction SilentlyContinue }
    }
}

# ---- 1. validate token ------------------------------------------------------
Write-Host ""
Write-Host "[1/5] Validating GitHub token (GET /user) ..."
$me = Invoke-GhApi -Method Get -Path "/user"
if (-not $me -or -not $me.login) { throw "GitHub /user returned no login; token may lack permission." }
$login = [string]$me.login
Write-Host "  authenticated as: $login"

# ---- 2. create repo if needed ----------------------------------------------
Write-Host "[2/5] Ensuring repository $RepoSlug ..."
if ($SkipRepoCreate) {
    $repoInfo = Invoke-GhApi -Method Get -Path "/repos/$RepoSlug"
    if (-not $repoInfo) { throw "-SkipRepoCreate was given but $RepoSlug does not exist (or is not visible to this token)." }
    Write-Host "  using existing repo: $($repoInfo.html_url)"
} else {
    $existingRepo = Invoke-GhApi -Method Get -Path "/repos/$RepoSlug" -AllowNotFound
    if ($existingRepo) {
        Write-Host "  repo already exists: $($existingRepo.html_url)"
    } else {
        $repoBody = @{
            name        = $Repo
            description = $Description
            private     = [bool]$Private
            has_issues  = $true
            has_wiki    = $false
            auto_init   = $false
        }
        $createPath = if ($login.ToLowerInvariant() -eq $Owner.ToLowerInvariant()) { "/user/repos" } else { "/orgs/$Owner/repos" }
        try {
            $createdRepo = Invoke-GhApi -Method Post -Path $createPath -Body $repoBody
            Write-Host "  created repo: $($createdRepo.html_url)"
        } catch {
            # 422 "name already exists" race / already created: verify and continue
            $again = Invoke-GhApi -Method Get -Path "/repos/$RepoSlug" -AllowNotFound
            if ($again) { Write-Host "  repo already exists: $($again.html_url)" }
            else { throw "Could not create repository ${RepoSlug}: $($_.Exception.Message). If the repo exists elsewhere or the token lacks 'Administration: write', create it on GitHub first and rerun with -SkipRepoCreate." }
        }
    }
}

# ---- 3. remote + tag + push -------------------------------------------------
if ($SkipPush) {
    Write-Host "[3/5] Skipping git remote/tag/push (-SkipPush)"
} else {
    Write-Host "[3/5] Configuring remote, tag and pushing $Branch + $Tag ..."
    if ($remoteExists) {
        if ((Get-NormalizedGitUrl $remoteUrl) -ne (Get-NormalizedGitUrl $CleanRepoUrl)) {
            if ($ForceRemote) {
                (Invoke-LocalGit @("remote", "set-url", "github", $CleanRepoUrl)) | Out-Null
                Write-Host "  remote 'github' updated to $CleanRepoUrl"
            } else {
                throw "remote 'github' points to '$remoteUrl' (expected '$CleanRepoUrl'); rerun with -ForceRemote to repoint."
            }
        } else {
            Write-Host "  remote 'github' already set to $CleanRepoUrl"
        }
    } else {
        (Invoke-LocalGit @("remote", "add", "github", $CleanRepoUrl)) | Out-Null
        Write-Host "  added remote 'github' -> $CleanRepoUrl"
    }
    if (-not $tagExists) {
        $nameCfg = (Invoke-LocalGit @("config", "user.name") -AllowFail).Text
        $emailCfg = (Invoke-LocalGit @("config", "user.email") -AllowFail).Text
        $tagArgs = @()
        if (-not $nameCfg) { $tagArgs += @("-c", "user.name=Luozi Dev") }
        if (-not $emailCfg) { $tagArgs += @("-c", "user.email=luozi-dev@users.noreply.github.com") }
        $tagArgs += @("tag", "-a", $Tag, "-m", "Luozi v2 $Version")
        (Invoke-LocalGit $tagArgs) | Out-Null
        Write-Host "  created annotated tag $Tag at HEAD $headShort"
    } else {
        Write-Host "  tag $Tag already exists at $($tagSha.Substring(0, [Math]::Min(12, $tagSha.Length)))"
    }
    Invoke-GhGitPush -GitArgs @("push", "github", "refs/heads/${Branch}:refs/heads/${Branch}")
    Write-Host "  pushed branch $Branch"
    Invoke-GhGitPush -GitArgs @("push", "github", "refs/tags/$Tag")
    Write-Host "  pushed tag $Tag"
}

# ---- 4. release + assets ----------------------------------------------------
if ($SkipRelease) {
    Write-Host "[4/5] Skipping release creation / asset upload (-SkipRelease)"
} else {
    Write-Host "[4/5] Creating/updating GitHub release $Tag and uploading assets ..."
    $releaseTitle = "Luozi v2 $Version"
    $rel = Invoke-GhApi -Method Get -Path "/repos/$RepoSlug/releases/tags/$Tag" -AllowNotFound
    if ($rel) {
        Write-Host "  existing release found (id $($rel.id)); updating name/body (draft/prerelease state is left unchanged)"
        $rel = Invoke-GhApi -Method Patch -Path "/repos/$RepoSlug/releases/$($rel.id)" -Body @{ name = $releaseTitle; body = $NotesText }
    } else {
        $relBody = @{
            tag_name         = $Tag
            target_commitish = $headSha
            name             = $releaseTitle
            body             = $NotesText
            draft            = [bool]$Draft
            prerelease       = [bool]$Prerelease
            generate_release_notes = $false
        }
        $rel = Invoke-GhApi -Method Post -Path "/repos/$RepoSlug/releases" -Body $relBody
        Write-Host "  created release '$releaseTitle' (draft=$([bool]$Draft), prerelease=$([bool]$Prerelease))"
    }
    if (-not $rel -or -not $rel.id) { throw "GitHub release response has no id" }
    $uploadTemplate = "$($script:GhUploadBase)/repos/$RepoSlug/releases/$($rel.id)/assets"
    $existingAssets = @($rel.assets)
    foreach ($a in $Assets) {
        $old = @($existingAssets | Where-Object { $_ -and ($_.name -eq $a.Name) })
        foreach ($o in $old) {
            Write-Host "  replacing existing asset: $($a.Name) (id $($o.id))"
            Invoke-GhApi -Method Delete -Path "/repos/$RepoSlug/releases/assets/$($o.id)" -AllowNotFound | Out-Null
        }
        $uploaded = Send-GhAsset -Name $a.Name -Path $a.Path -UploadUrlTemplate $uploadTemplate
        if (-not $uploaded -or -not $uploaded.id) { throw "Upload of $($a.Name) returned no asset id" }
        if ([int64]$uploaded.size -ne [int64](Get-Item -LiteralPath $a.Path).Length) {
            throw "Uploaded asset $($a.Name) size mismatch: GitHub reports $($uploaded.size), local file is $((Get-Item -LiteralPath $a.Path).Length)"
        }
        Write-Host ("  uploaded {0} ({1:N2} MB) -> {2}" -f $uploaded.name, ($uploaded.size / 1MB), $uploaded.browser_download_url)
    }
    Write-Host "  release page: $($rel.html_url)"
}

# ---- 5. summary -------------------------------------------------------------
Write-Host "[5/5] Done."
Write-Host ""
Write-Host "== Publish summary =="
Write-Host "Repo     : https://github.com/$RepoSlug"
Write-Host "Branch   : $Branch @ $headShort"
Write-Host "Tag      : $Tag"
if (-not $SkipRelease -and $rel) {
    Write-Host "Release  : $($rel.html_url)"
}
Write-Host "Token    : used from memory/env only (never printed or saved)."
Write-Host "NOTE: if this repository was just created, its default branch may be empty until the push above; no force-push was performed."
Write-Host "DONE"
