param(
    [switch]$SkipApp,
    [switch]$SkipInstaller,
    [switch]$SkipSelfCheck,
    [switch]$PackageRelease,
    [string]$Version = "",
    [string]$Python = "",
    [string]$Iscc = "",
    [int]$SelfCheckTimeoutSec = 180
)

# ---------------------------------------------------------------------------
# Luozi v2 desktop app build (PyInstaller one-folder + Inno Setup installer).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\build_app.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\build_app.ps1 -SkipInstaller
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\build_app.ps1 -SkipApp
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\build_app.ps1 -PackageRelease
#
# Outputs:
#   dist_app\LuoziV2\LuoziV2.exe              runnable one-folder app (entry: luozi_v2_app.py)
#   dist_installer\LuoziV2-Setup-<VERSION>.exe per-user installer (Inno Setup 6)
#   dist_app\BUILD-INFO.txt                    version / sizes / sha256 / toolchain / logs
#   dist_release\...                           only with -PackageRelease (tools\package_release.ps1)
#
# Notes:
#   * Entry point is the project-root wrapper luozi_v2_app.py (it imports
#     luozi_v2.app and calls main()).  Do NOT pass luozi_v2\app.py directly:
#     PyInstaller runs the entry script as __main__, so relative imports in
#     the entry file would fail ("attempted relative import ...").
#   * Default Python is the workspace venv used for all v2 work:
#       ..\luozi\.venv\Scripts\python.exe
#     (a local .venv\Scripts\python.exe is used first if it has the build deps).
#     Override with -Python or env LUOZI_BUILD_PYTHON.
#   * After building, the packaged exe is verified headlessly:
#       dist_app\LuoziV2\LuoziV2.exe --self-check --check-out _work\check_report_build.json
#     The run passes only when the process exits 0 AND the report says ok=true
#     (and is produced by the frozen exe, i.e. report.frozen=true).
#   * The script is ASCII-only so it runs on Windows PowerShell 5.1 and pwsh 7.
#     It only writes dist_app, dist_installer, dist_release, _work (and calls
#     tools\package_release.ps1 when -PackageRelease is given).
# ---------------------------------------------------------------------------
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root

if (-not $Version) {
    $Version = (Get-Content -Raw -LiteralPath (Join-Path $Root "VERSION") -Encoding UTF8).Trim()
}
if (-not $Version) { throw "VERSION is empty and -Version was not given" }
if ($Version -notmatch '^\d+\.\d+\.\d+([-.][0-9A-Za-z.-]+)?$') {
    throw "Invalid version '$Version' (expected e.g. 0.2.0)"
}
$VersionFile = (Get-Content -Raw -LiteralPath (Join-Path $Root "VERSION") -Encoding UTF8).Trim()
if ($VersionFile -ne $Version) {
    Write-Host "WARNING: -Version $Version differs from VERSION file ($VersionFile); the bundled VERSION file still reads $VersionFile." -ForegroundColor Yellow
}
# Inno Setup VersionInfoVersion must be numeric x.y.z.w (leading numeric parts of VERSION).
$vnums = @($Version -split '[^0-9]+' | Where-Object { $_ -ne '' })
while ($vnums.Count -lt 4) { $vnums += '0' }
$VersionInfoVersion = ($vnums[0..3] -join '.')

Write-Host "== Luozi v2 desktop app build (version $Version) =="
Write-Host "Root: $Root"

