param(
    [string]$Version = "",
    [string]$OutDir = ""
)

# ---------------------------------------------------------------------------
# Luozi v2 release packager.
#
# Run AFTER tools\build_app.ps1 has produced dist_app\LuoziV2 and
# dist_installer\LuoziV2-Setup-<version>.exe:
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\package_release.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\package_release.ps1 -Version 0.2.0
#
# Produces dist_release\ :
#   LuoziV2-Setup-<version>.exe              installer (copied from dist_installer)
#   LuoziV2-<version>-win64-portable.zip     dist_app\LuoziV2 folder -> zip root LuoziV2\
#   RELEASE_NOTES.md                         copied from repo root
#   DOWNLOAD.md                              copied from repo root
#   README.txt                               copy of assets\v2\APP-README.txt
#   LICENSE                                  copied from repo root
#   SHA256SUMS.txt                           "<sha256>  <filename>" for every file above
#
# The zip is verified after creation: every file from dist_app\LuoziV2 must be
# present with the same uncompressed size, including LuoziV2.exe and
# _internal\VERSION.  Hashes are recomputed from disk before writing
# SHA256SUMS.txt.
#
# This script does NOT touch dist_app / dist_installer inputs (read-only) and
# does NOT run PyInstaller / ISCC / git / network operations.
# ASCII-only so it runs on Windows PowerShell 5.1 and pwsh 7.
# ---------------------------------------------------------------------------
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location -LiteralPath $Root

if (-not $Version) {
    $Version = (Get-Content -Raw -LiteralPath (Join-Path $Root "VERSION") -Encoding UTF8).Trim()
}
if (-not $Version) { throw "VERSION is empty and -Version was not given" }
if ($Version -notmatch '^\d+\.\d+\.\d+([-.][0-9A-Za-z.-]+)?$') { throw "Invalid version '$Version'" }
if (-not $OutDir) { $OutDir = Join-Path $Root "dist_release" }
$OutDir = [System.IO.Path]::GetFullPath($OutDir)

$DistApp = Join-Path $Root "dist_app"
$AppDir = Join-Path $DistApp "LuoziV2"
$Exe = Join-Path $AppDir "LuoziV2.exe"
$InstallerSrc = Join-Path $Root ("dist_installer\LuoziV2-Setup-" + $Version + ".exe")
$NotesSrc = Join-Path $Root "RELEASE_NOTES.md"
$DownloadSrc = Join-Path $Root "DOWNLOAD.md"
$LicenseSrc = Join-Path $Root "LICENSE"
$ReadmeSrc = Join-Path $Root "assets\v2\APP-README.txt"

Write-Host "== Luozi v2 release packaging (version $Version) =="
Write-Host "Root: $Root"
Write-Host "Out : $OutDir"

# ---- 1. inputs --------------------------------------------------------------
$Missing = @()
foreach ($p in @($Exe, $InstallerSrc, $NotesSrc, $DownloadSrc, $LicenseSrc, $ReadmeSrc)) {
    if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { $Missing += $p }
}
if ($Missing.Count -gt 0) {
    throw "Missing release input(s): $($Missing -join '; '). Run tools\build_app.ps1 first (app + installer), and make sure the docs exist."
}
if (-not (Test-Path -LiteralPath $InstallerSrc)) { throw "Installer not found: $InstallerSrc" }
foreach ($doc in @($NotesSrc, $DownloadSrc, $LicenseSrc, $ReadmeSrc)) {
    if ((Get-Item -LiteralPath $doc).Length -lt 100) { throw "Release doc looks empty/placeholder: $doc" }
}
# Refuse to package an app folder that was not built from the current version.
$bundledVersion = ""
$verFile = Join-Path $AppDir "_internal\VERSION"
if (Test-Path -LiteralPath $verFile) { $bundledVersion = (Get-Content -Raw -LiteralPath $verFile -Encoding UTF8).Trim() }
if ($bundledVersion -and ($bundledVersion -ne $Version)) {
    throw "dist_app\LuoziV2\_internal\VERSION is '$bundledVersion' but packaging version is '$Version'. Rebuild the app with tools\build_app.ps1."
}
if (-not $bundledVersion) { Write-Host "  WARNING: dist_app\LuoziV2\_internal\VERSION not found; skipping bundled-version cross-check." -ForegroundColor Yellow }

