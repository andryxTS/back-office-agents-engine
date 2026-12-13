# ============================================================================
# Computer Use & OS Vision Build Script (C# 5 / csc.exe + WinRT .winmd OCR)
# Compiles src/**/*.cs (9 modular files) + overlay/StopOverlay.cs into bin/prebuilt/ and bin/cache/
# ============================================================================
param(
    [switch]$NoSync
)

$ErrorActionPreference = "Stop"

$PluginRoot  = Split-Path -Parent $MyInvocation.MyCommand.Path
$SrcDir      = Join-Path $PluginRoot "src"
$OverlayDir  = Join-Path $PluginRoot "overlay"
$CacheDir    = Join-Path $PluginRoot "bin\cache"
$PrebuiltDir = Join-Path $PluginRoot "bin\prebuilt"

New-Item -ItemType Directory -Force -Path $CacheDir | Out-Null
New-Item -ItemType Directory -Force -Path $PrebuiltDir | Out-Null

$WinDir = $env:WINDIR
if (-not $WinDir) { $WinDir = "C:\Windows" }

$CscPath = Join-Path $WinDir "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $CscPath)) {
    throw "csc.exe not found at $CscPath"
}

# Locate System.Runtime.dll in GAC_MSIL
$GacSysRuntimeBase = Join-Path $WinDir "Microsoft.NET\assembly\GAC_MSIL\System.Runtime"
$SysRuntimeDll = Join-Path $GacSysRuntimeBase "v4.0_4.0.0.0__b03f5f7f11d50a3a\System.Runtime.dll"
if (-not (Test-Path $SysRuntimeDll)) {
    $Found = Get-ChildItem -Path $GacSysRuntimeBase -Filter "System.Runtime.dll" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $Found) {
        throw "System.Runtime.dll not found in $GacSysRuntimeBase"
    }
    $SysRuntimeDll = $Found.FullName
}

$WinMdDir = Join-Path $WinDir "System32\WinMetadata"
$WinMdFiles = @(
    "Windows.Foundation.winmd",
    "Windows.Media.winmd",
    "Windows.Globalization.winmd",
    "Windows.Graphics.winmd",
    "Windows.Storage.winmd"
) | ForEach-Object {
    $p = Join-Path $WinMdDir $_
    if (-not (Test-Path $p)) {
        throw "Required WinMetadata file missing: $p"
    }
    $p
}

