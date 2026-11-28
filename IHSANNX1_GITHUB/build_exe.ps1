#Requires -Version 5.1
<#
.SYNOPSIS
    Membuat executable single-file IHSANNX1-1.2.0-win-x64.exe + checksum SHA-256.
#>
[CmdletBinding()]
param(
    [string]$PythonExe = "python",
    [string]$ExtraPythonPath = ""
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$distDir = Join-Path $root 'dist'
$workDir = Join-Path $root '.build'
$exeName = 'IHSANNX1XVELZZXD-1.5.0-win-x64'

if ($ExtraPythonPath) {
    $env:PYTHONPATH = $ExtraPythonPath
}

New-Item -ItemType Directory -Force -Path $distDir, $workDir | Out-Null

Push-Location $root
try {
$argsList = @(
    '-m', 'PyInstaller',
    '--noconfirm',
    '--clean',
    '--onedir',
    '--windowed',
    '--name', $exeName,
    '--distpath', $distDir,
    '--workpath', $workDir,
    '--specpath', $workDir,
    '--add-data', '..\ui:ui',
    '--add-data', '..\assets:assets',
    '--hidden-import', 'webview',
    '--hidden-import', 'webview.platforms.edgechromium',
    '--hidden-import', 'webview.platforms.winforms',
    '--hidden-import', 'clr',
    '--hidden-import', 'pythonnet',
    '--hidden-import', 'clr_loader',
    '--hidden-import', 'bottle',
    '--hidden-import', 'psutil'
)

$ico = Join-Path $root 'assets\app.ico'
if (Test-Path -LiteralPath $ico) {
    $argsList += @('--icon', $ico)
}

if ($ExtraPythonPath) {
    $argsList += @('--paths', $ExtraPythonPath)
}

$argsList += (Join-Path $root 'backend.py')

Write-Host "Building $exeName.exe ..."
& $PythonExe @argsList
$rc = $LASTEXITCODE
} finally {
    Pop-Location
}
if ($rc -ne 0) {
    throw "PyInstaller gagal (exit code $rc)."
}

$exePath = Join-Path (Join-Path $distDir $exeName) "$exeName.exe"
$hash = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
"$hash  $exeName.exe" | Set-Content -LiteralPath "$exePath.sha256" -Encoding ascii

Write-Host "SELESAI: $exePath"
Write-Host "SHA256 : $hash"
