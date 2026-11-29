#Requires -Version 5.1
<#
.SYNOPSIS
    Membuat 1 file executable STANDALONE (IHSANNX1XVELZZXD.exe) yang tidak membutuhkan folder _internal atau file .config di sebelahnya.
#>
[CmdletBinding()]
param(
    [string]$RuntimeSource = "",
    [string]$OutputExe = ""
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $RuntimeSource) {
    $RuntimeSource = Join-Path (Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $root))) "IHSANNX1_PELANGGAN\_internal"
}
if (-not (Test-Path -LiteralPath (Join-Path $RuntimeSource "python313.dll"))) {
    throw "RuntimeSource tidak valid (python313.dll tidak ditemukan di: $RuntimeSource)"
}
if (-not $OutputExe) {
    $OutputExe = Join-Path $root "dist\IHSANNX1XVELZZXD.exe"
}

$work = Join-Path $env:TEMP ("ihx_single_build_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
$stage = Join-Path $work "stage"
$zipPath = Join-Path $work "runtime.zip"
New-Item -ItemType Directory -Force -Path $stage, (Split-Path -Parent $OutputExe) | Out-Null

try {
    Write-Host "[1/4] Menyalin runtime Python + dependensi inti (tanpa bloat build)..."
    # Direktori yang wajib dibawa di root runtime
    $keepDirs = @(
        "assets", "ui", "webview", "pythonnet", "clr_loader",
        "cffi", "pycparser", "psutil", "proxy_tools", "DLLs",
        "pythonnet-3.2.1.dist-info", "clr_loader-0.3.1.dist-info",
        "pywebview-6.2.1.dist-info", "psutil-7.2.2.dist-info",
        "cffi-2.1.1.dist-info", "bottle-0.13.5.dist-info",
        "typing_extensions-4.16.0.dist-info"
    )
    foreach ($d in $keepDirs) {
        $src = Join-Path $RuntimeSource $d
        if (Test-Path -LiteralPath $src) {
            Copy-Item -LiteralPath $src -Destination (Join-Path $stage $d) -Recurse -Force
        }
    }

    # File top-level yang wajib dibawa di root runtime
    $keepTopFiles = @(
        "python313.dll", "python3.dll", "VCRUNTIME140.dll",
        "libffi-8.dll", "libcrypto-3.dll", "libssl-3.dll",
        "clr.py", "bottle.py", "typing_extensions.py"
    )
    foreach ($f in $keepTopFiles) {
        $src = Join-Path $RuntimeSource $f
        if (Test-Path -LiteralPath $src) {
            Copy-Item -LiteralPath $src -Destination (Join-Path $stage $f) -Force
        }
    }
    # Semua .pyd top-level (ekstensi native Python)
    Get-ChildItem -LiteralPath $RuntimeSource -Filter "*.pyd" -File | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $stage $_.Name) -Force
    }

    # Salin stdlib Lib tanpa pip/setuptools/test/pydoc/duplikat DLL
    $libSrc = Join-Path $RuntimeSource "Lib"
    $libDst = Join-Path $stage "Lib"
    New-Item -ItemType Directory -Force -Path $libDst | Out-Null
    $skipLibDirs = @("pip", "setuptools", "pydoc_data", "unittest", "ensurepip", "idlelib", "tkinter", "test", "turtledemo", "__pycache__", "site-packages")
    $topBinNames = @{}
    Get-ChildItem -LiteralPath $stage -File | ForEach-Object { $topBinNames[$_.Name.ToLowerInvariant()] = $true }
    Get-ChildItem -LiteralPath $libSrc | ForEach-Object {
        $nl = $_.Name.ToLowerInvariant()
        if ($_.PSIsContainer) {
            if ($skipLibDirs -contains $nl) { return }
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $libDst $_.Name) -Recurse -Force
        } else {
            if ($topBinNames.ContainsKey($nl)) { return }
            if ($nl -in @("sqlite3.dll", "tcl86t.dll", "tk86t.dll")) { return }
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $libDst $_.Name) -Force
        }
    }

    # Timpa backend.py, ui/index.html, assets dari source terbaru
    Copy-Item -LiteralPath (Join-Path $root "backend.py") -Destination (Join-Path $stage "backend.py") -Force
    Copy-Item -LiteralPath (Join-Path $root "ui\index.html") -Destination (Join-Path $stage "ui\index.html") -Force
    if (Test-Path -LiteralPath (Join-Path $root "assets")) {
        Copy-Item -LiteralPath (Join-Path $root "assets\*") -Destination (Join-Path $stage "assets") -Recurse -Force
    }

    # Hapus seluruh __pycache__ & *.pyc agar ukuran kecil dan bersih
    Get-ChildItem -LiteralPath $stage -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    Get-ChildItem -LiteralPath $stage -Recurse -File -Filter "*.pyc" -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    # Hapus Python.Runtime.xml (dokumentasi XML 189 KB, tidak dibutuhkan runtime)
    Remove-Item -LiteralPath (Join-Path $stage "pythonnet\runtime\Python.Runtime.xml") -ErrorAction SilentlyContinue
    # Catatan: webview\lib\runtimes\win-arm64 & win-x86 tetap dipertahankan karena pywebview edgechromium.py memeriksanya saat import.
    $x86Clr = Join-Path $stage "clr_loader\ffi\dlls\x86"
    if (Test-Path -LiteralPath $x86Clr) { Remove-Item -LiteralPath $x86Clr -Recurse -Force -ErrorAction SilentlyContinue }

    # Kompilasi ihx_host.exe + ihx_host.exe.config ke dalam stage agar single-file .exe tidak butuh file .config di luar
    $csc = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    $fwDir = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319"
    $ico = Join-Path $root "assets\app.ico"
    $hostCs = Join-Path $root "host.cs"
    $hostExe = Join-Path $stage "ihx_host.exe"
    $hostArgs = @("/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/out:$hostExe")
    if (Test-Path -LiteralPath $ico) { $hostArgs += "/win32icon:$ico" }
    $hostArgs += $hostCs
    & $csc @hostArgs
    if ($LASTEXITCODE -ne 0) { throw "Kompilasi ihx_host.exe gagal ($LASTEXITCODE)" }
    @"