# Collect all .cs files in src/ recursively using normalized forward-slash relative path
$SrcPrefixLen = $SrcDir.TrimEnd('\', '/').Length + 1
$CsFileEntries = Get-ChildItem -Path $SrcDir -Filter "*.cs" -Recurse | ForEach-Object {
    $RelPath = $_.FullName.Substring($SrcPrefixLen).Replace('\', '/')
    [PSCustomObject]@{
        RelPath  = $RelPath
        FullName = $_.FullName
    }
} | Sort-Object RelPath

if (-not $CsFileEntries -or $CsFileEntries.Count -eq 0) {
    throw "No .cs source files found in $SrcDir"
}

# Compute SHA-256 hash8 matching bin/mcp-server.mjs computeSourceHash()
$Sha256 = [System.Security.Cryptography.SHA256]::Create()
$CombinedBytes = New-Object System.Collections.Generic.List[byte]
foreach ($entry in $CsFileEntries) {
    $NameBytes = [System.Text.Encoding]::UTF8.GetBytes($entry.RelPath + "`n")
    $CombinedBytes.AddRange($NameBytes)
    $CombinedBytes.AddRange([System.IO.File]::ReadAllBytes($entry.FullName))
}
$HashBytes = $Sha256.ComputeHash($CombinedBytes.ToArray())
$Hash8 = ([System.BitConverter]::ToString($HashBytes).Replace("-", "").ToLowerInvariant()).Substring(0, 8)

$TempExe        = Join-Path $CacheDir "_build_tmp_$PID.exe"
$OutCacheExe    = Join-Path $CacheDir "ComputerUseWorker_$Hash8.exe"
$OutPrebuiltExe = Join-Path $PrebuiltDir "ComputerUseWorker.exe"

$CscArgs = @(
    "/nologo",
    "/target:exe",
    "/optimize+",
    "/platform:x64",
    "/out:$TempExe",
    "/r:$SysRuntimeDll",
    "/r:System.dll",
    "/r:System.Core.dll",
    "/r:System.Drawing.dll",
    "/r:System.Web.Extensions.dll"
)
foreach ($w in $WinMdFiles) {
    $CscArgs += "/r:$w"
}
foreach ($entry in $CsFileEntries) {
    $CscArgs += $entry.FullName
}

Write-Host "[Computer-Use] Compiling worker ($Hash8, $($CsFileEntries.Count) modules) with csc.exe..." -ForegroundColor Cyan
try {
    & $CscPath @CscArgs
    if ($LASTEXITCODE -ne 0) {
        throw "csc.exe failed with exit code $LASTEXITCODE"
    }

    try {
        Copy-Item -Path $TempExe -Destination $OutPrebuiltExe -Force -ErrorAction Stop
    } catch {
        Write-Host "[Computer-Use] Note: Prebuilt binary in use by active process, keeping running copy: $OutPrebuiltExe" -ForegroundColor Yellow
    }

    try {
        Copy-Item -Path $TempExe -Destination $OutCacheExe -Force -ErrorAction Stop
    } catch {
        if (Test-Path $OutCacheExe) {
            Write-Host "[Computer-Use] Note: Cache binary ($Hash8) already running and up-to-date: $OutCacheExe" -ForegroundColor Yellow
        } else {
            throw
        }
    }
} finally {
    if (Test-Path $TempExe) {
        Remove-Item -Path $TempExe -Force -ErrorAction SilentlyContinue
    }
}

# Compile StopOverlay.cs -> bin/prebuilt/StopOverlay.exe & bin/cache/StopOverlay.exe
$OverlaySrc = Join-Path $OverlayDir "StopOverlay.cs"
$OutPrebuiltOverlay = Join-Path $PrebuiltDir "StopOverlay.exe"
$OutCacheOverlay    = Join-Path $CacheDir "StopOverlay.exe"

if (Test-Path $OverlaySrc) {
    $TempOverlayExe = Join-Path $CacheDir "_overlay_tmp_$PID.exe"
    $OverlayArgs = @(
        "/nologo",
        "/target:winexe",
        "/optimize+",
        "/platform:x64",
        "/out:$TempOverlayExe",
        "/r:System.dll",
        "/r:System.Core.dll",
        "/r:System.Drawing.dll",
        "/r:System.Windows.Forms.dll",
        "/r:System.Web.Extensions.dll",
        $OverlaySrc
    )
    Write-Host "[Computer-Use] Compiling StopOverlay.exe with csc.exe..." -ForegroundColor Cyan
    try {
        & $CscPath @OverlayArgs
        if ($LASTEXITCODE -ne 0) {
            throw "csc.exe failed compiling StopOverlay.cs with exit code $LASTEXITCODE"
        }
        try {
            Copy-Item -Path $TempOverlayExe -Destination $OutPrebuiltOverlay -Force -ErrorAction Stop
        } catch {
            Write-Host "[Computer-Use] Note: Prebuilt StopOverlay.exe in use, keeping running copy." -ForegroundColor Yellow
        }
        try {
            Copy-Item -Path $TempOverlayExe -Destination $OutCacheOverlay -Force -ErrorAction Stop
        } catch {
            Write-Host "[Computer-Use] Note: Cache StopOverlay.exe in use, keeping running copy." -ForegroundColor Yellow
        }
    } finally {
        if (Test-Path $TempOverlayExe) {
            Remove-Item -Path $TempOverlayExe -Force -ErrorAction SilentlyContinue
        }
    }
}

# Compile pip/PiPHost.cs -> bin/prebuilt/PiPHost.exe
$PipSrc = Join-Path $PluginRoot "pip\PiPHost.cs"
$OutPrebuiltPipHost = Join-Path $PrebuiltDir "PiPHost.exe"

if (Test-Path $PipSrc) {
    $TempPipHostExe = Join-Path $CacheDir "_piphost_tmp_$PID.exe"
    $PipHostArgs = @(
        "/nologo",
        "/target:winexe",
        "/optimize+",
        "/platform:x64",
        "/out:$TempPipHostExe",
        "/r:System.dll",
        "/r:System.Drawing.dll",
        "/r:System.Windows.Forms.dll",
        $PipSrc
    )
    Write-Host "[Computer-Use] Compiling PiPHost.exe with csc.exe..." -ForegroundColor Cyan
    try {
        & $CscPath @PipHostArgs
        if ($LASTEXITCODE -ne 0) {
            throw "csc.exe failed compiling pip/PiPHost.cs with exit code $LASTEXITCODE"
        }
        try {
            Copy-Item -Path $TempPipHostExe -Destination $OutPrebuiltPipHost -Force -ErrorAction Stop
        } catch {
            Write-Host "[Computer-Use] Note: Prebuilt PiPHost.exe in use, keeping running copy." -ForegroundColor Yellow
        }
    } finally {
        if (Test-Path $TempPipHostExe) {
            Remove-Item -Path $TempPipHostExe -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "[Computer-Use] Build OK:" -ForegroundColor Green
Write-Host "  Worker Cache   : $OutCacheExe"
Write-Host "  Worker Prebuilt: $OutPrebuiltExe"
Write-Host "  StopOverlay    : $OutPrebuiltOverlay"
Write-Host "  PiPHost        : $OutPrebuiltPipHost"

# Auto-sync to global Antigravity plugin runtime directory (preserving mcp_config.json)
if (-not $NoSync -and -not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
    $RuntimeDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\computer-use"
    if (Test-Path -LiteralPath $RuntimeDir) {
        $NormSrc = [System.IO.Path]::GetFullPath($PluginRoot).TrimEnd('\')
        $NormDst = [System.IO.Path]::GetFullPath($RuntimeDir).TrimEnd('\')
        if (-not [string]::Equals($NormSrc, $NormDst, [System.StringComparison]::OrdinalIgnoreCase)) {
            $RuntimeCacheDir = Join-Path $RuntimeDir "bin\cache"
            foreach ($dir in @($CacheDir, $RuntimeCacheDir)) {
                if (Test-Path -LiteralPath $dir) {
                    Get-ChildItem -LiteralPath $dir -Filter "ComputerUseWorker_*.exe" -ErrorAction SilentlyContinue |
                        Where-Object { $_.Name -notlike "*$Hash8*" } |
                        Remove-Item -Force -ErrorAction SilentlyContinue
                }
            }
            $null = & robocopy $PluginRoot $RuntimeDir /E /R:1 /W:1 /XF mcp_config.json /XD .git /NFL /NDL /NJH /NP
            $rc = $LASTEXITCODE
            if ($rc -lt 8) {
                Write-Host "[Computer-Use] Runtime synced -> $RuntimeDir (preserved mcp_config.json)" -ForegroundColor Green
            } else {
                Write-Host "[Computer-Use] Warning: robocopy sync returned exit code $rc (some runtime binaries may be locked in RAM)." -ForegroundColor Yellow
            }
        }
    }
}

# Promote StopOverlay.exe tray icon in Windows 11 NotifyIconSettings (idempotent)
try {
    $NotifyRoot = "HKCU:\Control Panel\NotifyIconSettings"
    if (Test-Path $NotifyRoot) {
        Get-ChildItem $NotifyRoot -ErrorAction SilentlyContinue | ForEach-Object {
            $prop = Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue
            if ($prop.ExecutablePath -like "*StopOverlay.exe*") {
                New-ItemProperty -Path $_.PSPath -Name "IsPromoted" -PropertyType DWord -Value 1 -Force | Out-Null
            }
        }
    }
} catch {
}
