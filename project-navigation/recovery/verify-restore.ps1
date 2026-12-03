<#
.SYNOPSIS
  按 manifests/file-hashes.json 逐文件比对 sha256。

.DESCRIPTION
  不传 -TargetRoot 时校验仓库自身；传 -TargetRoot 时校验恢复出来的目录。
  退出码：0 全部一致；1 有不一致或缺失。
#>
[CmdletBinding()]
param([string]$TargetRoot)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$hashFile = Join-Path $RepoRoot 'manifests/file-hashes.json'
if (-not (Test-Path $hashFile)) { throw "找不到 $hashFile" }

$entries = (Get-Content -LiteralPath $hashFile -Raw -Encoding UTF8 | ConvertFrom-Json).files
$root = if ($TargetRoot) { [System.IO.Path]::GetFullPath($TargetRoot) } else { $RepoRoot }

$ok = 0; $bad = @(); $missing = @()
foreach ($e in $entries) {
    $p = Join-Path $root ($e.repo_path -replace '/', '\')
    if (-not (Test-Path -LiteralPath $p)) { $missing += $e.repo_path; continue }
    $h = (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLower()
    if ($h -eq $e.sha256.ToLower()) { $ok++ } else { $bad += $e.repo_path }
}

Write-Host ""
Write-Host "== 验收 ==" -ForegroundColor Cyan
Write-Host "根目录: $root"
Write-Host "条目: $($entries.Count)  一致: $ok  不一致: $($bad.Count)  缺失: $($missing.Count)"
if ($bad.Count) { Write-Host "-- 不一致 --" -ForegroundColor Red; $bad | Select-Object -First 20 | ForEach-Object { Write-Host "  $_" } }
if ($missing.Count) { Write-Host "-- 缺失 --" -ForegroundColor Yellow; $missing | Select-Object -First 20 | ForEach-Object { Write-Host "  $_" } }
if ($bad.Count -or $missing.Count) { exit 1 }
Write-Host "全部一致 ✅" -ForegroundColor Green
exit 0