$AppFiles = @(Get-ChildItem -LiteralPath $AppDir -Recurse -File -Force)
if ($AppFiles.Count -lt 5) { throw "dist_app\LuoziV2 looks incomplete ($($AppFiles.Count) files). Rebuild with tools\build_app.ps1." }
$AppBytes = ($AppFiles | Measure-Object -Property Length -Sum).Sum

function Get-Sha256([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

# ---- 2. prepare output dir --------------------------------------------------
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$InstallerOut = Join-Path $OutDir ("LuoziV2-Setup-" + $Version + ".exe")
$PortableOut = Join-Path $OutDir ("LuoziV2-" + $Version + "-win64-portable.zip")
$NotesOut = Join-Path $OutDir "RELEASE_NOTES.md"
$DownloadOut = Join-Path $OutDir "DOWNLOAD.md"
$ReadmeOut = Join-Path $OutDir "README.txt"
$LicenseOut = Join-Path $OutDir "LICENSE"
$SumsOut = Join-Path $OutDir "SHA256SUMS.txt"
$Generated = @($InstallerOut, $PortableOut, $NotesOut, $DownloadOut, $ReadmeOut, $LicenseOut, $SumsOut)
foreach ($f in $Generated) {
    if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f -Force }
}

# ---- 3. copy installer + docs ----------------------------------------------
Write-Host "[1/4] Copying installer and release docs ..."
Copy-Item -LiteralPath $InstallerSrc -Destination $InstallerOut -Force
Copy-Item -LiteralPath $NotesSrc -Destination $NotesOut -Force
Copy-Item -LiteralPath $DownloadSrc -Destination $DownloadOut -Force
Copy-Item -LiteralPath $LicenseSrc -Destination $LicenseOut -Force
Copy-Item -LiteralPath $ReadmeSrc -Destination $ReadmeOut -Force

# ---- 4. build portable zip --------------------------------------------------
Write-Host "[2/4] Building portable zip from dist_app\LuoziV2 ($($AppFiles.Count) files, $([math]::Round($AppBytes / 1MB, 1)) MB) ..."
$zipStart = Get-Date
$ZipTmp = $PortableOut + ".tmp"
if (Test-Path -LiteralPath $ZipTmp) { Remove-Item -LiteralPath $ZipTmp -Force }
$usedDotNet = $false
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
    [System.IO.Compression.ZipFile]::CreateFromDirectory($AppDir, $ZipTmp, [System.IO.Compression.CompressionLevel]::Optimal, $true)
    $usedDotNet = $true
} catch {
    Write-Host "  .NET ZipFile failed ($($_.Exception.Message)); falling back to Compress-Archive ..." -ForegroundColor Yellow
    if (Test-Path -LiteralPath $ZipTmp) { Remove-Item -LiteralPath $ZipTmp -Force }
    try {
        Compress-Archive -Path $AppDir -DestinationPath $ZipTmp -CompressionLevel Optimal -ErrorAction Stop
    } catch {
        # Windows PowerShell 5.1 Compress-Archive may not accept -CompressionLevel on very old builds; try without it.
        Compress-Archive -Path $AppDir -DestinationPath $ZipTmp -ErrorAction Stop
    }
}
if (-not (Test-Path -LiteralPath $ZipTmp)) { throw "Portable zip was not created: $ZipTmp" }
Move-Item -LiteralPath $ZipTmp -Destination $PortableOut -Force
Write-Host ("  zip built in {0:N1}s ({1:N2} MB, {2})" -f ((Get-Date) - $zipStart).TotalSeconds, ((Get-Item -LiteralPath $PortableOut).Length / 1MB), $(if ($usedDotNet) { ".NET ZipFile" } else { "Compress-Archive" }))