# ---- locate a Python with build dependencies --------------------------------
$pyCandidates = @()
if ($Python) { $pyCandidates += $Python }
elseif ($env:LUOZI_BUILD_PYTHON) { $pyCandidates += $env:LUOZI_BUILD_PYTHON }
$pyCandidates += @(
    (Join-Path $Root ".venv\Scripts\python.exe"),
    (Join-Path (Split-Path -Parent $Root) "luozi\.venv\Scripts\python.exe")
)
$Py = ""
$ready = @()
foreach ($cand in $pyCandidates) {
    if (-not $cand) { continue }
    if (-not (Test-Path -LiteralPath $cand)) { continue }
    $ready += $cand
    $env:PYTHONIOENCODING = "utf-8"
    & $cand -c "import PyInstaller, webview, PIL" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $Py = $cand; break }
}
if (-not $Py) {
    if ($ready.Count -eq 0) {
        throw "No Python found. Expected the workspace venv at '$(Join-Path (Split-Path -Parent $Root) 'luozi\.venv\Scripts\python.exe')' or a local '.venv'. Pass -Python <path> to override."
    }
    throw "Python candidates exist but cannot import PyInstaller/webview/PIL: $($ready -join '; '). Install the build dependencies in that environment (pyinstaller, pywebview, pystray, pillow, keyring, playwright, uiautomation, comtypes, pythonnet, clr_loader, websockets, sounddevice) or pass -Python <path>."
}
$Py = [System.IO.Path]::GetFullPath($Py)
Write-Host "Python: $Py"

# ---- 1. toolchain check -----------------------------------------------------
Write-Host "[1/6] Checking Python build toolchain ..."
$ProbeCode = @'
import platform, sys, importlib.metadata as m
print("python=" + platform.python_version())
for n in ["pyinstaller", "pywebview", "pystray", "pillow", "keyring", "playwright", "uiautomation", "comtypes", "pythonnet", "clr_loader", "websockets", "sounddevice", "numpy", "requests", "mss", "pywin32-ctypes", "bottle", "proxy_tools"]:
    try:
        print(n + "=" + m.version(n))
    except Exception:
        print(n + "=MISSING")
'@
# NOTE: do not pass this multi-line snippet through `python -c "<code>"`:
# Windows PowerShell 5.1 does not escape embedded double quotes for native
# commands, which corrupts the code.  Write a tiny probe file instead.
$ProbePath = Join-Path $Root "_work\build_toolchain_probe.py"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $ProbePath) | Out-Null
Set-Content -LiteralPath $ProbePath -Value $ProbeCode -Encoding ASCII
$ToolVersions = @(& $Py $ProbePath 2>&1 | ForEach-Object { "$_" })
if ($LASTEXITCODE -ne 0) {
    throw "Toolchain probe failed (python exit $LASTEXITCODE): $($ToolVersions -join ' | ')"
}
$ToolVersions | ForEach-Object { Write-Host "  $_" }
$VersionMap = @{}
foreach ($line in $ToolVersions) {
    $idx = $line.IndexOf("=")
    if ($idx -gt 0) { $VersionMap[$line.Substring(0, $idx).Trim()] = $line.Substring($idx + 1).Trim() }
}
$Critical = @("pyinstaller", "pywebview", "pystray", "pillow", "keyring", "playwright", "uiautomation", "comtypes", "pythonnet", "clr_loader", "websockets", "sounddevice", "numpy", "requests", "mss")
$Missing = @($Critical | Where-Object { -not $VersionMap.ContainsKey($_) -or $VersionMap[$_] -eq "MISSING" })
if ($Missing.Count -gt 0) {
    throw "Missing build/runtime packages in $($Py): $($Missing -join ', '). Install them into that environment first (see the python -m pip install error text above)."
}

