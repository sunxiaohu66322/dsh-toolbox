<#
.SYNOPSIS
  把本仓库的源码树恢复到指定目录（默认不覆盖已有文件）。

.EXAMPLE
  pwsh -File recovery/restore.ps1 -TargetRoot D:\restore\local-service-center
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$TargetRoot,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$TargetRoot = [System.IO.Path]::GetFullPath($TargetRoot)
$Skip = @('.git', 'manifests', 'recovery')

New-Item -ItemType Directory -Force -Path $TargetRoot | Out-Null

$copied = 0; $skipped = 0
Get-ChildItem -LiteralPath $RepoRoot -Recurse -File -Force | ForEach-Object {
    $rel = $_.FullName.Substring($RepoRoot.Length).TrimStart('\')
    $top = ($rel -split '\\')[0]
    if ($Skip -contains $top) { return }
    $dest = Join-Path $TargetRoot $rel
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
    if ((Test-Path -LiteralPath $dest) -and -not $Force) { $skipped++; return }
    Copy-Item -LiteralPath $_.FullName -Destination $dest -Force
    $copied++
}

Write-Host "恢复完成：$copied 个文件写入 $TargetRoot（跳过已存在 $skipped 个）" -ForegroundColor Green
Write-Host "验收：pwsh -File recovery/verify-restore.ps1 -TargetRoot `"$TargetRoot`""