<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <runtime>
    <loadFromRemoteSources enabled="true"/>
    <generatePublisherEvidence enabled="false"/>
  </runtime>
</configuration>
"@ | Set-Content -LiteralPath "$hostExe.config" -Encoding utf8

    $stageMB = [math]::Round(((Get-ChildItem -LiteralPath $stage -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 2)
    Write-Host "[2/4] Mengompresi runtime ($stageMB MB -> ZIP optimal)..."
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory($stage, $zipPath, [System.IO.Compression.CompressionLevel]::Optimal, $false)
    $zipMB = [math]::Round(((Get-Item -LiteralPath $zipPath).Length / 1MB), 2)
    Write-Host "      Ukuran ZIP tersemat: $zipMB MB"

    Write-Host "[3/4] Mengompilasi single-file standalone IHSANNX1XVELZZXD.exe..."
    $launcher = Join-Path $root "launcher.cs"

    $cscArgs = @(
        "/nologo",
        "/target:winexe",
        "/platform:x64",
        "/optimize+",
        "/r:$fwDir\System.IO.Compression.dll",
        "/r:$fwDir\System.IO.Compression.FileSystem.dll",
        "/resource:$zipPath,IHSANNX1.runtime.zip",
        "/out:$OutputExe"
    )
    if (Test-Path -LiteralPath $ico) {
        $cscArgs += "/win32icon:$ico"
    }
    $cscArgs += $launcher

    & $csc @cscArgs
    if ($LASTEXITCODE -ne 0) {
        throw "csc.exe gagal dengan exit code $LASTEXITCODE"
    }

    Write-Host "[4/4] Menghitung SHA-256..."
    $exeItem = Get-Item -LiteralPath $OutputExe
    $hash = (Get-FileHash -LiteralPath $OutputExe -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $($exeItem.Name)" | Set-Content -LiteralPath "$OutputExe.sha256" -Encoding ascii
    Write-Host "SELESAI SINGLE-FILE EXE : $OutputExe ($([math]::Round($exeItem.Length / 1MB, 2)) MB)"
    Write-Host "SHA-256                 : $hash"
}
finally {
    if (Test-Path -LiteralPath $work) {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}