# ---- 2. source / asset sanity ----------------------------------------------
Write-Host "[2/6] Checking sources and runtime assets ..."
$Icon = Join-Path $Root "assets\v2\luozi-v2.ico"
$Required = @(
    "VERSION",
    "LICENSE",
    "luozi_v2_app.py",
    "luozi_v2\app.py",
    "luozi_v2\ui\index.html",
    "luozi_v2\ui\app.css",
    "luozi_v2\ui\app.js",
    "assets\v2\luozi-v2.ico",
    "assets\v2\luozi-v2.png",
    "assets\v2\APP-README.txt",
    "tools\pyinstaller_rth_std_streams.py"
)
$MissingFiles = @()
foreach ($rel in $Required) {
    if (-not (Test-Path -LiteralPath (Join-Path $Root $rel))) { $MissingFiles += $rel }
}
if ($MissingFiles.Count -gt 0) {
    throw "Missing required source file(s): $($MissingFiles -join ', ')"
}
# Guard against a stale placeholder UI.
$uiIndex = Join-Path $Root "luozi_v2\ui\index.html"
if ((Get-Item -LiteralPath $uiIndex).Length -lt 200) {
    throw "luozi_v2\ui\index.html looks like a placeholder ($((Get-Item -LiteralPath $uiIndex).Length) bytes); wait for the UI to be ready."
}
Write-Host "  sources OK (entry: luozi_v2_app.py -> luozi_v2.app.main)"

$DistAppRoot = Join-Path $Root "dist_app"
$AppDir = Join-Path $DistAppRoot "LuoziV2"
$Exe = Join-Path $AppDir "LuoziV2.exe"
$WorkBase = Join-Path $Root "_work\pyinstaller"
$WorkDir = Join-Path $WorkBase "work"
$SpecDir = Join-Path $WorkBase "spec"
$PyInstallerLog = Join-Path $WorkBase "pyinstaller.log"
$DistInstaller = Join-Path $Root "dist_installer"
$InstallerPath = Join-Path $DistInstaller ("LuoziV2-Setup-" + $Version + ".exe")
$InnoLog = Join-Path $Root "_work\inno_build.log"
$CheckOut = Join-Path $Root "_work\check_report_build.json"

if ($PackageRelease -and $SkipInstaller) {
    throw "-PackageRelease needs the installer; do not combine it with -SkipInstaller."
}

