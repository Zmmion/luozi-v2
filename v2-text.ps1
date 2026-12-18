$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$py = Join-Path $PSScriptRoot '..\luozi\.venv\Scripts\python.exe'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
Write-Host '=================================================='
Write-Host '  Luozi v2 - 文字任务'
Write-Host '=================================================='
Write-Host '示例：打开计算器，计算 12 + 34，告诉我结果。'
$task = Read-Host '请输入任务'
if ([string]::IsNullOrWhiteSpace($task)) { exit 0 }
Write-Host ''
Write-Host '[Luozi v2] 正在执行...'
& $py -m luozi_v2.cli --task $task --model qwen3.8-flash --json
Write-Host ''
Write-Host '[Luozi v2] 完成。'
Read-Host '按回车退出'