# ---- 5. verify zip against dist_app\LuoziV2 ---------------------------------
Write-Host "[3/4] Verifying portable zip contents ..."
Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
$zip = [System.IO.Compression.ZipFile]::OpenRead($PortableOut)
try {
    $entries = @($zip.Entries | Where-Object { $_.FullName -notmatch '/$' -and $_.Name -ne '' })
    $entryMap = @{}
    foreach ($e in $entries) {
        $key = ($e.FullName -replace '\\', '/').ToLowerInvariant()
        $entryMap[$key] = $e
    }
    $problems = @()
    foreach ($f in $AppFiles) {
        $rel = $f.FullName.Substring($AppDir.Length).TrimStart('\').Replace('\', '/')
        $key = ("LuoziV2/" + $rel).ToLowerInvariant()
        if (-not $entryMap.ContainsKey($key)) { $problems += "missing in zip: LuoziV2/$rel"; continue }
        if ([int64]$entryMap[$key].Length -ne [int64]$f.Length) { $problems += "size mismatch: LuoziV2/$rel (zip $($entryMap[$key].Length) vs disk $($f.Length))" }
    }
    foreach ($need in @("luoziv2/luoziv2.exe", "luoziv2/_internal/version")) {
        if (-not $entryMap.ContainsKey($need)) { $problems += "missing required entry: $need" }
    }
    if ($entries.Count -ne $AppFiles.Count) { $problems += "entry count mismatch: zip $($entries.Count) vs disk $($AppFiles.Count)" }
    if ($problems.Count -gt 0) {
        throw ("Portable zip verification FAILED:`n  " + (($problems | Select-Object -First 20) -join "`n  "))
    }
    $zipBytes = ($entries | Measure-Object -Property Length -Sum).Sum
    Write-Host ("  zip OK: {0} files, {1:N2} MB uncompressed, root folder LuoziV2\, LuoziV2.exe + _internal\VERSION present" -f $entries.Count, ($zipBytes / 1MB))
} finally {
    $zip.Dispose()
}

# ---- 6. SHA256SUMS.txt ------------------------------------------------------
Write-Host "[4/4] Computing SHA-256 checksums ..."
# Stable order: installers / archives first, then docs.
$HashTargets = @($InstallerOut, $PortableOut, $NotesOut, $DownloadOut, $ReadmeOut, $LicenseOut)
$sumLines = @()
$hashMap = @{}
foreach ($f in $HashTargets) {
    if (-not (Test-Path -LiteralPath $f)) { throw "Checksum target missing: $f" }
    $h = Get-Sha256 $f
    $hashMap[$f] = $h
    $sumLines += ($h + "  " + (Split-Path -Leaf $f))
}
[System.IO.File]::WriteAllLines($SumsOut, [string[]]$sumLines, (New-Object System.Text.UTF8Encoding($false)))
# re-read + recompute to make sure the file on disk is consistent
$verifyLines = @(Get-Content -LiteralPath $SumsOut -Encoding UTF8 | Where-Object { $_.Trim() -ne "" })
if ($verifyLines.Count -ne $HashTargets.Count) { throw "SHA256SUMS.txt has $($verifyLines.Count) lines, expected $($HashTargets.Count)" }
foreach ($line in $verifyLines) {
    if ($line -notmatch '^([0-9a-f]{64})  (.+)$') { throw "Malformed SHA256SUMS line: $line" }
    $expected = $Matches[1]
    $name = $Matches[2]
    $path = Join-Path $OutDir $name
    if (-not (Test-Path -LiteralPath $path)) { throw "SHA256SUMS references missing file: $name" }
    $actual = Get-Sha256 $path
    if ($actual -ne $expected) { throw "SHA256 mismatch for $name after writing SHA256SUMS.txt" }
}

# ---- summary ----------------------------------------------------------------
Write-Host ""
Write-Host "== Release summary ($Version) =="
$allOut = @($Generated | Where-Object { Test-Path -LiteralPath $_ })
foreach ($f in $allOut) {
    $item = Get-Item -LiteralPath $f
    $name = $item.Name
    if ($hashMap.ContainsKey($f)) {
        Write-Host ("{0,-46} {1,8:N2} MB  {2}" -f $name, ($item.Length / 1MB), $hashMap[$f])
    } else {
        Write-Host ("{0,-46} {1,8:N2} MB" -f $name, ($item.Length / 1MB))
    }
}
Write-Host ""
Write-Host "Release directory: $OutDir"
Write-Host ("Installer sha256        : {0}" -f $hashMap[$InstallerOut])
Write-Host ("Portable zip sha256     : {0}" -f $hashMap[$PortableOut])
Write-Host "Next (optional, not run here): tools\publish_github.ps1 -RepoUrl https://github.com/<owner>/<repo> -DryRun"
Write-Host "DONE"