# ---- 3. PyInstaller one-folder build ---------------------------------------
if (-not $SkipApp) {
    Write-Host "[3/6] Building dist_app\LuoziV2\LuoziV2.exe with PyInstaller (one-folder, windowed) ..."
    $buildStart = Get-Date
    if (Test-Path -LiteralPath $AppDir) {
        $resolved = [System.IO.Path]::GetFullPath($AppDir)
        $parentResolved = [System.IO.Path]::GetFullPath($DistAppRoot)
        if (-not $resolved.StartsWith($parentResolved + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to remove unexpected path: $resolved"
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $DistAppRoot, $WorkBase | Out-Null
    if (Test-Path -LiteralPath $WorkDir) { Remove-Item -LiteralPath $WorkDir -Recurse -Force }
    if (Test-Path -LiteralPath $SpecDir) { Remove-Item -LiteralPath $SpecDir -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $WorkDir, $SpecDir | Out-Null
    if (Test-Path -LiteralPath $PyInstallerLog) { Remove-Item -LiteralPath $PyInstallerLog -Force }

    # Hidden imports: backends that PyInstaller's static analysis cannot see.
    $Hidden = @(
        # pywebview backends (Windows uses edgechromium / winforms / mshtml)
        "webview.platforms.winforms", "webview.platforms.edgechromium", "webview.platforms.mshtml", "webview.platforms.win32",
        # tray backend
        "pystray._win32", "pystray._util.win32",
        # keyring Windows Credential Manager backend + fallbacks
        "keyring.backends.Windows", "keyring.backends.chainer", "keyring.backends.fail", "keyring.backends.null",
        # comtypes / UIAutomation generated wrappers used by uiautomation
        "comtypes.gen", "comtypes.gen.UIAutomationClient", "comtypes.gen._944DE083_8FB8_45CF_BCB7_C477ACB2F897_0_1_0", "comtypes.stream",
        # pythonnet / clr loader (pywebview on Windows)
        "pythonnet", "clr_loader",
        # websockets implementations used by the realtime voice front desk
        "websockets.asyncio.client", "websockets.asyncio.server", "websockets.sync.client", "websockets.sync.server",
        "websockets.legacy.client", "websockets.legacy.server",
        # misc runtime helpers
        "PIL._tkinter_finder", "anyio._backends._asyncio",
        "playwright.sync_api", "playwright.async_api", "playwright._impl._driver",
        "sounddevice", "uiautomation", "mss", "requests", "keyring"
    )

    $PyInstallerArgs = @(
        "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", "LuoziV2",
        "--icon", $Icon,
        "--distpath", $DistAppRoot,
        "--workpath", $WorkDir,
        "--specpath", $SpecDir,
        "--paths", $Root,
        "--add-data", ((Join-Path $Root "luozi_v2\ui") + ";luozi_v2/ui"),
        "--add-data", ((Join-Path $Root "assets\v2") + ";assets/v2"),
        "--add-data", ((Join-Path $Root "VERSION") + ";."),
        "--add-data", ((Join-Path $Root "LICENSE") + ";."),
        "--runtime-hook", (Join-Path $Root "tools\pyinstaller_rth_std_streams.py"),
        "--copy-metadata", "keyring",
        "--collect-all", "webview",
        "--collect-all", "pystray",
        "--collect-all", "keyring",
        "--collect-all", "uiautomation",
        "--collect-all", "comtypes",
        "--collect-all", "playwright",
        "--collect-all", "sounddevice",
        "--collect-all", "websockets",
        "--collect-all", "pythonnet",
        "--collect-all", "clr_loader"
    )
    foreach ($h in $Hidden) { $PyInstallerArgs += @("--hidden-import", $h) }
    $PyInstallerArgs += (Join-Path $Root "luozi_v2_app.py")

    Write-Host "  Running PyInstaller (this can take several minutes; log: $PyInstallerLog) ..."
    $oldEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $Py @PyInstallerArgs *> $PyInstallerLog
    $pyiExit = $LASTEXITCODE
    $ErrorActionPreference = $oldEAP
    if ($pyiExit -ne 0) {
        Write-Host "---- last 60 lines of PyInstaller log ----"
        if (Test-Path -LiteralPath $PyInstallerLog) { Get-Content -LiteralPath $PyInstallerLog -Tail 60 | ForEach-Object { Write-Host $_ } }
        throw "PyInstaller failed with exit code $pyiExit (full log: $PyInstallerLog)"
    }
    if (-not (Test-Path -LiteralPath $Exe)) {
        throw "PyInstaller finished but $Exe is missing (see $PyInstallerLog)"
    }
    # The bundled VERSION (add-data VERSION;.) must land in _internal for app_root()/_MEIPASS.
    $bundledVersionFile = Join-Path $AppDir "_internal\VERSION"
    if (-not (Test-Path -LiteralPath $bundledVersionFile)) {
        throw "Built app is missing $bundledVersionFile (--add-data VERSION;. did not land in _internal; check the PyInstaller log)."
    }
    $builtVersion = (Get-Content -Raw -LiteralPath $bundledVersionFile -Encoding UTF8).Trim()
    if ($builtVersion -ne $VersionFile) {
        throw "Bundled _internal\VERSION is '$builtVersion' but VERSION file is '$VersionFile'"
    }
    foreach ($bundledRel in @("luozi_v2\ui\index.html", "luozi_v2\ui\app.css", "luozi_v2\ui\app.js", "assets\v2\luozi-v2.ico", "assets\v2\luozi-v2.png", "assets\v2\APP-README.txt", "LICENSE")) {
        $bundledFull = Join-Path (Join-Path $AppDir "_internal") $bundledRel
        if (-not (Test-Path -LiteralPath $bundledFull)) {
            throw "Built app is missing bundled asset: _internal\$bundledRel (check --add-data paths / PyInstaller log)"
        }
    }
    Write-Host ("  built {0} in {1:N1}s" -f $Exe, ((Get-Date) - $buildStart).TotalSeconds)
} else {
    Write-Host "[3/6] Skipping app build (-SkipApp); reusing existing dist_app\LuoziV2"
    if (-not (Test-Path -LiteralPath $Exe)) { throw "-SkipApp was given but there is no existing build at $Exe" }
}

# ---- 4. packaged headless self-check ---------------------------------------
$CheckSummary = "skipped (-SkipSelfCheck)"
$CheckReport = $null
$CheckSeconds = 0.0
if (-not $SkipSelfCheck) {
    Write-Host "[4/6] Running packaged self-check: LuoziV2.exe --self-check --check-out _work\check_report_build.json ..."
    if (Test-Path -LiteralPath $CheckOut) { Remove-Item -LiteralPath $CheckOut -Force }
    $checkStart = Get-Date
    $checkArgs = @("--self-check", "--check-out", "`"$CheckOut`"")
    $checkProc = Start-Process -FilePath $Exe -ArgumentList $checkArgs -WorkingDirectory $AppDir -PassThru -WindowStyle Hidden
    $exited = $checkProc.WaitForExit([Math]::Max(10, $SelfCheckTimeoutSec) * 1000)
    if (-not $exited) {
        try { $checkProc.Kill() } catch { }
        throw "Packaged self-check timed out after $SelfCheckTimeoutSec s. Logs: $env:LOCALAPPDATA\LuoziV2\logs\app.log"
    }
    $CheckSeconds = [Math]::Round(((Get-Date) - $checkStart).TotalSeconds, 2)
    $checkProc.Refresh()
    $checkExit = $checkProc.ExitCode
    if (-not (Test-Path -LiteralPath $CheckOut)) {
        throw "Packaged self-check produced no report (exit $checkExit). Expected: $CheckOut"
    }
    $reportRaw = Get-Content -LiteralPath $CheckOut -Raw -Encoding UTF8
    try { $CheckReport = $reportRaw | ConvertFrom-Json } catch { throw "Packaged self-check report is not valid JSON ($CheckOut): $($_.Exception.Message)" }
    $checkOk = [bool]$CheckReport.ok
    $frozenOk = [bool]$CheckReport.frozen
    $checksArr = @($CheckReport.checks)
    $warnArr = @($CheckReport.warnings)
    $failedChecks = @($checksArr | Where-Object { -not $_.ok })
    if ($checkExit -ne 0 -or -not $checkOk -or -not $frozenOk) {
        Write-Host "---- self-check report ($CheckOut) ----"
        Write-Host $reportRaw
        $detail = @()
        if ($checkExit -ne 0) { $detail += "exit=$checkExit" }
        if (-not $checkOk) { $detail += "report.ok=$($CheckReport.ok)" }
        if (-not $frozenOk) { $detail += "report.frozen=$($CheckReport.frozen) (report was not produced by the packaged exe)" }
        if ($failedChecks.Count -gt 0) { $detail += ("failed: " + (($failedChecks | ForEach-Object { $_.name }) -join ", ")) }
        throw "Packaged self-check FAILED ($($detail -join '; ')). App log: $env:LOCALAPPDATA\LuoziV2\logs\app.log"
    }
    $CheckSummary = "ok=true (frozen=$frozenOk, $($checksArr.Count) checks, $($failedChecks.Count) failed, $($warnArr.Count) warnings, ${CheckSeconds}s)"
    Write-Host "  self-check OK: $($checksArr.Count) checks, $($failedChecks.Count) failed, $($warnArr.Count) warnings, $($CheckSeconds)s"
    foreach ($w in $warnArr) { Write-Host "  warning: $w" -ForegroundColor Yellow }
    if ($CheckReport.version -and ([string]$CheckReport.version -ne $Version)) {
        Write-Host "  WARNING: self-check reports version '$($CheckReport.version)' but build version is '$Version'." -ForegroundColor Yellow
    }
} else {
    Write-Host "[4/6] SKIPPING packaged self-check (-SkipSelfCheck; local debugging only)"
}

# ---- 5. Inno Setup installer ------------------------------------------------
if (-not $SkipInstaller) {
    Write-Host "[5/6] Building installer with Inno Setup 6 ..."
    if (-not $Iscc) {
        if ($env:ISCC_EXE) { $Iscc = $env:ISCC_EXE }
        else {
            foreach ($cand in @(
                "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
                "C:\Program Files\Inno Setup 6\ISCC.exe",
                (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
            )) {
                if ($cand -and (Test-Path -LiteralPath $cand)) { $Iscc = $cand; break }
            }
            if (-not $Iscc) {
                $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
                if ($cmd) { $Iscc = $cmd.Source }
            }
        }
    }
    if (-not $Iscc -or -not (Test-Path -LiteralPath $Iscc)) {
        throw "ISCC.exe (Inno Setup 6) not found. Install Inno Setup 6, pass -Iscc <path>, or run with -SkipInstaller."
    }
    $Iss = Join-Path $Root "tools\luozi_v2.iss"
    if (-not (Test-Path -LiteralPath $Iss)) { throw "Missing installer script: $Iss" }
    New-Item -ItemType Directory -Force -Path $DistInstaller | Out-Null
    if (Test-Path -LiteralPath $InstallerPath) { Remove-Item -LiteralPath $InstallerPath -Force }
    if (Test-Path -LiteralPath $InnoLog) { Remove-Item -LiteralPath $InnoLog -Force }
    Write-Host "  ISCC: $Iscc"
    $oldEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    # ISPP has no ReadFile builtin: pass version + numeric VersionInfoVersion as defines.
    & $Iscc "/Q" "/DAppVersion=$Version" "/DVersionInfoVersion=$VersionInfoVersion" $Iss *> $InnoLog
    $isccExit = $LASTEXITCODE
    $ErrorActionPreference = $oldEAP
    if ($isccExit -ne 0) {
        Write-Host "---- last 60 lines of Inno Setup log ----"
        if (Test-Path -LiteralPath $InnoLog) { Get-Content -LiteralPath $InnoLog -Tail 60 | ForEach-Object { Write-Host $_ } }
        throw "Inno Setup compile failed with exit code $isccExit (full log: $InnoLog)"
    }
    if (-not (Test-Path -LiteralPath $InstallerPath)) {
        throw "Inno Setup finished but the expected installer is missing: $InstallerPath (see $InnoLog; check OutputBaseFilename / -Version)"
    }
    Write-Host ("  built {0} ({1:N2} MB)" -f $InstallerPath, ((Get-Item -LiteralPath $InstallerPath).Length / 1MB))
} else {
    Write-Host "[5/6] Skipping installer (-SkipInstaller)"
}

# ---- 6. build info + optional release packaging -----------------------------
Write-Host "[6/6] Writing dist_app\BUILD-INFO.txt ..."
function Get-Sha256([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}
$AppFiles = @(Get-ChildItem -LiteralPath $AppDir -Recurse -File)
$AppBytes = ($AppFiles | Measure-Object -Property Length -Sum).Sum
$ExeItem = Get-Item -LiteralPath $Exe
$InfoLines = @()
$InfoLines += "Luozi v2 desktop app build"
$InfoLines += "app_name: LuoziV2 (Luozi v2 / luozi Luozi v2)"
$InfoLines += "version: $Version"
$InfoLines += "built_at: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
$InfoLines += "app_dir: $AppDir"
$InfoLines += "app_file_count: $($AppFiles.Count)"
$InfoLines += "app_size_mb: $([math]::Round($AppBytes / 1MB, 2))"
$InfoLines += "entry: luozi_v2_app.py -> luozi_v2.app.main"
$InfoLines += "exe: $Exe"
$InfoLines += "exe_size_mb: $([math]::Round($ExeItem.Length / 1MB, 2))"
$InfoLines += "exe_sha256: $(Get-Sha256 $Exe)"
if (-not $SkipInstaller -and (Test-Path -LiteralPath $InstallerPath)) {
    $InstItem = Get-Item -LiteralPath $InstallerPath
    $InfoLines += "installer: $InstallerPath"
    $InfoLines += "installer_size_mb: $([math]::Round($InstItem.Length / 1MB, 2))"
    $InfoLines += "installer_sha256: $(Get-Sha256 $InstallerPath)"
}
$InfoLines += "self_check: $CheckSummary"
$InfoLines += "self_check_report: $CheckOut"
$InfoLines += "self_check_seconds: $CheckSeconds"
$InfoLines += "pyinstaller_log: $PyInstallerLog"
if (-not $SkipInstaller) { $InfoLines += "inno_log: $InnoLog" }
$InfoLines += "python: $Py"
$InfoLines += "toolchain:"
foreach ($tv in $ToolVersions) { $InfoLines += "  $tv" }
if (-not $SkipInstaller) {
    try {
        $isccVer = (Get-Item -LiteralPath $Iscc).VersionInfo.ProductVersion
        if (-not $isccVer) { $isccVer = (Get-Item -LiteralPath $Iscc).VersionInfo.FileVersion }
        $InfoLines += "  inno_setup=$isccVer ($Iscc)"
    } catch {
        $InfoLines += "  inno_setup=unknown ($Iscc)"
    }
}
# Optional git provenance (git may not be on PATH on this machine).
$GitExe = ""
$gitCmd = Get-Command git.exe -ErrorAction SilentlyContinue
if ($gitCmd) { $GitExe = $gitCmd.Source }
if (-not $GitExe) {
    $portableGit = Join-Path (Split-Path -Parent $Root) "_work\portable-git-new\cmd\git.exe"
    if (Test-Path -LiteralPath $portableGit) { $GitExe = $portableGit }
}
if ($GitExe) {
    $oldEAP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $gitCommit = (& $GitExe -C $Root rev-parse --short HEAD 2>$null | Select-Object -First 1)
    $gitDirty = (& $GitExe -C $Root status --porcelain 2>$null | Select-Object -First 1)
    $ErrorActionPreference = $oldEAP
    if ($gitCommit) {
        $InfoLines += "git_commit: $gitCommit"
        if ($gitDirty) { $InfoLines += "git_dirty: true (uncommitted changes at build time)" } else { $InfoLines += "git_dirty: false" }
    }
}
$InfoPath = Join-Path $DistAppRoot "BUILD-INFO.txt"
$InfoLines | Set-Content -LiteralPath $InfoPath -Encoding UTF8

Write-Host ""
Write-Host "== Build summary =="
Write-Host ("Version    : {0}" -f $Version)
Write-Host ("App folder : {0}  ({1:N2} MB, {2} files)" -f $AppDir, ($AppBytes / 1MB), $AppFiles.Count)
Write-Host ("Exe        : {0}  ({1:N2} MB)  sha256={2}" -f $Exe, ($ExeItem.Length / 1MB), (Get-Sha256 $Exe))
if (-not $SkipInstaller -and (Test-Path -LiteralPath $InstallerPath)) {
    Write-Host ("Installer  : {0}  ({1:N2} MB)  sha256={2}" -f $InstallerPath, ((Get-Item -LiteralPath $InstallerPath).Length / 1MB), (Get-Sha256 $InstallerPath))
}
Write-Host "Self-check : $CheckSummary"
Write-Host ("Build info : {0}" -f $InfoPath)

if ($PackageRelease) {
    Write-Host ""
    Write-Host "== Packaging release materials (tools\package_release.ps1) =="
    & (Join-Path $Root "tools\package_release.ps1") -Version $Version
}

Write-Host "DONE"
