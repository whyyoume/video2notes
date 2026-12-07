# 视频转笔记 · 唯一入口
# 用法:  .\run.bat doctor | transcribe <视频> | frames <视频> | export <视频> --times 03:20,07:45
# 注意：不要加 [CmdletBinding()] / param()——否则 PowerShell 会把 --out 当成公共参数 -OutVariable，直接报歧义。

$ErrorActionPreference = "Stop"
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch {}
$env:PYTHONIOENCODING = "utf-8"
try { $OutputEncoding = [Console]::OutputEncoding } catch {}

$kit = $PSScriptRoot

# 依次找：环境变量 → 包内便携 Python → PATH
$candidates = @()
if ($env:V2N_PYTHON) { $candidates += $env:V2N_PYTHON }
$candidates += (Join-Path $kit "bin\python\python.exe")
Get-ChildItem (Join-Path $kit "bin") -Directory -Filter "cpython*" -ErrorAction SilentlyContinue |
    ForEach-Object { $candidates += (Join-Path $_.FullName "python.exe") }
$candidates += (Join-Path $kit "bin\venv\Scripts\python.exe")

$py = $null
foreach ($c in $candidates) {
    if (Test-Path -LiteralPath $c) { $py = $c; break }
}
if (-not $py) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $py = $cmd.Source }
}

if (-not $py) {
    Write-Output "ERROR:E_PYTHON:找不到 Python。请重新解压完整包，或设置 V2N_PYTHON 环境变量。"
    exit 2
}

& $py (Join-Path $kit "scripts\v2n.py") @args
exit $LASTEXITCODE
